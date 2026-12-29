#include "Monitors.h"
#include "DeskBrowser.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "Film.h"
#include "MonitorFeed.h"
#include "Typist.h"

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

constexpr int32 RefreshHz = 16;
constexpr int32 NearDesks = 6;

const FLinearColor Room = FLinearColor::FromSRGBColor(FColor(17, 18, 19));

TSharedPtr<FJsonValue> Row(std::initializer_list<double> Numbers)
{
    TArray<TSharedPtr<FJsonValue>> Items;
    for (double Number : Numbers)
        Items.Add(MakeShared<FJsonValueNumber>(Number));
    return MakeShared<FJsonValueArray>(MoveTemp(Items));
}

double Milliseconds(double Seconds)
{
    return FMath::RoundToDouble(Seconds * 1000.);
}

void Timeline(const CanopyMotion::FDeskScript& Script, FJsonObject& Out)
{
    Out.SetStringField(TEXT("id"), UTF8_TO_TCHAR(Script.Item.Id.c_str()));
    Out.SetNumberField(TEXT("start"), Script.Start);
    Out.SetNumberField(TEXT("commit"), Milliseconds(Script.Commit));
    Out.SetNumberField(TEXT("end"), Milliseconds(Script.End));
    TArray<TSharedPtr<FJsonValue>> Keys, Ghosts;
    for (const auto& Key : Script.Reveals)
        Keys.Add(Row({Milliseconds(Key.At), double(Key.Hunk), double(Key.Count)}));
    for (const auto& Ghost : Script.Ghosts)
        Ghosts.Add(Row({Milliseconds(Ghost.From), Milliseconds(Ghost.Until), double(Ghost.Hunk), double(Ghost.End)}));
    Out.SetArrayField(TEXT("keys"), MoveTemp(Keys));
    Out.SetArrayField(TEXT("ghosts"), MoveTemp(Ghosts));
}

TSharedRef<FJsonObject> Line(const CanopyMotion::FDeskItem& Item)
{
    auto Out = MakeShared<FJsonObject>();
    Out->SetStringField(TEXT("text"), MonitorFeed::Text(Item.Text));
    Out->SetStringField(TEXT("state"), UTF8_TO_TCHAR(Item.State.c_str()));
    if (Item.HasExit)
        Out->SetNumberField(TEXT("exit"), double(Item.Exit));
    return Out;
}

void Page(const CanopyMotion::FDeskItem& Item, FJsonObject& Out)
{
    Out.SetStringField(TEXT("name"), MonitorFeed::Text(Item.File));
    Out.SetStringField(TEXT("operation"), UTF8_TO_TCHAR(Item.Operation.c_str()));
    Out.SetStringField(TEXT("state"), UTF8_TO_TCHAR(Item.State.c_str()));
    Out.SetBoolField(TEXT("partial"), Item.Partial);
    TArray<TSharedPtr<FJsonValue>> Hunks;
    for (const auto& Hunk : Item.Hunks)
    {
        auto Block = MakeShared<FJsonObject>();
        Block->SetNumberField(TEXT("line"), Hunk.Line);
        Block->SetStringField(TEXT("old"), MonitorFeed::Text(Hunk.Old));
        Block->SetStringField(TEXT("text"), MonitorFeed::Text(Hunk.Text));
        Block->SetNumberField(TEXT("at"), Hunk.At);
        Block->SetNumberField(TEXT("remove"), Hunk.Remove);
        Block->SetBoolField(TEXT("drop"), Hunk.Drop);
        Hunks.Add(MakeShared<FJsonValueObject>(Block));
    }
    Out.SetArrayField(TEXT("hunks"), MoveTemp(Hunks));
}

// Everything a desk page needs to play its own keystrokes, once per step.
TSharedRef<FJsonObject> Live(const CanopyMotion::FTypist& Desk)
{
    using namespace CanopyMotion;
    auto Out = MakeShared<FJsonObject>();
    const bool Editing = Desk.Active() && Desk.Script.Item.Step == EDeskStep::Edit;
    const auto& Document = Editing ? Desk.Script : Desk.Document;
    if (!Document.Item.Id.empty())
    {
        auto Edit = MakeShared<FJsonObject>();
        Timeline(Document, *Edit);
        Page(Document.Item, *Edit);
        Out->SetObjectField(TEXT("edit"), Edit);
    }
    TArray<TSharedPtr<FJsonValue>> Shell, Moves;
    for (const auto& Item : Desk.Shell)
        Shell.Add(MakeShared<FJsonValueObject>(Line(Item)));
    Out->SetArrayField(TEXT("shell"), MoveTemp(Shell));
    Out->SetStringField(TEXT("search"), MonitorFeed::Text(Desk.Search));
    Out->SetStringField(TEXT("opened"), MonitorFeed::Text(Desk.Opened));
    if (Desk.Active())
    {
        const auto& Script = Desk.Script;
        if (!Editing)
        {
            auto Step = Line(Script.Item);
            Timeline(Script, *Step);
            Step->SetStringField(TEXT("kind"), Script.Item.Step == EDeskStep::Command ? TEXT("command")
                                               : Script.Item.Step == EDeskStep::Find  ? TEXT("find")
                                                                                      : TEXT("open"));
            if (!Script.Item.Hunks.empty())
            {
                // The file this step opens. It replaces the page at "commit".
                auto View = MakeShared<FJsonObject>();
                Timeline(CanopyMotion::FTypist::Finished(Script.Item), *View);
                Page(Script.Item, *View);
                Step->SetObjectField(TEXT("view"), View);
            }
            Out->SetObjectField(TEXT("step"), Step);
        }
        for (const auto& Move : Script.Moves)
            Moves.Add(Row({Milliseconds(Move.From), Milliseconds(Move.To), double(int(Move.Spot)), double(Move.Hunk),
                           double(Move.Offset), double(Move.Button)}));
        Out->SetNumberField(TEXT("start"), Script.Start);
    }
    Out->SetArrayField(TEXT("moves"), MoveTemp(Moves));
    return Out;
}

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
    const CanopyMotion::FTypist* Typists[EmptyDesk] = {};
    int32 Shown[EmptyDesk] = {};
    bool LiveOnWall[EmptyDesk] = {}, PendingLive[EmptyDesk] = {};
    TMap<int32, double> Visits;
    TArray<int32> Around;
    uint64 WallPaint = 0;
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
    DeskBrowser& Board;
    uint32 Scope = 0;
    FString Grant;
    int32 DeskSeat = INDEX_NONE;
    int32 Played = -1;
    bool bRefresh = true;
    float Brightness = -1.f;

    FState(UWorld* InWorld, AActor* InOwner, UMaterialInterface* InBase, UMaterialInterface* InViewBase,
           DeskBrowser& InDesktop, DeskBrowser& InBoard)
        : World(InWorld), Owner(InOwner), Base(InBase), ViewBase(InViewBase), Desktop(InDesktop), Board(InBoard)
    {
        // A dynamic instance cannot parent another dynamic instance. Use
        // the compiled surface exactly as the publication desk does.
        if (auto* Shared = Cast<UMaterialInstanceDynamic>(InViewBase))
            ViewBase.Reset(Shared->Parent.Get());
        Panels.Reserve(3 * 38);
        Seats.Reserve(40);
    }

    // A desk may show its steps while it is selected or close to the camera.
    bool Watched(int32 Seat) const
    {
        return Seat >= 0 && !(Seat == Previous && bRevoked) && (Seat == Previous || Around.Contains(Seat));
    }

    TSharedPtr<FJsonObject> LiveView(int32 Seat) const
    {
        const auto* Typist = Seat >= 0 && Seat < EmptyDesk ? Typists[Seat] : nullptr;
        return Typist && Watched(Seat) && Typist->Watched() ? Live(*Typist).ToSharedPtr() : nullptr;
    }

    // Steps that the station withdrew leave the tile before its next paint.
    bool Withdrawn(int32 Seat) const { return LiveOnWall[Seat] && !(Typists[Seat] && Typists[Seat]->Watched()); }

    // The nearest occupied desks in view. A short memory keeps a desk alive
    // while a post or another robot crosses the picture.
    void Survey(const Film& Camera)
    {
        const double Now = FPlatformTime::Seconds();
        TArray<TPair<double, int32>> Found;
        for (const FPanel& Screen : Panels)
        {
            if (Screen.Role != EDeskPanel::Editor || Seats.FindChecked(Screen.Seat).Id.IsEmpty())
                continue;
            const double Distance = FVector::Dist(Camera.Eye, Screen.Center);
            if (Distance < 1400. && Camera.InFrame(Screen.Center, 90.))
                Visits.Add(Screen.Seat, Now);
            const double* Seen = Visits.Find(Screen.Seat);
            if (Seen && Now - *Seen < 1.4 && Distance < 1700.)
                Found.Emplace(Distance, Screen.Seat);
        }
        Found.Sort([](const auto& A, const auto& B) { return A.Key < B.Key; });
        Around.Reset();
        for (const auto& Pair : Found)
            if (Around.Num() < NearDesks)
                Around.Add(Pair.Value);
    }

    // The shared sheet has a GPU allocation of its own, so clearing the desk
    // in focus cannot expose that desk elsewhere. It carries source only for
    // desks near the camera, with the same permission as the close view.
    void Sheet()
    {
        const double Now = FPlatformTime::Seconds();
        bool Moving = false;
        for (int32 I = 0; I < EmptyDesk; ++I)
        {
            const bool Visible = Typists[I] && Watched(I);
            const int32 Revision = Visible ? Typists[I]->Revision : -1;
            Moving |= Visible;
            if (Shown[I] != Revision)
            {
                Shown[I] = Revision;
                WallDirty = true;
            }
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
                PendingLive[I] = false;
                if (const auto Steps = LiveView(I))
                {
                    Row->SetObjectField(TEXT("live"), Steps);
                    PendingLive[I] = true;
                }
                Rows.Add(MakeShared<FJsonValueObject>(Row));
            }
            View->SetArrayField(TEXT("seats"), MoveTemp(Rows));
            FString Data;
            auto Writer = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Data);
            if (FJsonSerializer::Serialize(View, Writer))
            {
                Board.Project(0, FString::Printf(TEXT("roster:%llu"), ++Requested), Data);
                WaitingForWall = true;
                WallDirty = false;
                WallNext = Now + (Moving ? .35 : 1.6);
            }
        }
        Board.Tick();
        // Null until the page acknowledges this exact roster. After that each
        // new paint is another moment of the same desks.
        auto* Atlas = Board.Atlas();
        if (!Atlas || !World.IsValid() || (!WaitingForWall && WallPaint == Board.Serial()))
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
        if (WaitingForWall)
            for (int32 I = 0; I < EmptyDesk; ++I)
            {
                OnWall[I] = MoveTemp(Pending[I]);
                LiveOnWall[I] = PendingLive[I];
            }
        WallPaint = Board.Serial();
        if (WaitingForWall && ++WallSerial == 1)
            UE_LOG(LogTemp, Display, TEXT("Canopy desk: public workstation sheet ready"));
        WaitingForWall = false;
    }

    // A seat can receive only the public fields already projected by
    // MonitorFeed, plus the current explicitly exposed excerpt. Raw host
    // events, session identifiers and file-system locations stay outside CEF.
    void Present(int32 Seat)
    {
        const FReceipt* Actor = Seats.Find(Seat);
        if (!Actor || !Words || (Seat == Previous && bRevoked))
        {
            if (DeskSeat >= 0)
            {
                Desktop.Clear();
                DeskSeat = INDEX_NONE;
                Grant.Empty();
            }
            // The second page starts after the first one painted every desk.
            if (Board.Serial() > 0)
                Desktop.Tick();
            return;
        }
        const auto& Edit = Actor->Edit;
        const TSharedPtr<FJsonObject> Steps = Actor->Id.IsEmpty() ? nullptr : LiveView(Seat);
        const int32 Revision = Steps ? Typists[Seat]->Revision : -1;
        const bool ShowProduct = ModelSeat == Seat && Seat == Previous && !Actor->Receipt.IsEmpty() &&
                                 ModelReceipt == Actor->Receipt && Product.Surface.IsValid();
        const FString Auth = Actor->Id + TEXT("/") + Actor->Receipt + (Steps ? TEXT("/live") : TEXT("/desk")) +
                             (ShowProduct ? TEXT("/product") : TEXT("/logs"));
        if (Seat != DeskSeat || !Grant.Equals(Auth, ESearchCase::CaseSensitive))
        {
            ++Scope;
            DeskSeat = Seat;
            Grant = Auth;
            bRefresh = true;
        }
        if (!bRefresh && Played == Revision)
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
        if (Steps)
        {
            TArray<TSharedPtr<FJsonValue>> Paths;
            for (const FString& File : Edit.Files)
                Paths.Add(MakeShared<FJsonValueString>(File));
            Steps->SetArrayField(TEXT("paths"), MoveTemp(Paths));
            View->SetObjectField(TEXT("live"), Steps);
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
            Played = Revision;
            bRefresh = false;
        }
        else
            Desktop.Clear();
        Desktop.Tick();
    }

    ~FState()
    {
        Desktop.Clear();
        Board.Clear();
        for (FPanel& Screen : Panels)
        {
            if (UProceduralMeshComponent* Component = Screen.Mesh.Get())
                Component->DestroyComponent();
        }
    }
};

Monitors::Monitors(UWorld* World, AActor* Owner, UMaterialInterface* ScreenBase, UMaterialInterface* ViewBase,
                   DeskBrowser& Desktop, DeskBrowser& Board)
    : State(MakeUnique<FState>(World, Owner, ScreenBase, ViewBase, Desktop, Board))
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

void Monitors::Follow(int32 Seat, const CanopyMotion::FTypist& Typist)
{
    if (Seat >= 0 && Seat < EmptyDesk)
        State->Typists[Seat] = &Typist;
}

const TArray<int32>& Monitors::Near() const
{
    return State->Around;
}

void Monitors::Update(int32 Seat, TSharedPtr<FJsonObject> Job)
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
            Screen.bDirty = true;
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

void Monitors::Tick(double Seconds, double Rate, const Film& Camera)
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
    State->Survey(Camera);
    // Erase all other source, including late arrivals for a former seat. A
    // return visit must wait for another observation from the controller.
    for (auto& Pair : State->Seats)
        if (!State->Watched(Pair.Key) && !Pair.Value.Edit.Lines.IsEmpty())
            Pair.Value.Edit = {};

    const int32 Frame = FMath::FloorToInt(FMath::Fmod(FMath::Max(0., Seconds), 43200.) * RefreshHz);
    // In a free orbit or on foot the nearest facing display gets full detail.
    int32 MainSeat = Selected;
    double Closest = 720.;
    for (const FPanel& Screen : State->Panels)
    {
        if (Screen.Role != EDeskPanel::Editor)
            continue;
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
    // The page paints a few frames behind the hands. Send it slightly ahead.
    for (DeskBrowser* Page : {&State->Desktop, &State->Board})
        Page->Clock(Seconds + .07 * Rate, Rate);
    if (Awake)
    {
        State->Present(MainSeat);
        State->Sheet();
    }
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
        const bool HasTile =
            !Job.Id.IsEmpty() && State->OnWall[Screen.Seat] == Job.Id + Job.Receipt && !State->Withdrawn(Screen.Seat);
        auto* Source = Large ? Atlas : State->Wall.Get();
        const int32 Tile = Large ? INDEX_NONE : !Source ? -2 : HasTile ? Screen.Seat : EmptyDesk;
        // Only a desk that is typing follows each paint of the sheet.
        const uint64 Revision = Large                            ? State->Desktop.Serial()
                                : State->LiveOnWall[Screen.Seat] ? (uint64(1) << 40) + State->WallPaint
                                                                 : State->WallSerial;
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
