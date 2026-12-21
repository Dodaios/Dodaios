#include "Film.h"
#include "Sight.h"

#if WITH_EDITOR && WITH_DEV_AUTOMATION_TESTS
#include "Misc/AutomationTest.h"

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
    return true;
}
} // namespace Canopy
#endif
