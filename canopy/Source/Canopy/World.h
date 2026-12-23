#pragma once
#include "Fabric.h"
#include "Link.h"
#include "Film.h"
#include "Light.h"
#include "Team.h"
#include "Monitors.h"
#include "NativePhoto.h"

namespace Canopy
{
class Publication;
class Review;
class River;
class Neighbors;
class Workshop;
class Freight;
struct Setting
{
    explicit Setting(UWorld* Space, Film& Camera, int32 Id);
    ~Setting();
    void Build(UWorld* Space, Film& Camera, int32 Id);
    void Rearrange(UWorld* Space, Film& Camera, int32 Id, double Seconds);
    double Arrived = 0., ShuttleDelay = 0., LastShuttleTime = 0.;
    void Step(double Seconds, Film& Camera);
    bool Model(const FString& Code, double Seconds);
    FString Exhibited;
    double BuiltAt = -1.;
    void Train(double Seconds, Film& Camera);
    T SampleTram(const TCHAR* Name, double Progress) const;
    Fabric Draw;
    Library* Desks = nullptr;
    Library* Shell = nullptr;
    Library* Beyond = nullptr;
    Library* Apex = nullptr;
    Placement Fixtures;
    Placement Landscape;
    Placement Raceway;
    Placement Hero;
    Placement Books;
    Library* Ledger = nullptr;
    int32 Recorded = -1;
    int32 Moved = 0;
    double Bound = -5.;
    void History(int32 Total, double Seconds);
    Placement Tug;
    Library* Van = nullptr;
    Route Circuit, Rail;
    double RaceTime = 0., LastRaceTime = 0.;
    TUniquePtr<River> Water;
    TUniquePtr<Freight> Cargo;
    TUniquePtr<Neighbors> Residents, Guide;
    J Orders;
    bool DeskPermission = false;
    TSharedPtr<class DeskBrowser> Desktop, Board;
    TUniquePtr<Monitors> Screens;
    Flights AirService;
    TUniquePtr<Team> People;
    TUniquePtr<Light> Daylight;
    TUniquePtr<Publication> Press;
    TUniquePtr<Workshop> Line;
    TUniquePtr<Review> Conference;
    bool Ready = false;
};
class World
{
public:
    explicit World(UWorld* Space);
    ~World();
    void Tick(float DeltaSeconds);

private:
    void Change(int32 Id);
    void PrepareTravel();
    void SelectTeam(int32 Seat, bool Cut, bool Refresh);
    void Control(const J& Message);
    void Report();
    UWorld* Space;
    Link Station;
    Film Camera;
    NativePhoto Photos;
    TUniquePtr<Setting> Floor;
    TArray<int32> TeamSeats;
    int32 TeamAnchor = INDEX_NONE;
    FString TeamAgent, TeamTurn;
    int32 Map = -1;
    int32 Wanted = 0;
    double SceneTime = 0., Time = 15.12, Rate = 1., Pulse = 0., FPS = 0., Average = 0., LastFrame = 0.;
    double LoadTime = 0., Cycle = 0.;
    double FirstDisplayDeadline = 0.;
    double GameMs = 0., RenderMs = 0., GpuMs = 0.;
    int32 Frames = 0;
    int32 CameraReceipt = 0;
    int32 Limit = 60;
    // The next library is the last entry.
    TArray<FString> Travel = {TEXT("redwood"), TEXT("sandstone"), TEXT("mesa"),   TEXT("pitlane"), TEXT("circuit"),
                              TEXT("harbor"),  TEXT("loft"),      TEXT("forest"), TEXT("garden"),  TEXT("campus")};
    bool Paused = false, Ready = false, CustomLight = false;
    J Latest;
};
} // namespace Canopy
