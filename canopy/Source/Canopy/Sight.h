#pragma once
#include "CoreMinimal.h"

namespace Canopy
{
/** One spatial index for camera rays, foot support and nearby rigid-body contacts. */
struct Sight
{
    using F = FVector3f;
    struct Face
    {
        F Origin, One, Two;
        float Low, High;
        bool Glass, Walkable, Water;
    };
    static constexpr float Width = 168.f;
    static constexpr int32 Bound = 28, Count = Bound * 2;
    static FBox Region()
    {
        const FVector Extent(Bound * Width, Bound * Width, 0.);
        return FBox(-Extent - FVector(0., 0., 65.), Extent + FVector(0., 0., 1400.));
    }
    TMap<int32, TArray<int32>> Bins;
    TArray<Face> Geometry;

    static int Cell(float X) { return FMath::FloorToInt32(X / Width); }
    static int Key(int X, int Y) { return X + Bound + (Y + Bound) * Count; }

    void Add(F A, F B, F C, bool Glass = false, bool Water = false)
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
        if (X0 > X1 || Y0 > Y1)
            return;
        const int32 Index = Geometry.Add(Face{A, U, V, Base, Top, Glass, Walkable, Water});
        for (int Y = Y0; Y <= Y1; ++Y)
            for (int X = X0; X <= X1; ++X)
                Bins.FindOrAdd(Key(X, Y)).Add(Index);
    }

    void Trunk(const FTransform& Tree);
    bool Blocks(const FBox& Bounds, TArray<FVector>& Triangle) const;
    float Free(const FVector& Start, const FVector& Finish, float Limit, bool FloorOnly = false,
               bool* Wet = nullptr) const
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
                for (const int32 Index : *Faces)
                {
                    const auto& P = Geometry[Index];
                    if (P.Glass || (P.Water ? !Wet : FloorOnly && !P.Walkable) || P.High < Base || P.Low > Top)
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
                    {
                        Limit = T;
                        if (Wet)
                            *Wet = P.Water;
                    }
                }
            }
        return Limit;
    }
};
} // namespace Canopy
