#include "Film.h"
#include "Sight.h"
#include "Freight.h"
#include "Link.h"
#include "Camera/CameraActor.h"
#include "Camera/CameraComponent.h"
#include "Engine/World.h"
#include "GameFramework/PlayerController.h"

namespace Canopy
{
Shot::Shot(V From, V Aim, double Angle) : Focus(Aim), Fov(Angle)
{
    Range = V::Distance(From, Aim);
    R Angles = (Aim - From).Rotation();
    Yaw = Angles.Yaw;
    Pitch = Angles.Pitch;
}
Film::Film(UWorld* Space)
{
    Rig = Space->SpawnActor<ACameraActor>();
    Lens = Rig->GetCameraComponent();
    Lens->SetConstraintAspectRatio(false);
    Lens->SetAspectRatio(16.f / 9.f);
    Viewer = Space->GetFirstPlayerController();
    if (Viewer)
    {
        Viewer->bAutoManageActiveCameraTarget = false;
        Viewer->SetViewTarget(Rig);
        Viewer->SetShowMouseCursor(false);
    }
}
void Film::Site(int Zone, Library* Stations)
{
    Desks = Stations;
    ShuttleBounds.Init();
    Walls.Reset();
    Obstacle(Stations);
    Map = Zone;
    Drift = false;
    Clearance = 1.;
    Take(TEXT("home"), -1, true);
    // Fly the actual lens into its opening position. An explicit camera
    // command takes precedence at any time during this approach.
    Now.Range *= 1.24;
    Now.Yaw -= 9.5;
    Now.Pitch -= 8.;
    Now.Fov += 3.;
    Snapped = false;
    Ease = .89;
}
void Film::Obstacle(Library* Section)
{
    if (Section && Section->Blockers)
        Walls.Add(Section->Blockers);
}
void Film::FrameTeam(const TArray<int32>& Crew, const TArray<V>& Sites, bool Cut)
{
    FBox Area(ForceInit);
    for (int32 Id : Crew)
        if (Sites.IsValidIndex(Id))
            Area += Sites[Id];
    if (!Area.IsValid || Crew.Num() < 2)
        return;
    const V Center = Area.GetCenter();
    const double Spread = Area.GetSize().Size2D();
    const double Pitch = FMath::Lerp(-48., -67., FMath::SmoothStep(410., 3050., Spread));
    const R Angles(Pitch, Center.X < 0. ? -79. : -101., 0.);
    const V Front = Angles.Vector(), Side = V::CrossProduct(V::UpVector, Front).GetSafeNormal();
    const V Up = V::CrossProduct(Front, Side);
    constexpr double Fov = 49.;
    const double Tan = FMath::Tan(FMath::DegreesToRadians(Fov * .5));
    double Range = 755.;
    for (int32 Id : Crew)
    {
        if (!Sites.IsValidIndex(Id))
            continue;
        for (double X : {-144., 144.})
            for (double Y : {-149., 149.})
                for (double Z : {-132., 103.})
                {
                    const V P = Sites[Id] - Center + V(X, Y, Z);
                    const double Width = FMath::Abs(P.Dot(Side)) / .82;
                    const double Height = FMath::Abs(P.Dot(Up)) / (.5625 * .76);
                    Range = FMath::Max(Range, FMath::Max(Width, Height) / Tan - P.Dot(Front));
                }
    }
    TeamShot = Shot(Center - Front * Range, Center, Fov);
    Take(TEXT("team"), -1, Cut);
}

bool Film::Take(FString Name, int Id, bool Cut)
{
    Shot Destination;
    if (Name == TEXT("player"))
    {
        Pilot = Player{};
        Pilot.Feet = Spawn;
        Pilot.Yaw = Map == 2 ? 0. : 90.;
        Destination.Focus = Spawn + V(0., 0., 122.);
        Destination.Range = 420.;
        Destination.Pitch = -14.;
        Destination.Yaw = Pilot.Yaw;
        Destination.Fov = 70.;
        Drift = false;
        Cut = true;
    }
    else if (Name == TEXT("home"))
    {
        if (Map == 2)
            Destination = Shot(Point(-31., -108., 86.), Point(0., -1.8, 2.6), 37.52);
        else
            Destination = Shot(Point(1., -153., 131.), Point(0., -.8, 2.), 24.1);
    }
    else if (Name == TEXT("team"))
        Destination = TeamShot;
    else if (Name == TEXT("map") && Map == 0)
        Destination = Shot(Point(-62., -225., 214.), Point(0., 12., 4.), 52.);
    else if (Name == TEXT("grove") && Map == 0)
        Destination = Shot(Point(178., -341., 226.), Point(16., -34., 5.), 52.);
    else if (Name == TEXT("map"))
    {
        V Center = Map == 3 ? Point(28., 28., 5.) : Map == 2 ? Point(18., 12., 2.) : Point(0., 0., .4);
        Destination = Shot(Center + Point(-48., -177., 190.), Center, Map == 3 ? 58. : 49.);
    }
    else if (Name == TEXT("atrium"))
        Destination = Shot(Point(11.9, -28., 10.4), Point(-4.3, 4., 3.8), 56.);
    else if (Name == TEXT("studio"))
        Destination = Shot(Point(-4.9, -22.73, 3.68), Point(-17.4, -16.45, 1.51), 62.);
    else if (Name == TEXT("model"))
        Destination = Shot(Point(-17.38, -20.783, 1.825), Point(-14.56, -18.24, 1.398), 76.8);
    else if ((Name == TEXT("nozzle") || Name == TEXT("bay0") || Name == TEXT("bay1") || Name == TEXT("bay2")) &&
             Desks)
    {
        const int Bay = Name == TEXT("bay2") ? 2 : Name == TEXT("bay1") ? 1 : 0;
        const auto* At = Desks->Marks.Find(Serial(TEXT("PrintEye"), Bay));
        const auto* Aim = Desks->Marks.Find(Serial(TEXT("PrintAim"), Bay));
        if (!At || !Aim)
            return false;
        Destination = Shot(At->Location.GetLocation(), Aim->Location.GetLocation(), 53.);
    }
    else if (Name == TEXT("output") && Desks)
    {
        auto* Mark = Desks->Marks.Find(TEXT("Output_01"));
        if (!Mark)
            return false;
        const V C = Mark->Location.GetLocation();
        Destination = Shot(C + V(-71., 434., 158.), C + V(0., 12., 16.), 66.);
    }
    else if (Name == TEXT("print"))
        Destination = Shot(Point(18.47, -24.42, 4.52), Point(17.92, -16.71, 1.49), 93.6);
    else if (Name == TEXT("proofing"))
        Destination = Shot(Point(8.77, -20.71, 2.48), Point(11.60, -17.34, .40), 79.4);
    else if (Name == TEXT("plotter"))
        Destination = Shot(Point(18.60, -20.65, 2.14), Point(21.89, -17.32, .736), 80.6);
    else if (Name == TEXT("edition"))
        Destination = Shot(Point(16.63, -21.34, 3.04), Point(17.27, -19.08, .9), 56.9);
    else if (Name == TEXT("library"))
        Destination = Shot(Point(7.43, 6.1, 7.1), Point(-.47, 18., 6.85), 60.);
    else if (Name == TEXT("review") && Studio)
    {
        const auto* At = Studio->Marks.Find(TEXT("WebEye"));
        const auto* Aim = Studio->Marks.Find(TEXT("WebAim"));
        if (!At || !Aim)
            return false;
        Destination = Shot(At->Location.GetLocation(), Aim->Location.GetLocation(), 52.5);
    }
    else if (Name == TEXT("history"))
        Destination = Shot(Point(-27.30, -11.12, 1.56), Point(-31.94, -9.96, 1.2), 57.221);
    else if (Name == TEXT("garden"))
        Destination = Shot(Point(-12., -8., 3.2), Point(-7.23, 1.4, 2.85), 68.);
    else if (Name == TEXT("line"))
        Destination = Shot(Point(27., -23., 2.8), Point(-11., -19., 2.3), 48.);
    else if (Name == TEXT("seat") || Name == TEXT("code") || Name == TEXT("hands") || Name == TEXT("face") ||
             Name == TEXT("trio") || Name == TEXT("tools") || Name == TEXT("files"))
    {
        if (!Desks || Id < 0 || Id >= 38)
            return false;
        const TCHAR* Prefix = Name == TEXT("tools")   ? TEXT("SideScreen")
                              : Name == TEXT("files") ? TEXT("TaskScreen")
                                                      : TEXT("Screen");
        auto Mark = Desks->Marks.Find(Serial(Prefix, Id));
        if (!Mark)
            return false;
        const auto& F = Mark->Location;
        const V C = F.GetLocation(), Y = F.GetUnitAxis(EAxis::Y), X = F.GetUnitAxis(EAxis::X), Z = V::UpVector;
        if (Name == TEXT("trio"))
            Destination = Shot(C + X * 9. + Y * 132. + Z * 166., C + X * 1. + Y * 11. - Z * 4., 55.5);
        else if (Name == TEXT("tools") || Name == TEXT("files"))
            Destination = Shot(C + Y * 49. + Z * 2.1, C, 90.);
        else if (Name == TEXT("code"))
            Destination = Shot(C + Y * 53 + Z * 3.1, C, 85.);
        else if (Name == TEXT("hands"))
            // Over the left forearm. Both hands, the mouse and the printed
            // legends stay in the picture, the right way up for a reader.
            Destination = Shot(C + X * 46 + Y * 71 + Z * 31, C - X * 12 + Y * 48 - Z * 33, 55.);
        else if (Name == TEXT("face"))
            Destination = Shot(C + X * 75 + Y * 8 + Z * 59, C + Y * 85 + Z * 23, 60.);
        else
            Destination = Shot(C + X * 93 + Y * 153 + Z * 77, C + Y * 39 - Z * 3, 59.);
    }
    else if (Name == TEXT("kestrel") || Name == TEXT("ride") || Name == TEXT("walk") ||
             (Map == 0 && (Name == TEXT("tram") || Name == TEXT("ferry") || Name == TEXT("neighbors"))))
    {
        if (Map == 0 && Name == TEXT("ride"))
            Name = TEXT("walk");
        Destination = End;
    }
    else
        return false;
    ShoulderToScreen = !Cut && !InTransit && !Drift && Id >= 0 && Seat == Id &&
                       (((Scene == TEXT("seat") || Scene == TEXT("trio")) && Name == TEXT("code")) ||
                        (Scene == TEXT("code") && (Name == TEXT("seat") || Name == TEXT("trio"))));
    Following = Name == TEXT("kestrel") || Name == TEXT("ride") || Name == TEXT("walk") || Name == TEXT("tram") ||
                Name == TEXT("ferry") || Name == TEXT("neighbors");
    Clearance = 1.;
    Track = V::ZeroVector;
    Piloting = Lever = ChartDetail = false;
    Powered = true;
    Rudder = Throttle = InputTime = 0.;
    FerryLights = -1;
    FerryView = 0;
    Scene = Name;
    Seat = Id;
    End = Destination;
    InTransit = !Cut;
    Start = Now;
    FlightTime = 0.;
    Rise = 0.;
    SwitchAge = 0.;
    Ease = 4.2;
    Snapped = Cut;
    if (Cut && !Following)
        Now = End;
    return true;
}
void Film::Steer(const J& Event)
{
    const double DX = FMath::Clamp(Num(Event, TEXT("x")), -1., 1.);
    const double DY = FMath::Clamp(Num(Event, TEXT("y")), -1., 1.);
    const FString Op = Word(Event, TEXT("type"));
    if (Op == TEXT("helm") && Scene == TEXT("ferry"))
    {
        const FString Action = Word(Event, TEXT("action"));
        if (Action == TEXT("lights"))
            FerryLights = FerryLights == 1 ? 0 : 1;
        else if (Action == TEXT("chart"))
            ChartDetail = !ChartDetail;
        else if (Action == TEXT("power") || Action == TEXT("auto"))
        {
            if (Action == TEXT("power"))
                Powered = !Powered;
            Piloting = Action == TEXT("power") || !Powered || !Piloting;
            Rudder = Throttle = InputTime = 0.;
            Lever = false;
        }
        else if (Action.IsEmpty() && Powered)
        {
            Piloting = true;
            Rudder = DX;
            Throttle = DY;
            Lever = Flag(Event, TEXT("lever"));
            InputTime = FPlatformTime::Seconds();
        }
        const int Next = FMath::Clamp(int(Num(Event, TEXT("value"))), 1, 4);
        if (Next != FerryView)
        {
            FerryView = Next;
            InTransit = false;
            Snapped = true;
            Track = V::ZeroVector;
        }
        return;
    }
    if (Scene == TEXT("player"))
    {
        if (Op == TEXT("stride"))
        {
            Pilot.Input = V(DY, DX, 0.).GetClampedToMaxSize(1.) * (Flag(Event, TEXT("value")) ? 354. : 174.);
            Pilot.Remaining = .18;
        }
        else if (Op == TEXT("jump") && Pilot.Height == 0.)
            Pilot.SpeedZ = 345.;
        else if (Op == TEXT("orbit") || Op == TEXT("pan"))
        {
            End.Yaw = FRotator::NormalizeAxis(End.Yaw + DX * 200.);
            End.Pitch = FMath::Clamp(End.Pitch - DY * 135., -65., 12.);
        }
        else if (Op == TEXT("zoom"))
            End.Range = FMath::Clamp(End.Range * FMath::Exp(Num(Event, TEXT("value"))), 240., 720.);
        return;
    }
    if (Op != TEXT("pan") && Op != TEXT("orbit") && Op != TEXT("zoom") && Op != TEXT("rise"))
        return;
    // Interrupt a preset flight where the viewer actually is. Never jump
    // to the pending destination when someone grabs the camera mid-flight.
    if (InTransit || Following || Ease < 1.)
    {
        End = Now;
        InTransit = false;
        Snapped = false;
    }
    const V Along = R(0., End.Yaw, 0.).Vector();
    const V Side = V::CrossProduct(V::UpVector, Along);
    if (Op == TEXT("pan"))
    {
        double Amount = 2. * End.Range * FMath::Tan(FMath::DegreesToRadians(End.Fov * .5));
        End.Focus +=
            (-Side * DX + Along * DY / FMath::Max(.34, FMath::Sin(FMath::DegreesToRadians(-End.Pitch)))) * Amount;
    }
    else if (Op == TEXT("orbit"))
    {
        End.Yaw -= DX * 172.;
        End.Pitch = FMath::Clamp(End.Pitch - DY * 124., -88.85, 18.);
    }
    else if (Op == TEXT("zoom"))
    {
        const double Step = FMath::Clamp(Num(Event, TEXT("value")), -1., 1.);
        const double OldTangent = FMath::Tan(FMath::DegreesToRadians(End.Fov * .5));
        const double Span = End.Range * OldTangent;
        const double Desired = FMath::Clamp(Span * FMath::Exp(Step), 16., 16600.);
        const double LensTarget = FMath::Lerp(54., 37., FMath::SmoothStep(300., 7600., Desired));
        // Change the visible span monotonically, even from a wide macro
        // view. Lens adaptation must not reverse the first wheel notch.
        const double Fov = FMath::Lerp(End.Fov, LensTarget, 1. - FMath::Exp(-.34 * FMath::Abs(Step)));
        const double Length = FMath::Clamp(Desired / FMath::Tan(FMath::DegreesToRadians(.5 * Fov)), 38., 41000.);
        const double ZoomFov = FMath::RadiansToDegrees(2. * FMath::Atan(Desired / Length));
        const double NewTangent = FMath::Tan(FMath::DegreesToRadians(ZoomFov * .5));
        const double Pitch = FMath::DegreesToRadians(End.Pitch);
        const double Down = -FMath::Sin(Pitch);
        auto Offset = [&](double Distance, double Tan)
        {
            double W = 2. * Distance * Tan;
            if (Down < .21)
                return (Side * DX - V::UpVector * DY) * W;
            const double Ray = FMath::Max(Down * .42, Down + 2. * Tan * DY * FMath::Cos(Pitch));
            return (Side * (DX * Down) - Along * DY) * (W / Ray);
        };
        End.Focus += Offset(End.Range, OldTangent) - Offset(Length, NewTangent);
        End.Range = Length;
        End.Fov = ZoomFov;
    }
    else if (Op == TEXT("rise"))
        End.Focus.Z += FMath::Clamp(Num(Event, TEXT("value")), -1., 1.) * FMath::Max(61., End.Range * .3);
    else
        return;
    End.Focus.X = FMath::Clamp(End.Focus.X, -17600., 19600.);
    End.Focus.Y = FMath::Clamp(End.Focus.Y, -18000., 18000.);
    End.Focus.Z = FMath::Clamp(End.Focus.Z, 31., 9000.);
    if (Map == 0)
    {
        const double Radius = End.Focus.Size2D();
        if (Radius > 19900.)
        {
            End.Focus.X *= 19900. / Radius;
            End.Focus.Y *= 19900. / Radius;
        }
        End.Range = FMath::Min(End.Range, 35000.);
        // Keep the focus above the actual surveyed ground so an orbit never
        // looks through the underside of an island.
        End.Focus.Z = FMath::Max(End.Focus.Z, Ground(End.Focus) + 50.);
    }
    Following = false;
    Drift = false;
    Ease = 17.;
    Scene = TEXT("free");
}
void Film::Ferry(const T& Pose)
{
    if (FerryView == 2 || FerryView == 3)
    {
        const auto Local = [&](double X, double Y, double Z) { return Pose.TransformPosition(Point(X, Y, Z)); };
        End = FerryView == 2 ? Shot(Local(-.47, -.77, 1.72), Local(-.37, -2., 1.19), 94.)
                             : Shot(Local(0., 2.38, 1.74), Local(0., -1., 1.32), 90.);
        Now = End;
        return;
    }
    Attach(Pose.GetLocation(), Pose.GetUnitAxis(EAxis::Y));
}

void Film::Attach(V Position, V Direction, double Boarding)
{
    if (!Following)
        return;
    V Front = Direction.GetSafeNormal2D();
    V Side = V::CrossProduct(V::UpVector, Front);
    Shot Target;
    if (Scene == TEXT("walk"))
    {
        const double StepHeight = FMath::Clamp(StairLift, -46., 240.);
        const V From = Position - Front * 338. + Side * 61. + V(0., 0., 225. + StepHeight);
        Target = Shot(From, Position + Front * 17. + V(0., 0., 107.), 63.);
    }
    else if (Scene == TEXT("kestrel"))
    {
        Target = Shot(Position + FMath::Lerp(Point(-14.6, -15.6, 8.9), Point(8.9, -5.4, 8.7), Boarding),
                      Position + Point(-.45, -.7 - 3.4 * Boarding, 1.1), 53. - 2. * Boarding);
    }
    else if (Scene == TEXT("neighbors"))
    {
        Target =
            Shot(Position + Front * 355. + Side * 18. + V(0., 0., 203.), Position + Side * 49. + V(0., 0., 90.), 56.);
    }
    else if (Scene == TEXT("tram"))
    {
        Target = Shot(Position - Front * 400. + Side * 1200. + V(0., 0., 1800.),
                      Position - Front * 75. + V(0., 0., 152.), 70.);
    }
    else if (Scene == TEXT("ferry"))
    {
        if (FerryView == 1)
            Target = Shot(Position - Front * 1250. + V(0., 0., 620.), Position + V(0., 0., 67.), 64.);
        else if (FerryView == 4)
            Target = Shot(Position + Front * 1090. + Side * 570. + V(0., 0., 520.), Position + V(0., 0., 94.), 53.);
        else
            Target = Shot(Position - Front * 1340. - Side * 970. + V(0., 0., 575.),
                          Position - Front * 116. + V(0., 0., 91.), 58.);
    }
    else if (Map == 1)
        Target = Shot(Position - Front * 817. + Side * 148. + V(0., 0., 234.),
                      Position + Front * 205. + V(0., 0., 54.), 51.5);
    else if (Map == 2)
        Target = Shot(Position + V(1300., 1750., 720.), Position + V(0., -680., 180.), 50.);
    else
    {
        const double K = FMath::SmoothStep(240., 580., Position.Z);
        Target = Shot(Position - Front * FMath::Lerp(292., 840., K) + Side * FMath::Lerp(814., 720., K) +
                          V(0., 0., FMath::Lerp(336., 357., K)),
                      Position + V(0., 0., 135.), 53.);
    }
    if (!Track.IsNearlyZero() && !InTransit)
        Now.Focus += Position - Track;
    Track = Position;
    End = Target;
    if (Snapped)
        Now = End;
}
void Film::Fly(double Delta)
{
    if (FlightTime <= 0.)
    {
        const double Distance = V::Dist2D(Start.Focus, End.Focus);
        const double ScaleChange = FMath::Abs(FMath::Loge(End.Range / Start.Range));
        FlightTime = FMath::Clamp(.43 + FMath::Sqrt(Distance) * .0078 + .104 * ScaleChange, .46, 1.66);
        if (ShoulderToScreen)
            FlightTime = .84;
        // Travel over a row of desks instead of sliding through the cases.
        // For views that already start high, the initial height does this.
        const double EyeHeight = FMath::Max(Start.Position().Z, End.Position().Z);
        const double Lift = FMath::SmoothStep(135., 690., Distance);
        Rise = Lift * FMath::Min(1320., 94. + .49 * Distance) * (1. - FMath::SmoothStep(1100., 4400., EyeHeight));
        RouteFlight();
    }
    SwitchAge += Delta;
    const double Fraction = FMath::Clamp(SwitchAge / FlightTime, 0., 1.);
    if (Fraction >= 1.)
    {
        Now = End;
        InTransit = false;
        return;
    }
    const double U = FMath::SmoothStep(0., 1., Fraction);
    Now = SampleFlight(U);
    Now.Focus += Detour * (4. * U * (1. - U));
}

Shot Film::SampleFlight(double U) const
{
    if (ShoulderToScreen)
    {
        // Orbiting the focus cuts across the moving head. Slide forward on
        // the open side of the chair, then square up to the monitor. Return
        // over the same rail in reverse regardless of the desk orientation.
        const bool Reverse = Scene == TEXT("seat") || Scene == TEXT("trio");
        const Shot& Desk = Reverse ? End : Start;
        const Shot& ScreenShot = Reverse ? Start : End;
        const double Toward = Reverse ? 1. - U : U;
        const double Away = 1. - Toward;
        const V From = Desk.Position(), To = ScreenShot.Position();
        const V Normal = (To - ScreenShot.Focus).GetSafeNormal2D();
        const V Offset = From - ScreenShot.Focus;
        const V Side = (Offset - Normal * V::DotProduct(Normal, Offset)).GetSafeNormal2D();
        const V Outbound = From + Side * 6. - Normal * 75. - V::UpVector * 27.;
        const V Inbound = To + Side * 45. - Normal * 7. + V::UpVector * 13.;
        const V At = From * (Away * Away * Away) + Outbound * (3. * Toward * Away * Away) +
                     Inbound * (3. * Toward * Toward * Away) + To * (Toward * Toward * Toward);
        return Shot(At, FMath::Lerp(ScreenShot.Focus, Desk.Focus, Away * Away),
                    FMath::Lerp(Desk.Fov, ScreenShot.Fov, Toward));
    }
    Shot Sample;
    const double Length = FMath::Exp(FMath::Lerp(FMath::Loge(Start.Range), FMath::Loge(End.Range), U));
    // Draw the focus toward the small subject while the lens is still far
    // away. The logarithmic approach keeps close objects from racing by.
    const double Ratio = End.Range / Start.Range;
    const double Gain = FMath::Max(Ratio, 1. / Ratio);
    const double Along =
        FMath::Abs(End.Range - Start.Range) > 1. ? (Length - Start.Range) / (End.Range - Start.Range) : U;
    const double Aim = FMath::Lerp(FMath::SmoothStep(.1, .9, U), Along, FMath::SmoothStep(2., 9., Gain));
    Sample.Focus = FMath::Lerp(Start.Focus, End.Focus, Aim);
    Sample.Yaw = Start.Yaw + U * FMath::FindDeltaAngleDegrees(Start.Yaw, End.Yaw);
    Sample.Fov = FMath::Lerp(Start.Fov, End.Fov, U);
    const double Pitch = FMath::DegreesToRadians(FMath::Lerp(Start.Pitch, End.Pitch, U));
    const double Up = Rise * 4. * U * (1. - U) - Length * FMath::Sin(Pitch);
    const double Flat = Length * FMath::Cos(Pitch);
    Sample.Pitch = FMath::RadiansToDegrees(FMath::Atan2(-Up, Flat));
    Sample.Range = FMath::Sqrt(Up * Up + Flat * Flat);
    return Sample;
}

void Film::RouteFlight()
{
    // At a seated eye height a straight path is often clear. Halfway along
    // a raised move that same segment may cross a tree crown. Test the
    // actual interpolated eye and the first part of the sight line against
    // the surveyed tree islands before committing to one smooth curve.
    Detour = V::ZeroVector;
    if (V::Dist2D(Start.Position(), End.Position()) < 400.)
        return;
    struct Probe
    {
        V Eye, Center;
        double Weight, Radius;
    };
    TArray<Probe, TInlineAllocator<128>> Probes;
    for (int I = 1; I < 32; ++I)
    {
        const double U = I / 32.;
        const auto Sample = SampleFlight(U);
        const V From = Sample.Position();
        const V Toward = (Sample.Focus - From).GetSafeNormal();
        for (double Ray : {0., FMath::Min(250., Sample.Range * .68)})
        {
            const V P = From + Toward * Ray;
            auto Check = [&](double X, double Y, double Radius, double Top)
            {
                if (P.Z > Top || P.Z < 40.)
                    return;
                const V Center = Point(X, Y, 0.);
                if (V::DistSquared2D(P, Center) > FMath::Square(Radius + 1700.))
                    return;
                Probes.Add(Probe{P, Center, 4. * U * (1. - U), Radius});
            };
            if (Map == 2)
                Check(-1.6, .85, 233. + 490. * FMath::SmoothStep(205., 538., P.Z), 1580.);
            else
            {
                Check(-13., 2., 535. + 360. * FMath::SmoothStep(750., 1450., P.Z), 3400.);
                Check(12., 1., 177. + 296. * FMath::SmoothStep(100., 311., P.Z), 856.);
            }
        }
    }
    auto Cost = [&](const V& Shift)
    {
        double Risk = 0.;
        for (const auto& Probe : Probes)
        {
            const double Gap = Probe.Radius - V::Dist2D(Probe.Eye + Shift * Probe.Weight, Probe.Center);
            if (Gap > 0.)
                Risk += Gap * Gap;
        }
        return .035 * Shift.SizeSquared() + Risk;
    };
    double Best = Cost(Detour);
    if (Best < 1.)
        return;
    // The selected curve is fixed for the entire flight. There is no
    // per-frame steering oscillation on either side of the trunk.
    for (int Step = 1; Step <= 16; ++Step)
        for (int I = 0; I < 16; ++I)
        {
            const double A = UE_DOUBLE_PI * I / 8.;
            const V Shift = V(FMath::Cos(A), FMath::Sin(A), 0.) * (95. * Step);
            const double Score = Cost(Shift);
            if (Score < Best)
            {
                Best = Score;
                Detour = Shift;
            }
        }
    FlightTime += Detour.Size() * .00029;
}
double Film::Ground(const V& Position) const
{
    if (Map != 0 || !Landscape)
        return -100000.;
    // The Blender terrain survey stores conservative cell heights. The
    // engine's Y axis points in the opposite direction from the survey.
    const double SX = FMath::Clamp(Position.X / 2400. + 22., 0., 44.);
    const double SY = FMath::Clamp(-Position.Y / 2400. + 22., 0., 44.);
    const int I = FMath::Min(43, FMath::FloorToInt(SX)), K = FMath::Min(43, FMath::FloorToInt(SY));
    auto Cap = [this](int X, int Y)
    {
        const auto* Found = Landscape->Marks.Find(FString::Printf(TEXT("GroveHill_%02d_%02d"), X, Y));
        return Found ? Found->Location.GetLocation().Z : 0.;
    };
    return FMath::Lerp(FMath::Lerp(Cap(I, K), Cap(I + 1, K), SX - I),
                       FMath::Lerp(Cap(I, K + 1), Cap(I + 1, K + 1), SX - I), SY - K);
}
void Film::PilotView(V From, FQuat Look, double Fov)
{
    InTransit = false;
    Track = V::ZeroVector;
    PilotLook = Look;
    Now = End = Shot(From, From + Look.GetForwardVector() * 300., Fov);
}
FBox Film::Player::Robot(V Origin)
{
    return FBox(Origin - V(28., 28., 0.), Origin + V(28., 28., 168.));
}
bool Film::Player::Approaching(V Previous, V Next) const
{
    const FBox Contact = Robot(Feet).ExpandBy(V(7., 7., 0.));
    return Contact.Intersect(Robot(Next)) && (Next - Feet).SizeSquared2D() < (Previous - Feet).SizeSquared2D();
}
void Film::Player::Advance(double Delta, double CameraYaw, const TArray<TSharedPtr<Sight>>& Obstacles,
                           const FBox& Shuttle, Freight* Cargo)
{
    const V Before = Feet;
    const V Travel = R(0., CameraYaw, 0.).RotateVector(Input) * FMath::Min(Delta, Remaining);
    Remaining = FMath::Max(0., Remaining - Delta);
    TArray<V> Triangle;
    auto Blocked = [&](const FBox& Bounds, V Step = V::ZeroVector)
    {
        for (const FBox& Body : Bodies)
        {
            if (!Body.Intersect(Bounds))
                continue;
            // A moving body can close the gap during a tick. Allow the
            // guide to back out, never to move deeper into the overlap.
            if (Step.IsNearlyZero() || V::DotProduct(Step, Feet - Body.GetCenter()) < 0.)
                return true;
        }
        for (const auto& Wall : Obstacles)
            if (Wall->Blocks(Bounds, Triangle))
                return true;
        return false;
    };
    auto GroundAt = [&](const V& Point)
    {
        const V Top = Point + V(0., 0., 22.);
        const V Bottom = Point - V(0., 0., 27.);
        float Fraction = 1.f;
        bool Wet = false;
        for (const auto& Wall : Obstacles)
            Fraction = Wall->Free(Top, Bottom, Fraction, true, &Wet);
        return Wet ? 1.f : Fraction;
    };
    auto Slide = [&](V Step)
    {
        if (Step.IsNearlyZero())
            return;
        const V From = Feet;
        V Next = From + Step;
        if (Shuttle.IsValid && Shuttle.IsInside(Next))
            return;
        // A foot can span the 10 cm entrance joint only if there is
        // support on both banks. Never use the underside of a step as floor.
        float Floor = GroundAt(Next);
        const V X(13., 0., 0.), Y(0., 13., 0.);
        // At a board joint the centre ray can reach the creek bed. Only
        // bridge a depression if BOTH edges of the sole are higher.
        if (Floor < 1.f && Floor * 49. > 25.)
            for (const V& Axis : {X, Y})
            {
                const float Front = GroundAt(Next + Axis), Back = GroundAt(Next - Axis);
                if (FMath::Max(Front, Back) + .05f < Floor)
                    Floor = .5f * (Front + Back);
            }
        if (Floor == 1.f)
        {
            for (const V& Axis : {X, Y})
            {
                const V Side(-Axis.Y, Axis.X, 0.);
                const float Front = GroundAt(Next + Axis);
                if (Front == 1.f || GroundAt(Next - Axis) == 1.f)
                    continue;
                if (GroundAt(Next + Axis + Side) == 1.f || GroundAt(Next + Axis - Side) == 1.f ||
                    GroundAt(Next - Axis + Side) == 1.f || GroundAt(Next - Axis - Side) == 1.f)
                    continue;
                Floor = Front;
                break;
            }
            if (Floor == 1.f)
                return;
        }
        else
            for (const V& Edge : {X, -X, Y, -Y})
                if (GroundAt(Next + Edge) == 1.f && GroundAt(Next + Edge * 2.) == 1.f)
                    return;
        Next.Z += 22. - 49. * Floor;
        // Each slide moves along one axis. Expanding its swept bounds covers
        // thin panels even between frames. Keep the lower guard during jumps.
        const FBox Path(From.ComponentMin(Next), From.ComponentMax(Next));
        const double Base = Path.Max.Z;
        const auto Volume = [&](double Radius, double Low, double High)
        {
            return FBox(V(Path.Min.X - Radius, Path.Min.Y - Radius, Base + Low),
                        V(Path.Max.X + Radius, Path.Max.Y + Radius, Base + High));
        };
        if (Blocked(Volume(12., 22., 46.), Step) || Blocked(Volume(33., 46., 179. + Height), Step))
            return;
        if (Cargo && Cargo->Push(Volume(29., 2., Height + 167.), Step, Input.Size2D()))
            return;
        Feet = Next;
    };
    const int Steps = FMath::Max(1, FMath::CeilToInt(Travel.Size() / 10.));
    for (int I = 0; I < Steps; ++I)
    {
        Slide(V(Travel.X / Steps, 0., 0.));
        Slide(V(0., Travel.Y / Steps, 0.));
    }
    Distance = (Feet - Before).Size2D();
    if (Distance > .001)
        Yaw = FMath::FixedTurn(Yaw, (Feet - Before).Rotation().Yaw, Delta * 720.);
    const double Proposed = FMath::Max(0., Height + Delta * (SpeedZ - 490. * Delta));
    if (Proposed > Height && Blocked(FBox(Feet + V(-33., -33., 179. + Height), Feet + V(33., 33., 179. + Proposed))))
        SpeedZ = 0.;
    else
        Height = Proposed;
    SpeedZ = Height > 0. ? SpeedZ - 980. * Delta : 0.;
}

void Film::AdvancePlayer(double Delta, Freight* Cargo)
{
    Pilot.Advance(Delta, End.Yaw, Walls, ShuttleBounds, Cargo);
    End.Focus = Pilot.Feet + V(0., 0., 122. + Pilot.Height * .72);
    Ease = 19.;
}

void Film::Move(float Delta, Freight* Cargo)
{
    if (Viewer && Viewer->GetViewTarget() != Rig)
        Viewer->SetViewTarget(Rig);
    if (PilotLook)
    {
        Eye = Now.Position();
        Rig->SetActorLocationAndRotation(Eye, PilotLook.GetValue());
        Lens->SetFieldOfView(Now.Fov);
        PilotLook.Reset();
        return;
    }
    if (Scene == TEXT("player"))
        AdvancePlayer(Delta, Cargo);
    else if (Drift && !Following)
        End.Yaw += 1.38 * Delta;
    if (InTransit)
        Fly(Delta);
    else
    {
        const double Weight = Snapped ? 1. : 1. - FMath::Exp(-Delta * Ease);
        // Mouse look trails by about 20 ms, just enough to even out the
        // arrival of the browser's per-frame commands.
        const double Turn = Scene == TEXT("player") && !Snapped ? 1. - FMath::Exp(-Delta * 48.) : Weight;
        Snapped = false;
        Now.Focus = FMath::Lerp(Now.Focus, End.Focus, Weight);
        Now.Range = FMath::Lerp(Now.Range, End.Range, Weight);
        Now.Yaw += Turn * FMath::FindDeltaAngleDegrees(Now.Yaw, End.Yaw);
        Now.Pitch = FMath::Lerp(Now.Pitch, End.Pitch, Turn);
        Now.Fov = FMath::Lerp(Now.Fov, End.Fov, Weight);
    }
    Eye = Now.Position();
    if (Scene == TEXT("ferry") && !InTransit)
    {
        // The camera crosses the suspension bridge up to 16 m before or after the boat.
        // Ease the actual eye below the deck, including during turns and reverse travel.
        const double Gap = FMath::Abs(Eye.X - 3580.);
        const double Lift = FMath::SmoothStep(350., 1500., Gap);
        Eye.Z = FMath::Min(Eye.Z, FMath::Lerp(26., 360., Lift));

        // Keep exterior views offshore of the covered boarding pier, including its corners.
        if (FerryView != 2 && FerryView != 3)
        {
            const double Approach = FMath::SmoothStep(1600., 2900., FMath::Abs(Eye.X + 3750.));
            Eye.Y = FMath::Lerp(FMath::Max(Eye.Y, 11550.), Eye.Y, Approach);
        }
    }
    else
        Eye.Z = FMath::Max(Eye.Z, 26.);
    if (!InTransit && (Scene == TEXT("walk") || Scene == TEXT("free") || Scene == TEXT("player")) &&
        Now.Range < 1080.)
    {
        // Keep a narrow screen-sized bundle of rays unobstructed. Retraction
        // is immediate, recovery eases out so posts cannot cause lens pumping.
        const V Axis = Eye - Now.Focus;
        const V Side = V::CrossProduct(Axis, V::UpVector).GetSafeNormal() * 17.;
        float Fraction = 1.f;
        for (const auto& Wall : Walls)
        {
            for (const V& Shift : {V::ZeroVector, Side, -Side, V(0., 0., 27.), V(0., 0., -23.)})
                Fraction = Wall->Free(Now.Focus + Shift, Eye + Shift, Fraction);
        }
        if (Scene == TEXT("player"))
        {
            V Hit, Normal;
            float Time;
            for (const FBox& Body : Pilot.Bodies)
                if (FMath::LineExtentBoxIntersection(Body, Now.Focus, Eye, V(12.), Hit, Normal, Time))
                    Fraction = FMath::Min(Fraction, Time);
        }
        const double Guard = Scene != TEXT("free") ? 87. : 18.;
        double Safe =
            Fraction >= 1.f ? 1. : FMath::Clamp(FMath::Max(Guard / Now.Range, Fraction - 18. / Now.Range), .03, 1.);
        Clearance = Safe <= Clearance ? Safe : FMath::Lerp(Clearance, Safe, 1. - FMath::Exp(-5.3 * Delta));
        Eye = Now.Focus + Axis * Clearance;
    }
    else
        Clearance = 1.;
    if (Map == 0 && (Scene == TEXT("free") || InTransit))
    {
        const double Radius = Eye.Size2D();
        if (Radius > 51800.)
        {
            Eye.X *= 51800. / Radius;
            Eye.Y *= 51800. / Radius;
        }
        // Escalate from street height to a treetop view across the forest
        // margin. Dedicated transit cameras have their own surveyed path.
        const double Border = FMath::SmoothStep(10200., 18200., Radius);
        const double Rim = FMath::SmoothStep(37000., 51500., Radius);
        Eye.Z = FMath::Max(Eye.Z, Ground(Eye) + FMath::Lerp(85., 3520., Border) + 9600. * Rim);
    }
    Rig->SetActorLocationAndRotation(Eye, (Now.Focus - Eye).Rotation());
    Lens->SetFieldOfView(Now.Fov);
}
bool Film::InFrame(V Center, double Radius) const
{
    const V Local = Rig->GetActorQuat().UnrotateVector(Center - Eye);
    if (Local.X + Radius <= 0.)
        return false;
    // Test a conservative bounding sphere against the four side planes.
    // Partially visible displays still need fresh contents during travel.
    const double Slope = FMath::Tan(FMath::DegreesToRadians(Now.Fov * .5));
    const double Height = Slope * .5625;
    return FMath::Abs(Local.Y) <= Local.X * Slope + Radius * FMath::Sqrt(1. + Slope * Slope) &&
           FMath::Abs(Local.Z) <= Local.X * Height + Radius * FMath::Sqrt(1. + Height * Height);
}
bool Film::Screen(V Place, FVector2D& UV) const
{
    V Local = Rig->GetActorQuat().UnrotateVector(Place - Eye);
    if (Local.X < 8)
        return false;
    const double W = 2. * Local.X * FMath::Tan(FMath::DegreesToRadians(Now.Fov * .5));
    UV = FVector2D(.5 + Local.Y / W, .5 - Local.Z / (W * .5625));
    return UV.X >= 0. && UV.Y >= 0. && UV.X < 1. && UV.Y < 1.;
}
int Film::Pick(double X, double Y, const TArray<V>& Sites) const
{
    int Best = -1;
    double Score = FMath::Square(FMath::Clamp(90. / Now.Range, .017, .19));
    for (int I = 0; I < Sites.Num(); ++I)
    {
        FVector2D Q;
        if (!Screen(Sites[I], Q))
            continue;
        double Dist = FMath::Square(Q.X - X) + FMath::Square((Q.Y - Y) * .5625);
        if (Dist < Score)
        {
            Best = I;
            Score = Dist;
        }
    }
    return Best;
}
TArray<TSharedPtr<FJsonValue>> Film::Pins(const TArray<V>& Sites) const
{
    TArray<TSharedPtr<FJsonValue>> Result;
    for (int I = 0; I < Sites.Num(); ++I)
    {
        FVector2D Q;
        if (!Screen(Sites[I], Q))
            continue;
        TArray<TSharedPtr<FJsonValue>> Values;
        for (int32 N : {I, int(FMath::RoundToInt(Q.X * 10000)), int(FMath::RoundToInt(Q.Y * 10000))})
            Values.Add(MakeShared<FJsonValueNumber>(N));
        Result.Add(MakeShared<FJsonValueArray>(Values));
    }
    return Result;
}
} // namespace Canopy
