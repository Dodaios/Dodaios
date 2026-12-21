#include "Neighbors.h"
#include "Relay.h"
#include "Film.h"
#include "Components/InstancedStaticMeshComponent.h"

namespace Canopy
{
Neighbors::Neighbors(Fabric& Scene, Library& District)
{
    if (District.Neighbors.IsEmpty())
        return;
    Inner.Read(&District, TEXT("Civic_"), true);
    Outer.Read(&District, TEXT("Shore_"), true);
    if (Inner.Length < 2400. || Outer.Length < 1400.)
        return;
    auto Bind = [&](Batch& Group, const FString& Key)
    {
        UStaticMesh* Geometry = District.Neighbors.FindRef(Key);
        if (!Geometry)
            return false;
        Group.Mesh = Scene.Movers(Geometry);
        return true;
    };
    for (int I = 0; I < 3; ++I)
        if (!Bind(Bodies[I], FString::Printf(TEXT("Body%d"), I)) ||
            !Bind(Heads[I], FString::Printf(TEXT("Head%d"), I)))
            return;
    Ready = Bind(Thigh, TEXT("Thigh")) && Bind(Shin, TEXT("Shin")) && Bind(Boot, TEXT("Boot")) &&
            Bind(Arm, TEXT("Arm")) && Bind(Forearm, TEXT("Forearm")) && Bind(Parcel, TEXT("Parcel"));
}

void Neighbors::Batch::Submit()
{
    if (Previous.IsEmpty())
        Mesh->AddInstances(Poses, false, false, false);
    else
        Mesh->BatchUpdateInstancesTransforms(0, Poses, Previous, false, false, false);
    Swap(Poses, Previous);
    Poses.Reset();
}

void Neighbors::Walk(const Route& Path, int Pairs, int Start, double Seconds, const Film& Camera)
{
    for (int I = 0; I < Pairs; ++I)
        for (int D : {1, -1})
        {
            const int Id = Start + 2 * I + (D < 0);
            const auto Trip = Neighborhood::Schedule(Seconds, Path.Length, Pairs, I, D);
            T Road = Path.Travel(Trip.Along, D * 55.);
            if (Camera.Scene == TEXT("player"))
            {
                // Step around a visitor in this lane without shifting the
                // paired relay clock or stopping unrelated couriers.
                const V Local = Road.InverseTransformPosition(Camera.Pilot.Feet);
                if (FMath::Abs(Local.Z) < 165. && FMath::Abs(Local.Y) < 180. && FMath::Abs(Local.X) < 85.)
                {
                    const double Gap = (Local.X < 0. ? 1. : -1.) * (85. - FMath::Abs(Local.X));
                    const double Weight = 1. - FMath::SmoothStep(85., 180., FMath::Abs(Local.Y));
                    Road.AddToTranslation(Road.GetUnitAxis(EAxis::X) * Gap * Weight);
                }
            }
            Feet.Add(Road.GetLocation());
            const FQuat Facing = Road.GetRotation() * FQuat(V::UpVector, (D < 0 ? UE_DOUBLE_PI : 0.));
            if (!Id)
                Follow = Road;
            const FQuat Pivot = Facing * FQuat(V::UpVector, Trip.Turn * UE_DOUBLE_PI * .5);
            const T Root(Pivot, Road.GetLocation());
            const int Style = D < 0 ? 1 : I % 2 == 0 ? 0 : 2;
            const double Glance = .21 * FMath::Sin(1.17 * Seconds + Id) * (1. - Trip.Turn);
            if (Trip.HasParcel)
            {
                const V Box(0., FMath::Lerp(32., 55., Trip.Offer), 101.);
                Parcel.Poses[Start / 2 + Trip.ParcelIndex] =
                    T(FQuat(V::UpVector, D < 0 ? UE_DOUBLE_PI : 0.), Box) * Root;
            }
            Pose(Root, Trip, Style, Glance, false);
        }
}

void Neighbors::Pose(const T& Root, const Neighborhood::Trip& Trip, int Style, double Glance, bool Jumping)
{
    const double Wave = FMath::Sin(Trip.Step * UE_DOUBLE_PI) * FMath::Min(1., Trip.Stride / 55.);
    const auto Left = Neighborhood::Plant(Trip, 0), Right = Neighborhood::Plant(Trip, 1);
    const double Reach = FMath::Max(FMath::Abs(Left.Ahead), FMath::Abs(Right.Ahead));
    const double Hip = 9. + FMath::Min(63.5 + Wave * Wave * 1.6, FMath::Sqrt(67.8 * 67.8 - Reach * Reach));
    const V Pelvis(1.7 * Wave, Trip.Offer * 3., Hip);
    const FQuat Twist(V::UpVector, -.084 * Wave * (1. - Trip.Carry));
    Bodies[Style].Poses.Add(T(Twist, Pelvis) * Root);
    const FQuat Look = FQuat(V::UpVector, Glance) * FQuat(V::ForwardVector, -.22 * Trip.Nod - .086 * Trip.Offer);
    Heads[Style].Poses.Add(T(Look, Pelvis + V(0., 0., 70.3)) * Root);
    const V Box(0., FMath::Lerp(32., 55., Trip.Offer), 101.);

    auto Link = [&](Batch& A, Batch& B, V From, V To, V Bend, double L1, double L2)
    {
        const V Axis = (To - From).GetSafeNormal();
        const double Length = FMath::Clamp((To - From).Size(), 1., L1 + L2 - .01);
        const double Port = (Length * Length + L1 * L1 - L2 * L2) / (2. * Length);
        const V Pole = (Bend - Axis * V::DotProduct(Axis, Bend)).GetSafeNormal();
        const V Joint = From + Axis * Port + Pole * FMath::Sqrt(FMath::Max(0., L1 * L1 - Port * Port));
        A.Poses.Add(T(FRotationMatrix::MakeFromZX(From - Joint, V::ForwardVector).ToQuat(), From) * Root);
        B.Poses.Add(T(FRotationMatrix::MakeFromZX(Joint - To, V::ForwardVector).ToQuat(), Joint) * Root);
    };
    for (int Side : {-1, 1})
    {
        const auto Foot = Side < 0 ? Left : Right;
        const V Ankle(Side * 11.1, Foot.Ahead,
                      9. + Foot.Lift * FMath::Min(1., Trip.Stride / 55.) + (Jumping ? 15. + Side * 6. : 0.));
        Boot.Poses.Add(T(Ankle) * Root);
        Link(Thigh, Shin, Pelvis + V(Side * 11.1, 0., 0.), Ankle, V::RightVector, 34., 34.);
        const V Shoulder = Pelvis + Twist.RotateVector(V(Side * 25.7, 0., 37.));
        const V Swing = Shoulder + V(Side * 4., 6. - Foot.Ahead * .71, Jumping ? -25. : -42.);
        const V Grip = Box + V(Side * 20., -9. * Trip.Offer, -1.);
        Link(Arm, Forearm, Shoulder, FMath::Lerp(Swing, Grip, Trip.Carry), V(Side * .55, -1., -.7), 24.3, 25.2);
    }
}

Neighbors::Neighbors(Fabric& Scene, const TMap<FString, UStaticMesh*>& Parts)
{
    auto Bind = [&](Batch& Group, const TCHAR* Key)
    {
        auto* Geometry = Parts.FindRef(Key);
        if (!Geometry)
            return false;
        Group.Mesh = Scene.Movers(Geometry);
        Group.Mesh->SetVisibility(false);
        return true;
    };
    Ready = Bind(Bodies[0], TEXT("Body")) && Bind(Heads[0], TEXT("Head")) && Bind(Thigh, TEXT("Thigh")) &&
            Bind(Shin, TEXT("Shin")) && Bind(Boot, TEXT("Boot")) && Bind(Arm, TEXT("Arm")) &&
            Bind(Forearm, TEXT("Forearm"));
}

void Neighbors::Play(const Film& Camera, double Delta)
{
    const bool Active = Camera.Scene == TEXT("player");
    if (!Ready || (!Active && !Visible))
        return;
    if (Visible != Active)
    {
        Visible = Active;
        for (auto* Part : {&Bodies[0], &Heads[0], &Thigh, &Shin, &Boot, &Arm, &Forearm})
            Part->Mesh->SetVisibility(Active);
    }
    if (!Active)
        return;
    const auto& Pilot = Camera.Pilot;
    Blend = FMath::FInterpTo(Blend, Pilot.Distance > .001 ? 1. : 0., Delta, 16.);
    Phase = FMath::Fmod(Phase + Pilot.Distance / 55., 2.);
    Neighborhood::Trip Trip{};
    Trip.Step = 2. + Phase;
    Trip.Count = 6;
    Trip.Stride = 55. * Blend;
    Pose(T(R(0., Pilot.Yaw - 90., 0.), Pilot.Feet + V(0., 0., Pilot.Height)), Trip, 0,
         FMath::Clamp(FMath::FindDeltaAngleDegrees(Pilot.Yaw, Camera.End.Yaw), -35., 35.) * .012, Pilot.Height > 0.);
    for (auto* Part : {&Bodies[0], &Heads[0], &Thigh, &Shin, &Boot, &Arm, &Forearm})
        Part->Submit();
}

void Neighbors::Update(double Seconds, Film& Camera)
{
    if (!Ready)
        return;
    if (Last != Seconds || !Settled)
    {
        Feet.Reset();
        Parcel.Poses.SetNum(19);
        Walk(Inner, 12, 0, Seconds, Camera);
        Walk(Outer, 7, 24, Seconds, Camera);
        for (auto& Body : Bodies)
            Body.Submit();
        for (auto& Head : Heads)
            Head.Submit();
        for (auto* Group : {&Thigh, &Shin, &Boot, &Arm, &Forearm, &Parcel})
            Group->Submit();
        Settled = Last == Seconds;
        Last = Seconds;
    }
    for (const V& Position : Feet)
        Camera.Pilot.Bodies.Add(Film::Player::Robot(Position));
    if (Camera.Scene == TEXT("neighbors"))
        Camera.Attach(Follow.GetLocation(), Follow.GetUnitAxis(EAxis::Y));
}
} // namespace Canopy
