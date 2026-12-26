#pragma once
#include <algorithm>
#include <cmath>

namespace Canopy
{
// All mechanisms share a seekable scene clock. The web advances one nozzle
// length between strokes, then holds still while the carriage deposits ink.
struct PressMotion
{
    static constexpr int Passes = 18;
    static constexpr double Period = .88;
    static constexpr double Cut = Period * Passes;
    static constexpr double Duration = 18.;
    double Feed = 1., Printed = 1., Sweep = 1., Direction = 0.;
    double X = -186., Cart = 0.;

    static double Ease(double Progress)
    {
        const double U = std::clamp(Progress, 0., 1.);
        return U * U * (3. - 2. * U);
    }

    static PressMotion At(double Fraction)
    {
        const double Seconds = std::clamp(Fraction, 0., 1.) * Duration;
        PressMotion Result;
        Result.Cart = 180. * (Ease((Seconds - Cut + 3.4) / 3.) - Ease((Seconds - Cut) / (Duration - Cut)));
        if (Seconds >= Cut)
            return Result;
        const double Stroke = Seconds / Period;
        const int Pass = std::min(int(Stroke), Passes - 1);
        const double Phase = Stroke - Pass;
        constexpr double Advance = .19;
        Result.Feed = (Pass + Ease(Phase / Advance)) / Passes;
        Result.Printed = double(Pass) / Passes;
        Result.Direction = Pass % 2 ? -1. : 1.;
        // Trapezoidal velocity keeps the nozzles at constant line speed
        // through the image, with short acceleration ramps in the margins.
        constexpr double Ramp = .095;
        const double U = std::clamp((Phase - Advance) / (1. - Advance), 0., 1.);
        const double Edge = std::min(U, 1. - U);
        const double Distance = (Edge < Ramp ? .5 * Edge * Edge / Ramp : Edge - .5 * Ramp) / (1. - Ramp);
        Result.Sweep = U < .5 ? Distance : 1. - Distance;
        Result.X = 186. * (2. * Result.Sweep - 1.) * Result.Direction;
        return Result;
    }
};
} // namespace Canopy
