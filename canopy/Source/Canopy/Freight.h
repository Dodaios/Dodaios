#pragma once
#include "Fabric.h"

class UBoxComponent;
class UProceduralMeshComponent;

namespace Canopy
{
class Film;

// Chaos owns the loose cases. Route-driven actors remain kinematic.
class Freight
{
public:
    Freight(AActor* Owner, const Library& Stations, const Film& Camera);
    void Update(const Film& Camera, bool Paused);
    bool Push(const FBox& Sweep, V Step, double Speed);

private:
    struct Load
    {
        UBoxComponent* Body = nullptr;
        V Home = V::ZeroVector, Anchor = V::ZeroVector;
        V Linear = V::ZeroVector, Angular = V::ZeroVector;
    };
    void Surface(const Film& Camera);
    void Follow(int Index, const FBox& Bounds);
    AActor* Host;
    UProceduralMeshComponent* Floor = nullptr;
    TArray<Load> Loads;
    TArray<UBoxComponent*> Movers;
    bool Frozen = false;
};
} // namespace Canopy
