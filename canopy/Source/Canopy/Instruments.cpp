#include "River.h"
#include "Film.h"
#include "Dom/JsonObject.h"
#include "Engine/Canvas.h"
#include "Engine/CanvasRenderTarget2D.h"
#include "Engine/Engine.h"
#include "Engine/Texture2D.h"
#include "Kismet/KismetRenderingLibrary.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "ProceduralMeshComponent.h"

namespace Canopy
{
UCanvasRenderTarget2D* River::MountInstruments(Fabric& Scene, USceneComponent* Parent)
{
    auto* Base = Scene.Finish(TEXT("Display"));
    if (!Parent || !Base)
        return nullptr;
    auto* Glass = NewObject<UProceduralMeshComponent>(Scene.Host, NAME_None, RF_Transient);
    Glass->SetupAttachment(Parent);
    Glass->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Glass->SetCastShadow(false);
    Glass->SetCanEverAffectNavigation(false);
    Glass->SetGenerateOverlapEvents(false);
    TArray<V> Vertices;
    TArray<FVector2D> UV;
    TArray<int32> Faces;
    // The pilot looks along local +Y. Left in the image is positive model X.
    auto Panel = [&](V P, double W, double H, double U, double End)
    {
        const int I = Vertices.Num();
        Vertices.Append({P + V(W, 0, H), P + V(-W, 0, H), P + V(-W, 0, -H), P + V(W, 0, -H)});
        UV.Append({FVector2D(U, 0), FVector2D(End, 0), FVector2D(End, 1), FVector2D(U, 1)});
        Faces.Append({I, I + 1, I + 2, I, I + 2, I + 3});
    };
    Panel(Point(.105, -1.759, 1.311), 33.65, 13.85, 0., .66);
    Panel(Point(-.48, -1.783, 1.535), 18.3, 7.1, .66, 1.);
    TArray<V> Normals;
    Normals.Init(-V::RightVector, 8);
    TArray<FProcMeshTangent> Tangents;
    Tangents.Init(FProcMeshTangent(-1.f, 0.f, 0.f), 8);
    Glass->CreateMeshSection_LinearColor(0, Vertices, Faces, Normals, UV, {}, Tangents, false);
    auto* Ink = UMaterialInstanceDynamic::Create(Base->Parent.Get(), Glass);
    auto* Target = NewObject<UCanvasRenderTarget2D>(Glass, NAME_None, RF_Transient);
    Target->ClearColor = FLinearColor(.002f, .006f, .009f);
    Target->TargetGamma = 1.f;
    Target->AddressX = Target->AddressY = TA_Clamp;
    Target->InitCustomFormat(1024, 280, PF_B8G8R8A8, true);
    Ink->SetTextureParameterValue(TEXT("Surface"), Target);
    Ink->SetScalarParameterValue(TEXT("Brightness"), 1.65f);
    Glass->SetMaterial(0, Ink);
    Glass->RegisterComponent();
    return Target;
}

// Prepare one north-up chart per district. Zoom and motion only change the UV window.
static UTexture2D* InletChart(const Estuary::Bed& Bed, const Route& Channel)
{
    constexpr int N = 1024;
    auto* Texture = UTexture2D::CreateTransient(N, N, PF_B8G8R8A8);
    if (!Texture)
        return nullptr;
    Texture->NeverStream = true;
    Texture->SRGB = true;
    Texture->Filter = TF_Bilinear;
    Texture->AddressX = Texture->AddressY = TA_Clamp;
    auto& Bulk = Texture->GetPlatformData()->Mips[0].BulkData;
    auto* Pixels = static_cast<FColor*>(Bulk.Lock(LOCK_READ_WRITE));
    for (int Y = 0; Y < N; ++Y)
        for (int X = 0; X < N; ++X)
        {
            const float Depth = Bed.At(.25 * X - 150., .25 * Y);
            FColor Color(15, 35, 34);
            if (Depth > 0.)
            {
                const float Coast = FMath::Clamp(1.f - Depth / 5.3f, 0.f, 1.f);
                Color = FColor(6, 31 + 65 * Coast, 45 + 69 * Coast);
                if (Depth < 5.2f && FMath::Abs(Depth - FMath::RoundToFloat(Depth)) < .055f)
                    Color = FColor(32, 112, 128);
                if (Depth < .14f)
                    Color = FColor(92, 161, 142);
            }
            if (X % 80 == 0 || Y % 80 == 0)
            {
                Color.G += 8;
                Color.B += 8;
            }
            Pixels[Y * N + X] = Color;
        }
    for (double D = 0.; D < Channel.Length; D += 12.)
    {
        if (FMath::Fmod(D, 315.) > 218.)
            continue;
        const V Spot = Channel.At(D);
        const int X = FMath::RoundToInt(Spot.X * .04 + 600.);
        const int Y = FMath::RoundToInt(Spot.Y * .04);
        if (X > 0 && X < N - 1 && Y > 0 && Y < N - 1)
            for (int J = -1; J <= 1; ++J)
                for (int I = -1; I <= 1; ++I)
                    Pixels[(Y + J) * N + X + I] = FColor(240, 189, 102);
    }
    Bulk.Unlock();
    Texture->UpdateResource();
    return Texture;
}

void River::Paint(const Film& Camera, double Time)
{
    if (!Instruments || !Wheel || (Time - LastPaint < .1 && Time >= LastPaint && LastPaint >= 0.))
        return;
    LastPaint = Time;
    if (!Chart.IsValid() && Surface.Survey)
        Chart.Reset(InletChart(*Surface.Survey, Channel));
    UWorld* Space = Wheel->GetWorld();
    UKismetRenderingLibrary::ClearRenderTarget2D(Space, Instruments, Instruments->ClearColor);
    UCanvas* Canvas = nullptr;
    FVector2D Size;
    FDrawToRenderTargetContext Context;
    UKismetRenderingLibrary::BeginDrawCanvasToRenderTarget(Space, Instruments, Canvas, Size, Context);
    if (!Canvas)
        return;
    using P = FVector2D;
    const FLinearColor Aqua(.14f, .82f, .91f), Gold(1.f, .55f, .15f), White(.85f, .95f, 1.f);
    auto Line = [&](P A, P B, float Thickness, FLinearColor Color) { Canvas->K2_DrawLine(A, B, Thickness, Color); };
    auto Text = [&](P At, const FString& Value, double Scale, FLinearColor Color)
    {
        Canvas->K2_DrawText(GEngine->GetLargeFont(), Value, At, P(Scale, Scale * (At.X > 676 ? 1.65 : 1.)), Color,
                            0.f, FLinearColor::Transparent, P::ZeroVector, true, true);
    };
    const V At = BoatPose.GetLocation(), Heading = BoatPose.GetUnitAxis(EAxis::Y);
    const double Zoom = Camera.ChartDetail ? 10. : 3.25;
    const P Origin = Camera.ChartDetail ? P(At.X, At.Y) * .01 : P(-23, 137);
    auto Map = [&](V Spot) { return P(338, 140) + (P(Spot.X, Spot.Y) * .01 - Origin) * Zoom; };
    if (Chart.IsValid())
    {
        const P Extent(676., 280.);
        const P Span = Extent / (Zoom * 256.);
        const P Corner = (Origin - P(-150., 0.)) / 256. - Span * .5;
        Canvas->K2_DrawTexture(Chart.Get(), P::ZeroVector, Extent, Corner, Span, FLinearColor::White, BLEND_Opaque,
                               0.f, P::ZeroVector);
    }
    auto Inside = [](P Spot) { return Spot.X > 12 && Spot.X < 660 && Spot.Y > 10 && Spot.Y < 268; };
    const P Here = Map(At), F(Heading.X, Heading.Y), S(-Heading.Y, Heading.X);
    for (double Sign : {-1., 1.})
    {
        P Edge = Here - F * 12. + S * (10. * Sign);
        Line(Here + F * 17., Edge, 5, White);
        Line(Edge, Here - F * 5., 5, White);
    }
    const P Pier = Map(Channel.At(Berth * 100.));
    if (Inside(Pier))
        Canvas->K2_DrawBox(Pier - P(6, 6), P(12, 12), 3, White);
    for (int I = -8; I <= 8; ++I)
    {
        const double X = 849. + I * 17.;
        Line(P(X, 240), P(X, 240 - (I % 4 == 0 ? 19 : 8)), 2, I == 0 ? Gold : Aqua * .45f);
    }
    const double Knots = Pilot.Trip.Speed * 3600. / 1852.;
    Text(P(849, 80), FString::Printf(TEXT("%.1f kn"), Knots), 4.7, Camera.Powered ? White : Gold);
    const int Degrees = (FMath::RoundToInt(FMath::RadiansToDegrees(FMath::Atan2(Heading.X, -Heading.Y))) + 360) % 360;
    Text(P(849, 172), FString::Printf(TEXT("%03d\u00b0"), Degrees), 1.85, Aqua);
    Canvas->K2_DrawBox(P(23, 19), P(56, 24), 3, White);
    Line(P(28, 31), P(28 + 46 * Pilot.Charge, 31), 14, Aqua);
    Text(P(132, 31), FString::Printf(TEXT("%d%%"), int32(FMath::RoundToInt(Pilot.Charge * 100))), 1.45, White);
    Text(P(570, 31), TEXT("HORIZON 01"), 1.15, White);
    const bool Signals[] = {Camera.Powered, !Camera.Piloting, Camera.FerryLights == 1};
    for (int I = 0; I < 3; ++I)
        Line(P(161 + 186 * I, 265), P(231 + 186 * I, 265), 6, Signals[I] ? Aqua : FLinearColor(.15f, .12f, .1f));
    UKismetRenderingLibrary::EndDrawCanvasToRenderTarget(Space, Context);
}

void River::Report(const J& Message, const Film& Camera) const
{
    Message->SetNumberField(TEXT("ferryView"), Camera.FerryView);
    if (!Wheel || !Lever)
        return;
    auto State = MakeShared<FJsonObject>();
    State->SetNumberField(TEXT("speed"), Pilot.Trip.Speed);
    State->SetNumberField(TEXT("wheel"), Pilot.Wheel);
    State->SetNumberField(TEXT("handle"), Pilot.Handle);
    State->SetNumberField(TEXT("lights"), Camera.FerryLights);
    State->SetBoolField(TEXT("power"), Camera.Powered);
    State->SetBoolField(TEXT("auto"), !Camera.Piloting);
    State->SetBoolField(TEXT("detail"), Camera.ChartDetail);
    if (Camera.FerryView == 2)
    {
        auto Pin = [&](const TCHAR* Key, V Position)
        {
            FVector2D UV;
            if (Camera.Screen(Position, UV))
            {
                auto Mark = MakeShared<FJsonObject>();
                Mark->SetNumberField(TEXT("x"), UV.X);
                Mark->SetNumberField(TEXT("y"), UV.Y);
                State->SetObjectField(Key, Mark);
            }
        };
        Pin(TEXT("rim"), Wheel->GetComponentLocation());
        Pin(TEXT("grip"), Lever->GetComponentTransform().TransformPosition(V(0, 0, 22)));
        Pin(TEXT("start"), BoatPose.TransformPosition(Point(.25, -1.632, 1.11)));
        Pin(TEXT("pilot"), BoatPose.TransformPosition(Point(.065, -1.632, 1.11)));
        Pin(TEXT("lamp"), BoatPose.TransformPosition(Point(-.12, -1.632, 1.11)));
        Pin(TEXT("chart"), BoatPose.TransformPosition(Point(.105, -1.759, 1.311)));
    }
    Message->SetObjectField(TEXT("helm"), State);
}
} // namespace Canopy
