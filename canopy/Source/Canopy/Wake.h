#pragma once

#include <algorithm>
#include <cmath>
#include <vector>

namespace Estuary
{
// World metres, seconds. The material receives these same wave vectors and amplitudes.
struct Mode
{
    double X, Y, Amplitude;
    double Height(double X0, double Y0, double Time) const
    {
        return Amplitude * std::sin(X * X0 + Y * Y0 - std::sqrt(9.81 * std::hypot(X, Y)) * Time);
    }
};
inline constexpr Mode Sea[] = {{.47, .24, .061}, {-.34, .78, .033}, {1.38, -.46, .018}, {1.74, 1.53, .012}};
inline double Swell(double X, double Y, double Time)
{
    double H = 0.;
    for (const auto& Wave : Sea)
        H += Wave.Height(X, Y, Time);
    return H;
}

struct Hull
{
    double X, Y, FrontX, FrontY, Speed;
};

struct Passage
{
    double Meters, Speed;
};

inline Passage Sail(double Seconds, double Length, double Pier)
{
    constexpr double Cruise = 2.7, Ramp = 6., Hold = 8.;
    const double Run = Length / Cruise + Ramp;
    const double T = std::fmod(Seconds + (Length - Pier) / Cruise + Ramp * .5, Run + Hold);
    if (T >= Run)
        return {Pier, 0.};
    if (T < Ramp)
        return {Pier + Cruise * T * T / (2. * Ramp), Cruise * T / Ramp};
    if (T > Run - Ramp)
        return {Pier + Length - Cruise * (Run - T) * (Run - T) / (2. * Ramp), Cruise * (Run - T) / Ramp};
    return {Pier + Cruise * (T - Ramp * .5), Cruise};
}

// Pilot input is measured in simulated seconds. The surveyed channel narrows
// at the landing so even hard rudder cannot carry the bow through the pier.
struct Helm
{
    Passage Trip{};
    double Offset = 0., Angle = 0., Clock = 0.;
    bool Manual = false;
    double Charge = 1.;
    double Wheel = 0., Handle = 0.;

    void Step(double Time, double Dt, double Length, double Pier, bool Driving, double Rudder, double Throttle,
              bool SetSpeed = false)
    {
        if (!Manual)
            Trip = Sail(Time + Clock, Length, Pier);
        if (Driving)
        {
            if (SetSpeed)
            {
                const double Target = Throttle * (Throttle < 0. ? 1.2 : 4.);
                Trip.Speed += std::clamp(Target - Trip.Speed, -1.65 * Dt, 1.65 * Dt);
            }
            else
            {
                Trip.Speed = std::clamp(Trip.Speed + Throttle * Dt * 1.65, -1.2, 4.);
                if (Throttle == 0.)
                    Trip.Speed *= std::exp(-.65 * Dt);
            }
            Trip.Meters += Trip.Speed * Dt;
        }
        else if (Manual)
        {
            // Invert the acceleration and deceleration ramps to rejoin at the same position.
            const double D = std::fmod(std::fmod(Trip.Meters - Pier, Length) + Length, Length);
            double Phase = D / 2.7 + 3.;
            if (D < 8.1)
                Phase = std::sqrt(12. * D / 2.7);
            else if (Length - D < 8.1)
                Phase = Length / 2.7 + 6. - std::sqrt(12. * (Length - D) / 2.7);
            Clock = Phase + Length / 2.7 + 14. - (Length - Pier) / 2.7 - 3. - Time;
        }
        Manual = Driving;
        // A simulated electric pack recharges at rest and discharges with propulsive load.
        const double Load = std::abs(Trip.Speed) / 4.;
        Charge = std::clamp(Charge + Dt * (Load < .015 ? .003 : -Load * Load / 1800.), 0., 1.);
        const double Demand = Driving ? Throttle : Trip.Speed / 4.;
        Handle += (Demand - Handle) * (1. - std::exp(-12. * Dt));
        Wheel += ((Driving ? Rudder : 0.) - Wheel) * (1. - std::exp(-13. * Dt));
        const double Gap = std::abs(std::remainder(Trip.Meters - Pier, Length));
        const double Width = std::clamp((Gap - 15.) / 18., 0., 1.);
        const double Turn = Driving ? Rudder * Width * .42 : 0.;
        Angle += (Turn - Angle) * (1. - std::exp(-4. * Dt));
        Offset += std::sin(Angle) * Trip.Speed * Dt;
        if (!Driving)
            Offset *= std::exp(-Dt);
        Offset = std::clamp(Offset, -2.2 * Width, 2.2 * Width);
    }
};

struct Spring
{
    double Value = 0., Velocity = 0.;
    void Advance(double Target, double Frequency, double Dt)
    {
        Velocity += ((Target - Value) * Frequency * Frequency - 1.44 * Frequency * Velocity) * Dt;
        Value += Velocity * Dt;
    }
};

// The two-metre survey extends beyond the entire ferry circuit. Missing
// samples beyond the wet mesh are dry land.
struct Bed
{
    static constexpr int Radius = 96, Width = 2 * Radius + 1;
    std::vector<float> Depth = std::vector<float>(Width * Width);
    void Sound(double X, double Y, float Meters)
    {
        const int I = int(std::round(.5 * X)), J = int(std::round(.5 * Y));
        if (std::abs(I) <= Radius && std::abs(J) <= Radius && std::abs(X - 2. * I) < .001 &&
            std::abs(Y - 2. * J) < .001)
            Depth[(J + Radius) * Width + I + Radius] = Meters;
    }
    float At(double X, double Y) const
    {
        const double U = .5 * X + Radius, V = .5 * Y + Radius;
        if (U < 0 || U >= Width - 1 || V < 0 || V >= Width - 1)
            return 0.f;
        const int I = int(V) * Width + int(U);
        const float A = float(U - int(U)), B = float(V - int(V));
        return (1.f - B) * ((1.f - A) * Depth[I] + A * Depth[I + 1]) +
               B * ((1.f - A) * Depth[I + Width] + A * Depth[I + Width + 1]);
    }
};

// A translating window into a fixed world grid. The water stays behind when the
// boat turns. A compact pressure source drives a damped surface wave equation.
class Wake
{
public:
    static constexpr int Size = 224;
    static constexpr double Cell = .18, Dt = 1. / 40., HullOffset = 1.043;
    static constexpr float C2 = float((1.69 * Dt / Cell) * (1.69 * Dt / Cell));
    static_assert(2 * C2 < 1.f);
    struct Sample
    {
        float Height = 0.f, Previous = 0.f, Air = 0.f, DriftX = 0.f, DriftY = 0.f;
    };
    int Left = 0, Bottom = 0;
    Spring Heave, Pitch, Roll;
    const Bed* Survey = nullptr;
    std::vector<Sample> Water = std::vector<Sample>(Size * Size);

    void Step(const Hull& Boat, double Time)
    {
        Scroll(int(std::floor((Boat.X - 7. * Boat.FrontX) / Cell)) - Size / 2,
               int(std::floor((Boat.Y - 7. * Boat.FrontY) / Cell)) - Size / 2);
        // The hull is 7.9 m long. Apply pressure along both submerged strakes,
        // introduce air at the bows and in each propeller jet, then let it decay.
        std::fill(Pressure.begin(), Pressure.end(), 0.f);
        const float Speed = float(std::abs(Boat.Speed) / 2.7);
        const double Jet = Boat.Speed / 2.7;
        const int X0 = int(Boat.X / Cell - Left), Y0 = int(Boat.Y / Cell - Bottom);
        for (int Y = Y0 - 29; Y <= Y0 + 29; ++Y)
            for (int X = X0 - 29; X <= X0 + 29; ++X)
            {
                const double DX = (X + Left) * Cell - Boat.X, DY = (Y + Bottom) * Cell - Boat.Y;
                const double Along = DX * Boat.FrontX + DY * Boat.FrontY;
                const double Across = DX * Boat.FrontY - DY * Boat.FrontX;
                const double Side = std::abs(Across) - HullOffset;
                const double Body = Along * Along / 15.21 + Side * Side / .31;
                const int I = Y * Size + X;
                const double Section = std::max(0., 1. - Body);
                Pressure[I] = float(.34 * Section * Section);
                const double Bow =
                    Boat.Speed < 0.
                        ? 0.
                        : std::max(0., 1. - (Along - 2.72) * (Along - 2.72) - (Side - .31) * (Side - .31) / .16);
                const double Stern = std::max(0., 1. - (Along + 3.64) * (Along + 3.64) - Side * Side / .35);
                if (Stern > 0.)
                    Pressure[I] += float(.062 * Speed * Stern * std::sin(Time * 14. + 21. * Side));
                if (Bow + Stern > 0. && Speed > 0.)
                {
                    // Outboard water leaves the bow sideways. The narrower propeller
                    // jets go aft. Carry their horizontal momentum with the foam.
                    const double Pulse = std::sin(12.4 * Time + Across * 5.);
                    const double Out =
                        std::copysign(1., Across) * Speed * (Bow > 0. ? 1.24 + .32 * Pulse : .08 * Pulse);
                    auto& P = Water[I];
                    P.Air = std::max(P.Air, Speed * float((.92 * Bow + .71 * Stern) * (.85 + .15 * Pulse)));
                    P.DriftX = float(Out * Boat.FrontY - .58 * Jet * Stern * Boat.FrontX);
                    P.DriftY = float(-Out * Boat.FrontX - .58 * Jet * Stern * Boat.FrontY);
                }
            }
        std::fill(Next.begin(), Next.end(), Sample{});
        for (int I = Size + 1; I < Size * (Size - 1) - 1; ++I)
        {
            const auto& P = Water[I];
            Pressure[I] += P.Height;
            if (P.Air < .002f || I % Size < 2 || I % Size >= Size - 2 || I / Size < 2 || I / Size >= Size - 2)
                continue;
            const float X = P.DriftX * float(Dt / Cell), Y = P.DriftY * float(Dt / Cell);
            const auto Move = [&](int J, float Weight)
            {
                const float Amount = Weight * P.Air;
                Next[J].Air += Amount;
                Next[J].DriftX += Amount * P.DriftX;
                Next[J].DriftY += Amount * P.DriftY;
            };
            Move(I, 1.f - std::abs(X) - std::abs(Y));
            Move(I + (X < 0 ? -1 : 1), std::abs(X));
            Move(I + (Y < 0 ? -Size : Size), std::abs(Y));
        }
        for (int Y = 1; Y < Size - 1; ++Y)
            for (int X = 1; X < Size - 1; ++X)
            {
                const int I = Y * Size + X;
                const auto& P = Water[I];
                // Conservative flux between wet cells. In the shallows c^2=g*h,
                // capped at the speed of the dominant offshore wake mode.
                if (WaterSpeed[I] == 0.f)
                {
                    Next[I] = {};
                    continue;
                }
                const auto Flux = [&](int J)
                { return std::min(WaterSpeed[I], WaterSpeed[J]) * (Pressure[J] - Pressure[I]); };
                const float Lap = Flux(I - 1) + Flux(I + 1) + Flux(I - Size) + Flux(I + Size);
                const float Edge = float(std::min({X, Y, Size - 1 - X, Size - 1 - Y}));
                const float Sponge = std::max(0.f, 1.f - Edge / 15.f);
                const float Velocity = (.989f - .43f * Sponge * Sponge) * (P.Height - P.Previous) + Lap;
                const float Spread = Water[I - 1].Air + Water[I + 1].Air + Water[I - Size].Air + Water[I + Size].Air;
                const float Breaking = std::max(0.f, Velocity - .004f) * 4.7f;
                auto& Q = Next[I];
                Q.Height = std::clamp(P.Height + Velocity, -.34f, .34f);
                Q.Previous = P.Height;
                const float Drag = .99f / std::max(.001f, Q.Air);
                Q.DriftX *= Drag;
                Q.DriftY *= Drag;
                Q.Air = std::min(1.f, .945f * Q.Air + .010f * Spread + Breaking) * (1.f - Sponge);
            }
        Water.swap(Next);
        // The probes sample incident waves, not the hull's own pressure depression.
        double Lift = 0., Trim = 0., Heel = 0.;
        for (double S : {-1., 1.})
            for (double A : {-2.6, 0., 2.6})
            {
                const double H = Swell(Boat.X + Boat.FrontX * A + Boat.FrontY * S * HullOffset,
                                       Boat.Y + Boat.FrontY * A - Boat.FrontX * S * HullOffset, Time);
                Lift += H;
                Trim += A * H;
                Heel += S * H;
            }
        const double Turn = LastX * Boat.FrontY - LastY * Boat.FrontX;
        LastX = Boat.FrontX;
        LastY = Boat.FrontY;
        Heave.Advance(Lift / 6., 6., Dt);
        Pitch.Advance(Trim / (4. * 2.6 * 2.6) + .008 * Speed * Speed, 5., Dt);
        Roll.Advance(-Heel / (6. * HullOffset) + std::clamp(Turn * Boat.Speed / (Dt * 9.81), -.06, .06), 4.5, Dt);
    }

private:
    std::vector<Sample> Next = std::vector<Sample>(Size * Size);
    std::vector<float> Pressure = std::vector<float>(Size * Size);
    std::vector<float> WaterSpeed = std::vector<float>(Size * Size, C2);
    double LastX = 0., LastY = 0.;

    void Scroll(int X, int Y)
    {
        const int DX = X - Left, DY = Y - Bottom;
        if (!DX && !DY)
            return;
        Left = X;
        Bottom = Y;
        if (Survey)
            for (int J = 0; J < Size; ++J)
                for (int I = 0; I < Size; ++I)
                    WaterSpeed[J * Size + I] = std::clamp(
                        float(9.81 * Dt * Dt / (Cell * Cell)) * Survey->At((X + I) * Cell, (Y + J) * Cell), 0.f, C2);
        std::fill(Next.begin(), Next.end(), Sample{});
        const int Min = std::max(1, 1 - DX), Max = std::min(Size - 1, Size - 1 - DX);
        if (Min < Max)
            for (int Row = std::max(1, 1 - DY); Row < std::min(Size - 1, Size - 1 - DY); ++Row)
                std::copy_n(Water.begin() + (Row + DY) * Size + Min + DX, Max - Min, Next.begin() + Row * Size + Min);
        Water.swap(Next);
    }
};
} // namespace Estuary
