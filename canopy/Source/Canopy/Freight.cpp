#include "Freight.h"
#include "Film.h"
#include "Sight.h"
#include "Components/BoxComponent.h"
#include "Components/StaticMeshComponent.h"
#include "ProceduralMeshComponent.h"

namespace Canopy
{
namespace
{
const V HalfSize(24., 20., 19.);

void Contact(UPrimitiveComponent* Component, ECollisionChannel Type)
{
    Component->SetCanEverAffectNavigation(false);
    Component->SetGenerateOverlapEvents(false);
    Component->SetCollisionObjectType(Type);
    Component->SetCollisionResponseToAllChannels(ECR_Ignore);
    Component->SetCollisionResponseToChannel(ECC_PhysicsBody, ECR_Block);
    Component->SetCollisionEnabled(ECollisionEnabled::QueryAndPhysics);
}
} // namespace

Freight::Freight(AActor* Owner, const Library& Stations, const Film& Camera) : Host(Owner)
{
    const V Forward = Camera.Map == 2 ? V::ForwardVector : V::RightVector;
    const V Side = V::CrossProduct(V::UpVector, Forward);
    TArray<V> Scratch;
    for (int Sign : {-1, 1})
    {
        auto* Mesh = Stations.Neighbors.FindRef(Sign < 0 ? TEXT("Carton") : TEXT("Case"));
        if (!Mesh)
            continue;
        for (double Ahead : {145., 95., 210., -110.})
        {
            V Start = Camera.Spawn + Forward * Ahead + Side * (Sign * 96.);
            float Distance = 1.f;
            for (const auto& Wall : Camera.Surfaces())
                Distance = Wall->Free(Start + V(0., 0., 40.), Start - V(0., 0., 70.), Distance, true);
            if (Distance >= 1.f)
                continue;
            Start.Z += 40. - Distance * 110.;
            const FBox Drop(Start - V(26., 22., -2.), Start + V(26., 22., 90.));
            if (Camera.Surfaces().ContainsByPredicate([&](const auto& Wall)
                                                      { return Wall->Blocks(Drop, Scratch); }) ||
                Camera.Pilot.Bodies.ContainsByPredicate([&](const FBox& B) { return B.Intersect(Drop); }))
                continue;
            auto& Item = Loads.AddDefaulted_GetRef();
            Item.Home = Start + V(0., 0., 68.);
            auto* Box = Item.Body = NewObject<UBoxComponent>(Host);
            Box->InitBoxExtent(HalfSize);
            Box->SetWorldLocation(Item.Home);
            Contact(Box, ECC_PhysicsBody);
            Box->SetCollisionResponseToChannel(ECC_WorldStatic, ECR_Block);
            Box->SetCollisionResponseToChannel(ECC_WorldDynamic, ECR_Block);
            Box->SetUseCCD(true);
            Box->RegisterComponent();
            Box->SetMassOverrideInKg(NAME_None, Sign < 0 ? 4.f : 24.f);
            Box->SetLinearDamping(.65f);
            Box->SetAngularDamping(1.5f);
            auto* Skin = NewObject<UStaticMeshComponent>(Host);
            Skin->SetMobility(EComponentMobility::Movable);
            Skin->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            Skin->SetCanEverAffectNavigation(false);
            Skin->SetStaticMesh(Mesh);
            Skin->SetupAttachment(Box);
            Skin->RegisterComponent();
            break;
        }
    }
    if (Loads.IsEmpty())
        return;
    Floor = NewObject<UProceduralMeshComponent>(Host);
    Floor->SetVisibility(false);
    Floor->bUseComplexAsSimpleCollision = true;
    Contact(Floor, ECC_WorldStatic);
    Floor->RegisterComponent();
    Surface(Camera);
    for (auto& Item : Loads)
        Item.Body->SetSimulatePhysics(true);
}

void Freight::Surface(const Film& Camera)
{
    // Cook only the bins around loose cargo. A face may span several bins
    // and both loads may share one patch, so emit each face only once.
    TArray<V> Points;
    TArray<int32> Indices;
    for (const auto& Wall : Camera.Surfaces())
    {
        TSet<int32> Used;
        for (auto& Item : Loads)
        {
            Item.Anchor = Item.Body->GetComponentLocation();
            const int X = Sight::Cell(Item.Anchor.X), Y = Sight::Cell(Item.Anchor.Y);
            for (int I = FMath::Max(-Sight::Bound, X - 3); I <= FMath::Min(Sight::Bound - 1, X + 3); ++I)
                for (int K = FMath::Max(-Sight::Bound, Y - 3); K <= FMath::Min(Sight::Bound - 1, Y + 3); ++K)
                    if (const auto* Bin = Wall->Bins.Find(Sight::Key(I, K)))
                        for (const int32 Index : *Bin)
                        {
                            bool Seen;
                            Used.Add(Index, &Seen);
                            if (Seen)
                                continue;
                            const auto& Face = Wall->Geometry[Index];
                            if (Face.Water)
                                continue;
                            Indices.Add(Points.Add(V(Face.Origin)));
                            Indices.Add(Points.Add(V(Face.Origin + Face.One)));
                            Indices.Add(Points.Add(V(Face.Origin + Face.Two)));
                        }
        }
    }
    Floor->CreateMeshSection(0, Points, Indices, {}, {}, TArray<FColor>(), {}, true);
}

void Freight::Follow(int Index, const FBox& Bounds)
{
    if (!Bounds.IsValid ||
        !Loads.ContainsByPredicate(
            [&](const Load& Item)
            { return Bounds.ComputeSquaredDistanceToPoint(Item.Body->GetComponentLocation()) < 400. * 400.; }))
    {
        if (Movers.IsValidIndex(Index) && Movers[Index] &&
            Movers[Index]->GetCollisionEnabled() != ECollisionEnabled::NoCollision)
            Movers[Index]->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        return;
    }
    if (!Movers.IsValidIndex(Index))
        Movers.SetNumZeroed(Index + 1);
    auto*& Body = Movers[Index];
    const V Extent = Bounds.GetExtent().ComponentMax(V(1.));
    if (!Body)
    {
        Body = NewObject<UBoxComponent>(Host);
        Body->InitBoxExtent(Extent);
        Body->SetWorldLocation(Bounds.GetCenter());
        Contact(Body, ECC_WorldDynamic);
        Body->RegisterComponent();
        return;
    }
    if (!Body->GetUnscaledBoxExtent().Equals(Extent, .5))
        Body->SetBoxExtent(Extent, false);
    if (Body->GetCollisionEnabled() == ECollisionEnabled::NoCollision)
    {
        Body->SetWorldLocation(Bounds.GetCenter(), false, nullptr, ETeleportType::TeleportPhysics);
        Body->SetCollisionEnabled(ECollisionEnabled::QueryAndPhysics);
    }
    else
        Body->SetWorldLocation(Bounds.GetCenter());
}

void Freight::Update(const Film& Camera, bool Paused)
{
    if (Loads.IsEmpty())
        return;
    bool Rebuild = false;
    for (auto& Item : Loads)
    {
        auto* Body = Item.Body;
        const V Position = Body->GetComponentLocation();
        if (Paused != Frozen)
        {
            if (Paused)
            {
                Item.Linear = Body->GetPhysicsLinearVelocity();
                Item.Angular = Body->GetPhysicsAngularVelocityInRadians();
            }
            Body->SetSimulatePhysics(!Paused);
            if (!Paused)
            {
                Body->SetPhysicsLinearVelocity(Item.Linear);
                Body->SetPhysicsAngularVelocityInRadians(Item.Angular);
            }
        }
        if (Position.Z < -300. || Position.Size2D() > 7000.)
        {
            Body->SetWorldLocationAndRotation(Item.Home, FQuat::Identity, false, nullptr,
                                              ETeleportType::ResetPhysics);
            Rebuild = true;
        }
        Rebuild |= (Position - Item.Anchor).SizeSquared2D() > 240. * 240.;
    }
    Frozen = Paused;
    if (Rebuild)
        Surface(Camera);
    int I = 0;
    Follow(I++, Camera.Scene == TEXT("player")
                    ? Film::Player::Robot(Camera.Pilot.Feet + V(0., 0., Camera.Pilot.Height))
                    : FBox(ForceInit));
    Follow(I++, Camera.ShuttleBounds.IsValid ? Camera.ShuttleBounds.ExpandBy(V(-30., -30., 0.)) : FBox(ForceInit));
    for (const auto& Bounds : Camera.Pilot.Bodies)
        Follow(I++, Bounds);
    while (I < Movers.Num())
        Follow(I++, FBox(ForceInit));
}

bool Freight::Push(const FBox& Sweep, V Step, double Speed)
{
    for (auto& Item : Loads)
    {
        auto* Body = Item.Body;
        const auto Box = Body->Bounds.GetBox();
        if (!Box.Intersect(Sweep))
            continue;
        const V Direction = Step.GetSafeNormal();
        if (V::DotProduct(Direction, Box.GetCenter() - Sweep.GetCenter()) <= 0.)
            continue;
        if (!Frozen)
        {
            const double Target = Speed * .82;
            const double Shortfall = Target - V::DotProduct(Direction, Body->GetPhysicsLinearVelocity());
            if (Shortfall > 0.)
                Body->AddImpulseAtLocation(Direction * FMath::Min(Shortfall * Body->GetMass(), Step.Size() * 52.),
                                           Box.GetClosestPointTo(Sweep.GetCenter()));
        }
        return true;
    }
    return false;
}
} // namespace Canopy
