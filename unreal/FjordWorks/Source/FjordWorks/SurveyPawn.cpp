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
    Arm->SetRelativeRotation(FRotator(-34.0, 0.0, 0.0));
    Arm->TargetArmLength = Distance;
    Arm->ProbeSize = 45.0f;
    Arm->bDoCollisionTest = false;
    Camera = CreateDefaultSubobject<UCameraComponent>(TEXT("SurveyLens"));
    Camera->SetupAttachment(Arm, USpringArmComponent::SocketName);
    Camera->FieldOfView = 48.0f;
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
    Lens.CameraShutterSpeed = 80.0f;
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
    // Allow close inspection (12 m) up to full continental tactical overview (2.8 km).
    Distance = FMath::Clamp(Distance * FMath::Pow(0.80f, Value), 1200.0f, 280000.0f);
}

void ASurveyPawn::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    const double Now = GetWorld()->GetTimeSeconds();
    for (const auto& Pair : Carriers)
    {
        if (!IsValid(Pair.Value)) continue;
        const FVector& Origin = CarrierTracks.FindChecked(Pair.Key);
        const double Phase = Now * 0.28 + (GetTypeHash(Pair.Key) % 17);
        Pair.Value->SetActorLocation(Origin + FVector(0, 480.0 * FMath::Sin(Phase), 0));
    }
    // Patrolling armored supply convoys moving across inter-sector routes
    for (const FConvoyUnit& Convoy : Convoys)
    {
        if (!IsValid(Convoy.Actor)) continue;
        const double Cycle = FMath::Fmod(Now * Convoy.Speed + Convoy.Phase, 2.0);
        const bool ForwardLeg = Cycle <= 1.0;
        const double Alpha = ForwardLeg ? Cycle : (2.0 - Cycle);
        FVector Pos = FMath::Lerp(Convoy.Start, Convoy.End, Alpha);
        if (Landscape.IsValid())
        {
            if (const auto Ground = Landscape->GetHeightAtLocation(Pos); Ground.IsSet())
            {
                Pos.Z = FMath::Max(160.0, static_cast<double>(Ground.GetValue()) + 120.0);
            }
        }
        const FVector Dir = ForwardLeg ? (Convoy.End - Convoy.Start) : (Convoy.Start - Convoy.End);
        Convoy.Actor->SetActorLocationAndRotation(Pos, FRotator(0.0, Dir.Rotation().Yaw, 0.0));
    }

    AddActorWorldRotation(FRotator(0, OrbitInput * 75.0f * DeltaSeconds, 0));
    const FRotator Yaw(0, GetActorRotation().Yaw, 0);
    const FVector Velocity = Yaw.RotateVector(FVector(Movement.X, Movement.Y, 0).GetClampedToMaxSize(1));
    FVector Target = GetActorLocation() + Velocity * DeltaSeconds * FMath::Max(2400.0f, Distance * 1.45f);
    if (!Velocity.IsNearlyZero()) Destination.Reset();
    if (Destination.IsSet())
    {
        if (FMath::IsNearlyZero(OrbitInput))
            SetActorRotation(FMath::RInterpTo(GetActorRotation(), ArrivalHeading, DeltaSeconds, 3.2f));
        Arm->SetRelativeRotation(FMath::RInterpTo(Arm->GetRelativeRotation(), FRotator(ArrivalTilt, 0, 0), DeltaSeconds, 3.2f));
        const double DistSq = FVector::DistSquared2D(Target, Destination.GetValue());
        const float InterpSpeed = DistSq > 14400000000.0 ? 4.8f : 3.2f;
        Target = FMath::VInterpTo(Target, Destination.GetValue(), DeltaSeconds, InterpSpeed);
        if (FVector::DistSquared2D(Target, Destination.GetValue()) < 25.0 &&
            Arm->GetRelativeRotation().Equals(FRotator(ArrivalTilt, 0, 0), 0.2) &&
            (!FMath::IsNearlyZero(OrbitInput) || GetActorRotation().Equals(ArrivalHeading, 0.2))) Destination.Reset();
    }
    // Keep camera inside the 16.1 x 16.1 km continent bounds.
    Target.X = FMath::Clamp(Target.X, -792000.0, 792000.0);
    Target.Y = FMath::Clamp(Target.Y, -792000.0, 792000.0);

    const TOptional<float> TerrainZ = Landscape.IsValid() ? Landscape->GetHeightAtLocation(Target) : TOptional<float>();
    if (TerrainZ.IsSet())
    {
        double Floor = FMath::Max(0.0, static_cast<double>(TerrainZ.GetValue()));
        if (TarnCenter.IsSet() && Floor < TarnCenter->Z)
        {
            const double Y = (Target.Y - TarnCenter->Y) / 34000.0;
            const double X = (Target.X - TarnCenter->X) / 46000.0;
            if (X * X + Y * Y <= 1.15) Floor = TarnCenter->Z;
        }
        Target.Z = FMath::Max(Floor + 220.0, FMath::FInterpTo(GetActorLocation().Z, Floor + 220.0, DeltaSeconds, 9.0));
        SetActorLocation(Target);
    }
    Arm->TargetArmLength = FMath::FInterpTo(Arm->TargetArmLength, Distance, DeltaSeconds, 7.5f);
    ClearSurveyBoom(DeltaSeconds);
    if (Now >= NextMarkersAt)
    {
        PublishMarkers();
        PublishCamera();
        NextMarkersAt = Now + 0.1;
    }
#if CSV_PROFILER
    if (bRideCapture && ProfileStopTime > 0 && Now >= ProfileStopTime)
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
        if (Height.IsSet()) Lift = FMath::Max(Lift, FMath::Max(0., static_cast<double>(Height.GetValue())) + 180. - Point.Z);
    }
    const FVector Eye = Origin + Boom;
    FHitResult Hit;
    if (GetWorld()->LineTraceSingleByChannel(Hit, Eye + FVector(0, 0, 80000), Eye - FVector(0, 0, 80000),
        ECC_Visibility, FCollisionQueryParams(SCENE_QUERY_STAT(FjordLensClearance), false, this)))
        Lift = FMath::Max(Lift, Hit.ImpactPoint.Z + 140. - Eye.Z);
    Arm->TargetOffset.Z = FMath::Max(Lift, FMath::FInterpTo(Arm->TargetOffset.Z, Lift, DeltaSeconds, 7.0));
}

void ASurveyPawn::FocusSite(const FString& Plot, const FVector& Anchor)
{
    if (Plot == TEXT("overview"))
    {
        ArrivalHeading = FRotator(0, 95, 0);
        ArrivalTilt = -44;
        Distance = 195000;
        Destination = Anchor + FVector(0, 4000, 220);
        return;
    }
    const bool Coastal = Plot.StartsWith(TEXT("harbor-")) || Plot.StartsWith(TEXT("shipyard-"));
    const bool Citadel = Plot.StartsWith(TEXT("summit-")) || Plot.StartsWith(TEXT("bastion-")) || Plot.StartsWith(TEXT("archive-"));
    ArrivalHeading = FRotator(0, Coastal ? 140 : Citadel ? 115 : 108, 0);
    ArrivalTilt = Coastal ? -32 : Citadel ? -30 : -34;
    Distance = Coastal ? 18500 : Citadel ? 16000 : 14500;
    Destination = Anchor + (Coastal ? FVector(-1950, 1200, 220) : FVector(350, 900, 220));
#if CSV_PROFILER
    if (FParse::Param(FCommandLine::Get(), TEXT("FjordProfileRide")))
    {
        if (Plot.StartsWith(TEXT("summit-")) && !bRideCapture && !FCsvProfiler::IsCapturing())
        {
            FCsvProfiler::Get()->BeginCapture();
            bRideCapture = true;
        }
        if (Plot.StartsWith(TEXT("harbor-")) && bRideCapture) ProfileStopTime = GetWorld()->TimeSeconds + 3;
    }
#endif
}

void ASurveyPawn::JumpToWorld(double WorldX, double WorldY)
{
    const double ClampedX = FMath::Clamp(WorldX, -760000.0, 760000.0);
    const double ClampedY = FMath::Clamp(WorldY, -760000.0, 760000.0);
    double GroundZ = GetActorLocation().Z;
    if (Landscape.IsValid())
    {
        if (const auto Height = Landscape->GetHeightAtLocation(FVector(ClampedX, ClampedY, 0.0)); Height.IsSet())
        {
            GroundZ = FMath::Max(0.0, static_cast<double>(Height.GetValue()));
        }
    }
    ArrivalHeading = FRotator(0, GetActorRotation().Yaw, 0);
    ArrivalTilt = FMath::Clamp(ArrivalTilt, -48.0f, -24.0f);
    Destination = FVector(ClampedX, ClampedY, GroundZ + 220.0);
}
