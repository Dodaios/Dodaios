// Stand-alone CPU fixture for Art/walk_check.py. Compile as a shared library.
// It runs the shipping contact planner without starting an engine or a window.
#include "../Source/Canopy/WalkCycle.h"

namespace
{
struct Point
{
    double X, Y, Z;
    Point() = default;
    Point(double A, double B, double C) : X(A), Y(B), Z(C) {}
    Point operator+(Point P) const { return {X + P.X, Y + P.Y, Z + P.Z}; }
    Point operator-(Point P) const { return {X - P.X, Y - P.Y, Z - P.Z}; }
    Point operator*(double S) const { return {X * S, Y * S, Z * S}; }
    Point operator/(double S) const { return {X / S, Y / S, Z / S}; }
};
using Plan = CanopyMotion::TWalkPlan<Point>;
using Ray = double (*)(double, double, double);
} // namespace

extern "C"
#ifdef _WIN32
    __declspec(dllexport)
#endif
    int SampleWalk(const double* Marks, int Count, Ray Surface, double Increment, double* Out, int Capacity)
{
    std::vector<Point> Points;
    std::vector<double> Arc;
    double Length = 0.;
    for (int I = 0; I < Count; ++I)
    {
        const Point P(Marks[3 * I], Marks[3 * I + 1], Marks[3 * I + 2]);
        if (I)
        {
            const Point D = P - Points.back();
            Length += std::sqrt(D.X * D.X + D.Y * D.Y + D.Z * D.Z);
        }
        Points.push_back(P);
        Arc.push_back(Length);
    }
    Plan Route;
    Route.Build(Points.data(), Arc.data(), Count, [Surface](Point P) { return Surface(P.X, P.Y, P.Z); });
    const double Period = Route.PeriodCm();
    if (Period <= 0. || Increment <= 0.)
        return 0;
    const int Rows = 1 + static_cast<int>(std::ceil(Period / Increment));
    if (Rows > Capacity)
        return 0;
    for (int I = 0; I < Rows; ++I)
    {
        const double D = std::min(I * Increment, Period);
        const auto Sample = Route.Sample(D);
        *Out++ = D;
        for (auto P : {Sample.Origin, Sample.Forward})
        {
            *Out++ = P.X;
            *Out++ = P.Y;
            *Out++ = P.Z;
        }
        *Out++ = Sample.Phase;
        *Out++ = Sample.HipHeight;
        for (auto Foot : Sample.Feet)
        {
            *Out++ = Foot.Ankle.X;
            *Out++ = Foot.Ankle.Y;
            *Out++ = Foot.Ankle.Z;
            *Out++ = Foot.Yaw;
            *Out++ = Foot.Pitch;
        }
    }
    return Rows;
}
