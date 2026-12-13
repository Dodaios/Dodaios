#pragma once

#include "Kismet/BlueprintFunctionLibrary.h"
#include "FjordLandscapeAuthoring.generated.h"

class UMaterialInterface;
class UStaticMesh;

/** Native Landscape construction, available to the editor's Python bridge. */
UCLASS()
class FJORDLANDSCAPEEDITOR_API UFjordLandscapeAuthoring : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    UFUNCTION(BlueprintCallable, Category = "Fjord|Editor")
    static AActor* ImportRelief(const FString& HeightFile, int32 Samples, FVector Origin,
                                FVector Scale, UMaterialInterface* Surface);

    UFUNCTION(BlueprintCallable, Category = "Fjord|Editor")
    static AActor* PlaceInstances(UStaticMesh* Mesh, const TArray<FTransform>& Instances);
};
