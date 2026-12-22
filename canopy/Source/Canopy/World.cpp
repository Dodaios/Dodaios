#include "World.h"
#include "River.h"
#include "Freight.h"
#include "Components/StaticMeshComponent.h"
#include "Neighbors.h"
#include "DeskBrowser.h"
#include "Workshop.h"
#include "Publication.h"
#include "Review.h"
#include "Components/SceneComponent.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/World.h"
#include "GameFramework/PlayerController.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "UnrealClient.h"
#include "HAL/PlatformMemory.h"
#include "RHIGlobals.h"
#include "DynamicRHI.h"
#include "RenderTimer.h"

namespace Canopy
{
namespace
{
T ModelAt(const Fixture& Mark, double Scale, double Turn = 90., bool Centered = false)
{
    T At = Mark.Location;
    const auto Q = FQuat(V::UpVector, FMath::DegreesToRadians(Turn));
    At.SetRotation(Q);
    At.SetScale3D(V(Scale));
    At.AddToTranslation(Q.RotateVector(V(0., Centered ? 0. : 19.978 * Scale, .075)));
    return At;
}
} // namespace
Setting::Setting(UWorld* Space, Film& Camera, int32 Id) : Draw(Space)
{
    Build(Space, Camera, Id);
}
void Setting::Rearrange(UWorld* Space, Film& Camera, int32 Id, double Seconds)
{
    const auto Current = Exhibited;
    const auto PriorStart = BuiltAt;
    if (Line)
        Line->Preserve(Orders);
    Line.Reset();
    Conference.Reset();
    Press.Reset();
    People.Reset();
    Screens.Reset();
    Daylight.Reset();
    Water.Reset();
    Residents.Reset();
    Guide.Reset();
    Cargo.Reset();
    Draw.ClearStage();
    Landscape = Placement();
    Raceway = Placement();
    Hero = Placement();
    Books = Placement();
    Ledger = nullptr;
    Recorded = -1;
    Bound = -5.;
    Tug = Placement();
    Fixtures = Placement();
    Circuit = Route();
    Rail = Route();
    Exhibited.Reset();
    Ready = false;
    Arrived = LastShuttleTime = Seconds;
    ShuttleDelay = 0.;
    Build(Space, Camera, Id);
    if (Ready && !Current.IsEmpty())
    {
        Model(Current, Seconds);
        BuiltAt = PriorStart;
    }
    if (Ready && Orders)
        Line->Apply(Orders, Seconds);
}
void Setting::Build(UWorld* Space, Film& Camera, int32 Id)
{
    if (!Draw.SurfacesReady())
        return;
    static const TCHAR* Environments[] = {TEXT("redwood"), TEXT("circuit"), TEXT("harbor"), TEXT("mesa")};
    Daylight = MakeUnique<Light>(Draw, Camera.Lens);
    Shell = Draw.Load(Id == 2 ? TEXT("loft") : TEXT("campus"));
    Desks = Draw.Load(TEXT("stations"));
    Apex = Draw.Load(TEXT("apex"));
    Beyond = Draw.Load(Environments[Id]);
    if (!Shell || !Desks || !Apex)
        return;
    Draw.Place(Shell);
    if (Id != 2)
        Draw.Place(Draw.Load(TEXT("garden")));
    Landscape = Draw.Place(Beyond);
    Daylight->District(Beyond, Landscape, Id);
    if (Beyond)
    {
        TArray<T> Trees;
        for (auto& K : Beyond->Marks)
            if (K.Key.StartsWith(TEXT("Tree_")))
                Trees.Add(K.Value.Location);
        if (!Trees.IsEmpty())
            Draw.Grove(Draw.Load(TEXT("forest")), Trees, Id == 0 ? 58000 : 28500);
    }
    if (FPaths::FileExists(Draw.Home / TEXT("tug.cny")))
    {
        Van = Draw.Load(TEXT("tug"));
        Tug = Draw.Place(Van, T::Identity, true);
    }
    if (Id == 1 && FPaths::FileExists(Draw.Home / TEXT("pitlane.cny")))
        Draw.Place(Draw.Load(TEXT("pitlane")));
    if (Id == 3 && FPaths::FileExists(Draw.Home / TEXT("sandstone.cny")))
        Draw.Place(Draw.Load(TEXT("sandstone")));
    Fixtures = Draw.Place(Desks);
    Draw.Place(Draw.Load(TEXT("instruments")));
    Ledger = Draw.Load(TEXT("archive"));
    if (Ledger)
    {
        Books = Draw.Place(Ledger);
        for (auto* Node : Books.Pivots)
            if (Node)
                Node->SetVisibility(false, true);
    }
    Hero = Draw.Place(Apex, ModelAt(Desks->Marks.FindChecked(TEXT("HeroModel")), .635));
    if (Id == 0)
    {
        Rail.Read(Beyond, TEXT("Grove_"), true);
        if (Beyond)
        {
            Water = MakeUnique<River>(Draw, *Beyond, Landscape);
            Residents = MakeUnique<Neighbors>(Draw, *Beyond);
        }
    }
    if (Id == 1)
    {
        Circuit.Read(Beyond, TEXT("Track_"), true);
        RaceTime = LastRaceTime = Arrived;
        Raceway = Draw.Place(Apex, T::Identity, true);
    }
    if (!Desktop)
        Desktop = MakeShared<DeskBrowser>();
    if (!Board)
        Board = MakeShared<DeskBrowser>();
    Screens = MakeUnique<Monitors>(Space, Draw.Host, Draw.Finish(TEXT("Display")), Draw.Finish(TEXT("Viewport")),
                                   *Desktop, *Board);
    auto* Studio = Draw.Load(TEXT("review"));
    Draw.Place(Studio);
    Conference = MakeUnique<Review>(Draw, Studio);
    People = MakeUnique<Team>(Draw, Desks, Shell, *Screens, Studio, AirService);
    People->Mice(Desks, Fixtures);
    Press = MakeUnique<Publication>(*this);
    Line = MakeUnique<Workshop>(*this);
    Guide = MakeUnique<Neighbors>(Draw, Desks->Neighbors);
    Camera.Site(Id, Desks);
    Camera.Spawn = Shell->Marks.FindChecked(TEXT("WalkA_00")).Location.GetLocation();
    // Clear the stair landing and the oncoming walkers behind the guide.
    if (Id == 2)
        Camera.Spawn.X += 175.;
    else
        Camera.Spawn.Y += 300.;
    Camera.Landscape = Beyond;
    Camera.Studio = Studio;
    Camera.Obstacle(Studio);
    Camera.Obstacle(Draw.Load(TEXT("instruments")));
    if (Id == 1 && Draw.Contains(TEXT("pitlane")))
        Camera.Obstacle(Draw.Load(TEXT("pitlane")));
    if (Id == 3 && Draw.Contains(TEXT("sandstone")))
        Camera.Obstacle(Draw.Load(TEXT("sandstone")));
    Camera.Obstacle(Shell);
    Camera.Obstacle(Beyond);
    Camera.Obstacle(Ledger);
    if (Id != 2)
        Camera.Obstacle(Draw.Load(TEXT("garden")));
    Ready = Beyond && Ledger && Studio && People->Cast.Num() >= 50;
}
Setting::~Setting()
{
    Line.Reset();
    Conference.Reset();
    Press.Reset();
    People.Reset();
    Screens.Reset();
    Daylight.Reset();
    if (IsValid(Draw.Host) && !Draw.Host->IsActorBeingDestroyed())
        Draw.Host->Destroy();
}
T Setting::SampleTram(const TCHAR* Name, double Progress) const
{
    const double P = FMath::Clamp(Progress, 0., 1.) * 128.;
    int I = FMath::Min(127, FMath::FloorToInt32(P));
    const auto* A = Beyond->Marks.Find(FString::Printf(TEXT("%s_%03d"), Name, I));
    const auto* B = Beyond->Marks.Find(FString::Printf(TEXT("%s_%03d"), Name, I + 1));
    T Out = T::Identity;
    if (A && B)
        Out.Blend(A->Location, B->Location, P - I);
    return Out;
}
void Setting::Train(double Seconds, Film& Camera)
{
    if (!Beyond)
        return;
    const double Local = Seconds - Arrived;
    // Four stops with an integral of a trapezoidal speed profile. The train
    // has four seconds for each ramp and three seconds to board per stop.
    const double Leg = FMath::FloorToDouble(Local / 21.);
    const double Cruise = FMath::Clamp(Local - Leg * 21. - 1.5, 0., 18.);
    const double Meters = Cruise < 4.    ? Cruise * Cruise / 8.
                          : Cruise > 14. ? 14. - FMath::Square(18. - Cruise) / 8.
                                         : Cruise - 2.;
    const double Distance = (Leg + Meters / 14.) * Rail.Length * .25;
    double Trolley = FMath::Fmod(Local + 6., 68.) / 34.;
    Trolley = FMath::SmoothStep(.074, 1., Trolley > 1. ? 2. - Trolley : Trolley);
    for (int I = 0; I < Beyond->Nodes.Num(); ++I)
    {
        auto& Bone = Beyond->Nodes[I];
        auto* Pivot = Landscape.Pivots[I];
        if (!Pivot)
            continue;
        if (Rail.Length > 0. && Bone.Name.ToString().StartsWith(TEXT("GroveCab")))
        {
            const int32 Car = Bone.Name.ToString().Right(1)[0] - 'A';
            if (Car < 0 || Car >= 6)
                continue;
            const double Along = Distance + (1 - Car % 3) * 760. + (Car >= 3 ? Rail.Length * .5 : 0.);
            auto Pose = Rail.Travel(Along);
            // Orient at the two bogies rather than a single sampling point.
            const V Heading = (Rail.At(Along + 242.) - Rail.At(Along - 242.)).GetSafeNormal2D();
            Pose.SetRotation(FRotationMatrix::MakeFromYZ(Heading, V::UpVector).ToQuat());
            Pivot->SetRelativeTransform(Pose);
            if (Car == 1 && Camera.Scene == TEXT("tram"))
                Camera.Attach(Pose.GetLocation(), Heading);
        }
        else if (Bone.Name == TEXT("GroveFerry") && Water)
        {
            Water->Advance(Local, Pivot, Camera);
            Daylight->SetFerryLights(Camera.Scene == TEXT("ferry") ? Camera.FerryLights : -1);
        }
        else if (Bone.Name == TEXT("HarborExpress"))
        {
            V Where = Bone.Rest.GetLocation();
            Where.Y = -22500. + FMath::Fmod(23100. + Local * 1380., 48000.);
            Pivot->SetRelativeLocation(Where);
            if (Camera.Scene == TEXT("ride"))
            {
                if (Where.Y > -13200 && Where.Y < 17800)
                    Camera.Attach(Where, V::RightVector);
                else
                {
                    Camera.Track = V::ZeroVector;
                    Camera.End = Shot(Point(145., 19., 37.), Point(40.8, 77., 12.), 55.8);
                }
            }
        }
        else if (Bone.Name == TEXT("tram_a") || Bone.Name == TEXT("tram_b"))
        {
            bool Forward = Bone.Name == TEXT("tram_a");
            auto Position = SampleTram(Forward ? TEXT("TramA") : TEXT("TramB"), Forward ? Trolley : 1. - Trolley);
            Pivot->SetRelativeTransform(Position);
            if (Forward && Camera.Scene == TEXT("ride"))
                Camera.Attach(Position.GetLocation(), Position.GetUnitAxis(EAxis::X));
        }
    }
}
bool Setting::Model(const FString& Code, double Seconds)
{
    if (Code == Exhibited)
        return true;
    Library* Model = Code.IsEmpty() ? Apex : Draw.Receive(Code);
    if (!Model || Model->Parts.Num() < 1)
        return false;
    Draw.Drop(Hero);
    const bool Centered = !Code.IsEmpty();
    Hero = Draw.Place(Model, ModelAt(Desks->Marks.FindChecked(TEXT("HeroModel")), .635, 90., Centered));
    const FString Old = Exhibited;
    Exhibited = Code;
    Line->Retire(Old);
    BuiltAt = Seconds;
    Press->Refit();
    return true;
}
void Setting::History(int32 Total, double Seconds)
{
    if (Total < 0 || !Ledger || Recorded == Total)
        return;
    const bool Added = Recorded >= 0 && Total > Recorded;
    Recorded = Total;
    const int32 LatestIndex = Total > 0 ? FMath::Min(71, Total - 1) : -1;
    Moved = -1;
    for (int I = 0; I < Ledger->Nodes.Num(); ++I)
    {
        auto* Node = Books.Pivots[I];
        if (!Node)
            continue;
        const FString Id = Ledger->Nodes[I].Name.ToString();
        if (!Id.StartsWith(TEXT("Volume_")))
            continue;
        int32 Index = FCString::Atoi(*Id.Right(2));
        Node->SetVisibility(Index < Total, true);
        Node->SetRelativeTransform(Ledger->Nodes[I].Rest);
        if (Index == LatestIndex)
            Moved = I;
    }
    Bound = Added ? Seconds : -5.;
}
void Setting::Step(double Seconds, Film& Camera)
{
    if (!People)
        return;
    // Sample the machinery before posing the crew. A finished ticket can
    // be replaced by the next one as soon as the station receives this frame.
    CanopyMotion::FShopInput Production{};
    if (Line)
    {
        Line->Step(Seconds, Camera, DeskPermission);
        Line->Motion(Production);
    }
    if (Press)
        Press->ProcessSheet(Seconds, Production.Paper);
    People->Production(Production);
    Camera.Pilot.Bodies.Reset();
    People->Update(Seconds, Camera);
    if (Residents)
        Residents->Update(Seconds - Arrived, Camera);
    if (Ledger && Bound >= 0. && Books.Pivots.IsValidIndex(Moved))
    {
        const double A = FMath::SmoothStep(.2, 1.8, Seconds - Bound);
        const auto& Rest = Ledger->Nodes[Moved].Rest;
        Books.Pivots[Moved]->SetRelativeLocation(Rest.GetLocation() + V(10. * (1. - A), 0., 0.));
        if (A >= 1.)
            Bound = -5.;
    }
    if (Raceway.Parent && Circuit.Length > 0.)
    {
        const auto Along = [](double Time) { return 1910. * Time + 422. - 340. * FMath::Sin(Time * 1.09); };
        const double Elapsed = FMath::Max(0., Seconds - LastRaceTime);
        LastRaceTime = Seconds;
        // Bound each swept segment even at the fastest scene clock. Stop
        // before the nose reaches the guide, and resume without catching up.
        const int Steps = Camera.Scene == TEXT("player") ? FMath::Max(1, FMath::CeilToInt(Elapsed * 50.)) : 1;
        for (int I = 0; I < Steps; ++I)
        {
            const double Next = RaceTime + Elapsed / Steps;
            if (Camera.Scene == TEXT("player"))
            {
                const T Predicted = Circuit.Travel(Along(Next));
                const V Local = Predicted.InverseTransformPosition(Camera.Pilot.Feet);
                if (FMath::Abs(Local.X) < 157. && Local.Y > 0. && Local.Y < 315. && FMath::Abs(Local.Z) < 172.)
                    break;
            }
            RaceTime = Next;
        }
        const double Travel = Along(RaceTime);
        auto At = Circuit.Travel(Travel);
        Raceway.Parent->SetRelativeTransform(At);
        for (int I = 0; I < Raceway.Pivots.Num(); ++I)
        {
            const bool Front = Apex->Nodes[I].Name.ToString().StartsWith(TEXT("RimFront"));
            Raceway.Pivots[I]->SetRelativeRotation(FQuat(V::ForwardVector, -Travel / (Front ? 34.2 : 35.4)));
        }
        if (Camera.Scene == TEXT("ride"))
            Camera.Attach(At.GetLocation(), At.GetUnitAxis(EAxis::Y));
    }
    if (Tug.Parent && Van)
    {
        double Shuttle = FMath::Fmod(Seconds - ShuttleDelay + 11., 61.) / 30.5;
        double X = FMath::SmoothStep(.11, 1., Shuttle > 1. ? 2. - Shuttle : Shuttle);
        auto* A = Van->Marks.Find(TEXT("Van_000"));
        auto* B = Van->Marks.Find(TEXT("Van_128"));
        if (A && B)
        {
            auto Location = FMath::Lerp(A->Location.GetLocation(), B->Location.GetLocation(), X);
            // Reserve the chassis footprint plus the guide's shoulder clearance.
            const V Margin(222., 110., 175.);
            const FBox Next(Location - Margin, Location + Margin);
            if (Camera.Scene == TEXT("player") && Camera.ShuttleBounds.IsValid && Next.IsInside(Camera.Pilot.Feet))
                ShuttleDelay += Seconds - LastShuttleTime;
            else
                Camera.ShuttleBounds = Next;
            LastShuttleTime = Seconds;
            Location = Camera.ShuttleBounds.GetCenter();
            Tug.Parent->SetRelativeLocation(Location);
            for (int I = 0; I < Tug.Pivots.Num(); ++I)
                if (Tug.Pivots[I] && Van->Nodes[I].Name.ToString().StartsWith(TEXT("tire")))
                    Tug.Pivots[I]->SetRelativeRotation(FQuat(V::RightVector, Location.X / 30.4));
        }
    }
    Train(Seconds, Camera);
    if (Camera.Scene == TEXT("player") || Cargo)
    {
        for (const auto* Set : {&Landscape, &Fixtures, &Raceway, &Books})
            for (const auto* Piece : Set->Articulated)
                if (Piece->IsVisible())
                    Camera.Pilot.Bodies.Add(Piece->Bounds.GetBox());
        for (const auto* Piece : Hero.Pieces)
            Camera.Pilot.Bodies.Add(Piece->Bounds.GetBox());
    }
}
World::World(UWorld* InSpace) : Space(InSpace), Camera(InSpace), Photos(InSpace)
{
    FParse::Value(FCommandLine::Get(), TEXT("CanopyMap="), Wanted);
    CustomLight = FParse::Value(FCommandLine::Get(), TEXT("CanopyTime="), Time);
    Change(FMath::Clamp(Wanted, 0, 3));
    FString ShotName;
    if (FParse::Value(FCommandLine::Get(), TEXT("CanopyView="), ShotName))
        Camera.Take(ShotName, 0, true);
}
World::~World() = default;
void World::PrepareTravel()
{
    // Geometry built from descriptions has a one-off CPU cost. Keep that
    // cost inside the opening sequence on machines with ample headroom.
    // The factory caches buffers, never an extra world or lighting rig.
    constexpr uint64 GiB = 1024ull * 1024ull * 1024ull;
    const auto Mem = FPlatformMemory::GetStats();
    if (!Station.Valid() || FParse::Param(FCommandLine::Get(), TEXT("CanopyOnDemand")) ||
        Mem.TotalPhysical < 20 * GiB || Mem.AvailablePhysical < 4 * GiB ||
        GRHIGlobals.GpuInfo.DedicatedVideoMemory < 7 * GiB)
        return;

    static const TCHAR* Parts[] = {TEXT("campus"),    TEXT("garden"),  TEXT("forest"),  TEXT("loft"),
                                   TEXT("harbor"),    TEXT("circuit"), TEXT("pitlane"), TEXT("mesa"),
                                   TEXT("sandstone"), TEXT("redwood")};
    TArray<FString> Requested;
    for (const TCHAR* Name : Parts)
    {
        const bool Optional =
            FCString::Strcmp(Name, TEXT("pitlane")) == 0 || FCString::Strcmp(Name, TEXT("sandstone")) == 0;
        if (!Floor->Draw.Contains(Name) &&
            (!Optional || FPaths::FileExists(Floor->Draw.Home / (FString(Name) + TEXT(".cny")))))
            Requested.Add(Name);
    }
    TravelTotal = Requested.Num();
    const double At = FPlatformTime::Seconds();
    for (const FString& Name : Requested)
    {
        if (FPlatformMemory::GetStats().AvailablePhysical < 3 * GiB)
            break;
        Report();
        if (!Floor->Draw.Load(Name))
            break;
        ++TravelLoaded;
    }
    UE_LOG(LogTemp, Display, TEXT("Canopy travel cache prepared %d/%d libraries in %.3fs"), TravelLoaded, TravelTotal,
           FPlatformTime::Seconds() - At);
    TravelLoaded = TravelTotal = 0;
}
void World::Change(int32 Id)
{
    const double Start = FPlatformTime::Seconds();
    Ready = false;
    Map = Wanted = Id;
    Report();
    if (!CustomLight)
    {
        if (Map == 0)
            Time = 16.21;
        if (Map == 1)
            Time = 15.86;
        if (Map == 2)
            Time = 16.37;
        if (Map == 3)
            Time = 16.19;
    }
    if (Floor)
        Floor->Rearrange(Space, Camera, Id, SceneTime);
    else
    {
        Floor = MakeUnique<Setting>(Space, Camera, Id);
        if (Floor->Ready)
            PrepareTravel();
        if (Floor->Board && FApp::CanEverRender())
            FirstDisplayDeadline = FPlatformTime::Seconds() + 16.;
    }
    Ready = Floor->Ready;
    if (Latest && Floor->People)
        Control(Latest);
    LoadTime = FPlatformTime::Seconds() - Start;
    LastFrame = Station.LastSeen = FPlatformTime::Seconds();
    UE_LOG(LogTemp, Display, TEXT("Canopy opened map %d in %.2fs: %lld triangles, %d draw groups, %.1f MB on disk"),
           Map, LoadTime, Floor->Draw.Triangles, Floor->Draw.DrawSets, Floor->Draw.Memory / 1e6);
    GEngine->ForceGarbageCollection(false);
    Report();
}
void World::SelectTeam(int32 Seat, bool Cut, bool Refresh)
{
    if (!Floor || !Floor->People || !Floor->People->Spots.IsValidIndex(Seat))
        return;
    auto& Actors = *Floor->People;
    const auto& Job = Actors.Cast[Seat].Job;
    const FString Agent = Word(Job, TEXT("id"));
    const FString Turn = Word(Job, TEXT("receipt"));
    auto Crew = Actors.GroupFor(Seat);
    // A replacement session can reuse the same desk. Do not silently
    // transfer an earlier user's team selection to the replacement.
    if (Crew.Num() < 2 || Agent.IsEmpty() || (Refresh && (Agent != TeamAgent || Turn != TeamTurn)))
    {
        if (Refresh)
            Camera.Take(TEXT("home"));
        TeamSeats.Reset();
        return;
    }
    if (Refresh && Crew == TeamSeats)
        return;
    TeamAgent = Agent;
    TeamTurn = Turn;
    TeamAnchor = Seat;
    TeamSeats = MoveTemp(Crew);
    Camera.FrameTeam(TeamSeats, Actors.Spots, Cut);
}

void World::Control(const J& Message)
{
    const FString Op = Word(Message, TEXT("type"));
    const FString Key = TEXT("value");
    const double Value = Num(Message, *Key);
    // The local controller can safely retry a dropped camera request.
    // Never replay an older selection or restart a flight already in progress.
    const double Incoming = Num(Message, TEXT("cameraSerial"));
    const bool HasReceipt = Incoming > 0. && Incoming <= MAX_int32;
    if (HasReceipt && Incoming <= CameraReceipt)
        return;
    // Two controls can arrive in one socket drain. Rebuild the destination
    // before applying and acknowledging a view that belongs to it. Leave
    // consecutive map requests coalesced until a camera actually needs it.
    if (Map != Wanted && Op != TEXT("map") &&
        (HasReceipt || Op == TEXT("view") || Op == TEXT("team") || Op == TEXT("seat") || Op == TEXT("trio") ||
         Op == TEXT("code") || Op == TEXT("hands") || Op == TEXT("face") || Op == TEXT("tools") ||
         Op == TEXT("files") || Op == TEXT("pick")))
        Change(Wanted);
    if (HasReceipt)
        CameraReceipt = int32(Incoming);
    if (Op == TEXT("flight") && Floor && Floor->People && Camera.Scene == TEXT("kestrel"))
    {
        Floor->People->Aviator.command(Message);
        return;
    }
    if (Op == TEXT("frame"))
    {
        Latest = Message;
        Floor->DeskPermission = Flag(Message, TEXT("projecting"));
        if (Floor->People)
            Floor->People->Frame(Message);
        if (Camera.Scene == TEXT("team"))
            SelectTeam(TeamAnchor, false, true);
        if (Floor->Conference)
            Floor->Conference->Receive(Message);
        const J* Log = nullptr;
        if (Message->TryGetObjectField(TEXT("history"), Log))
            Floor->History(FMath::FloorToInt32(Num(*Log, TEXT("completed"), 0)), SceneTime);
    }
    else if (Op == TEXT("workshop") && Floor->Line && Ready)
    {
        if (!Floor->Orders || Num(Message, TEXT("revision")) >= Num(Floor->Orders, TEXT("revision")))
        {
            Floor->Orders = Message;
            Floor->Line->Apply(Message, SceneTime);
        }
    }
    else if (Op == TEXT("map"))
        Wanted = FMath::Clamp(int(Value), 0, 3);
    else if (Op == TEXT("team") && Ready)
        SelectTeam(int32(Value), Flag(Message, TEXT("cut")), false);
    else if (Op == TEXT("view"))
        Camera.Take(Word(Message, *Key), int(Num(Message, TEXT("seat"), -1)), Flag(Message, TEXT("cut")));
    else if (Op == TEXT("seat") || Op == TEXT("code") || Op == TEXT("face") || Op == TEXT("hands") ||
             Op == TEXT("trio") || Op == TEXT("tools") || Op == TEXT("files"))
        Camera.Take(Op, int(Value), Flag(Message, TEXT("cut")));
    else if (Op == TEXT("pause"))
        Paused = Flag(Message, *Key, !Paused);
    else if (Op == TEXT("time"))
    {
        Time = FMath::Clamp(Value, 0., 23.999);
        Cycle = 0.;
        CustomLight = true;
    }
    else if (Op == TEXT("rate"))
        Rate = FMath::Clamp(Value, .12, 3.);
    else if (Op == TEXT("budget"))
    {
        const int Next = Value < 20. ? 12 : Value < 45. ? 30 : 60;
        if (Next != Limit)
        {
            Limit = Next;
            GEngine->SetMaxFPS(float(Limit));
        }
    }
    else if (Op == TEXT("cycle"))
    {
        Cycle = Flag(Message, *Key) ? 1. : 0.;
        CustomLight = true;
    }
    else if (Op == TEXT("drift"))
        Camera.Drift = Flag(Message, *Key);
    else if (Op == TEXT("pick") && Floor->People)
    {
        int32 Id = Camera.Pick(Num(Message, TEXT("x")), Num(Message, TEXT("y")), Floor->People->Spots);
        if (Id >= 0)
            Camera.Take(TEXT("seat"), Id);
    }
    else if (Op == TEXT("object") && Floor->Ready)
        Floor->Model(Word(Message, *Key), SceneTime);
    else if (Op == TEXT("original") && Floor->Ready)
        Floor->Model(FString(), SceneTime);
    else if (Op == TEXT("reprint") && Floor->Ready)
    {
        Floor->BuiltAt = SceneTime;
        Floor->Press->Start(SceneTime);
    }
    else if (Op == TEXT("photo") && Ready)
        Photos.Request(Word(Message, *Key));
    else if (Op == TEXT("quit"))
        FPlatformMisc::RequestExit(false);
    else
        Camera.Steer(Message);
}
void World::Report()
{
    if (!Station.Valid())
        return;
    J M = MakeShared<FJsonObject>();
    M->SetStringField(TEXT("type"), TEXT("stats"));
    M->SetNumberField(TEXT("map"), Map);
    if (Floor && !Floor->Draw.SurfacesReady())
        M->SetBoolField(TEXT("materialError"), true);
    // Keep ticking the scene and the browser under the loading illustration.
    // Only the first reveal needs to wait for an authorized desk paint.
    if (Ready && FirstDisplayDeadline > 0.)
    {
        if (Floor->Board && Floor->Board->Serial() > 0)
        {
            FirstDisplayDeadline = 0.;
            UE_LOG(LogTemp, Display, TEXT("Canopy entry: workstation paint confirmed"));
        }
        else if (FPlatformTime::Seconds() >= FirstDisplayDeadline)
        {
            FirstDisplayDeadline = 0.;
            UE_LOG(LogTemp, Warning, TEXT("Canopy entry: workstation paint timed out"));
        }
    }
    M->SetBoolField(TEXT("ready"), Ready && FirstDisplayDeadline == 0.);
    if (TravelTotal > 0)
    {
        M->SetNumberField(TEXT("travelLoaded"), TravelLoaded);
        M->SetNumberField(TEXT("travelTotal"), TravelTotal);
    }
    M->SetNumberField(TEXT("scene"), SceneTime);
    M->SetStringField(TEXT("view"), Camera.Scene);
    if (Camera.Scene == TEXT("ferry") && Floor && Floor->Water)
        Floor->Water->Report(M, Camera);
    M->SetNumberField(TEXT("time"), Time);
    M->SetNumberField(TEXT("speed"), Rate);
    M->SetNumberField(TEXT("frame"), Frames);
    M->SetNumberField(TEXT("fps"), FPS);
    M->SetNumberField(TEXT("target"), Limit);
    M->SetNumberField(TEXT("ms"), Average * 1000.);
    if (GameMs > 0.)
        M->SetNumberField(TEXT("game_ms"), GameMs);
    if (RenderMs > 0.)
        M->SetNumberField(TEXT("render_ms"), RenderMs);
    if (GpuMs > 0.)
        M->SetNumberField(TEXT("gpu_ms"), GpuMs);
    M->SetNumberField(TEXT("load"), LoadTime);
    M->SetNumberField(TEXT("selected"), Camera.Seat);
    M->SetNumberField(TEXT("cameraSerial"), CameraReceipt);
    if (Camera.Scene == TEXT("team") && TeamSeats.Num() >= 2)
    {
        TArray<TSharedPtr<FJsonValue>> Members;
        for (int32 Member : TeamSeats)
            Members.Add(MakeShared<FJsonValueNumber>(Member));
        M->SetArrayField(TEXT("members"), MoveTemp(Members));
    }
    M->SetBoolField(TEXT("paused"), Paused);
    M->SetBoolField(TEXT("cycle"), Cycle > 0.);
    M->SetBoolField(TEXT("drift"), Camera.Drift);
    if (Floor && Floor->People)
    {
        if (Camera.Scene == TEXT("kestrel"))
            M->SetObjectField(TEXT("flight"), Floor->People->Aviator.report());
        M->SetNumberField(TEXT("triangles"), double(Floor->Draw.Triangles));
        M->SetNumberField(TEXT("volumes"), FMath::Clamp(Floor->Recorded, 0, 72));
        M->SetStringField(TEXT("object"), Floor->Exhibited);
        if (Floor->Line)
        {
            M->SetObjectField(TEXT("workshop"), Floor->Line->Report());
            if (Floor->BuiltAt >= 0.)
                M->SetNumberField(TEXT("progress"), Floor->Line->Progress(Floor->Exhibited));
        }
        M->SetArrayField(TEXT("pins"), Camera.Pins(Floor->People->Spots));
        TArray<TSharedPtr<FJsonValue>> Near;
        for (int32 Seat : Floor->Screens->Near())
            Near.Add(MakeShared<FJsonValueNumber>(Seat));
        M->SetArrayField(TEXT("near"), MoveTemp(Near));
    }
    if (auto* Viewport = Space->GetGameViewport(); Viewport && Viewport->Viewport)
    {
        FIntPoint Size = Viewport->Viewport->GetSizeXY();
        M->SetNumberField(TEXT("width"), Size.X);
        M->SetNumberField(TEXT("height"), Size.Y);
    }
    Station.Send(M);
}
void World::Tick(float DeltaSeconds)
{
    const double Stamp = FPlatformTime::Seconds();
    const double Step = FMath::Max(.0001, Stamp - LastFrame);
    LastFrame = Stamp;
    if (Step < 1.)
    {
        Average = Average > 0. ? FMath::Lerp(Average, Step, 1. - FMath::Exp(-Step * 1.95)) : Step;
        FPS = 1. / Average;
        // The three pipelines overlap. Track them independently and skip
        // unavailable GPU queries rather than inferring GPU time from FPS.
        const double Weight = 1. - FMath::Exp(-Step * 2.8);
        auto UpdateCost = [Weight](double& Value, uint32 Cycles)
        {
            const double Ms = FPlatformTime::ToMilliseconds(Cycles);
            if (Ms > 0. && Ms < 1000.)
                Value = Value > 0. ? FMath::Lerp(Value, Ms, Weight) : Ms;
        };
        UpdateCost(GameMs, GGameThreadTime);
        UpdateCost(RenderMs, GRenderThreadTime);
        UpdateCost(GpuMs, RHIGetGPUFrameCycles());
    }
    ++Frames;
    if (Frames == 5 || Frames == 170)
        GEngine->SetMaxFPS(float(Limit));
    Station.Read([this](const J& Msg) { Control(Msg); });
    if (Station.Valid() && Stamp - Station.LastSeen > 120.)
        FPlatformMisc::RequestExit(false);
    if (Map != Wanted)
        Change(Wanted);
    const double DT = FMath::Clamp(double(DeltaSeconds), 0., .11);
    if (!Paused)
    {
        SceneTime += DT * Rate;
        Time = FMath::Fmod(Time + Cycle * DT * Rate / 32., 24.);
    }
    if (Floor && Floor->People)
    {
        Floor->Step(SceneTime, Camera);
        if (Camera.Scene == TEXT("player") && !Floor->Cargo)
            Floor->Cargo = MakeUnique<Freight>(Floor->Draw.Host, *Floor->Desks, Camera);
        if (Floor->Cargo)
            Floor->Cargo->Update(Camera, Paused);
        Camera.Move(DT, Floor->Cargo.Get());
        Floor->Guide->Play(Camera, DT);
        Floor->Daylight->Update(SceneTime, Time, Map, Camera.Now.Range);
        Floor->People->Reflect(Floor->Draw, Camera.Eye, Time);
        Floor->Screens->Tick(SceneTime, Paused ? 0. : Rate, Camera);
        Floor->Press->Update(SceneTime, Camera);
        Floor->Conference->Update(SceneTime, Camera.Eye);
    }
    if (Stamp - Pulse > .11)
    {
        Pulse = Stamp;
        Report();
    }
}
} // namespace Canopy
