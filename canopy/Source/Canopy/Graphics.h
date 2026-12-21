#pragma once

#include "CoreMinimal.h"

namespace Canopy
{
struct Graphics
{
    Graphics();

    FString Name;
    bool Eco = false;
    bool Detailed = false;
    bool Cinematic = false;
    bool Nanite = false;
    bool VirtualShadows = false;
    bool Lumen = false;
};
} // namespace Canopy
