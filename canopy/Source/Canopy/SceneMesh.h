#pragma once

#include "CoreMinimal.h"

class FJsonObject;

namespace Canopy
{
#pragma pack(push, 1)
struct Vertex
{
    float X, Y, Z;
    int16 NX, NY, NZ;
    uint8 Red, Green, Blue, Kind, Grain, Metal;
    float Emission;
};
#pragma pack(pop)
static_assert(sizeof(Vertex) == 28);

struct MeshSlice
{
    const uint8* Data;
    int32 Count;
    int32 Indices;
};

bool ReadHeader(const FString& File, TArray<uint8>& Binary, uint32& Size, TSharedPtr<FJsonObject>& Doc);

// The offline bake and the viewer share one tangent frame.
inline FVector VertexNormal(const Vertex& P)
{
    return FVector(P.NX, P.NY, P.NZ).GetSafeNormal(1.e-12, FVector::UpVector);
}
inline FVector VertexTangent(const FVector& Normal)
{
    const FVector Axis = FMath::Abs(Normal.Z) < .92 ? FVector::UpVector : FVector::RightVector;
    return FVector::CrossProduct(Axis, Normal).GetSafeNormal();
}

// Eaves and structural ribs can span the whole hall in a few hundred
// triangles. At one near clipmap radius they start covering large sets
// of shadow pages together, particularly at the workshop bench.
inline bool SpansNearClipmap(const MeshSlice& Slice)
{
    constexpr float RadiusCm = 2048.f;
    FBox3f Bounds(ForceInit);
    const auto* Points = reinterpret_cast<const Vertex*>(Slice.Data);
    for (int32 I = 0; I < Slice.Count; ++I)
        Bounds += FVector3f(Points[I].X, Points[I].Y, Points[I].Z);
    return Bounds.GetSize().GetMax() >= RadiusCm;
}

// Share the same selection between the offline build and the viewer. Never
// substitute published models, rig parts, transparent surfaces or foliage LODs.
inline FString ShellAsset(const FString& Library, const FString& Group, bool Glass, const MeshSlice& Slice)
{
    if (Glass)
        return {};
    const bool Hall = (Library == TEXT("campus") || Library == TEXT("loft")) && Group.StartsWith(TEXT("CP "));
    if (Slice.Indices < 12000 && !(Hall && SpansNearClipmap(Slice)))
        return {};
    const bool Pier =
        Library == TEXT("redwood") && (Group == TEXT("Marsh landing") || Group == TEXT("South suspension bridge") ||
                                       Group == TEXT("Tern footbridge") || Group == TEXT("Creek lodge"));
    const bool Canyon =
        Library == TEXT("mesa") && (Group == TEXT("Canyon stratigraphy") || Group == TEXT("Split flagstone"));
    if (!Hall && !Pier && !Canyon)
        return {};
    return FString::Printf(TEXT("Shell_%s_%08x"), *Library, FCrc::StrCrc32(*Group));
}
} // namespace Canopy
