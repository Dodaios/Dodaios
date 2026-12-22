#pragma once
#include "Fabric.h"
#include "Keyboard.h"
#include "Kestrel.h"
#include "Pilot.h"
#include "RobotMotion.h"
#include "ShopMotion.h"

class UInstancedStaticMeshComponent;
class USceneCaptureComponentCube;
namespace Canopy
{
struct Route
{
    TArray<V> Knots;
    TArray<double> Arc;
    CanopyMotion::TWalkPlan<V> Walking;
    double Length = 0;
    void Read(Library* Map, const TCHAR* Pattern, bool Closed = false);
    V At(double S) const;
    T Travel(double S, double Side = 0.) const;
};

class Monitors;
class Film;
struct Passenger
{
    FString Id;
    FName Badge;
    bool operator==(const Passenger& Other) const { return Id == Other.Id; }
};
using Flights = Kestrel::Service<Passenger>;
struct Body
{
    T Mount;
    bool Visible = true;
    FString Occupant;
    double Waiting = 0.;
    FName Badge;
    CanopyMotion::EMode Mode = CanopyMotion::EMode::Desk;
    CanopyMotion::EShopPost Post = CanopyMotion::EShopPost::None;
    CanopyMotion::FDeskMotion Desk;
    CanopyMotion::FTypist Typist;
    J Job;
    TArray<T> Bones;
};
class Team
{
public:
    Team(Fabric& Scene, Library* Stations, Library* Hall, Monitors& Screens, Library* Studio, Flights& Service);
    void Update(double Seconds, Film& Camera);
    void Reflect(Fabric& Scene, const V& Eye, double Time);
    void Production(const CanopyMotion::FShopInput& Input) { Machines = Input; }
    void Frame(const J& Message);
    // The mouse on a desk slides with the hand that holds it.
    void Mice(Library* Stations, const Placement& Fixtures);
    TArray<int32> GroupFor(int32 Seat) const;
    TArray<V> Spots;
    TArray<Body> Cast;
    TArray<Route> Paths;
    Pilot Aviator;

private:
    struct Cluster
    {
        UInstancedStaticMeshComponent* Mesh;
        TArray<T> Positions, Last;
        FName Filter;
    };
    void Add(T Mount, FName Badge, CanopyMotion::EMode Mode,
             CanopyMotion::EShopPost Post = CanopyMotion::EShopPost::None);
    void Pose(Body& Person, int32 Index, double Clock, const Film& Camera);
    void Transfer(double Seconds, Film& Camera);
    Flights& Service;
    Placement Terminal;
    Library* Aircraft = nullptr;
    USceneComponent* Fuselage = nullptr;
    TSharedPtr<class RampView, ESPMode::ThreadSafe> Ramp;
    USceneCaptureComponentCube* Probe = nullptr;
    double ProbeHour = -100., ProbeAt = -100.;
    double Shaft = 0.;
    int32 Riders = INDEX_NONE;
    bool SeatingChanged = true;
    bool WasFlying = false;
    Monitors& Screens;
    CanopyMotion::FShopInput Machines;
    CanopyMotion::FShopMotion FloorMotion;
    Library* Template;
    TArray<Cluster> Groups;
    TArray<int32> JointIds;
    TSet<FName> Shapes;
    struct Mouse
    {
        USceneComponent* Node = nullptr;
        T Rest;
    };
    TArray<Mouse> Pointers;
    TUniquePtr<Keyboard> Keys;
    bool Dirty = true;
    bool Settled = false;
    double LastTime = -100.;
    double Elevation = 0.;
};
} // namespace Canopy
