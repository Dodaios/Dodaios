#include "SurveyPawn.h"

#include "Camera/CameraComponent.h"
#include "Components/InputComponent.h"
#include "Components/SceneComponent.h"
#include "Engine/World.h"
#include "Engine/StaticMeshActor.h"
#include "GameFramework/SpringArmComponent.h"
#include "ProfilingDebugging/CsvProfiler.h"
#include "LandscapeProxy.h"

ASurveyPawn::ASurveyPawn()
{
    PrimaryActorTick.bCanEverTick = true;
    SetRootComponent(CreateDefaultSubobject<USceneComponent>(TEXT("SurveyAnchor")));
    Arm = CreateDefaultSubobject<USpringArmComponent>(TEXT("TerrainClearance"));
    Arm->SetupAttachment(RootComponent);
    Arm->SetRelativeRotation(FRotator(-23.0, 0.0, 0.0));
    Arm->TargetArmLength = Distance;
    Arm->ProbeSize = 45.0f;
    // A survey target can lie inside the station being inspected. A character
    // spring arm would retract into that station; resolve the view from above.
    Arm->bDoCollisionTest = false;
    Camera = CreateDefaultSubobject<UCameraComponent>(TEXT("SurveyLens"));
    Camera->SetupAttachment(Arm, USpringArmComponent::SocketName);
    Camera->FieldOfView = 48.0f;
    // Keep snow, dark steel and the sky comparable across the whole route.
    // The authored sun is 47,000 lux; this lens meters the scene at EV 13.6.
    auto& Lens = Camera->PostProcessSettings;
    Lens.bOverride_AutoExposureMethod = true;
    Lens.AutoExposureMethod = AEM_Manual;
    Lens.bOverride_AutoExposureApplyPhysicalCameraExposure = true;
    Lens.AutoExposureApplyPhysicalCameraExposure = true;
    Lens.bOverride_AutoExposureBias = true;
    Lens.AutoExposureBias = 0.0f;
    Lens.bOverride_CameraISO = true;
    Lens.CameraISO = 100.0f;
    Lens.bOverride_CameraShutterSpeed = true;
    Lens.CameraShutterSpeed = 100.0f;
    Lens.bOverride_DepthOfFieldFstop = true;
    Lens.DepthOfFieldFstop = 11.0f;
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
    if (Value == 0) return;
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
        if (FMath::IsNearlyZero(OrbitInput))
            SetActorRotation(FMath::RInterpTo(GetActorRotation(), ArrivalHeading, DeltaSeconds, 2.4f));
        Arm->SetRelativeRotation(FMath::RInterpTo(Arm->GetRelativeRotation(), FRotator(ArrivalTilt, 0, 0), DeltaSeconds, 2.4f));
        Target = FMath::VInterpTo(Target, Destination.GetValue(), DeltaSeconds, 2.8f);
        if (FVector::DistSquared2D(Target, Destination.GetValue()) < 4.0 &&
            Arm->GetRelativeRotation().Equals(FRotator(ArrivalTilt, 0, 0), 0.1) &&
            (!FMath::IsNearlyZero(OrbitInput) || GetActorRotation().Equals(ArrivalHeading, 0.1))) Destination.Reset();
    }
    // Sample the landscape itself so crossing a cable or roof cannot throw
    // the camera upwards. Open sea and the mountain tarn have separate datums.
    const TOptional<float> TerrainZ = Landscape.IsValid() ? Landscape->GetHeightAtLocation(Target) : TOptional<float>();
    if (TerrainZ.IsSet())
    {
        double Floor = FMath::Max(0.0, static_cast<double>(TerrainZ.GetValue()));
        if (TarnCenter.IsSet() && Floor < TarnCenter->Z)
        {
            const double Y = (Target.Y - TarnCenter->Y) / 7200.0;
            const double X = (Target.X - TarnCenter->X) / 4200.0;
            const double Angle = FMath::Atan2(Y, X);
            const double Radius = FMath::Sqrt(FMath::Square(X + .23 * Y) + Y * Y) *
                (1.0 + .10 * FMath::Cos(3.0 * Angle) + .05 * FMath::Sin(5.0 * Angle));
            if (Radius <= 1.07) Floor = TarnCenter->Z;
        }
        Target.Z = FMath::Max(Floor + 180, FMath::FInterpTo(GetActorLocation().Z, Floor + 180, DeltaSeconds, 9.0));
        SetActorLocation(Target);
    }
    Arm->TargetArmLength = FMath::FInterpTo(Arm->TargetArmLength, Distance, DeltaSeconds, 8.0f);
    ClearSurveyBoom(DeltaSeconds);
    if (GetWorld()->TimeSeconds >= NextMarkersAt)
    {
        PublishMarkers();
        NextMarkersAt = GetWorld()->TimeSeconds + 0.1;
    }
#if CSV_PROFILER
    if (bRideCapture && ProfileStopTime > 0 && GetWorld()->TimeSeconds >= ProfileStopTime)
    {
        FCsvProfiler::Get()->EndCapture();
        bRideCapture = false;
        ProfileStopTime = -1;
    }
#endif
}

void ASurveyPawn::ClearSurveyBoom(float DeltaSeconds)
{
    if (!Landscape.IsValid()) return;
    const FVector Origin = GetActorLocation();
    FVector Boom = -Arm->GetForwardVector() * Arm->TargetArmLength;
    double Lift = 0;
    for (int32 Sample = 1; Sample <= 8; ++Sample)
    {
        const FVector Point = Origin + Boom * (Sample / 8.0);
        const auto Height = Landscape->GetHeightAtLocation(Point);
        if (Height.IsSet()) Lift = FMath::Max(Lift, FMath::Max(0., static_cast<double>(Height.GetValue())) + 140. - Point.Z);
    }
    // At inspection zoom keep the lens above gantries, roofs and cable pylons.
    const FVector Eye = Origin + Boom;
    FHitResult Hit;
    if (GetWorld()->LineTraceSingleByChannel(Hit, Eye + FVector(0,0,50000), Eye - FVector(0,0,50000),
        ECC_Visibility, FCollisionQueryParams(SCENE_QUERY_STAT(FjordLensClearance), false, this)))
        Lift = FMath::Max(Lift, Hit.ImpactPoint.Z + 115. - Eye.Z);
    Arm->TargetOffset.Z = FMath::Max(Lift, FMath::FInterpTo(Arm->TargetOffset.Z, Lift, DeltaSeconds, 7.0));
}

void ASurveyPawn::FocusSite(const FString& Plot, const FVector& Anchor)
{
    if (Plot == TEXT("overview"))
    {
        ArrivalHeading = FRotator(0, 110, 0);
        ArrivalTilt = -23;
        Distance = 22000;
        Destination = Anchor + FVector(350, 400, 180);
        return;
    }
    const bool Harbor = Plot.StartsWith(TEXT("harbor-"));
    const bool Summit = Plot.StartsWith(TEXT("summit-"));
    ArrivalHeading = FRotator(0, Harbor ? 140 : 110, 0);
    ArrivalTilt = Harbor ? -32 : Summit ? -29 : -35;
    Distance = Harbor ? 14500 : Summit ? 10000 : 9400;
    Destination = Anchor + (Harbor ? FVector(-1950, 700, 180) : FVector(350, 400, 180));
#if CSV_PROFILER
    if (FParse::Param(FCommandLine::Get(), TEXT("FjordProfileRide")))
    {
        if (Summit && !bRideCapture && !FCsvProfiler::IsCapturing())
        {
            FCsvProfiler::Get()->BeginCapture();
            bRideCapture = true;
        }
        if (Harbor && bRideCapture) ProfileStopTime = GetWorld()->TimeSeconds + 3;
    }
#endif
}
