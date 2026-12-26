#include "PrintContours.h"
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <utility>

namespace Canopy::Deposition
{
namespace
{
using Key = std::uint64_t;
struct Edge
{
    Point A, B;
    Key First, Last;
};

Key Weld(const Point& P)
{
    // Match seams split for normals or materials. Only the topology key is
    // quantised (10 microns); the tool uses the unsnapped intersection.
    const auto X = static_cast<std::uint32_t>(std::llround(P.X * 1000.));
    const auto Y = static_cast<std::uint32_t>(std::llround(P.Y * 1000.));
    return (Key(X) << 32) | Key(Y);
}

void Add(std::vector<Edge>& Lines, Point A, Point B)
{
    const auto First = Weld(A), Last = Weld(B);
    if (First < Last)
        Lines.push_back({A, B, First, Last});
    else if (First > Last)
        Lines.push_back({B, A, Last, First});
}

Point Intersect(const Point& A, const Point& B, double Z)
{
    const double F = (Z - A.Z) / (B.Z - A.Z);
    return {A.X + (B.X - A.X) * F, A.Y + (B.Y - A.Y) * F, Z};
}

void Slice(const std::vector<Triangle>& Faces, double Z, std::vector<Edge>& Lines)
{
    for (const auto& Face : Faces)
    {
        const auto& A = Face.A;
        const auto& B = Face.B;
        const auto& C = Face.C;
        // A vertex belongs to exactly one side. Each crossing triangle has
        // one isolated vertex and two guaranteed non-horizontal cut edges.
        const bool LowA = A.Z < Z, LowB = B.Z < Z, LowC = C.Z < Z;
        if (LowA != LowB)
            Add(Lines, Intersect(A, B, Z), LowA != LowC ? Intersect(A, C, Z) : Intersect(B, C, Z));
        else if (LowA != LowC)
            Add(Lines, Intersect(A, C, Z), Intersect(B, C, Z));
    }
}

// A horizontal sheet has no transverse intersection. Cancel its shared
// triangulation edges so the nozzle outlines the sheet and its holes.
void Sheet(const std::vector<Triangle>& Faces, double Z, std::vector<Edge>& Lines)
{
    for (const auto& F : Faces)
    {
        if (F.A.Z != Z || F.B.Z != Z || F.C.Z != Z)
            continue;
        Add(Lines, F.A, F.B);
        Add(Lines, F.B, F.C);
        Add(Lines, F.C, F.A);
    }
}

void Distinct(std::vector<Edge>& Lines, bool Planar)
{
    std::sort(Lines.begin(), Lines.end(),
              [](const Edge& L, const Edge& R) { return L.First == R.First ? L.Last < R.Last : L.First < R.First; });
    size_t Write = 0;
    for (size_t I = 0; I < Lines.size();)
    {
        size_t J = I + 1;
        while (J < Lines.size() && Lines[I].First == Lines[J].First && Lines[I].Last == Lines[J].Last)
            ++J;
        if (!Planar || (J - I) % 2)
            Lines[Write++] = Lines[I];
        I = J;
    }
    // A duplicated, double-sided sheet can cancel every edge.
    if (!Write && Planar && !Lines.empty())
        Distinct(Lines, false);
    else
        Lines.resize(Write);
}

std::vector<Stroke> Join(const std::vector<Edge>& Lines)
{
    // Pair endpoints once. Starting at unpaired ends first handles open
    // soups as well as closed CAD solids without repeatedly scanning the mesh.
    const int Count = static_cast<int>(Lines.size()) * 2;
    std::vector<std::pair<Key, int>> Ends;
    Ends.reserve(Count);
    for (int I = 0; I < Count; I += 2)
    {
        Ends.emplace_back(Lines[I / 2].First, I);
        Ends.emplace_back(Lines[I / 2].Last, I + 1);
    }
    std::sort(Ends.begin(), Ends.end());
    std::vector<int> Link(Count, -1);
    for (int I = 1; I < Count; ++I)
    {
        if (Ends[I - 1].first != Ends[I].first)
            continue;
        const int A = Ends[I - 1].second, B = Ends[I].second;
        Link[A] = B;
        Link[B] = A;
        ++I;
    }
    const auto Vertex = [&Lines](int I) { return (I & 1) ? Lines[I / 2].B : Lines[I / 2].A; };
    std::vector<bool> Used(Lines.size());
    std::vector<Stroke> Result;
    for (int Round = 0; Round < 2; ++Round)
        for (int I = 0; I < Count; ++I)
        {
            if (Used[I / 2] || (Round == 0 && Link[I] != -1))
                continue;
            auto& Strip = Result.emplace_back();
            Strip.push_back(Vertex(I));
            int End = I;
            while (End >= 0 && !Used[End / 2])
            {
                Used[End / 2] = true;
                Strip.push_back(Vertex(End ^ 1));
                End = Link[End ^ 1];
            }
            if (End == I)
                Strip.back() = Strip.front();
        }
    return Result;
}
} // namespace

int LayerCount(const std::vector<Triangle>& Faces, double Height)
{
    if (Height < .001)
        return 1;
    // The width of a horizontal cut through one triangle grows linearly
    // to the middle vertex then shrinks linearly to zero. Integrating gives
    // its contribution to mean contour length without running a trial slice.
    double Length = 0., Edges = 0.;
    for (const auto& F : Faces)
    {
        auto A = F.A, B = F.B, C = F.C;
        if (A.Z > B.Z)
            std::swap(A, B);
        if (B.Z > C.Z)
            std::swap(B, C);
        if (A.Z > B.Z)
            std::swap(A, B);
        if (C.Z <= A.Z)
            continue;
        const auto P = Intersect(A, C, B.Z);
        const double Portion = (C.Z - A.Z) / Height;
        Edges += Portion;
        Length += .5 * Portion * std::hypot(P.X - B.X, P.Y - B.Y);
    }
    const double Desired = std::clamp(std::ceil(Height / 1.15), 8., 72.);
    const double ByLength = std::max(8., std::round(35500. / std::max(Length, 1.)));
    const double ByWork = std::max(3., std::floor(330000. / std::max(Edges, 1.)));
    return static_cast<int>(std::min({Desired, ByLength, ByWork}));
}

std::vector<Stroke> Contours(const std::vector<Triangle>& Faces, double Bottom, double Top, bool Flat)
{
    std::vector<Edge> Lines;
    if (!Flat)
        Slice(Faces, (Bottom + Top) * .5, Lines);
    if (Lines.empty())
    {
        // Thin disconnected pieces may fit completely between two planes.
        // Probe the widest occupied subinterval before considering a sheet.
        double Widest = -1., Probe = Bottom;
        for (const auto& F : Faces)
        {
            const double Low = std::max(Bottom, std::min({F.A.Z, F.B.Z, F.C.Z}));
            const double High = std::min(Top, std::max({F.A.Z, F.B.Z, F.C.Z}));
            if (High < Low || High - Low <= Widest)
                continue;
            Widest = High - Low;
            Probe = (Low + High) * .5;
        }
        if (Widest < 0.)
            return {};
        Flat = Widest == 0.;
        if (Flat)
            Sheet(Faces, Probe, Lines);
        else
            Slice(Faces, Probe, Lines);
    }
    Distinct(Lines, Flat);
    return Join(Lines);
}
} // namespace Canopy::Deposition
