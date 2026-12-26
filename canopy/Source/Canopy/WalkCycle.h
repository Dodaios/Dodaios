#pragma once

#include <algorithm>
#include <array>
#include <cmath>
#include <vector>

// The exported walking marks are tread centres on stairs and samples of a
// continuous surface elsewhere. Plan both directions once in scene centimetres.
// The vector template also lets the CPU audit execute the same motion code.
namespace CanopyMotion
{
template <typename Vec> struct TWalkPose
{
    struct Foot
    {
        Vec Ankle; // Robot local, right-handed millimetres.
        double Yaw, Pitch;
    };
    Vec Origin, Forward;
    Foot Feet[2];
    double Phase, HipHeight;
};

template <typename Vec> class TWalkPlan
{
    static constexpr double Pi = 3.14159265358979323846;
    static constexpr double Lane = 32.;
    static constexpr double Step = 46.5;
    static constexpr double AnkleHeight = 9.5;
    static constexpr double SoleLead = 5.2;

    struct Contact
    {
        Vec Centre, Heading;
        double Pitch;
    };
    struct Key
    {
        Vec Position, Forward;
        Contact Plant;
        double Distance = 0., Span = 0., Drop = 0.;
        std::array<double, 9> Arc{}, Rate{};
    };
    std::vector<Key> Keys;
    double Length = 0.;

    static double Dot(const Vec& A, const Vec& B) { return A.X * B.X + A.Y * B.Y + A.Z * B.Z; }
    static double Size(const Vec& A) { return std::sqrt(Dot(A, A)); }
    static Vec Side(const Vec& D) { return Vec(D.Y, -D.X, 0.); }
    static Vec Flat(Vec D)
    {
        D.Z = 0.;
        return D / std::max(Size(D), 1.e-8);
    }
    static double Ease(double A, double B, double X)
    {
        const double U = std::clamp((X - A) / (B - A), 0., 1.);
        return U * U * (3. - 2. * U);
    }
    const Key& Get(int I) const
    {
        const int N = static_cast<int>(Keys.size());
        return Keys[(I + N) % N];
    }

    // The thin brass strips stand proud of the stone. On slopes fit a pitch
    // through the heel and toe first, then raise the rigid sole to its support.
    template <typename Surface> void Plant(Vec At, Vec D, int Grade, Surface& Height, double Stance = 10.2)
    {
        const double Sign = Keys.size() % 2 == 0 ? 1. : -1.;
        const Vec Lateral = Side(D);
        const double Yaw = Sign * (Grade ? 2. : 5.) * Pi / 180.;
        const Vec Heading = D * std::cos(Yaw) + Lateral * std::sin(Yaw);
        // Keep the entire toe (or heel on descent) behind the 26 mm lip of
        // the next higher tread. Flat steps balance directly above the ankle.
        Vec Sole = At + Lateral * (Stance * Sign) + D * (Grade ? -3.8 * Grade : SoleLead);
        const double Slope = Grade ? 0. : (Height(Sole + Heading * 10.) - Height(Sole - Heading * 10.)) / 20.;
        double Support = Sole.Z - 8.;
        // Cover the 17 mm transverse brass joints even at a glancing angle.
        // The raised stripes on the horizontal stair treads are twice as wide.
        const int Samples = Grade ? 4 : 12;
        const double Scale = 1. / std::sqrt(1. + Slope * Slope);
        for (int I = -Samples; I <= Samples; ++I)
        {
            // Follow the rounded contact patch of the rubber tread.
            const double Y = 11.2 * I / Samples;
            const double Half = std::min(5.15, 1.5 + 1.72 * (11.2 - std::abs(Y)));
            for (double Across : {-Half, 0., Half})
            {
                const double Along = Y * Scale;
                const Vec Point = Sole + Heading * Along + Side(Heading) * Across;
                Support = std::max(Support, Height(Point) - Slope * Along);
            }
        }
        // Sample both rings of the rounded sole. The upper rubber edge is
        // 3 mm above the contact patch and still catches a 4 mm brass strip.
        // Use the lower third of the bevel as support when a joint just
        // catches the edge between sampled vertices of the two rings.
        if (!Grade)
        {
            for (double Across : {-1., 1.})
                for (double Along : {-1., 1.})
                    for (const Vec& Q : {Vec(0., 11.3, 0.), Vec(2.99, 11.125, 0.), Vec(4.03, 10.59, 0.),
                                         Vec(4.71, 9.67, 0.), Vec(5.15, 8.27, 0.), Vec(0., 12.2, .3),
                                         Vec(3.43, 12.01, .3), Vec(4.61, 11.44, .3), Vec(5.39, 10.44, .3)})
                    {
                        const double Y = (Q.Y * Along - Q.Z * Slope) * Scale;
                        const Vec Point = Sole + Heading * Y + Side(Heading) * (Q.X * Across);
                        Support = std::max(Support, Height(Point) - Slope * Y - .35 * Q.Z / Scale);
                    }
        }
        // On an incline a horizontal joint can fall between longitudinal rays.
        Sole.Z = Support + .08 + .75 * std::abs(Slope);
        Keys.push_back({At, D, {Sole, Heading, std::atan(Slope)}});
    }

    // A leg clears one or two real edges per swing. On ascent it lifts before
    // moving forward. On descent the heel passes the edge before lowering.
    static Contact Swing(const Contact& Start, const Contact& Base, const Contact& End, double U)
    {
        const double First = Base.Centre.Z - Start.Centre.Z;
        const double Last = End.Centre.Z - Base.Centre.Z;
        const bool Up = First > 11. || Last > 11.;
        const bool Down = First < -11. || Last < -11.;
        const double Weight = Ease(Up ? .22 : 0., Down ? .78 : 1., U);
        const double Lift = std::sin(Pi * U);
        Vec Centre = Start.Centre + (End.Centre - Start.Centre) * Weight;
        if (Up)
            Centre.Z = Start.Centre.Z + First * Ease(0., .39, U) + Last * Ease(.16, .64, U);
        else if (Down)
            Centre.Z = Start.Centre.Z + First * Ease(.36, .84, U) + Last * Ease(.61, 1., U);
        // Clear the transverse joints during toe-off and heel strike, without
        // increasing the height at mid-swing or introducing contact velocity.
        Centre.Z += Lift * Lift * (7. + 6.5 * (1. - Lift * Lift));
        const Vec Heading = Flat(Start.Heading + (End.Heading - Start.Heading) * Weight);
        const double Roll = (Up || Down ? 2.5 : 8.) * Pi / 180. * std::sin(2. * Pi * U) * Lift;
        return {Centre, Heading, Start.Pitch + (End.Pitch - Start.Pitch) * Weight - Roll};
    }

    // Use arc length rather than chord fraction on bends. Invert the small
    // arc table with a cubic so the velocity stays continuous at cell edges.
    void Measure(int I)
    {
        Key& A = Keys[I];
        const auto& P = Get(I - 1);
        const auto& B = Get(I + 1);
        const auto& Q = Get(I + 2);
        const Vec V0 = (B.Position - P.Position) * (A.Span / (P.Span + A.Span));
        const Vec V1 = (Q.Position - A.Position) * (A.Span / (A.Span + B.Span));
        auto Speed = [&](double U)
        {
            return Size((B.Position - A.Position) * (6. * U * (1. - U)) + V0 * ((1. - U) * (1. - 3. * U)) +
                        V1 * (U * (3. * U - 2.)));
        };
        const double StepU = 1. / (A.Arc.size() - 1);
        A.Distance = Length;
        A.Rate[0] = Speed(0.);
        for (size_t J = 1; J < A.Arc.size(); ++J)
        {
            const double U = J * StepU;
            A.Rate[J] = Speed(U);
            A.Arc[J] = A.Arc[J - 1] + StepU / 6. * (A.Rate[J - 1] + 4. * Speed(U - .5 * StepU) + A.Rate[J]);
        }
        Length += A.Arc.back();
    }

    static double Parameter(const Key& K, double D)
    {
        const auto End = K.Arc.end() - 1;
        const auto Cell = std::upper_bound(K.Arc.begin() + 1, End, D) - K.Arc.begin() - 1;
        const double Span = K.Arc[Cell + 1] - K.Arc[Cell];
        const double U = (D - K.Arc[Cell]) / Span;
        return (Cell + Ease(0., 1., U)) / (K.Arc.size() - 1) +
               Span * U * (1. - U) * ((1. - U) / K.Rate[Cell] - U / K.Rate[Cell + 1]);
    }

public:
    double PeriodCm() const { return Length; }

    template <typename Surface> void Build(const Vec* Points, const double* Arc, int Count, Surface Height)
    {
        Keys.clear();
        Length = 0.;
        if (Count < 2 || Arc[Count - 1] < Step)
            return;
        auto At = [&](double S)
        {
            const int I = std::clamp(static_cast<int>(std::upper_bound(Arc, Arc + Count, S) - Arc), 1, Count - 1);
            const double U = std::clamp((S - Arc[I - 1]) / std::max(Arc[I] - Arc[I - 1], .001), 0., 1.);
            return Points[I - 1] + (Points[I] - Points[I - 1]) * U;
        };
        auto Riser = [&](int I)
        {
            if (I <= 0 || I >= Count)
                return 0;
            const double DZ = Points[I].Z - Points[I - 1].Z;
            // Do not mistake the shallow curved promenade for a flight.
            return std::abs(DZ) > 12. && std::abs(DZ) > .3 * (Arc[I] - Arc[I - 1]) ? (DZ > 0. ? 1 : -1) : 0;
        };
        struct Mark
        {
            Vec At, Forward;
            int Grade;
        };
        std::vector<Mark> Marks;
        int Previous = 0;
        for (int I = 0; I < Count; ++I)
        {
            const int Before = Riser(I), After = Riser(I + 1);
            const bool End = I == 0 || I == Count - 1;
            // The extra half-tread mark on the bottom floor is for the slope
            // of the route, not a second step immediately before turning.
            if (!End && ((!Before && !After) || Points[I].Z < 1.))
                continue;
            const double Run = Arc[I] - Arc[Previous];
            const int N = (I == Previous || Before) ? 1 : std::max(1, static_cast<int>(std::round(Run / Step)));
            for (int J = 1; J <= N; ++J)
            {
                const double S = Arc[Previous] + Run * J / N;
                const int Grade = J < N ? 0 : (Before ? Before : After);
                const double Radius = Grade || End ? 26. : 76.;
                const Vec D = Flat(At(S + Radius) - At(S - Radius));
                Vec P = At(S);
                // Round the square gallery junctions before offsetting the lanes.
                if (!Grade && !End && J != N)
                {
                    const double Width = std::min({Radius, S - Arc[Previous], Arc[I] - S});
                    const Vec Centre = (At(S - Width) + P * 2. + At(S + Width)) * .25;
                    P.X = Centre.X;
                    P.Y = Centre.Y;
                }
                Marks.push_back({P, D, Grade});
            }
            Previous = I;
        }
        // A semicircle on the level floor joins the lanes at either end.
        // There is no in-place heading flip or reverse playback of the feet.
        for (int Sign : {1, -1})
        {
            for (int J = 0; J < static_cast<int>(Marks.size()); ++J)
            {
                const int Index = Sign > 0 ? J : static_cast<int>(Marks.size()) - 1 - J;
                const auto& M = Marks[Index];
                const Vec Forward = M.Forward * Sign;
                double Stance = 10.2;
                if (!M.Grade && Index > 0 && Index + 1 < static_cast<int>(Marks.size()))
                {
                    const double Bend = 1. - Dot(Marks[Index - 1].Forward, Marks[Index + 1].Forward);
                    Stance += 4. * Ease(.08, .27, Bend);
                }
                Plant(M.At + Side(Forward) * Lane, Forward, M.Grade * Sign, Height, Stance);
            }
            const auto& M = Sign > 0 ? Marks.back() : Marks.front();
            const Vec Forward = M.Forward * Sign;
            for (int J = 1; J < 4; ++J)
            {
                const double A = Pi * J / 4.;
                const Vec D = Forward * std::cos(A) - Side(Forward) * std::sin(A);
                Plant(M.At + Side(D) * Lane, D, 0, Height);
            }
        }
        for (int I = 0; I < static_cast<int>(Keys.size()); ++I)
        {
            Key& K = Keys[I];
            K.Span = Size(Get(I + 1).Position - K.Position);
            const double Rise = std::max(std::abs(Get(I + 1).Position.Z - K.Position.Z),
                                         std::abs(K.Position.Z - Get(I - 1).Position.Z));
            K.Drop = .49 * Rise;
        }
        for (int I = 0; I < static_cast<int>(Keys.size()); ++I)
            Measure(I);
    }

    TWalkPose<Vec> Sample(double Travel) const
    {
        const double S = std::fmod(Travel, Length);
        const auto It =
            std::upper_bound(Keys.begin(), Keys.end(), S, [](double X, const Key& K) { return X < K.Distance; });
        const int I = static_cast<int>(It - Keys.begin()) - 1;
        const auto& A = Get(I);
        const auto& B = Get(I + 1);
        const double U = Parameter(A, S - A.Distance);
        const double T = Ease(0., 1., U);
        // Hermite interpolation in travelled distance keeps body and camera
        // velocity continuous over the breaks in grade, including the landings.
        auto Interpolate = [&](Vec Key::* Field)
        {
            const auto& P = Get(I - 1);
            const auto& Q = Get(I + 2);
            const Vec V0 = (B.*Field - P.*Field) / (P.Span + A.Span);
            const Vec V1 = (Q.*Field - A.*Field) / (A.Span + B.Span);
            return A.*Field + (B.*Field - A.*Field) * T + (V0 * (1. - U) - V1 * U) * (A.Span * U * (1. - U));
        };
        TWalkPose<Vec> Pose;
        Pose.Origin = Interpolate(&Key::Position);
        Pose.Forward = Flat(Interpolate(&Key::Forward));
        const double Here = A.Arc.back(), Prev = Get(I - 1).Arc.back(), Next = B.Arc.back();
        const double Beat = (S - A.Distance) / Here;
        Pose.Phase = .25 + .5 * ((I % 2) + Beat);
        const int Support = I + (Beat >= .5 ? 1 : 0);
        const double F =
            Beat < .5 ? (Prev + 2. * Here * Beat) / (Prev + Here) : Here * (2. * Beat - 1.) / (Here + Next);
        const Contact& Fixed = Get(Support).Plant;
        Contact Moving = Swing(Get(Support - 1).Plant, Fixed, Get(Support + 1).Plant, F);
        const Vec Lateral = Side(Pose.Forward);
        // Keep the outside shoe clear of the stance leg through tight bends.
        const double Outward = Support % 2 == 0 ? -1. : 1.;
        const double SideOffset = Outward * Dot(Moving.Centre - Pose.Origin, Lateral);
        const double Bend = Ease(0., .35, F) * Ease(0., .35, 1. - F);
        Moving.Centre = Moving.Centre + Lateral * (Outward * Bend * std::max(0., 11.5 - SideOffset));
        const double HipX = 1.6 * std::sin(2. * Pi * Pose.Phase);
        double HipZ = 90.6 - std::cos(4. * Pi * Pose.Phase) - (A.Drop + (B.Drop - A.Drop) * T);
        for (int J = 0; J < 2; ++J)
        {
            const Contact& C = J == Support % 2 ? Fixed : Moving;
            const double Cos = std::cos(C.Pitch), Sin = std::sin(C.Pitch);
            Vec P = C.Centre - Pose.Origin - C.Heading * (SoleLead * Cos + AnkleHeight * Sin);
            P.Z += AnkleHeight * Cos - SoleLead * Sin;
            const double X = Dot(P, Lateral), Y = Dot(P, Pose.Forward);
            const double Yaw = std::atan2(Dot(C.Heading, Lateral), Dot(C.Heading, Pose.Forward));
            Pose.Feet[J] = {Vec(10. * X, -10. * Y, 10. * P.Z), Yaw * 180. / Pi, -C.Pitch * 180. / Pi};
            // Lower the pelvis before a leg reaches its stop. A soft minimum
            // keeps both feet stationary through the transfer of weight.
            const double DX = X - HipX - (J == 0 ? 9.4 : -9.4);
            const double Limit = P.Z + std::sqrt(std::max(0., 83.8 * 83.8 - DX * DX - Y * Y));
            const double Gap = HipZ - Limit;
            HipZ -= .5 * (Gap + std::sqrt(Gap * Gap + .36));
        }
        Pose.HipHeight = 10. * HipZ;
        return Pose;
    }
};
} // namespace CanopyMotion
