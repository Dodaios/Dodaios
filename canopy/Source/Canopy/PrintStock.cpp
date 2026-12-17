#include "PrintStock.h"
#include "Async/Async.h"
#include "Engine/Texture2D.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "Misc/ScopeExit.h"
#include "TextureResource.h"
#include "UObject/StrongObjectPtr.h"
#if PLATFORM_WINDOWS
#include "Windows/WindowsHWrapper.h"
#elif PLATFORM_LINUX || PLATFORM_MAC
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#endif
THIRD_PARTY_INCLUDES_START
#include <openssl/sha.h>
THIRD_PARTY_INCLUDES_END

namespace Canopy
{
bool PrintStock::IsKey(const FString& Value, int32 Length)
{
    if (Value.Len() != Length)
        return false;
    for (TCHAR C : Value)
        if (!(C >= 'a' && C <= 'f') && !(C >= '0' && C <= '9'))
            return false;
    return true;
}

namespace
{
constexpr int32 Header = 12;
constexpr int32 MaxEdge = 3840;
constexpr uint32 StockPixels = 3840 * 2160;
constexpr int32 MaxBytes = Header + 4 * StockPixels;

FString PrintFolder()
{
    const TCHAR* Args = FCommandLine::Get();
    FString Path;
    while (FParse::Token(Args, Path, false))
    {
        if (!Path.RemoveFromStart(TEXT("-CanopyPrints=")))
            continue;
        Path.TrimQuotesInline();
        Path.ReplaceInline(TEXT("\\"), TEXT("/"));
        Path.RemoveFromEnd(TEXT("/"));
        if (Path.Len() > 4096 || Path.Contains(TEXT("//")))
            return {};
#if PLATFORM_WINDOWS
        if (Path.Len() <= 3 || !FChar::IsAlpha(Path[0]) || Path[1] != ':' || Path[2] != '/' ||
            Path.Mid(2).Contains(TEXT(":")))
            return {};
#else
        if (Path.Len() <= 1 || Path[0] != '/')
            return {};
#endif
        TArray<FString> Segments;
        Path.ParseIntoArray(Segments, TEXT("/"), true);
        for (const FString& Part : Segments)
            if (Part.EndsWith(TEXT(".")) || Part.EndsWith(TEXT(" ")))
                return {};
        return Path;
    }
    return {};
}

bool ReadPacket(const FString& Folder, const FString& Id, TArray<uint8>& Bytes)
{
    if (Folder.IsEmpty() || !PrintStock::IsKey(Id, 24))
        return false;
    const FString Leaf = Id + TEXT(".cpi");
#if PLATFORM_WINDOWS
    const TCHAR Root[] = {Folder[0], ':', '\\', 0};
    const uint32 Drive = ::GetDriveTypeW(Root);
    if (Drive != DRIVE_FIXED && Drive != DRIVE_REMOVABLE && Drive != DRIVE_RAMDISK)
        return false;
    // Pin each directory without FILE_SHARE_DELETE. Open the link itself if
    // a path component was replaced, and reject it before visiting a child.
    const FString Directory = FString(TEXT("\\\\?\\")) + Folder.Replace(TEXT("/"), TEXT("\\"));
    TArray<HANDLE> Handles;
    ON_SCOPE_EXIT
    {
        for (HANDLE Handle : Handles)
            ::CloseHandle(Handle);
    };
    for (int32 I = 7; I <= Directory.Len(); ++I)
    {
        if (I != Directory.Len() && Directory[I] != '\\')
            continue;
        HANDLE Dir =
            ::CreateFileW(*Directory.Left(I), FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr,
                          OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
        if (Dir == INVALID_HANDLE_VALUE)
            return false;
        Handles.Add(Dir);
        BY_HANDLE_FILE_INFORMATION Info{};
        if (!::GetFileInformationByHandle(Dir, &Info) || !(Info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) ||
            (Info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT))
            return false;
    }
    const FString Expected = Directory + TEXT("\\") + Leaf;
    HANDLE File = ::CreateFileW(*Expected, GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                                FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (File == INVALID_HANDLE_VALUE)
        return false;
    Handles.Add(File);
    BY_HANDLE_FILE_INFORMATION Info{};
    if (::GetFileType(File) != FILE_TYPE_DISK || !::GetFileInformationByHandle(File, &Info) ||
        (Info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) ||
        Info.nNumberOfLinks != 1 || Info.nFileSizeHigh || Info.nFileSizeLow < Header + 4 ||
        Info.nFileSizeLow > MaxBytes)
        return false;
    TArray<TCHAR> Canonical;
    Canonical.SetNumUninitialized(Expected.Len() + 1);
    if (::GetFinalPathNameByHandleW(File, Canonical.GetData(), Canonical.Num(), FILE_NAME_NORMALIZED) !=
            static_cast<DWORD>(Expected.Len()) ||
        !Expected.Equals(Canonical.GetData(), ESearchCase::IgnoreCase))
        return false;
    Bytes.SetNumUninitialized(Info.nFileSizeLow);
    DWORD Count = 0;
    return ::ReadFile(File, Bytes.GetData(), Info.nFileSizeLow, &Count, nullptr) && Count == Info.nFileSizeLow;
#elif PLATFORM_LINUX || PLATFORM_MAC
    int Dir = ::open("/", O_RDONLY | O_CLOEXEC | O_DIRECTORY);
    if (Dir < 0)
        return false;
    ON_SCOPE_EXIT
    {
        ::close(Dir);
    };
    TArray<FString> Segments;
    Folder.ParseIntoArray(Segments, TEXT("/"), true);
    for (const FString& Part : Segments)
    {
        int Next = ::openat(Dir, TCHAR_TO_UTF8(*Part), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_DIRECTORY);
        if (Next < 0)
            return false;
        ::close(Dir);
        Dir = Next;
    }
    const int File = ::openat(Dir, TCHAR_TO_UTF8(*Leaf), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    if (File < 0)
        return false;
    ON_SCOPE_EXIT
    {
        ::close(File);
    };
    struct stat Info{};
    if (::fstat(File, &Info) || !S_ISREG(Info.st_mode) || Info.st_nlink != 1 || Info.st_size < Header + 4 ||
        Info.st_size > MaxBytes)
        return false;
    // POSIX off_t is wider than TArray's index. The size cap above fits int32.
    Bytes.SetNumUninitialized(static_cast<int32>(Info.st_size));
    for (int32 Read = 0; Read < Bytes.Num();)
    {
        const auto Count = ::read(File, Bytes.GetData() + Read, Bytes.Num() - Read);
        if (Count <= 0)
            return false;
        Read += static_cast<int32>(Count);
    }
    return !::fstat(File, &Info) && Info.st_size == Bytes.Num() && Info.st_nlink == 1;
#else
    return false;
#endif
}

struct Level
{
    int32 W, H;
    TArray<FColor> Colors;
};
using Image = TArray<Level>;

// Average in linear light. Include the last column/row of odd-sized originals.
Level Smaller(const Level& Source)
{
    Level Target{FMath::Max(1, Source.W / 2), FMath::Max(1, Source.H / 2), {}};
    Target.Colors.SetNumUninitialized(Target.W * Target.H);
    for (int32 Y = 0; Y < Target.H; ++Y)
        for (int32 X = 0; X < Target.W; ++X)
        {
            const int32 Right = (X + 1) * Source.W / Target.W;
            const int32 Bottom = (Y + 1) * Source.H / Target.H;
            FLinearColor Sum = FLinearColor::Transparent;
            for (int32 J = Y * 2; J < Bottom; ++J)
                for (int32 I = X * 2; I < Right; ++I)
                    Sum += FLinearColor::FromSRGBColor(Source.Colors[J * Source.W + I]);
            Target.Colors[Y * Target.W + X] = (Sum / Sum.A).ToFColorSRGB();
        }
    return Target;
}

Image Decode(const FString& Folder, const FString& Id)
{
    TArray<uint8> Bytes;
    if (!ReadPacket(Folder, Id, Bytes) || FMemory::Memcmp(Bytes.GetData(), "CPI1", 4))
        return {};
    auto Read32 = [&Bytes](int32 At)
    {
        return uint32(Bytes[At]) | (uint32(Bytes[At + 1]) << 8) | (uint32(Bytes[At + 2]) << 16) |
               (uint32(Bytes[At + 3]) << 24);
    };
    const uint32 W = Read32(4), H = Read32(8);
    if (!W || !H || W > MaxEdge || H > MaxEdge || W * H > StockPixels || uint32(Bytes.Num()) != Header + 4 * W * H)
        return {};
    uint8 Digest[SHA256_DIGEST_LENGTH];
    if (!::SHA256(Bytes.GetData(), Bytes.Num(), Digest) ||
        !Id.Equals(BytesToHex(Digest, 12), ESearchCase::IgnoreCase))
        return {};
    // The station composites transparency onto stock before transmission.
    // BGRA stays byte-identical at full resolution, without codec or metadata.
    for (int32 I = Header + 3; I < Bytes.Num(); I += 4)
        if (Bytes[I] != 255)
            return {};
    Image Mips;
    Level& Top = Mips.AddDefaulted_GetRef();
    Top.W = W;
    Top.H = H;
    Top.Colors.SetNumUninitialized(W * H);
    FMemory::Memcpy(Top.Colors.GetData(), Bytes.GetData() + Header, Bytes.Num() - Header);
    Bytes.Empty();
    while (Mips.Last().W > 1 || Mips.Last().H > 1)
        Mips.Add(Smaller(Mips.Last()));
    return Mips;
}

UTexture2D* Upload(const Image& Mips)
{
    if (Mips.IsEmpty())
        return nullptr;
    auto* Texture = UTexture2D::CreateTransient(Mips[0].W, Mips[0].H, PF_B8G8R8A8);
    if (!Texture)
        return nullptr;
    Texture->NeverStream = true;
    Texture->SRGB = true;
    Texture->Filter = TF_Trilinear;
    Texture->AddressX = Texture->AddressY = TA_Clamp;
    auto& Dest = Texture->GetPlatformData()->Mips;
    for (int32 I = 0; I < Mips.Num(); ++I)
    {
        const auto& Source = Mips[I];
        if (I)
            Dest.Add(new FTexture2DMipMap(Source.W, Source.H, 1));
        auto& Bulk = Dest[I].BulkData;
        const int64 Size = int64(Source.Colors.Num()) * sizeof(FColor);
        Bulk.Lock(LOCK_READ_WRITE);
        FMemory::Memcpy(Bulk.Realloc(Size), Source.Colors.GetData(), Size);
        Bulk.Unlock();
    }
    Texture->UpdateResource();
    return Texture;
}
} // namespace

struct PrintStock::Spool
{
    FString Folder = PrintFolder();
    TArray<FString> Wanted;
    TMap<FString, TStrongObjectPtr<UTexture2D>> Loaded;
    TFuture<Image> Pending;
    FString Reading;
};

PrintStock::PrintStock() : State(MakeUnique<Spool>()) {}
PrintStock::~PrintStock()
{
    if (State->Pending.IsValid())
        State->Pending.Wait();
}

void PrintStock::Select(const TArray<FString>& Ids)
{
    State->Wanted = Ids;
    for (auto It = State->Loaded.CreateIterator(); It; ++It)
        if (!Ids.Contains(It.Key()))
            It.RemoveCurrent();
}

bool PrintStock::Advance()
{
    // Serialize reads and texture creation. A district switch can discard a
    // pending result safely because the worker captures only immutable strings.
    bool Changed = false;
    if (State->Pending.IsValid())
    {
        if (!State->Pending.IsReady())
            return false;
        const Image Result = State->Pending.Consume();
        if (State->Wanted.Contains(State->Reading))
        {
            State->Loaded.FindOrAdd(State->Reading).Reset(Upload(Result));
            Changed = true;
        }
        State->Reading.Reset();
    }
    for (const FString& Id : State->Wanted)
        if (!State->Loaded.Contains(Id))
        {
            State->Reading = Id;
            State->Pending =
                Async(EAsyncExecution::Thread, [Folder = State->Folder, Id] { return Decode(Folder, Id); });
            break;
        }
    return Changed;
}

UTexture2D* PrintStock::Find(const FString& Id) const
{
    const auto* Entry = State->Loaded.Find(Id);
    return Entry ? Entry->Get() : nullptr;
}

bool PrintStock::Failed(const FString& Id) const
{
    return State->Loaded.Contains(Id) && !Find(Id);
}
} // namespace Canopy
