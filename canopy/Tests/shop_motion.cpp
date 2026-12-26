// Standalone C++20. No engine, external data or wall-clock input.
#include "../Source/Canopy/PressMotion.h"
#include "../Source/Canopy/ShopMotion.h"
#include <cassert>
#include <iostream>

namespace
{
using namespace CanopyMotion;
using Post = EShopPost;
using Press = Canopy::PressMotion;
constexpr double Degree = 3.14159265358979323846 / 180.;

void Same(const FShopPose& A, const FShopPose& B)
{
    assert(A.Attention == B.Attention && A.Azimuth == B.Azimuth && A.Pitch == B.Pitch && A.Nod == B.Nod &&
           A.Lean == B.Lean && A.Turn == B.Turn && A.Rest == B.Rest && A.Lift == B.Lift);
}

void Evidence()
{
    FShopInput Input;
    FShopMotion Motion;
    Motion.Observe(Input, 0.);
    Same(Motion.Sample(Post::None), {});
    assert(Motion.Sample(Post::Inspector).Rest == 1.);
    assert(Motion.Sample(Post::Printer).Rest == 1.);
    Input.Bays[1] = {23, .017, true};
    Motion.Observe(Input, .1);
    Motion.Observe(Input, .9);
    const auto View = Motion.Sample(Post::Inspector);
    assert(View.Azimuth < -50.);
    // Both a dirty frame at the same time and a temporary view change pause
    // the actor. Dropping the job later cannot masquerade as success.
    Motion.Observe({}, .9);
    Same(Motion.Sample(Post::Inspector), View);
    Motion.Observe({}, 1.1);
    Motion.Observe({}, 2.);
    assert(Motion.Sample(Post::Inspector).Nod == 0.);
    Motion.Observe({}, 3.);
    Motion.Observe({}, 4.);
    assert(Motion.Sample(Post::Inspector).Rest > .99);

    // A resumed job is already mounted. First sight is not an intake cue.
    Input.Bays[1].Fraction = .92;
    Motion.Observe(Input, 9.);
    Motion.Observe(Input, 9.8);
    assert(Motion.Sample(Post::Inspector).Azimuth > 25.);
    Input.Bays[1].Fraction = 1.;
    Motion.Observe(Input, 10.);
    Motion.Observe(Input, 11.);
    assert(Motion.Sample(Post::Inspector).Nod == 0.);
    Input.Bays[1].Done = true;
    Motion.Observe(Input, 11.1);
    Input.Bays[1] = {};
    Input.Finished[0] = 23;
    Motion.Observe(Input, 11.2);
    Motion.Observe(Input, 12.12);
    assert(Motion.Sample(Post::Inspector).Nod > 8.);
    assert(Motion.Sample(Post::Assistant).Nod == 0.);
    Motion.Observe(Input, 12.60);
    assert(Motion.Sample(Post::Assistant).Nod > 8.);
    assert(Motion.Sample(Post::Maker).Azimuth < -55.);
    Motion.Observe(Input, 13.7);
    Motion.Observe(Input, 15.);
    assert(Motion.Sample(Post::Inspector).Nod == 0.);
    // The final native sample can coincide with a new admission. Only a
    // matching ticket on a real plinth supplies the missing evidence.
    Input.Bays[0] = {37, .98, true};
    Motion.Observe(Input, 15.1);
    Input.Bays[0] = {38, .01, true};
    Input.Finished[1] = 37;
    Motion.Observe(Input, 15.2);
    Motion.Observe(Input, 16.25);
    assert(Motion.Sample(Post::Inspector).Nod > 8.);
    Motion.Observe(Input, 0.);
    FShopMotion Fresh;
    Fresh.Observe(Input, 0.);
    Same(Motion.Sample(Post::Inspector), Fresh.Sample(Post::Inspector));
    Motion.Observe(Input, .97);
    assert(Motion.Sample(Post::Inspector).Nod == 0.);
}

void Edition()
{
    FShopMotion Motion;
    FShopInput Input;
    Input.Paper = {121, .81, true};
    Motion.Observe(Input, 0.);
    Input.Paper = {121, .89, false, false, true};
    Motion.Observe(Input, .1);
    Motion.Observe(Input, .65);
    assert(Motion.Sample(Post::East).Attention > Motion.Sample(Post::West).Attention);
    Motion.Observe(Input, 1.);
    assert(Motion.Sample(Post::Printer).Azimuth > 60.);
    assert(Motion.Sample(Post::West).Azimuth > 50.);
    assert(Motion.Sample(Post::East).Azimuth > 40.);
    Motion.Observe(Input, 2.);
    Input.Paper = {122, .01, true};
    Motion.Observe(Input, 2.45);
    assert(Motion.Sample(Post::Printer).Nod > 8.);
    assert(Motion.Sample(Post::Printer).Rest < .05);
    Motion.Observe(Input, 3.34);
    assert(Motion.Sample(Post::West).Azimuth > 50.);
    assert(Motion.Sample(Post::East).Azimuth < -50.);
    assert(Motion.Sample(Post::West).Nod > 8.);
    Motion.Observe(Input, 3.78);
    assert(Motion.Sample(Post::East).Nod > 8.);
    Motion.Observe(Input, 4.9);
    Motion.Observe({}, 5.2);
    Motion.Observe({}, 6.2);
    assert(Motion.Sample(Post::East).Attention == 0.);
    assert(Motion.Sample(Post::West).Attention == 0.);
    // A map rebuild must never react to its existing mounted proof.
    Input.Paper = {122, 1., false, true, true};
    Motion.Observe(Input, 49.);
    Motion.Observe(Input, 50.);
    assert(Motion.Sample(Post::Printer).Attention == 0.);
}

FShopInput Production(double T)
{
    FShopInput Input;
    for (int I = 0; I < 3; ++I)
    {
        const double Age = T - 1.8 * (I + 1);
        const double Run = 44. + 13.1 * I;
        const auto Ticket = std::uint64_t(71 + I);
        if (Age >= 0. && Age < Run)
            Input.Bays[I] = {Ticket, Age / Run, std::fmod(Age, .87) < .78};
        else if (Age >= Run)
            Input.Finished[I] = Ticket;
    }
    if (T >= 3. && T < 75.)
    {
        const double Age = std::fmod(T - 3., Press::Duration);
        const bool Cut = Age >= Press::Cut;
        Input.Paper = {201 + std::uint64_t((T - 3.) / Press::Duration), Age / Press::Duration, !Cut, false, Cut};
    }
    return Input;
}

double Distance(FShopPose::FHand A, FShopPose::FHand B)
{
    return std::hypot(A.X - B.X, A.Y - B.Y, A.Z - B.Z);
}

FShopPose::FHand Shoulder(const FShopPose& P, Post Role, int Side, double T)
{
    const bool Page = Role == Post::Printer;
    const bool Measure = Role == Post::Inspector;
    const double Lean = Degree * ((Page ? 27. : Measure ? 20. : 22.) + P.Lean + .54 * std::sin(1.71 * T));
    const double Turn = Degree * ((Page ? 0. : Measure ? -6.5 : -2.) + P.Turn + .9 * std::sin(.87 * T));
    const double Roll = Degree * .39 * std::sin(1.6 * T + .25 * std::sin(2.34 * T));
    const double Joint = Side ? -218. : 218.;
    const double X = Joint * std::cos(Roll) + 389. * std::sin(Roll);
    const double Z = 389. * std::cos(Roll) - Joint * std::sin(Roll);
    const double Y = -Z * std::sin(Lean);
    return {X * std::cos(Turn) - Y * std::sin(Turn),
            X * std::sin(Turn) + Y * std::cos(Turn) - (Page ? P.Forward() : 0.),
            Z * std::cos(Lean) + 1030. - (Page ? P.Lower() : 0.)};
}

void CheckReach(bool Export)
{
    constexpr int Rate = 90;
    constexpr Post Jobs[] = {Post::Inspector, Post::Maker, Post::Printer, Post::Assistant, Post::West, Post::East};
    FShopMotion Motion;
    double Longest = 0., Speed = 0., TurnRate = 0., Page = 1.e9;
    double Peak[6]{}, At[6]{};
    double Angles[6]{};
    FShopPose::FHand Last[4][2]{};
    for (int Frame = 0; Frame <= Rate * 90; ++Frame)
    {
        const double Now = double(Frame) / Rate;
        Motion.Observe(Production(Now), Now);
        for (int I = 0; I < 6; ++I)
        {
            const auto P = Motion.Sample(Jobs[I]);
            assert(P.Attention >= 0. && P.Attention <= 1. && std::abs(P.Azimuth) <= 64.);
            assert(P.Rest >= 0. && P.Rest <= 1. && P.Lift >= 0. && P.Lift <= 1.);
            const double Look = P.Azimuth * P.Attention;
            if (Frame > 0)
            {
                const double Delta = Rate * std::abs(Look - Angles[I]);
                if (Delta > Peak[I])
                {
                    Peak[I] = Delta;
                    At[I] = Now;
                }
                TurnRate = std::max(TurnRate, Delta);
            }
            Angles[I] = Look;
            if (I >= 4)
            {
                assert(P.Rest == 0. && P.Turn == 0. && P.Lift == 0. && P.Lean == 0.);
                continue;
            }
            const double T = Now + .271 * (38 + I) * 1.0199;
            if (Export && !(Frame % 6))
                std::cout << I << ' ' << T << ' ' << P.Lean << ' ' << P.Turn << ' ' << P.Rest;
            for (int Side = 0; Side < 2; ++Side)
            {
                const auto Hand = P.Wrist(Side, T, I == 2, I == 0);
                Longest = std::max(Longest, Distance(Hand, Shoulder(P, Jobs[I], Side, T)));
                if (Frame)
                    Speed = std::max(Speed, Rate * Distance(Hand, Last[I][Side]));
                Last[I][Side] = Hand;
                // Conservative floor from the full-size fingertip sweep.
                if (I == 2)
                    Page = std::min(Page, Hand.Z - 52.51 - 956.6);
                if (I == 0)
                    assert(635. + Hand.Y - 78.74 > 18.);
                if (Export && !(Frame % 6))
                    std::cout << ' ' << Hand.X << ' ' << Hand.Y << ' ' << Hand.Z;
            }
            if (Export && !(Frame % 6))
                std::cout << '\n';
        }
    }
    std::cerr << "Reach mm " << Longest << ", speed mm/s " << Speed << ", yaw deg/s " << TurnRate
              << ", minimum proof clearance mm " << Page << '\n';
    for (int I = 0; I < 6; ++I)
        std::cerr << "Station " << I << " peak " << Peak[I] << " deg/s at " << At[I] << " s\n";
    assert(Longest < 548. && Speed < 610. && TurnRate < 250. && Page > 3. && Page < 8.);
}
} // namespace

int main(int Argc, char**)
{
    Evidence();
    Edition();
    CheckReach(Argc > 1);
    std::cerr << "Verified admissions, layering, cut, handoff, interruptions, time reset and reach.\n";
}
