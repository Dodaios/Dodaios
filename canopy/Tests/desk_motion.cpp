// Standalone C++20. Uses the same scene-time curves as the seated rig.
#include "../Source/Canopy/DeskMotion.h"
#include <cassert>
#include <iostream>

namespace
{
using namespace CanopyMotion;
using Task = EDeskTask;
using Result = EDeskResult;
constexpr std::int64_t Now = 1'800'000'000'000;
constexpr FDeskEvent Edit{Now, Result::Write};

void Same(FDeskPose A, FDeskPose B)
{
    assert(A.Reach == B.Reach && A.Mouse == B.Mouse && A.Strokes == B.Strokes && A.Gaze == B.Gaze && A.Nod == B.Nod);
}

void Evidence()
{
    FDeskMotion Desk;
    Same(Desk.Sample(20.), {});
    // Neither attaching to an existing turn nor selecting its excerpt is an edit.
    assert(Desk.Observe(Task::Review, Edit, false, 0., Now).Start < 0.);
    assert(Desk.Observe(Task::Review, Edit, true, 1., Now + 1000).Start < 0.);
    assert(Desk.Sample(1.).Strokes == 0.);
    assert(Desk.Observe(Task::Review, {Now + 1, Result::Write}, true, 3., Now + 3000).Start < 0.);
    assert(Desk.Observe(Task::Review, {Now + 5000, Result::Write}, true, 3.1, Now + 3100).Start < 0.);
    // An observed call can move the hands before a confirmed source exists.
    assert(Desk.Observe(Task::Write, {}, true, 4., Now + 4000).Start < 0.);
    const auto Pending = Desk.Sample(5.);
    assert(Pending.Strokes > .5 && Pending.Mouse == 0.);
    constexpr FDeskEvent New{Now + 4950, Result::Write};
    const auto Replay = Desk.Observe(Task::Review, New, true, 5., Now + 5000);
    assert(Replay.Start == 5. && Replay.Stamp == New.Stamp);
    Same(Pending, Desk.Sample(5.));
    assert(Desk.Sample(5.3).Strokes == 1.);
    // Job completion during a replay must neither cut it off nor start it again.
    assert(Desk.Observe(Task::Done, New, true, 5.4, Now + 5400).Start == Replay.Start);
    assert(Desk.Sample(6.).Strokes == 1.);
    assert(Desk.Sample(5. + FDeskReplay::Duration).Strokes == 0.);
    Desk.Observe(Task::Done, New, true, 9., Now + 9000);
    Same(Desk.Sample(9.), {});
    assert(Desk.Observe(Task::Done, New, false, 10., Now + 10000).Start < 0.);
    Same(Desk.Sample(12.), {});
}

void Transitions()
{
    FDeskMotion Desk;
    Desk.Observe(Task::Review, {}, false, 0., Now - 1000);
    auto Replay = Desk.Observe(Task::Done, Edit, true, 1., Now);
    assert(Replay.Start > 1. && Replay.Start < 1.6);
    assert(Desk.Sample(1.1).Strokes == 0. && Desk.Sample(1.7).Strokes == 1.);
    Same(Desk.Sample(5.), {});
    Desk.Observe(Task::Review, {}, false, 6., Now);
    // A build observed immediately after an edit takes priority.
    assert(Desk.Observe(Task::Command, Edit, true, 7., Now).Start < 0.);
    const auto Logs = Desk.Sample(8.);
    assert(Logs.Gaze == -1. && Logs.Mouse == 1. && Logs.Strokes == 0.);
    Desk.Observe(Task::Review, {Now + 1000, Result::Passed}, true, 8., Now + 1000);
    Same(Desk.Sample(8.), Logs);
    assert(Desk.Sample(8.9).Nod > .9 && Desk.Sample(8.9).Gaze == -1.);
    Desk.Observe(Task::Review, {Now + 2000, Result::Failed}, true, 9., Now + 2000);
    assert(Desk.Sample(9.9).Nod == 0. && Desk.Sample(9.9).Gaze == -1.);
    double T = 10.;
    for (const auto Phase : {Task::Read, Task::Delegate})
    {
        Desk.Observe(Phase, {}, true, T, Now + 3000);
        assert(Desk.Sample(T + 1.).Gaze == 1. && Desk.Sample(T + 3.).Gaze == 0.);
        Desk.Observe(Task::Review, {}, true, T + 3., Now + 6000);
        T += 4.;
    }
    Desk.Observe(Task::Search, {}, true, T, Now + 7000);
    assert(Desk.Sample(T + 3.).Gaze == 1.);
    Desk.Observe(Task::Rest, {}, false, T + 3., Now + 10000);
    Same(Desk.Sample(T + 5.), {});

    Desk.Observe(Task::Write, {}, false, T + 6., Now + 11000);
    const FDeskEvent Change{Now + 12000, Result::Write};
    assert(Desk.Observe(Task::Review, Change, true, T + 7., Change.Stamp).Start >= 0.);
    assert(Desk.Sample(T + 7.3).Strokes == 1.);
    assert(Desk.Observe(Task::Command, Change, true, T + 7.3, Change.Stamp + 300).Start < 0.);
    assert(Desk.Sample(T + 7.5).Strokes == 0.);
    assert(Desk.Observe(Task::Review, Change, true, T + 8., Change.Stamp + 1000).Start < 0.);
    assert(Desk.Sample(T + 8.5).Strokes == 0.);
}

double PadHeight(const FDeskPose& P, int Side, int Finger, double T)
{
    // Forward kinematics on the two outer pad rings, using the rigid mesh dimensions.
    constexpr double Lengths[4][3] = {{80., 35., 35.}, {83., 38., 38.}, {81., 35., 34.}, {76., 30., 29.}};
    constexpr double Deg = 3.14159265358979323846 / 180.;
    const auto& L = Lengths[Finger];
    const auto J = P.Finger(Side, Finger, T);
    const double Proximal = (6. + J.Curl) * Deg, Distal = Proximal + J.Bend * Deg;
    const double Z = P.Wrist(Side, T).Z - L[0] * std::sin(6. * Deg) - L[1] * std::sin(Proximal);
    const double Radius = Finger == 3 ? 7.85 : 8.65;
    const double End = Z - L[2] * std::sin(Distal) - (.56 * Radius + 2.) * std::cos(Distal);
    const double Rim = Z - (L[2] - 3.5) * std::sin(Distal) - (.81 * Radius + 3.) * std::cos(Distal);
    return std::min(End, Rim);
}

void ReachAndTempo()
{
    FDeskMotion Desk;
    Desk.Observe(Task::Review, {}, false, 0., Now);
    Desk.Observe(Task::Review, Edit, true, 1., Now);
    int Presses = 0;
    bool Down = false;
    for (int I = 0; I <= 3000; ++I)
    {
        const double T = 1. + I * .001;
        const auto P = Desk.Sample(T);
        bool Key = false;
        for (int Side = 0; Side < 2; ++Side)
        {
            const auto Wrist = P.Wrist(Side, T);
            for (int Finger = 0; Finger < 4; ++Finger)
            {
                const double Tap = P.Tap(Side, Finger, T);
                const double Z = PadHeight(P, Side, Finger, T);
                assert(Z > 768.325);
                if (Side && P.Mouse == 1.)
                    assert(Z > 774. && Z < 776.);
                if (Tap <= .5)
                    continue;
                assert(P.Mouse < .12 && Wrist.Y < -290. && Wrist.Y > -323.);
                if (Tap > .99)
                    assert(Z < 769.);
                assert(!Key);
                Key = true;
            }
        }
        Presses += Key && !Down;
        Down = Key;
    }
    assert(Presses >= 6 && Presses <= 9);
    // Retargeting mid-transfer must not jump the wrist or the gaze, even
    // when several observations arrive while the scene clock is paused.
    double T = 5.;
    for (const auto Phase : {Task::Rest, Task::Write, Task::Command, Task::Read, Task::Rest})
    {
        const auto Frozen = Desk.Sample(T);
        Desk.Observe(Phase, {}, true, T, Now + 10000);
        Same(Desk.Sample(T), Frozen);
        Desk.Observe(Phase, {}, true, T, Now + 30000);
        Same(Desk.Sample(T), Frozen);
        T += .31;
    }
    Same(Desk.Sample(T + 2.), {});
}
} // namespace

int main()
{
    Evidence();
    Transitions();
    ReachAndTempo();
    std::cout << "Desk motion: receipt, gaze, pause, transition and contact checks passed.\n";
}
