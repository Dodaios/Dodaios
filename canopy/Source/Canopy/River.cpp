#include "River.h"
#include "Film.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Engine/Texture2D.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Math/Float16Color.h"
#include "RHI.h"

namespace Canopy
{
using Estuary::Wake;

River::River(Fabric& Scene, Library& District, const Placement& Parts) : Material(Scene.Finish(TEXT("River")))
{
    Channel.Read(&District, TEXT("Inlet_"), true);
    Surface.Survey = District.Soundings.Get();
    for (int I = 0; I < District.Nodes.Num(); ++I)
    {
        const auto& Bone = District.Nodes[I];
        if (Bone.Name == TEXT("HelmWheel"))
        {
            Wheel = Parts.Pivots[I];
            WheelRest = Bone.Rest;
        }
        else if (Bone.Name == TEXT("HelmThrottle"))
            Lever = Parts.Pivots[I];
        else if (Bone.Name == TEXT("GroveFerry"))
            Instruments = MountInstruments(Scene, Parts.Pivots[I]);
    }
    double Nearest = TNumericLimits<double>::Max();
    for (int I = 0; I < Channel.Knots.Num(); ++I)
    {
        const double Gap = V::DistSquared2D(Channel.Knots[I], Point(-37.5, -116.43, 0.));
        if (Gap < Nearest)
        {
            Nearest = Gap;
            Berth = .01 * Channel.Arc[I];
        }
    }
    const TCHAR* Keys[] = {TEXT("SwellA"), TEXT("SwellB"), TEXT("SwellC"), TEXT("SwellD")};
    for (int I = 0; I < UE_ARRAY_COUNT(Keys); ++I)
    {
        const auto& W = Estuary::Sea[I];
        Material->SetVectorParameterValue(Keys[I], FLinearColor(W.X, W.Y, W.Amplitude));
    }
    Field = UTexture2D::CreateTransient(Wake::Size, Wake::Size, PF_FloatRGBA);
    Field->SRGB = false;
    Field->Filter = TF_Bilinear;
    Field->AddressX = Field->AddressY = TA_Clamp;
    Field->NeverStream = true;
    Field->UpdateResource();
    Material->SetTextureParameterValue(TEXT("Field"), Field);
    if (District.Spray)
    {
        Beads = Scene.Movers(District.Spray);
        Beads->SetCastShadow(false);
        Spray.SetNum(160);
        Current.SetNum(Spray.Num());
        Previous.SetNum(Spray.Num());
    }
}

Estuary::Hull River::Position(T& Pose) const
{
    const auto& Trip = Pilot.Trip;
    const double S = Trip.Meters * 100.;
    const V Along = (Channel.At(S + 245.) - Channel.At(S - 245.)).GetSafeNormal2D();
    const V Side = V::CrossProduct(V::UpVector, Along);
    const V At = Channel.At(S) + Side * (Pilot.Offset * 100.);
    const V Forward = Along * FMath::Cos(Pilot.Angle) + Side * FMath::Sin(Pilot.Angle);
    Pose = T(FRotationMatrix::MakeFromYZ(Forward, V::UpVector).ToQuat(), At);
    return {At.X * .01, At.Y * .01, Forward.X, Forward.Y, Trip.Speed};
}

void River::Advance(double Seconds, USceneComponent* Boat, Film& Camera)
{
    if (Channel.Length <= 0.)
        return;
    T Pose;
    const int64 Target = FMath::FloorToInt64(Seconds / Wake::Dt);
    if (Tick < Target)
    {
        // Scene time already excludes pauses and clamps long render stalls.
        while (Tick < Target)
        {
            const double Time = ++Tick * Wake::Dt;
            const bool Driving = Camera.Scene == TEXT("ferry") && Camera.Piloting;
            const bool Fresh = Driving && Camera.Powered && FPlatformTime::Seconds() - Camera.InputTime < .35;
            Pilot.Step(Time, Wake::Dt, Channel.Length * .01, Berth, Driving, Fresh ? Camera.Rudder : 0.,
                       Fresh ? Camera.Throttle : 0., Fresh && Camera.Lever);
            const auto Hull = Position(Pose);
            Surface.Step(Hull, Time);
            if (Beads)
                Emit(Hull, Pose, Time);
        }
        Upload();
        if (Beads)
            Scatter(Seconds);
    }
    Position(Pose);
    Pose.AddToTranslation(V(0., 0., 100. * Surface.Heave.Value));
    Pose.SetRotation(Pose.GetRotation() * FQuat(V::RightVector, Surface.Roll.Value) *
                     FQuat(V::ForwardVector, Surface.Pitch.Value));
    Boat->SetRelativeTransform(Pose);
    Material->SetScalarParameterValue(TEXT("Seconds"), Seconds);
    BoatPose = Pose;
    if (Wheel)
        Wheel->SetRelativeRotation(WheelRest.GetRotation() * FQuat(V::RightVector, -Pilot.Wheel * 1.98));
    if (Lever)
        Lever->SetRelativeRotation(FQuat(V::ForwardVector, -Pilot.Handle * .51));
    if (Camera.Scene == TEXT("ferry"))
    {
        Camera.Ferry(Pose);
        Paint(Camera, Seconds);
    }
}

void River::Emit(const Estuary::Hull& Hull, const T& Pose, double Time)
{
    FRandomStream Random{int32(Tick)};
    for (int I = 0; I < 8; ++I)
    {
        const double Side = I % 2 ? 1. : -1.;
        const double Speed = Hull.Speed / 2.7;
        const bool Bow = I < 6;
        auto& Particle = Spray[(Tick * 8 + I) % Spray.Num()];
        V At = Pose.TransformPosition(V(Side * (Bow ? 142. : 108.), Bow ? 285. : -351., 0.));
        At.Z += 100. * Estuary::Swell(At.X * .01, At.Y * .01, Time);
        Particle.Origin = At;
        Particle.Velocity =
            Pose.TransformVector(V(Side * Random.FRandRange(84.f, 196.f),
                                   Bow ? Random.FRandRange(20.f, 155.f) : -80.f, Random.FRandRange(104.f, 233.f))) *
            Speed;
        Particle.Born = Speed > .25 ? Time : -1.;
    }
}

void River::Scatter(double Time)
{
    // Ballistic spray uses world positions at emission, even during a tight turn.
    for (int I = 0; I < Spray.Num(); ++I)
    {
        const auto& P = Spray[I];
        if (P.Born < 0.)
        {
            Current[I] = T(FQuat::Identity, Spray[0].Origin, V::ZeroVector);
            Previous[I] = Current[I];
            continue;
        }
        const double Age = Time - P.Born;
        V At = P.Origin + P.Velocity * Age - V(0., 0., 490.5 * Age * Age);
        const double Lift = At.Z - P.Origin.Z;
        const double Radius = FMath::SmoothStep(0., 3., Lift);
        const V Direction = P.Velocity - V(0., 0., 981. * Age);
        Current[I] = T(FRotationMatrix::MakeFromZ(Direction).ToQuat(), At, V(1., 1., 1.59) * Radius);
        if (Age < Wake::Dt || Radius == 0.)
            Previous[I] = Current[I];
    }
    if (!Beads->GetInstanceCount())
        Beads->AddInstances(Current, false, false, false);
    else
        Beads->BatchUpdateInstancesTransforms(0, Current, Previous, false, false, false);
    Swap(Current, Previous);
}

void River::Upload()
{
    constexpr int N = Wake::Size;
    const auto& Cells = Surface.Water;
    auto* Pixels = new FFloat16Color[N * N];
    for (int I = 0; I < N * N; ++I)
    {
        const bool Edge = I < N || I >= N * (N - 1) || I % N == 0 || I % N == N - 1;
        const double Scale = .5 / Wake::Cell;
        Pixels[I] =
            FFloat16Color(Edge ? FLinearColor::Transparent
                               : FLinearColor(Cells[I].Height, (Cells[I + 1].Height - Cells[I - 1].Height) * Scale,
                                              (Cells[I + N].Height - Cells[I - N].Height) * Scale, Cells[I].Air));
    }
    static const FUpdateTextureRegion2D Region(0, 0, 0, 0, N, N);
    Field->UpdateTextureRegions(0, 1, &Region, N * sizeof(FFloat16Color), sizeof(FFloat16Color),
                                reinterpret_cast<uint8*>(Pixels), [](uint8* Bytes, const FUpdateTextureRegion2D*)
                                { delete[] reinterpret_cast<FFloat16Color*>(Bytes); });
    Material->SetVectorParameterValue(TEXT("Grid"),
                                      FLinearColor((Surface.Left - .5) * Wake::Cell,
                                                   (Surface.Bottom - .5) * Wake::Cell, float(1. / (N * Wake::Cell))));
}
} // namespace Canopy
