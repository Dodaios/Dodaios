// Standalone C++20. The text on a screen and the pad on a key share one clock.
#include "../Source/Canopy/Typist.h"
#include <cassert>
#include <iostream>

namespace
{
using namespace CanopyMotion;
constexpr std::int64_t Now = 1'800'000'000'000;
constexpr double Deg = 3.14159265358979323846 / 180.;

FDeskItem Command(std::string Id, FText16 Text, std::string State = "running", std::int64_t At = Now)
{
    FDeskItem Item{std::move(Id), EDeskStep::Command, At, std::move(Text)};
    Item.State = std::move(State);
    return Item;
}

FDeskItem Edit(std::string Id, std::vector<FHunk> Hunks, std::int64_t At = Now)
{
    return {std::move(Id), EDeskStep::Edit, At, u"app.py", u"app.py", std::move(Hunks)};
}

// Forward kinematics of a finger, from the same wrist and joints as the rig.
FTouch::FPoint Pad(const FDeskPose& P, int Side, int Finger, double T)
{
    static constexpr double Links[4][3] = {{80., 35., 35.}, {83., 38., 38.}, {81., 35., 34.}, {76., 30., 29.}};
    static constexpr double Roots[4] = {-29., -9., 11., 30.};
    const auto& L = Links[Finger];
    const auto W = P.Wrist(Side, T);
    const auto J = P.Finger(Side, Finger, T);
    const double A = 6. * Deg, B = A + J.Curl * Deg, C = B + J.Bend * Deg, R = Finger == 3 ? 7.85 : 8.65;
    auto Ring = [&](double Along, double Palm)
    {
        const double X = (Side ? -1. : 1.) * Roots[Finger];
        const double Y = -(L[0] * std::cos(A) + L[1] * std::cos(B) + Along * std::cos(C)) + Palm * std::sin(C);
        const double Z = -(L[0] * std::sin(A) + L[1] * std::sin(B) + Along * std::sin(C)) - Palm * std::cos(C);
        const double Yaw = W.Yaw * Deg;
        return FTouch::FPoint{W.X + X * std::cos(Yaw) - Y * std::sin(Yaw),
                              W.Y + X * std::sin(Yaw) + Y * std::cos(Yaw), W.Z + Z};
    };
    const auto End = Ring(L[2], 2. + .56 * R), Rim = Ring(L[2] - 3.5, 3. + .81 * R);
    return End.Z < Rim.Z ? End : Rim;
}

void Layout()
{
    // Every printable key has its own cap, its own finger and a free side.
    for (char16_t C = u' '; C < 127; ++C)
    {
        FChord Key;
        assert(FKeyboard::Find(C, Key));
        const auto Cap = FKeyboard::Cap(Key.Key);
        assert(Cap.X > -90. && Cap.X < 205. && Cap.Y > -495. && Cap.Y < -375.);
    }
    FChord F, J, One, Bang;
    assert(FKeyboard::Find(u'f', F) && F.Hand == 0 && F.Finger == 0);
    assert(FKeyboard::Find(u'j', J) && J.Hand == 1 && J.Finger == 0);
    assert(FKeyboard::Find(u'1', One) && FKeyboard::Find(u'!', Bang) && One.Key == Bang.Key && Bang.Shift);
    assert(FKeyboard::Cap(F.Key).X > FKeyboard::Cap(J.Key).X);
    assert(!FKeyboard::Find(u'\u4e2d', F));
}

// Replay a script and check each contact against the keyboard on the desk.
int Contacts(const FTypist& Desk)
{
    const auto& S = Desk.Script;
    int Count = 0;
    for (int Side = 0; Side < 2; ++Side)
        for (const auto& Stroke : S.Strokes[Side])
        {
            const double T = S.Start + Stroke.At + .01;
            const auto P = Desk.Sample({}, T);
            const auto Cap = FKeyboard::Cap(Stroke.Key);
            assert(P.Keys[Side].Weight > .999);
            assert(P.Keys[Side].Press[Stroke.Finger] > .99);
            if (Stroke.Finger < 4)
            {
                const auto Tip = Pad(P, Side, Stroke.Finger, T);
                assert(std::abs(Tip.Y - Cap.Y) < .3);
                assert(std::abs(Tip.X - Cap.X) <= Cap.Half);
                assert(Tip.Z > 768.2 && Tip.Z < 769.2);
                // Resting fingers hover. Only the key that is typed goes down.
                for (int Other = 0; Other < 4; ++Other)
                    if (P.Keys[Side].Press[Other] < .02)
                        assert(Pad(P, Side, Other, T).Z > 773.);
            }
            else
            {
                const auto Offset = FTouch::Pad(Side, 4);
                const auto W = P.Wrist(Side, T);
                assert(std::abs(W.X + Offset.X - Cap.X) <= Cap.Half && std::abs(W.Y + Offset.Y - Cap.Y) < .3);
                assert(std::abs(W.Z + Offset.Z - 768.6) < .3);
            }
            ++Count;
        }
    // No wrist teleports between keys, at any tempo.
    FDeskPose::FWrist Old[2];
    for (double T = S.Start; T < S.Start + S.End + 2.; T += .002)
    {
        const auto P = Desk.Sample({}, T);
        for (int Side = 0; Side < 2; ++Side)
        {
            const auto W = P.Wrist(Side, T);
            if (T > S.Start)
                assert(std::hypot(W.X - Old[Side].X, W.Y - Old[Side].Y) < 5.);
            Old[Side] = W;
        }
    }
    return Count;
}

FText16 Result(const FDeskScript& S, int Hunk, double At = 1e9)
{
    const auto& H = S.Item.Hunks[Hunk];
    int Count = -1;
    for (const auto& R : S.Reveals)
        if (R.Hunk == Hunk && R.At <= At)
        {
            assert(R.Count >= Count && R.Count <= int(H.Text.size()));
            Count = R.Count;
        }
    if (Count < 0)
        return H.Old;
    return H.Old.substr(0, H.At) + H.Text.substr(0, Count) + H.Old.substr(H.At + H.Remove);
}

void EachCharacterHasItsKey()
{
    FTypist Desk;
    const FText16 Text = u"git commit -m \"Fix #42: 100% done\" && npm run build";
    Desk.Observe("a", {Command("c1", Text)}, Now);
    Desk.Advance(5., {});
    assert(Desk.Active());
    const auto& S = Desk.Script;
    assert(S.Reveals.size() == Text.size());
    for (size_t I = 0; I < Text.size(); ++I)
    {
        FChord Key;
        assert(FKeyboard::Find(Text[I], Key));
        assert(S.Reveals[I].Count == int(I) + 1);
        bool Found = false, Held = false;
        Desk.Pressed(S.Start + S.Reveals[I].At + .001,
                     [&](const FStroke& Stroke)
                     {
                         Found |= Stroke.Key == Key.Key;
                         Held |= Stroke.Key == FKeyboard::LeftShift || Stroke.Key == FKeyboard::RightShift;
                     });
        assert(Found && Held == Key.Shift);
    }
    assert(S.Commit > S.Reveals.back().At);
    assert(Contacts(Desk) > int(Text.size()));
    // A skilled person, neither a machine nor a beginner.
    const double Rate = Text.size() / (S.Reveals.back().At - S.Reveals.front().At);
    assert(Rate > 4.5 && Rate < 13.);
    // The shell receives a click before the first key.
    assert(S.Moves.size() == 1 && S.Moves[0].Spot == EDeskSpot::Terminal && S.Moves[0].To < S.Reveals[0].At - .4);
}

void EditsRetypeTheDifference()
{
    FHunk Gone = Replacement(40, u"    log(total)", {});
    Gone.Drop = true;
    const std::vector<FHunk> Hunks{Replacement(12, u"    total = count(rows)", u"    total = measure(rows)"), Gone};
    assert(Hunks[0].Text == u"measure" && Hunks[0].Remove == 5);
    assert(Hunks[1].Text.empty() && Hunks[1].Remove > 0);
    const auto Split = Replacement(0, u"    write(dump(x))", u"    open()\n    close(x)");
    assert(Split.At == 4 && Split.Remove == 14 && Split.Text.back() == u')');
    FTypist Desk;
    Desk.Observe("a", {Edit("e1", Hunks)}, Now);
    Desk.Advance(0., {});
    assert(Result(Desk.Script, 0) == u"    total = measure(rows)");
    assert(Result(Desk.Script, 1).empty());
    assert(Result(Desk.Script, 0, 0.) == u"    total = count(rows)");
    Contacts(Desk);
    int Drags = 0;
    for (const auto& Move : Desk.Script.Moves)
        Drags += Move.Button == 2;
    assert(Drags == 2);
}

void LongBlocksStayReadable()
{
    FText16 Text;
    for (int I = 0; I < 26; ++I)
        Text += (I ? u"\n        " : u"def load():\n        ") + FText16(u"value = store.read(name) \u4e2d\u6587");
    FTypist Desk;
    Desk.Observe("a", {Edit("e", {{1, {}, Text}})}, Now);
    Desk.Advance(0., {});
    assert(Result(Desk.Script, 0) == Text);
    assert(!Desk.Script.Ghosts.empty() && Desk.Script.End < 75.);
    // A suggestion is accepted exactly when Tab goes down.
    for (const auto& Ghost : Desk.Script.Ghosts)
    {
        bool Tab = false;
        Desk.Pressed(Desk.Script.Start + Ghost.Until + .001,
                     [&](const FStroke& S) { Tab |= S.Key == FKeyboard::Tab; });
        assert(Tab && Ghost.From < Ghost.Until);
    }
    Contacts(Desk);
}

void Queueing()
{
    FTypist Desk;
    // Walking up joins the newest work. The history is already on the screen.
    Desk.Observe("a",
                 {Command("1", u"old", "done", Now - 90000), Command("2", u"ls", "done", Now - 9000),
                  Command("3", u"npm test", "running", Now - 4000)},
                 Now);
    assert(Desk.Shell.size() == 1 && Desk.Waiting() == 2);
    double T = 0.;
    Desk.Advance(T, {});
    assert(Desk.Script.Item.Id == "2");
    T += Desk.Script.End;
    Desk.Advance(T, Desk.Sample({}, T));
    assert(Desk.Script.Item.Id == "3" && Desk.Shell.back().Id == "2");
    // The same shell has the focus and both hands are on the keys.
    assert(Desk.Script.Moves.empty());
    Contacts(Desk);
    const int Before = Desk.Revision;
    Desk.Observe("a", {Command("3", u"npm test", "done", Now - 4000)}, Now);
    assert(Desk.Script.Item.State == "done" && Desk.Revision == Before + 1);
    Desk.Observe("a", {Command("3", u"npm test", "done", Now - 4000)}, Now);
    assert(Desk.Revision == Before + 1 && Desk.Waiting() == 0);
    // Far behind, commands are skipped before any edit is.
    std::vector<FDeskItem> Burst{Edit("e", {{1, {}, u"x"}}, Now + 1)};
    for (int I = 0; I < 7; ++I)
        Burst.push_back(Command("b" + std::to_string(I), u"echo", "done", Now + 2 + I));
    Desk.Observe("a", Burst, Now + 20);
    assert(Desk.Waiting() == 4);
    T += Desk.Script.End;
    Desk.Advance(T, {});
    assert(Desk.Script.Item.Step == EDeskStep::Edit);
    // Code from earlier in the session opens in the editor without a key press.
    auto Old = Edit("p", {{1, {}, u"past"}}, Now - 600000);
    Desk.Observe("a", {Old}, Now);
    assert(Desk.Document.Item.Id == "p" && Desk.Document.Start < 0. && Desk.Waiting() == 3);
    // A command that prints a file brings it up once it has run.
    auto Look = Command("v", u"cat app.py", "done", Now + 30);
    Look.File = u"app.py";
    Look.Hunks = {{1, u"import os"}};
    FTypist Reader;
    Reader.Observe("a", {}, Now);
    Reader.Observe("a", {Look}, Now + 31);
    Reader.Advance(0., {});
    assert(Reader.Watched() && Reader.Document.Item.Id.empty());
    Reader.Advance(Reader.Script.End, {});
    assert(Reader.Document.Item.Id == "v" && Reader.Shell.size() == 1);
    // Another agent at this desk inherits nothing.
    Desk.Observe("b", {}, Now);
    assert(!Desk.Active() && Desk.Waiting() == 0 && Desk.Shell.empty() && Desk.Document.Item.Id.empty());
    // Coming back to the first one shows its work without typing it again.
    Desk.Observe("a", {Command("3", u"npm test", "done", Now - 4000)}, Now);
    assert(Desk.Waiting() == 0 && Desk.Shell.size() == 1);
    Desk.Observe("", {}, Now);
    // The operator leaves in the middle of a line. The editor stays, complete.
    FTypist Left;
    Left.Observe("a", {Edit("w", {{1, {}, u"done = True"}}), Command("4", u"npm test")}, Now);
    Left.Advance(5., {});
    assert(Left.Active() && Left.Waiting() == 1);
    Left.Observe("a", {}, Now, false);
    Left.Advance(5.1, {});
    assert(Left.Watched() && !Left.Active() && Left.Waiting() == 0 && Left.Shell.size() == 1);
    assert(Left.Document.Item.Id == "w" && Left.Document.Start < 0.);
    assert(Left.Document.Reveals.back().Count == int(Left.Document.Item.Hunks[0].Text.size()));
    Left.Observe("a", {Edit("x", {{1, {}, u"more = 1"}})}, Now, false);
    assert(!Left.Active() && Left.Waiting() == 0 && Left.Document.Item.Id == "x");
    FDeskPose Generic;
    Generic.Strokes = 1.;
    assert(Desk.Sample(Generic, T).Strokes == 1.);
}
} // namespace

int main()
{
    Layout();
    EachCharacterHasItsKey();
    EditsRetypeTheDifference();
    LongBlocksStayReadable();
    Queueing();
    std::cout << "Typist: keys, contacts, edits, suggestions and queue checks passed.\n";
}
