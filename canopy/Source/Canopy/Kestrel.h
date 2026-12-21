#pragma once
#include <algorithm>
#include <cmath>
#include <vector>

namespace Kestrel
{
constexpr int Seats = 6;
constexpr double Flight = 7., Doors = 1.65, Interval = 1.6;
constexpr double Speed = .9765, Path = 8.64, Crossing = Path / Speed;

inline double Ease(double U)
{
    U = std::clamp(U, 0., 1.);
    return U * U * (3. - 2. * U);
}

struct Pose
{
    double Along = 0., Altitude = 0., Tilt = 1., Hatch = 0., Ramp = 0.;
    double Walk[Seats]{};
    bool Boarding = false;
};

// Only the latest connected roster, the people on site and one cabin are
// retained. Changes during a flight are reconciled on the next dispatch.
template <class Person> struct Service
{
    using List = std::vector<Person>;
    enum class Phase
    {
        Away,
        Landing,
        Unload,
        Parked,
        Load,
        Climb
    };
    Phase State = Phase::Away;
    List Wanted, Here, Cabin;
    double Start = 0.;
    bool Connected = false, Changed = false;

    static bool Has(const List& Group, const Person& P)
    {
        return std::find(Group.begin(), Group.end(), P) != Group.end();
    }

    void Change(Phase Next, double Now)
    {
        State = Next;
        Start = Now;
        Changed = true;
    }

    bool Manifest(const List& From, const List& Exclude)
    {
        Cabin.clear();
        for (const auto& P : From)
            if (!Has(Exclude, P) && !Has(Cabin, P))
            {
                Cabin.push_back(P);
                if (Cabin.size() == Seats)
                    break;
            }
        return !Cabin.empty();
    }

    double Stop() const { return 2. * Doors + Crossing + (Cabin.size() - 1.) * Interval; }

    Pose Step(double Now, bool HoldAtPad = false)
    {
        Pose P;
        if (State == Phase::Climb && Now - Start >= Flight)
            Change(Phase::Away, Now);
        if (State == Phase::Away && Connected)
        {
            Manifest(Wanted, Here);
            // Return empty to collect a departing team or stand by at the pad.
            Change(Phase::Landing, Now);
        }
        if (State == Phase::Landing && Now - Start >= Flight)
            Change(Cabin.empty() ? Phase::Parked : Phase::Unload, Now);
        if (State == Phase::Unload && Now - Start >= Stop())
        {
            Here.insert(Here.end(), Cabin.begin(), Cabin.end());
            Cabin.clear();
            Change(Phase::Parked, Now);
        }
        if (State == Phase::Parked && Connected && Changed && !HoldAtPad)
        {
            Changed = false;
            if (Manifest(Here, Wanted))
                Change(Phase::Load, Now);
            else if (std::any_of(Wanted.begin(), Wanted.end(), [&](const Person& A) { return !Has(Here, A); }))
                Change(Phase::Climb, Now);
        }
        if (State == Phase::Load && Now - Start >= Stop())
        {
            std::erase_if(Here, [&](const Person& A) { return Has(Cabin, A); });
            Cabin.clear();
            Change(Phase::Climb, Now);
        }
        const double Age = Now - Start;
        if (State == Phase::Landing || State == Phase::Climb)
        {
            const bool Landing = State == Phase::Landing;
            const double U = std::clamp((Landing ? Flight - Age : Age) / Flight, 0., 1.);
            const double Forward = std::max(0., (U - .39) / .61);
            P.Along = (Landing ? 1. : -1.) * 220. * Forward * Forward;
            P.Altitude = 39. * Ease(U) + 35. * U * U;
            P.Tilt = 1. - Ease((U - .29) / .42);
        }
        if (State == Phase::Load || State == Phase::Unload)
        {
            P.Boarding = State == Phase::Load;
            const double Open = std::min(Age, Stop() - Age);
            P.Hatch = Ease(Open / .85);
            P.Ramp = Ease((Open - .72) / .83);
            for (size_t I = 0; I < Cabin.size(); ++I)
            {
                const double T = (Age - Doors - I * Interval) / Crossing;
                if (T > 0. && T < 1.)
                    P.Walk[I] = Path * (P.Boarding ? 1. - T : T);
            }
        }
        return P;
    }
};
} // namespace Kestrel
