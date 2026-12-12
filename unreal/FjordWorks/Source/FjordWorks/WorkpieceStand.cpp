#include "WorkpieceStand.h"

#include "Components/StaticMeshComponent.h"
#include "Components/TextRenderComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/StaticMeshActor.h"
#include "Materials/MaterialInterface.h"

namespace
{
void Fitting(AStaticMeshActor& Stand, UStaticMesh* Mesh, UMaterialInterface* Finish,
             const FVector& Offset, const FVector& Size)
{
    auto* Part = NewObject<UStaticMeshComponent>(&Stand);
    Stand.AddInstanceComponent(Part);
    Part->SetMobility(EComponentMobility::Movable);
    Part->SetupAttachment(Stand.GetRootComponent());
    Part->SetStaticMesh(Mesh);
    if (Finish) Part->SetMaterial(0, Finish);
    Part->SetAbsolute(false, false, true);
    Part->RegisterComponent();
    Part->SetWorldLocation(Stand.GetActorLocation() + Offset);
    Part->SetWorldScale3D(Size);
}
}

void FitWorkpieceStand(AStaticMeshActor& Plate, const FString& Kind, TOptional<bool> Passed)
{
    UStaticMesh* Box = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
    UStaticMesh* Cylinder = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cylinder.Cylinder"));
    auto* Zinc = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Fjord/Materials/M_FjordZinc.M_FjordZinc"));
    auto* Dark = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Fjord/Materials/M_FjordRubber.M_FjordRubber"));
    auto* Signal = LoadObject<UMaterialInterface>(nullptr, TEXT("/Game/Fjord/Materials/M_FjordSignalOchre.M_FjordSignalOchre"));
    auto* Face = Plate.GetStaticMeshComponent();
    Face->SetMobility(EComponentMobility::Movable);
    Face->SetStaticMesh(Box);
    Face->SetWorldScale3D(FVector(1.48, 0.18, 0.86));
    if (Dark) Face->SetMaterial(0, Dark);
    for (double X : {-57., 57.})
    {
        Fitting(Plate, Box, Zinc, FVector(X, 2, -78), FVector(.08, .1, .84));
        Fitting(Plate, Box, Zinc, FVector(X, 2, -118), FVector(.25, .48, .04));
    }
    Fitting(Plate, Box, Zinc, FVector(0, 0, 44), FVector(1.54, .24, .04));
    if (Kind == TEXT("check"))
    {
        Fitting(Plate, Cylinder, Passed.Get(false) ? Zinc : Signal, FVector(52, 0, 58), FVector(.13, .13, .22));
    }
    else if (Kind == TEXT("change"))
    {
        for (int32 Row = 0; Row < 3; ++Row)
            Fitting(Plate, Box, Row == 1 ? Signal : Zinc, FVector(32, -10, 18 - 12 * Row), FVector(.41 - .07 * Row, .015, .034));
    }
    else
    {
        Fitting(Plate, Box, Zinc, FVector(34, -10, 2), FVector(.38, .025, .48));
    }
    auto* Label = NewObject<UTextRenderComponent>(&Plate);
    Plate.AddInstanceComponent(Label);
    Label->SetupAttachment(Face);
    Label->SetAbsolute(false, false, true);
    Label->SetWorldSize(38);
    Label->SetHorizontalAlignment(EHTA_Center);
    Label->RegisterComponent();
    Label->SetWorldLocationAndRotation(Plate.GetActorLocation() + FVector(-28, -12, 12), FRotator(0, -90, 0));
}

void NumberWorkpieceStand(AStaticMeshActor& Plate, int32 Number)
{
    if (auto* Label = Plate.FindComponentByClass<UTextRenderComponent>())
        Label->SetText(FText::AsNumber(Number));
}
