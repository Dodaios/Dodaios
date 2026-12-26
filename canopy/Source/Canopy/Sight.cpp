#include "Sight.h"
#include "Collision.h"

namespace Canopy
{
void Sight::Trunk(const FTransform& Tree)
{
    // Match the root radius of Art/forest.py without indexing the crown.
    const F Base(Tree.GetLocation());
    const F Up(0.f, 0.f, 2000.f * Tree.GetScale3D().Z);
    const float Radius = 44.9f * Tree.GetScale3D().X;
    F Last = Base + F(Radius, 0.f, 0.f);
    for (int I = 1; I <= 12; ++I)
    {
        const float Angle = I * UE_PI / 6.f;
        const F Next = Base + F(Radius * FMath::Cos(Angle), Radius * FMath::Sin(Angle), 0.f);
        Add(Last, Next, Last + Up);
        Add(Last + Up, Next, Next + Up);
        Last = Next;
    }
}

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
            for (const int32 Index : *Faces)
            {
                const auto& P = Geometry[Index];
                if (P.Water || P.High < Bounds.Min.Z || P.Low > Bounds.Max.Z)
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
