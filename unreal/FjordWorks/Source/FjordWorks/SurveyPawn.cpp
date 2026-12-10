#include "SurveyPawn.h"

#include "Camera/CameraComponent.h"
#include "Components/InputComponent.h"
#include "Components/SceneComponent.h"
#include "Engine/World.h"
#include "Engine/StaticMeshActor.h"
#include "GameFramework/SpringArmComponent.h"
#include "PixelStreaming2InputComponent.h"

ASurveyPawn::ASurveyPawn()
{
    PrimaryActorTick.bCanEverTick = true;
    SetRootComponent(CreateDefaultSubobject<USceneComponent>(TEXT("SurveyAnchor")));
    Arm = CreateDefaultSubobject<USpringArmComponent>(TEXT("TerrainClearance"));
    Arm->SetupAttachment(RootComponent);
    Arm->SetRelativeRotation(FRotator(-38.0, 0.0, 0.0));
    Arm->TargetArmLength = Distance;
    Arm->ProbeSize = 45.0f;
    Camera = CreateDefaultSubobject<UCameraComponent>(TEXT("SurveyLens"));
    Camera->SetupAttachment(Arm, USpringArmComponent::SocketName);
    Camera->FieldOfView = 48.0f;
    StreamInput = CreateDefaultSubobject<UPixelStreaming2Input>(TEXT("DodaiosWorld"));
}

void ASurveyPawn::SetupPlayerInputComponent(UInputComponent* Input)
{
    Super::SetupPlayerInputComponent(Input);
    Input->BindAxis("TravelForward", this, &ASurveyPawn::Forward);
    Input->BindAxis("TravelRight", this, &ASurveyPawn::Right);
    Input->BindAxis("Orbit", this, &ASurveyPawn::Orbit);
    Input->BindAxis("Zoom", this, &ASurveyPawn::Zoom);
    Input->BindAction("Inspect", IE_Pressed, this, &ASurveyPawn::Inspect);
}

void ASurveyPawn::Forward(float Value) { Movement.X = Value; }
void ASurveyPawn::Right(float Value) { Movement.Y = Value; }
void ASurveyPawn::Orbit(float Value) { OrbitInput = Value; }
void ASurveyPawn::Zoom(float Value)
{
    Distance = FMath::Clamp(Distance * FMath::Pow(0.82f, Value), 500.0f, 45000.0f);
}

void ASurveyPawn::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    for (const auto& Pair : Carriers)
    {
        const FVector& Origin = CarrierTracks.FindChecked(Pair.Key);
        const double Phase = GetWorld()->GetTimeSeconds() * 0.24 + (GetTypeHash(Pair.Key) % 17);
        Pair.Value->SetActorLocation(Origin + FVector(0, 320.0 * FMath::Sin(Phase), 0));
    }
    AddActorWorldRotation(FRotator(0, OrbitInput * 75.0f * DeltaSeconds, 0));
    const FRotator Yaw(0, GetActorRotation().Yaw, 0);
    const FVector Velocity = Yaw.RotateVector(FVector(Movement.X, Movement.Y, 0).GetClampedToMaxSize(1));
    FVector Target = GetActorLocation() + Velocity * DeltaSeconds * FMath::Max(1200.0f, Distance * 1.15f);
    if (!Velocity.IsNearlyZero()) Destination.Reset();
    if (Destination.IsSet())
    {
        Target = FMath::VInterpTo(Target, Destination.GetValue(), DeltaSeconds, 2.8f);
        if (FVector::DistSquared2D(Target, Destination.GetValue()) < 4.0) Destination.Reset();
    }
    FHitResult Ground;
    const FVector Vertical(0, 0, 1000000.0);
    FCollisionQueryParams Query(SCENE_QUERY_STAT(FjordTerrain), false, this);
    if (GetWorld()->LineTraceSingleByChannel(Ground, Target + Vertical, Target - Vertical, ECC_WorldStatic, Query))
    {
        Target.Z = FMath::FInterpTo(Target.Z, Ground.ImpactPoint.Z + 180.0, DeltaSeconds, 9.0);
        SetActorLocation(Target);
    }
    Arm->TargetArmLength = FMath::FInterpTo(Arm->TargetArmLength, Distance, DeltaSeconds, 8.0f);
}
