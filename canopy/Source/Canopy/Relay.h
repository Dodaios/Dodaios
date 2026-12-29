#pragma once
#include <algorithm>
#include <cmath>

namespace Neighborhood
{
inline double Ease(double A, double B, double X)
{
    const double T = std::clamp((X - A) / (B - A), 0., 1.);
    return T * T * (3. - 2. * T);
}

// Opposing lanes meet at the same stop every leg. Clock offsets belong to
// the stop rather than the walker, so both hands reach the parcel together.
struct Trip
{
    double Along, Step, Stride, Turn, Offer, Carry, Nod;
    int Count;
    bool HasParcel;
    int ParcelIndex;
};
inline Trip Schedule(double Time, double Length, int Pairs, int Index, int Direction)
{
    const double Leg = Length / (2. * Pairs);
    const int Count = 2 * int(std::round(Leg / 96.));
    const double Duration = Leg / 125. + 7.;
    const double Clock = Time + Duration - 6.;
    const int K = int(std::floor(Clock / Duration));
    const double T = Clock - K * Duration;
    const int Stop = 2 * Index + Direction * K;
    auto Delay = [Pairs](int I) { return .95 * std::sin(I * 3.141592653589793 * 5. / Pairs); };
    const double Here = Delay(Stop), Next = Delay(Stop + Direction);
    const double Begin = 5. + Here, End = Duration - 1.6 + Next;
    const double Span = End - Begin;
    const double U = std::clamp(T - Begin, 0., Span);
    const double Distance = U < 1. ? .5 * U * U : U > Span - 1. ? Span - 1. - .5 * (Span - U) * (Span - U) : U - .5;
    const double Step = Count * Distance / (Span - 1.);
    const double Turn = 1. - Ease(Begin - 1., Begin, T) + Ease(End, End + 1., T);
    const double Meeting = T - Here;
    const double Offer = Ease(1., 2., Meeting) * (1. - Ease(2.4, 3.55, Meeting));
    const bool Giving = (K % 2 == 0) == (Direction > 0);
    const double Accept = Ease(.68, 2., Meeting);
    const double Release = 1. - Ease(2.4, 3.75, Meeting);
    return {(Stop + Direction * Step / Count) * Leg,
            Step,
            Leg / Count,
            Turn,
            Offer,
            Giving ? Release : Accept,
            Ease(2.55, 2.88, Meeting) * (1. - Ease(2.88, 3.3, Meeting)),
            Count,
            Giving == (Meeting < 2.2),
            ((Index + (Direction > 0 ? (K + 1) / 2 : -K / 2)) % Pairs + Pairs) % Pairs};
}

struct Foot
{
    double Ahead, Lift;
};
inline Foot Plant(const Trip& Plan, int Side)
{
    // One planted interval and one swing per stride. Clamp the first and
    // last swing to a two-foot stance at each transfer.
    const double S = Plan.Step;
    const double From = 2. * std::floor((S - Side + .5) / 2.) + Side;
    const double A = std::max(0., From + .5), B = std::min(double(Plan.Count), From + 1.5);
    const double T = Ease(A, B, S);
    const double Start = std::max(0., From), Finish = std::min(double(Plan.Count), From + 2.);
    return {(Start + (Finish - Start) * T - S) * Plan.Stride, 42. * T * (1. - T)};
}
} // namespace Neighborhood
