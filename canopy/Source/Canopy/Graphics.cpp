#include "Graphics.h"
#include "HAL/IConsoleManager.h"
#include "RenderUtils.h"
#include "RHI.h"

namespace Canopy
{
namespace
{
void Configure(const TCHAR* Key, int32 Value)
{
    if (IConsoleVariable* Var = IConsoleManager::Get().FindConsoleVariable(Key))
        Var->Set(Value, ECVF_SetByCode);
    else
        UE_LOG(LogTemp, Warning, TEXT("Canopy missing graphics setting %s"), Key);
}
} // namespace

Graphics::Graphics()
{
    FParse::Value(FCommandLine::Get(), TEXT("CanopyGraphics="), Name);
    Eco = Name == TEXT("eco");
    Cinematic = Name == TEXT("cinematic");
    if (!Eco && !Cinematic && Name != TEXT("balanced"))
        Name = TEXT("ultra");
    Detailed = Cinematic || Name == TEXT("ultra");

    // Profiles are fixed for the lifetime of a renderer, across district changes.
    // The lower tiers keep the same output dimensions and readable desk displays.
    Configure(TEXT("r.SSR.Quality"), Eco ? 1 : Detailed ? 3 : 2);
    Configure(TEXT("r.AmbientOcclusionLevels"), Eco ? 1 : 2);
    Configure(TEXT("r.VolumetricFog.GridPixelSize"), Eco ? 20 : Cinematic ? 10 : Detailed ? 12 : 16);
    Configure(TEXT("r.VolumetricFog.GridSizeZ"), Eco ? 48 : Cinematic ? 112 : Detailed ? 96 : 72);
    Configure(TEXT("r.Shadow.MaxCSMResolution"), Eco ? 1536 : Detailed ? 4096 : 2048);
    Configure(TEXT("r.MaxAnisotropy"), Eco ? 4 : Detailed ? 16 : 8);
    Nanite = Cinematic && UseNanite(GMaxRHIShaderPlatform);
    Configure(TEXT("r.Shadow.Virtual.Enable"), Nanite ? 1 : 0);
    VirtualShadows = Nanite && UseVirtualShadowMaps(GMaxRHIShaderPlatform);
    if (VirtualShadows)
    {
        Configure(TEXT("r.Shadow.Virtual.Clipmap.LastLevel"), 16);
        Configure(TEXT("r.Shadow.Virtual.NonNanite.IncludeInCoarsePages"), 0);
        // Cull local shadow work against receivers in the workshop while
        // retaining coarse directional coverage for the atmosphere.
        Configure(TEXT("r.Shadow.Virtual.UseReceiverMaskLocal"), 1);
    }
    Lumen = Nanite && DoesPlatformSupportLumenGI(GMaxRHIShaderPlatform);
    if (Lumen)
    {
        Configure(TEXT("r.DynamicGlobalIlluminationMethod"), 1);
        Configure(TEXT("r.ReflectionMethod"), 1);
        Configure(TEXT("r.Lumen.HardwareRayTracing"), 0);
    }
    UE_LOG(LogTemp, Display, TEXT("Canopy graphics %s: Nanite=%d virtual shadows=%d Lumen=%d"), *Name, Nanite,
           VirtualShadows, Lumen);
}

void Graphics::SetDistrict(int32 Id) const
{
    // At road and rail height long track sections span several clip levels
    // at once. Keep the finer split inside the grove and canyon.
    if (VirtualShadows)
        Configure(TEXT("r.Shadow.Virtual.Clipmap.FirstLevel"), (Id == 1 || Id == 2) ? 12 : 11);
}
} // namespace Canopy
