#include "FjordLandscapeAuthoring.h"

#include "Components/HierarchicalInstancedStaticMeshComponent.h"
#include "Editor.h"
#include "Engine/World.h"
#include "Landscape.h"
#include "LandscapeInfo.h"
#include "LandscapeProxy.h"
#include "Materials/MaterialInterface.h"
#include "Misc/FileHelper.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, FjordLandscapeEditor)

AActor* UFjordLandscapeAuthoring::PlaceInstances(UStaticMesh* Mesh, const TArray<FTransform>& Instances)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World || !Mesh || Instances.IsEmpty())
    {
        return nullptr;
    }
    AActor* Owner = World->SpawnActor<AActor>();
    if (!Owner)
    {
        return nullptr;
    }
    auto* Component = NewObject<UHierarchicalInstancedStaticMeshComponent>(Owner, TEXT("ScanInstances"), RF_Transactional);
    Owner->AddInstanceComponent(Component);
    Owner->SetRootComponent(Component);
    Component->SetMobility(EComponentMobility::Static);
    Component->SetStaticMesh(Mesh);
    Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Component->RegisterComponent();
    Component->AddInstances(Instances, false, false, false);
    Owner->MarkPackageDirty();
    return Owner;
}

AActor* UFjordLandscapeAuthoring::ImportRelief(const FString& HeightFile, int32 Samples,
                                              FVector Origin, FVector Scale, UMaterialInterface* Surface)
{
    constexpr int32 Quads = 63;
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    TArray<uint8> Bytes;
    if (!World || !Surface || Samples < Quads + 1 || Samples > 4033 || (Samples - 1) % Quads != 0 ||
        Scale.GetMin() <= 0 || !FFileHelper::LoadFileToArray(Bytes, *HeightFile) ||
        Bytes.Num() != static_cast<int64>(Samples) * Samples * 2)
    {
        UE_LOG(LogTemp, Error, TEXT("Fjord Landscape: invalid world, material, grid, scale or R16 input."));
        return nullptr;
    }
    const FGuid BaseLayer;
    TMap<FGuid, TArray<uint16>> Heights;
    TArray<uint16>& Data = Heights.Add(BaseLayer);
    Data.SetNumUninitialized(Samples * Samples);
    for (int32 I = 0; I < Data.Num(); ++I)
    {
        Data[I] = static_cast<uint16>(Bytes[2 * I]) | (static_cast<uint16>(Bytes[2 * I + 1]) << 8);
    }

    ALandscape* Terrain = World->SpawnActor<ALandscape>();
    if (!Terrain)
    {
        UE_LOG(LogTemp, Error, TEXT("Fjord Landscape: could not spawn the landscape actor."));
        return nullptr;
    }
    Terrain->SetActorLocation(Origin);
    Terrain->SetActorScale3D(Scale);
    Terrain->LandscapeMaterial = Surface;
    TMap<FGuid, TArray<FLandscapeImportLayerInfo>> Paint;
    Paint.Add(BaseLayer);
    Terrain->Import(FGuid::NewGuid(), 0, 0, Samples - 1, Samples - 1, 1, Quads, Heights,
                    *HeightFile, Paint, ELandscapeImportAlphamapType::Additive, TArrayView<const FLandscapeLayer>());
    if (Terrain->LandscapeComponents.IsEmpty())
    {
        World->DestroyActor(Terrain);
        UE_LOG(LogTemp, Error, TEXT("Fjord Landscape: import produced no terrain components."));
        return nullptr;
    }
    Terrain->RegisterAllComponents();
    Terrain->PostEditChange();
    Terrain->MarkPackageDirty();
    return Terrain;
}
