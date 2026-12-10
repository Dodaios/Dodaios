#pragma once

#include "GameFramework/Pawn.h"
#include "SurveyPawn.generated.h"

class USpringArmComponent;
class UCameraComponent;
class UPixelStreaming2Input;
class AStaticMeshActor;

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
    UPROPERTY() TObjectPtr<UPixelStreaming2Input> StreamInput;
    UPROPERTY() TMap<FString, TObjectPtr<AStaticMeshActor>> Facilities;
    UPROPERTY() TMap<FString, TObjectPtr<AStaticMeshActor>> Workpieces;
    UPROPERTY() TMap<FString, TObjectPtr<AStaticMeshActor>> Carriers;
    TMap<FString, FVector> CarrierTracks;
    TOptional<FVector> Destination;
    UFUNCTION() void ReceiveWorld(const FString& Descriptor);
    bool SiteLocation(const FString& Plot, FVector& Out) const;
    void Inspect();
    FVector2D Movement = FVector2D::ZeroVector;
    float OrbitInput = 0.0f;
    float Distance = 6000.0f;
    void Forward(float Value);
    void Right(float Value);
    void Orbit(float Value);
    void Zoom(float Value);
};
