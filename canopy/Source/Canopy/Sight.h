#pragma once
#include "CoreMinimal.h"

namespace Canopy
{
/** Narrow, two-sided sight queries for the camera. Art geometry is never
 * converted to rigid bodies, so idle machines have no physics tick. */
struct Sight
{
    using F = FVector3f;
    struct Face
    {
        F Origin, One, Two;
        float Low, High;
        bool Glass, Walkable;
    };
    static constexpr float Width = 168.f;
    static constexpr int32 Bound = 28, Count = Bound * 2;
    TMap<int32, TArray<Face>> Bins;

    static int Cell(float X) { return FMath::FloorToInt32(X / Width); }
    static int Key(int X, int Y) { return X + Bound + (Y + Bound) * Count; }

    void Add(F A, F B, F C, bool Glass = false)
    {
        const float Top = FMath::Max3(A.Z, B.Z, C.Z);
        const float Base = FMath::Min3(A.Z, B.Z, C.Z);
        if (Top < -65.f || Base > 1400.f)
            return;
        const F U = B - A, V = C - A;
        // Ignore screw heads, book lettering and other sub-palm details.
        const F Normal = F::CrossProduct(U, V);
        if (Normal.SizeSquared() < 1800.f)
            return;
        // The exporter reflects Y without reversing the index order.
        const bool Walkable = !Glass && Normal.Z < 0.f && Normal.Z * Normal.Z >= .5f * Normal.SizeSquared();
        const int X0 = FMath::Max(-Bound, Cell(FMath::Min3(A.X, B.X, C.X)));
        const int X1 = FMath::Min(Bound - 1, Cell(FMath::Max3(A.X, B.X, C.X)));
        const int Y0 = FMath::Max(-Bound, Cell(FMath::Min3(A.Y, B.Y, C.Y)));
        const int Y1 = FMath::Min(Bound - 1, Cell(FMath::Max3(A.Y, B.Y, C.Y)));
        for (int Y = Y0; Y <= Y1; ++Y)
            for (int X = X0; X <= X1; ++X)
                Bins.FindOrAdd(Key(X, Y)).Add(Face{A, U, V, Base, Top, Glass, Walkable});
    }

    bool Blocks(const FBox& Bounds, TArray<FVector>& Triangle) const;
    float Free(const FVector& Start, const FVector& Finish, float Limit, bool FloorOnly = false) const
    {
        const F A(Start), B(Finish), D = B - A;
        const int X0 = FMath::Max(-Bound, Cell(FMath::Min(A.X, B.X)));
        const int X1 = FMath::Min(Bound - 1, Cell(FMath::Max(A.X, B.X)));
        const int Y0 = FMath::Max(-Bound, Cell(FMath::Min(A.Y, B.Y)));
        const int Y1 = FMath::Min(Bound - 1, Cell(FMath::Max(A.Y, B.Y)));
        const float Base = FMath::Min(A.Z, B.Z), Top = FMath::Max(A.Z, B.Z);
        for (int Y = Y0; Y <= Y1; ++Y)
            for (int X = X0; X <= X1; ++X)
            {
                const auto* Faces = Bins.Find(Key(X, Y));
                if (!Faces)
                    continue;
                for (const auto& P : *Faces)
                {
                    if (P.Glass || (FloorOnly && !P.Walkable) || P.High < Base || P.Low > Top)
                        continue;
                    const F Cross = F::CrossProduct(D, P.Two);
                    const float Det = F::DotProduct(P.One, Cross);
                    if (FMath::Abs(Det) < 1.e-5f)
                        continue;
                    const float Inv = 1.f / Det;
                    const F Delta = A - P.Origin;
                    const float U = F::DotProduct(Delta, Cross) * Inv;
                    if (U < 0.f || U > 1.f)
                        continue;
                    const F Q = F::CrossProduct(Delta, P.One);
                    const float W = F::DotProduct(D, Q) * Inv;
                    if (W < 0.f || U + W > 1.f)
                        continue;
                    const float T = F::DotProduct(P.Two, Q) * Inv;
                    if (T > .008f && T < Limit)
                        Limit = T;
                }
            }
        return Limit;
    }
};
} // namespace Canopy
