#include "Publication.h"
#include "PressMotion.h"
#include "Components/PointLightComponent.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "ProceduralMeshComponent.h"

namespace Canopy
{
void Publication::Roll(double Travel, bool Initialize)
{
    if (!Sheet || Wound == Travel)
        return;
    Wound = Travel;
    const double Length = PaperLength * Travel;
    if (Drum)
        Drum->SetRelativeRotation(FQuat(V::ForwardVector, -Length / Radius));
    if (Pinch)
        Pinch->SetRelativeRotation(FQuat(V::ForwardVector, Length / PinchRadius));
    Sheet->SetVisibility(Length > .01);
    if (Length <= .01)
        return;

    // The top edge is the drum tangent. Texture coordinates move with the
    // stock in centimetres, so the first part to emerge is the bottom trim.
    // Only the visible surface exists outside the casing. The free edge
    // curls over a circular arc until the end stop flattens it onto the bed.
    constexpr int32 Body = 34, Tip = 10;
    constexpr int32 Count = (Body + Tip + 2) * 2;
    const double Lip = FMath::Min(Length * .35, 15.);
    const double Bend = FMath::SmoothStep(18., 51., Length) * (.44 - .39 * FMath::SmoothStep(.91, 1., Travel));
    const double Rho = Lip / FMath::Max(.0001, Bend);
    const double Half = PaperWidth * .5;
    TArray<V> Positions, Normals;
    TArray<FVector2D> UV;
    TArray<FProcMeshTangent> Tangents;
    Positions.Reserve(Count);
    Normals.Reserve(Count);
    UV.Reserve(Count);
    Tangents.Init(FProcMeshTangent(1.f, 0.f, 0.f), Count);
    for (int32 I = 0; I <= Body + Tip + 1; ++I)
    {
        const bool Edge = I > Body + Tip;
        const double U = FMath::Clamp(double(I - Body) / Tip, 0., 1.);
        const double Span = (Length - Lip) * FMath::Min(1., double(I) / Body);
        const double Theta = Bend * U;
        const double Sin = FMath::Sin(Theta), Cos = FMath::Cos(Theta);
        const double Along = Span + (Bend > .0001 ? Rho * Sin : U * Lip);
        const double Lift = .16 + Rho * (1. - Cos) - (Edge ? .12 : 0.);
        const double Row = 1. - Travel + (Span + Lip * U) / PaperLength;
        for (int32 Side = 0; Side < 2; ++Side)
        {
            Positions.Emplace(Side ? Half : -Half, Lift, PaperLength * .5 - Along);
            Normals.Add(Edge ? V(0., Sin, -Cos) : V(0., Cos, Sin));
            UV.Emplace(double(Side), Row);
        }
    }
    if (Initialize)
    {
        TArray<int32> Indices;
        for (int32 I = 0; I + 3 < Count; I += 2)
            Indices.Append({I, I + 1, I + 3, I, I + 3, I + 2});
        Sheet->CreateMeshSection_LinearColor(0, Positions, Indices, Normals, UV, {}, Tangents, false);
    }
    else
        Sheet->UpdateMeshSection_LinearColor(0, Positions, Normals, UV, {}, Tangents);
}

void Publication::Seek(const PressMotion& Motion)
{
    Roll(Motion.Feed);
    if (Head)
        Head->SetRelativeLocation(HeadRest + V(Motion.X, 0., 0.));
    if (Cart)
        Cart->SetRelativeLocation(CartRest + V(Motion.Cart, 0., 0.));
    if (Lamp)
        Lamp->SetVisibility(Motion.Direction != 0. && Motion.Sweep > 0. && Motion.Sweep < 1.);
    if (Output.Ink)
    {
        Output.Ink->SetScalarParameterValue(TEXT("Reveal"), float(Motion.Printed));
        Output.Ink->SetScalarParameterValue(TEXT("Swath"), float(Motion.Direction / PressMotion::Passes));
        Output.Ink->SetScalarParameterValue(TEXT("Sweep"), float(Motion.Sweep));
    }
}
} // namespace Canopy
