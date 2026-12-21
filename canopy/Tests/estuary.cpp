#include "../Source/Canopy/Wake.h"
#include "../Source/Canopy/Relay.h"
#include <cassert>

using namespace Estuary;

static void Crossing()
{
    double Distance = 0., Speed = 0.;
    int Waiting = 0;
    for (int I = 0; I <= 5400; ++I)
    {
        const auto Boat = Sail(I * Wake::Dt, 270., 70.);
        const auto S = std::fmod(Boat.Meters, 270.);
        if (I)
        {
            assert(std::abs(Boat.Speed - Speed) <= .451 * Wake::Dt);
            const double Delta = std::remainder(S - Distance, 270.);
            assert(std::abs(Delta - .5 * (Boat.Speed + Speed) * Wake::Dt) < .0001);
        }
        if (Boat.Speed == 0.)
        {
            assert(std::abs(S - 70.) < 1.e-6);
            ++Waiting;
        }
        Speed = Boat.Speed;
        Distance = S;
    }
    assert(Waiting >= 319 && Waiting <= 321);
}

static void Waves()
{
    Wake W;
    double SideWave = 0., Lift = 0.;
    for (int I = 0; I <= 320; ++I)
    {
        const double Time = I * Wake::Dt;
        W.Step({2.7 * Time, 0., 1., 0., 2.7}, Time);
        Lift = std::max(Lift, std::abs(W.Heave.Value));
        assert(std::abs(W.Roll.Value) < .15 && std::abs(W.Pitch.Value) < .12);
        const int Bank = (24 - W.Bottom) * Wake::Size + 55 - W.Left;
        SideWave = std::max(SideWave, std::abs(double(W.Water.at(Bank).Height)));
    }
    assert(SideWave > .005 && Lift > .01);
    auto Air = [&](int Y) { return W.Water.at((Y - W.Bottom) * Wake::Size + 78 - W.Left).Air; };
    assert(Air(6) > .18 && Air(-6) > .18 && Air(0) < Air(6));
    const auto Before = Air(6);
    // A turn translates the local window. Foam stays in its world cell.
    W.Step({21.6, 0., 0., 1., 2.7}, 8. + Wake::Dt);
    assert(std::abs(Air(6) - Before) < .05);
    for (int I = 0; I < 400; ++I)
        W.Step({21.6, 0., 0., 1., 0.}, 8. + I * Wake::Dt);
    assert(Air(6) < .02);
    for (const auto& P : W.Water)
        assert(std::isfinite(P.Height) && std::abs(P.Height) < .35 && P.Air >= 0 && P.Air <= 1);
}

static void Bank()
{
    Bed Survey;
    for (int X = -40; X <= 40; X += 2)
        for (int Y = -40; Y <= 40; Y += 2)
            Survey.Sound(X, Y, float(4 - Y));
    assert(std::abs(Survey.At(.75, 3.8) - .2) < .0001);
    Wake W;
    W.Survey = &Survey;
    for (int I = 0; I < 200; ++I)
        W.Step({2.7 * I * Wake::Dt, 0., 1., 0., 2.7}, I * Wake::Dt);
    double Energy = 0.;
    for (int I = 0; I < Wake::Size * Wake::Size; ++I)
    {
        const auto& P = W.Water[I];
        if ((I / Wake::Size + W.Bottom) * Wake::Cell >= 4.)
            assert(P.Height == 0.f && P.Air == 0.f);
        else
            Energy += double(P.Height) * P.Height;
    }
    assert(Energy > 0.);
}

static void Exchange(int Pairs, double Length)
{
    using namespace Neighborhood;
    int Offers = 0;
    for (int T = 0; T < 5700; ++T)
    {
        int Parcels = 0;
        bool Seen[12]{};
        for (int I = 0; I < Pairs; ++I)
            for (int D : {-1, 1})
            {
                const auto Plan = Schedule(T / 60., Length, Pairs, I, D);
                Parcels += Plan.HasParcel;
                if (Plan.HasParcel)
                {
                    assert(!Seen[Plan.ParcelIndex]);
                    Seen[Plan.ParcelIndex] = true;
                }
                auto A = Plant(Plan, 0), B = Plant(Plan, 1);
                assert(std::abs(A.Ahead) < 34 && std::abs(B.Ahead) < 34);
                assert(A.Lift < .001 || B.Lift < .001);
                if (Plan.Offer > .999)
                {
                    assert(Plan.Turn == 1. && A.Lift == 0. && B.Lift == 0.);
                    int Partners = 0;
                    for (int J = 0; J < Pairs; ++J)
                    {
                        const auto Other = Schedule(T / 60., Length, Pairs, J, -D);
                        if (std::abs(std::remainder(Other.Along - Plan.Along, Length)) < .01 &&
                            Other.HasParcel != Plan.HasParcel && Other.Offer > .999)
                        {
                            assert(Plan.ParcelIndex == Other.ParcelIndex);
                            ++Partners;
                        }
                    }
                    assert(Partners == 1);
                    ++Offers;
                }
            }
        assert(Parcels == Pairs);
    }
    assert(Offers > 100);
}

static void Pilotage()
{
    Helm H;
    for (int I = 0; I < 6000; ++I)
    {
        const double Time = I * Wake::Dt;
        H.Step(Time, Wake::Dt, 370., 70., true, 1., 1.);
        assert(H.Trip.Speed <= 4. && H.Offset <= 2.2);
        if (std::abs(std::remainder(H.Trip.Meters - 70., 370.)) < 15.)
            assert(H.Offset == 0.);
        if (I % 40 == 0)
        {
            Helm Resume = H;
            Resume.Step(Time, Wake::Dt, 370., 70., false, 0., 0.);
            Resume.Step(Time + Wake::Dt, Wake::Dt, 370., 70., false, 0., 0.);
            assert(std::abs(std::remainder(Resume.Trip.Meters - H.Trip.Meters, 370.)) < .07);
        }
    }
    assert(H.Angle > 0. && H.Offset > 0.);
    for (int I = 0; I < 180; ++I)
        H.Step(I * Wake::Dt, Wake::Dt, 370., 70., true, -1., -1.);
    assert(H.Angle < 0. && H.Trip.Speed < 0.);
}

static void AnalogHelm()
{
    Helm H;
    for (int I = 0; I < 160; ++I)
        H.Step(I * Wake::Dt, Wake::Dt, 370., 70., true, -.6, .5, true);
    assert(std::abs(H.Trip.Speed - 2.) < .001);
    assert(std::abs(H.Handle - .5) < .001 && std::abs(H.Wheel + .6) < .001);
    assert(H.Charge < 1.);
    for (int I = 160; I < 320; ++I)
        H.Step(I * Wake::Dt, Wake::Dt, 370., 70., true, 0., -1., true);
    assert(std::abs(H.Trip.Speed + 1.2) < .001 && H.Handle < -.99 && std::abs(H.Wheel) < .001);
    for (int I = 320; I < 400; ++I)
        H.Step(I * Wake::Dt, Wake::Dt, 370., 70., true, 0., 0., true);
    assert(H.Trip.Speed == 0. && std::abs(H.Handle) < .001);
}

int main()
{
    Crossing();
    Pilotage();
    AnalogHelm();
    Waves();
    Bank();
    Exchange(12, 49200.);
    Exchange(7, 64600.);
}
