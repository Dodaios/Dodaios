#pragma once

#include "CoreMinimal.h"

class AStaticMeshActor;

/** Mount a physical inspection panel for a single versioned result. All
 * fittings belong to the same actor so picking the face or frame opens it. */
void FitWorkpieceStand(AStaticMeshActor& Plate, const FString& Kind, TOptional<bool> Passed);
void NumberWorkpieceStand(AStaticMeshActor& Plate, int32 Number);
