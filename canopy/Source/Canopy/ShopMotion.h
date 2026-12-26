#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>

namespace CanopyMotion
{
// The line publishes motion cues, never paths, labels or operator identities.
// Ticket zero means idle, unavailable, failed or illustrative.
struct FShopCell
{
    std::uint64_t Ticket = 0;
    double Fraction = 0.;
    bool Active = false;
    bool Done = false;
    bool Cut = false;
};

struct FShopInput
{
    FShopCell Bays[3]{};
    FShopCell Paper;
    std::uint64_t Finished[3]{};
};

enum class EShopPost : std::uint8_t
{
    None,
    Inspector,
    Assistant,
    Maker,
    Printer,
    West,
    East
};

struct FShopPose
{
    // Head targets in the actor's frame, positive towards local +X and down.
    double Attention = 0., Azimuth = 0., Pitch = 0., Nod = 0.;
    double Lean = 0., Turn = 0., Rest = 0., Lift = 0.;

    struct FHand
    {
        double X, Y, Z;
    };

    // Keep both elbows bent when reading the proof. Moving only the hands
    // would demand up to 617 mm from a 556 mm arm. Both feet stay planted.
    double Forward() const { return 72. * (1. - Rest); }
    double Lower() const { return 22. * (1. - Rest); }

    FHand Wrist(int Side, double Time, bool Page, bool Measure) const
    {
        const double Sign = Side ? -1. : 1.;
        const double Stroke = 1. - .86 * Rest;
        const double X = Sign * ((Page ? 147. : 148.) + 35. * Rest) - (Measure ? 75. : 0.);
        // A maximum-width model can approach to 635 mm from the inspection
        // origin. Leave the full finger envelope outside that boundary.
        const double Y = Page ? -610. + 136. * Rest : Measure ? -520. + 112. * Rest : -538. + 130. * Rest;
        const double Z = Page ? 1017. + 24. * Rest : 1128. + 8. * Rest;
        // Lift before clearing the proof, then settle closer to the apron.
        const double Arc = 32. * Lift + 128. * Rest * (1. - Rest);
        return {X + Stroke * (15. * std::sin(1.45 * Time) + Sign * 7. * std::cos(.81 * Time)),
                Y + Stroke * Sign * 18. * std::sin(1.82 * Time),
                Z + Arc + Stroke * Sign * (Page ? 4.8 : 11.) * std::cos(1.51 * Time)};
    }
};

// Only the scene clock advances the choreography. A cut, a new ticket and a
// delivery are separate cues. In particular, disappearance can mean failure.
class FShopMotion
{
    static constexpr double Never = -1.e6;
    FShopInput Previous;
    double Now = -1.;
    double NewModel = Never, CheckLayer = Never, Handoff = Never;
    double NewSheet = Never, Trim = Never;
    double Working = 0., Depositing = 0., Feeding = 0., Arrival = 0.;
    int Channel = 1;

    static double Ease(double Low, double High, double Value)
    {
        const double U = std::clamp((Value - Low) / (High - Low), 0., 1.);
        return U * U * (3. - 2. * U);
    }

    static double Mix(double A, double B, double Weight) { return A + (B - A) * Weight; }

    static double Pulse(double Age, double Rise, double Hold, double Fall)
    {
        return Ease(0., Rise, Age) * (1. - Ease(Rise + Hold, Rise + Hold + Fall, Age));
    }

    static double Nod(double Age) { return 9. * Pulse(Age, .19, .05, .26) - 2. * Pulse(Age - .4, .16, 0., .24); }

    static bool Valid(const FShopCell& Cell) { return Cell.Ticket && Cell.Fraction >= 0. && Cell.Fraction <= 1.; }

    static bool Displayed(const FShopInput& Input, std::uint64_t Ticket)
    {
        return Ticket && (Ticket == Input.Finished[0] || Ticket == Input.Finished[1] || Ticket == Input.Finished[2]);
    }

    static bool Complete(const FShopCell& Cell) { return Cell.Done && Cell.Fraction == 1.; }

    void WatchBay(const FShopInput& Input, int I)
    {
        const auto& Cell = Input.Bays[I];
        const auto& Old = Previous.Bays[I];
        const bool Same = Valid(Cell) && Cell.Ticket == Old.Ticket;
        // A renderer and a queue can advance in the same tick. The old
        // piece reaching a real plinth is independent evidence of success.
        const bool Delivered = Valid(Old) && !Complete(Old) && !Displayed(Previous, Old.Ticket) &&
                               ((Same && Complete(Cell)) || Displayed(Input, Old.Ticket));
        if (Delivered && Now - Handoff > 3.25)
            Handoff = Now;
        if (!Valid(Cell) || Complete(Cell))
            return;
        if (!Same && Cell.Fraction < .08 && Now - NewModel > 2.7 && Now - CheckLayer > 2.5 && Now - Handoff > 3.25)
        {
            NewModel = Now;
            Channel = I;
        }
        if (!Same || !Cell.Active || Now - CheckLayer < 4. || Now - NewModel < 2.7 || Now - Handoff < 3.25)
            return;
        // React to measured passes rather than the rhythm of the nozzle.
        for (const double Mark : {.23, .51, .77})
            if (Old.Fraction < Mark && Cell.Fraction >= Mark)
            {
                CheckLayer = Now;
                Channel = I;
                break;
            }
    }

    void WatchPaper(const FShopCell& Sheet)
    {
        if (!Valid(Sheet))
            return;
        const auto& Old = Previous.Paper;
        const bool Same = Valid(Old) && Old.Ticket == Sheet.Ticket;
        // A queued sheet can start feeding while the reader is still
        // checking the preceding proof. Finish reading before looking up.
        if (!Same && Sheet.Fraction < .08 && Now - NewSheet > 2. && Now - Trim > 4.5)
            NewSheet = Now;
        // The freshly cut print is already on the moving tray before the
        // ticket closes. A remounted finished proof is not a second handoff.
        if (Same && !Old.Cut && !Complete(Old) && (Sheet.Cut || Complete(Sheet)) && Now - Trim > 4.8)
            Trim = Now;
    }

    FShopPose Model(EShopPost Post) const
    {
        const bool Lead = Post == EShopPost::Inspector;
        const bool Trolley = Post == EShopPost::Maker;
        const double Delay = Lead ? .10 : Trolley ? .66 : .37;
        const double Open = Pulse(Now - NewModel - Delay, .64, .62, .72);
        const double Scan = Pulse(Now - CheckLayer - Delay, .62, .39, .73);
        const double Hand = Pulse(Now - Handoff - Delay, .90, .76, .85);
        const double Check = std::max(Open, Scan);
        const double Strength = std::max(Working, Hand);
        FShopPose Pose;
        // From the lead's mark the display is 63 degrees to the left and
        // the model 37 degrees to the right. The assistant faces diagonally.
        const double Piece = Lead ? 33. : Trolley ? -15. : -7.;
        const double Screen = Lead ? -54. : Trolley ? -50. : -38.;
        const double Colleague = Lead ? 59. : Trolley ? -63. : -49.;
        Pose.Attention = .19 + .81 * Strength;
        Pose.Azimuth = Mix(Mix(Piece, Screen + 4. * (Channel - 1), Check), Colleague, Hand);
        Pose.Pitch = Mix(Mix(34. - 11. * Working, 12., Check), Trolley ? 14. : 3., Hand);
        Pose.Nod = Trolley ? 0. : Nod(Now - Handoff - (Lead ? .82 : 1.28));
        Pose.Rest = 1. - Working * (.74 + .26 * Depositing) * (1. - .7 * Hand) * (1. - .36 * Check);
        Pose.Lift = std::max(Check, Hand);
        Pose.Lean = -7. * Pose.Rest - 1.7 * Pose.Lift;
        Pose.Turn = Pose.Azimuth * .085 * Strength;
        return Pose;
    }

    FShopPose Paper(EShopPost Post) const
    {
        FShopPose Pose;
        const double Age = Now - Trim;
        if (Post == EShopPost::Printer)
        {
            const double Look = Pulse(Now - NewSheet - .12, .68, .55, .74);
            const double Cart = Pulse(Age - .07, .51, .58, .81);
            const double Read = Pulse(Age - 1.19, .56, 1.46, 1.31);
            const double Away = std::max({Look, .75 * Arrival, Cart});
            Pose.Attention = std::max({.85 * Feeding, Away, Read, Pulse(Age, .43, 1.75, .45)});
            Pose.Azimuth = Mix(-9. + 13. * Read, 63., Away);
            Pose.Pitch = Mix(45., 12., Away);
            Pose.Nod = Nod(Age - 2.15);
            Pose.Rest = (1. - Read) * (1. - .56 * Feeding * (1. - Away));
            Pose.Lean = -8. * Pose.Rest;
            Pose.Turn = 4.2 * Away;
            Pose.Lift = std::max(Cart, Pulse(Age - 1.04, .31, .05, .59));
            return Pose;
        }
        // Keep both swatch targets and arm trajectories untouched. The two
        // readers see the arriving tray from different bearings, then confer.
        const bool West = Post == EShopPost::West;
        const double Tray = Pulse(Age - (West ? .47 : .21), .46, .76, .68);
        const double Peer = Pulse(Age - (West ? 2.21 : 2.50), .64, .79, .71);
        Pose.Attention = std::max(Tray, Peer);
        Pose.Azimuth = Mix(West ? 53. : 44., West ? 58. : -58., Ease(1.62, 2.85, Age));
        Pose.Pitch = Mix(12., 5., Ease(1.75, 2.72, Age));
        Pose.Nod = Nod(Age - (West ? 3.03 : 3.47));
        return Pose;
    }

public:
    void Observe(const FShopInput& Input, double Seconds)
    {
        if (!std::isfinite(Seconds) || Seconds < 0. || Seconds == Now)
            return;
        const bool Baseline = Now < 0. || Seconds < Now || Seconds - Now > 2.;
        const double Elapsed = Seconds - Now;
        if (Baseline)
            *this = FShopMotion{};
        Now = Seconds;
        bool Bound = false, Active = false;
        for (int I = 0; I < 3; ++I)
        {
            const auto& Bay = Input.Bays[I];
            if (!Baseline)
                WatchBay(Input, I);
            if (Valid(Bay) && !Complete(Bay))
            {
                Bound = true;
                Active |= Bay.Active;
            }
        }
        const auto& Sheet = Input.Paper;
        if (!Baseline)
            WatchPaper(Sheet);
        const bool Printing = Valid(Sheet) && Sheet.Active && !Sheet.Cut && !Complete(Sheet);
        auto Follow = [&](double& Current, double Goal, double Speed)
        { Current = Baseline ? Goal : Mix(Current, Goal, 1. - std::exp(-Speed * Elapsed)); };
        Follow(Working, Bound || Now - Handoff < 1.15 ? 1. : 0., 2.65);
        Follow(Depositing, Active ? 1. : 0., 3.1);
        Follow(Feeding, Printing ? 1. : 0., 3.);
        Follow(Arrival, Printing ? Ease(.69, .86, Sheet.Fraction) : Now - Trim < .72 ? 1. : 0., 4.);
        Previous = Input;
    }

    FShopPose Sample(EShopPost Post) const
    {
        if (Post == EShopPost::None || Now < 0.)
            return {};
        if (Post == EShopPost::Inspector || Post == EShopPost::Assistant || Post == EShopPost::Maker)
            return Model(Post);
        return Paper(Post);
    }
};
} // namespace CanopyMotion
