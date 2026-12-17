#include "Monitors.h"
#include "DeskBrowser.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "DeskMotion.h"
#include "Film.h"
#include "MonitorFeed.h"

#include "Dom/JsonObject.h"
#include "Engine/Canvas.h"
#include "Engine/CanvasRenderTarget2D.h"
#include "Engine/Texture2D.h"
#include "Engine/TextureRenderTarget2D.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "Kismet/KismetRenderingLibrary.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Misc/App.h"
#include "ProceduralMeshComponent.h"
#include "UObject/Package.h"
#include "UObject/StrongObjectPtr.h"

namespace Canopy
{
namespace
{
using MonitorFeed::FEdit;
using MonitorFeed::Field;
using MonitorFeed::FObject;
using MonitorFeed::FReceipt;
using MonitorFeed::StateKeys;

enum class EDeskPanel : uint8
{
    Editor,
    Files,
    Actions
};

constexpr int32 ReplaySteps = 28;
constexpr int32 RefreshHz = 16;

const FLinearColor Room = FLinearColor::FromSRGBColor(FColor(17, 18, 19));

struct FDeskProduct
{
    TStrongObjectPtr<UMaterialInstanceDynamic> Surface;
    TWeakObjectPtr<UTexture> Source;
    FString Format;
    int32 Triangles = 0;
    FIntPoint Pixels = FIntPoint::ZeroValue;

    bool IsPaper() const { return Pixels.X > 0 && Pixels.Y > 0; }
};

// The wall contains only public Dev shell components. Each group occupies
// 558 x 162 atlas pixels. Slot 38 is the clean spare desk.
constexpr int32 EmptyDesk = 38;

struct FPanel
{
    int32 Seat = INDEX_NONE;
    FVector Center = FVector::ZeroVector;
    FVector Normal = FVector::RightVector;
    float Aspect = 16.f / 9.f;
    float Radius = 0.f;
    TWeakObjectPtr<UMaterialInstanceDynamic> Material;
    EDeskPanel Role = EDeskPanel::Editor;
    bool bDirty = true;
    bool bHiRes = false;
    bool bHasExcerpt = false;
    int32 LastFrame = INDEX_NONE;
    int32 LastTile = -2;
    uint64 LastAtlas = 0;
    double ReplayStart = -1.;
    TWeakObjectPtr<UMaterialInstanceDynamic> LastViewport;
    TWeakObjectPtr<UProceduralMeshComponent> Mesh;
    TStrongObjectPtr<UCanvasRenderTarget2D> Target;

    FIntPoint Dimensions(bool bFocus) const
    {
        const int32 Height = bFocus ? 1152 : 162;
        return FIntPoint(FMath::RoundToInt(Height * Aspect), Height);
    }

    bool Paint(UWorld* World, int32 AnimationFrame, bool bFocus, const FDeskProduct* Viewport,
               UTextureRenderTarget2D* Atlas, uint64 AtlasRevision, int32 Tile)
    {
        if (!Mesh.IsValid() || !Target.IsValid())
            return false;
        // Wipe a revoked projection before resizing. A slow GPU must never
        // present an old user's front buffer on a replacement seat.
        const bool Preview = Tile == INDEX_NONE && Atlas;
        const bool Resized = bHiRes != bFocus && !(bHasExcerpt && !Preview);
        if (Resized)
        {
            const FIntPoint Pixels = Dimensions(bFocus);
            Target->InitCustomFormat(Pixels.X, Pixels.Y, bFocus ? PF_FloatRGBA : PF_B8G8R8A8, true);
            bHiRes = bFocus;
        }
        if (!Atlas)
        {
            Target->UpdateResourceImmediate(true);
            LastAtlas = 0;
            LastTile = -2;
            LastViewport.Reset();
            bHasExcerpt = false;
            bDirty = Resized;
            return true;
        }

        UCanvas* Canvas = nullptr;
        FVector2D Size;
        FDrawToRenderTargetContext Context;
        UKismetRenderingLibrary::BeginDrawCanvasToRenderTarget(World, Target.Get(), Canvas, Size, Context);
        if (!Canvas)
        {
            Mesh->SetVisibility(false);
            bDirty = true;
            return false;
        }
        const bool Large = Tile == INDEX_NONE;
        const double Left = Role == EDeskPanel::Files ? 0. : Role == EDeskPanel::Editor ? 960. : 3008.;
        const double Span = Role == EDeskPanel::Editor ? 2048. : 960.;
        constexpr double Ratio = 162. / 1152.;
        const double X = Large ? Left : 2 + (Tile % 7) * 562 + Left * Ratio;
        const double Y = Large ? 0. : 2 + (Tile / 7) * 166;
        const double Width = Large ? Span : Span * Ratio;
        const double Height = Large ? 1152. : 162.;
        Canvas->K2_DrawTexture(Atlas, FVector2D::ZeroVector, Size, FVector2D(X / 3968., Y / 1152.),
                               FVector2D(Width / 3968., Height / 1152.), FLinearColor::White, BLEND_Opaque, 0.f,
                               FVector2D::ZeroVector);
        if (Large && Viewport && Role == EDeskPanel::Actions)
        {
            // Reserve this exact inset for the real CAD camera or press stock.
            const FVector2D Scale(Size.X / 600., Size.Y / 720.);
            Canvas->K2_DrawMaterial(Viewport->Surface.Get(), FVector2D(20., 92.) * Scale,
                                    FVector2D(560., 315.) * Scale, FVector2D::ZeroVector);
        }
        UKismetRenderingLibrary::EndDrawCanvasToRenderTarget(World, Context);
        Target->UpdateResourceImmediate(false);
        if (!Mesh->IsVisible())
            Mesh->SetVisibility(true);
        bDirty = Resized;
        bHasExcerpt = Preview;
        LastFrame = AnimationFrame;
        LastTile = Tile;
        LastAtlas = AtlasRevision;
        LastViewport = Viewport ? Viewport->Surface.Get() : nullptr;
        return true;
    }
};
} // namespace

struct Monitors::FState
{
    TWeakObjectPtr<UWorld> World;
    TWeakObjectPtr<AActor> Owner;
    TStrongObjectPtr<UMaterialInterface> Base;
    TArray<FPanel> Panels;
    TMap<int32, FReceipt> Seats;
    FObject Words;
    TStrongObjectPtr<UCanvasRenderTarget2D> Wall;
    FString OnWall[EmptyDesk], Pending[EmptyDesk];
    bool WallDirty = true, WaitingForWall = false;
    double WallNext = 0.;
    uint64 WallSerial = 0, Requested = 0;
    int32 Previous = INDEX_NONE;
    bool bRevoked = false;
    int32 ModelSeat = INDEX_NONE;
    FString ModelReceipt;
    TStrongObjectPtr<UMaterialInterface> ViewBase;
    FDeskProduct Product;
    DeskBrowser& Desktop;
    uint32 Scope = 0;
    FString Grant;
    int32 DeskSeat = INDEX_NONE;
    int32 PriorStep = INDEX_NONE;
    bool bRefresh = true;
    float Brightness = -1.f;

    FState(UWorld* InWorld, AActor* InOwner, UMaterialInterface* InBase, UMaterialInterface* InViewBase,
           DeskBrowser& InDesktop)
        : World(InWorld), Owner(InOwner), Base(InBase), ViewBase(InViewBase), Desktop(InDesktop)
    {
        // A dynamic instance cannot parent another dynamic instance. Use
        // the compiled surface exactly as the publication desk does.
        if (auto* Shared = Cast<UMaterialInstanceDynamic>(InViewBase))
            ViewBase.Reset(Shared->Parent.Get());
        Panels.Reserve(3 * 38);
        Seats.Reserve(40);
    }

    // The shared wide view contains no source, project path, terminal,
    // image, account or model. Keep it in a different GPU allocation, so
    // clearing a private editor cannot expose that editor elsewhere.
    void PublicSheet()
    {
        const double Now = FPlatformTime::Seconds();
        if (DeskSeat >= 0)
        {
            Desktop.Clear();
            DeskSeat = INDEX_NONE;
            Grant.Empty();
            PriorStep = INDEX_NONE;
            WallNext = 0.;
        }
        if (!WaitingForWall && WallDirty && Words && Now >= WallNext)
        {
            auto View = MakeShared<FJsonObject>();
            View->SetBoolField(TEXT("wall"), true);
            View->SetStringField(TEXT("lang"), Field(Words, TEXT("language"), 2));
            View->SetObjectField(TEXT("words"), Words);
            TArray<TSharedPtr<FJsonValue>> Rows;
            for (int32 I = 0; I < EmptyDesk; ++I)
            {
                const FReceipt* Actor = Seats.Find(I);
                Pending[I].Empty();
                if (!Actor || Actor->Id.IsEmpty() || Actor->Receipt.IsEmpty())
                {
                    Rows.Add(MakeShared<FJsonValueNull>());
                    continue;
                }
                Pending[I] = Actor->Id + Actor->Receipt;
                auto Row = MakeShared<FJsonObject>();
                Row->SetNumberField(TEXT("seat"), I);
                Row->SetStringField(TEXT("label"), Actor->Label);
                Row->SetStringField(TEXT("runner"), Actor->Runner);
                Row->SetStringField(TEXT("state"), Actor->StatusKey);
                Row->SetStringField(TEXT("activity"), Actor->Activity);
                Row->SetBoolField(TEXT("running"), Actor->StatusKey == TEXT("running"));
                Row->SetNumberField(TEXT("files"), Actor->Files);
                Row->SetNumberField(TEXT("passed"), Actor->Passed);
                Row->SetNumberField(TEXT("failed"), Actor->Failed);
                Rows.Add(MakeShared<FJsonValueObject>(Row));
            }
            View->SetArrayField(TEXT("seats"), MoveTemp(Rows));
            FString Data;
            auto Writer = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Data);
            if (FJsonSerializer::Serialize(View, Writer))
            {
                Desktop.Project(0, FString::Printf(TEXT("roster:%llu"), ++Requested), Data);
                WaitingForWall = true;
                WallDirty = false;
                WallNext = Now + 1.6;
            }
        }
        Desktop.Tick();
        auto* Atlas = Desktop.Atlas();
        if (!WaitingForWall || !Atlas || !World.IsValid())
            return;
        if (!Wall.IsValid())
        {
            const auto Size = DeskBrowser::Extent();
            Wall.Reset(NewObject<UCanvasRenderTarget2D>(GetTransientPackage(), NAME_None, RF_Transient));
            Wall->ClearColor = Room;
            Wall->TargetGamma = 1.f;
            Wall->Filter = TF_Bilinear;
            Wall->AddressX = Wall->AddressY = TA_Clamp;
            Wall->InitCustomFormat(Size.X, Size.Y, PF_FloatRGBA, true);
        }
        UCanvas* Canvas = nullptr;
        FVector2D Size;
        FDrawToRenderTargetContext Context;
        UKismetRenderingLibrary::BeginDrawCanvasToRenderTarget(World.Get(), Wall.Get(), Canvas, Size, Context);
        if (!Canvas)
            return;
        Canvas->K2_DrawTexture(Atlas, FVector2D::ZeroVector, Size, FVector2D::ZeroVector, FVector2D(1., 1.),
                               FLinearColor::White, BLEND_Opaque, 0.f, FVector2D::ZeroVector);
        UKismetRenderingLibrary::EndDrawCanvasToRenderTarget(World.Get(), Context);
        Wall->UpdateResourceImmediate(false);
        for (int32 I = 0; I < EmptyDesk; ++I)
            OnWall[I] = MoveTemp(Pending[I]);
        WaitingForWall = false;
        ++WallSerial;
        if (WallSerial == 1)
            UE_LOG(LogTemp, Display, TEXT("Canopy desk: public workstation sheet ready"));
    }

    // A seat can receive only the public fields already projected by
    // MonitorFeed, plus the current explicitly exposed excerpt. Raw host
    // events, session identifiers and file-system locations stay outside CEF.
    void Present(int32 Seat, int32 Step)
    {
        const FReceipt* Actor = Seats.Find(Seat);
        if (!Actor || !Words || (Seat == Previous && bRevoked))
        {
            PublicSheet();
            return;
        }
        if (WaitingForWall)
        {
            WallDirty = true;
            WaitingForWall = false;
        }
        const auto& Edit = Actor->Edit;
        const bool ShowEdit = !Actor->Id.IsEmpty() && !Edit.Lines.IsEmpty() && Seat == Previous;
        const bool ShowProduct = ModelSeat == Seat && Seat == Previous && !Actor->Receipt.IsEmpty() &&
                                 ModelReceipt == Actor->Receipt && Product.Surface.IsValid();
        const FString Auth = Actor->Id + TEXT("/") + Actor->Receipt + (ShowEdit ? TEXT("/editor") : TEXT("/desk")) +
                             (ShowProduct ? TEXT("/product") : TEXT("/logs"));
        if (Seat != DeskSeat || !Grant.Equals(Auth, ESearchCase::CaseSensitive))
        {
            ++Scope;
            DeskSeat = Seat;
            Grant = Auth;
            bRefresh = true;
        }
        if (!bRefresh && PriorStep == Step)
        {
            Desktop.Tick();
            return;
        }
        TSharedRef<FJsonObject> View = MakeShared<FJsonObject>();
        View->SetStringField(TEXT("lang"), Field(Words, TEXT("language"), 2));
        View->SetObjectField(TEXT("words"), Words);
        View->SetNumberField(TEXT("scope"), Scope);
        View->SetNumberField(TEXT("seat"), Seat);
        View->SetStringField(TEXT("label"), Actor->Label);
        View->SetStringField(TEXT("badge"), Actor->Badge);
        View->SetStringField(TEXT("runner"), Actor->Runner);
        View->SetStringField(TEXT("project"), Actor->Project);
        View->SetStringField(TEXT("partner"), Actor->Partner);
        View->SetStringField(TEXT("state"), Actor->StatusKey);
        View->SetStringField(TEXT("activity"), Actor->Activity);
        View->SetBoolField(TEXT("running"), Actor->StatusKey == TEXT("running"));
        View->SetNumberField(TEXT("files"), Actor->Files);
        View->SetNumberField(TEXT("passed"), Actor->Passed);
        View->SetNumberField(TEXT("failed"), Actor->Failed);
        View->SetStringField(TEXT("shell"), Actor->Shell);
        View->SetStringField(TEXT("shellState"), Actor->ShellState);
        TArray<TSharedPtr<FJsonValue>> Rows;
        for (const auto& Item : Actor->Recent)
        {
            auto Row = MakeShared<FJsonObject>();
            Row->SetStringField(TEXT("phase"), Item.Phase);
            Row->SetStringField(TEXT("stamp"), Item.Stamp);
            Row->SetStringField(TEXT("result"), Item.Result);
            Rows.Add(MakeShared<FJsonValueObject>(Row));
        }
        View->SetArrayField(TEXT("recent"), MoveTemp(Rows));
        if (Seat == Previous && !Actor->Commands.IsEmpty())
        {
            TArray<TSharedPtr<FJsonValue>> History;
            for (const auto& Entry : Actor->Commands)
            {
                auto Row = MakeShared<FJsonObject>();
                Row->SetStringField(TEXT("label"), Entry.Program);
                Row->SetStringField(TEXT("state"), Entry.State);
                Row->SetStringField(TEXT("stamp"), Entry.Stamp);
                if (Entry.Exit.IsSet())
                    Row->SetNumberField(TEXT("exit"), Entry.Exit.GetValue());
                History.Add(MakeShared<FJsonValueObject>(Row));
            }
            View->SetArrayField(TEXT("terminal"), MoveTemp(History));
        }
        if (ShowEdit)
        {
            auto Source = MakeShared<FJsonObject>();
            Source->SetStringField(TEXT("name"), Edit.Name);
            Source->SetStringField(TEXT("revision"), Edit.Revision);
            Source->SetStringField(TEXT("operation"), Edit.Operation);
            Source->SetBoolField(TEXT("diff"), Edit.bDiff);
            Source->SetBoolField(TEXT("snapshot"), Edit.bSnapshot);
            Source->SetNumberField(TEXT("offset"), Edit.Offset);
            Source->SetBoolField(TEXT("truncated"), Edit.bLimited);
            if (!Edit.Encoding.IsEmpty())
                Source->SetStringField(TEXT("encoding"), Edit.Encoding);
            if (!Edit.Eol.IsEmpty())
                Source->SetStringField(TEXT("eol"), Edit.Eol);
            if (!Edit.Positions.IsEmpty())
            {
                TArray<TSharedPtr<FJsonValue>> Positions;
                for (int32 Number : Edit.Positions)
                    Positions.Add(MakeShared<FJsonValueNumber>(Number));
                Source->SetArrayField(TEXT("positions"), MoveTemp(Positions));
            }
            Source->SetNumberField(TEXT("start"), Edit.ObservedChange() ? Edit.ChangeStart : 0);
            Source->SetNumberField(TEXT("end"), Edit.bSnapshot ? Edit.ChangeEnd : Edit.Lines.Num());
            Source->SetNumberField(TEXT("step"), Step);
            auto Strings = [](const TArray<FString>& Values)
            {
                TArray<TSharedPtr<FJsonValue>> Items;
                for (const auto& Value : Values)
                    Items.Add(MakeShared<FJsonValueString>(Value));
                return Items;
            };
            Source->SetArrayField(TEXT("lines"), Strings(Edit.Lines));
            Source->SetArrayField(TEXT("paths"), Strings(Edit.Files));
            View->SetObjectField(TEXT("edit"), Source);
        }
        if (ShowProduct)
        {
            auto Object = MakeShared<FJsonObject>();
            Object->SetStringField(TEXT("format"), Product.Format);
            Object->SetBoolField(TEXT("paper"), Product.IsPaper());
            Object->SetNumberField(TEXT("triangles"), Product.Triangles);
            Object->SetNumberField(TEXT("width"), Product.Pixels.X);
            Object->SetNumberField(TEXT("height"), Product.Pixels.Y);
            View->SetObjectField(TEXT("product"), Object);
        }
        FString Data;
        auto Writer = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Data);
        if (FJsonSerializer::Serialize(View, Writer))
        {
            Desktop.Project(Seat, Grant, Data);
            PriorStep = Step;
            bRefresh = false;
        }
        else
            Desktop.Clear();
        Desktop.Tick();
    }

    ~FState()
    {
        Desktop.Clear();
        for (FPanel& Screen : Panels)
        {
            if (UProceduralMeshComponent* Component = Screen.Mesh.Get())
                Component->DestroyComponent();
        }
    }
};

Monitors::Monitors(UWorld* World, AActor* Owner, UMaterialInterface* ScreenBase, UMaterialInterface* ViewBase,
                   DeskBrowser& Desktop)
    : State(MakeUnique<FState>(World, Owner, ScreenBase, ViewBase, Desktop))
{
}

Monitors::~Monitors() = default;

void Monitors::Add(int32 Seat, const FTransform& Frame, float WidthCm, float HeightCm, const TCHAR* Prefix)
{
    UWorld* World = State->World.Get();
    AActor* Owner = State->Owner.Get();
    if (!FApp::CanEverRender() || !World || !Owner || !State->Base.IsValid() || !FMath::IsFinite(WidthCm) ||
        !FMath::IsFinite(HeightCm) || WidthCm < 1.f || HeightCm < 1.f || !Prefix || Seat < 0 || Seat >= 38)
        return;

    EDeskPanel Role;
    if (FCString::Strcmp(Prefix, TEXT("Screen")) == 0)
        Role = EDeskPanel::Editor;
    else if (FCString::Strcmp(Prefix, TEXT("TaskScreen")) == 0)
        Role = EDeskPanel::Files;
    else if (FCString::Strcmp(Prefix, TEXT("SideScreen")) == 0)
        Role = EDeskPanel::Actions;
    else
        return;
    if (State->Panels.ContainsByPredicate([Seat, Role](const FPanel& Panel)
                                          { return Panel.Seat == Seat && Panel.Role == Role; }))
        return;

    // The fabric can supply an already configured dynamic material. UE only
    // accepts a material or a constant material instance as the new parent.
    UMaterialInstanceDynamic* Template = Cast<UMaterialInstanceDynamic>(State->Base.Get());
    UMaterialInterface* ParentMaterial = Template ? Template->Parent.Get() : State->Base.Get();
    if (!ParentMaterial)
        return;
    UProceduralMeshComponent* Mesh = NewObject<UProceduralMeshComponent>(Owner, NAME_None, RF_Transient);
    UMaterialInstanceDynamic* Material = UMaterialInstanceDynamic::Create(ParentMaterial, Mesh);
    if (!Material)
    {
        Mesh->DestroyComponent();
        return;
    }
    if (Template)
        Material->CopyParameterOverrides(Template);
    const float A = WidthCm * .5f, B = HeightCm * .5f;
    // The local right edge is +X. The bezel origin is at the glass plane.
    const TArray<FVector> Vertices{{-A, .2, B}, {A, .2, B}, {A, .2, -B}, {-A, .2, -B}};
    const TArray<FVector2D> UV{{0., 0.}, {1., 0.}, {1., 1.}, {0., 1.}};
    const TArray<int32> Indices{0, 1, 2, 0, 2, 3};
    TArray<FVector> Normals;
    Normals.Init(FVector::RightVector, 4);
    TArray<FProcMeshTangent> Tangents;
    Tangents.Init(FProcMeshTangent(1.f, 0.f, 0.f), 4);
    Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Mesh->SetCastShadow(false);
    Mesh->SetGenerateOverlapEvents(false);
    Mesh->SetCanEverAffectNavigation(false);
    Mesh->CreateMeshSection_LinearColor(0, Vertices, Indices, Normals, UV, {}, Tangents, false);
    if (USceneComponent* Parent = Owner->GetRootComponent())
        Mesh->SetupAttachment(Parent);
    Mesh->SetWorldTransform(Frame);

    FPanel& Screen = State->Panels.AddDefaulted_GetRef();
    Screen.Seat = Seat;
    Screen.Mesh = Mesh;
    Screen.Center = Frame.GetLocation();
    Screen.Normal = Frame.GetUnitAxis(EAxis::Y);
    Screen.Aspect = WidthCm / HeightCm;
    Screen.Radius = FMath::Sqrt(A * A + B * B) + .5f;
    Screen.Material = Material;
    Screen.Role = Role;
    Screen.Target.Reset(NewObject<UCanvasRenderTarget2D>(GetTransientPackage(), NAME_None, RF_Transient));
    const FIntPoint Pixels = Screen.Dimensions(false);
    Screen.Target->ClearColor = Room;
    Screen.Target->TargetGamma = 1.f;
    Screen.Target->Filter = TF_Trilinear;
    Screen.Target->bAutoGenerateMips = true;
    Screen.Target->AddressX = TA_Clamp;
    Screen.Target->AddressY = TA_Clamp;
    Screen.Target->InitCustomFormat(Pixels.X, Pixels.Y, PF_B8G8R8A8, true);
    Material->SetTextureParameterValue(TEXT("Surface"), Screen.Target.Get());
    Material->SetScalarParameterValue(TEXT("Office"), 1.f);
    Mesh->SetMaterial(0, Material);
    Mesh->RegisterComponentWithWorld(World);
    State->Seats.FindOrAdd(Seat);
}

void Monitors::Update(int32 Seat, TSharedPtr<FJsonObject> Job, const CanopyMotion::FDeskReplay& Replay)
{
    FReceipt& Existing = State->Seats.FindOrAdd(Seat);
    FReceipt Latest = FReceipt::Read(Job);
    if (Existing == Latest)
        return;
    if (State->DeskSeat == Seat)
        State->bRefresh = true;
    if (Existing.Id != Latest.Id || Existing.Receipt != Latest.Receipt || Existing.Runner != Latest.Runner ||
        Existing.Label != Latest.Label || Existing.StatusKey != Latest.StatusKey ||
        Existing.Activity != Latest.Activity || Existing.Files != Latest.Files || Existing.Passed != Latest.Passed ||
        Existing.Failed != Latest.Failed)
        State->WallDirty = true;
    const bool bNewActor = Existing.Id != Latest.Id;
    if (bNewActor && !Existing.Id.IsEmpty() && State->Previous == Seat)
        State->bRevoked = true;
    if (State->bRevoked && State->Previous == Seat)
        Latest.Edit = {};
    Existing = MoveTemp(Latest);
    for (FPanel& Screen : State->Panels)
        if (Screen.Seat == Seat)
        {
            Screen.bDirty = true;
            // A late selection can join an in-progress edit, never restart it.
            const FEdit& Edit = Existing.Edit;
            const bool bMatched = Screen.Role == EDeskPanel::Editor && (!Edit.bSnapshot || Edit.ObservedChange()) &&
                                  !Edit.Lines.IsEmpty() && !Edit.Operation.IsEmpty() && !Edit.Revision.IsEmpty() &&
                                  Edit.Timestamp == Replay.Stamp;
            Screen.ReplayStart = bMatched ? Replay.Start : -1.;
        }
}

void Monitors::Product(int32 Seat, const FString& Receipt, const FString& Format, UTexture* Texture, int32 Triangles,
                       bool Replaced)
{
    if (!Texture || !State->Owner.IsValid() || !State->ViewBase.IsValid())
        return;
    FDeskProduct& Art = State->Product;
    if (Texture != Art.Source.Get() || !Art.Surface.IsValid())
    {
        Art.Source = Texture;
        Art.Surface.Reset(UMaterialInstanceDynamic::Create(State->ViewBase.Get(), State->Owner.Get()));
        if (!Art.Surface.IsValid())
            return;
        Art.Pixels = FIntPoint::ZeroValue;
        if (const auto* Picture = Cast<UTexture2D>(Texture))
            Art.Pixels = FIntPoint(Picture->GetSizeX(), Picture->GetSizeY());
        Art.Surface->SetTextureParameterValue(TEXT("Plate"), Texture);
        Art.Surface->SetScalarParameterValue(TEXT("Edition"), -1.f);
        Art.Surface->SetScalarParameterValue(TEXT("Original"), 0.f);
        Art.Surface->SetScalarParameterValue(TEXT("ImageAspect"),
                                             Art.IsPaper() ? float(Art.Pixels.X) / Art.Pixels.Y : 0.f);
        Replaced = true;
    }
    State->ModelSeat = Seat;
    State->ModelReceipt = Receipt;
    if (Replaced)
    {
        Art.Format = Format.ToUpper();
        Art.Triangles = Triangles;
        State->bRefresh = true;
    }
    // The CAD renderer reuses its texture across models. A new capture
    // must reach this panel even when the studio clock is stopped.
    if (Replaced)
        for (FPanel& Screen : State->Panels)
            if (Screen.Seat == Seat && Screen.Role == EDeskPanel::Actions)
                Screen.bDirty = true;
}

void Monitors::Language(TSharedPtr<FJsonObject> Lexicon)
{
    // A feed refresh may deserialize the same translations into a fresh
    // object. Compare the projected text so this cannot repaint every desk.
    static constexpr const TCHAR* Keys[] = {
        TEXT("new_chat"),      TEXT("search"),     TEXT("voice"),       TEXT("nodes"),      TEXT("code_review"),
        TEXT("plugins"),       TEXT("main_chat"),  TEXT("project"),     TEXT("agent"),      TEXT("files"),
        TEXT("created"),       TEXT("edited"),     TEXT("viewport"),    TEXT("saved_view"), TEXT("checks"),
        TEXT("artwork"),       TEXT("triangles"),  TEXT("terminal"),    TEXT("composer"),   TEXT("changes"),
        TEXT("code"),          TEXT("limited"),    TEXT("settings"),    TEXT("seat"),       TEXT("system"),
        TEXT("replay"),        TEXT("shared"),     TEXT("mon"),         TEXT("tue"),        TEXT("wed"),
        TEXT("thu"),           TEXT("fri"),        TEXT("sat"),         TEXT("sun"),        TEXT("recent_activity"),
        TEXT("op_writing"),    TEXT("op_testing"), TEXT("op_building"), TEXT("op_reading"), TEXT("op_searching"),
        TEXT("op_delegating"), TEXT("op_shell"),   TEXT("op_working")};
    bool bChanged = !State->Words;
    if (!State->Words)
        State->Words = MakeShared<FJsonObject>();
    auto ReadWord = [&](const TCHAR* Key)
    {
        const FString NewValue = Field(Lexicon, Key, 160);
        if (Field(State->Words, Key, 160) != NewValue)
        {
            State->Words->SetStringField(Key, NewValue);
            bChanged = true;
        }
    };
    for (const TCHAR* Key : Keys)
        ReadWord(Key);
    ReadWord(TEXT("language"));
    for (const TCHAR* Key : StateKeys)
        ReadWord(Key);
    if (!bChanged)
        return;
    State->bRefresh = true;
    State->WallDirty = true;
    for (FPanel& Screen : State->Panels)
        Screen.bDirty = true;
}

void Monitors::Tick(double Seconds, const Film& Camera)
{
    UWorld* World = State->World.Get();
    if (!World || !FApp::CanEverRender())
        return;
    const FVector EyeCm = Camera.Eye;
    const int32 Selected = Camera.Seat;
    if (auto* Base = Cast<UMaterialInstanceDynamic>(State->Base.Get()))
    {
        const float Intensity = Base->K2_GetScalarParameterValue(TEXT("Brightness"));
        if (!FMath::IsNearlyEqual(Intensity, State->Brightness, .005f))
        {
            State->Brightness = Intensity;
            for (FPanel& Screen : State->Panels)
                if (auto* Material = Screen.Material.Get())
                    Material->SetScalarParameterValue(TEXT("Brightness"), Intensity);
        }
    }
    if (Selected != State->Previous)
    {
        State->Previous = Selected;
        State->bRevoked = false;
    }
    // Erase all other source, including late arrivals for a former seat. A
    // return visit must wait for another observation from the controller.
    for (auto& Pair : State->Seats)
        if ((Pair.Key != Selected || State->bRevoked) && !Pair.Value.Edit.Lines.IsEmpty())
            Pair.Value.Edit = {};

    const int32 Frame = FMath::FloorToInt(FMath::Fmod(FMath::Max(0., Seconds), 43200.) * RefreshHz);
    // In a free orbit select the nearest facing display for typography only.
    // Changing camera distance never grants access to a source excerpt.
    int32 MainSeat = Selected;
    double Closest = 720.;
    int32 MainStep = ReplaySteps;
    for (const FPanel& Screen : State->Panels)
    {
        if (Screen.Role != EDeskPanel::Editor)
            continue;
        if (Selected == Screen.Seat && Screen.ReplayStart >= 0.)
        {
            const double Progress =
                (Seconds - Screen.ReplayStart) * ReplaySteps / CanopyMotion::FDeskReplay::Duration;
            MainStep = FMath::FloorToInt(FMath::Clamp(Progress, 0., double(ReplaySteps)));
        }
        if (Selected >= 0)
            continue;
        const auto Delta = EyeCm - Screen.Center;
        const double D = Delta.Size();
        if (D < Closest && FVector::DotProduct(Delta, Screen.Normal) > 0. &&
            Camera.InFrame(Screen.Center, Screen.Radius))
        {
            Closest = D;
            MainSeat = Screen.Seat;
        }
    }
    State->Present(MainSeat, MainStep);
    UTextureRenderTarget2D* Atlas = State->DeskSeat >= 0 ? State->Desktop.Atlas() : nullptr;
    struct FRequest
    {
        int32 Index, Tile;
        double Distance;
        bool Focus, Immediate;
        uint64 Revision;
        UTextureRenderTarget2D* Source;
        const FDeskProduct* Product;
    };
    TArray<FRequest, TInlineAllocator<114>> Queue;
    for (int32 I = 0; I < State->Panels.Num(); ++I)
    {
        FPanel& Screen = State->Panels[I];
        const auto& Job = State->Seats.FindChecked(Screen.Seat);
        const double Distance = FVector::Dist(EyeCm, Screen.Center);
        const bool Large = MainSeat == Screen.Seat && Atlas;
        const bool HasTile = !Job.Id.IsEmpty() && State->OnWall[Screen.Seat] == Job.Id + Job.Receipt;
        auto* Source = Large ? Atlas : State->Wall.Get();
        const int32 Tile = Large ? INDEX_NONE : !Source ? -2 : HasTile ? Screen.Seat : EmptyDesk;
        const uint64 Revision = Large ? State->Desktop.Serial() : State->WallSerial;
        const FDeskProduct* Product = nullptr;
        if (Large && Screen.Role == EDeskPanel::Actions && Selected == Screen.Seat && State->ModelSeat == Selected &&
            !State->bRevoked && !Job.Receipt.IsEmpty() && Job.Receipt == State->ModelReceipt)
            Product = &State->Product;
        const bool ModelChanged = Screen.LastViewport.Get() != (Product ? Product->Surface.Get() : nullptr) ||
                                  (Product && !Product->IsPaper() && Screen.LastFrame != Frame);
        if (Screen.bDirty || Large != Screen.bHiRes || Screen.LastAtlas != Revision || Tile != Screen.LastTile ||
            ModelChanged)
        {
            // Private data gets painted or revoked before any public budget.
            const bool Immediate = Large || Screen.bHasExcerpt || (Tile == EmptyDesk && Screen.LastTile != EmptyDesk);
            Queue.Add(FRequest{I, Tile, Distance, Large, Immediate, Revision, Source, Product});
        }
    }
    if (State->ModelSeat == INDEX_NONE)
    {
        State->Product.Surface.Reset();
        State->Product.Source.Reset();
    }
    State->ModelSeat = INDEX_NONE;
    State->ModelReceipt.Reset();
    Queue.Sort(
        [](const FRequest& A, const FRequest& B)
        {
            if (A.Immediate != B.Immediate)
                return A.Immediate;
            return A.Distance < B.Distance;
        });
    int32 Budget = 9;
    for (const FRequest& Work : Queue)
    {
        if (!Work.Immediate && Budget-- <= 0)
            break;
        State->Panels[Work.Index].Paint(World, Frame, Work.Focus, Work.Product, Work.Source, Work.Revision,
                                        Work.Tile);
    }
}
} // namespace Canopy
