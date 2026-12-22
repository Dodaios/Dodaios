#include "../Source/Canopy/Kestrel.h"
#include <cassert>

using namespace Kestrel;
using Fleet = Service<int>;
using Phase = Fleet::Phase;

int main()
{
    Fleet held;
    held.Connected = true;
    held.Wanted = {1, 2, 3, 4, 5, 6, 7};
    held.Step(0.);
    held.Step(Flight);
    held.Step(Flight + held.Stop() + .1, true);
    assert(held.State == Phase::Parked && held.Here.size() == Seats);
    held.Step(60.);
    assert(held.State == Phase::Climb);
    held.Step(60. + Flight);
    assert(held.Cabin == Fleet::List{7});
    Fleet F;
    F.Step(5.);
    assert(F.State == Phase::Away);
    F.Connected = true;
    F.Wanted = {1, 1, 2, 3, 4, 5, 6, 7};
    auto Approach = F.Step(6.);
    assert(Approach.Along > 0. && Approach.Tilt == 0. && F.Cabin.size() == Seats);
    double Now = 6. + Flight;
    auto Landed = F.Step(Now);
    assert(Landed.Altitude == 0. && Landed.Tilt == 1. && Landed.Hatch == 0.);
    for (double T = 0.; T < F.Stop(); T += .05)
    {
        const auto P = F.Step(Now + T);
        assert(P.Altitude == 0. && !P.Boarding);
        for (double D : P.Walk)
            if (D > 0.)
                assert(P.Hatch == 1. && P.Ramp == 1. && D < Path);
        assert(P.Walk[0] == F.Step(Now + T).Walk[0]);
    }
    Now += F.Stop() + .01;
    F.Step(Now);
    assert(F.State == Phase::Climb && F.Here.size() == Seats);
    assert(F.Step(Now + 6.).Along < 0.);
    F.Step(Now += Flight + .01);
    assert(F.State == Phase::Landing && F.Cabin == Fleet::List{7});
    F.Step(Now += Flight + .01);
    F.Step(Now += F.Stop() + .01);
    assert(F.State == Phase::Parked && F.Here.size() == 7);

    F.Connected = false;
    F.Wanted.clear();
    F.Changed = true;
    F.Step(Now += 100.);
    assert(F.State == Phase::Parked && F.Here.size() == 7);
    F.Connected = true;
    F.Wanted = {7, 6, 5, 4, 3, 2, 1};
    F.Step(++Now);
    assert(F.State == Phase::Parked);
    F.Wanted = {2, 3, 4, 5, 6, 7, 8};
    F.Changed = true;
    F.Step(++Now);
    assert(F.State == Phase::Load && F.Cabin == Fleet::List{1});
    auto First = F.Step(Now + Doors + 1.);
    auto Last = F.Step(Now + Doors + Crossing - 1.);
    assert(First.Boarding && First.Walk[0] > Last.Walk[0] && Last.Walk[0] > 0.);
    F.Step(Now += F.Stop() + .01);
    assert(F.State == Phase::Climb && !Fleet::Has(F.Here, 1));
    F.Step(Now += Flight + .01);
    assert(F.Cabin == Fleet::List{8});
}
