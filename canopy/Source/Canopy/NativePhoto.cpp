#include "NativePhoto.h"
#include <atomic>
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "HAL/PlatformFile.h"
#include "HAL/PlatformFileManager.h"
#include "HAL/Thread.h"
#include "IImageWrapper.h"
#include "ImageUtils.h"
#include "Misc/CommandLine.h"
#include "Misc/CoreDelegates.h"
#include "Misc/Parse.h"
#include "Misc/Paths.h"
#include "Modules/ModuleManager.h"
#include "RenderCommandFence.h"
#include "RenderGraphBuilder.h"
#include "RenderGraphUtils.h"
#include "RenderingThread.h"
#include "RHIGPUReadback.h"
#include "RHISurfaceDataConversion.h"
#include "Slate/SceneViewport.h"
#if PLATFORM_WINDOWS
#include "Windows/WindowsHWrapper.h"
#endif

namespace Canopy
{
namespace
{
FString CaptureFolder()
{
    // Accept both a quoted argument and a quoted value, including spaces.
    const TCHAR* Args = FCommandLine::Get();
    FString Token;
    while (FParse::Token(Args, Token, false))
    {
        if (!Token.RemoveFromStart(TEXT("-CanopyCaptures=")))
            continue;
        Token.TrimQuotesInline();
        FPaths::NormalizeDirectoryName(Token);
#if PLATFORM_WINDOWS
        if (Token.Len() <= 3 || !FChar::IsAlpha(Token[0]) || Token[1] != ':' || Token[2] != '/' ||
            Token.Mid(2).Contains(TEXT(":")))
            return {};
#else
        if (Token.Len() <= 1 || Token[0] != '/')
            return {};
#endif
        if (Token.Contains(TEXT("//")) || Token.Contains(TEXT("/../")) || Token.EndsWith(TEXT("/..")) ||
            Token.Contains(TEXT("/./")) || Token.EndsWith(TEXT("/.")))
            return {};
        return Token;
    }
    return {};
}

bool Available(IPlatformFile& Files, const FString& Destination)
{
    // The launcher creates the private folder. Never create it or follow a replaced link.
    const FString Folder = FPaths::GetPath(Destination);
#if PLATFORM_WINDOWS
    // Drive letters can also refer to network shares.
    const TCHAR Root[] = {Folder[0], ':', '\\', 0};
    const uint32 Drive = ::GetDriveTypeW(Root);
    if (Drive != DRIVE_FIXED && Drive != DRIVE_REMOVABLE && Drive != DRIVE_RAMDISK)
        return false;
#endif
    for (int32 I = 1; I <= Folder.Len(); ++I)
    {
        if (I != Folder.Len() && Folder[I] != '/')
            continue;
#if PLATFORM_WINDOWS
        if (I == 2)
            continue;
#endif
        const FString Part = Folder.Left(I);
        if (Files.IsSymlink(*Part) == ESymlinkResult::Symlink || !Files.DirectoryExists(*Part))
            return false;
    }
    return !Files.FileExists(*Destination) && !Files.DirectoryExists(*Destination) &&
           Files.IsSymlink(*Destination) != ESymlinkResult::Symlink;
}

bool Publish(const FString& Destination, const TArray64<uint8>& Png, const std::atomic<bool>& Cancelled)
{
    IPlatformFile& Files = FPlatformFileManager::Get().GetPlatformFile();
    if (Png.IsEmpty() || Cancelled.load() || !Available(Files, Destination))
        return false;

    // Keep the request directory empty until publication. The station can
    // revoke it while this worker is compressing or writing to its parent.
    const FString Spool = FPaths::GetPath(FPaths::GetPath(Destination));
    const FString Temp = FPaths::CreateTempFilename(*Spool, TEXT(".canopy-"));
    TUniquePtr<IFileHandle> File(Files.OpenWrite(*Temp));
    if (!File)
        return false;
    const bool Complete = File->Write(Png.GetData(), Png.Num()) && File->Flush(true);
    File.Reset();
    if (Complete && !Cancelled.load() && Available(Files, Destination) && Files.MoveFile(*Destination, *Temp))
        return true;
    Files.DeleteFile(*Temp);
    return false;
}
} // namespace

struct NativePhoto::Job
{
    struct Lifetime
    {
        std::atomic<bool> Finished{false};
        std::atomic<bool> Cancelled{false};
    };
    using Ref = TSharedRef<Job, ESPMode::ThreadSafe>;
    TSharedRef<Lifetime, ESPMode::ThreadSafe> State = MakeShared<Lifetime, ESPMode::ThreadSafe>();
    FThread Encoder;
    FString Destination;
    double Start = 0;
    FIntPoint Size;
    EPixelFormat Format = PF_Unknown;
    TUniquePtr<FRHIGPUTextureReadback> Readback;
    FDelegateHandle FenceCheck;

    ~Job()
    {
        // The worker never owns the job. Its handle is released on the game
        // or render thread, either after work is complete or during shutdown.
        if (Encoder.IsJoinable())
            Encoder.Join();
    }

    static void Reject(Ref Photo) { Photo->State->Finished.store(true); }

    static void Copy(FRHICommandListImmediate& Commands, FViewport* Viewport, Ref Photo)
    {
        // For offscreen play the current back buffer is bound on the render thread
        // only, between the viewport draw and its queued end-of-frame release.
        FRHITexture* Target = Viewport->GetShaderResourceTexture();
        if (Photo->State->Cancelled.load() || !Target || Target->GetSizeXY() != Photo->Size ||
            Target->IsMultisampled() || Target->GetDesc().Dimension != ETextureDimension::Texture2D)
            return Reject(Photo);
        Photo->Format = Target->GetDesc().Format;
        if (Photo->Format != PF_B8G8R8A8 && Photo->Format != PF_R8G8B8A8 && Photo->Format != PF_A2B10G10R10 &&
            Photo->Format != PF_FloatRGBA)
            return Reject(Photo);

        Photo->Readback = MakeUnique<FRHIGPUTextureReadback>(TEXT("CanopyPhoto"));
        FRDGBuilder Graph(Commands);
        FRDGTextureRef Source = RegisterExternalTexture(Graph, Target, TEXT("CanopyViewport"));
        AddEnqueueCopyPass(Graph, Photo->Readback.Get(), Source);
        Graph.Execute();
        Photo->FenceCheck = FCoreDelegates::OnEndFrameRT.AddStatic(&Job::Finish, Photo);
    }

    static void Finish(Ref Photo)
    {
        if (!Photo->Readback->IsReady())
            return;
        FCoreDelegates::OnEndFrameRT.Remove(Photo->FenceCheck);
        Photo->FenceCheck.Reset();
        const double GpuReady = FPlatformTime::Seconds();
        if (Photo->State->Cancelled.load())
            return Reject(Photo);
        int32 Pitch = 0, Height = 0;
        uint8* Data = static_cast<uint8*>(Photo->Readback->Lock(Pitch, &Height));
        if (!Data)
            return Reject(Photo);
        const FIntPoint Extent = Photo->Size;
        TArray<FColor> Pixels;
        if (Pitch >= Extent.X && Height >= Extent.Y)
        {
            Pixels.SetNumUninitialized(Extent.X * Extent.Y);
            const uint32 Stride = Pitch * GPixelFormats[Photo->Format].BlockBytes;
            if (!ConvertRAWSurfaceDataToFColor(Photo->Format, Extent.X, Extent.Y, Data, Stride, Pixels.GetData(),
                                               FReadSurfaceDataFlags()))
                Pixels.Reset();
        }
        Photo->Readback->Unlock();
        Photo->Readback.Reset();
        if (Pixels.IsEmpty())
            return Reject(Photo);

        // A shared pool can wait behind compilation or streaming tasks long
        // past the station's deadline. A single short-lived, normal-priority
        // worker performs all PNG and file work off the render thread.
        const double Converted = FPlatformTime::Seconds();
        Photo->Encoder = FThread(
            TEXT("CanopyPhotoWriter"),
            [State = Photo->State, Destination = Photo->Destination, Start = Photo->Start, Extent, GpuReady,
             Converted, Pixels = MoveTemp(Pixels)]() mutable
            {
                const double Running = FPlatformTime::Seconds();
                if (!State->Cancelled.load())
                {
                    for (FColor& Pixel : Pixels)
                        Pixel.A = 255;
                    const FImageView Image(Pixels.GetData(), Extent.X, Extent.Y);
                    TArray64<uint8> Png;
                    const bool Built = FImageUtils::CompressImage(
                        Png, TEXT("png"), Image, static_cast<int32>(EImageCompressionQuality::Uncompressed));
                    const double Encoded = FPlatformTime::Seconds();
                    const bool Saved = Built && Publish(Destination, Png, State->Cancelled);
                    const double End = FPlatformTime::Seconds();
                    UE_LOG(LogTemp, Display,
                           TEXT("Canopy photo GPU=%.2f convert=%.2f wait=%.2f PNG=%.2f write=%.2f total=%.2f ms "
                                "bytes=%lld saved=%d"),
                           (GpuReady - Start) * 1000, (Converted - GpuReady) * 1000, (Running - Converted) * 1000,
                           (Encoded - Running) * 1000, (End - Encoded) * 1000, (End - Start) * 1000,
                           static_cast<long long>(Png.Num()), static_cast<int32>(Saved));
                }
                // FThread may retain the closure until the next request.
                Pixels.Empty();
                State->Finished.store(true);
            });
    }
};

NativePhoto::NativePhoto(UWorld* Space) : Scene(Space), Folder(CaptureFolder()) {}

NativePhoto::~NativePhoto()
{
    if (Pending.IsValid())
        UGameViewportClient::OnViewportRendered().Remove(Pending);
    if (Active.IsValid())
    {
        Active->State->Cancelled.store(true);
        ENQUEUE_RENDER_COMMAND(CanopyCancelPhoto)(
            [Photo = Active.ToSharedRef()](FRHICommandListImmediate& Commands)
            {
                if (Photo->FenceCheck.IsValid())
                {
                    FCoreDelegates::OnEndFrameRT.Remove(Photo->FenceCheck);
                    Photo->Readback->Wait(Commands, Photo->Readback->GetLastCopyGPUMask());
                    Photo->Readback.Reset();
                }
            });
        FRenderCommandFence Fence;
        Fence.BeginFence();
        Fence.Wait();
        Active.Reset();
    }
}

void NativePhoto::Request(const FString& Id)
{
    if (!IsInGameThread() || Folder.IsEmpty() || Pending.IsValid() || Id.Len() != 32)
        return;
    if (Active.IsValid() && !Active->State->Finished.load())
        return;
    Active.Reset();
    for (TCHAR C : Id)
        if (!(C >= '0' && C <= '9') && !(C >= 'a' && C <= 'f'))
            return;

    UGameViewportClient* Client = Scene.IsValid() ? Scene->GetGameViewport() : nullptr;
    if (!Client || !Client->GetGameViewport())
        return;
    const FString Destination = Folder / Id / TEXT("frame.png");
    if (!Available(FPlatformFileManager::Get().GetPlatformFile(), Destination))
        return;
    // FImageUtils can only load its encoder module from the game thread.
    if (!FModuleManager::Get().LoadModule(TEXT("ImageWrapper")))
        return;
    Requested = FPlatformTime::Seconds();
    Pending = UGameViewportClient::OnViewportRendered().AddRaw(this, &NativePhoto::Rendered, Destination);
}

void NativePhoto::Rendered(FViewport* Viewport, FString Destination)
{
    UGameViewportClient* Client = Scene.IsValid() ? Scene->GetGameViewport() : nullptr;
    if (Client && Client->GetGameViewport() != Viewport)
        return;
    UGameViewportClient::OnViewportRendered().Remove(Pending);
    Pending.Reset();
    if (!Client || !Viewport || Viewport->GetSceneHDREnabled())
        return;
    const FIntPoint Size = Viewport->GetRenderTargetTextureSizeXY();
    if (Size.X <= 0 || Size.Y <= 0 || int64(Size.X) * Size.Y > MAX_int32 / int64(sizeof(FColor)))
        return;

    auto Photo = MakeShared<Job, ESPMode::ThreadSafe>();
    Photo->Start = Requested;
    Photo->Destination = MoveTemp(Destination);
    Photo->Size = Size;
    Active = Photo;
    ENQUEUE_RENDER_COMMAND(CanopyCopyPhoto)([Photo, Viewport](FRHICommandListImmediate& Commands)
                                            { Job::Copy(Commands, Viewport, Photo); });
}
} // namespace Canopy
