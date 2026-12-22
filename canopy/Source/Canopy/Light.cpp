#include "Light.h"
#include "Camera/CameraComponent.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/PointLightComponent.h"
#include "Components/SpotLightComponent.h"
#include "Components/SkyAtmosphereComponent.h"
#include "Components/SkyLightComponent.h"
#include "Components/VolumetricCloudComponent.h"
#include "Materials/MaterialInstanceDynamic.h"

namespace Canopy
{
namespace
{
template <typename L> L* AddSource(Fabric& F)
{
    auto* It = NewObject<L>(F.Host);
    It->SetMobility(EComponentMobility::Movable);
    It->SetupAttachment(F.Root);
    return It;
}
} // namespace
Light::Light(Fabric& SceneIn, UCameraComponent* Frame) : Scene(SceneIn), Lens(Frame)
{
    Sun = AddSource<UDirectionalLightComponent>(Scene);
    Sun->SetRelativeRotation(R(-33., 133., 0.));
    Sun->SetIntensity(6.7f);
    Sun->SetForwardShadingPriority(5);
    Sun->SetAtmosphereSunLight(true);
    Sun->SetAtmosphereSunLightIndex(0);
    Sun->SetDynamicShadowDistanceMovableLight(27000.f);
    Sun->SetDynamicShadowCascades(4);
    Sun->SetCascadeDistributionExponent(1.7f);
    Sun->SetCascadeTransitionFraction(.18f);
    Sun->SetShadowBias(.32f);
    Sun->SetShadowSlopeBias(.44f);
    Sun->LightSourceAngle = Scene.Quality.VirtualShadows ? 1.65f : 1.31f;
    Sun->ContactShadowLength = Scene.Quality.Eco ? 0.f : Scene.Quality.Detailed ? .025f : .016f;
    Sun->RegisterComponent();
    Ground = AddSource<UDirectionalLightComponent>(Scene);
    Ground->SetCastShadows(false);
    Ground->SetIntensity(.42f);
    Ground->SetRelativeRotation(R(18., -37., 0));
    Ground->SetLightColor(FLinearColor(1.f, .82f, .66f));
    Ground->SetAtmosphereSunLight(false);
    Ground->SetVolumetricScatteringIntensity(0.f);
    Ground->RegisterComponent();
    Fill = AddSource<UDirectionalLightComponent>(Scene);
    Fill->SetCastShadows(false);
    Fill->SetIntensity(1.0f);
    Fill->SetRelativeRotation(R(-51., -65., 0.));
    Fill->SetLightColor(FLinearColor(.83f, .92f, 1.f));
    Fill->SetAtmosphereSunLight(false);
    Fill->SetVolumetricScatteringIntensity(0.f);
    Fill->RegisterComponent();
    Air = AddSource<USkyAtmosphereComponent>(Scene);
    Air->RegisterComponent();
    if (Scene.Quality.Detailed)
    {
        auto* Clouds = AddSource<UVolumetricCloudComponent>(Scene);
        Clouds->SetLayerBottomAltitude(2.4f);
        Clouds->SetLayerHeight(5.2f);
        Clouds->SetViewSampleCountScale(Scene.Quality.Cinematic ? .8f : .45f);
        Clouds->SetReflectionViewSampleCountScale(.35f);
        Clouds->SetShadowViewSampleCountScale(.42f);
        Clouds->SetShadowReflectionViewSampleCountScale(.25f);
        Clouds->RegisterComponent();
    }
    Sky = AddSource<USkyLightComponent>(Scene);
    Sky->SetRealTimeCaptureEnabled(true);
    Sky->bLowerHemisphereIsBlack = true;
    Sky->SetLowerHemisphereColor(FLinearColor(.32f, .28f, .22f));
    Sky->SetIntensity(1.f);
    Sky->RegisterComponent();
    Fog = AddSource<UExponentialHeightFogComponent>(Scene);
    Fog->SetStartDistance(1810.f);
    Fog->SetFogMaxOpacity(.84f);
    Fog->SetFogDensity(.006f);
    Fog->SetFogHeightFalloff(.16f);
    Fog->SetSecondFogHeightFalloff(1.7f);
    Fog->SetSecondFogHeightOffset(104.f);
    Fog->SetVolumetricFog(true);
    Fog->SetVolumetricFogDistance(28000.f);
    Fog->SetVolumetricFogScatteringDistribution(.42f);
    Fog->RegisterComponent();
    const auto Warm = FLinearColor(1.f, .58f, .26f);
    for (double X : {-24., -19., -14., -9.})
        Lamp(Point(X, -14.9, 1.98), 278, 127., FLinearColor(1.f, .44f, .09f));
    for (double X : {9.5, 13., 16.5, 22.9})
        Lamp(Point(X, -15., 3.1), 410, 230., Warm);
    for (double X : {-28., -19., -9., 1., 11., 21., 29.})
        for (double Y : {-6., 4.7, 15.3})
            Lamp(Point(X, Y, 4.7), 900, 630., Warm);
    for (double X : {-13.6, -7., 0., 7.5, 15., 23.})
        Lamp(Point(X, 16.3, 7.8), 700, 620., Warm);
    for (double X : {-25., -14., -4., 5., 14., 24.})
        Lamp(Point(X, -19., 4.8), 700, 510., Warm);
    Lamp(Point(-13.1, -21.50, 3.54), 470, 1360, FLinearColor(.92f, .943f, 1.f));
    Lamp(Point(-15.53, -19.05, 3.50), 392, 890, Warm);
    Lamp(Point(10.3, -20.4, 2.4), 360, 392, FLinearColor(.94f, .971f, 1.f));
    for (double X : {-25., -13., 0., 13., 25.})
        Lamp(Point(X, -.25, 9.3), 1460, 825., Warm);
    auto& Post = Lens->PostProcessSettings;
    Post.bOverride_AutoExposureMethod = true;
    Post.AutoExposureMethod = AEM_Manual;
    Post.bOverride_AutoExposureApplyPhysicalCameraExposure = true;
    Post.AutoExposureApplyPhysicalCameraExposure = false;
    Post.bOverride_AutoExposureBias = true;
    Post.AutoExposureBias = 0.f;
    Post.bOverride_BloomIntensity = true;
    Post.BloomIntensity = .54f;
    Post.bOverride_BloomThreshold = true;
    Post.BloomThreshold = 1.22f;
    Post.bOverride_VignetteIntensity = true;
    Post.VignetteIntensity = .226f;
    Post.bOverride_LensFlareIntensity = true;
    Post.LensFlareIntensity = 0.f;
    Post.bOverride_AmbientOcclusionIntensity = true;
    Post.AmbientOcclusionIntensity = Scene.Quality.Detailed ? 1.13f : .92f;
    Post.bOverride_AmbientOcclusionRadius = true;
    Post.AmbientOcclusionRadius = Scene.Quality.Detailed ? 68.f : 103.f;
    Post.bOverride_AmbientOcclusionRadiusInWS = true;
    Post.AmbientOcclusionRadiusInWS = true;
    Post.bOverride_ScreenSpaceReflectionIntensity = true;
    Post.ScreenSpaceReflectionIntensity = 100.f;
    Post.bOverride_ScreenSpaceReflectionQuality = true;
    Post.ScreenSpaceReflectionQuality = Scene.Quality.Detailed ? 90.f : 67.f;
    if (Scene.Quality.Lumen)
    {
        Post.bOverride_DynamicGlobalIlluminationMethod = true;
        Post.DynamicGlobalIlluminationMethod = EDynamicGlobalIlluminationMethod::Lumen;
        Post.bOverride_ReflectionMethod = true;
        Post.ReflectionMethod = EReflectionMethod::Lumen;
        Post.bOverride_LumenSceneLightingUpdateSpeed = true;
        Post.bOverride_LumenFinalGatherLightingUpdateSpeed = true;
    }
    Post.bOverride_ColorContrast = true;
    Post.ColorContrast = FVector4(1., 1., 1., 1.062);
    Post.bOverride_ColorSaturation = true;
    Post.ColorSaturation = FVector4(1., 1., 1., .974);
    Lens->PostProcessBlendWeight = 1.f;
}
void Light::Lamp(V Position, float Radius, float Power, FLinearColor Hue, USceneComponent* Parent)
{
    auto* PointLamp = AddSource<UPointLightComponent>(Scene);
    if (Parent)
        PointLamp->SetupAttachment(Parent);
    PointLamp->SetRelativeLocation(Position);
    PointLamp->SetCastShadows(false);
    PointLamp->SetLightColor(Hue);
    PointLamp->SetIntensityUnits(ELightUnits::Candelas);
    PointLamp->SetAttenuationRadius(Radius);
    PointLamp->SetIntensity(Power);
    PointLamp->SetSourceRadius(22.f);
    PointLamp->SetSoftSourceRadius(52.f);
    PointLamp->SetVolumetricScatteringIntensity(Parent ? 0.f : .14f);
    PointLamp->RegisterComponent();
    Lamps.Add(PointLamp);
    Watts.Add(Power);
}
void Light::Beam(V From, V To, float Radius, float Candela, float Inner, float Outer, FLinearColor Hue,
                 USceneComponent* Parent, bool Shadow)
{
    auto* Source = AddSource<USpotLightComponent>(Scene);
    if (Parent)
        Source->SetupAttachment(Parent);
    Source->SetRelativeLocationAndRotation(From, (To - From).Rotation());
    Source->SetLightColor(Hue, false);
    Source->SetCastShadows(Scene.Quality.Detailed && Shadow);
    Source->SetIntensityUnits(ELightUnits::Candelas);
    Source->SetAttenuationRadius(Radius);
    Source->SetInnerConeAngle(Inner);
    Source->SetOuterConeAngle(Outer);
    Source->SetSourceRadius(Parent ? 11.f : 29.f);
    Source->SetSoftSourceRadius(Parent ? 23.f : 47.f);
    Source->SetVolumetricScatteringIntensity(Parent ? .07f : .15f);
    Source->SetIntensity(0.f);
    Source->RegisterComponent();
    Lamps.Add(Source);
    Watts.Add(Candela);
}

void Light::ValleyNight(const Library& Beyond, const Placement& DistrictParts)
{
    const auto Ember = FLinearColor(1.f, .471f, .156f);
    const auto Brass = FLinearColor(1.f, .643f, .324f);
    const auto Linen = FLinearColor(1.f, .796f, .566f);
    // The emitters follow the local geometry in redwood_quay.py and
    // redwood_transit.py. Every interchange has a different rotation.
    if (const auto* Rows = Beyond.Luminaires.Find(TEXT("Way light")))
        for (const T& Pole : *Rows)
        {
            const V Source = Pole.TransformPosition(Point(0., -.572, 3.21));
            const V Aim = Pole.TransformPosition(Point(0., -1.67, .06));
            Beam(Source, Aim, 855.f, 84.f, 35.f, 73.f, Brass);
        }
    if (const auto* Rows = Beyond.Luminaires.Find(TEXT("Path lantern")))
        for (const T& Pole : *Rows)
            Lamp(Pole.TransformPosition(Point(0., 0., .54)), 288.f, 2.45f, Ember);
    if (const auto* Rows = Beyond.Luminaires.Find(TEXT("Forest line interchange")))
        for (const T& Platform : *Rows)
        {
            for (double X : {-8.42, 0., 8.42})
                Lamp(Platform.TransformPosition(Point(X, 2.49, 10.37)), 735.f, 85.f, Linen);
            Lamp(Platform.TransformPosition(Point(-.53, 7.61, 4.12)), 764.f, 55.f, Brass);
        }
    // Light the six moving interiors and a covered landing in deck space.
    for (int32 I = 0; I < Beyond.Nodes.Num(); ++I)
    {
        auto* Car = DistrictParts.Pivots.IsValidIndex(I) ? DistrictParts.Pivots[I] : nullptr;
        if (!Car)
            continue;
        const FString Id = Beyond.Nodes[I].Name.ToString();
        if (Id.StartsWith(TEXT("GroveCab")))
        {
            Lamp(Point(0., 1.49, 2.52), 341.f, 9.5f, Linen, Car);
            Lamp(Point(0., -1.49, 2.52), 341.f, 9.5f, Linen, Car);
            if (Id == TEXT("GroveCabA") || Id == TEXT("GroveCabD"))
                Beam(Point(0., -3.64, .923), Point(0., -11.2, 0.), 1575.f, 92.f, 13.f, 29.f, Linen, Car);
        }
        else if (Id == TEXT("GroveFerry"))
        {
            FerryStart = Lamps.Num();
            Lamp(Point(0., -1.68, .87), 140.f, 4.f, Brass, Car);
            Lamp(Point(0., 1.09, 2.19), 346.f, 8.f, Brass, Car);
            Lamp(Point(0., -.61, 2.15), 295.f, 5.f, Linen, Car);
            Beam(Point(0., -3.15, .55), Point(0., -9.74, -.12), 1600.f, 149.f, 9.f, 24.f, Linen, Car);
            FerryEnd = Lamps.Num();
        }
    }
    for (double X : {-41.9, -37.5, -33.1})
        Lamp(Point(X, -110.68, .156), 653.f, 54.f, Brass);
    // Follow the curved walking surfaces of both suspension spans.
    for (int32 Side = 0; Side < 2; ++Side)
    {
        const int32 Count = Side ? 8 : 13;
        for (int32 I = 0; I < Count; ++I)
        {
            const double U = (I + .5) / Count;
            const double Z =
                FMath::Lerp(-.432, Side ? 2.88 : 3.58, U) + (Side ? 1.01 : 2.06) * FMath::Sin(UE_DOUBLE_PI * U);
            const double Edge = (I % 2 ? 1. : -1.) * (Side ? 1.63 : 1.88);
            Lamp(Side ? Point(103.3 + U * 73.5, 28.5 + Edge, Z + .96)
                      : Point(35.8 + Edge, -75.5 - U * 117.2, Z + .96),
                 657.f, 21.f, Brass);
        }
    }
    for (double X : {-3.29, 3.29})
        for (double Y : {-92.26, -173.21})
            Beam(Point(35.8 + X, Y, 4.3), Point(35.8 + .69 * X, Y, 15.9), 1860.f, 118.f, 11.f, 26.f, Brass);
}

void Light::District(Library* Beyond, const Placement& DistrictParts, int32 Id)
{
    Scene.Quality.SetDistrict(Id);
    Lamp(Point(-30.70, -10.04, 2.50), 392.f, 247.f, FLinearColor(.96f, .71f, .42f));
    if (Id != 2)
    {
        // Pendant heights follow the five meeting rooms and the cafe's
        // five opal globes. Confine their pools of light inside the joinery.
        const auto Apricot = FLinearColor(1.f, .569f, .242f);
        for (double X : {4.63, 9.19, 13.48})
            Lamp(Point(X, -7.60, 2.18), 262.f, 98.f, Apricot);
        for (double X : {-26.57, -21.205})
            Lamp(Point(X, 18.58, 2.20), 295.f, 111.f, Apricot);
        for (int I = 0; I < 5; ++I)
            Lamp(Point(18.64 + (I - 2) * 2.144, 17.844, 2.241 + (I % 2) * .124), 215.f, 66.f, Apricot);
        // Concealed wall washers, set back from the spines and lettering.
        for (double X : {-6.1, -3.1, 0., 3.1, 6.1})
            Beam(Point(X, 19.02, 4.12), Point(X, 20.30, 2.55), 455, 134, 24, 55, Apricot, nullptr, X == 0.);
        for (double X : {15.2, 18.64, 22.08})
            Beam(Point(X, 19.31, 3.69), Point(X, 20.58, 2.12), 347, 99, 22, 57, Apricot, nullptr, X == 18.64);
        // Low grazing light at the roots brings out the fissures in the bark.
        for (const V& At : {Point(-16.24, .59, 0.), Point(-14.27, 4.23, 0.), Point(-10.23, 1.52, 0.)})
            Beam(At + V(-83., 112., 72.), At + V(-24., 41., 347.), 721, 197, 15, 41, Apricot);
    }
    FloorCount = Lamps.Num();
    if (!Beyond)
        return;
    const auto Gold = FLinearColor(1.f, .543f, .226f);
    const auto Ice = FLinearColor(.71f, .846f, 1.f);
    if (Id == 1)
    {
        for (int I = 0; I < 32; ++I)
        {
            auto* P = Beyond->Marks.Find(FString::Printf(TEXT("PathLight_%03d"), I));
            if (!P)
                break;
            auto* Mast = AddSource<USpotLightComponent>(Scene);
            Mast->SetRelativeTransform(P->Location);
            Mast->SetCastShadows(Scene.Quality.Detailed && (I == 2 || I == 3));
            Mast->SetLightColor(I % 3 ? Ice : FLinearColor(1.f, .92f, .77f));
            Mast->SetIntensityUnits(ELightUnits::Candelas);
            Mast->SetIntensity(0.f);
            Mast->SetAttenuationRadius(3840.f);
            Mast->SetInnerConeAngle(28.f);
            Mast->SetOuterConeAngle(62.f);
            Mast->SetSourceRadius(42.f);
            Mast->SetSoftSourceRadius(58.f);
            Mast->SetVolumetricScatteringIntensity(.27f);
            Mast->RegisterComponent();
            Lamps.Add(Mast);
            Watts.Add(I == 2 || I == 3 ? 890.f : 1460.f);
        }
        // Downlights mounted behind the pit canopy and spectator fascia.
        for (double X : {-9.716, 6.117})
            Beam(Point(X, 60.27, 2.25), Point(X, 53.58, -.37), 1660, 157, 31, 66, FLinearColor(1.f, .893f, .76f));
        for (double S : {-1., 1.})
            Beam(Point(S * 78.02, 25.35, 9.05), Point(S * 63.4, 24., -.37), 2570, 415, 36, 64, Ice);
        if (auto* B = Beyond->Marks.Find(TEXT("Beacon")))
            Lamp(B->Location.GetLocation(), 1000, 330, Gold);
    }
    else if (Id == 2)
    {
        for (int I = 0; I < 32; ++I)
        {
            auto* P = Beyond->Marks.Find(FString::Printf(TEXT("QuayLamp_%03d"), I));
            if (!P)
                break;
            const float Radius = I < 8 ? 1060.f : I < 12 ? 650.f : I < 18 ? 505.f : 870.f;
            Lamp(P->Location.GetLocation(), Radius, Radius * Radius * .000097f, Gold);
        }
        for (double X : {-28., 0., 28.})
            Lamp(Point(X, 19., 6.9), 982, 89, Gold);
        // The running rail is at +10.25 m. Use its actual cable support
        // spacing so that each coach passes through a series of pools.
        for (int I = -7; I <= 8; ++I)
        {
            const double Y = -12. + 24. * I;
            Beam(Point(43.15, Y, 15.36), Point(41.45, Y, 11.6), 1790, 149, 35, 67,
                 I % 3 == 0 ? Ice : FLinearColor(1.f, .826f, .626f));
        }
        for (int I = -11; I <= 12; ++I)
        {
            const double Y = 12. * I - 6.;
            if (Y > 30. && Y < 126.)
                continue;
            Beam(Point(44.24, Y, 7.48), Point(43.58, Y, 3.54), 875, 49, 25, 72, Gold, nullptr, I == 0);
        }
        for (int I = 0; I < Beyond->Nodes.Num(); ++I)
            if (Beyond->Nodes[I].Name == TEXT("HarborExpress") && DistrictParts.Pivots.IsValidIndex(I) &&
                DistrictParts.Pivots[I])
                Beam(Point(0., -.18, 1.44), Point(0., -13., .01), 2200, 420, 9, 24, FLinearColor(1.f, .91f, .74f),
                     DistrictParts.Pivots[I]);
    }
    else if (Id == 3)
    {
        // The two local cabin lamps travel with their suspended cars.
        for (int I = 0; I < Beyond->Nodes.Num(); ++I)
        {
            const FName IdTag = Beyond->Nodes[I].Name;
            if ((IdTag == TEXT("tram_a") || IdTag == TEXT("tram_b")) && DistrictParts.Pivots.IsValidIndex(I) &&
                DistrictParts.Pivots[I])
            {
                auto* Car = DistrictParts.Pivots[I];
                Lamp(Point(0., 0., 2.02), 322, 10.6f, FLinearColor(1.f, .694f, .419f), Car);
                Lamp(Point(0., -1.10, 1.94), 245, 3.25, FLinearColor(1.f, .766f, .51f), Car);
            }
        }
        for (int I : {0, 29, 63, 106, 128})
        {
            const auto* A = Beyond->Marks.Find(FString::Printf(TEXT("TramA_%03d"), I));
            const auto* B = Beyond->Marks.Find(FString::Printf(TEXT("TramB_%03d"), I));
            if (!A || !B)
                continue;
            const V Center = (A->Location.GetLocation() + B->Location.GetLocation()) * .5;
            const bool Station = I == 0 || I == 128;
            Lamp(Center + V(0., 0., Station ? 580. : 660.), Station ? 1470.f : 2300.f, Station ? 235.f : 350.f,
                 Station ? Gold : Ice);
        }
        Lamp(Point(27., 28., 4.7), 1500, 220, Gold);
    }
    else
    {
        ValleyNight(*Beyond, DistrictParts);
        // Cool grazing light from the back of each court separates the
        // tree silhouettes from the amber reading room after sunset.
        const auto Moon = FLinearColor(.108f, .57f, 1.f);
        for (double X : {-16., -12., 11., 15.})
            Beam(Point(X, 4.65, .71), Point(X, 2.3, 5.2), 1040, 112, 16, 43, Moon);
        for (double X : {-3.245, 3.245})
            Beam(Point(X, -30.48, .22), Point(X * .58, -30.48, -.6), 520, 20, 32, 71, Moon);
        for (double X : {-34., -22., -10., 10., 22., 34.})
            Lamp(Point(X, -25., 1.4), 505, 10, Gold);
        // Pick up the lanterns in the two bronze footbridge rails and
        // grazing strips at the gate. Keep the centre of the water dark.
        for (double X : {-3.245, 3.245})
        {
            for (double Y : {-28.11, -30.48, -33.15})
                Lamp(Point(X, Y, .224), 326.f, 3.6f, Gold);
            Beam(Point(X, -23.2, 1.92), Point(X * .58, -24.44, -.384), 670, 36., 36., 66., Gold);
        }
        Beam(Point(0., -13.27, 4.77), Point(0., -12.02, .471), 920., 75., 34., 64., Gold);
        for (double X : {-17.6, -8.67, 7.27, 14.8, 24.7})
            Beam(Point(X, -22.83, 2.101), Point(X, -19.98, .33), 681., 27., 35., 63., Gold);
        for (double X : {-33., 32.})
            for (double Y : {-21., -9., 5., 16., 24.})
                Lamp(Point(X, Y, 7.4), 1430, 167, Gold);
        for (double X : {-12.1, -8.1, -4.8})
            Lamp(Point(X, 2.4, 1.1), 805, 16, Gold);
    }
    PriorMap = -1;
}
void Light::SetFerryLights(int Mode)
{
    if (Mode != FerryMode)
    {
        FerryMode = Mode;
        PriorTime = -900.;
    }
}
void Light::Update(double Seconds, double Time, int32 Map, double Range)
{
    auto* Surface = Scene.Finish(TEXT("Finish"));
    Scene.Wind(Seconds, Map == 1 ? 1.5f : .82f);
    Surface->SetScalarParameterValue(TEXT("Seconds"), FMath::Fmod(Seconds, 21600.));
    // The overview looks through 200 m of air. Preserve contrast there
    // without losing the shafts between the trees at eye level.
    const float Aerial = FMath::SmoothStep(1900., 17200., Range);
    Fog->SetVolumetricFogExtinctionScale(FMath::Lerp(.93f, .15f, Aerial));
    double Target = Range > 10800  ? FMath::Max(23000., FMath::CeilToDouble((Range + 6900.) / 3000.) * 3000.)
                    : Range > 5000 ? 17800.
                    : Range > 1600 ? 11100.
                                   : 6800.;
    if (ShadowRange != Target)
    {
        Sun->SetDynamicShadowDistanceMovableLight(Target);
        // A distant orbit sees almost the entire hall inside the same
        // depth range. Keep the finer near splits when looking down an
        // aisle or at a desk. Use the same distance bands for reflections.
        Sun->SetDynamicShadowCascades(Range > 10800. ? 2 : Range > 1600. ? 3 : 4);
        Lens->PostProcessSettings.ScreenSpaceReflectionQuality = Range > 10800.           ? 55.f
                                                                 : Scene.Quality.Detailed ? 90.f
                                                                                          : 67.f;
        // Spend the fog depth slices on the sunlit aisles at walking height.
        Fog->SetVolumetricFogDistance(Range > 10800. ? 28000.f : 12600.f);
        Sun->SetCascadeDistributionExponent(Range > 10800 ? .64f : 1.75f);
        ShadowRange = Target;
    }
    const double Change = FMath::Abs(Time - PriorTime);
    if (Scene.Quality.Lumen)
    {
        // A time jump can leave daylight in a dark room for several seconds.
        // Retire that history faster, including when scene time is paused.
        if (Map != PriorMap || (Change > .25 && Change < 23.75))
            RelightFrames = 90;
        if (RelightFrames > 0)
        {
            const float Speed = 1.f + 3.f * FMath::SmoothStep(0.f, 40.f, float(--RelightFrames));
            Lens->PostProcessSettings.LumenSceneLightingUpdateSpeed = Speed;
            Lens->PostProcessSettings.LumenFinalGatherLightingUpdateSpeed = Speed;
        }
    }
    if (Change < .00024 && Map == PriorMap)
        return;
    PriorTime = Time;
    PriorMap = Map;
    double Cycle = (Time - 6.) * UE_DOUBLE_PI / 12.;
    double Alt = FMath::Sin(Cycle);
    Day = FMath::SmoothStep(-.18, .19, Alt);
    const double Edge = 1. - FMath::SmoothStep(.05, .69, FMath::Max(Alt, 0.));
    const bool Wet = Map == 1;
    const bool Dunes = Map == 3;
    const double Elevation = FMath::Max(6., Alt * 60.);
    // At midnight the lamp represents a low moon. Interpolate through
    // twilight so shadows cannot jump to a new elevation or azimuth.
    const double Solar = FMath::SmoothStep(-.51, .01, Alt);
    const double Heading = 147. + FMath::Fmod(Time + 7.5, 24.) * 15.;
    Sun->SetRelativeRotation(R(-FMath::Lerp(32., Elevation, Solar), Heading, 0.));
    auto DayTone = FMath::Lerp(FLinearColor(1.f, .91f, .74f), FLinearColor(1.f, .50f, .19f), float(Edge));
    if (Wet)
        DayTone = FMath::Lerp(DayTone, FLinearColor(.75f, .86f, 1.f), .63f);
    const auto Color = FMath::Lerp(FLinearColor(.43f, .58f, 1.f), DayTone, float(Day));
    Sun->SetLightColor(Color, false);
    Sun->SetVolumetricScatteringIntensity(FMath::Lerp(1.65, Wet ? 2.4 : 4.75 + Edge * 2.8, Day));
    Sun->SetIntensity(FMath::Lerp(Dunes      ? .825
                                  : Map == 2 ? .727
                                  : Map == 0 ? .676
                                             : .54,
                                  (Wet     ? 5.24
                                   : Dunes ? 8.52
                                           : 11.6) *
                                      (1. - .19 * Edge),
                                  Day));
    Sky->SetLowerHemisphereColor(
        FMath::Lerp(FLinearColor(.054f, .062f, .138f), FLinearColor(.344f, .322f, .281f), float(Day)));
    const double Bounce = Scene.Quality.Lumen ? .52 : 1.;
    Ground->SetIntensity(Bounce * (.117 + (Map == 0 ? .23 : .39) * Day));
    Fill->SetIntensity(Bounce * (.211 + (Map == 0 ? .27 : .365) * Day));
    Fill->SetLightColor(FMath::Lerp(FLinearColor(.45f, .68f, .98f), FLinearColor(.49f, .74f, 1.f), float(Day)),
                        false);
    Ground->SetLightColor(FMath::Lerp(FLinearColor(.49f, .65f, 1.f), FLinearColor(1.f, .79f, .54f), float(Day)),
                          false);
    const auto Sunlight =
        FMath::Lerp(FLinearColor(.72f, .953f, 1.34f), FLinearColor(1.17f, .98f, .817f), float(Edge));
    Air->SetSkyLuminanceFactor(Sunlight * FMath::Lerp(1.48f, Wet ? 3.11f : 3.93f, float(Day)));
    Air->SetRayleighScatteringScale(Wet ? .044f : .038f);
    Sky->SetIntensity(FMath::Lerp(1.31, Wet ? 1.21 : Map == 0 ? .77 : .93, Day));
    Sky->SetLightColor(FMath::Lerp(FLinearColor(.54f, .92f, 1.f), FLinearColor(.48f, .78f, 1.f), float(Day)));
    Fog->SetFogDensity(Wet ? .021f : Dunes ? .012f : Map == 0 ? .024f : .015f);
    // Keep the morning mist low enough to leave the upper canopy clear.
    const double Dawn = FMath::SmoothStep(4.5, 6.4, Time) * (1. - FMath::SmoothStep(6.6, 9.5, Time));
    Fog->SetSecondFogDensity((Wet ? .011 : 0.) + (Dunes ? .006 : Map == 0 ? .038 : .024) * Dawn);
    Fog->SetStartDistance(FMath::Lerp(1810., 660., Dawn));
    Fog->SetFogInscatteringColor(
        FMath::Lerp(FLinearColor(.015f, .024f, .075f), FLinearColor(.57f, .54f, .52f), float(Day)));
    Lens->PostProcessSettings.AutoExposureBias = FMath::Lerp(.33, Wet ? -.35 : -.51, Day);
    for (int I = 0; I < Lamps.Num(); ++I)
    {
        const double Level = I < FloorCount ? FMath::Lerp((I < 8 ? .128 : .107), (I < 8 ? .113 : .061), Day)
                                            : 1. - FMath::SmoothStep(.1, .99, Day);
        const bool Override = I >= FerryStart && I < FerryEnd && FerryMode >= 0;
        Lamps[I]->SetIntensity(Watts[I] * (Override ? FerryMode : Level));
    }
    Surface->SetScalarParameterValue(TEXT("Light"), .87 + .71 * Day);
    Surface->SetScalarParameterValue(TEXT("Wet"), Wet ? 1. : .05);
    Surface->SetScalarParameterValue(TEXT("Windows"), Map == 2 ? 1. + 10. * (1. - Day) : 1.);
    Surface->SetScalarParameterValue(TEXT("Valley"), Map == 0 ? 1. - Day : 0.);
    Scene.Finish(TEXT("Display"))->SetScalarParameterValue(TEXT("Brightness"), .91 + .79 * Day);
}
} // namespace Canopy
