#include "Fabric.h"
#include "Components/InstancedStaticMeshComponent.h"

namespace Canopy
{
void Fabric::Wind(double Seconds, float Strength)
{
    // Wind moves each trunk about its own planting point. The same transform
    // feeds the shadow, velocity and main passes while the shader stays rigid.
    for (Stand& Row : Pines)
    {
        if (Row.Time == Seconds)
        {
            if (!Row.Settled)
            {
                Row.Foliage->BatchUpdateInstancesTransforms(0, Row.Last, Row.Last, false, false, false);
                Row.Settled = true;
            }
            continue;
        }
        Row.Time = Seconds;
        Row.Settled = false;
        for (int I = 0; I < Row.Bind.Num(); ++I)
        {
            const T& Base = Row.Bind[I];
            const V Position = Base.GetLocation();
            const double Wave = FMath::Sin(Seconds * .57 + Position.X * .00057 + Position.Y * .00092);
            const double Branch = FMath::Sin(Seconds * .84 + Position.Y * .0021 + Position.X * .00054 + I * .183);
            const double Gust = FMath::Sin(Seconds * .23 - Position.Y * .00029 + Position.X * .00013);
            const double Force = Strength * (1. + .43 * Gust) * (.00143 * Wave + .00077 * Branch);
            Row.Present[I] = Base;
            const V Axis = V(.31 + .17 * Gust, .95, 0.).GetSafeNormal();
            Row.Present[I].SetRotation(FQuat(Axis, Force) * Base.GetRotation());
        }
        Row.Foliage->BatchUpdateInstancesTransforms(0, Row.Present, Row.Last, false, false, false);
        Swap(Row.Present, Row.Last);
    }
}
} // namespace Canopy
