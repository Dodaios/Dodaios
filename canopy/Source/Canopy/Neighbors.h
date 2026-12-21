#pragma once
#include "Team.h"
#include "Relay.h"

namespace Canopy
{
class Neighbors
{
public:
    Neighbors(Fabric& Scene, Library& District);
    Neighbors(Fabric& Scene, const TMap<FString, UStaticMesh*>& Parts);
    void Play(const Film& Camera, double Delta);
    void Update(double Seconds, Film& Camera);

private:
    struct Batch
    {
        UInstancedStaticMeshComponent* Mesh = nullptr;
        TArray<T> Poses, Previous;
        void Submit();
    };
    void Pose(const T& Root, const Neighborhood::Trip& Trip, int Style, double Glance, bool Jumping);
    double Phase = 0., Blend = 0.;
    bool Visible = false;
    void Walk(const Route& Path, int Pairs, int Start, double Seconds, const Film& Camera);
    Batch Bodies[3], Heads[3], Thigh, Shin, Boot, Arm, Forearm, Parcel;
    Route Inner, Outer;
    TArray<V> Feet;
    T Follow = T::Identity;
    double Last = -1.;
    bool Ready = false, Settled = false;
};
} // namespace Canopy
