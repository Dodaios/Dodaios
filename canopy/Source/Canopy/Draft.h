#pragma once
#include "Fabric.h"
#include "StaticMeshResources.h"

namespace Canopy
{
/** One mesh group of a scene library, with the buffers that the renderer uploads. */
struct Pattern
{
    FString Name;
    const TCHAR* Surface = TEXT("Finish");
    TUniquePtr<FStaticMeshRenderData> Data;
    // The cooked mesh that replaces the buffers in the cinematic profile.
    FString Asset;
    FString Neighbor;
    bool Spray = false;
    // The range of library parts that show this mesh.
    int32 First = 0, Count = 0;
};

/** A library read from disk. It holds no engine object yet, so any thread can prepare it. */
struct Draft
{
    TUniquePtr<Library> Set;
    TArray<Pattern> Patterns;
    int64 Memory = 0;
    double Seconds = 0.;
};

inline const TCHAR* const Districts[] = {TEXT("redwood"), TEXT("circuit"), TEXT("harbor"), TEXT("mesa")};

FString SceneFolder();
/** Read a library in the background. The next Collect of the same file takes the result. */
void Expect(const FString& Home, const FString& Name, bool Urgent);
/** Read every library of a district that the scene does not hold yet. */
void ExpectDistrict(const FString& Home, int32 Id, TFunctionRef<bool(const FString&)> Known);
bool Expected(const FString& Home, const FString& Name);
/** True when Collect returns without a wait. */
bool Collectable(const FString& Home, const FString& Name);
TUniquePtr<Draft> Collect(const FString& Home, const FString& Name);
void CancelOrders();
} // namespace Canopy
