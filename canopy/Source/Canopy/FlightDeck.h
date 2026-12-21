#pragma once
#include "FlightDynamics.h"
#include "Kestrel.h"

namespace Kestrel
{
enum class Stage
{
    Shuttle,
    Waiting,
    Enter,
    Seated,
    Starting,
    Flying,
    Stopping,
    Exit,
    Lost
};
enum class Lens
{
    Seat,
    Cabin,
    Chase
};

// The shuttle yields its parked airframe to one pilot. The live manifest keeps
// updating while the flight is active and is reconciled on the next service tick.
struct FlightDeck
{
    Stage Mode = Stage::Shuttle;
    Lens View = Lens::Seat;
    FlightModel Body;
    double Age = 0., Pan = 0., Elevation = 0., Idle = 0.;
    static constexpr double Walk = 7.6;

    bool engaged() const { return Mode != Stage::Shuttle && Mode != Stage::Waiting; }
    bool interior() const { return Mode == Stage::Enter || Mode == Stage::Exit || View != Lens::Chase; }
    double route() const { return Mode == Stage::Enter ? Age : Mode == Stage::Exit ? Walk - Age : Walk; }
    void change(Stage next)
    {
        Mode = next;
        Age = 0.;
        Body.Keys = 0;
        Idle = 0.;
    }
    void select(Lens lens)
    {
        View = lens;
        Pan = Elevation = 0.;
    }
    void board()
    {
        if (Mode == Stage::Shuttle)
            change(Stage::Waiting);
    }
    void start()
    {
        if (Mode == Stage::Seated && Body.Fuel > 0.)
        {
            Body.Running = true;
            change(Stage::Starting);
        }
    }
    void stop()
    {
        if ((Mode == Stage::Flying || Mode == Stage::Starting) && !Body.Airborne)
        {
            Body.Running = false;
            change(Stage::Stopping);
        }
    }
    void disembark()
    {
        if (Mode == Stage::Seated)
        {
            select(Lens::Seat);
            change(Stage::Exit);
        }
    }
    void reset()
    {
        Body = FlightModel{};
        select(Lens::Seat);
        change(Stage::Seated);
    }
    void controls(int mask)
    {
        if (Mode == Stage::Flying)
        {
            Body.Keys = mask & 2047;
            Idle = 0.;
        }
    }
    template <class Terrain> Pose advance(double dt, bool docked, Terrain floor)
    {
        if (Mode == Stage::Waiting && docked)
        {
            Body = FlightModel{};
            change(Stage::Enter);
        }
        Pose pose;
        if (!engaged())
            return pose;
        Age += dt;
        Idle += dt;
        if (Idle > .36)
            Body.Keys = 0;
        if (Mode == Stage::Enter || Mode == Stage::Exit)
        {
            double t = route();
            double open = std::min(t, Walk - t);
            pose.Hatch = Ease(open / .82);
            pose.Ramp = Ease((open - .76) / .72);
            if (Age >= Walk)
                change(Mode == Stage::Enter ? Stage::Seated : Stage::Shuttle);
        }
        if (Mode == Stage::Starting || Mode == Stage::Flying || Mode == Stage::Stopping)
        {
            Body.advance(dt, floor);
            if (Body.Failure != FlightModel::Impact::None)
            {
                change(Stage::Lost);
                select(Lens::Chase);
            }
            else if (Mode == Stage::Starting && Body.Spool >= 1.)
                change(Stage::Flying);
            else if (Mode == Stage::Stopping && Body.Spool <= 0.)
                change(Stage::Seated);
        }
        pose.Tilt = 1. - Body.Tilt;
        pose.Altitude = Body.Pos.z;
        return pose;
    }
};
} // namespace Kestrel