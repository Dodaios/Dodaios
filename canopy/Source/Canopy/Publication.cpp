#include "Publication.h"
#include "ShopMotion.h"
#include "Film.h"
#include "PressMotion.h"
#include "World.h"
#include "Dom/JsonObject.h"
#include "Engine/Texture2D.h"
#include "Engine/TextureRenderTarget2D.h"
#include "Components/PointLightComponent.h"
#include "Components/SceneCaptureComponent2D.h"
#include "Components/StaticMeshComponent.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "ProceduralMeshComponent.h"

namespace Canopy
{
namespace
{
USceneComponent* Axis(const Setting& Shop, FName Name)
{
    const int32 Slot = Shop.Desks->Nodes.IndexOfByPredicate([Name](const Joint& Node) { return Node.Name == Name; });
    return Shop.Fixtures.Pivots.IsValidIndex(Slot) ? Shop.Fixtures.Pivots[Slot] : nullptr;
}
} // namespace

Publication::Publication(Setting& Floor) : Shop(Floor)
{
    // Keep the entire front wing within the printed trim at every inspection angle.
    const V Locations[] = {{-224., 410., 123.}, {-192., 427., 149.}, {275., 375., 135.}, {-3., 18., 475.}};
    const float Angles[] = {49.f, 47.5f, 45.f, 46.f};
    for (int I = 0; I < 4; ++I)
    {
        View& Focus = Views.AddDefaulted_GetRef();
        Focus.Offset = Locations[I];
        Focus.Fov = Angles[I];
        Prepare(Focus, I < 2 ? 1536 : 1024);
        auto* Camera = Focus.Lens;
        Camera->FOVAngle = Angles[I];
    }
    Desktop.Offset = Locations[0];
    Desktop.Fov = Angles[0];
    Prepare(Desktop, 1024);
    Desktop.Lens->FOVAngle = Desktop.Fov;
    Head = Axis(Shop, TEXT("scanner"));
    Drum = Axis(Shop, TEXT("feed_roller"));
    Pinch = Axis(Shop, TEXT("pressure_roller"));
    Cart = Axis(Shop, TEXT("delivery"));
    if (Head)
    {
        HeadRest = Head->GetRelativeLocation();
        Lamp = NewObject<UPointLightComponent>(Shop.Draw.Host);
        Lamp->SetMobility(EComponentMobility::Movable);
        Lamp->SetupAttachment(Head);
        Lamp->SetRelativeLocation(V(0., 26., -28.));
        Lamp->SetLightColor(FLinearColor(.53f, .85f, 1.f), false);
        Lamp->SetCastShadows(false);
        Lamp->SetSourceRadius(1.75f);
        Lamp->SetAttenuationRadius(18.f);
        Lamp->SetIntensityUnits(ELightUnits::Candelas);
        Lamp->SetIntensity(.024f);
        Lamp->SetVisibility(false);
        Lamp->RegisterComponent();
    }
    if (Cart)
        CartRest = Cart->GetRelativeLocation();
    if (const auto* Roller = Shop.Desks->Marks.Find(TEXT("FeedRoller")); Roller && Roller->W > 0.)
        Radius = Roller->W * .5;
    if (const auto* Roller = Shop.Desks->Marks.Find(TEXT("PinchRoller")); Roller && Roller->W > 0.)
        PinchRadius = Roller->W * .5;
    Mount(TEXT("ModelScreen"), 0, false, 0);
    Mount(TEXT("PrintScreen"), 1, false, 4);
    Mount(TEXT("Gallery_00"), 1, true, 1);
    Mount(TEXT("Gallery_01"), 2, true, 2);
    Mount(TEXT("Gallery_02"), 3, true, 3);
    Mount(TEXT("PlotterPage"), 1, true, 4);
    Mount(TEXT("DesignPage"), 1, true, 4);
    Mount(TEXT("Delivery"), 1, true, 5);
    Refit();
    Seek(PressMotion{});
}

void Publication::Prepare(View& Focus, int32 W)
{
    auto& Stage = Shop.Draw;
    auto* Camera = NewObject<USceneCaptureComponent2D>(Stage.Host);
    Focus.Lens = Camera;
    Camera->SetMobility(EComponentMobility::Movable);
    Camera->SetupAttachment(Stage.Root);
    Camera->bCaptureEveryFrame = false;
    Camera->bCaptureOnMovement = false;
    Camera->bAlwaysPersistRenderingState = false;
    Camera->CaptureSource = ESceneCaptureSource::SCS_SceneColorSceneDepth;
    Camera->PrimitiveRenderMode = ESceneCapturePrimitiveRenderMode::PRM_UseShowOnlyList;
    Camera->ShowFlags.SetAtmosphere(false);
    Camera->ShowFlags.SetFog(false);
    Camera->ShowFlags.SetVolumetricFog(false);
    Camera->ShowFlags.SetMotionBlur(false);
    Camera->ShowFlags.SetBloom(false);
    Camera->ShowFlags.SetDynamicShadows(false);
    Camera->ShowFlags.SetScreenSpaceReflections(false);
    Camera->ShowFlags.SetTemporalAA(false);
    Camera->MaxViewDistanceOverride = 950.f;
    Camera->PostProcessBlendWeight = 0.f;
    auto* Source = NewObject<UTextureRenderTarget2D>(Camera);
    Source->ClearColor = FLinearColor(.025f, .021f, .017f, 6000.f);
    Source->bAutoGenerateMips = true;
    Source->AddressX = Source->AddressY = TA_Clamp;
    Source->Filter = TF_Trilinear;
    Source->InitCustomFormat(W, W * 9 / 16, PF_FloatRGBA, true);
    Focus.Source = Source;
    Camera->TextureTarget = Source;
    Camera->RegisterComponent();
}
void Publication::Mount(const FString& Tag, int Lens, bool Paper, int Edition)
{
    auto* Place = Shop.Desks->Marks.Find(Tag);
    if (!Place || (Tag == TEXT("Delivery") && !Cart))
        return;
    const auto& F = *Place;
    auto* Plane = NewObject<UProceduralMeshComponent>(Shop.Draw.Host);
    auto* Parent = Shop.Draw.Finish(Paper ? TEXT("Pigment") : TEXT("Viewport"));
    auto* Material = UMaterialInstanceDynamic::Create(Parent->Parent.Get(), Plane);
    Material->SetTextureParameterValue(TEXT("Plate"), Views[Lens].Source);
    Material->SetScalarParameterValue(TEXT("Edition"), float(Edition));
    const bool bFeed = Tag == TEXT("PlotterPage");
    const bool bProof = Tag == TEXT("Delivery");
    const Plate Station{Material, Lens};
    if (bFeed)
        Output = Station;
    if (Tag == TEXT("DesignPage"))
        Design = Station;
    if (Tag == TEXT("PrintScreen"))
        Screen = Station;
    if (Edition >= 1 && Edition <= 3)
        Wall[Edition - 1] = Station;
    if (bProof)
        Proof = Station;
    const double A = bProof ? 58. : F.W * .5, B = bProof ? 32.625 : F.H * .5;
    Material->SetScalarParameterValue(TEXT("Aspect"), float(A / B));
    Plates.Add(Material);
    const TArray<V> Vertices{{-A, .16, B}, {A, .16, B}, {A, .16, -B}, {-A, .16, -B}};
    const TArray<FVector2D> UV{{0., 0.}, {1., 0.}, {1., 1.}, {0., 1.}};
    const TArray<int32> Indices{0, 1, 2, 0, 2, 3};
    TArray<V> Normals;
    Normals.Init(V::RightVector, 4);
    TArray<FProcMeshTangent> Tangents;
    Tangents.Init(FProcMeshTangent(1.f, 0.f, 0.f), 4);
    Plane->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Plane->SetCastShadow(bFeed);
    Plane->SetGenerateOverlapEvents(false);
    Plane->SetCanEverAffectNavigation(false);
    USceneComponent* ParentNode = Shop.Draw.Root;
    T Relative = F.Location;
    if (bProof)
    {
        // The cover travels with the carriage, 63 mm above the tray on real stock.
        ParentNode = Cart;
        Relative = T(FQuat(V::ForwardVector, UE_DOUBLE_PI * .5), V(0., 0., 6.3));
    }
    Plane->SetupAttachment(ParentNode);
    if (bFeed)
    {
        Sheet = Plane;
        PaperWidth = F.W;
        PaperLength = F.H;
        Roll(1., true);
    }
    else
        Plane->CreateMeshSection_LinearColor(0, Vertices, Indices, Normals, UV, {}, Tangents, false);
    Plane->SetMaterial(0, Material);
    Plane->SetRelativeTransform(Relative);
    Plane->RegisterComponent();
}
void Publication::Refit()
{
    Exhibit.Init();
    if (!Shop.Exhibited.IsEmpty())
        for (auto* Component : Shop.Hero.Pieces)
            Exhibit += Component->Bounds.GetBox();
    for (auto* Material : Plates)
        Material->SetScalarParameterValue(TEXT("Original"), Shop.Exhibited.IsEmpty() ? 1.f : 0.f);
    for (auto& Cam : Views)
    {
        Cam.Lens->ClearShowOnlyComponents();
        for (auto* Component : Shop.Hero.Pieces)
            Cam.Lens->ShowOnlyComponent(Component);
    }
    Warmup = 5;
    Next = 0;
    WasVisible = false;
    LastRefresh = -1;
}
void Publication::SetDeskModel(const Placement* Preview)
{
    UStaticMeshComponent* First = Preview && !Preview->Pieces.IsEmpty() ? Preview->Pieces[0] : nullptr;
    if (Selected.Get() == First && Borrowed == bool(First))
        return;
    Desktop.Lens->ClearShowOnlyComponents();
    DeskBounds.Init();
    Selected = First;
    Borrowed = First != nullptr;
    if (!Borrowed)
        return;
    for (auto* Piece : Preview->Pieces)
    {
        DeskBounds += Piece->Bounds.GetBox();
        Desktop.Lens->ShowOnlyComponent(Piece);
    }
    // The monitor draws before the next deferred capture. Replace the old
    // selection now, including when a user changes seats with time paused.
    Capture(Desktop, DeskBounds, 0., true);
    FreshDesktop = true;
}
UTextureRenderTarget2D* Publication::CAD() const
{
    return Borrowed ? Desktop.Source : Views[0].Source;
}
void Publication::Expose(int I, double Phase)
{
    Capture(Views[I], Exhibit, Phase, false);
}
void Publication::Capture(View& Cam, const FBox& Bounds, double Phase, bool Immediate)
{
    const V Target = Bounds.IsValid
                         ? Bounds.GetCenter()
                         : Shop.Desks->Marks.FindChecked(TEXT("HeroModel")).Location.GetLocation() + V(0., 0., 32.);
    V Delta = Cam.Offset.RotateAngleAxis(Phase, V::UpVector);
    if (Bounds.IsValid)
    {
        // Fit each imported solid from its actual transformed bounds. The
        // projection can change with yaw, including on the rotating display.
        const auto Aim = (-Delta).Rotation().Quaternion();
        const V Extent = Bounds.GetExtent();
        const double Tan = FMath::Tan(FMath::DegreesToRadians(double(Cam.Fov) * .5));
        double Range = 16.;
        for (double X : {-Extent.X, Extent.X})
            for (double Y : {-Extent.Y, Extent.Y})
                for (double Z : {-Extent.Z, Extent.Z})
                {
                    const V P = Aim.UnrotateVector(V(X, Y, Z));
                    const double Span = FMath::Max(FMath::Abs(P.Y) / .86, FMath::Abs(P.Z) / (.5625 * .78));
                    Range = FMath::Max(Range, Span / Tan - P.X);
                }
        Delta = Delta.GetSafeNormal() * Range;
        Cam.Lens->MaxViewDistanceOverride = FMath::Max(950., Range + Extent.Size() + 2.);
    }
    Cam.Lens->SetRelativeLocationAndRotation(Target + Delta, (-Delta).Rotation());
    if (Immediate)
        Cam.Lens->CaptureScene();
    else
        Cam.Lens->CaptureSceneDeferred();
}
void Publication::ProcessSheet(double Seconds, CanopyMotion::FShopCell& Cell)
{
    Feed(Seconds);
    if (Broken || Ticket.IsEmpty() || Reprint)
        return;
    Cell.Ticket = uint64(GetTypeHash(Ticket)) + 1;
    Cell.Fraction = Fraction;
    Cell.Active = Running && !Cut;
    Cell.Cut = Cut;
    Cell.Done = Cut && Fraction >= 1.;
}

void Publication::Update(double Seconds, const Film& Camera)
{
    // SetDeskModel already captured the new selection synchronously.
    if (FreshDesktop)
    {
        DeskAt = Seconds;
        FreshDesktop = false;
    }
    if (Borrowed && Selected.IsValid() && Seconds - DeskAt > .104)
    {
        Capture(Desktop, DeskBounds, FMath::Sin(Seconds * .41) * 24., false);
        DeskAt = Seconds;
    }
    if (Warmup > 0)
    {
        --Warmup;
        return;
    }
    if (Next < Views.Num())
    {
        Expose(Next++, 0.);
        MonitorAt = Seconds;
        if (Next == 2)
            LastRefresh = FMath::FloorToInt32(Seconds / 48.);
        return;
    }
    const auto& F = Shop.Desks->Marks.FindChecked(TEXT("ModelScreen"));
    const V Center = F.Location.GetLocation();
    const V ToView = Camera.Eye - Center;
    const bool Visible = (!Borrowed && Camera.Seat >= 0 && !Shop.Exhibited.IsEmpty()) ||
                         (ToView.SizeSquared() < 720. * 720. && ToView.Dot(F.Location.GetUnitAxis(EAxis::Y)) > 0. &&
                          Camera.InFrame(Center, .5 * FMath::Sqrt(F.W * F.W + F.H * F.H) + 1.));
    const bool Active = Visible && (!WasVisible || Seconds - MonitorAt > .104);
    WasVisible = Visible;
    if (Active)
    {
        Expose(0, FMath::Sin(Seconds * .41) * 24.);
        MonitorAt = Seconds;
        return;
    }
    const int Refresh = FMath::FloorToInt32(Seconds / 48.);
    if (Refresh != LastRefresh && !Running)
    {
        LastRefresh = Refresh;
        Expose(1, FMath::Sin(Seconds * .09) * 16.);
    }
}
} // namespace Canopy
