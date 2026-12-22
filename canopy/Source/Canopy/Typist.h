#pragma once

#include "DeskMotion.h"

#include <array>
#include <deque>
#include <string>
#include <utility>
#include <vector>

// One timeline per desk for the hands and the screens. A character appears in
// the editor or the shell at the moment a finger reaches its key, never on its
// own clock. Tempo follows measured operator times: about 0.4 s between mouse
// and keyboard, 0.5 to 1.1 s to point, and 0.08 to 0.2 s per key.
namespace CanopyMotion
{
using FText16 = std::u16string;

struct FKeyRef
{
    int Row = -1, Index = 0;
    bool operator==(const FKeyRef&) const = default;
};

struct FKeyCap
{
    double X = 0., Y = 0., Half = 0.;
};

struct FChord
{
    FKeyRef Key;
    // Fingers count from the index to the little finger. The thumb is 4.
    int Hand = 0, Finger = 0;
    bool Shift = false;
};

// The US layout of keyboard() in Art/stations_home.py, in seat millimetres.
// The operator faces -Y and the left hand is on +X.
struct FKeyboard
{
    static constexpr double Pitch = 18.8, Top = 768.;
    static constexpr FKeyRef LeftShift{1, 0}, RightShift{1, 11}, Enter{2, 12}, Tab{3, 0}, Backspace{4, 13},
        LeftCtrl{0, 0}, Space{0, 3};

    static const std::vector<double>& Widths(int Row)
    {
        static const auto Rows = []
        {
            auto Line = [](double First, int Letters, double Last)
            {
                std::vector<double> Out{First};
                Out.insert(Out.end(), Letters, 1.);
                Out.push_back(Last);
                return Out;
            };
            std::vector<double> Functions(14, 1.11);
            Functions.front() = 1.;
            Functions.back() = .68;
            return std::array<std::vector<double>, 6>{
                std::vector<double>{1.35, 1.35, 1.25, 6.20, 1.2, 1.2, 1.22, 1.23},
                Line(2.28, 10, 2.72),
                Line(1.78, 11, 2.22),
                Line(1.45, 12, 1.55),
                Line(1., 12, 2.),
                Functions};
        }();
        return Rows[Row];
    }

    static FKeyCap Cap(FKeyRef Key)
    {
        const auto& W = Widths(Key.Row);
        double Left = -201.5;
        for (int I = 0; I < Key.Index; ++I)
            Left += Pitch * W[I];
        const double Width = Pitch * W[Key.Index];
        const double Y = (Key.Row - 2.55) * 20.5 + (Key.Row == 5 ? 8. : 0.);
        // The desk turns the keyboard half a revolution to face the operator.
        return {-(Left + .5 * Width), -435. - Y, .5 * (Width - 2.5)};
    }

    static FChord Chord(FKeyRef Key, bool Shift = false)
    {
        // Columns line up over the finger rows. Negative values are left.
        static constexpr int Reach[13] = {-4, -4, -3, -2, -1, -1, 1, 1, 2, 3, 4, 4, 4};
        if (Key == Space)
            return {Key, 0, 4, Shift};
        const int Code = Reach[std::min(Key.Index, 12)];
        return {Key, Code < 0 ? 0 : 1, std::abs(Code) - 1, Shift};
    }

    static bool Find(char16_t C, FChord& Out)
    {
        static const std::u16string_view Plain[] = {u"zxcvbnm,./", u"asdfghjkl;'", u"qwertyuiop[]\\",
                                                    u"`1234567890-="};
        static const std::u16string_view Upper[] = {u"ZXCVBNM<>?", u"ASDFGHJKL:\"", u"QWERTYUIOP{}|",
                                                    u"~!@#$%^&*()_+"};
        if (C == u' ')
            Out = Chord(Space);
        else if (C == u'\n')
            Out = Chord(Enter);
        else if (C == u'\t')
            Out = Chord(Tab);
        else
        {
            for (int Row = 0; Row < 4; ++Row)
                for (bool Shift : {false, true})
                {
                    const auto At = (Shift ? Upper : Plain)[Row].find(C);
                    if (At == std::u16string_view::npos)
                        continue;
                    // Only the number row starts without a modifier key.
                    Out = Chord({Row + 1, int(At) + (Row < 3 ? 1 : 0)}, Shift);
                    return true;
                }
            return false;
        }
        return true;
    }
};

struct FStroke
{
    double At = 0., Hold = .05;
    FKeyRef Key;
    int Hand = 0, Finger = 0;
    double X = 0., Y = 0.;
};

struct FCurve
{
    std::vector<std::pair<double, double>> Keys;
    void Set(double From, double To, double Value)
    {
        Keys.emplace_back(From, Keys.empty() ? Value : Keys.back().second);
        Keys.emplace_back(std::max(From, To), Value);
    }
    double At(double T) const
    {
        if (Keys.empty())
            return 0.;
        for (size_t I = 1; I < Keys.size(); ++I)
            if (T < Keys[I].first)
            {
                const auto &A = Keys[I - 1], &B = Keys[I];
                return A.first < B.first ? A.second + (B.second - A.second) * DeskEase(A.first, B.first, T)
                                         : B.second;
            }
        return Keys.back().second;
    }
};

enum class EDeskStep
{
    Edit,
    Command,
    Find,
    Open
};

// An editor block and at most one replacement. Line 0 has no known number and
// -1 continues the block above it.
struct FHunk
{
    int Line = 0;
    FText16 Old, Text;
    int At = 0, Remove = 0;
    bool Drop = false;
    bool Changes() const { return Remove > 0 || !Text.empty(); }
};

struct FDeskItem
{
    std::string Id;
    EDeskStep Step = EDeskStep::Command;
    std::int64_t Stamp = 0;
    FText16 Text;
    std::vector<FHunk> Hunks;
    // Verified facts about an edited file, for its tab and status bar.
    std::string Encoding, Eol, Operation;
    bool Partial = true;
    // running, done, error, cancelled or unknown
    std::string State;
    bool HasExit = false;
    std::int64_t Exit = 0;
};

enum class EDeskSpot
{
    Editor,
    Terminal,
    Search,
    File
};

struct FDeskMove
{
    double From = 0., To = 0.;
    EDeskSpot Spot = EDeskSpot::Editor;
    int Hunk = 0, Offset = 0;
    // 1 click, 2 press before a drag, 3 release after it
    int Button = 0;
};

struct FDeskScript
{
    struct FReveal
    {
        double At;
        int Hunk, Count;
    };
    struct FGhost
    {
        double From, Until;
        int Hunk, End;
    };
    FDeskItem Item;
    double Start = 0., Blend = .32, Carry = 0., Commit = 0., End = 0.;
    std::vector<FStroke> Strokes[2];
    std::vector<FReveal> Reveals;
    std::vector<FGhost> Ghosts;
    std::vector<FDeskMove> Moves;
    std::vector<std::pair<double, double>> Clicks, Scrolls;
    FCurve Mouse, Gaze, PointerX, PointerY;
};

inline bool WordUnit(char16_t C)
{
    return (C >= u'0' && C <= u'9') || (C >= u'a' && C <= u'z') || (C >= u'A' && C <= u'Z') || C == u'_' || C >= 0x80;
}

// Retype only what changed, from one word boundary to the next.
inline FHunk Replacement(int Line, const FText16& Old, const FText16& New)
{
    const size_t Limit = std::min(Old.size(), New.size());
    size_t Head = 0, Tail = 0;
    while (Head < Limit && Old[Head] == New[Head])
        ++Head;
    while (Tail < Limit - Head && Old[Old.size() - 1 - Tail] == New[New.size() - 1 - Tail])
        ++Tail;
    while (Head > 0 && WordUnit(Old[Head - 1]) &&
           ((Head < Old.size() && WordUnit(Old[Head])) || (Head < New.size() && WordUnit(New[Head]))))
        --Head;
    while (Tail > 0 && WordUnit(Old[Old.size() - Tail]) &&
           ((Tail < Old.size() - Head && WordUnit(Old[Old.size() - Tail - 1])) ||
            (Tail < New.size() - Head && WordUnit(New[New.size() - Tail - 1]))))
        --Tail;
    // A line that becomes several is written to its end, not around a bracket.
    if (Tail > 0 && New.substr(Head, New.size() - Head - Tail).find(u'\n') != FText16::npos &&
        Old.substr(Old.size() - Tail).find(u'\n') == FText16::npos)
        Tail = 0;
    return {Line, Old, New.substr(Head, New.size() - Head - Tail), int(Head), int(Old.size() - Head - Tail)};
}

inline std::vector<FHunk> PatchHunks(const std::vector<FText16>& Rows, const std::vector<int>& Positions)
{
    std::vector<FHunk> Result;
    const bool Anchored = Positions.size() == Rows.size();
    for (size_t I = 0; I < Rows.size();)
    {
        FText16 Sides[2];
        int Count[2] = {}, First[2] = {}, Last[2] = {};
        for (; I < Rows.size() && !Rows[I].empty(); ++I)
        {
            const int Side = Rows[I][0] == u'+';
            const int Number = Anchored ? Positions[I] : 0;
            if ((!Side && Count[1]) || (Count[Side] && Number != (Last[Side] ? Last[Side] + 1 : 0)))
                break;
            if (Count[Side]++)
                Sides[Side] += u'\n';
            else
                First[Side] = Number;
            Last[Side] = Number;
            Sides[Side].append(Rows[I], 1);
        }
        if (!Count[0] && !Count[1])
            break;
        auto Next = Replacement(Count[1] ? First[1] : First[0], Sides[0], Sides[1]);
        Next.Drop = !Count[1];
        Result.push_back(std::move(Next));
    }
    return Result;
}

inline std::vector<FHunk> FileHunks(const std::vector<FText16>& Rows, int Offset, int Start, int End)
{
    auto Join = [&](int From, int To)
    {
        FText16 Out;
        for (int I = From; I < To; ++I)
            Out += (I > From ? u"\n" : u"") + Rows[I];
        return Out;
    };
    const int Total = int(Rows.size());
    std::vector<FHunk> Result;
    if (Start > 0)
        Result.push_back({Offset, Join(0, Start)});
    if (Start < End)
        Result.push_back({Start > 0 ? -1 : Offset, {}, Join(Start, End)});
    if (End < Total)
        Result.push_back({End > 0 ? -1 : Offset, Join(End, Total)});
    return Result;
}

// Hand geometry from Art/robots.py. The pads must land where a key is.
struct FTouch
{
    struct FPoint
    {
        double X, Y, Z;
    };

    // From the wrist to a pressed pad, with the wrist level over the keys.
    static FPoint Pad(int Hand, int Finger)
    {
        const double Sign = Hand ? -1. : 1.;
        const double Yaw = Sign * -11. * Degree;
        const auto P = Finger == 4 ? Thumb(Sign, 1.) : Straight(Sign, Finger);
        return {P.X * std::cos(Yaw) - P.Y * std::sin(Yaw), P.X * std::sin(Yaw) + P.Y * std::cos(Yaw), P.Z};
    }

    static void ThumbAngles(double Press, double Weight, double& Spread, double& Root, double& Tip)
    {
        Spread = 39. - 24. * Weight;
        Root = 17. + ThumbFlex() * Press * Weight;
        Tip = 8. + .6 * ThumbFlex() * Press * Weight;
    }

private:
    static constexpr double Degree = 3.14159265358979323846 / 180.;

    static FPoint Straight(double Sign, int Finger)
    {
        static constexpr double Root[4] = {-29., -9., 11., 30.};
        static constexpr double Links[4][3] = {{80., 35., 35.}, {83., 38., 38.}, {81., 35., 34.}, {76., 30., 29.}};
        const auto Bend = FDeskPose::Knuckles(Finger, 43. + FDeskPose::Travel, 1.);
        const auto& L = Links[Finger];
        const double A = 6. * Degree, B = A + Bend.Curl * Degree, C = B + Bend.Bend * Degree;
        const double R = Finger == 3 ? 7.85 : 8.65;
        auto Ring = [&](double Along, double Palm)
        {
            return FPoint{Sign * Root[Finger],
                          -(L[0] * std::cos(A) + L[1] * std::cos(B) + Along * std::cos(C)) + Palm * std::sin(C),
                          -(L[0] * std::sin(A) + L[1] * std::sin(B) + Along * std::sin(C)) - Palm * std::cos(C)};
        };
        const auto End = Ring(L[2], 2. + .56 * R), Rim = Ring(L[2] - 3.5, 3. + .81 * R);
        return End.Z < Rim.Z ? End : Rim;
    }

    static FPoint RotateX(FPoint P, double A)
    {
        A *= Degree;
        return {P.X, P.Y * std::cos(A) - P.Z * std::sin(A), P.Y * std::sin(A) + P.Z * std::cos(A)};
    }
    static FPoint RotateY(FPoint P, double A)
    {
        A *= Degree;
        return {P.X * std::cos(A) + P.Z * std::sin(A), P.Y, -P.X * std::sin(A) + P.Z * std::cos(A)};
    }
    static FPoint Add(FPoint A, FPoint B) { return {A.X + B.X, A.Y + B.Y, A.Z + B.Z}; }

    static FPoint ThumbAt(double Sign, double Flex)
    {
        // The root spreads by 15 degrees while the hand rests on the keys.
        auto Ring = [&](double Along, double Palm)
        {
            auto P = Add({0., 0., -34.}, RotateY(RotateX({0., Palm, -Along}, 8. + .6 * Flex), -21. * Sign));
            P = Add({-36. * Sign, 5., -34.}, RotateY(RotateX(P, 17. + Flex), 15. * Sign));
            return RotateX(P, -84.);
        };
        const auto End = Ring(34., 2. + .56 * 10.1), Rim = Ring(30.5, 3. + .81 * 10.1);
        return End.Z < Rim.Z ? End : Rim;
    }
    static double ThumbFlex()
    {
        static const double Flex = []
        {
            double Low = 0., High = 20.;
            for (int I = 0; I < 40; ++I)
            {
                const double Middle = .5 * (Low + High);
                (ThumbAt(1., Middle).Z > FKeyboard::Top + .6 - 819. ? Low : High) = Middle;
            }
            return High;
        }();
        return Flex;
    }
    static FPoint Thumb(double Sign, double Press) { return ThumbAt(Sign, ThumbFlex() * Press); }
};

class FDeskPlan
{
    struct FHand
    {
        double Free = -10., X = 0., Y = 0.;
    };
    FDeskScript& Out;
    FHand Hands[2];
    double Pace = 1.;
    unsigned Seed = 7;

    double Vary(double Value)
    {
        Seed = Seed * 1664525u + 1013904223u;
        return Value * (.80 + .40 * double(Seed >> 16 & 0xffff) / 65535.);
    }

    static double Aim(const FKeyCap& Cap, double Near)
    {
        const double Play = std::max(0., Cap.Half - 6.);
        return std::clamp(Near, Cap.X - Play, Cap.X + Play);
    }

    FStroke& Strike(FKeyRef Key, int Hand, int Finger, double Earliest)
    {
        const auto Cap = FKeyboard::Cap(Key);
        const auto Pad = FTouch::Pad(Hand, Finger);
        const auto Rest = Home(Hand);
        const double X = Aim(Cap, Rest.first + Pad.X) - Pad.X, Y = Cap.Y - Pad.Y;
        auto& State = Hands[Hand];
        // A wide reach needs time. Overlapping hands keep the tempo.
        const double Way = std::hypot(X - State.X, Y - State.Y);
        const double At = std::max(Earliest, State.Free + .026 + Way / 560.);
        State = {At + .05, X, Y};
        Out.Strokes[Hand].push_back({At, .05, Key, Hand, Finger, X, Y});
        return Out.Strokes[Hand].back();
    }

    double Combo(const FChord& C, double T)
    {
        int Hand = C.Hand;
        if (C.Finger == 4 && C.Key == FKeyboard::Space)
            Hand = Hands[0].Free <= Hands[1].Free ? 0 : 1;
        if (!C.Shift)
            return Strike(C.Key, Hand, C.Finger, T).At;
        // The opposite little finger holds Shift across the stroke.
        const int Other = 1 - Hand;
        const double Down = Strike(Other ? FKeyboard::RightShift : FKeyboard::LeftShift, Other, 3, T).At;
        const size_t Index = Out.Strokes[Other].size() - 1;
        const double At = Strike(C.Key, Hand, C.Finger, Down + .055).At;
        Out.Strokes[Other][Index].Hold = At + .045 - Down;
        Hands[Other].Free = At + .045;
        return At;
    }

    double Control(char16_t Letter, double T)
    {
        const double Down = Strike(FKeyboard::LeftCtrl, 0, 3, T).At;
        const size_t Index = Out.Strokes[0].size() - 1;
        FChord C;
        FKeyboard::Find(Letter, C);
        // A right index finger reaches over for S and V while Ctrl is held.
        const double At = Strike(C.Key, 1, 0, Down + .09).At;
        Out.Strokes[0][Index].Hold = At + .06 - Down;
        Hands[0].Free = At + .06;
        return At;
    }

public:
    static std::pair<double, double> Home(int Hand)
    {
        static const auto Points = []
        {
            std::array<std::pair<double, double>, 2> P;
            for (int H = 0; H < 2; ++H)
            {
                const auto Cap = FKeyboard::Cap({2, H ? 7 : 4});
                const auto Pad = FTouch::Pad(H, 0);
                P[H] = {Cap.X - Pad.X, Cap.Y - Pad.Y};
            }
            return P;
        }();
        return Points[Hand];
    }

    explicit FDeskPlan(FDeskScript& Script, double Tempo) : Out(Script), Pace(Tempo)
    {
        for (int H = 0; H < 2; ++H)
            Hands[H] = {-10., Home(H).first, Home(H).second};
        for (char C : Script.Item.Id)
            Seed = Seed * 31u + unsigned(C);
    }

    double ToKeys(double T)
    {
        Out.Mouse.Set(T, T + .40, 0.);
        Hands[1].Free = std::max(Hands[1].Free, T + .40);
        return T + .44;
    }

    double ToMouse(double T)
    {
        if (Out.Mouse.At(1e9) == 1.)
            return T;
        T = std::max(T, Hands[1].Free + .06);
        Out.Mouse.Set(T, T + .40, 1.);
        return T + .42;
    }

    // Nominal desktop pixels drive the hand. The page resolves the same spot
    // to its actual element, so the arrow is exact on screen.
    double Point(double T, FDeskMove Move)
    {
        double X = 2160., Y = 590.;
        if (Move.Spot == EDeskSpot::Editor)
        {
            int Row = 0, Column = 0;
            for (int H = 0; H <= Move.Hunk && H < int(Out.Item.Hunks.size()); ++H)
            {
                const auto& Text = Out.Item.Hunks[H].Old;
                const int Length = H < Move.Hunk ? int(Text.size()) : Move.Offset;
                for (int I = 0; I < Length; ++I)
                {
                    ++Column;
                    if (Text[I] == u'\n')
                        ++Row, Column = 0;
                }
                if (H < Move.Hunk)
                    ++Row, Column = 0;
            }
            X = 940. + 7.8 * std::min(Column, 110);
            Y = 130. + 19. * std::min(Row, 28);
        }
        else if (Move.Spot == EDeskSpot::Search)
            X = 2100., Y = 150.;
        else if (Move.Spot == EDeskSpot::File)
            X = 2040., Y = 205.;
        const double Way = std::hypot(X - Out.PointerX.At(1e9), Y - Out.PointerY.At(1e9));
        const double Time = Move.Button == 3 ? .22 + Way * .0011 : .30 + .16 * std::log2(1. + Way / 60.);
        Move.From = T;
        Move.To = T + Time * std::min(1., Pace + .15);
        Out.PointerX.Set(Move.From, Move.To, X);
        Out.PointerY.Set(Move.From, Move.To, Y);
        Out.Moves.push_back(Move);
        if (Move.Button == 1)
        {
            Out.Clicks.emplace_back(Move.To + .05, Move.To + .13);
            return Move.To + .20;
        }
        if (Move.Button == 2)
        {
            Out.Clicks.emplace_back(Move.To + .04, 0.);
            return Move.To + .10;
        }
        if (Move.Button == 3 && !Out.Clicks.empty())
            Out.Clicks.back().second = Move.To + .04;
        return Move.To + .12;
    }

    void Look(double T, double Side) { Out.Gaze.Set(T, T + .42, Side); }

    // Reveal counts are UTF-16 units of the inserted text.
    double Type(const FText16& Text, int Hunk, double T, bool Editor)
    {
        const int Size = int(Text.size());
        int Budget = Editor ? 300 : 200, LineStart = 0;
        auto Show = [&](double At, int Count) { Out.Reveals.push_back({At, Hunk, Count}); };
        for (int I = 0; I < Size;)
        {
            const char16_t C = Text[I];
            // Later lines of a long block are accepted from a suggestion.
            // The person sees the grey text, the Tab key and then the code.
            int LineEnd = I;
            while (LineEnd < Size && Text[LineEnd] != u'\n')
                ++LineEnd;
            if (Budget <= 0 && I - LineStart >= 3 && LineEnd - I >= 6 && C != u' ')
            {
                const double From = T;
                T = Strike(FKeyboard::Tab, 0, 3, T + Vary(.24 * Pace)).At;
                Out.Ghosts.push_back({From, T, Hunk, LineEnd});
                Show(T, LineEnd);
                I = LineEnd;
                T += Vary(.11 * Pace);
                continue;
            }
            FChord Key;
            if (!FKeyboard::Find(C, Key))
            {
                // Values outside the layout arrive from the clipboard.
                int End = I + 1;
                FChord Next;
                while (End < Size && Text[End] != u'\n' && !FKeyboard::Find(Text[End], Next))
                    ++End;
                T = Control(u'v', T + .05);
                Show(T, End);
                I = End;
                T += Vary(.16 * Pace);
                continue;
            }
            T = Combo(Key, T);
            --Budget;
            ++I;
            if (C == u'\n')
            {
                int Indent = I, Before = LineStart;
                while (Indent < Size && Text[Indent] == u' ')
                    ++Indent;
                while (Before < Size && Text[Before] == u' ')
                    ++Before;
                // The editor carries the indentation and opens a new block.
                const int Kept = Before - LineStart;
                const char16_t Opened = I > 1 ? Text[I - 2] : u' ';
                const bool Block = Opened == u'{' || Opened == u'(' || Opened == u'[' || Opened == u':';
                const int Free = !Editor ? 0 : Block ? Indent - I : std::min(Kept, Indent - I);
                LineStart = I;
                Show(T, I + Free);
                I += Free;
                T += Vary(.30 * Pace);
                if (Editor && I < Indent)
                {
                    T = Combo(FKeyboard::Chord(FKeyboard::Tab), T);
                    Show(T, Indent);
                    I = Indent;
                    T += Vary(.12 * Pace);
                }
                continue;
            }
            Show(T, I);
            // Runs within a word are quick. Symbols and new words are not.
            const bool Word = WordUnit(C);
            T += Vary((Word ? .086 : C == u' ' ? .115 : .150) * Pace);
        }
        return T;
    }

    double Key(FKeyRef Ref, double T) { return Combo(FKeyboard::Chord(Ref), T); }
    double Save(double T) { return Control(u's', T); }
};

class FTypist
{
    std::string Owner;
    std::vector<std::string> Seen;
    std::deque<FDeskItem> Queue;
    bool Busy = false;
    double PointerX = 1500., PointerY = 420.;
    double Last = -10.;
    int Focus = 0;

    static constexpr double Settle = .55;

    static int Panel(EDeskStep Step) { return Step == EDeskStep::Edit ? 1 : Step == EDeskStep::Command ? 2 : 3; }

    FDeskScript Compile(FDeskItem Item, double Clock, const FDeskPose& From) const
    {
        FDeskScript S;
        S.Item = std::move(Item);
        S.Start = Clock;
        // A growing queue makes the operator type faster, up to a professional
        // pace. The remaining steps stay readable.
        const double Tempo = Queue.empty() ? 1. : Queue.size() == 1 ? .82 : .66;
        S.Mouse.Set(0., 0., From.Mouse > .5 ? 1. : 0.);
        S.Gaze.Set(0., 0., From.Gaze);
        S.PointerX.Set(0., 0., PointerX);
        S.PointerY.Set(0., 0., PointerY);
        FDeskPlan Plan(S, Tempo);
        // Sitting up takes longer than a change of task.
        S.Blend = From.Reach < .5 ? .85 : .32;
        double T = S.Blend + .02;
        const int Next = Panel(S.Item.Step);
        if (S.Item.Step == EDeskStep::Edit)
        {
            Plan.Look(T - .2, 0.);
            bool Touched = false;
            for (int I = 0; I < int(S.Item.Hunks.size()); ++I)
            {
                const auto& H = S.Item.Hunks[I];
                if (!H.Changes())
                    continue;
                Touched = true;
                T = Plan.ToMouse(T);
                if (H.Remove > 0)
                {
                    T = Plan.Point(T, {0., 0., EDeskSpot::Editor, I, H.At, 2});
                    T = Plan.Point(T, {0., 0., EDeskSpot::Editor, I, H.At + H.Remove, 3});
                }
                else
                    T = Plan.Point(T, {0., 0., EDeskSpot::Editor, I, H.At, 1});
                T = Plan.ToKeys(T);
                if (H.Text.empty())
                {
                    T = Plan.Key(FKeyboard::Backspace, T);
                    S.Reveals.push_back({T, I, 0});
                    T += .2;
                }
                else
                {
                    // The first key replaces the selection.
                    T = Plan.Type(H.Text, I, T, true);
                }
                T += .15;
            }
            if (Touched)
                T = Plan.Save(T + .25);
            S.Commit = T;
            S.End = T + .35;
        }
        else if (S.Item.Step == EDeskStep::Open)
        {
            Plan.Look(T - .2, -1.);
            T = Plan.ToMouse(T);
            T = Plan.Point(T, {0., 0., EDeskSpot::File, 0, 0, 1});
            S.Clicks.emplace_back(T, T + .07);
            S.Commit = T + .07;
            Plan.Look(T + .25, 0.);
            // Reading starts with the wheel, not with the keyboard.
            T = Plan.Point(T + .15, {0., 0., EDeskSpot::Editor, 0, 0, 0});
            S.Scrolls.emplace_back(T + .1, T + 1.3);
            S.End = T + 1.45;
        }
        else
        {
            Plan.Look(T - .2, -1.);
            // Consecutive commands stay on the keyboard in the same shell.
            if (Focus != Next || From.Mouse > .5)
            {
                T = Plan.ToMouse(T);
                T = Plan.Point(T, {0., 0., Next == 2 ? EDeskSpot::Terminal : EDeskSpot::Search, 0, 0, 1});
                T = Plan.ToKeys(T);
            }
            T = Plan.Type(S.Item.Text, 0, T, false);
            S.Commit = Plan.Key(FKeyboard::Enter, T + .22);
            S.End = S.Commit + .45;
        }
        return S;
    }

    void Retire()
    {
        if (!Busy)
            return;
        Busy = false;
        PointerX = Script.PointerX.At(1e9);
        PointerY = Script.PointerY.At(1e9);
        Focus = Panel(Script.Item.Step);
        Last = Script.Start + Script.End;
        Record(Script.Item);
        if (Script.Item.Step == EDeskStep::Edit)
            Document = Script;
    }

    void Record(const FDeskItem& Item)
    {
        if (Item.Step == EDeskStep::Command)
        {
            Shell.push_back(Item);
            if (Shell.size() > 6)
                Shell.pop_front();
        }
        else if (Item.Step == EDeskStep::Find)
            Search = Item.Text;
        else if (Item.Step == EDeskStep::Open)
            Opened = Item.Text;
        else
        {
            Document = {};
            Document.Item = Item;
            Document.Start = -1e6;
        }
    }

public:
    // Read-only presentation. A new revision means the screens must refresh.
    FDeskScript Script, Document;
    std::deque<FDeskItem> Shell;
    FText16 Search, Opened;
    int Revision = 0;

    bool Active() const { return Busy; }
    size_t Waiting() const { return Queue.size(); }

    void Clear()
    {
        if (Owner.empty())
            return;
        FTypist Next;
        Next.Revision = Revision + 1;
        // Opaque identifiers only. No text survives, and nothing plays twice.
        Next.Seen = std::move(Seen);
        *this = std::move(Next);
    }

    void Observe(const std::string& Actor, std::vector<FDeskItem> Items, std::int64_t WallMs)
    {
        if (Actor.empty())
        {
            Clear();
            return;
        }
        const bool First = Actor != Owner;
        if (First)
        {
            Clear();
            Owner = Actor;
            ++Revision;
        }
        std::stable_sort(Items.begin(), Items.end(),
                         [](const FDeskItem& A, const FDeskItem& B) { return A.Stamp < B.Stamp; });
        for (size_t I = 0; I < Items.size(); ++I)
        {
            auto& Item = Items[I];
            if (std::find(Seen.begin(), Seen.end(), Item.Id) != Seen.end())
            {
                // Back at a desk that was out of view, the work is just there.
                if (First)
                    Record(Item);
                else
                    Result(Item);
                continue;
            }
            Seen.push_back(Item.Id);
            if (Seen.size() > 64)
                Seen.erase(Seen.begin());
            // A person who walks up joins the current work. Older steps are
            // already on the screen, and nothing is typed a second time.
            const bool Recent = WallMs - Item.Stamp < 60000 && I + 2 >= Items.size();
            if (First && !Recent && Item.State != "running")
            {
                Record(Item);
                ++Revision;
            }
            else
                // Nothing on the screens changes until its turn comes.
                Queue.push_back(std::move(Item));
        }
        // Far behind, finished commands go straight to the history.
        while (Queue.size() > 4)
        {
            auto Old = std::find_if(Queue.begin(), Queue.end(),
                                    [](const FDeskItem& Item) { return Item.Step != EDeskStep::Edit; });
            if (Old == Queue.end())
                Old = Queue.begin();
            Record(*Old);
            Queue.erase(Old);
            ++Revision;
        }
    }

    void Result(const FDeskItem& Item)
    {
        auto Apply = [&](FDeskItem& Known)
        {
            if (Known.Id != Item.Id || (Known.State == Item.State && Known.HasExit == Item.HasExit))
                return;
            Known.State = Item.State;
            Known.HasExit = Item.HasExit;
            Known.Exit = Item.Exit;
            ++Revision;
        };
        for (auto& Known : Queue)
            Apply(Known);
        for (auto& Known : Shell)
            Apply(Known);
        if (Busy)
            Apply(Script.Item);
    }

    void Advance(double Clock, const FDeskPose& Pose)
    {
        if (Busy && Clock >= Script.Start + Script.End)
        {
            Retire();
            ++Revision;
        }
        if (!Busy && !Queue.empty())
        {
            auto Item = std::move(Queue.front());
            Queue.pop_front();
            const double Carry = Share(Clock);
            Script = Compile(std::move(Item), Clock, Pose);
            Script.Carry = Carry;
            Busy = true;
            ++Revision;
        }
    }

    // How far the script has taken over from the ambient desk pose.
    double Share(double Clock) const
    {
        if (Busy)
            return Script.Carry + (1. - Script.Carry) * DeskEase(0., Script.Blend, Clock - Script.Start);
        return 1. - DeskEase(Settle, Settle + .7, Clock - Last);
    }

    // Every pressed key at this moment, including held modifiers.
    template <typename F> void Pressed(double Clock, F&& Visit) const
    {
        if (!Busy)
            return;
        const double T = Clock - Script.Start;
        for (const auto& Hand : Script.Strokes)
            for (const auto& Stroke : Hand)
                if (T >= Stroke.At - .012 && T < Stroke.At + Stroke.Hold)
                    Visit(Stroke);
    }

    FDeskPose Sample(FDeskPose Base, double Clock) const
    {
        // Generic key motion has no evidence behind it at a watched desk.
        if (!Owner.empty())
            Base.Strokes = 0.;
        const double T = Clock - Script.Start;
        const double Weight = Share(Clock);
        if (Weight <= 0.)
            return Base;
        FDeskPose P = Base;
        auto Mix = [Weight](double A, double B) { return A + (B - A) * Weight; };
        const double Mouse = Script.Mouse.At(T);
        P.Reach = Mix(Base.Reach, 1.);
        P.Mouse = Mix(Base.Mouse, Mouse);
        P.Gaze = Mix(Base.Gaze, Script.Gaze.At(T));
        const double Down = DeskEase(.50, 1., P.Reach);
        P.MouseX = -(Script.PointerX.At(T) - 1240.) / 1240. * 24. * Weight;
        P.MouseY = (Script.PointerY.At(T) - 360.) / 360. * 11. * Weight;
        for (const auto& [From, Until] : Script.Clicks)
            P.Click += DeskEase(From - .07, From - .03, T) * (1. - DeskEase(From - .03, From, T)) * -.55 +
                       DeskEase(From - .02, From, T) * (1. - DeskEase(Until, Until + .05, T)) * .20;
        for (const auto& [From, Until] : Script.Scrolls)
            if (T > From && T < Until)
                P.Wheel = -.35 * (.5 - .5 * std::cos((T - From) * 2. * 3.14159265358979 / .24));
        for (int H = 0; H < 2; ++H)
        {
            auto& Hand = P.Keys[H];
            Hand.Weight = Down * (H ? 1. - DeskEase(0., .55, P.Mouse) : 1.) * Weight;
            const auto Home = FDeskPlan::Home(H);
            double X = Home.first, Y = Home.second, Lift = 0.;
            const auto& List = Script.Strokes[H];
            const auto Next =
                std::upper_bound(List.begin(), List.end(), T, [](double At, const FStroke& S) { return At < S.At; });
            const FStroke* Before = Next == List.begin() ? nullptr : &*(Next - 1);
            const double Free = Before ? Before->At + Before->Hold : -10.;
            if (Before && T <= Free)
                X = Before->X, Y = Before->Y;
            else
            {
                double FromX = X, FromY = Y;
                const double Gap = Next == List.end() ? 10. : Next->At - .014 - Free;
                if (Before)
                {
                    const double Home0 = Gap < .75 ? 0. : DeskEase(Free, Free + .34, T);
                    FromX = Before->X + (Home.first - Before->X) * Home0;
                    FromY = Before->Y + (Home.second - Before->Y) * Home0;
                }
                X = FromX, Y = FromY;
                if (Next != List.end())
                {
                    const double Travel = std::min(Gap, .24);
                    const double U = DeskEase(Next->At - .014 - Travel, Next->At - .014, T);
                    X += (Next->X - FromX) * U;
                    Y += (Next->Y - FromY) * U;
                    Lift = std::min(6., .16 * std::hypot(Next->X - FromX, Next->Y - FromY)) * 4. * U * (1. - U);
                }
            }
            Hand.X = X;
            Hand.Y = Y;
            Hand.Lift = Lift;
            auto Finger = [&](const FStroke& S)
            {
                const double Press =
                    DeskEase(S.At - .040, S.At - .004, T) * (1. - DeskEase(S.At + S.Hold, S.At + S.Hold + .035, T));
                Hand.Press[S.Finger] = std::max(Hand.Press[S.Finger], Press);
            };
            if (Before)
                Finger(*Before);
            if (Next != List.end())
                Finger(*Next);
        }
        return P;
    }
};
} // namespace CanopyMotion
