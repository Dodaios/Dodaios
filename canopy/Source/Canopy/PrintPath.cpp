#include "PrintPath.h"
#include "PrintContours.h"
#include <algorithm>
#include <cmath>

namespace Canopy::Deposition
{
namespace
{
double Distance2(const Point& A, const Point& B)
{
    const double X = B.X - A.X, Y = B.Y - A.Y;
    return X * X + Y * Y;
}

bool Closed(const Stroke& Line)
{
    return Line.size() > 2 && Distance2(Line.front(), Line.back()) < 1.e-10;
}

// Alternate sparse infill on uncomplicated closed profiles. Pairing actual
// crossings leaves holes and disconnected islands free of stringing.
void Hatch(std::vector<Stroke>& Lines, bool Across, bool Skin)
{
    if (Lines.empty() || Lines.size() > 48 || !std::all_of(Lines.begin(), Lines.end(), Closed))
        return;
    const auto U = [Across](const Point& P) { return Across ? P.Y : P.X; };
    const auto V = [Across](const Point& P) { return Across ? P.X : P.Y; };
    double Low = V(Lines.front().front()), High = Low;
    for (const auto& Curve : Lines)
        for (const auto& P : Curve)
        {
            Low = std::min(Low, V(P));
            High = std::max(High, V(P));
        }
    const int Rows = std::min(Skin ? 8 : 2, static_cast<int>((High - Low) / (Skin ? 5. : 26.)));
    const size_t ContourCount = Lines.size();
    std::vector<double> Hits;
    for (int I = 0; I < Rows; ++I)
    {
        const double Row = Low + (I + .5) * (High - Low) / Rows;
        Hits.clear();
        for (size_t J = 0; J < ContourCount; ++J)
        {
            const auto& Curve = Lines[J];
            for (size_t K = 1; K < Curve.size(); ++K)
            {
                const auto& A = Curve[K - 1];
                const auto& B = Curve[K];
                if ((V(A) < Row) != (V(B) < Row))
                    Hits.push_back(U(A) + (U(B) - U(A)) * (Row - V(A)) / (V(B) - V(A)));
            }
        }
        std::sort(Hits.begin(), Hits.end());
        for (size_t J = 1; J < Hits.size(); J += 2)
        {
            if (Hits[J] - Hits[J - 1] < 4.)
                continue;
            const auto End = [Across, Row](double Q) { return Across ? Point{Row, Q} : Point{Q, Row}; };
            Lines.push_back({End(Hits[J - 1] + .7), End(Hits[J] - .7)});
        }
    }
}

void Order(std::vector<Stroke>& Lines, Point From)
{
    // Pathological open triangle soups can have thousands of islands. A
    // serpentine sweep and bounded nearest-neighbour search avoid quadratic
    // work. Closed loops can start at any vertex without leaving the shell.
    constexpr size_t Window = 48;
    if (Lines.size() > Window)
        std::sort(Lines.begin(), Lines.end(),
                  [](const Stroke& A, const Stroke& B)
                  {
                      const auto& P = A.front();
                      const auto& Q = B.front();
                      const int Row = static_cast<int>(std::floor(P.Y / 8.));
                      const int Other = static_cast<int>(std::floor(Q.Y / 8.));
                      return Row != Other ? Row < Other : ((Row & 1) ? P.X > Q.X : P.X < Q.X);
                  });
    for (size_t I = 0; I < Lines.size(); ++I)
    {
        size_t Nearest = I;
        double Best = 1.e20;
        for (size_t J = I; J < std::min(I + Window, Lines.size()); ++J)
        {
            const auto& S = Lines[J];
            const double D = std::min(Distance2(From, S.front()), Distance2(From, S.back()));
            if (D < Best)
            {
                Best = D;
                Nearest = J;
            }
        }
        std::swap(Lines[I], Lines[Nearest]);
        auto& S = Lines[I];
        if (Closed(S))
        {
            const auto Start = std::min_element(S.begin(), S.end() - 1, [From](const Point& A, const Point& B)
                                                { return Distance2(From, A) < Distance2(From, B); });
            std::rotate(S.begin(), Start, S.end() - 1);
            S.back() = S.front();
        }
        else if (Distance2(From, S.back()) < Distance2(From, S.front()))
            std::reverse(S.begin(), S.end());
        From = S.back();
    }
}

void Advance(std::vector<Move>& Steps, const Point& To, int Layer, bool Print)
{
    const auto& P = Steps.back().To;
    const double DZ = std::abs(To.Z - P.Z);
    const double Span = std::sqrt(Distance2(P, To));
    if (Span + DZ < 1.e-7)
        return;
    // Feed along connected contours at a common speed. Travel is faster in
    // XY, slower on the lift, with an acceleration allowance for short hops.
    const double Weight = Print ? Span : .62 * Span + 1.65 * DZ + .9;
    Steps.push_back({To, Steps.back().Time + Weight, Layer, Print});
}

void Transfer(std::vector<Move>& Steps, Point To, int Layer, double Ceiling)
{
    const auto Here = Steps.back().To;
    const double Span = std::sqrt(Distance2(Here, To));
    if (Span > .0001)
    {
        const double Lift = std::min(Ceiling, std::max(Here.Z, To.Z) + std::clamp(.06 * Span, .65, 3.4));
        Advance(Steps, {Here.X, Here.Y, Lift}, Layer, false);
        Advance(Steps, {To.X, To.Y, Lift}, Layer, false);
    }
    Advance(Steps, To, Layer, false);
}

// Continuous velocity on straight segments and arcs. Brake at sharp corners,
// and come to rest before lifting or switching between travel and deposition.
double Tangent(const std::vector<Move>& Steps, int I)
{
    if (I <= 0 || I + 1 >= static_cast<int>(Steps.size()) || !Steps[I].Printing || !Steps[I + 1].Printing)
        return 0.;
    const auto& A = Steps[I - 1].To;
    const auto& B = Steps[I].To;
    const auto& C = Steps[I + 1].To;
    const double Dot = (B.X - A.X) * (C.X - B.X) + (B.Y - A.Y) * (C.Y - B.Y);
    const double D = std::sqrt(Distance2(A, B) * Distance2(B, C));
    return std::clamp(Dot / std::max(D, 1.e-15), 0., 1.);
}
} // namespace

bool Path::Build(const std::vector<Triangle>& Faces, Point Park)
{
    Layers.clear();
    Steps.clear();
    Duration = 0.;
    double Height = 0.;
    for (const auto& T : Faces)
        Height = std::max({Height, T.A.Z, T.B.Z, T.C.Z});
    if (Faces.empty() || Height > HeightLimit + .001 || Height + Gap >= Park.Z)
        return false;
    const int Count = LayerCount(Faces, Height);
    Steps.push_back({Park, 0., 0, false});
    for (int K = 0; K < Count; ++K)
    {
        const double Low = Height * K / Count;
        const double High = Height * (K + 1) / Count;
        auto Lines = Contours(Faces, Low, High, Height < .001);
        if (Lines.empty())
            continue;
        Hatch(Lines, (K & 1) != 0, K == 0 || K + 1 == Count);
        Order(Lines, Steps.back().To);
        const int Layer = static_cast<int>(Layers.size());
        Pass L;
        L.Bottom = Low;
        L.Top = std::max(High, .04);
        for (const auto& Curve : Lines)
        {
            const auto Target = [&L](Point P) { return Point{P.X, P.Y, L.Top + Gap}; };
            Transfer(Steps, Target(Curve.front()), Layer, Park.Z);
            if (!L.First)
                L.First = static_cast<int>(Steps.size());
            for (size_t J = 1; J < Curve.size(); ++J)
                Advance(Steps, Target(Curve[J]), Layer, true);
        }
        L.Last = static_cast<int>(Steps.size()) - 1;
        Layers.push_back(L);
    }
    if (Layers.empty())
        return false;

    const int Final = static_cast<int>(Layers.size());
    const auto End = Steps.back().To;
    Advance(Steps, {End.X, End.Y, Park.Z}, Final, false);
    Advance(Steps, Park, Final, false);
    // Keep approach and retract legible even for dense files. Scale only the
    // middle of the job according to the actual total travel and feed lengths.
    const double Begin = Steps[Layers.front().First - 1].Time;
    const double Last = Steps[Layers.back().Last].Time;
    const double Finish = Steps.back().Time;
    Duration = std::clamp(3.2 + (Last - Begin) / 580., 25., 115.);
    for (auto& M : Steps)
    {
        if (M.Time <= Begin)
            M.Time = 1.7 * M.Time / Begin;
        else if (M.Time <= Last)
            M.Time = 1.7 + (Duration - 3.2) * (M.Time - Begin) / (Last - Begin);
        else
            M.Time = Duration - 1.5 + 1.5 * (M.Time - Last) / (Finish - Last);
    }
    return true;
}

double Path::Stamp(const Pass& Layer, int Step) const
{
    const double Begin = Steps[Layer.First - 1].Time;
    return (Steps[Step].Time - Begin) / (Steps[Layer.Last].Time - Begin);
}

Pose Path::At(double Fraction) const
{
    if (Layers.empty())
        return {};
    const double Time = std::clamp(Fraction, 0., 1.) * Duration;
    auto It = std::upper_bound(Steps.begin(), Steps.end(), Time, [](double T, const Move& M) { return T < M.Time; });
    if (It == Steps.end())
        It = Steps.end() - 1;
    const int I = static_cast<int>(It - Steps.begin());
    const auto& Prev = Steps[I - 1];
    const auto& A = Prev.To;
    const auto& B = It->To;
    const double U = std::clamp((Time - Prev.Time) / (It->Time - Prev.Time), 0., 1.);
    const double F =
        U * U * (3. - 2. * U) + U * (1. - U) * ((1. - U) * Tangent(Steps, I - 1) - U * Tangent(Steps, I));
    Pose Out;
    Out.Tip = {A.X + F * (B.X - A.X), A.Y + F * (B.Y - A.Y), A.Z + F * (B.Z - A.Z)};
    Out.Printing = It->Printing;
    Out.Step = I;
    Out.Settled = It->Layer;
    Out.Cut = It->Layer > 0 ? Layers[It->Layer - 1].Top : -.025;
    Out.Bead = -1.;
    if (It->Layer == static_cast<int>(Layers.size()))
        Out.Cut += .025;
    else if (const auto& L = Layers[It->Layer]; I >= L.First)
    {
        const double From = Stamp(L, I - 1);
        Out.Bead = From + F * (Stamp(L, I) - From);
    }
    return Out;
}
} // namespace Canopy::Deposition
