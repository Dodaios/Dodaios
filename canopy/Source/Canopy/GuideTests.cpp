#include "Film.h"
#include "Sight.h"

#if WITH_EDITOR && WITH_DEV_AUTOMATION_TESTS
#include "Misc/AutomationTest.h"
#include "Freight.h"
#include "Components/BoxComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "GameFramework/WorldSettings.h"
#include "Tests/AutomationCommon.h"

namespace Canopy
{
IMPLEMENT_SIMPLE_AUTOMATION_TEST(FGuideCollision, "Canopy.Guide.Collision",
                                 EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FGuideCollision::RunTest(const FString& Parameters)
{
    using F = Sight::F;
    TArray<TSharedPtr<Sight>> Scene{MakeShared<Sight>()};
    auto Quad = [&](F A, F B, F C, F D, bool Glass = false)
    {
        Scene[0]->Add(A, B, C, Glass);
        Scene[0]->Add(A, C, D, Glass);
    };
    auto Deck = [&](float Start, float End, float Z)
    { Quad(F(Start, -500, Z), F(Start, 500, Z), F(End, 500, Z), F(End, -500, Z)); };
    auto Run = [&](V Input, bool Jump = false)
    {
        Film::Player Guide;
        Guide.Input = Input;
        Guide.Remaining = 1.;
        Guide.SpeedZ = Jump ? 345. : 0.;
        for (int I = 0; I < 10; ++I)
            Guide.Advance(.1, 0., Scene, FBox(ForceInit));
        return Guide.Feet;
    };
    const V Sprint(354., 0., 0.);
    Deck(-100, 100, 0);
    TestTrue(TEXT("No overhang at an unsupported edge"), Run(Sprint).X < 93.);
    Deck(110.f, 160, 0);
    Deck(160.4f, 200, 0);
    Deck(200, 500, 18);
    TestTrue(TEXT("Cross the entrance gap and a plank joint, then climb a stair"),
             Run(Sprint).Equals(V(354., 0., 18.), .01));

    Quad(F(120, -500, 10), F(120, 500, 10), F(120, 500, 111), F(120, -500, 111), true);
    TestEqual(TEXT("Glazing stays transparent to camera rays"), Scene[0]->Free(V(0, 0, 80), V(150, 0, 80), 1.f), 1.f);
    const V Slide = Run(V(250., 250., 0.), true);
    TestTrue(TEXT("Glass stops a diagonal jumping sprint without blocking lateral movement"),
             Slide.X > 70. && Slide.X <= 87. && Slide.Y > 249.);

    Scene[0] = MakeShared<Sight>();
    Deck(-100, 500, 0);
    Quad(F(120, -500, 112), F(120, 500, 112), F(120, 500, 116), F(120, -500, 116));
    TestTrue(TEXT("Thin rail between the old probe heights"), Run(Sprint).X <= 87.);
    Scene[0] = MakeShared<Sight>();
    Deck(-100, 500, 0);
    Quad(F(120, -500, 0), F(120, 500, 0), F(120, 500, 300), F(120, -500, 300));
    TestTrue(TEXT("Solid wall stops a sprint"), Run(Sprint).X <= 87.);
    Deck(-100, 500, 195);
    Film::Player Guide;
    Guide.SpeedZ = 345.;
    Guide.Advance(.1, 0., Scene, FBox(ForceInit));
    TestTrue(TEXT("Jump respects head clearance"), Guide.Height + 179. < 195.);
    Scene[0] = MakeShared<Sight>();
    Deck(-100, 500, -19);
    Deck(-100, 96, 0);
    Deck(99, 500, 0);
    Film::Player Crossing;
    Crossing.Feet = V(90., 0., 0.);
    Crossing.Input = V(70., 0., 0.);
    Crossing.Remaining = .1;
    Crossing.Advance(.1, 0., Scene, FBox(ForceInit));
    TestTrue(TEXT("A plank seam never drops the guide onto the lower bed"),
             Crossing.Feet.Equals(V(97., 0., 0.), .01));

    Film::Player Visitor;
    Visitor.Bodies.Add(Film::Player::Robot(V(135., 0., 0.)));
    Visitor.Input = Sprint;
    Visitor.Remaining = .5;
    Visitor.Advance(.5, 0., Scene, FBox(ForceInit));
    TestTrue(TEXT("A moving robot blocks a sprint"), Visitor.Feet.X > 60. && Visitor.Feet.X < 75.);
    TestTrue(TEXT("Walker yields only on approach"), Visitor.Approaching(V(160., 0., 0.), V(120., 0., 0.)) &&
                                                         !Visitor.Approaching(V(100., 0., 0.), V(120., 0., 0.)));
    Visitor.Input = -Sprint;
    Visitor.Remaining = .1;
    Visitor.Advance(.1, 0., Scene, FBox(ForceInit));
    TestTrue(TEXT("Can step away from a robot"), Visitor.Feet.X < 40.);
    Scene[0]->Add(F(190, -500, 3), F(190, 500, 3), F(490, 500, 3), false, true);
    Scene[0]->Add(F(190, -500, 3), F(490, 500, 3), F(490, -500, 3), false, true);
    TestTrue(TEXT("A submerged bed is not a walkway"), Run(Sprint).X < 190.);
    Deck(150, 500, 12);
    TestTrue(TEXT("A walkway above water carries the guide"), Run(Sprint).X > 350.);
    Scene[0]->Trunk(T(V(230., 0., 0.)));
    TestTrue(TEXT("Tree trunk blocks passage below the canopy"), Run(Sprint).X < 160.);
    return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FFreightPhysics, "Canopy.Guide.Freight",
                                 EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FFreightPhysics::RunTest(const FString& Parameters)
{
    FTestWorldWrapper Sandbox;
    if (!Sandbox.CreateTestWorld(EWorldType::Game))
    {
        Sandbox.ForwardErrorMessages(this);
        return false;
    }
    auto* Space = Sandbox.GetTestWorld();
    Space->InitializeActorsForPlay(FURL());
    Space->GetWorldSettings()->NotifyBeginPlay();
    Film Camera(Space);
    Library Fixtures;
    using F = Sight::F;
    Fixtures.Blockers = MakeShared<Sight>();
    Fixtures.Blockers->Add(F(-500, -500, 0), F(-500, 500, 0), F(500, 500, 0));
    Fixtures.Blockers->Add(F(-500, -500, 0), F(500, 500, 0), F(500, -500, 0));
    auto* Mesh = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
    if (!TestNotNull(TEXT("Test mesh"), Mesh))
        return false;
    Fixtures.Neighbors.Add(TEXT("Carton"), Mesh);
    Fixtures.Neighbors.Add(TEXT("Case"), Mesh);
    Camera.Obstacle(&Fixtures);
    AActor* Host = Space->SpawnActor<AActor>();
    Freight Cargo(Host, Fixtures, Camera);
    TInlineComponentArray<UBoxComponent*> Boxes;
    Host->GetComponents(Boxes);
    if (!TestEqual(TEXT("Two loose bodies"), Boxes.Num(), 2))
        return false;
    if (Boxes[0]->GetMass() > Boxes[1]->GetMass())
        Boxes.Swap(0, 1);
    TestEqual(TEXT("Carton in kg"), Boxes[0]->GetMass(), 4.f);
    TestEqual(TEXT("Case in kg"), Boxes[1]->GetMass(), 24.f);
    const auto Tick = [&](int Frames, bool Paused)
    {
        for (int I = 0; I < Frames; ++I)
        {
            Cargo.Update(Camera, Paused);
            Sandbox.TickTestWorld(1.f / 60.f);
        }
    };
    Tick(100, false);
    for (auto* Box : Boxes)
        TestTrue(TEXT("Gravity settles a case on the triangle floor"),
                 FMath::Abs(Box->GetComponentLocation().Z - 19.) < 2.);
    Cargo.Update(Camera, true);
    const V Rest = Boxes[0]->GetComponentLocation();
    const auto Push = [&](UBoxComponent* Box)
    {
        V Center = Box->GetComponentLocation() - V(0., 39., 0.);
        return Cargo.Push(FBox(Center - V(20.), Center + V(20.)), V(0., 8., 0.), 354.);
    };
    TestTrue(TEXT("Paused cargo blocks movement"), Push(Boxes[0]));
    Tick(10, true);
    TestTrue(TEXT("No drift during pause"), Boxes[0]->GetComponentLocation().Equals(Rest, .01));
    Cargo.Update(Camera, false);
    for (auto* Box : Boxes)
        TestTrue(TEXT("Guide contacts the case"), Push(Box));
    Tick(2, false);
    TestTrue(TEXT("Equal impulses move the light load farther"),
             Boxes[0]->GetComponentLocation().Y > Boxes[1]->GetComponentLocation().Y + .2);
    // Drive the heavy case into the carton with a known velocity, then
    // verify momentum transfer and that the two bodies do not exchange sides.
    for (int I = 0; I < 2; ++I)
    {
        Boxes[I]->SetWorldLocationAndRotation(V(I ? 65. : 0., 145., 20.), FQuat::Identity, false, nullptr,
                                              ETeleportType::ResetPhysics);
        Boxes[I]->SetPhysicsLinearVelocity(V::ZeroVector);
        Boxes[I]->SetPhysicsAngularVelocityInRadians(V::ZeroVector);
    }
    Boxes[1]->SetPhysicsLinearVelocity(V(-300., 0., 0.));
    Tick(12, false);
    TestTrue(TEXT("The heavy case transfers momentum to the carton"), Boxes[0]->GetComponentLocation().X < -5.);
    TestTrue(TEXT("The two rigid bodies do not tunnel through one another"),
             Boxes[1]->GetComponentLocation().X > Boxes[0]->GetComponentLocation().X + 40.);
    return true;
}
} // namespace Canopy
#endif
