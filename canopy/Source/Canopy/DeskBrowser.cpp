#include "DeskBrowser.h"

#include "Engine/TextureRenderTarget2D.h"
#include "Framework/Application/SlateApplication.h"
#include "HAL/FileManager.h"
#include "HAL/PlatformTime.h"
#include "IWebBrowserDialog.h"
#include "IWebBrowserSingleton.h"
#include "IWebBrowserWindow.h"
#include "Misc/App.h"
#include "Misc/Base64.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "RenderCommandFence.h"
#include "RenderGraphBuilder.h"
#include "RenderGraphUtils.h"
#include "RenderingThread.h"
#include "Slate/WidgetRenderer.h"
#include "TextureResource.h"
#include "Textures/SlateShaderResource.h"
#include "UObject/StrongObjectPtr.h"
#include "WebBrowserModule.h"
#include "WebBrowserViewport.h"
#include "Widgets/SViewport.h"

namespace Canopy
{
namespace
{
constexpr TCHAR DeskOrigin[] = TEXT("https://desk.canopy.invalid/");
constexpr int32 BrowserRate = 20;
constexpr double RetrySeconds = 1.65;
constexpr int32 MaxRetries = 4;
constexpr int32 MaxProjection = 128 * 1024;
constexpr int64 MaxDocument = 32 * 1024 * 1024;

// This origin exists only in CEF's request interceptor. Never navigate the
// in-world monitors to a web service, including a signed-in local desktop.
bool LoadDesk(FString& Document)
{
    const FString Path = FPaths::ProjectContentDir() / TEXT("Studio/Desk.html");
    const int64 Size = IFileManager::Get().FileSize(*Path);
    if (Size < 256 || Size > MaxDocument || !FFileHelper::LoadFileToString(Document, *Path))
        return false;
    const int32 Script = Document.Find(TEXT("<script"));
    if (Script <= 0)
        return false;
    const FString Head = Document.Left(FMath::Min(Script, 8192));
    return Head.Contains(TEXT("Content-Security-Policy")) && Head.Contains(TEXT("default-src")) &&
           Head.Contains(TEXT("sha256-")) && Document.Contains(TEXT("canopyProject"), ESearchCase::CaseSensitive);
}

void Isolate(IWebBrowserWindow& Window)
{
    Window.SetSupportsMouseWheel(false);
    Window.OnBeforeBrowse().BindLambda(
        [First = true](const FString& Url, const FWebNavigationRequest& Request) mutable
        {
            if (First && !Request.bIsRedirect && Request.bIsMainFrame &&
                Url.Equals(DeskOrigin, ESearchCase::CaseSensitive))
            {
                First = false;
                return false;
            }
            return true;
        });
    Window.OnBeforePopup().BindLambda([](FString, FString) { return true; });
    Window.OnSuppressContextMenu().BindLambda([] { return true; });
    Window.OnShowDialog().BindLambda([](const TWeakPtr<IWebBrowserDialog>&)
                                     { return EWebBrowserDialogEventResponse::Ignore; });
    // ContentsToLoad is consumed before OnLoadUrl. Intercept subsequent
    // requests with a non-empty local body so the request cannot fall through.
    // Font and icon data are inline and governed by the document CSP.
    Window.OnLoadUrl().BindLambda(
        [](const FString&, const FString& Url, FString& Body)
        {
            if (Url.StartsWith(TEXT("data:")))
                return false;
            Body = TEXT(" ");
            return true;
        });
}
} // namespace

struct DeskBrowser::FState
{
    TSharedPtr<IWebBrowserWindow> Window;
    TSharedPtr<FWebBrowserViewport> Viewport;
    TSharedPtr<SViewport> Widget;
    TStrongObjectPtr<UTextureRenderTarget2D> Raw, Target;
    FWidgetRenderer* Renderer = nullptr;
    FRenderCommandFence Submitted;
    FDelegateHandle TitleEvent, PaintEvent;
    FString Context, Authority, Projection, AwaitedTitle;
    int32 Seat = INDEX_NONE;
    uint64 Scope = 0, SubmittedScope = 0;
    uint64 Revision = 0, Sent = 0, Epoch = 0;
    uint64 Paints = 0, After = 0, Drawn = 0, Published = 0;
    double SentAt = 0., LastDraw = 0., ClockAt = -1., ClockRate = -1.;
    int32 Retries = 0;
    bool Started = false, Disabled = false, Acknowledged = false, Rendering = false, Visible = false;

    ~FState() { Close(); }

    void Close()
    {
        Visible = false;
        Widget.Reset();
        Viewport.Reset();
        if (Window)
        {
            Window->OnTitleChanged().Remove(TitleEvent);
            Window->OnNeedsRedraw().Remove(PaintEvent);
            if (Window->IsValid() && !Window->IsClosing())
                Window->CloseBrowser(true, false);
            Window.Reset();
        }
        if (Renderer)
        {
            BeginCleanup(Renderer);
            Renderer = nullptr;
        }
        Raw.Reset();
        Target.Reset();
        if (!Context.IsEmpty() && !IsEngineExitRequested() && IWebBrowserModule::IsAvailable())
        {
            auto* Service = IWebBrowserModule::Get().GetSingleton();
            if (Service && !Service->IsShuttingDown())
                Service->UnregisterContext(Context);
        }
        Context.Reset();
    }

    bool Open()
    {
        if (!FApp::CanEverRender() || IsRunningCommandlet() || !FSlateApplication::IsInitialized())
            return false;
        FCreateBrowserWindowSettings Settings;
        FString Document;
        if (!LoadDesk(Document))
        {
            UE_LOG(LogTemp, Warning, TEXT("Canopy desk: missing or invalid offline application"));
            return false;
        }
        auto& Module = IWebBrowserModule::Get();
        auto* Service = Module.IsWebModuleAvailable() ? Module.GetSingleton() : nullptr;
        if (!Service || Service->IsShuttingDown())
            return false;
        Context = TEXT("CanopyDesk_") + FGuid::NewGuid().ToString(EGuidFormats::Digits);
        Settings.Context.Emplace(Context);
        Settings.Context->CookieStorageLocation.Reset();
        Settings.Context->bPersistSessionCookies = false;
        Settings.InitialURL = DeskOrigin;
        Settings.ContentsToLoad.Emplace(MoveTemp(Document));
        Settings.bJSBindingsInMainFrameOnly = true;
        Settings.bInterceptLoadRequests = true;
        Settings.bShowErrorMessage = false;
        Settings.bThumbMouseButtonNavigation = false;
        Settings.bUseTransparency = false;
        Settings.BrowserFrameRate = BrowserRate;
        Settings.BackgroundColor = FColor(17, 18, 19, 255);
        Window = Service->CreateBrowserWindow(Settings);
        if (!Window)
            return false;
        Isolate(*Window);
        TitleEvent = Window->OnTitleChanged().AddLambda(
            [this](FString Title)
            {
                if (!AwaitedTitle.IsEmpty() && Title.Equals(AwaitedTitle, ESearchCase::CaseSensitive))
                {
                    Acknowledged = true;
                    After = Paints;
                }
            });
        PaintEvent = Window->OnNeedsRedraw().AddLambda([this] { ++Paints; });
        // SViewport holds a weak interface. Keep both objects for the lifetime
        // of the browser and never attach a native window, input or bindings.
        Viewport = MakeShared<FWebBrowserViewport>(Window, false);
        Widget =
            SNew(SViewport).EnableGammaCorrection(false).EnableBlending(false).IgnoreTextureAlpha(true).Visibility(
                EVisibility::HitTestInvisible);
        Widget->SetViewportInterface(Viewport.ToSharedRef());
        Window->SetViewportSize(DeskBrowser::Extent());
        UE_LOG(LogTemp, Display, TEXT("Canopy desk: local windowless renderer initialized"));
        return true;
    }

    void Revoke()
    {
        ++Scope;
        Visible = false;
        Acknowledged = false;
        AwaitedTitle.Reset();
        Authority.Empty();
        Projection.Empty();
        Seat = INDEX_NONE;
        Retries = 0;
        ++Revision;
        // A previously submitted draw has the old scope and cannot be
        // published when its fence retires. Clear the scratch texture, too.
        if (Raw.IsValid())
            Raw->UpdateResourceImmediate(true);
        if (Target.IsValid())
            Target->UpdateResourceImmediate(true);
    }

    void Send(double Now)
    {
        ++Epoch;
        Sent = Revision;
        SentAt = Now;
        Acknowledged = false;
        AwaitedTitle = FString::Printf(TEXT("canopy:%llu"), Epoch);
        const FString Encoded = Seat == INDEX_NONE ? TEXT("bnVsbA==") : FBase64::Encode(Projection);
        // Only a decimal serial and the UTF-8 data envelope enter script
        // source. The offline app interprets the projection as JSON.
        Window->ExecuteJavascript(
            FString::Printf(TEXT("window.canopyProject&&window.canopyProject(%llu,'%s');"), Epoch, *Encoded));
    }

    bool Draw(double Now)
    {
        const auto Size = DeskBrowser::Extent();
        const auto* Resource = Window->GetTexture(false);
        if (!Resource || !Resource->IsResourceValid() || Resource->GetWidth() != uint32(Size.X) ||
            Resource->GetHeight() != uint32(Size.Y))
            return false;
        if (!Renderer)
            Renderer = new FWidgetRenderer(false, true);
        if (!Raw.IsValid())
        {
            Raw.Reset(FWidgetRenderer::CreateTargetFor(FVector2D(Size), TF_Bilinear, false));
            if (!Raw.IsValid())
                return false;
        }
        if (!Target.IsValid())
        {
            Target.Reset(NewObject<UTextureRenderTarget2D>(GetTransientPackage(), NAME_None, RF_Transient));
            Target->Filter = TF_Bilinear;
            Target->AddressX = Target->AddressY = TA_Clamp;
            Target->ClearColor = FLinearColor::Black;
            Target->SRGB = true;
            Target->InitCustomFormat(Size.X, Size.Y, Raw->GetFormat(), false);
            Target->UpdateResourceImmediate(true);
        }
        auto* Source = Raw->GameThread_GetRenderTargetResource();
        auto* Destination = Target->GameThread_GetRenderTargetResource();
        if (!Source || !Destination)
            return false;
        Renderer->DrawWidget(Raw.Get(), Widget.ToSharedRef(), FVector2D(Size),
                             float(FMath::Clamp(Now - LastDraw, .001, .2)), false);
        // CEF supplies sRGB bytes in a shared BGRA texture with no sRGB flag.
        // Keep those bytes intact through Slate, then sample the copy through
        // an sRGB view. A power curve alone would lose the dark UI dividers.
        ENQUEUE_RENDER_COMMAND(CanopyDeskColor)(
            [Source, Destination](FRHICommandListImmediate& Commands)
            {
                FRDGBuilder Graph(Commands);
                auto* Input = RegisterExternalTexture(Graph, Source->GetRenderTargetTexture(), TEXT("CanopyDeskRaw"));
                auto* Output =
                    RegisterExternalTexture(Graph, Destination->GetRenderTargetTexture(), TEXT("CanopyDeskSRGB"));
                AddCopyTexturePass(Graph, Input, Output);
                Graph.Execute();
            });
        Submitted.BeginFence();
        Rendering = true;
        SubmittedScope = Scope;
        LastDraw = Now;
        Drawn = Paints;
        return true;
    }

    void Advance()
    {
        if (Disabled || IsEngineExitRequested())
            return;
        if (!Started)
        {
            Started = true;
            if (!Open())
            {
                Disabled = true;
                Close();
                UE_LOG(LogTemp, Warning, TEXT("Canopy desk: local renderer unavailable"));
                return;
            }
        }
        if (!Window->IsValid() || Window->IsClosing() ||
            Window->GetDocumentLoadingState() == EWebBrowserDocumentState::Error)
        {
            Disabled = true;
            Close();
            UE_LOG(LogTemp, Warning, TEXT("Canopy desk: offline document closed or failed"));
            return;
        }
        // CEF uses the viewport tick as its visibility signal, even with no
        // visible slate window. Keep this independent of scene time and input.
        Window->SetViewportSize(DeskBrowser::Extent());
        if (!Window->IsInitialized() || Window->GetDocumentLoadingState() != EWebBrowserDocumentState::Completed ||
            !Window->GetUrl().Equals(DeskOrigin, ESearchCase::CaseSensitive))
        {
            if (Visible || !AwaitedTitle.IsEmpty() || Rendering)
            {
                ++Scope;
                Visible = false;
                Sent = 0;
                AwaitedTitle.Reset();
                Acknowledged = false;
            }
            return;
        }
        const double Now = FPlatformTime::Seconds();
        if (Rendering && Submitted.IsFenceComplete())
        {
            Rendering = false;
            if (SubmittedScope == Scope && Seat != INDEX_NONE)
            {
                Visible = true;
                ++Published;
                if (Published == 1)
                    UE_LOG(LogTemp, Display, TEXT("Canopy desk: first authorized atlas submitted"));
            }
        }
        // Keep only the newest pending projection during a turn. A new
        // authority bypasses the queue by revoking its predecessor immediately.
        if (AwaitedTitle.IsEmpty() && Sent != Revision)
            Send(Now);
        // An update for the same desk and turn replaces only its next step. The
        // current one stays in motion while the page prepares the update.
        if (!AwaitedTitle.IsEmpty() && !Acknowledged && Visible && !Rendering && Paints != Drawn &&
            Now - LastDraw >= .95 / BrowserRate)
            Draw(Now);
        if (!AwaitedTitle.IsEmpty())
        {
            // The page acknowledges after commit, then flips an innocuous
            // corner pixel. An old paint or a title alone cannot grant access.
            if (Acknowledged && Paints > After && !Rendering)
            {
                if (Seat == INDEX_NONE || Draw(Now))
                {
                    AwaitedTitle.Reset();
                    Acknowledged = false;
                    Retries = 0;
                }
            }
            if (!AwaitedTitle.IsEmpty() && Now - SentAt >= RetrySeconds)
            {
                if (++Retries > MaxRetries)
                {
                    Disabled = true;
                    Close();
                    UE_LOG(LogTemp, Warning, TEXT("Canopy desk: no acknowledged paint from offline app"));
                }
                else
                    Send(Now);
            }
            return;
        }
        if (Visible && !Rendering && Paints != Drawn && Now - LastDraw >= .95 / BrowserRate)
            Draw(Now);
    }
};

DeskBrowser::DeskBrowser() : State(MakeUnique<FState>()) {}
DeskBrowser::~DeskBrowser() = default;

void DeskBrowser::Project(int32 Seat, const FString& Receipt, const FString& Json)
{
    if (Seat < 0 || Seat >= 38 || Receipt.IsEmpty() || Receipt.Len() > 256 || Json.IsEmpty() ||
        Json.Len() > MaxProjection || State->Disabled)
    {
        Clear();
        return;
    }
    if (State->Seat != Seat || !State->Authority.Equals(Receipt, ESearchCase::CaseSensitive))
    {
        State->Revoke();
        State->Seat = Seat;
        State->Authority = Receipt;
    }
    if (!State->Projection.Equals(Json, ESearchCase::CaseSensitive))
    {
        State->Projection = Json;
        ++State->Revision;
    }
}

void DeskBrowser::Clear()
{
    if (State->Seat != INDEX_NONE)
        State->Revoke();
}

void DeskBrowser::Tick()
{
    State->Advance();
}

void DeskBrowser::Clock(double Seconds, double Rate)
{
    if (!State->Window || State->Disabled || !State->Window->IsInitialized() ||
        State->Window->GetDocumentLoadingState() != EWebBrowserDocumentState::Completed)
        return;
    const double Now = FPlatformTime::Seconds();
    if (Now - State->ClockAt < .25 && FMath::IsNearlyEqual(Rate, State->ClockRate, .001))
        return;
    State->ClockAt = Now;
    State->ClockRate = Rate;
    State->Window->ExecuteJavascript(
        FString::Printf(TEXT("window.canopyClock&&window.canopyClock(%.4f,%.3f);"), Seconds, Rate));
}

UTextureRenderTarget2D* DeskBrowser::Atlas() const
{
    return State->Visible && State->Seat != INDEX_NONE ? State->Target.Get() : nullptr;
}

uint64 DeskBrowser::Serial() const
{
    return State->Published;
}

bool DeskBrowser::Active() const
{
    return Atlas() != nullptr;
}
} // namespace Canopy
