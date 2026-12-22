#include "Team.h"
#include "Link.h"
#include "Film.h"
#include "MonitorFeed.h"
#include "Monitors.h"
#include "Sight.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Components/SceneCaptureComponentCube.h"
#include "Components/PointLightComponent.h"
#include "Components/SpotLightComponent.h"
#include "Engine/TextureRenderTargetCube.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "SceneViewExtension.h"
#include "UnrealClient.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Algo/BinarySearch.h"

namespace Canopy
{
// Temporal reconstruction leaves joint silhouettes behind walking passengers.
// Use spatial AA for the close ramp shot only. The flag belongs to this frame's
// player view family, never the reflection probe or the global renderer.
class RampView final : public FWorldSceneViewExtension
{
public:
    using FWorldSceneViewExtension::FWorldSceneViewExtension;
    bool Crossing = false;

    void SetupViewFamily(FSceneViewFamily& Family) override
    {
        if (Crossing && GetWorld())
            if (const auto* Client = GetWorld()->GetGameViewport(); Client && Client->Viewport == Family.RenderTarget)
                Family.EngineShowFlags.SetTemporalAA(false);
    }
};

using Mode = CanopyMotion::EMode;
using Post = CanopyMotion::EShopPost;
using PoseFrame = CanopyMotion::FPose;

namespace
{
CanopyMotion::EDeskTask DeskTask(const J& Job)
{
    using Task = CanopyMotion::EDeskTask;
    const FString State = Word(Job, TEXT("state"));
    if (State != TEXT("running"))
        return State == TEXT("done") ? Task::Done : Task::Rest;
    const FString Phase = Word(Job, TEXT("activity"));
    if (Phase == TEXT("testing") || Phase == TEXT("building") || Phase == TEXT("shell") ||
        Word(Job, TEXT("shell_state")) == TEXT("running"))
        return Task::Command;
    if (Phase == TEXT("writing"))
        return Task::Write;
    if (Phase == TEXT("reading"))
        return Task::Read;
    if (Phase == TEXT("searching"))
        return Task::Search;
    if (Phase == TEXT("delegating"))
        return Task::Delegate;
    return Task::Review;
}

CanopyMotion::FDeskEvent DeskEvent(const J& Job)
{
    using Result = CanopyMotion::EDeskResult;
    // Recent is newest first, on every seat. A newer action supersedes a
    // write even when both were completed between successive observations.
    const TArray<TSharedPtr<FJsonValue>>* Events = nullptr;
    const TArray<TSharedPtr<FJsonValue>>* Row = nullptr;
    if (!Job || !Job->TryGetArrayField(TEXT("recent"), Events) || !Events || Events->IsEmpty() || Events->Num() > 4 ||
        !(*Events)[0] || !(*Events)[0]->TryGetArray(Row) || !Row || Row->Num() != 3)
        return {};
    const auto& R = *Row;
    if (!R[0] || !R[1] || !R[2] || R[0]->Type != EJson::String || R[1]->Type != EJson::String ||
        R[2]->Type != EJson::Number)
        return {};
    const double Stamp = R[2]->AsNumber();
    if (!FMath::IsFinite(Stamp) || Stamp < 1. || Stamp > 253402214399000.)
        return {};
    const FString Phase = R[0]->AsString();
    const FString Outcome = R[1]->AsString();
    Result Cue = Result::None;
    if (Phase == TEXT("testing") && Outcome == TEXT("error"))
        Cue = Result::Failed;
    else if (Outcome == TEXT("done"))
    {
        if (Phase == TEXT("writing"))
            Cue = Result::Write;
        else if (Phase == TEXT("testing"))
            Cue = Result::Passed;
        else if (Phase == TEXT("building") || Phase == TEXT("shell"))
            Cue = Result::Terminal;
        else if (Phase == TEXT("reading") || Phase == TEXT("searching"))
            Cue = Result::Files;
        else if (Phase == TEXT("delegating"))
            Cue = Result::Delegate;
    }
    return {int64(Stamp), Cue};
}
} // namespace

void Route::Read(Library* Map, const TCHAR* Pattern, bool Closed)
{
    Knots.Reset();
    Arc.Reset();
    Length = 0.;
    if (Map)
    {
        for (int I = 0; I < 8192; ++I)
        {
            auto* P = Map->Marks.Find(FString(Pattern) +
                                      (Closed ? FString::Printf(TEXT("%03d"), I) : FString::Printf(TEXT("%02d"), I)));
            if (!P)
                break;
            Knots.Add(P->Location.GetLocation());
        }
    }
    if (Closed && Knots.Num() > 1)
    {
        const V First = Knots[0];
        Knots.Add(First);
    }
    for (int I = 0; I < Knots.Num(); ++I)
    {
        if (I > 0)
            Length += V::Distance(Knots[I - 1], Knots[I]);
        Arc.Add(Length);
    }
    if (!Closed && Map)
    {
        // Survey just the expected floor band once. This excludes the storey
        // above the route and keeps collision queries out of the crowd tick.
        Walking.Build(Knots.GetData(), Arc.GetData(), Knots.Num(),
                      [Map](const V& P)
                      {
                          constexpr double Band = 8.;
                          if (!Map->Blockers)
                              return P.Z;
                          const V Up(0., 0., Band);
                          const double Fraction = Map->Blockers->Free(P + Up, P - Up, 1.f);
                          return Fraction < 1. ? P.Z + Band * (1. - 2. * Fraction) : P.Z;
                      });
    }
}
V Route::At(double S) const
{
    if (Knots.Num() < 2 || Length <= 0)
        return V::ZeroVector;
    const bool Loop = Knots.Last().Equals(Knots[0]);
    const double L = Loop ? FMath::Fmod(FMath::Fmod(S, Length) + Length, Length) : FMath::Clamp(S, 0., Length);
    const int Index = FMath::Clamp(Algo::UpperBound(Arc, L), 1, Arc.Num() - 1);
    return FMath::Lerp(Knots[Index - 1], Knots[Index],
                       (L - Arc[Index - 1]) / FMath::Max(.001, Arc[Index] - Arc[Index - 1]));
}
T Route::Travel(double S, double Lane) const
{
    const V Forward = (At(S + 34.) - At(S - 34.)).GetSafeNormal2D(1.e-7, V::RightVector);
    const V Side = V::CrossProduct(Forward, V::UpVector);
    return T(FRotationMatrix::MakeFromYZ(Forward, V::UpVector).ToQuat(), At(S) + Side * Lane);
}

Team::Team(Fabric& Scene, Library* Stations, Library* Hall, Monitors& ScreensIn, Library* Studio, Flights& InService)
    : Service(InService), Screens(ScreensIn)
{
    Template = Scene.Load(TEXT("robots"));
    if (!Template || !Stations)
        return;
    for (const Joint& Bone : Template->Nodes)
    {
        JointIds.Add(Bone.Role == TEXT("joint") ? PoseFrame::JointIndex(Bone.Name) : INDEX_NONE);
        if (Bone.Role == TEXT("head"))
            Shapes.Add(Bone.Name);
    }
    for (const Instance& Piece : Template->Parts)
    {
        auto& Group = Groups.AddDefaulted_GetRef();
        auto* Mesh = NewObject<UInstancedStaticMeshComponent>(Scene.Host);
        Mesh->SetMobility(EComponentMobility::Movable);
        Mesh->SetupAttachment(Scene.Root);
        Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Mesh->SetCanEverAffectNavigation(false);
        Mesh->SetGenerateOverlapEvents(false);
        Mesh->SetStaticMesh(Piece.Mesh);
        Mesh->SetHasPerInstancePrevTransforms(true);
        Mesh->RegisterComponent();
        Group.Mesh = Mesh;
        if (Template->Nodes.IsValidIndex(Piece.Node) && Template->Nodes[Piece.Node].Role == TEXT("head"))
            Group.Filter = Template->Nodes[Piece.Node].Name;
        ++Scene.DrawSets;
    }
    Paths.SetNum(2);
    Paths[0].Read(Hall, TEXT("WalkA_"));
    Paths[1].Read(Hall, TEXT("WalkB_"));
    for (int I = 0; I < 38; ++I)
    {
        T Chair = Stations->Marks.FindChecked(Serial(TEXT("Seat"), I)).Location;
        Add(Chair, TEXT("generic"), Mode::Desk);
        Spots.Add(Chair.GetLocation() + V(0., 0., 128.));
        for (auto* Prefix : {TEXT("Screen"), TEXT("SideScreen"), TEXT("TaskScreen")})
        {
            if (auto* K = Stations->Marks.Find(Serial(Prefix, I)))
                Screens.Add(I, K->Location, K->W, K->H, Prefix);
        }
    }
    Add(Stations->Marks.FindChecked(TEXT("Inspector")).Location, TEXT("claude-cli"), Mode::Inspect, Post::Inspector);
    Add(Stations->Marks.FindChecked(TEXT("Maker")).Location, TEXT("agy-cli"), Mode::Tool, Post::Maker);
    Add(Stations->Marks.FindChecked(TEXT("Printer")).Location, TEXT("codex-cli"), Mode::Print, Post::Printer);
    Add(T(FQuat(V::UpVector, .52), Point(-12.37, -17.99, 0.)), TEXT("codex-cli"), Mode::Tool, Post::Assistant);
    for (auto Badge :
         {TEXT("codex-cli"), TEXT("claude-cli"), TEXT("agy-cli"), TEXT("api"), TEXT("codex-cli"), TEXT("agy-cli")})
        Add(T::Identity, Badge, Mode::Walk);
    if (Studio)
        for (int32 I = 0; I < 2; ++I)
        {
            if (auto* Spot = Studio->Marks.Find(Serial(TEXT("ViewGuest"), I)))
                Add(Spot->Location, I == 0 ? TEXT("agy-cli") : TEXT("claude-cli"), Mode::Stand);
        }
    if (const auto* West = Stations->Marks.Find(TEXT("ProofWest")))
        Add(West->Location, TEXT("agy-cli"), Mode::Match, Post::West);
    if (const auto* East = Stations->Marks.Find(TEXT("ProofEast")))
        Add(East->Location, TEXT("codex-cli"), Mode::Compare, Post::East);
    Aircraft = Scene.Load(TEXT("kestrel"));
    if (Aircraft)
    {
        Ramp = FSceneViewExtensions::NewExtension<RampView>(Scene.Host->GetWorld());
        Terminal = Scene.Place(Aircraft, T(Point(-20.2, 24.7, 18.5)));
        Scene.Finish(TEXT("Airframe"))->SetScalarParameterValue(TEXT("ProbeWeight"), 0.f);
        const int Root =
            Aircraft->Nodes.IndexOfByPredicate([](const Joint& Node) { return Node.Name == TEXT("Kestrel"); });
        if (Terminal.Pivots.IsValidIndex(Root))
        {
            Fuselage = Terminal.Pivots[Root];
            Aviator.setup(Scene, Fuselage, *Aircraft, Terminal);
            auto* Cabin = NewObject<UPointLightComponent>(Scene.Host);
            Cabin->SetupAttachment(Fuselage);
            Cabin->SetRelativeLocation(Point(-.65, -.49, 2.4));
            Cabin->SetLightColor(FLinearColor(1.f, .62f, .32f));
            Cabin->SetIntensityUnits(ELightUnits::Candelas);
            Cabin->SetIntensity(8.f);
            Cabin->SetSourceRadius(17.f);
            Cabin->SetAttenuationRadius(236.f);
            Cabin->SetCastShadows(true);
            Cabin->SetVolumetricScatteringIntensity(0.f);
            Cabin->RegisterComponent();
            auto* Landing = NewObject<USpotLightComponent>(Scene.Host);
            Landing->SetupAttachment(Fuselage);
            Landing->SetRelativeLocationAndRotation(Point(-5.08, 0., .76), R(-64., 180., 0.));
            Landing->SetIntensityUnits(ELightUnits::Candelas);
            Landing->SetIntensity(42.f);
            Landing->SetLightColor(FLinearColor(.88f, .952f, 1.f));
            Landing->SetSourceRadius(9.f);
            Landing->SetAttenuationRadius(1120.f);
            Landing->SetInnerConeAngle(21.f);
            Landing->SetOuterConeAngle(45.f);
            Landing->SetVolumetricScatteringIntensity(.25f);
            Landing->SetCastShadows(false);
            Landing->RegisterComponent();
        }
        Riders = Cast.Num();
        for (int I = 0; I < Kestrel::Seats; ++I)
            Add(T::Identity, TEXT("generic"), Mode::Walk);
    }
    TArray<T> Seats;
    for (int I = 0; I < 38; ++I)
        Seats.Add(Cast[I].Mount);
    Keys = MakeUnique<Keyboard>(Scene, Seats);
    // The cast is complete. Its members keep their addresses from here on.
    for (int I = 0; I < 38; ++I)
        Screens.Follow(I, Cast[I].Typist);
    for (int I = 0; I < Groups.Num(); ++I)
    {
        const auto& G = Groups[I];
        Scene.Triangles += int64(Template->Parts[I].Mesh->GetNumTriangles(0)) * (G.Filter.IsNone() ? Cast.Num() : 1);
    }
}

void Team::Add(T Mount, FName Badge, Mode Type, Post Station)
{
    auto& Worker = Cast.AddDefaulted_GetRef();
    Worker.Mount = Mount;
    Worker.Badge = Badge;
    Worker.Mode = Type;
    Worker.Post = Station;
    Worker.Bones.SetNum(Template->Nodes.Num());
}
void Team::Frame(const J& Message)
{
    const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
    if (!Message->TryGetArrayField(TEXT("agents"), Items) || Cast.Num() < 38)
        return;
    const J* Lang = nullptr;
    if (Message->TryGetObjectField(TEXT("words"), Lang))
        Screens.Language(*Lang);
    Service.Connected = Flag(Message, TEXT("online"));
    Service.Changed = true;
    SeatingChanged = true;
    if (Service.Connected)
        Service.Wanted.clear();
    const FDateTime Now = FDateTime::UtcNow();
    const int64 WallMs = Now.ToUnixTimestamp() * 1000 + Now.GetMillisecond();
    for (int32 I = 0; I < 38; ++I)
    {
        auto& Worker = Cast[I];
        const J Previous = Worker.Job;
        Worker.Job = Items->IsValidIndex(I) && (*Items)[I] && (*Items)[I]->Type == EJson::Object
                         ? (*Items)[I]->AsObject()
                         : J();
        auto Badge = FName(*Word(Worker.Job, TEXT("runner")));
        const FString Actor = MonitorFeed::Identity(Worker.Job, TEXT("id"));
        const FString Receipt = MonitorFeed::Identity(Worker.Job, TEXT("receipt"));
        const bool Valid = !Actor.IsEmpty() && !Receipt.IsEmpty();
        const bool Same = Valid && Actor == Word(Previous, TEXT("id")) && Receipt == Word(Previous, TEXT("receipt"));
        const auto Task = Valid ? DeskTask(Worker.Job) : CanopyMotion::EDeskTask::Rest;
        Worker.Desk.Observe(Task, DeskEvent(Worker.Job), Same, FMath::Max(LastTime, 0.), WallMs);
        if (!Shapes.Contains(Badge))
            Badge = TEXT("generic");
        Worker.Occupant = Valid ? Actor : FString();
        if (Service.Connected && Valid && Flag(Worker.Job, TEXT("active")))
            Service.Wanted.push_back({Actor, Badge});
        if (Badge != Worker.Badge)
        {
            Worker.Badge = Badge;
            Dirty = true;
        }
        if (Worker.Job)
        {
            const FString Parent = Word(Worker.Job, TEXT("parent_id"));
            const FString Id = Word(Worker.Job, TEXT("id"));
            Worker.Job->RemoveField(TEXT("partner"));
            int32 Partner = INDEX_NONE;
            int32 Active = 0;
            int32 Best = -1;
            double Recent = 0.;
            for (int32 Jx = 0; Jx < Items->Num(); ++Jx)
            {
                if (I == Jx || !(*Items)[Jx] || (*Items)[Jx]->Type != EJson::Object)
                    continue;
                const auto& Link = (*Items)[Jx]->AsObject();
                const bool bParent = !Parent.IsEmpty() && Word(Link, TEXT("id")) == Parent;
                if (!bParent && (Id.IsEmpty() || Word(Link, TEXT("parent_id")) != Id))
                    continue;
                const bool bActive = Flag(Link, TEXT("active"));
                Active += bActive ? 1 : 0;
                const int32 Priority = (bActive ? 2 : 0) + (bParent ? 1 : 0);
                const double Changed = Num(Link, TEXT("updated_ms"));
                if (Priority > Best || (Priority == Best && Changed > Recent))
                {
                    Partner = Jx;
                    Recent = Changed;
                    Best = Priority;
                }
            }
            if (Partner != INDEX_NONE)
            {
                const auto& Link = (*Items)[Partner]->AsObject();
                FString Label = FString::Printf(TEXT("%02d   %s"), Partner + 1, *Word(Link, TEXT("label")).Left(27));
                if (Active > 1)
                    Label += FString::Printf(TEXT("  +%d"), Active - 1);
                Worker.Job->SetStringField(TEXT("partner"), Label);
            }
        }
        Screens.Update(I, Worker.Job);
        // The station sends steps only for a desk that a person is watching.
        // An empty chair types nothing while its operator is on the shuttle.
        const bool Watched = Valid && Worker.Visible && Worker.Job->HasTypedField<EJson::Array>(TEXT("work"));
        Worker.Typist.Observe(Watched ? std::string(TCHAR_TO_UTF8(*Actor)) : std::string(),
                              Watched ? MonitorFeed::Steps(Worker.Job, MonitorFeed::FReceipt::Read(Worker.Job).Edit)
                                      : std::vector<CanopyMotion::FDeskItem>(),
                              WallMs);
    }
}
void Team::Mice(Library* Stations, const Placement& Fixtures)
{
    Pointers.SetNum(38);
    for (int32 I = 0; I < Stations->Nodes.Num(); ++I)
        for (int32 Seat = 0; Seat < 38; ++Seat)
            if (Fixtures.Pivots.IsValidIndex(I) && Stations->Nodes[I].Name == *Serial(TEXT("Mouse"), Seat))
                Pointers[Seat] = {Fixtures.Pivots[I], Stations->Nodes[I].Rest};
}
TArray<int32> Team::GroupFor(int32 Seat) const
{
    TArray<int32> Result;
    if (!Spots.IsValidIndex(Seat) || !Cast.IsValidIndex(Seat) || !Cast[Seat].Job)
        return Result;
    TMap<FString, int32> ById;
    for (int32 I = 0; I < Spots.Num(); ++I)
    {
        const FString Id = Word(Cast[I].Job, TEXT("id"));
        if (Id.IsEmpty())
            continue;
        if (ById.Contains(Id))
            return {};
        ById.Add(Id, I);
    }
    TSet<int32> Chain;
    int32 Lead = Seat;
    while (const int32* Next = ById.Find(Word(Cast[Lead].Job, TEXT("parent_id"))))
    {
        if (Chain.Contains(*Next))
            return {};
        Chain.Add(*Next);
        Lead = *Next;
    }
    Result.Add(Lead);
    // Breadth-first traversal keeps siblings in stable seat order and
    // preserves real delegation depth, including completed assignments.
    for (int32 K = 0; K < Result.Num(); ++K)
    {
        const FString Id = Word(Cast[Result[K]].Job, TEXT("id"));
        if (Id.IsEmpty())
            return {};
        for (int32 I = 0; I < Spots.Num(); ++I)
            if (!Result.Contains(I) && Word(Cast[I].Job, TEXT("parent_id")) == Id)
                Result.Add(I);
    }
    return Result;
}

void Team::Pose(Body& Worker, int I, double Clock, const Film& Camera)
{
    TOptional<CanopyMotion::TWalkPose<V>> Walk;
    if (I >= 42 && I < 48)
    {
        const int Walker = I - 42;
        Route& Path = Paths[Walker < 4 ? 0 : 1];
        const double Velocity = PoseFrame::WalkSpeedCm;
        const double Offset = Walker < 4 ? (Walker + .37) / 4. : (Walker - 4 + .46) / 2.;
        const double Period = Path.Walking.PeriodCm();
        if (Period > 0.)
        {
            double Travel = Velocity * (Clock - Worker.Waiting) + Period * Offset;
            if (Camera.Scene == TEXT("player") && LastTime >= 0. &&
                Camera.Pilot.Approaching(Worker.Mount.GetLocation(), Path.Walking.Sample(Travel).Origin))
            {
                Worker.Waiting += Clock - LastTime;
                Travel -= Velocity * (Clock - LastTime);
            }
            Walk.Emplace(Path.Walking.Sample(Travel));
            Worker.Mount = T(FRotationMatrix::MakeFromYZ(Walk->Forward, V::UpVector).ToQuat(), Walk->Origin);
            if (I == 42)
                Elevation = Path.Walking.Sample(Travel + Period - 338.).Origin.Z - Walk->Origin.Z;
        }
    }
    CanopyMotion::FDeskPose Hands = Worker.Desk.Sample(Clock);
    if (Worker.Mode == Mode::Desk)
    {
        Worker.Typist.Advance(Clock, Worker.Typist.Sample(Hands, Clock));
        Hands = Worker.Typist.Sample(Hands, Clock);
        Worker.Typist.Pressed(Clock, [&](const CanopyMotion::FStroke& Stroke) { Keys->Press(I, Stroke.Key); });
        if (Pointers.IsValidIndex(I) && Pointers[I].Node)
        {
            const double Held = Hands.Mouse > .9 ? 1. : 0.;
            if (Held > 0.)
            {
                T Place = Pointers[I].Rest;
                Place.AddToTranslation(Place.TransformVectorNoScale(V(.1 * Hands.MouseX, -.1 * Hands.MouseY, 0.)));
                Pointers[I].Node->SetRelativeTransform(Place);
            }
        }
    }
    const float Seed = I * 1.0199f;
    const PoseFrame Sample(Worker.Mode, Clock, Seed, 1.f, Walk ? &Walk.GetValue() : nullptr, Hands,
                           FloorMotion.Sample(Worker.Post));
    for (int B = 0; B < Template->Nodes.Num(); ++B)
    {
        const Joint& Bone = Template->Nodes[B];
        const auto Id = JointIds[B];
        const T Local = Sample.Local(Id, Bone.Rest);
        Worker.Bones[B] = Local * (Bone.Parent < 0 ? Worker.Mount : Worker.Bones[Bone.Parent]);
    }
}
void Team::Reflect(Fabric& Scene, const V& Eye, double Time)
{
    if (!Fuselage || !Fuselage->IsVisible() ||
        V::DistSquared(Eye, Terminal.Parent->GetComponentLocation()) > 49000000.)
        return;
    if (Probe && (FMath::Abs(Time - ProbeHour) < .75 || FPlatformTime::Seconds() - ProbeAt < 2.))
        return;
    // Capture only when visiting the apron or after a lighting change. Exclude
    // the moving airframe so a parked silhouette cannot follow it into flight.
    auto* Finish = Scene.Finish(TEXT("Airframe"));
    if (!Probe)
    {
        Probe = NewObject<USceneCaptureComponentCube>(Scene.Host);
        Probe->bCaptureEveryFrame = false;
        Probe->bCaptureOnMovement = false;
        Probe->LODDistanceFactor = 3.f;
        Probe->SetupAttachment(Terminal.Parent);
        Probe->SetRelativeLocation(V(0., 0., 235.));
        Probe->CaptureSource = SCS_SceneColorHDR;
        for (auto* Part : Terminal.Pieces)
            if (Part->IsAttachedTo(Fuselage))
                Probe->HideComponent(Part);
        auto* Cube = NewObject<UTextureRenderTargetCube>(Probe);
        Cube->bHDR = true;
        Cube->bAutoGenerateMips = true;
        Cube->InitAutoFormat(256);
        Probe->TextureTarget = Cube;
        Probe->RegisterComponent();
        Finish->SetTextureParameterValue(TEXT("ApronSky"), Cube);
    }
    Probe->CaptureScene();
    Finish->SetScalarParameterValue(TEXT("ProbeWeight"), .79f);
    ProbeHour = Time;
    ProbeAt = FPlatformTime::Seconds();
}
void Team::Transfer(double Seconds, Film& Camera)
{
    if (!Aircraft)
        return;
    const auto Prior = Service.State;
    auto& flight = Aviator.Deck;
    const double Dt = LastTime < 0. ? 0. : Seconds - LastTime;
    Aviator.Pad = Terminal.Parent->GetComponentLocation();
    if (Aircraft->Airspace.IsValidIndex(Camera.Map))
    {
        Aviator.Heights = &Aircraft->Airspace[Camera.Map];
        Aviator.Width = FMath::RoundToInt(FMath::Sqrt(double(Aviator.Heights->Num())));
    }
    flight.Body.RadiusLimit = Aviator.Width - 34.;
    if (Camera.Scene != TEXT("kestrel") && flight.Mode != Kestrel::Stage::Shuttle)
        flight = Kestrel::FlightDeck{};
    if (flight.Mode == Kestrel::Stage::Waiting && Prior == Flights::Phase::Away && !Service.Connected)
        Service.State = Flights::Phase::Parked;
    const bool dock = Service.State == Flights::Phase::Parked;
    const auto local = flight.advance(Dt, dock, [this](double x, double y) { return Aviator.floor(x, y); });
    const bool manual = flight.engaged();
    const auto P = manual ? local : Service.Step(Seconds, flight.Mode == Kestrel::Stage::Waiting);
    const auto& body = flight.Body;
    if (SeatingChanged || Prior != Service.State)
    {
        // Desk screens remain live. A passenger has just one visible body.
        for (int I = 0; I < Spots.Num(); ++I)
        {
            auto& Desk = Cast[I];
            const bool Present =
                Desk.Occupant.IsEmpty() ||
                (Flag(Desk.Job, TEXT("active")) && !Flights::Has(Service.Cabin, {Desk.Occupant, Desk.Badge}));
            Dirty |= Desk.Visible != Present;
            Desk.Visible = Present;
        }
        SeatingChanged = false;
    }
    const bool Still = !WasFlying && !manual && Prior == Service.State &&
                       (Prior == Flights::Phase::Parked || Prior == Flights::Phase::Away) && LastTime >= 0.;
    const double Boarding =
        Service.State == Flights::Phase::Unload || Service.State == Flights::Phase::Load
            ? Kestrel::Ease(FMath::Min(Seconds - Service.Start, Service.Stop() - (Seconds - Service.Start)) / 2.4)
            : 0.;
    WasFlying = manual;
    const double spin =
        manual ? body.Spool * (2.5 + 7.5 * body.Collective) : 1.7 + 7. * FMath::SmoothStep(.0, 5., P.Altitude);
    Shaft = FMath::Fmod(Shaft + Dt * spin, UE_TWO_PI);
    const V Deck = Terminal.Parent->GetComponentLocation();
    const V Walkway = Deck + Point(-.65, -4., 1.);
    Ramp->Crossing =
        Boarding > .5 && V::DistSquared(Camera.Eye, Walkway) < 2800. * 2800. && Camera.InFrame(Walkway, 460.);
    const V Flight = manual ? V(body.Pos.x, body.Pos.y, body.Pos.z) * 100. : Point(P.Along, 0., P.Altitude);
    for (int32 I = 0; I < Aircraft->Nodes.Num(); ++I)
    {
        const auto& Node = Aircraft->Nodes[I];
        auto* Pivot = Terminal.Pivots[I];
        if (Node.Name == TEXT("Fan"))
        {
            if (Dt > 0. && Service.State != Flights::Phase::Away)
                Pivot->SetRelativeRotation(FQuat(V::ForwardVector, Shaft));
            continue;
        }
        if (Still)
            continue;
        if (Node.Name == TEXT("Kestrel"))
        {
            const bool Visible = Service.State != Flights::Phase::Away;
            if (Pivot->IsVisible() != Visible)
                Pivot->SetVisibility(Visible, true);
            const double Bank = FMath::Sin(UE_PI * P.Tilt);
            if (manual)
            {
                const auto& q = body.Q;
                const auto rotation = FQuat(q.v.x, q.v.y, q.v.z, q.w) * FQuat(V::UpVector, UE_DOUBLE_PI);
                Pivot->SetRelativeLocationAndRotation(Node.Rest.GetLocation() + Flight, rotation);
            }
            else
                Pivot->SetRelativeLocationAndRotation(
                    Node.Rest.GetLocation() + Flight,
                    R(-3.2 * Bank, 0., (Service.State == Flights::Phase::Landing ? -5. : 5.) * Bank));
        }
        else if (Node.Name == TEXT("Visor"))
        {
            const bool show = !(manual && flight.interior());
            if (Pivot->IsVisible() != show)
                Pivot->SetVisibility(show, true);
        }
        else if (Node.Name == TEXT("Stick"))
            Pivot->SetRelativeRotation(R(body.Keys & Kestrel::NoseDown ? 14.
                                         : body.Keys & Kestrel::NoseUp ? -14.
                                                                       : 0.,
                                         0., -13. * body.axis(Kestrel::Right, Kestrel::Left)));
        else if (Node.Name == TEXT("Hatch"))
            Pivot->SetRelativeLocation(
                Point(1.41 * Kestrel::Ease((P.Hatch - .22) / .78), -.128 * Kestrel::Ease(P.Hatch / .22), 0.));
        else if (Node.Name == TEXT("Ramp"))
            Pivot->SetRelativeScale3D(V(1., FMath::Max(.001, P.Ramp), FMath::Max(.001, P.Ramp)));
        else if (Node.Name == TEXT("LiftLeft") || Node.Name == TEXT("LiftRight"))
        {
            const double Travel = Node.Name == TEXT("LiftLeft") ? -98. : 98.;
            Pivot->SetRelativeLocation(Node.Rest.GetLocation() + V(Travel * P.Hatch, 0., 0.));
        }
        else
            Pivot->SetRelativeRotation(FQuat(V::RightVector, UE_HALF_PI * P.Tilt));
    }
    for (int I = 0; I < Kestrel::Seats; ++I)
    {
        auto& Rider = Cast[Riders + I];
        const double D = P.Walk[I];
        const bool Show = D > 0.;
        Dirty |= Show != Rider.Visible;
        Rider.Visible = Show;
        if (!Show)
            continue;
        Rider.Badge = Service.Cabin[I].Badge;
        const double Height = .034 + .8 * FMath::Clamp((3.16 - D) / 2.44, 0., 1.);
        const V Place = Deck + Point(-.65, -D, Height);
        Rider.Mount = T(FQuat(V::UpVector, P.Boarding ? UE_PI : 0.), Place);
    }
    if (Fuselage)
        Aviator.effects(Seconds);
    if (manual && Fuselage)
        Aviator.view(Camera, Fuselage, Seconds);
    else if (Camera.Scene == TEXT("kestrel"))
        Camera.Attach(Deck +
                          Flight.GetClampedToMaxSize(3200.) * (1. - FMath::SmoothStep(5000., 18000., Flight.Size())),
                      V::ForwardVector, Boarding);
}
void Team::Update(double Seconds, Film& Camera)
{
    if (Cast.Num() < 48)
        return;
    Transfer(Seconds, Camera);
    FloorMotion.Observe(Machines, Seconds);
    if (Dirty || Seconds != LastTime)
    {
        for (int I = 0; I < Cast.Num(); ++I)
            if (Cast[I].Visible)
                Pose(Cast[I], I, Seconds, Camera);
        Keys->Show();
        for (int Index = 0; Index < Groups.Num(); ++Index)
        {
            auto& Group = Groups[Index];
            const Instance& Piece = Template->Parts[Index];
            auto& Poses = Group.Positions;
            Poses.Reset();
            for (auto& Person : Cast)
            {
                if (!Person.Visible || (!Group.Filter.IsNone() && Group.Filter != Person.Badge))
                    continue;
                Poses.Add(Piece.Relative * (Piece.Node >= 0 ? Person.Bones[Piece.Node] : Person.Mount));
            }
            if (Group.Mesh->GetInstanceCount() != Poses.Num())
            {
                Group.Mesh->ClearInstances();
                if (Poses.Num() > 0)
                    Group.Mesh->AddInstances(Poses, false, false, false);
            }
            else if (Poses.Num() > 0)
            {
                // A different worker can acquire this emblem while its group
                // size stays constant. Never give it another desk's velocity.
                const bool Reassigned = Dirty && !Group.Filter.IsNone();
                Group.Mesh->BatchUpdateInstancesTransforms(0, Poses, Reassigned ? Poses : Group.Last, false, false,
                                                           false);
            }
            Swap(Group.Last, Group.Positions);
        }
        LastTime = Seconds;
        Dirty = false;
        Settled = false;
    }
    else if (!Settled)
    {
        // Instance motion uses explicit previous transforms. On the first
        // frozen step, move that history to the final pose exactly once.
        for (auto& Group : Groups)
            if (!Group.Last.IsEmpty())
                Group.Mesh->BatchUpdateInstancesTransforms(0, Group.Last, Group.Last, false, false, false);
        Settled = true;
    }
    for (const auto& Worker : Cast)
        if (Worker.Visible)
            Camera.Pilot.Bodies.Add(Film::Player::Robot(Worker.Mount.GetLocation()));
    Camera.StairLift = Elevation;
    if (Camera.Scene == TEXT("walk"))
        Camera.Attach(Cast[42].Mount.GetLocation(), Cast[42].Mount.GetUnitAxis(EAxis::Y));
}
} // namespace Canopy
