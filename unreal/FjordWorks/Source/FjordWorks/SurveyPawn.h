#pragma once

#include "GameFramework/Pawn.h"
#include "SurveyPawn.generated.h"

class USpringArmComponent;
class UCameraComponent;
class UActorComponent;
class AStaticMeshActor;
class ALandscapeProxy;

USTRUCT()
struct FConvoyUnit
{
    GENERATED_BODY()
    UPROPERTY() TObjectPtr<AStaticMeshActor> Actor = nullptr;
    FVector Start = FVector::ZeroVector;
    FVector End = FVector::ZeroVector;
    double Speed = 0.015;
    double Phase = 0.0;
};

UCLASS()
class ASurveyPawn : public APawn
{
    GENERATED_BODY()
public:
    ASurveyPawn();
    virtual void Tick(float DeltaSeconds) override;
    virtual void BeginPlay() override;
    virtual void SetupPlayerInputComponent(UInputComponent* Input) override;
private:
    UPROPERTY() TObjectPtr<USpringArmComponent> Arm;
    UPROPERTY() TObjectPtr<UCameraComponent> Camera;
    UPROPERTY() TObjectPtr<UActorComponent> StreamInput;
    UPROPERTY() TMap<FString, TObjectPtr<AStaticMeshActor>> Facilities;
    UPROPERTY() TMap<FString, TObjectPtr<AStaticMeshActor>> Workpieces;
    UPROPERTY() TArray<FConvoyUnit> Convoys;
    TMap<FString, FVector> SectorAnchors;
    TArray<FString> LeadingPieces;
    FString LastMarkers;
    FString LastCamera;
    double NextMarkersAt = 0;
    TWeakObjectPtr<ALandscapeProxy> Landscape;
    TOptional<FVector> TarnCenter;
    UPROPERTY() TMap<FString, TObjectPtr<AStaticMeshActor>> Carriers;
    TMap<FString, FVector> CarrierTracks;
    TOptional<FVector> Destination;
    FRotator ArrivalHeading = FRotator::ZeroRotator;
    float ArrivalTilt = -34.0f;
    float ProfileStopTime = -1.0f;
    bool bRideCapture = false;
    UFUNCTION() void ReceiveWorld(const FString& Descriptor);
    bool SiteLocation(const FString& Plot, FVector& Out) const;
    void SpawnConvoys();
    void Inspect();
    void FocusSite(const FString& Plot, const FVector& Anchor);
    void JumpToWorld(double WorldX, double WorldY);
    void InspectFrame(double U, double V, const FString& RequestId);
    void ReportHit(const FHitResult& Hit, const FString& RequestId);
    void PublishMarkers();
    void PublishCamera();
    void ClearSurveyBoom(float DeltaSeconds);
    FVector2D Movement = FVector2D::ZeroVector;
    float OrbitInput = 0.0f;
    float Distance = 32000.0f;
    void Forward(float Value);
    void Right(float Value);
    void Orbit(float Value);
    void Zoom(float Value);
};
