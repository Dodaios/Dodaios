#pragma once
#include "Fabric.h"
#include "Keyboard.h"
#include "RobotMotion.h"
#include "ShopMotion.h"

class UInstancedStaticMeshComponent;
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
struct Body
{
    T Mount;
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
    Team(Fabric& Scene, Library* Stations, Library* Hall, Monitors& Screens, Library* Studio);
    void Update(double Seconds, Film& Camera);
    void Production(const CanopyMotion::FShopInput& Input) { Machines = Input; }
    void Frame(const J& Message);
    // The mouse on a desk slides with the hand that holds it.
    void Mice(Library* Stations, const Placement& Fixtures);
    TArray<int32> GroupFor(int32 Seat) const;
    TArray<V> Spots;
    TArray<Body> Cast;
    TArray<Route> Paths;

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
