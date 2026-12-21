#include "Sight.h"
#include "Collision.h"

namespace Canopy
{
bool Sight::Blocks(const FBox& Bounds, TArray<FVector>& Triangle) const
{
    const FVector Center = Bounds.GetCenter(), Extent = Bounds.GetExtent();
    const int X0 = FMath::Max(-Bound, Cell(Bounds.Min.X));
    const int X1 = FMath::Min(Bound - 1, Cell(Bounds.Max.X));
    const int Y0 = FMath::Max(-Bound, Cell(Bounds.Min.Y));
    const int Y1 = FMath::Min(Bound - 1, Cell(Bounds.Max.Y));
    for (int Y = Y0; Y <= Y1; ++Y)
        for (int X = X0; X <= X1; ++X)
        {
            const auto* Faces = Bins.Find(Key(X, Y));
            if (!Faces)
                continue;
            for (const auto& P : *Faces)
            {
                if (P.High < Bounds.Min.Z || P.Low > Bounds.Max.Z)
                    continue;
                Triangle.Reset(3);
                Triangle.Add(FVector(P.Origin));
                Triangle.Add(FVector(P.Origin + P.One));
                Triangle.Add(FVector(P.Origin + P.Two));
                if (FSeparatingAxisPointCheck(Triangle, Center, Extent, false).bHit)
                    return true;
            }
        }
    return false;
}
} // namespace Canopy
