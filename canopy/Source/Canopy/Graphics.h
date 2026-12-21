#pragma once

#include "CoreMinimal.h"

namespace Canopy
{
struct Graphics
{
    Graphics();
    void SetDistrict(int32 Id) const;

    FString Name;
    bool Eco = false;
    bool Detailed = false;
    bool Cinematic = false;
    bool Nanite = false;
    bool VirtualShadows = false;
    bool Lumen = false;
};
} // namespace Canopy
