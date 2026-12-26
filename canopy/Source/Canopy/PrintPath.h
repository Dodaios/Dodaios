#pragma once
#include <vector>

// The planner has no engine or renderer dependency. All coordinates are in
// centimetres relative to the top centre of the bed.
namespace Canopy::Deposition
{
constexpr double HeightLimit = 148.;
constexpr double Gap = .045; // 0.45 mm between outlet and fresh bead

struct Point
{
    double X = 0., Y = 0., Z = 0.;
};
struct Triangle
{
    Point A, B, C;
};
struct Move
{
    Point To;
    double Time = 0.;
    int Layer = -1;
    bool Printing = false;
};
struct Pass
{
    int First = 0, Last = 0;
    double Bottom = 0., Top = 0.;
};
struct Pose
{
    Point Tip;
    double Cut = 0., Bead = 0.;
    int Settled = 0, Step = 0;
    bool Printing = false;
};
struct Path
{
    std::vector<Move> Steps;
    std::vector<Pass> Layers;
    double Duration = 0.;
    bool Build(const std::vector<Triangle>& Faces, Point Park);
    Pose At(double Fraction) const;
    double Stamp(const Pass& Layer, int Step) const;
};
} // namespace Canopy::Deposition
