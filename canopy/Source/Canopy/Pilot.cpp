#include "Pilot.h"
#include "Film.h"
#include "Link.h"
#include "ProceduralMeshComponent.h"
#include "Materials/MaterialInstanceDynamic.h"

namespace Canopy
{
using namespace Kestrel;

void Pilot::command(const J& Message)
{
    const FString Op = Word(Message, TEXT("value"));
    if (Op == TEXT("board"))
        Deck.board();
    else if (Op == TEXT("cancel"))
        Deck = FlightDeck{};
    else if (Op == TEXT("reset") && Deck.engaged())
        Deck.reset();
    else if (Op == TEXT("start"))
        Deck.start();
    else if (Op == TEXT("stop"))
        Deck.stop();
    else if (Op == TEXT("leave"))
        Deck.disembark();
    else if (Op == TEXT("keys"))
        Deck.controls(int(Num(Message, TEXT("mask"))));
    else if (Deck.engaged() && Deck.Mode != Stage::Enter && Deck.Mode != Stage::Exit && Deck.Mode != Stage::Lost)
    {
        if (Op == TEXT("seat"))
            Deck.select(Lens::Seat);
        if (Op == TEXT("cabin"))
            Deck.select(Lens::Cabin);
        if (Op == TEXT("chase"))
            Deck.select(Lens::Chase);
        if (Op == TEXT("look"))
        {
            Deck.Pan = FMath::Clamp(Deck.Pan + Num(Message, TEXT("x")) * 130., -165., 165.);
            Deck.Elevation = FMath::Clamp(Deck.Elevation + Num(Message, TEXT("y")) * 92., -55., 53.);
        }
    }
}

double Pilot::floor(double X, double Y) const
{
    if (X > -1.7 && X < 2.85 && Y > 7.6 && Y < 10.9)
        return 3.2;
    if (X * X + Y * Y < 90.)
        return -.1;
    const int I = FMath::FloorToInt((X + .01 * Pad.X) * .5) + Width / 2;
    const int K = FMath::FloorToInt((Y + .01 * Pad.Y) * .5) + Width / 2;
    if (Heights && I >= 0 && I < Width && K >= 0 && K < Width)
        return double((*Heights)[K * Width + I]) - .01 * Pad.Z;
    return -.01 * Pad.Z;
}

J Pilot::report() const
{
    const auto& F = Deck.Body;
    auto Info = MakeShared<FJsonObject>();
    Info->SetNumberField(TEXT("stage"), int(Deck.Mode));
    Info->SetNumberField(TEXT("lens"), int(Deck.View));
    Info->SetNumberField(TEXT("rpm"), F.Spool);
    Info->SetNumberField(TEXT("power"), F.Collective);
    Info->SetNumberField(TEXT("tilt"), F.Tilt);
    Info->SetNumberField(TEXT("fuel"), F.Fuel);
    Info->SetNumberField(TEXT("heat"), F.Heat);
    Info->SetNumberField(TEXT("height"), F.Pos.z);
    Info->SetNumberField(TEXT("speed"), F.Vel.length() * 3.6);
    Info->SetNumberField(TEXT("climb"), F.Vel.z);
    Info->SetNumberField(TEXT("roll"), F.roll() / FlightModel::Rad);
    Info->SetNumberField(TEXT("pitch"), F.pitch() / FlightModel::Rad);
    Info->SetNumberField(TEXT("heading"), FMath::Fmod(F.heading() / FlightModel::Rad + 450., 360.));
    Info->SetNumberField(TEXT("home"), F.radius());
    Info->SetNumberField(TEXT("limit"), Width - 34);
    Info->SetNumberField(TEXT("bearing"),
                         FMath::UnwindDegrees((FMath::Atan2(-F.Pos.y, -F.Pos.x) - F.heading()) / FlightModel::Rad));
    Info->SetNumberField(TEXT("impact"), int(F.Failure));
    Info->SetBoolField(TEXT("air"), F.Airborne);
    Info->SetBoolField(TEXT("stall"), F.Stall);
    Info->SetBoolField(TEXT("hot"), F.Hot);
    Info->SetBoolField(TEXT("boost"), F.Boosting);
    return Info;
}

void Pilot::view(Film& Camera, USceneComponent* Plane, double Seconds)
{
    const auto& F = Deck.Body;
    const T Frame = Plane->GetComponentTransform();
    const double t = Deck.route();
    const auto blend = [t](double a, double b) { return Ease((t - a) / (b - a)); };
    V Location;
    FQuat Look;
    double Fov = Deck.View == Lens::Seat ? 100. : 91.;
    if (Deck.View == Lens::Chase)
    {
        const double yaw = F.heading() / FlightModel::Rad + Deck.Pan;
        const double distance = 18.5 + F.Airspeed * .05;
        const auto chase = R(FMath::Clamp(-16. + Deck.Elevation, -62., -7.), yaw, 0.).Vector();
        Location = Frame.GetLocation() - chase * (100. * distance) + V(0., 0., 215.);
        Location.Z = FMath::Max(Location.Z, Pad.Z + 475.);
        Look = (Frame.GetLocation() + V(0., 0., 152.) - Location).Rotation().Quaternion();
        Fov = 62. + (F.Boosting ? 6. : 0.);
    }
    else
    {
        const double tremor = F.Spool * (.16 + .14 * F.Collective + .35 * double(F.Boosting));
        V Local;
        R Gaze;
        if (Deck.View == Lens::Cabin)
        {
            Local = Point(-1.69, 0., 2.18);
            Gaze = R(-10., 0., 0.);
        }
        else
        {
            // Eye path from the lift, up the ramp, through the aisle and into the left seat.
            const double walk = blend(1.05, 5.63);
            const double y = -7.55 + 7.55 * walk;
            const double ramp = FMath::Clamp((y + 3.16) / 2.44, 0., 1.);
            const double stride = FMath::Sin(43. * walk) * FMath::Sin(UE_PI * walk);
            Local = Point(-.65 - .96 * blend(5.11, 5.98) - .71 * blend(5.98, 6.91), y - .37 * blend(6.12, 6.94),
                          1.55 + .8 * ramp + .026 * stride - .263 * blend(6.23, 7.11));
            const double turn = blend(3.92, 5.48);
            Gaze = R(-8. + 8. * blend(2.4, 3.8) - 13. * blend(4.0, 6.9), -90. - 90. * turn, 0.);
            if (Deck.Mode == Stage::Exit)
                Gaze.Yaw += 180. * (1. - blend(4.38, 7.23));
        }
        Local.Z += tremor * FMath::Sin(49. * Seconds);
        Location = Frame.TransformPosition(Local);
        Gaze.Yaw += Deck.Pan;
        Gaze.Pitch += Deck.Elevation;
        Gaze.Roll += .12 * tremor * FMath::Sin(33. * Seconds);
        Look = Frame.GetRotation() * Gaze.Quaternion();
        Fov += F.Boosting ? 4. : 0.;
    }
    Camera.PilotView(Location, Look, Fov);
}

namespace
{
struct LightMesh
{
    TArray<V> Vertices;
    TArray<int32> Faces;
    TArray<FLinearColor> Colors;
    void quad(V a, V b, V c, V d, FLinearColor tint, float alpha, float end)
    {
        const int base = Vertices.Num();
        Vertices.Append({a, b, c, d});
        Faces.Append({base, base + 1, base + 2, base, base + 2, base + 3});
        tint.A = alpha;
        Colors.Add(tint);
        Colors.Add(tint);
        tint.A = end;
        Colors.Add(tint);
        Colors.Add(tint);
    }
    void submit(UProceduralMeshComponent* Mesh)
    {
        if (Vertices.IsEmpty())
        {
            if (Mesh->GetNumSections())
                Mesh->ClearAllMeshSections();
            return;
        }
        Mesh->CreateMeshSection_LinearColor(0, Vertices, Faces, {}, {}, Colors, {}, false, false);
    }
};
} // namespace

void Pilot::setup(Fabric& Scene, USceneComponent* Plane, const Library& Aircraft, const Placement& Terminal)
{
    auto component = [&](USceneComponent* Parent)
    {
        auto* Mesh = NewObject<UProceduralMeshComponent>(Scene.Host);
        Mesh->SetupAttachment(Parent);
        Mesh->SetCastShadow(false);
        Mesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Mesh->SetCanEverAffectNavigation(false);
        Mesh->SetMaterial(0, Scene.Finish(TEXT("Vapor")));
        Mesh->RegisterComponent();
        return Mesh;
    };
    Panel = component(Plane);
    Stream = component(Scene.Root);

    // Keep the flame in nozzle space. Only the detached vapour samples
    // should stay behind as the aircraft moves between trail updates.
    LightMesh flame;
    for (int j = 0; j < 20; ++j)
    {
        const auto edge = [](int k)
        { return V(0., FMath::Cos(k * UE_TWO_PI / 20.), FMath::Sin(k * UE_TWO_PI / 20.)); };
        const V a = edge(j), b = edge(j + 1);
        auto ring = [&](double x, double y, double r, double t, FLinearColor tint, float start, float end)
        {
            const V u(x, 0., 0.), v(y, 0., 0.);
            flame.quad(u + a * r, u + b * r, v + b * t, v + a * t, tint, start, end);
        };
        ring(0., .14, 29., 32., FLinearColor(.07f, .32f, 1.f), .72f, .38f);
        ring(.14, 1., 32., 9., FLinearColor(.07f, .32f, 1.f), .38f, 0.f);
        ring(0., .52, 23., 2., FLinearColor(.38f, .74f, 1.f), .9f, 0.f);
    }
    for (int i = 0; i < 4; ++i)
    {
        const FName name(*FString::Printf(TEXT("Jet%d"), i));
        const int node = Aircraft.Nodes.IndexOfByPredicate([&](const Joint& n) { return n.Name == name; });
        if (!Terminal.Pivots.IsValidIndex(node))
            continue;
        auto* jet = Exhaust[i] = component(Terminal.Pivots[node]);
        jet->SetRelativeLocation(V(158., 0., 0.));
        jet->SetVisibility(false);
        flame.submit(jet);
    }
}

void Pilot::effects(double Seconds)
{
    if (!Panel || Seconds == Stamp)
        return;
    const auto& f = Deck.Body;
    const bool manual = Deck.engaged();
    for (int i = 0; i < 4; ++i)
        if (auto* jet = Exhaust[i])
        {
            const double length = (f.Boosting ? 310. : 105.) * f.Fans[i];
            const bool show = manual && length > 4.;
            if (jet->IsVisible() != show)
                jet->SetVisibility(show);
            if (show)
                jet->SetRelativeScale3D(V(length, 1., 1.));
        }
    if (!manual)
    {
        if (Panel->GetNumSections())
            Panel->ClearAllMeshSections();
        if (Stream->GetNumSections())
            Stream->ClearAllMeshSections();
        for (auto& trail : Trails)
            trail.Reset();
        return;
    }
    if (Seconds - Stamp < .025)
        return;
    Stamp = Seconds;
    LightMesh wake;
    for (int i = 0; i < 4; ++i)
    {
        if (!Exhaust[i])
            continue;
        const T tr = Exhaust[i]->GetComponentTransform();
        const V exit = tr.GetLocation();
        const V cross = tr.GetUnitAxis(EAxis::Y);
        const V other = tr.GetUnitAxis(EAxis::Z);
        auto& trail = Trails[i];
        if (!f.Airborne)
            trail.Reset();
        const double amount = FMath::SmoothStep(26., 52., f.Airspeed) * f.Tilt * (f.Boosting ? 1. : .55);
        if (amount > 0. || !trail.IsEmpty())
            trail.Add({exit, Seconds, amount});
        if (trail.Num() > 64)
            trail.RemoveAt(0, 1, EAllowShrinking::No);
        if (amount == 0. && trail.Num() && trail[0].Power == 0. && trail.Last().At - trail[0].At > 1.5 &&
            !trail.ContainsByPredicate([](const Sample& v) { return v.Power > 0.; }))
            trail.Reset();
        for (int j = 1; j < trail.Num(); j++)
        {
            const Sample& a = trail[j - 1];
            const Sample& b = trail[j];
            const double age = Seconds - b.At;
            if (age > 2.4 || V::DistSquared(a.Point, b.Point) > 900. * 900.)
                continue;
            const auto plume = [&](const Sample& s)
            {
                const double dt = Seconds - s.At;
                return s.Point + V(f.Wind.x, f.Wind.y, .24) * dt * 100.;
            };
            const V u = plume(a), v = plume(b);
            const double width = 19. + age * 56.;
            for (const V direction : {cross, other})
                for (double sign : {-1., 1.})
                {
                    const V d = direction * sign * width;
                    const double opacity = .23 * (1. - Ease(age / 2.4)) * std::min(a.Power, b.Power);
                    wake.quad(u, v, v + d, u + d, FLinearColor(.68f, .81f, 1.f), float(opacity), 0.);
                }
        }
    }
    wake.submit(Stream);
    if (Seconds - PanelStamp < .05)
        return;
    PanelStamp = Seconds;
    LightMesh display;
    const FLinearColor cyan(.08f, .86f, 1.f), amber(1.f, .345f, .04f), white(.73f, .92f, 1.f);
    const auto line = [&](double x, double z, double X, double Z, double w, FLinearColor hue)
    {
        V a(-315., x, z), b(-315., X, Z);
        V d = V::CrossProduct(b - a, V::ForwardVector).GetSafeNormal() * w;
        display.quad(a - d, a + d, b + d, b - d, hue, .86f, .86f);
    };
    auto number = [&](int value, double x, double z)
    {
        constexpr int mask[] = {63, 6, 91, 79, 102, 109, 125, 7, 127, 111};
        constexpr int edges[][4] = {{0, 2, 1, 2}, {1, 2, 1, 1}, {1, 1, 1, 0}, {1, 0, 0, 0},
                                    {0, 0, 0, 1}, {0, 1, 0, 2}, {0, 1, 1, 1}};
        for (int j = 0; j < 3; j++)
        {
            const int bits = mask[value % 10];
            value /= 10;
            for (int k = 0; k < 7; k++)
                if ((bits >> k) & 1)
                {
                    const auto* e = edges[k];
                    line(x - e[0] * 2.7, z + e[1] * 2.9, x - e[2] * 2.7, z + e[3] * 2.9, .18, white);
                }
            x += 4.4;
        }
    };
    for (double offset : {34., -34.})
        for (int j = 0; j < 40; j++)
        {
            double a = UE_TWO_PI * j / 40.;
            double r = j % 5 == 0 ? 6.0 : 6.42;
            line(offset + r * FMath::Cos(a), 174. + r * FMath::Sin(a), offset + 6.85 * FMath::Cos(a),
                 174. + 6.85 * FMath::Sin(a), .074, cyan);
        }
    for (int j = 0; j < 15; j++)
        for (double x : {25., 71.})
            line(x, 164. + j * 1.25, x - (j % 5 == 0 ? 1.6 : .85), 164. + j * 1.25, .069, cyan);
    for (int i = 0; i < 3; i++)
    {
        const double angle = UE_TWO_PI * (.55 + .4 * (i == 0 ? f.Spool : i == 1 ? f.Heat : f.Fuel));
        line(-12. - 6. * i, 174., -12. - 6. * i + FMath::Cos(angle) * 2.1, 174. + FMath::Sin(angle) * 2.1, .18,
             amber);
    }
    number(int(f.Airspeed * 3.6), 60., 176.);
    number(int(FMath::Max(0., f.Pos.z)), 14., 176.);
    for (int i = 0; i < 4; i++)
    {
        const double x = 64. - i * 4.4;
        line(x, 162., x, 162. + 11. * f.Fans[i], .82, cyan);
        line(x + 1.1, 172., x - 1.1, 172., .11, amber);
    }
    const double h = 174. - FMath::Clamp(f.pitch() * 9., -7., 7.);
    const double d = 9. * FMath::Sin(f.roll()), w = 9. * FMath::Cos(f.roll());
    line(34. - w, h - d, 34. + w, h + d, .22, cyan);
    line(29., 174., 32., 174., .3, amber);
    line(36., 174., 39., 174., .3, amber);
    line(22., 163., 22. - 14. * f.Collective, 163., .66, cyan);
    line(22., 167., 22. - 14. * f.Tilt, 167., .66, amber);
    display.submit(Panel);
}
} // namespace Canopy
