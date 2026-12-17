#pragma once
#include "Team.h"

namespace Canopy
{
class Neighbors
{
public:
    Neighbors(Fabric& Scene, Library& District);
    void Update(double Seconds, Film& Camera);

private:
    struct Batch
    {
        UInstancedStaticMeshComponent* Mesh = nullptr;
        TArray<T> Poses, Previous;
        void Submit();
    };
    void Walk(const Route& Path, int Pairs, int Start, double Seconds);
    Batch Bodies[3], Heads[3], Thigh, Shin, Boot, Arm, Forearm, Parcel;
    Route Inner, Outer;
    T Follow = T::Identity;
    double Last = -1.;
    bool Ready = false, Settled = false;
};
} // namespace Canopy
