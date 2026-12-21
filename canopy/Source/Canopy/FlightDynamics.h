#pragma once
#include <algorithm>
#include <array>
#include <cmath>

namespace Kestrel
{
// SI units. Body +X points forward, +Y starboard, +Z up. Position is the
// displacement of the mass centre from its resting point on the apron.
struct Vec
{
    double x = 0, y = 0, z = 0;
    Vec operator+(Vec b) const { return {x + b.x, y + b.y, z + b.z}; }
    Vec operator-(Vec b) const { return {x - b.x, y - b.y, z - b.z}; }
    Vec operator*(double k) const { return {k * x, k * y, k * z}; }
    double dot(Vec b) const { return x * b.x + y * b.y + z * b.z; }
    Vec cross(Vec b) const { return {y * b.z - z * b.y, z * b.x - x * b.z, x * b.y - y * b.x}; }
    double length() const { return std::sqrt(dot(*this)); }
};

struct Attitude
{
    Vec v{0., 0., 1.};
    double w = 0.;
    Vec turn(Vec a) const { return a + v.cross(a * w + v.cross(a)) * 2.; }
    Vec local(Vec a) const { return a + v.cross(v.cross(a) - a * w) * 2.; }
    void integrate(Vec omega, double dt)
    {
        const Vec d = omega * (dt * .5);
        const Vec next = v + d * w + v.cross(d);
        w -= v.dot(d);
        const double inv = 1. / std::sqrt(next.dot(next) + w * w);
        v = next * inv;
        w *= inv;
    }
};

enum Control
{
    PowerUp = 1,
    PowerDown = 2,
    NoseDown = 4,
    NoseUp = 8,
    Left = 16,
    Right = 32,
    RudderLeft = 64,
    RudderRight = 128,
    Cruise = 256,
    Vertical = 512,
    Boost = 1024
};

struct FlightModel
{
    static constexpr double Step = 1. / 120., Gravity = 9.81, Mass = 3210., Rad = .017453292519943295;
    static constexpr double DeckRadius = 8.55;
    static constexpr Vec Mounts[] = {{2.57, -3.64, 0.}, {2.57, 3.64, 0.}, {-2.36, -5.57, 0.}, {-2.36, 5.57, 0.}};
    double RadiusLimit = 510.;
    Vec Pos, Vel, Omega, Wind;
    Attitude Q;
    std::array<double, 4> Fans{};
    double Collective = 0., Tilt = 0., Heat = 0., Fuel = 1., Time = 0., Debt = 0., Spool = 0., Airspeed = 0.,
           Alpha = 0.;
    bool Airborne = false, Stall = false, Boosting = false, Hot = false, Running = false;
    enum class Impact
    {
        None,
        Hard,
        Obstacle,
        Limit
    };
    Impact Failure = Impact::None;
    int Keys = 0;
    double pitch() const { return std::asin(std::clamp(Q.turn({1, 0, 0}).z, -1., 1.)); }
    double roll() const
    {
        const Vec up = Q.local({0, 0, 1});
        return std::atan2(-up.y, up.z);
    }
    double heading() const
    {
        const Vec f = Q.turn({1, 0, 0});
        return std::atan2(f.y, f.x);
    }
    double radius() const { return std::hypot(Pos.x, Pos.y); }
    int axis(int plus, int minus) const { return int(bool(Keys & plus)) - int(bool(Keys & minus)); }
    void fail(Impact reason)
    {
        Failure = reason;
        Running = Boosting = false;
        Keys = 0;
        Collective = Spool = 0.;
        Fans.fill(0.);
    }

    template <class Terrain> void advance(double dt, Terrain floor)
    {
        Debt += std::clamp(dt, 0., .35);
        while (Debt + 1.e-10 >= Step && Failure == Impact::None)
        {
            Debt -= Step;
            tick(floor);
        }
    }

    template <class Terrain> void tick(Terrain floor)
    {
        Time += Step;
        Spool = std::clamp(Spool + Step * (Running ? .24 : -.39), 0., 1.);
        if (!Airborne && !Running)
        {
            Collective = 0.;
            Tilt = 0.;
        }
        if (Running && Spool >= .99)
        {
            Collective = std::clamp(Collective + Step * .275 * axis(PowerUp, PowerDown), 0., 1.);
            Tilt = std::clamp(Tilt + Step * .25 * axis(Cruise, Vertical), 0., 1.);
        }
        if (Heat >= 1.)
            Hot = true;
        if (Heat < .33)
            Hot = false;
        Boosting = (Keys & Boost) && Running && Spool >= .99 && !Hot;
        Heat = std::clamp(Heat + Step * (Boosting ? .174 : -.081), 0., 1.);
        if (Running)
        {
            Fuel = std::max(0., Fuel - Step * (.00022 + .00114 * Collective + (Boosting ? .0024 : 0.)));
            if (Fuel == 0.)
                Running = false;
        }

        // Local gusts are continuous in time and space. Aerodynamic loads use
        // air-relative velocity, while instruments and landings use ground speed.
        Wind = {1.6 * std::sin(.43 * Time + .012 * Pos.y), 1.2 + 1.1 * std::sin(.68 * Time + .024 * Pos.x),
                .39 * std::sin(.92 * Time)};
        const Vec air = Q.local(Vel - Wind);
        Airspeed = air.length();
        const double rho = 1.225 * std::exp(-std::max(0., Pos.z) / 8500.);
        const double pressure = .5 * rho * air.x * std::max(air.x, 0.);
        Alpha = std::atan2(-air.z, std::max(air.x, 1.)) + 4. * Rad;
        const double excess = std::max(0., std::abs(Alpha) - 15. * Rad);
        const double cl = std::clamp(4.9 * Alpha, -1.16, 1.34) * std::exp(-5.4 * excess);
        Stall = air.x > 13. && std::abs(Alpha) > 16. * Rad;
        const double lift = pressure * 21.6 * cl;
        const double drag = pressure * 21.6 * (.031 + .072 * cl * cl + .53 * std::min(excess, 1.));
        const double pitchStick = axis(NoseUp, NoseDown), bankStick = axis(Right, Left),
                     pedal = axis(RudderRight, RudderLeft);
        const double wing = std::clamp(pressure / 1650., 0., 1.);
        const double tilt = Tilt * 90. * Rad;
        const double cushion = 1. + .096 * std::exp(-std::max(0., Pos.z) * .69) * std::cos(tilt);
        const double flow = std::atan2(air.z, std::max(1., air.x));
        Vec force = {-drag * std::cos(flow) - lift * std::sin(flow) - .5 * rho * 1.72 * air.x * std::abs(air.x),
                     -.5 * rho * 7.9 * air.y * std::abs(air.y) - wing * 620. * air.y,
                     lift * std::cos(flow) - drag * std::sin(flow) - .5 * rho * 11.4 * air.z * std::abs(air.z)};
        Vec torque{};
        for (int i = 0; i < 4; i++)
        {
            const auto arm = Mounts[i];
            const double side = arm.y > 0. ? 1. : -1.;
            const double end = arm.x > 0. ? 1. : -1.;
            // Trim the unequal lever arms about the centre of mass.
            const double mix = (end * .135 * pitchStick - side * .118 * bankStick - side * pedal * .08 * Tilt);
            const double target = Spool * (Collective * (end > 0. ? .9574 : 1.0426) + mix);
            Fans[i] += (std::clamp(target, 0., 1.09) - Fans[i]) * (1. - std::exp(-Step / .23));
            const double jet = Fans[i] * 12450. * (Boosting ? 1.32 : 1.) * (rho / 1.225);
            const double angle = tilt - side * pedal * .155 * (1. - Tilt);
            Vec load = {jet * std::sin(angle), 0., jet * std::cos(angle) * cushion};
            force = force + load;
            torque = torque + arm.cross(load);
        }
        const Vec accel = Q.turn(force) * (1. / Mass) - Vec{0, 0, Gravity};
        if (!Airborne)
        {
            if (accel.z <= .02 || !Running)
                return;
            Airborne = true;
        }

        // Control surfaces take over as the nacelles tilt. Rate damping does
        // not restore a level attitude: the pilot must counter-steer.
        torque =
            torque + Vec{-wing * 24600. * bankStick, -wing * 21800. * pitchStick + wing * 14900. * (Alpha - 4. * Rad),
                         wing * (16200. * pedal + 1160. * air.y)};
        const Vec inertia{20900., 23600., 35900.};
        const Vec momentum = {inertia.x * Omega.x, inertia.y * Omega.y, inertia.z * Omega.z};
        torque = torque - Omega.cross(momentum) - momentum * (.59 + 1.38 * Spool + .61 * wing);
        Omega = Omega + Vec{torque.x / inertia.x, torque.y / inertia.y, torque.z / inertia.z} * Step;
        Q.integrate(Omega, Step);
        Vel = Vel + accel * Step;
        Pos = Pos + Vel * Step;
        if (!std::isfinite(Pos.length()) || radius() > RadiusLimit || Pos.z > 360.)
        {
            fail(Impact::Limit);
            return;
        }
        // Check the nose, tail, hubs and keel against the district surface.
        for (Vec point :
             {Vec{0., 0., -1.18}, Vec{6.2, 0., -.5}, Vec{-6.4, 0., .47}, Mounts[0], Mounts[1], Mounts[2], Mounts[3]})
        {
            const auto q = Pos + Vec{0, 0, 1.77} + Q.turn(point);
            const double clearance = std::abs(point.y) > 3. ? 1.65 * std::cos(tilt) + .67 * std::sin(tilt) : 0.;
            if (q.z - clearance < floor(q.x, q.y) || (std::hypot(q.x, q.y) < DeckRadius && q.z < clearance - .02))
            {
                fail(Impact::Obstacle);
                return;
            }
        }
        if (Pos.z <= 0. && radius() <= DeckRadius)
        {
            if (-Vel.z > 2.25 || std::hypot(Vel.x, Vel.y) > 2.6 || std::abs(roll()) > 8. * Rad ||
                std::abs(pitch()) > 8. * Rad || radius() > 2.7 || Tilt > .17)
            {
                fail(Impact::Hard);
                return;
            }
            Pos.z = 0.;
            Vel = Omega = {};
            Airborne = false;
            const double h = heading() * .5;
            Q = {{0, 0, std::sin(h)}, std::cos(h)};
            Collective = std::min(Collective, .49);
            Fans.fill(Collective);
        }
    }
};
} // namespace Kestrel
