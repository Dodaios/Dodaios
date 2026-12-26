#include "Keyboard.h"

#include "CanvasItem.h"
#include "Engine/Canvas.h"
#include "Engine/CanvasRenderTarget2D.h"
#include "Engine/Engine.h"
#include "Engine/Font.h"
#include "Engine/World.h"
#include "Fonts/FontMeasure.h"
#include "Framework/Application/SlateApplication.h"
#include "Kismet/KismetRenderingLibrary.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "ProceduralMeshComponent.h"
#include "Rendering/SlateRenderer.h"

namespace Canopy
{
namespace
{
using CanopyMotion::FKeyboard;
using CanopyMotion::FKeyCap;
using CanopyMotion::FKeyRef;

// The sheet holds the board twice: at rest, and with its keys lit.
constexpr double Scale = 4.9;
constexpr int32 Width = 2048, Height = 1344, Half = Height / 2;
constexpr double Depth = 15.4, Level = FKeyboard::Top + .45;

struct FPrint
{
    FKeyCap Cap;
    FString Text;
};

const TArray<FPrint>& Prints()
{
    static const TArray<FPrint> Result = []
    {
        const TArray<TArray<FString>> Names{
            {TEXT("ctrl"), TEXT("win"), TEXT("alt"), TEXT(""), TEXT("alt"), TEXT("fn"), TEXT("menu"), TEXT("ctrl")},
            {TEXT("shift"), TEXT("Z"), TEXT("X"), TEXT("C"), TEXT("V"), TEXT("B"), TEXT("N"), TEXT("M"), TEXT("<\n,"),
             TEXT(">\n."), TEXT("?\n/"), TEXT("shift")},
            {TEXT("caps"), TEXT("A"), TEXT("S"), TEXT("D"), TEXT("F"), TEXT("G"), TEXT("H"), TEXT("J"), TEXT("K"),
             TEXT("L"), TEXT(":\n;"), TEXT("\"\n'"), TEXT("enter")},
            {TEXT("tab"), TEXT("Q"), TEXT("W"), TEXT("E"), TEXT("R"), TEXT("T"), TEXT("Y"), TEXT("U"), TEXT("I"),
             TEXT("O"), TEXT("P"), TEXT("{\n["), TEXT("}\n]"), TEXT("|\n\\")},
            {TEXT("~\n`"), TEXT("!\n1"), TEXT("@\n2"), TEXT("#\n3"), TEXT("$\n4"), TEXT("%\n5"), TEXT("^\n6"),
             TEXT("&\n7"), TEXT("*\n8"), TEXT("(\n9"), TEXT(")\n0"), TEXT("_\n-"), TEXT("+\n="), TEXT("back")},
            {TEXT("esc"), TEXT("F1"), TEXT("F2"), TEXT("F3"), TEXT("F4"), TEXT("F5"), TEXT("F6"), TEXT("F7"),
             TEXT("F8"), TEXT("F9"), TEXT("F10"), TEXT("F11"), TEXT("F12"), TEXT("")}};
        TArray<FPrint> Keys;
        for (int32 Row = 0; Row < Names.Num(); ++Row)
            for (int32 I = 0; I < Names[Row].Num(); ++I)
                Keys.Add({FKeyboard::Cap({Row, I}), Names[Row][I]});
        // The number block of keyboard() in Art/stations_home.py.
        const TCHAR* Numbers[5][4] = {{TEXT("0"), TEXT("."), TEXT(","), TEXT("enter")},
                                      {TEXT("1"), TEXT("2"), TEXT("3"), TEXT("=")},
                                      {TEXT("4"), TEXT("5"), TEXT("6"), TEXT("+")},
                                      {TEXT("7"), TEXT("8"), TEXT("9"), TEXT("-")},
                                      {TEXT("num"), TEXT("/"), TEXT("*"), TEXT("back")}};
        for (int32 Row = 0; Row < 5; ++Row)
            for (int32 Column = 0; Column < 4; ++Column)
                Keys.Add({{-(94. + FKeyboard::Pitch * (Column + 2) + 5.), -435. - (Row - 2.55) * 20.5, 8.2},
                          Numbers[Row][Column]});
        return Keys;
    }();
    return Result;
}

// Seat millimetres to sheet pixels. The operator reads from +X to -X.
FVector2D Pixel(double X, double Y)
{
    return FVector2D((205. - X) * Scale, (Y + 505.) * Scale);
}

struct FQuads
{
    TArray<FVector> Points, Normals;
    TArray<FVector2D> UV;
    TArray<int32> Indices;

    void Add(const T& Seat, const FKeyCap& Cap, double Z, bool Bright)
    {
        const int32 First = Points.Num();
        const double Side = Cap.Half - .7, Front = .5 * Depth;
        for (const auto& [X, Y] :
             {TPair<double, double>(Side, -Front), {-Side, -Front}, {-Side, Front}, {Side, Front}})
        {
            Points.Add(Seat.TransformPosition(V(.1 * (Cap.X + X), -.1 * (Cap.Y + Y), .1 * Z)));
            Normals.Add(V::UpVector);
            const FVector2D P = Pixel(Cap.X + X, Cap.Y + Y);
            UV.Add(FVector2D(P.X / Width, (P.Y + (Bright ? Half : 0)) / Height));
        }
        Indices.Append({First, First + 1, First + 2, First, First + 2, First + 3});
    }
};
} // namespace

Keyboard::Keyboard(Fabric& Scene, const TArray<T>& Desks) : Seats(Desks)
{
    auto* Template = Scene.Finish(TEXT("Display"));
    if (!FApp::CanEverRender() || !Template)
        return;
    Legends.Reset(NewObject<UCanvasRenderTarget2D>(GetTransientPackage(), NAME_None, RF_Transient));
    Legends->ClearColor = FLinearColor::Black;
    Legends->TargetGamma = 1.f;
    Legends->Filter = TF_Trilinear;
    Legends->bAutoGenerateMips = true;
    Legends->InitCustomFormat(Width, Height, PF_B8G8R8A8, true);
    auto* Ink = UMaterialInstanceDynamic::Create(Template->Parent, Scene.Host);
    Ink->SetTextureParameterValue(TEXT("Surface"), Legends.Get());
    Ink->SetScalarParameterValue(TEXT("Brightness"), 1.f);
    for (auto** Mesh : {&Caps, &Lights})
    {
        *Mesh = NewObject<UProceduralMeshComponent>(Scene.Host, NAME_None, RF_Transient);
        (*Mesh)->SetupAttachment(Scene.Root);
        (*Mesh)->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        (*Mesh)->SetCastShadow(false);
        (*Mesh)->SetCanEverAffectNavigation(false);
        (*Mesh)->SetMaterial(0, Ink);
        (*Mesh)->RegisterComponent();
        ++Scene.DrawSets;
    }
    FQuads All;
    for (const T& Seat : Seats)
        for (const auto& Key : Prints())
            All.Add(Seat, Key.Cap, Level, false);
    Print();
    Caps->CreateMeshSection_LinearColor(0, All.Points, All.Indices, All.Normals, All.UV, {}, {}, false);
}

void Keyboard::Print()
{
    UWorld* World = Caps ? Caps->GetWorld() : nullptr;
    UFont* Font = UEngine::GetLargeFont();
    if (!World || !Font || Font->FontCacheType != EFontCacheType::Runtime || !FSlateApplication::IsInitialized())
        return;
    FSlateFontInfo Face = Font->GetLegacySlateFontInfo();
    const auto Measure = FSlateApplication::Get().GetRenderer()->GetFontMeasureService();
    UCanvas* Canvas = nullptr;
    FVector2D Size;
    FDrawToRenderTargetContext Context;
    UKismetRenderingLibrary::BeginDrawCanvasToRenderTarget(World, Legends.Get(), Canvas, Size, Context);
    if (!Canvas)
        return;
    for (const bool Bright : {false, true})
    {
        const FVector2D Offset(0., Bright ? Half : 0.);
        FCanvasTileItem Ground(Offset, FVector2D(Width, Half),
                               Bright ? FLinearColor(.030f, .155f, .40f) : FLinearColor(.0135f, .0145f, .0160f));
        Ground.BlendMode = SE_BLEND_Opaque;
        Canvas->DrawItem(Ground);
        for (const auto& Key : Prints())
        {
            TArray<FString> Lines;
            Key.Text.ParseIntoArray(Lines, TEXT("\n"));
            const bool Word = Lines.Num() == 1 && Lines[0].Len() > 1;
            const int32 Points = Word ? 17 : Lines.Num() == 2 ? 21 : 27;
            for (int32 I = 0; I < Lines.Num(); ++I)
            {
                const double Row = Lines.Num() == 2 ? (I ? 3.4 : -3.6) : 0.;
                Face.Size = Points;
                const FVector2D Extent(Measure->Measure(Lines[I], Face));
                FCanvasTextItem Item(Offset + Pixel(Key.Cap.X, Key.Cap.Y + Row) - .5 * Extent,
                                     FText::AsCultureInvariant(Lines[I]), Face,
                                     Bright ? FLinearColor::White : FLinearColor(.52f, .55f, .58f));
                Item.Draw(Canvas->Canvas);
            }
        }
    }
    UKismetRenderingLibrary::EndDrawCanvasToRenderTarget(World, Context);
    Legends->UpdateResourceImmediate(false);
}

void Keyboard::Press(int32 Desk, FKeyRef Key)
{
    if (Seats.IsValidIndex(Desk))
        Down.Emplace(Desk, Key);
}

void Keyboard::Show()
{
    // The first print requests the glyphs. They reach the font atlas a few
    // frames later, so the finished sheet needs another pass.
    if (Legends.IsValid() && Age < 90 && ++Age % 30 == 0)
        Print();
    if (Lights && Down != Lit)
    {
        Lit = Down;
        FQuads Keys;
        for (const auto& [Desk, Key] : Lit)
            Keys.Add(Seats[Desk], FKeyboard::Cap(Key), Level + .12, true);
        if (Lit.IsEmpty())
            Lights->ClearAllMeshSections();
        else
            Lights->CreateMeshSection_LinearColor(0, Keys.Points, Keys.Indices, Keys.Normals, Keys.UV, {}, {}, false);
    }
    Down.Reset();
}
} // namespace Canopy
