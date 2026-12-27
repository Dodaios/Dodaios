#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>

// Scene-time desk choreography. The observer supplies only a phase and the
// newest tool receipt. Selecting a source excerpt cannot initiate a gesture.
namespace CanopyMotion
{
enum class EDeskTask
{
    Rest,
    Done,
    Review,
    Write,
    Read,
    Search,
    Command,
    Delegate
};

enum class EDeskResult
{
    None,
    Write,
    Passed,
    Failed,
    Files,
    Terminal,
    Delegate
};

struct FDeskEvent
{
    std::int64_t Stamp = 0;
    EDeskResult Result = EDeskResult::None;
};

struct FDeskReplay
{
    static constexpr double Duration = 1.75;
    std::int64_t Stamp = 0;
    double Start = -1.;
};

inline double DeskEase(double Low, double High, double Value)
{
    const double T = std::clamp((Value - Low) / (High - Low), 0., 1.);
    return T * T * (3. - 2. * T);
}

struct FDeskPose
{
    double Reach = 0., Mouse = 0., Strokes = 0., Gaze = 0., Nod = 0.;

    // A watched desk plays real strokes. Each hand has an exact wrist target
    // over the keys and its own finger presses, thumb last.
    struct FKeyHand
    {
        double Weight = 0., X = 0., Y = 0., Lift = 0.;
        double Press[5] = {};
    };
    FKeyHand Keys[2];
    double MouseX = 0., MouseY = 0., Click = 0., Wheel = 0.;
    // Pad travel from the hover height to a pressed key, in millimetres.
    static constexpr double Travel = 7.4;

    struct FWrist
    {
        double X, Y, Z, Yaw, Pole;
    };

    FWrist Wrist(int Side, double Time) const
    {
        // Lift before moving forward over the desk lip (Y -265, Z 740 mm).
        // Interpolating solved arm rotations would sweep fingers through it.
        const double Sign = Side ? -1. : 1.;
        const double M = Side ? Mouse : 0.;
        const double Up = DeskEase(0., .47, Reach);
        const double Forward = DeskEase(.30, 1., Reach);
        const double Arc = 4. * Forward * (1. - Forward);
        const double Across = 4. * M * (1. - M);
        // The letter block is offset toward +X: keep the right hand off
        // the number pad. The mouse wheel is at (-300, -457, 774).
        const double Home = Side ? 66. + 247. * M : 146.;
        double X = 134. + 48. * (Up - Forward) + (Home - 134.) * Forward;
        double Y = -88. - (221. + 4. * M) * Forward;
        if (Strokes > 0.)
        {
            X += 8. * Strokes * (Sign * std::sin(3.1 * Time) + .5 * std::sin(2.04 * Time));
            Y += 10. * Strokes * Sign * std::cos(3.2 * Time);
        }
        double Z = 704. + 115. * Up + 19. * Arc + (2. * M + 17. * Across) * Forward;
        X *= Sign;
        const auto& Hand = Keys[Side];
        X += (Hand.X - X) * Hand.Weight + MouseX * M;
        Y += (Hand.Y - Y) * Hand.Weight + MouseY * M;
        Z += Hand.Lift * Hand.Weight;
        return {X, Y, Z, Sign * (-11. + 8. * M), Sign * (.83 - .44 * Forward)};
    }

    double Tap(int Side, int Finger, double Time) const
    {
        if (Keys[Side].Weight > 0.)
            return Keys[Side].Press[Finger] * Keys[Side].Weight;
        if (Side && Mouse > .9)
            return Finger == 0 ? Click : Finger == 1 ? Wheel : 0.;
        // Alternating hands, unequal intervals and a short pause between runs.
        if (Strokes <= 0.)
            return 0.;
        static constexpr double Beats[2][4] = {{.13, .52, 1.24, .83}, {.69, .31, 1.04, 1.40}};
        const double Distance = std::abs(std::fmod(Time, 1.78) - Beats[Side][Finger]);
        return Strokes * (1. - DeskEase(0., .115, Distance));
    }

    struct FKnuckles
    {
        double Curl, Bend;
    };

    FKnuckles Finger(int Side, int Index, double Time) const
    {
        const double Press = Tap(Side, Index, Time);
        // A fixed relative depth lifts fingers on the transfer arc. With
        // a wrist at 819 mm the lowest pad reaches 768.6, above the legends.
        const double Lift = Keys[Side].Lift * Keys[Side].Weight;
        return Knuckles(Index, 43. + (Side ? 3. * Mouse : 0.) - Lift * .3 + Travel * Press, Press);
    }

    static FKnuckles Knuckles(int Index, double Depth, double Press)
    {
        static constexpr double Links[4][3] = {{80., 35., 35.}, {83., 38., 38.}, {81., 35., 34.}, {76., 30., 29.}};
        constexpr double Degree = 3.14159265358979323846 / 180.;
        const double Curl = 12.5 + Index * 1.35 + 6. * Press;
        const auto& L = Links[Index];
        const double Remain = Depth - L[0] * std::sin(6. * Degree) - L[1] * std::sin((6. + Curl) * Degree);
        auto Angle = [Remain](double Length, double Pad)
        {
            return std::asin(std::clamp(Remain / std::sqrt(Length * Length + Pad * Pad), -.999, .999)) -
                   std::atan(Pad / Length);
        };
        // Both outer rings of the rubber pad in Art/robots.py can touch a key.
        const double R = Index == 3 ? 7.85 : 8.65;
        const double Theta = std::min(Angle(L[2], 2. + .56 * R), Angle(L[2] - 3.5, 3. + .81 * R));
        return {Curl, Theta / Degree - 6. - Curl};
    }
};

class FDeskMotion
{
    using Task = EDeskTask;
    using Result = EDeskResult;
    Task Activity = Task::Rest;
    Result Response = Result::None;
    std::int64_t Latest = 0;
    FDeskReplay Replay;
    FDeskPose From;
    double Since = 0., Responded = 0.;

public:
    FDeskReplay Observe(Task Next, FDeskEvent Event, bool SameTurn, double Clock, std::int64_t WallMs)
    {
        // The first observation establishes a baseline, including on reconnect.
        // A newly completed turn may still have one last acknowledged edit.
        if (Event.Stamp > WallMs)
            Event = {};
        const bool Fresh = SameTurn && Activity != Task::Rest && Activity != Task::Done && Event.Stamp > Latest &&
                           WallMs - Event.Stamp < 2500;
        Latest = SameTurn ? std::max(Latest, Event.Stamp) : Event.Stamp;
        if (Activity == Next && !Fresh && (SameTurn || Next == Task::Rest))
            return Replay;

        From = Sample(Clock);
        Since = Clock;
        Activity = Next;
        const bool Quiet = Next == Task::Done || Next == Task::Review;
        if (!SameTurn || Fresh || !Quiet)
        {
            const bool Writing = Next == Task::Write && Event.Result == Result::Write;
            Response = Fresh && (Quiet || Writing) ? Event.Result : Result::None;
            Responded = Clock;
            Replay = {};
            if (Response == Result::Write)
            {
                // Leave time to move the right hand across from the mouse.
                Replay = {Event.Stamp, Clock + std::max(.72 * (1. - From.Reach), .45 * From.Mouse)};
            }
        }
        return Replay;
    }

    FDeskPose Sample(double Clock) const
    {
        const double Age = Clock - Since;
        const double Elapsed = Clock - Responded;
        const double Edit = Clock - Replay.Start;
        const bool Active = Activity != Task::Rest && Activity != Task::Done;
        const bool Pending = Activity == Task::Write;
        const bool Confirmed = Response == Result::Write;
        // Let fingers release first, then move the hand, then settle the torso.
        const double End = FDeskReplay::Duration;
        const double Keys = Pending ? 1. : Confirmed ? 1. - DeskEase(End, End + .52, Edit) : 0.;
        const double Work = Active ? 1. : Confirmed ? 1. - DeskEase(End + .12, End + .96, Edit) : 0.;
        const double Stroke = Confirmed ? 1. - DeskEase(End - .17, End, Edit) : 0.;
        double Look = 0., Nod = 0.;
        if (Activity == Task::Command)
            Look = -1.;
        else if (Activity == Task::Search)
            Look = 1.;
        else if (Activity == Task::Read || Activity == Task::Delegate)
            Look = 1. - DeskEase(1.48, 2.11, Age);
        else if (!Pending && Response != Result::None && !Confirmed)
        {
            const bool Files = Response == Result::Files || Response == Result::Delegate;
            Look = (Files ? 1. : -1.) * (1. - DeskEase(1.42, 2.08, Elapsed));
            if (Response == Result::Passed || Response == Result::Delegate)
                Nod = DeskEase(.64, .89, Elapsed) * (1. - DeskEase(.89, 1.27, Elapsed));
        }

        // Capture the current pose on interruption, including mid-reach. Only
        // scene time advances these curves, independent of poll and frame rate.
        auto Move = [Age](double A, double B, double Duration) { return A + (B - A) * DeskEase(0., Duration, Age); };
        FDeskPose Pose;
        Pose.Reach = Move(From.Reach, Work, .82);
        Pose.Mouse = Move(From.Mouse, Active ? 1. - Keys : 0., .51);
        Pose.Gaze = Move(From.Gaze, Look, .56 + .18 * std::abs(From.Gaze));
        Pose.Nod = Move(From.Nod, Nod, .33);
        const double Contact = DeskEase(.90, 1., Pose.Reach) * (1. - DeskEase(0., .12, Pose.Mouse));
        Pose.Strokes = Move(From.Strokes, std::max(Pending ? .78 : 0., Stroke) * Contact, .12);
        return Pose;
    }
};
} // namespace CanopyMotion
