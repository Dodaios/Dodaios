#include "Fabric.h"
#include "Draft.h"
#include "Wake.h"
#include "Components/HierarchicalInstancedStaticMeshComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/Texture2D.h"
#include "Engine/World.h"
#include "Materials/Material.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "MaterialShared.h"
#include "Misc/App.h"
#include "RHIGlobals.h"
#include "RHIStrings.h"
#include "MeshUVChannelInfo.h"

namespace Canopy
{
void Fabric::Configure(UStaticMeshComponent* Part, USceneComponent* Anchor, UStaticMesh* Mesh, bool Glass,
                       bool CaptureOnly) const
{
    Part->SetMobility(EComponentMobility::Movable);
    Part->SetupAttachment(Anchor);
    Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Part->SetGenerateOverlapEvents(false);
    Part->SetCanEverAffectNavigation(false);
    // Set flags before SetStaticMesh starts pass-specific PSO preparation.
    Part->SetCastShadow(!Glass && !CaptureOnly);
    if (CaptureOnly)
        Part->SetVisibleInSceneCaptureOnly(true);
    Part->SetStaticMesh(Mesh);
    if (!Mesh->HasAnyFlags(RF_Transient))
        Part->SetMaterial(0, Finish(TEXT("Finish")));
}

V Point(double X, double Y, double Z)
{
    return V(X * 100., -Y * 100., Z * 100.);
}
FString Serial(const TCHAR* Prefix, int I)
{
    return FString::Printf(TEXT("%s_%02d"), Prefix, I);
}

Fabric::Fabric(UWorld* Space)
{
    Home = SceneFolder();
    Host = Space->SpawnActor<AActor>();
    Root = Pivot(nullptr, T::Identity);
    const auto Platform = GetFeatureLevelShaderPlatform(Space->GetFeatureLevel());
    for (const TCHAR* Type : {TEXT("Finish"), TEXT("Glazing"), TEXT("Display"), TEXT("Strata"), TEXT("Pigment"),
                              TEXT("Viewport"), TEXT("River"), TEXT("Airframe"), TEXT("Vapor")})
    {
        FString Asset = FString::Printf(TEXT("/Game/Surfaces/%s.%s"), Type, Type);
        UMaterial* M = LoadObject<UMaterial>(nullptr, *Asset);
        if (!M || M->IsDefaultMaterial())
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy missing surface %s"), Type);
            return;
        }
        // A cooked asset can load even when the active GPU has no usable
        // shader map for it. The editor may still be compiling asynchronously.
        if (FPlatformProperties::RequiresCookedData() && FApp::CanEverRender())
        {
            const auto* Resource = M->GetMaterialResource(Platform);
            if (!M->GetUsageByFlag(MATUSAGE_InstancedStaticMeshes) || !Resource ||
                !Resource->HasValidGameThreadShaderMap() || !Resource->IsGameThreadShaderMapComplete())
            {
                UE_LOG(LogTemp, Error, TEXT("Canopy unusable surface %s on %s"), Type, *LexToString(Platform));
                return;
            }
        }
        auto* Inst = UMaterialInstanceDynamic::Create(M, Host);
        Inst->AddToRoot();
        Materials.Add(Type, Inst);
    }
    if (!Quality.Eco)
    {
        auto* FinishMaterial = Finish(TEXT("Finish"));
        auto* Timber = LoadObject<UTexture2D>(nullptr, TEXT("/Game/Build/Timber.Timber"));
        auto* Mineral = LoadObject<UTexture2D>(nullptr, TEXT("/Game/Build/Mineral.Mineral"));
        if (!Timber || !Mineral)
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy missing surface detail maps"));
            return;
        }
        FinishMaterial->SetTextureParameterValue(TEXT("Timber"), Timber);
        FinishMaterial->SetTextureParameterValue(TEXT("Mineral"), Mineral);
        FinishMaterial->SetScalarParameterValue(TEXT("Relief"), Quality.Detailed ? 1.f : .75f);
        UE_LOG(LogTemp, Display, TEXT("Canopy relief ready: timber %dx%d, mineral %dx%d"), Timber->GetSizeX(),
               Timber->GetSizeY(), Mineral->GetSizeX(), Mineral->GetSizeY());
    }
    bSurfacesReady = true;
    UE_LOG(LogTemp, Display, TEXT("Canopy surfaces ready: %d on %s"), Materials.Num(), *LexToString(Platform));
}
Fabric::~Fabric()
{
    for (auto M : Held)
        if (IsValid(M))
            M->RemoveFromRoot();
    for (auto& Pair : Materials)
        if (IsValid(Pair.Value))
            Pair.Value->RemoveFromRoot();
}
UMaterialInstanceDynamic* Fabric::Finish(const FString& Type) const
{
    return Materials.FindRef(Type);
}
USceneComponent* Fabric::Pivot(USceneComponent* Parent, const T& Rel)
{
    auto* Node = NewObject<USceneComponent>(Host);
    Node->SetMobility(EComponentMobility::Movable);
    if (Parent)
        Node->SetupAttachment(Parent);
    else
        Host->SetRootComponent(Node);
    Node->SetRelativeTransform(Rel);
    Node->RegisterComponent();
    return Node;
}
UStaticMesh* Fabric::Create(Pattern& Cut)
{
    UStaticMesh* Mesh = NewObject<UStaticMesh>(Host, NAME_None, RF_Transient);
    FStaticMaterial Mat(Finish(Cut.Surface), TEXT("Studio"));
    Mat.UVChannelData = FMeshUVChannelInfo(1.f);
    Mesh->GetStaticMaterials().Add(Mat);
    Mesh->NeverStream = true;
    if (Mesh->bSupportRayTracing && IsRayTracingAllowed())
        Cut.Data->InitializeRayTracingRepresentationFromRenderingLODs();
#if WITH_EDITOR
    for (int32 Level = 0; Level < Cut.Data->LODResources.Num(); ++Level)
        Mesh->GetSectionInfoMap().Set(Level, 0, FMeshSectionInfo(0));
#endif
    Mesh->SetRenderData(MoveTemp(Cut.Data));
    Mesh->InitResources();
    Mesh->CalculateExtendedBounds();
    Mesh->CreateBodySetup();
    return Mesh;
}

Library* Fabric::Receive(const FString& Code)
{
    if (Code.Len() != 24)
        return nullptr;
    for (auto Letter : Code)
        if (!FChar::IsHexDigit(Letter))
            return nullptr;
    FString Depot;
    if (!FParse::Value(FCommandLine::Get(), TEXT("CanopyObjects="), Depot) || Depot.IsEmpty())
        return nullptr;
    TGuardValue<FString> SwapRoot(Home, Depot);
    return Load(Code);
}
void Fabric::Release(const FString& Code)
{
    if (Code.Len() != 24)
        return;
    if (auto* Found = Libraries.Find(Code))
    {
        for (auto& P : (*Found)->Parts)
        {
            if (Held.Remove(P.Mesh) && IsValid(P.Mesh))
                P.Mesh->RemoveFromRoot();
        }
        Libraries.Remove(Code);
    }
}
Library* Fabric::Load(const FString& Name)
{
    if (auto* Old = Libraries.Find(Name))
        return Old->Get();
    const double Start = FPlatformTime::Seconds();
    auto Made = Collect(Home, Name);
    if (!Made)
        return nullptr;
    auto* Set = Made->Set.Get();
    int32 CookedParts = 0, Cards = 0, Fields = 0;
    for (auto& Cut : Made->Patterns)
    {
        UStaticMesh* Mesh = nullptr;
        if (Quality.Nanite && !Cut.Asset.IsEmpty())
        {
            Mesh =
                LoadObject<UStaticMesh>(nullptr, *FString::Printf(TEXT("/Game/Build/%s.%s"), *Cut.Asset, *Cut.Asset));
            if (Mesh && Mesh->HasValidNaniteData())
            {
                ++CookedParts;
                const auto& Levels = Mesh->GetRenderData()->LODResources;
                if (!Levels.IsEmpty())
                {
                    Cards += Levels[0].CardRepresentationData != nullptr;
                    Fields += Levels[0].DistanceFieldData != nullptr;
                }
            }
            else
            {
                Mesh = nullptr;
                UE_LOG(LogTemp, Warning, TEXT("Canopy reverting to runtime geometry for %s"), *Cut.Name);
            }
        }
        if (!Mesh)
            Mesh = Create(Cut);
        Mesh->AddToRoot();
        Held.Add(Mesh);
        if (Cut.Spray)
            Set->Spray = Mesh;
        else if (!Cut.Neighbor.IsEmpty())
            Set->Neighbors.Add(Cut.Neighbor, Mesh);
        for (int32 I = Cut.First; I < Cut.First + Cut.Count; ++I)
            Set->Parts[I].Mesh = Mesh;
    }
    if (CookedParts > 0)
        UE_LOG(LogTemp, Display, TEXT("Canopy %s: %d Nanite meshes, %d card sets, %d distance fields"), *Name,
               CookedParts, Cards, Fields);
    Memory += Made->Memory;
    UE_LOG(LogTemp, Display,
           TEXT("Canopy model %s: %d pieces, %d anchors, %.3f seconds after %.3f in the background"), *Name,
           Set->Parts.Num(), Set->Marks.Num(), FPlatformTime::Seconds() - Start, Made->Seconds);
    Libraries.Add(Name, MoveTemp(Made->Set));
    return Set;
}

Placement Fabric::Place(Library* Parts, const T& At, bool Mobile, FName Head, UMaterialInterface* Override,
                        bool CaptureOnly)
{
    Placement Set;
    if (!Parts)
        return Set;
    Set.Parent = Pivot(Root, At);
    bool Match =
        Parts->Nodes.ContainsByPredicate([Head](const Joint& L) { return L.Role == TEXT("head") && L.Name == Head; });
    if (!Match)
        Head = TEXT("generic");
    for (const auto& Joint : Parts->Nodes)
    {
        auto* Node = Joint.Parent < 0 ? Set.Parent : Set.Pivots[Joint.Parent];
        if (Joint.Role == TEXT("head") && Joint.Name != Head)
            Node = nullptr;
        Set.Pivots.Add(Node ? Pivot(Node, Joint.Rest) : nullptr);
    }
    TMap<UStaticMesh*, TArray<T>> Duplicates;
    for (const auto& P : Parts->Parts)
    {
        auto* Node = P.Node < 0 ? Set.Parent : Set.Pivots.IsValidIndex(P.Node) ? Set.Pivots[P.Node] : nullptr;
        if (!Node)
            continue;
        Triangles += P.Mesh->GetNumTriangles(0);
        if (P.Node < 0 && !Mobile && !P.Glass && !Override && !CaptureOnly)
        {
            Duplicates.FindOrAdd(P.Mesh).Add(P.Relative);
            continue;
        }
        UStaticMeshComponent* Part = NewObject<UStaticMeshComponent>(Host);
        Configure(Part, Node, P.Mesh, P.Glass, CaptureOnly);
        if (Override)
            Part->SetMaterial(0, Override);
        Part->SetRelativeTransform(P.Relative);
        Part->RegisterComponent();
        Set.Pieces.Add(Part);
        if (P.Node >= 0 || Mobile)
            Set.Articulated.Add(Part);
        ++DrawSets;
    }
    for (auto& Pair : Duplicates)
    {
        if (Pair.Value.Num() > 1)
        {
            auto* Inst = NewObject<UInstancedStaticMeshComponent>(Host);
            Configure(Inst, Set.Parent, Pair.Key, false);
            Inst->AddInstances(Pair.Value, false, false, false);
            Inst->RegisterComponent();
            Set.Pieces.Add(Inst);
        }
        else
        {
            auto* Part = NewObject<UStaticMeshComponent>(Host);
            Configure(Part, Set.Parent, Pair.Key, false);
            Part->SetRelativeTransform(Pair.Value[0]);
            Part->RegisterComponent();
            Set.Pieces.Add(Part);
        }
        ++DrawSets;
    }
    return Set;
}

UInstancedStaticMeshComponent* Fabric::Movers(UStaticMesh* Geometry)
{
    auto* Mesh = NewObject<UInstancedStaticMeshComponent>(Host);
    Configure(Mesh, Root, Geometry, false);
    Mesh->SetHasPerInstancePrevTransforms(true);
    Mesh->RegisterComponent();
    ++DrawSets;
    return Mesh;
}

void Fabric::ClearStage()
{
    // Drop placements, not the evaluated static mesh buffers. A second visit
    // can reuse its geometry without rebuilding a single mesh description.
    TInlineComponentArray<UActorComponent*> Components;
    Host->GetComponents(Components);
    for (auto* Component : Components)
        if (Component != Root && IsValid(Component))
            Component->UnregisterComponent();
    for (int I = Components.Num() - 1; I >= 0; --I)
    {
        auto* Component = Components[I];
        if (Component != Root && IsValid(Component))
            Component->DestroyComponent();
    }
    Pines.Reset();
    Triangles = 0;
    DrawSets = 0;
}
void Fabric::Drop(Placement& Set)
{
    if (!Set.Parent)
        return;
    for (auto* Component : Set.Pieces)
    {
        if (UStaticMesh* Geo = Component->GetStaticMesh())
            Triangles -= Geo->GetNumTriangles(0);
        --DrawSets;
    }
    TArray<USceneComponent*> Children;
    Set.Parent->GetChildrenComponents(true, Children);
    for (int32 I = Children.Num() - 1; I >= 0; --I)
        Children[I]->DestroyComponent();
    Set.Parent->DestroyComponent();
    Set = Placement();
}
void Fabric::Grove(Library* Trees, const TArray<T>& Positions, int32 Horizon)
{
    if (!Trees || !Positions.Num())
        return;
    for (const auto& P : Trees->Parts)
    {
        auto* Inst = NewObject<UInstancedStaticMeshComponent>(Host);
        Configure(Inst, Root, P.Mesh, P.Glass);
        Inst->SetHasPerInstancePrevTransforms(true);
        Inst->SetCullDistances(0, Horizon);
        Inst->SetBoundsScale(1.035f);
        TArray<T> Poses;
        for (auto& Entry : Positions)
            Poses.Add(P.Relative * Entry);
        Inst->AddInstances(Poses, false, false, false);
        Inst->RegisterComponent();
        Stand& Planting = Pines.AddDefaulted_GetRef();
        Planting.Foliage = Inst;
        Planting.Last = Planting.Bind = Poses;
        Planting.Present = Poses;
        Triangles += int64(P.Mesh->GetNumTriangles(0)) * Poses.Num();
        ++DrawSets;
    }
}
} // namespace Canopy
