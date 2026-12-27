#pragma once
#include "Team.h"
#include "Wake.h"
#include "UObject/StrongObjectPtr.h"

class UTexture2D;
class UCanvasRenderTarget2D;
namespace Canopy
{
class River
{
public:
    River(Fabric& Scene, Library& District, const Placement& Parts);
    void Report(const J& Message, const Film& Camera) const;
    void Advance(double Seconds, USceneComponent* Boat, Film& Camera);

private:
    Route Channel;
    USceneComponent* Wheel = nullptr;
    USceneComponent* Lever = nullptr;
    UCanvasRenderTarget2D* Instruments = nullptr;
    TStrongObjectPtr<UTexture2D> Chart;
    T WheelRest, BoatPose;
    double LastPaint = -1.;
    UCanvasRenderTarget2D* MountInstruments(Fabric& Scene, USceneComponent* Parent);
    void Paint(const Film& Camera, double Time);
    Estuary::Wake Surface;
    Estuary::Helm Pilot;
    double Berth = 0.;
    int64 Tick = -1;
    UMaterialInstanceDynamic* Material;
    UTexture2D* Field;
    struct Drop
    {
        V Origin = V::ZeroVector, Velocity = V::ZeroVector;
        double Born = -1.;
    };
    UInstancedStaticMeshComponent* Beads = nullptr;
    TArray<Drop> Spray;
    TArray<T> Previous, Current;
    void Emit(const Estuary::Hull& Hull, const T& Pose, double Time);
    void Scatter(double Time);
    Estuary::Hull Position(T& Pose) const;
    void Upload();
};
} // namespace Canopy
