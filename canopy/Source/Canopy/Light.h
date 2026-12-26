#pragma once
#include "Fabric.h"
class UDirectionalLightComponent;
class UExponentialHeightFogComponent;
class USkyLightComponent;
class USkyAtmosphereComponent;
class UPointLightComponent;
class UCameraComponent;

namespace Canopy
{
class Light
{
public:
    Light(Fabric& Scene, UCameraComponent* Frame);
    void Update(double Seconds, double Time, int32 Map, double Range);
    void Lamp(V Position, float Radius, float Power, FLinearColor Hue, USceneComponent* Parent = nullptr);
    void Beam(V From, V To, float Radius, float Candela, float Inner, float Outer, FLinearColor Hue,
              USceneComponent* Parent = nullptr, bool Shadow = false);
    void District(Library* Beyond, const Placement& DistrictParts, int32 Id);
    void SetFerryLights(int Mode);
    double Day = 1.;

private:
    void ValleyNight(const Library& Beyond, const Placement& DistrictParts);
    Fabric& Scene;
    UCameraComponent* Lens;
    UDirectionalLightComponent* Sun;
    UDirectionalLightComponent* Ground;
    UDirectionalLightComponent* Fill;
    USkyLightComponent* Sky;
    USkyAtmosphereComponent* Air;
    UExponentialHeightFogComponent* Fog;
    TArray<UPointLightComponent*> Lamps;
    TArray<float> Watts;
    int32 FloorCount = 0, FerryStart = -1, FerryEnd = -1, FerryMode = -1;
    int32 PriorMap = -1;
    int32 RelightFrames = 0;
    double PriorTime = -900;
    double ShadowRange = 0;
};
} // namespace Canopy
