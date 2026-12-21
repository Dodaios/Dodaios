#pragma once

#include "CoreMinimal.h"

struct FMeshDescription;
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
bool Geometry(FMeshDescription& M, const MeshSlice& Slice);

// Share the same selection between the offline build and the viewer. Never
// substitute published models, rig parts, transparent surfaces or foliage LODs.
inline FString ShellAsset(const FString& Library, const FString& Group, bool Glass, int32 Indices)
{
    if (Glass || Indices < 12000)
        return {};
    const bool Hall = (Library == TEXT("campus") || Library == TEXT("loft")) && Group.StartsWith(TEXT("CP "));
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
