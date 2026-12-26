#pragma once
#include "Fabric.h"

namespace Canopy
{
// One deterministic, seekable print per bay. The owner supplies scene time,
// so pause, replay and a district change all use the same path.
class Fabrication
{
public:
    Fabrication();
    ~Fabrication();
    bool Mount(Fabric& Draw, const Library& Desks, const Placement& Fixtures, int32 Bay, Placement& Part,
               UMaterialInstanceDynamic* Strata);
    void Seek(double Fraction);
    void Reset();

    V Tip() const { return Position; }
    double Layer() const { return Cut; }
    double Duration() const { return Seconds; }
    double Settled() const { return Finished; }
    int32 Layers() const { return Passes; }
    int32 Moves() const { return Steps; }
    bool Depositing() const { return Extruding; }

private:
    struct Program;
    TUniquePtr<Program> Run;
    V Position = V::ZeroVector;
    double Cut = 0., Seconds = 0., Finished = 0.;
    int32 Passes = 0, Steps = 0;
    bool Extruding = false;
};
} // namespace Canopy
