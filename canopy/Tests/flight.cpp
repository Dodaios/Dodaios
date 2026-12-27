#include "../Source/Canopy/FlightDeck.h"
#include <cassert>
#include <cstdio>

using namespace Kestrel;
static double clearSky(double, double)
{
    return -18.;
}
static FlightModel launch(double dt)
{
    FlightModel f;
    f.Running = true;
    for (int i = 0; i < int(5. / dt); ++i)
        f.advance(dt, clearSky);
    f.Keys = PowerUp;
    for (int i = 0; i < int(2.5 / dt); ++i)
        f.advance(dt, clearSky);
    f.Keys = 0;
    for (int i = 0; i < int(3. / dt); ++i)
        f.advance(dt, clearSky);
    return f;
}
int main()
{
    auto a = launch(1. / 30.), b = launch(1. / 120.);
    assert(a.Airborne && a.Pos.z > 2.);
    assert((a.Pos - b.Pos).length() < 1.e-6);
    auto bank = a;
    bank.Keys = Right;
    bank.advance(.32, clearSky);
    bank.advance(.32, clearSky);
    assert(bank.roll() > .02 && bank.Vel.y < 0.);
    auto jet = a;
    jet.Keys = Boost | Cruise;
    for (int i = 0; i < 240; i++)
        jet.advance(1. / 60., clearSky);
    std::printf("Transition: H %.2f m V %.2f m/s pitch %.2f lift %.2f\n", jet.Pos.z, jet.Airspeed, jet.pitch(),
                jet.Alpha);
    assert(jet.Airborne && jet.Failure == FlightModel::Impact::None && jet.Airspeed > 30.);
    auto heat = a;
    heat.Keys = Boost;
    heat.RadiusLimit = 1500.;
    for (int i = 0; i < 355; i++)
        heat.advance(1. / 60., clearSky);
    assert(heat.Hot && !heat.Boosting && heat.Fuel < a.Fuel);
    auto stalled = a;
    stalled.Vel = {-36., 0., -23.};
    stalled.advance(.01, clearSky);
    assert(stalled.Stall);
    auto ride = a;
    ride.Pos = {100., 0., -.4};
    ride.advance(.02, clearSky);
    assert(ride.Airborne && ride.Failure == FlightModel::Impact::None);
    auto bound = a;
    bound.Pos.x = 511.;
    bound.advance(.01, clearSky);
    assert(bound.Failure == FlightModel::Impact::Limit);
    auto crash = a;
    crash.Vel.z = -10.;
    crash.Pos.z = .05;
    crash.advance(.05, clearSky);
    assert(crash.Failure == FlightModel::Impact::Hard);
    auto good = a;
    good.Pos.z = .04;
    good.Vel = {0., 0., -.5};
    good.advance(.15, clearSky);
    assert(!good.Airborne && good.Failure == FlightModel::Impact::None);
    auto strike = a;
    strike.advance(.01, [](double, double) { return 100.; });
    assert(strike.Failure == FlightModel::Impact::Obstacle);
    FlightDeck deck;
    deck.board();
    deck.advance(.1, false, clearSky);
    assert(!deck.engaged());
    auto door = deck.advance(.7, true, clearSky);
    assert(door.Hatch > .8 && door.Ramp == 0.);
    for (int i = 0; i < 76; ++i)
        deck.advance(.1, true, clearSky);
    assert(deck.Mode == Stage::Seated);
    deck.start();
    deck.advance(.1, true, clearSky);
    assert(deck.Mode == Stage::Starting && deck.Body.Spool < .1);
    for (int i = 0; i < 45; i++)
        deck.advance(.1, true, clearSky);
    assert(deck.Mode == Stage::Flying);
    deck.controls(PowerUp);
    for (int i = 0; i < 5; i++)
        deck.advance(.1, true, clearSky);
    assert(deck.Body.Keys == 0);
    deck.stop();
    for (int i = 0; i < 35; i++)
        deck.advance(.1, true, clearSky);
    deck.disembark();
    assert(deck.advance(3., true, clearSky).Ramp == 1.);
    deck.advance(5., true, clearSky);
    assert(deck.Mode == Stage::Shuttle);
}