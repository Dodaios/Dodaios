#pragma once
#include "CoreMinimal.h"
#include "Graphics.h"
#include "GameFramework/Actor.h"
#include "Components/SceneComponent.h"

class UStaticMesh;
class UInstancedStaticMeshComponent;
class UStaticMeshComponent;
class UMaterialInterface;
class UMaterialInstanceDynamic;
namespace Estuary
{
struct Bed;
}
namespace Canopy
{
using J = TSharedPtr<FJsonObject>;
using V = FVector;
using R = FRotator;
using T = FTransform;
struct Fixture
{
    T Location;
    double W = 0, H = 0;
};
struct Joint
{
    FName Name;
    FName Role;
    int32 Parent;
    T Rest;
};
struct Instance
{
    UStaticMesh* Mesh = nullptr;
    T Relative;
    int32 Node = -1;
    bool Glass = false;
};
struct Sight;
struct MeshSlice;
struct Library
{
    TSharedPtr<Sight> Blockers;
    TArray<Joint> Nodes;
    TArray<Instance> Parts;
    TMap<FString, Fixture> Marks;
    TArray<TArray<uint8>> Airspace;
    TMap<FString, TArray<T>> Luminaires;
    TMap<FString, UStaticMesh*> Neighbors;
    UStaticMesh* Spray = nullptr;
    TSharedPtr<Estuary::Bed> Soundings;
};
struct Placement
{
    USceneComponent* Parent = nullptr;
    TArray<USceneComponent*> Pivots;
    TArray<UStaticMeshComponent*> Pieces, Articulated;
};
FVector Point(double X, double Y, double Z);
FString Serial(const TCHAR* Prefix, int I);
class Fabric
{
public:
    explicit Fabric(UWorld* Space);
    ~Fabric();
    bool SurfacesReady() const { return bSurfacesReady; }
    Library* Load(const FString& Name);
    bool Contains(const FString& Name) const { return Libraries.Contains(Name); }
    Library* Receive(const FString& Code);
    void Release(const FString& Code);
    Placement Place(Library* Parts, const T& At = FTransform::Identity, bool Mobile = false, FName Head = NAME_None,
                    UMaterialInterface* Override = nullptr, bool CaptureOnly = false);
    void Drop(Placement& Set);
    void ClearStage();
    void Wind(double Seconds, float Strength);
    void Grove(Library* Trees, const TArray<T>& Positions, int32 Horizon = 28500);
    USceneComponent* Pivot(USceneComponent* Parent, const T& Rel);
    UInstancedStaticMeshComponent* Movers(UStaticMesh* Geometry);
    AActor* Host;
    const Graphics Quality;
    USceneComponent* Root;
    UMaterialInstanceDynamic* Finish(const FString& Type) const;
    FString Home;
    int64 Triangles = 0, Memory = 0;
    int32 DrawSets = 0;

private:
    bool bSurfacesReady = false;
    void Configure(UStaticMeshComponent* Part, USceneComponent* Anchor, UStaticMesh* Mesh, bool Glass,
                   bool CaptureOnly = false) const;
    TMap<FString, TUniquePtr<Library>> Libraries;
    TMap<FString, UMaterialInstanceDynamic*> Materials;
    TArray<UStaticMesh*> Held;
    struct Stand
    {
        UInstancedStaticMeshComponent* Foliage;
        TArray<T> Bind, Present, Last;
        double Time = -1.;
        bool Settled = false;
    };
    TArray<Stand> Pines;
    UStaticMesh* Create(const MeshSlice& Full, const TCHAR* Surface, const MeshSlice* Far, bool Printable,
                        const MeshSlice* Middle = nullptr, float TrailScreenSize = 0.f);
};
} // namespace Canopy
