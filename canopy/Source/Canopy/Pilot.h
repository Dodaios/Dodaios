#pragma once
#include "Fabric.h"
#include "FlightDeck.h"

class UProceduralMeshComponent;
namespace Canopy
{
class Film;
struct Pilot
{
    Kestrel::FlightDeck Deck;
    void command(const J& Message);
    void view(Film& Camera, USceneComponent* Plane, double Seconds);
    void effects(double Seconds);
    void setup(Fabric& Scene, USceneComponent* Plane, const Library& Aircraft, const Placement& Terminal);
    J report() const;
    double floor(double X, double Y) const;
    const TArray<uint8>* Heights = nullptr;
    int Width = 544;
    V Pad;
    UProceduralMeshComponent* Exhaust[4]{};
    UProceduralMeshComponent* Stream = nullptr;
    UProceduralMeshComponent* Panel = nullptr;
    struct Sample
    {
        V Point;
        double At;
        double Power;
    };
    TArray<Sample> Trails[4];
    double Stamp = -1., PanelStamp = -1.;
};
} // namespace Canopy