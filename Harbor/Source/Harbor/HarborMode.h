#pragma once
#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "HarborMode.generated.h"

class FHarborScene;

UCLASS()
class AHarborMode : public AGameModeBase
{
    GENERATED_BODY()
public:
    AHarborMode();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    virtual void EndPlay(const EEndPlayReason::Type Reason) override;
private:
    TSharedPtr<FHarborScene> Scene;
};
