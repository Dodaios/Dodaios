// Standalone C++20 test. Link with Source/Canopy/PrintPath.cpp and PrintContours.cpp.
#include "../Source/Canopy/PrintContours.h"
#include <cassert>
#include <cmath>
#include <iostream>

using namespace Canopy::Deposition;
namespace
{
constexpr Point Park{-140.9, -50.2, 159.925};
using Mesh = std::vector<Triangle>;

bool Near(double A, double B)
{
    return std::abs(A - B) < 1.e-7;
}
bool Same(Point A, Point B)
{
    return Near(A.X, B.X) && Near(A.Y, B.Y) && Near(A.Z, B.Z);
}

void Quad(Mesh& Faces, Point A, Point B, Point C, Point D)
{
    Faces.push_back({A, B, C});
    Faces.push_back({C, D, A});
}

void Walls(Mesh& Faces, Point Low, Point High)
{
    const Point Sides[] = {
        {Low.X, Low.Y, Low.Z}, {High.X, Low.Y, Low.Z}, {High.X, High.Y, Low.Z}, {Low.X, High.Y, Low.Z}};
    for (int I = 0; I < 4; ++I)
    {
        const auto A = Sides[I], B = Sides[(I + 1) % 4];
        Quad(Faces, A, B, {B.X, B.Y, High.Z}, {A.X, A.Y, High.Z});
    }
}

void Audit(const Path& Plan)
{
    assert(Plan.Duration >= 25. && Plan.Duration <= 115.);
    assert(!Plan.Layers.empty());
    const auto Begin = Plan.At(0.), End = Plan.At(1.);
    assert(Same(Begin.Tip, Park) && Begin.Cut < 0. && !Begin.Printing);
    assert(Same(End.Tip, Park) && End.Cut > Plan.Layers.back().Top && !End.Printing);
    assert(Begin.Settled == 0 && End.Settled == static_cast<int>(Plan.Layers.size()));
    assert(Same(Plan.At(-1.).Tip, Park) && Same(Plan.At(2.).Tip, Park));
    assert(Near(Plan.Steps.back().Time, Plan.Duration));
    double Cut = Begin.Cut;
    for (size_t I = 1; I < Plan.Steps.size(); ++I)
    {
        const auto A = Plan.Steps[I - 1], B = Plan.Steps[I];
        assert(B.Time > A.Time);
        const auto Sample = Plan.At((A.Time + B.Time) / (2. * Plan.Duration));
        assert(Sample.Printing == B.Printing && Sample.Settled == B.Layer);
        assert(Sample.Cut >= Cut);
        assert(Sample.Tip.Z >= Sample.Cut && Sample.Tip.Z <= Park.Z + 1.e-7);
        assert(std::abs(Sample.Tip.X) <= 152.0001 && std::abs(Sample.Tip.Y) <= 72.0001);
        Cut = Sample.Cut;
        if (B.Printing)
        {
            const auto& L = Plan.Layers[B.Layer];
            assert(Near(Sample.Tip.Z, L.Top + Gap));
            assert(Near(A.To.Z, B.To.Z));
            assert(Sample.Bead >= 0. && Sample.Bead <= 1.);
            // Interpolate the same UVs as the Strata shader. The growing
            // strand's leading edge must be directly below the nozzle.
            const double T = Plan.Stamp(L, static_cast<int>(I) - 1);
            const double F = (Sample.Bead - T) / (Plan.Stamp(L, static_cast<int>(I)) - T);
            assert(Near(Sample.Tip.X, A.To.X + F * (B.To.X - A.To.X)));
            assert(Near(Sample.Tip.Y, A.To.Y + F * (B.To.Y - A.To.Y)));
        }
        else if (!Near(A.To.X, B.To.X) || !Near(A.To.Y, B.To.Y))
        {
            assert(Near(A.To.Z, B.To.Z)); // lift before traversing a gap
            if (B.Layer < static_cast<int>(Plan.Layers.size()))
                assert(Sample.Tip.Z >= Plan.Layers[B.Layer].Top + Gap + .64);
        }
    }
    const auto Paused = Plan.At(.473);
    Plan.At(1.);
    Plan.At(0.);
    const auto Replayed = Plan.At(.473);
    assert(Same(Paused.Tip, Replayed.Tip) && Paused.Cut == Replayed.Cut);
    assert(Paused.Step == Replayed.Step && Paused.Bead == Replayed.Bead);
}

void Aperture()
{
    Mesh Faces;
    Walls(Faces, {-100., -50., 0.}, {100., 50., 30.});
    Walls(Faces, {-40., -18., 0.}, {40., 18., 30.});
    const auto Lines = Contours(Faces, 12., 14., false);
    assert(Lines.size() == 2);
    for (const auto& Loop : Lines)
        assert(Same(Loop.front(), Loop.back()));
    Path Plan;
    assert(Plan.Build(Faces, Park));
    Audit(Plan);
    for (size_t I = 1; I < Plan.Steps.size(); ++I)
    {
        if (!Plan.Steps[I].Printing)
            continue;
        const auto A = Plan.Steps[I - 1].To, B = Plan.Steps[I].To;
        for (int K = 0; K <= 12; ++K)
        {
            const double F = K / 12.;
            assert(std::abs(A.X + F * (B.X - A.X)) >= 40. || std::abs(A.Y + F * (B.Y - A.Y)) >= 18.);
        }
    }
}

void SlopedFace()
{
    const Mesh TriangleSoup{{{-10., -4., 0.}, {10., -4., 0.}, {0., 4., 12.}}};
    Path Plan;
    assert(Plan.Build(TriangleSoup, Park));
    Audit(Plan);
    for (const auto& L : Plan.Layers)
    {
        const double Fraction = (L.Bottom + L.Top) / 24.;
        assert(L.First == L.Last);
        for (int I : {L.First - 1, L.Last})
        {
            const auto& P = Plan.Steps[I].To;
            assert(Near(std::abs(P.X), 10. * (1. - Fraction)));
            assert(Near(P.Y, -4. + 8. * Fraction));
        }
    }
}

void Islands()
{
    Mesh Faces;
    Walls(Faces, {-152., -72., 0.}, {-75., 72., 148.});
    Walls(Faces, {75., -72., 0.}, {152., 72., 148.});
    Path Plan;
    assert(Plan.Build(Faces, Park));
    Audit(Plan);
    int Jumps = 0;
    for (size_t I = 1; I < Plan.Steps.size(); ++I)
        if (Plan.Steps[I - 1].To.X * Plan.Steps[I].To.X < 0.)
        {
            assert(!Plan.Steps[I].Printing);
            ++Jumps;
        }
    assert(Jumps >= static_cast<int>(Plan.Layers.size()));
}

void SheetsAndGaps()
{
    Mesh Faces;
    Quad(Faces, {-12., -6., 0.}, {12., -6., 0.}, {12., 6., 0.}, {-12., 6., 0.});
    const auto Lines = Contours(Faces, 0., 0., true);
    assert(Lines.size() == 1 && Lines[0].size() == 5); // no triangulation diagonal
    Path Plan;
    assert(Plan.Build(Faces, Park));
    assert(Plan.Layers.size() == 1);
    Audit(Plan);
    Walls(Faces, {-2., -2., 80.}, {2., 2., 81.});
    assert(Plan.Build(Faces, Park));
    Audit(Plan);
    for (const auto& L : Plan.Layers)
        assert(L.Top < 2. || L.Bottom > 78.);
    assert(!Plan.Build({}, Park));
    assert(Plan.Layers.empty() && Plan.Steps.empty() && Plan.Duration == 0.);
    Walls(Faces, {-1., -1., 0.}, {1., 1., 300.});
    assert(!Plan.Build(Faces, Park));
}
} // namespace

int main()
{
    Aperture();
    SlopedFace();
    Islands();
    SheetsAndGaps();
    std::cout << "Deposition checks passed.\n";
}
