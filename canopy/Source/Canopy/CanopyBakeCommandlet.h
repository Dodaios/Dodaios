#pragma once

#include "CoreMinimal.h"
#include "Commandlets/Commandlet.h"
#include "CanopyBakeCommandlet.generated.h"

UCLASS()
class UCanopyBakeCommandlet : public UCommandlet
{
    GENERATED_BODY()

public:
    virtual int32 Main(const FString& Params) override;
};
