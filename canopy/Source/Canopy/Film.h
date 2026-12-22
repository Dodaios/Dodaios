#pragma once
#include "Fabric.h"
class ACameraActor;
class APlayerController;
class UCameraComponent;
namespace Canopy
{
class Freight;
struct Shot
{
    V Focus;
    double Range = 20000., Yaw = -90., Pitch = -40., Fov = 24.;
    Shot() : Focus(V::ZeroVector) {}
    Shot(V Eye, V Aim, double Angle);
    V Position() const { return Focus - R(Pitch, Yaw, 0.).Vector() * Range; }
};
class Film
{
public:
    explicit Film(UWorld* Space);
    bool Take(FString Name, int Id = -1, bool Cut = false);
    void FrameTeam(const TArray<int32>& Crew, const TArray<V>& Sites, bool Cut);
    void Steer(const J& Event);
    void Attach(V Position, V Forward, double Boarding = 0.);
    void Ferry(const T& Pose);
    bool Piloting = false, Powered = true, Lever = false, ChartDetail = false;
    int FerryLights = -1;
    bool Screen(V Place, FVector2D& UV) const;
    double Rudder = 0., Throttle = 0., InputTime = 0.;
    int FerryView = 0;
    void Move(float Seconds, Freight* Cargo);
    void PilotView(V From, FQuat Look, double Fov);
    const TArray<TSharedPtr<Sight>>& Surfaces() const { return Walls; }
    void Obstacle(Library* Section);
    bool InFrame(V Center, double Radius) const;
    double StairLift = 0.;
    int Pick(double X, double Y, const TArray<V>& Sites) const;
    TArray<TSharedPtr<FJsonValue>> Pins(const TArray<V>& Sites) const;
    void Site(int Zone, Library* Stations);
    ACameraActor* Rig;
    UCameraComponent* Lens;
    APlayerController* Viewer = nullptr;
    struct Player
    {
        V Feet = V::ZeroVector, Input = V::ZeroVector;
        double Yaw = 0., Height = 0., SpeedZ = 0., Distance = 0., Remaining = 0.;
        TArray<FBox> Bodies;
        static FBox Robot(V Origin);
        bool Approaching(V Previous, V Next) const;
        void Advance(double Delta, double CameraYaw, const TArray<TSharedPtr<Sight>>& Obstacles, const FBox& Shuttle,
                     Freight* Cargo = nullptr);
    } Pilot;
    V Spawn = V::ZeroVector;
    FBox ShuttleBounds = FBox(ForceInit);
    Shot Now;
    Shot End;
    FString Scene = TEXT("home");
    int32 Seat = -1;
    int32 Map = 0;
    bool Drift = false;
    V Eye = V::ZeroVector;
    V Track = V::ZeroVector;
    Library* Desks = nullptr;
    Library* Studio = nullptr;
    Library* Landscape = nullptr;
    bool Following = false;

private:
    TArray<TSharedPtr<Sight>> Walls;
    double Clearance = 1.;
    bool Snapped = false;
    TOptional<FQuat> PilotLook;
    double Ease = 7.;
    Shot Start;
    Shot TeamShot;
    bool InTransit = false;
    bool ShoulderToScreen = false;
    double FlightTime = 0.;
    double Rise = 0.;
    V Detour = V::ZeroVector;
    double SwitchAge = 0.;
    double Ground(const V& Position) const;
    void RouteFlight();
    Shot SampleFlight(double U) const;
    void AdvancePlayer(double Delta, Freight* Cargo);
    void Fly(double Delta);
};
} // namespace Canopy
