#pragma once
#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "CanopyMode.generated.h"

namespace Canopy
{
class World;
}
UCLASS()
class CANOPY_API ACanopyMode : public AGameModeBase
{
    GENERATED_BODY()
public:
    ACanopyMode();
    virtual void BeginPlay() override;
    virtual void Tick(float DeltaSeconds) override;
    virtual void EndPlay(const EEndPlayReason::Type Why) override;

private:
    Canopy::World* Campus = nullptr;
};
