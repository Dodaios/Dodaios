#include "Review.h"

#include "CanvasItem.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Engine/Canvas.h"
#include "Engine/CanvasRenderTarget2D.h"
#include "Engine/Engine.h"
#include "Engine/Font.h"
#include "Engine/World.h"
#include "Fonts/SlateFontInfo.h"
#include "Kismet/KismetRenderingLibrary.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Misc/App.h"
#include "Misc/DateTime.h"
#include "ProceduralMeshComponent.h"
#include "UObject/Package.h"
#include "UObject/StrongObjectPtr.h"

namespace Canopy
{
namespace
{
using FColorInk = FLinearColor;
using FArray = TArray<TSharedPtr<FJsonValue>>;

FColorInk ColorOf(uint32 Hex)
{
    return FColorInk::FromSRGBColor(FColor((Hex >> 16) & 255, (Hex >> 8) & 255, Hex & 255));
}

J Child(const J& Source, const TCHAR* Key)
{
    const J* Result = nullptr;
    if (Source && Source->TryGetObjectField(Key, Result) && Result)
        return *Result;
    return {};
}

// Work only with the bounded text projection. No paths, resources, HTML or script execution.
int32 Boundary(const FString& Value, int32 Count)
{
    if (Count > 0 && Count < Value.Len() && Value[Count - 1] >= 0xd800 && Value[Count - 1] <= 0xdbff)
        --Count;
    return Count;
}

FString Clean(FString Value, int32 Limit, bool& Limited)
{
    if (Value.Len() > Limit)
    {
        Value = Value.Left(Boundary(Value, Limit - 1)) + TEXT("…");
        Limited = true;
    }
    for (TCHAR& C : Value)
    {
        if (C == '\t' || C == '\n' || C == '\r' || C == 0x2028 || C == 0x2029)
            C = ' ';
        if (C < 32 || (C >= 127 && C <= 159) || (C >= 0x202a && C <= 0x202e) || (C >= 0x2066 && C <= 0x2069) ||
            C == 0x200e || C == 0x200f || C == 0xfeff)
        {
            Limited = true;
            return {};
        }
    }
    return Value.TrimStartAndEnd();
}

FString Copy(const J& Source, const TCHAR* Key, int32 Limit, bool& Limited)
{
    FString Value;
    if (!Source || !Source->HasTypedField<EJson::String>(Key) || !Source->TryGetStringField(Key, Value))
        return {};
    return Clean(MoveTemp(Value), Limit, Limited);
}

int32 Number(const J& Source, const TCHAR* Key)
{
    double Value = 0.;
    if (!Source || !Source->HasTypedField<EJson::Number>(Key) || !Source->TryGetNumberField(Key, Value) ||
        !FMath::IsFinite(Value) || Value < 0. || Value > double(MAX_int32) || FMath::FloorToDouble(Value) != Value)
        return INDEX_NONE;
    return int32(Value);
}

bool Same(const FString& A, const FString& B)
{
    return A.Equals(B, ESearchCase::CaseSensitive);
}

struct FSectionCopy
{
    FString Heading;
    FString Body;

    bool operator==(const FSectionCopy& Other) const
    {
        return Same(Heading, Other.Heading) && Same(Body, Other.Body);
    }
};

struct FSiteCopy
{
    FString Title, Brand, Heading, Summary, Action, Footer, Background, Foreground, Accent;
    TArray<FString> Nav;
    TArray<FSectionCopy> Sections;
    bool Limited = false;

    bool Empty() const
    {
        return Title.IsEmpty() && Brand.IsEmpty() && Heading.IsEmpty() && Summary.IsEmpty() && Action.IsEmpty() &&
               Footer.IsEmpty() && Nav.IsEmpty() && Sections.IsEmpty();
    }

    bool operator==(const FSiteCopy& Other) const
    {
        if (Limited != Other.Limited || Nav.Num() != Other.Nav.Num() || Sections != Other.Sections)
            return false;
        for (int32 I = 0; I < Nav.Num(); ++I)
            if (!Same(Nav[I], Other.Nav[I]))
                return false;
        return Same(Title, Other.Title) && Same(Brand, Other.Brand) && Same(Heading, Other.Heading) &&
               Same(Summary, Other.Summary) && Same(Action, Other.Action) && Same(Footer, Other.Footer) &&
               Same(Background, Other.Background) && Same(Foreground, Other.Foreground) && Same(Accent, Other.Accent);
    }

    void Read(const J& Site)
    {
        if (!Site)
            return;
        Site->TryGetBoolField(TEXT("limited"), Limited);
        Title = Copy(Site, TEXT("title"), 240, Limited);
        Brand = Copy(Site, TEXT("brand"), 128, Limited);
        Heading = Copy(Site, TEXT("heading"), 360, Limited);
        Summary = Copy(Site, TEXT("summary"), 1600, Limited);
        Action = Copy(Site, TEXT("action"), 128, Limited);
        Footer = Copy(Site, TEXT("footer"), 640, Limited);
        Background = Copy(Site, TEXT("background"), 7, Limited);
        Foreground = Copy(Site, TEXT("foreground"), 7, Limited);
        Accent = Copy(Site, TEXT("accent"), 7, Limited);
        const FArray* Values = nullptr;
        if (Site->TryGetArrayField(TEXT("nav"), Values) && Values)
        {
            Limited = Limited || Values->Num() > 10;
            for (int32 I = 0; I < FMath::Min(10, Values->Num()); ++I)
            {
                const auto& Item = (*Values)[I];
                FString Value;
                if (Item && Item->Type == EJson::String && Item->TryGetString(Value))
                {
                    Value = Clean(MoveTemp(Value), 96, Limited);
                    if (!Value.IsEmpty())
                        Nav.Add(MoveTemp(Value));
                }
            }
        }
        Values = nullptr;
        if (Site->TryGetArrayField(TEXT("sections"), Values) && Values)
        {
            Limited = Limited || Values->Num() > 16;
            int32 Remaining = 12288;
            for (int32 I = 0; I < FMath::Min(16, Values->Num()); ++I)
            {
                if (Remaining < 2)
                {
                    Limited = true;
                    break;
                }
                const auto& Item = (*Values)[I];
                if (!Item || Item->Type != EJson::Object)
                    continue;
                const J Section = Item->AsObject();
                FSectionCopy Block;
                Block.Heading = Copy(Section, TEXT("heading"), 240, Limited);
                Block.Body = Copy(Section, TEXT("body"), FMath::Min(2048, Remaining), Limited);
                Remaining -= Block.Body.Len();
                if (!Block.Heading.IsEmpty() || !Block.Body.IsEmpty())
                    Sections.Add(MoveTemp(Block));
            }
        }
    }
};

struct FDay
{
    int32 Completed = INDEX_NONE;
    int32 Today = INDEX_NONE;
    int32 Checks = INDEX_NONE;
    TArray<int32> Week;

    bool operator==(const FDay&) const = default;

    void Read(const J& History)
    {
        if (!History)
            return;
        Completed = Number(History, TEXT("completed"));
        Today = Number(History, TEXT("today"));
        Checks = Number(History, TEXT("checks"));
        const FArray* Values = nullptr;
        if (!History->TryGetArrayField(TEXT("series"), Values) || !Values || Values->Num() != 7)
            return;
        for (const auto& Item : *Values)
        {
            double Value = 0.;
            if (!Item || Item->Type != EJson::Number || !Item->TryGetNumber(Value) || !FMath::IsFinite(Value) ||
                Value < 0. || Value > double(MAX_int32) || FMath::FloorToDouble(Value) != Value)
            {
                Week.Reset();
                return;
            }
            Week.Add(int32(Value));
        }
    }
};

struct FProjection
{
    FSiteCopy Site;
    FDay Day;
    FString DayTitle, WeekTitle, Today, Completed, Checks, Partial;

    void Read(const J& Frame)
    {
        Site.Read(Child(Frame, TEXT("site")));
        // Ignore unrelated history refreshes while the visitor reads a page.
        const J Words = Child(Frame, TEXT("words"));
        bool Ignored = false;
        if (Site.Empty())
        {
            Site = {};
            Day.Read(Child(Frame, TEXT("history")));
            DayTitle = Copy(Words, TEXT("review_day"), 160, Ignored);
            WeekTitle = Copy(Words, TEXT("review_week"), 160, Ignored);
            Today = Copy(Words, TEXT("review_today"), 160, Ignored);
            Completed = Copy(Words, TEXT("review_completed"), 160, Ignored);
            Checks = Copy(Words, TEXT("review_checks"), 160, Ignored);
        }
        else if (Site.Limited)
            Partial = Copy(Words, TEXT("review_limited"), 160, Ignored);
    }

    bool operator==(const FProjection& Other) const
    {
        return Site == Other.Site && Day == Other.Day && Same(DayTitle, Other.DayTitle) &&
               Same(WeekTitle, Other.WeekTitle) && Same(Today, Other.Today) && Same(Completed, Other.Completed) &&
               Same(Checks, Other.Checks) && Same(Partial, Other.Partial);
    }
};

FColorInk Swatch(const FString& Code, uint32 Fallback)
{
    if (Code.Len() != 7 || Code[0] != '#')
        return ColorOf(Fallback);
    uint32 Packed = 0;
    for (int32 I = 1; I < 7; ++I)
    {
        const TCHAR C = FChar::ToUpper(Code[I]);
        if (C >= '0' && C <= '9')
            Packed = Packed * 16 + (C - '0');
        else if (C >= 'A' && C <= 'F')
            Packed = Packed * 16 + (C - 'A' + 10);
        else
            return ColorOf(Fallback);
    }
    return ColorOf(Packed);
}

float Luminance(const FColorInk& C)
{
    return C.R * .2126f + C.G * .7152f + C.B * .0722f;
}

float Contrast(const FColorInk& A, const FColorInk& B)
{
    const float X = Luminance(A) + .05f;
    const float Y = Luminance(B) + .05f;
    return FMath::Max(X, Y) / FMath::Min(X, Y);
}

FColorInk Readable(const FColorInk& Desired, const FColorInk& Ground)
{
    if (Contrast(Desired, Ground) >= 4.5f)
        return Desired;
    return Luminance(Ground) > .179f ? FColorInk::Black : FColorInk::White;
}

FColorInk Blend(const FColorInk& A, const FColorInk& B, float Amount)
{
    return A * (1.f - Amount) + B * Amount;
}

enum class EFace : uint8
{
    Text,
    Title,
    Numeral
};

struct FLine
{
    FString Content;
    FVector2D Position;
    FColorInk Color;
    float Size;
    EFace Face;
};

struct FSheet
{
    float Width = 0.f;
    float Height = 0.f;
    float Bottom = 0.f;
    FColorInk Ground;
    FColorInk Accent;
    TArray<FCanvasUVTri> Shapes;
    TArray<FLine> Lines;

    void Triangle(FVector2D A, FVector2D B, FVector2D C, FColorInk Color)
    {
        FCanvasUVTri& Face = Shapes.AddDefaulted_GetRef();
        Face.V0_Pos = A;
        Face.V1_Pos = B;
        Face.V2_Pos = C;
        Face.V0_UV = Face.V1_UV = Face.V2_UV = FVector2D::ZeroVector;
        Face.V0_Color = Face.V1_Color = Face.V2_Color = Color;
    }

    void Rect(float X, float Y, float W, float H, FColorInk Color)
    {
        if (W <= 0.f || H <= 0.f)
            return;
        Triangle({X, Y}, {X + W, Y}, {X + W, Y + H}, Color);
        Triangle({X, Y}, {X + W, Y + H}, {X, Y + H}, Color);
    }

    void Rule(FVector2D A, FVector2D B, float Stroke, FColorInk Color)
    {
        const FVector2D D = (B - A).GetSafeNormal();
        const FVector2D N = FVector2D(-D.Y, D.X) * (.5f * Stroke);
        Triangle(A + N, A - N, B - N, Color);
        Triangle(A + N, B - N, B + N, Color);
    }

    void Disc(float X, float Y, float R, FColorInk Color)
    {
        FVector2D Prev(X + R, Y);
        for (int32 I = 1; I <= 28; ++I)
        {
            const float Angle = I * (2.f * UE_PI / 28.f);
            const FVector2D P(X + R * FMath::Cos(Angle), Y + R * FMath::Sin(Angle));
            Triangle({X, Y}, Prev, P, Color);
            Prev = P;
        }
    }
};

// Keep line breaks in logical display pixels. The two viewports share the content,
// but neither the text flow nor the resulting page height is shared.
class FTypesetter
{
public:
    FTypesetter(UCanvas& Surface, FSheet& Page, bool Portrait)
        : Canvas(Surface), Sheet(Page), Phone(Portrait), W(Portrait ? 540.f : 1280.f),
          H(W * Surface.SizeY / Surface.SizeX), Margin(Portrait ? 36.f : 69.f), Inner(W - 2.f * Margin)
    {
        Fonts[0] = UEngine::GetMediumFont();
        if (!Fonts[0])
            Fonts[0] = UEngine::GetSmallFont();
        Fonts[1] = UEngine::GetLargeFont();
        Fonts[2] = UEngine::GetMonospaceFont();
        for (int32 I = 0; I < 3; ++I)
        {
            if (!Fonts[I])
                Fonts[I] = Fonts[0];
            float Width = 0.f, Height = 0.f;
            if (Fonts[I])
                Canvas.StrLen(Fonts[I], TEXT("Ag"), Width, Height);
            Heights[I] = FMath::Max(1.f, Height);
        }
    }

    bool Ready() const { return Fonts[0] != nullptr; }

    void Compose(const FProjection& Data, const FDateTime& Now)
    {
        Sheet = {};
        Sheet.Width = W;
        Sheet.Height = H;
        Sheet.Shapes.Reserve(400);
        Sheet.Lines.Reserve(48);
        if (Data.Site.Empty())
            Studio(Data, Now);
        else
            Website(Data.Site, Data.Partial);
    }

    void Paint(float Scroll)
    {
        const float Scale = Canvas.SizeX / W;
        const float Travel = Sheet.Bottom - H;
        const int32 Copies = Scroll > Travel + 0.5f ? 2 : 1;
        FSheet Batch;
        Batch.Shapes.Reserve(Sheet.Shapes.Num() + 4);
        Batch.Rect(0, 0, float(Canvas.SizeX), float(Canvas.SizeY), Sheet.Ground);
        // Wrap forwards through one viewport. Long pages never rewind at speed.
        for (int32 Cycle = 0; Cycle < Copies; ++Cycle)
        {
            const float Start = Scroll - Cycle * Sheet.Bottom;
            const FVector2D Offset(0., Start);
            for (const FCanvasUVTri& Face : Sheet.Shapes)
            {
                if (FMath::Max3(Face.V0_Pos.Y, Face.V1_Pos.Y, Face.V2_Pos.Y) < Start ||
                    FMath::Min3(Face.V0_Pos.Y, Face.V1_Pos.Y, Face.V2_Pos.Y) > Start + H)
                    continue;
                FCanvasUVTri& Target = Batch.Shapes.Add_GetRef(Face);
                Target.V0_Pos = (Face.V0_Pos - Offset) * Scale;
                Target.V1_Pos = (Face.V1_Pos - Offset) * Scale;
                Target.V2_Pos = (Face.V2_Pos - Offset) * Scale;
            }
        }
        if (Travel > 1.f && Copies == 1)
        {
            const float Fraction = H / Sheet.Bottom;
            const float Bar = FMath::Max(25.f, Fraction * H);
            Batch.Rect((W - 5.f) * Scale, (H - Bar) * Scroll / Travel * Scale, 5.f * Scale, Bar * Scale,
                       Sheet.Accent);
        }
        Canvas.K2_DrawTriangle(nullptr, MoveTemp(Batch.Shapes));
        for (int32 Cycle = 0; Cycle < Copies; ++Cycle)
            PrintLines(Scroll - Cycle * Sheet.Bottom, Scale);
    }

    void PrintLines(float Scroll, float Scale)
    {
        const FVector2D Offset(0., Scroll);
        for (const FLine& Run : Sheet.Lines)
        {
            if (Run.Position.Y + Run.Size * 1.35f < Scroll || Run.Position.Y > Scroll + H)
                continue;
            const int32 Index = int32(Run.Face);
            UFont* Font = Fonts[Index];
            const float Factor = Run.Size * Scale / Heights[Index];
            const FVector2D Placed = (Run.Position - Offset) * Scale;
            const FVector2D Origin(FMath::RoundToDouble(Placed.X), FMath::RoundToDouble(Placed.Y));
            if (Font->FontCacheType == EFontCacheType::Runtime && Factor > 1.1f)
            {
                FSlateFontInfo Info = Font->GetLegacySlateFontInfo();
                Info.Size = FMath::Max(1.f, Info.Size * Factor);
                FCanvasTextItem Item(Origin, FText::AsCultureInvariant(Run.Content), Info, Run.Color);
                Item.Draw(Canvas.Canvas);
            }
            else
            {
                FCanvasTextItem Item(Origin, FText::AsCultureInvariant(Run.Content), Font, Run.Color);
                Item.Scale = FVector2D(Factor, Factor);
                Item.BlendMode = SE_BLEND_Translucent;
                Item.Draw(Canvas.Canvas);
            }
        }
    }

private:
    UCanvas& Canvas;
    FSheet& Sheet;
    const bool Phone;
    const float W, H, Margin, Inner;
    UFont* Fonts[3] = {};
    float Heights[3] = {};

    float WidthOf(const FString& Value, float Size, EFace Face)
    {
        float Width = 0.f, Height = 0.f;
        Canvas.StrLen(Fonts[int32(Face)], Value, Width, Height);
        return Width * Size / Heights[int32(Face)];
    }

    int32 Prefix(const FString& Value, float Size, float Width, EFace Face)
    {
        int32 Low = 0, High = Value.Len();
        while (Low < High)
        {
            const int32 Mid = (Low + High + 1) / 2;
            if (WidthOf(Value.Left(Boundary(Value, Mid)), Size, Face) <= Width)
                Low = Mid;
            else
                High = Mid - 1;
        }
        return Boundary(Value, Low);
    }

    // Fit by the selected face's actual glyph advance. Keep counts intact even
    // when a translated label or a long website name consumes most of a column.
    float Single(FString Value, float X, float Y, float Size, float MaxWidth, FColorInk Ink, EFace Face = EFace::Text,
                 float Align = 0.f, bool All = false)
    {
        if (Value.IsEmpty() || MaxWidth < 2.f)
            return 0.f;
        const float Initial = Size;
        float Advance = WidthOf(Value, Size, Face);
        if (Advance > MaxWidth)
        {
            Size *= FMath::Max(All ? 0.f : .78f, MaxWidth / Advance);
            Advance = WidthOf(Value, Size, Face);
        }
        if (Advance > MaxWidth + .01f)
        {
            const FString Tail(TEXT("…"));
            const float Available = MaxWidth - WidthOf(Tail, Size, Face);
            if (Available < 1.f)
                return 0.f;
            Value = Value.Left(Prefix(Value, Size, Available, Face)) + Tail;
            Advance = WidthOf(Value, Size, Face);
        }
        Sheet.Lines.Add(
            FLine{MoveTemp(Value), {X + (MaxWidth - Advance) * Align, Y + (Initial - Size) * .5f}, Ink, Size, Face});
        return Advance;
    }

    float Paragraph(const FString& Value, float X, float Y, float Size, float MaxWidth, FColorInk Ink,
                    EFace Face = EFace::Text, float Leading = 1.23f)
    {
        int32 Cursor = 0;
        while (Cursor < Value.Len())
        {
            while (Cursor < Value.Len() && FChar::IsWhitespace(Value[Cursor]))
                ++Cursor;
            if (Cursor >= Value.Len())
                break;
            // A bounded window keeps long unbroken words and CJK paragraphs linear.
            const int32 End = Boundary(Value, FMath::Min(Cursor + 256, Value.Len()));
            const FString Buffer = Value.Mid(Cursor, End - Cursor);
            int32 Take = Prefix(Buffer, Size, MaxWidth, Face);
            if (Take == 0)
                Take = FMath::Min(2, Buffer.Len());
            if (Take < Buffer.Len() && !FChar::IsWhitespace(Buffer[Take]))
            {
                int32 BreakAt = Take;
                while (BreakAt > 0 && !FChar::IsWhitespace(Buffer[BreakAt - 1]))
                    --BreakAt;
                if (BreakAt > 0)
                    Take = BreakAt;
            }
            FString Line = Buffer.Left(Take).TrimEnd();
            Single(MoveTemp(Line), X, Y, Size, MaxWidth, Ink, Face);
            Y += Size * Leading;
            Cursor += Take;
        }
        return Y;
    }

    float Navigation(const FSiteCopy& Site, const FString& Brand, FColorInk Ink)
    {
        const float NavSize = Phone ? 21.f : 22.f;
        const float Gap = Phone ? 21.f : 28.f;
        TArray<float, TInlineAllocator<10>> Lengths;
        float RowWidth = 0.f;
        for (const FString& Entry : Site.Nav)
        {
            const float Length = FMath::Min(Inner, WidthOf(Entry, NavSize, EFace::Text) + 2.f);
            RowWidth += Length + (Lengths.IsEmpty() ? 0.f : Gap);
            Lengths.Add(Length);
        }
        const float BrandSize = Phone ? 32.f : 35.f;
        const bool Together =
            !Phone && !Brand.IsEmpty() && !Site.Nav.IsEmpty() &&
            RowWidth + FMath::Min(WidthOf(Brand, BrandSize, EFace::Title), Inner * .43f) + 52.f <= Inner;
        float Top = Phone ? 31.f : 37.f;
        if (!Brand.IsEmpty())
        {
            Single(Brand, Margin, Top, BrandSize, Together ? Inner - RowWidth - 52.f : Inner, Ink, EFace::Title);
            Top += Together ? 7.f : BrandSize + 15.f;
        }
        float X = Together ? W - Margin - RowWidth : Margin;
        for (int32 I = 0; I < Site.Nav.Num(); ++I)
        {
            if (!Together && X + Lengths[I] > W - Margin + .01f)
            {
                Top += NavSize + 10.f;
                X = Margin;
            }
            Single(Site.Nav[I], X, Top, NavSize, Lengths[I], Ink);
            X += Lengths[I] + Gap;
        }
        if (!Site.Nav.IsEmpty())
            Top += NavSize + 18.f;
        if (!Brand.IsEmpty() || !Site.Nav.IsEmpty())
            Sheet.Rect(Margin, Top, Inner, 1.4f, Blend(Sheet.Ground, Ink, .25f));
        return Top;
    }

    float Action(const FString& Value, float X, float Y, float Available, FColorInk Ink)
    {
        if (Value.IsEmpty())
            return Y;
        const float Size = Phone ? 23.f : 24.f;
        const float Width = FMath::Min(Available, WidthOf(Value, Size, EFace::Text) + 93.f);
        Sheet.Rect(X, Y, Width, 63, Sheet.Accent);
        Single(Value, X + 22, Y + (63.f - Size) * .5f, Size, Width - 80, Ink);
        const float Right = X + Width - 23.f;
        Sheet.Rule({Right - 18., Y + 31.5}, {Right, Y + 31.5}, 2.4f, Ink);
        Sheet.Rule({Right - 8., Y + 23.5}, {Right, Y + 31.5}, 2.4f, Ink);
        Sheet.Rule({Right - 8., Y + 39.5}, {Right, Y + 31.5}, 2.4f, Ink);
        return Y + 63.f;
    }

    void Website(const FSiteCopy& Site, const FString& Partial)
    {
        Sheet.Ground = Swatch(Site.Background, 0xf5f2eb);
        const FColorInk Ink = Readable(Swatch(Site.Foreground, 0x1b2624), Sheet.Ground);
        Sheet.Accent = Swatch(Site.Accent, 0xc34e2d);
        if (Contrast(Sheet.Ground, Sheet.Accent) < 1.36f)
            Sheet.Accent = Blend(Sheet.Accent, Ink, .57f);
        const FColorInk ActionInk = Readable(Sheet.Ground, Sheet.Accent);
        const FColorInk KeyInk = Contrast(Sheet.Accent, Sheet.Ground) >= 3.f ? Sheet.Accent : Ink;
        const FColorInk CopyInk = Readable(Blend(Ink, Sheet.Ground, .13f), Sheet.Ground);
        const FString& Lead = Site.Heading.IsEmpty() ? Site.Title : Site.Heading;
        FString Brand = Site.Brand;
        if (Brand.IsEmpty() && !Site.Title.Equals(Lead))
            Brand = Site.Title;
        Sheet.Rect(0, 0, W, 7, Sheet.Accent);
        float Top = Navigation(Site, Brand, Ink);
        if (!Partial.IsEmpty())
        {
            Top += 16.f;
            Sheet.Disc(Margin + 5.f, Top + 10.f, 5.f, KeyInk);
            Single(Partial, Margin + 22.f, Top, 20.f, Inner - 22.f, KeyInk);
            Top += 25.f;
        }
        const bool HasLead = !Lead.IsEmpty() || !Site.Summary.IsEmpty() || !Site.Action.IsEmpty();
        if (HasLead)
        {
            Top += Phone ? 48.f : 62.f;
            if (!Site.Title.IsEmpty() && !Same(Site.Title, Lead) && !Same(Site.Title, Brand))
            {
                Top = Paragraph(Site.Title, Margin, Top, Phone ? 21.f : 23.f, Inner, KeyInk);
                Top += 15.f;
            }
            const bool Spread = !Phone && !Lead.IsEmpty() && (!Site.Summary.IsEmpty() || !Site.Action.IsEmpty());
            const float HeadWidth = Spread ? Inner * .566f : Inner;
            const float Start = Top;
            const float Preferred = Phone ? 65.f : (Spread ? 91.f : 102.f);
            const float Total = WidthOf(Lead, Preferred, EFace::Title);
            const float HeadSize = FMath::Clamp(Preferred * (HeadWidth * 3.23f) / FMath::Max(Total, 1.f),
                                                Phone ? 46.f : 61.f, Preferred);
            const float HeadingEnd = Paragraph(Lead, Margin, Top, HeadSize, HeadWidth, Ink, EFace::Title, 1.058f);
            const float Right = Spread ? Margin + Inner * .636f : Margin;
            const float Measure = W - Margin - Right;
            float TextTop = Spread ? Start + 9.f : HeadingEnd + (Lead.IsEmpty() ? 0.f : 26.f);
            TextTop = Paragraph(Site.Summary, Right, TextTop, Phone ? 26.f : 28.f, Measure, CopyInk);
            if (!Site.Action.IsEmpty())
                TextTop =
                    Action(Site.Action, Right, TextTop + (Site.Summary.IsEmpty() ? 0.f : 28.f), Measure, ActionInk);
            Top = FMath::Max(TextTop, HeadingEnd);
            if (Spread)
                Sheet.Rect(Margin + Inner * .60f, Start + 8.f, 2.f, FMath::Max(1.f, Top - Start - 8.f),
                           Blend(Sheet.Ground, Ink, .17f));
            Top = FMath::Max(Top + (Phone ? 59.f : 67.f), Phone ? 456.f : 408.f);
        }
        else
            Top += 30.f;

        // A numbered index is derived solely from the order of the supplied sections.
        for (int32 I = 0; I < Site.Sections.Num(); ++I)
        {
            const FSectionCopy& Entry = Site.Sections[I];
            const float Start = Top;
            const bool Split = !Phone && !Entry.Heading.IsEmpty() && !Entry.Body.IsEmpty();
            const float Offset = Phone ? 0.f : 86.f;
            const float HeadingWidth = Split ? Inner * .345f : Inner - Offset;
            const float BodyX = Split ? Margin + Inner * .486f : Margin + Offset;
            const float HeadingSize = Phone ? 39.f : 46.f;
            const float HeadTop = Start + (Phone ? 65.f : 43.f);
            Sheet.Rect(Margin, Start, Inner, 1.6f, Blend(Sheet.Ground, Ink, .31f));
            Sheet.Rect(Margin, Start, Phone ? 42.f : 56.f, 5.f, Sheet.Accent);
            Single(FString::Printf(TEXT("%02d"), I + 1), Margin, Start + (Phone ? 23.f : 47.f), Phone ? 22.f : 25.f,
                   65.f, KeyInk, EFace::Numeral);
            const float EndHead = Paragraph(Entry.Heading, Margin + Offset, HeadTop, HeadingSize, HeadingWidth, Ink,
                                            EFace::Title, 1.092f);
            const float BodyTop = Split ? HeadTop + 6.f : EndHead + (Entry.Heading.IsEmpty() ? 0.f : 15.f);
            const float EndBody =
                Paragraph(Entry.Body, BodyX, BodyTop, Phone ? 25.f : 26.f, W - Margin - BodyX, CopyInk);
            Top = FMath::Max(EndHead, EndBody) + (Phone ? 42.f : 51.f);
        }
        if (!Site.Footer.IsEmpty())
        {
            Top = FMath::Max(Top, H - 94.f);
            Sheet.Rect(Margin, Top, Inner, 1.3f, Blend(Sheet.Ground, Ink, .28f));
            Top = Paragraph(Site.Footer, Margin, Top + 24.f, Phone ? 21.f : 22.f, Inner, CopyInk);
        }
        Sheet.Bottom = FMath::Max(H, Top + 36.f);
    }

    void Metric(const FString& Label, int32 Value, float X, float Y, float Space, float TypeSize, FColorInk Ink,
                FColorInk Caption)
    {
        if (Value == INDEX_NONE)
            return;
        Single(Label, X, Y, Phone ? 22.f : 24.f, Space, Caption);
        Single(FString::FromInt(Value), X, Y + 30, TypeSize, Space, Ink, EFace::Title, 0.f, true);
    }

    void Week(const FProjection& Data, const FDateTime& Now, float X, float Y, float Width, float Height)
    {
        const FColorInk Deep = ColorOf(0x102e30);
        const FColorInk Cream = ColorOf(0xfff8ea);
        const FColorInk Quiet = ColorOf(0xb9cfc5);
        const FColorInk Emphasis = ColorOf(0xffb35d);
        const float Inset = Phone ? 26.f : 39.f;
        Sheet.Rect(X, Y, Width, Height, Deep);
        Single(Data.WeekTitle, X + Inset, Y + Inset, Phone ? 26.f : 29.f, Width - 2 * Inset, Cream, EFace::Title);
        const float Step = (Width - 2 * Inset) / 7.f;
        const float Baseline = Y + Height - (Phone ? 71.f : 81.f);
        const float Room = Height - (Phone ? 197.f : 231.f);
        int32 Max = 1;
        for (int32 Value : Data.Day.Week)
            Max = FMath::Max(Max, Value);
        const FColorInk Grid = Blend(Deep, Quiet, .155f);
        for (int32 I = 0; I <= 3; ++I)
            Sheet.Rect(X + Inset, Baseline - I * Room / 3.f, Width - 2 * Inset, 1.3f, Grid);
        for (int32 I = 0; I < 7; ++I)
        {
            const int32 Count = Data.Day.Week[I];
            const float Start = X + Inset + I * Step;
            const float Bar = float(Count) / float(Max) * Room;
            const FColorInk Tint = I == 6 ? Emphasis : Quiet;
            const float Mid = Start + Step * .5f;
            Sheet.Rect(Mid - Step * .186f, Baseline - Bar, Step * .372f, Bar, Tint);
            Single(FString::FromInt(Count), Start, Baseline - Bar - 36, Phone ? 20.f : 24.f, Step, Tint,
                   EFace::Numeral, .5f, true);
            const FDateTime Day = Now - FTimespan::FromDays(6 - I);
            Single(FString::Printf(TEXT("%02d"), Day.GetDay()), Start, Baseline + 19, Phone ? 21.f : 23.f, Step, Tint,
                   EFace::Numeral, .5f);
            if (I == 6)
                Sheet.Disc(Mid, Baseline + 54, 3.8f, Emphasis);
        }
    }

    void Studio(const FProjection& Data, const FDateTime& Now)
    {
        Sheet.Ground = ColorOf(0xf6f1e7);
        Sheet.Accent = ColorOf(0xb5471e);
        Sheet.Bottom = H;
        const FColorInk Ink = ColorOf(0x102e30);
        const FColorInk Soft = ColorOf(0x505c56);
        const FColorInk Rule = ColorOf(0xcacbc1);
        const FString Clock = FString::Printf(TEXT("%02d:%02d"), Now.GetHour(), Now.GetMinute());
        const FString Date = FString::Printf(TEXT("%04d / %02d / %02d"), Now.GetYear(), Now.GetMonth(), Now.GetDay());
        const bool HasWeek = Data.Day.Week.Num() == 7;
        const int32 TodayCount =
            Data.Day.Today != INDEX_NONE ? Data.Day.Today : (HasWeek ? Data.Day.Week.Last() : INDEX_NONE);
        const float Left = Phone ? Inner : Inner * .397f;
        const float Top = Phone ? 38.f : 51.f;
        const float Header = Top + (Phone ? 59.f : 68.f);
        Sheet.Rect(0, 0, W, 7, Sheet.Accent);
        for (int32 I = 0; I < 3; ++I)
        {
            const float X = Margin + 6.f + I * 12.f;
            Sheet.Rule({X, Top + 29.}, {X + 9., Top + 6.}, 6.5f, Sheet.Accent);
        }
        Single(TEXT("DODAIOS"), Margin + 54.f, Top, Phone ? 32.f : 36.f, Left - 54.f, Ink, EFace::Title);
        if (TodayCount != INDEX_NONE)
            Single(Clock, W - Margin - 111, Top + 4.f, 28.f, 111, Soft, EFace::Numeral, 1.f, true);
        if (!Phone)
            Single(Date, W - Margin - 427, Top + 4.f, 24.f, 270, Soft, EFace::Numeral, 1.f, true);
        Sheet.Rect(Margin, Header, Inner, 1.6f, Rule);
        // Time progress uses the real local day. A missing metric never becomes zero.
        const float DayProgress = (Now.GetHour() * 60.f + Now.GetMinute()) / 1440.f;
        Sheet.Rect(Margin, Header, Inner * DayProgress, 3.3f, Sheet.Accent);
        const float Start = Header + (Phone ? 29.f : 51.f);
        if (Phone)
            Single(Date, Margin, Start, 21.f, Inner, Soft, EFace::Numeral);
        const float TitleY = Start + (Phone ? 36.f : 0.f);
        Single(Data.DayTitle, Margin, TitleY, Phone ? 45.f : 51.f, Left, Ink, EFace::Title);
        if (TodayCount != INDEX_NONE)
        {
            const float Size = Phone ? 134.f : 172.f;
            const float NumberY = TitleY + (Phone ? 58.f : 86.f);
            Single(FString::FromInt(TodayCount), Margin, NumberY, Size, Left, Sheet.Accent, EFace::Title, 0.f, true);
            Single(Data.Today, Margin, NumberY + Size + 3, Phone ? 23.f : 26.f, Left, Soft);
        }
        else
        {
            Single(Clock, Margin, TitleY + 80, Phone ? 110.f : 130.f, Left, Sheet.Accent, EFace::Title, 0.f, true);
        }
        const float MetricY = Phone ? 439.f : 511.f;
        const bool Both = Data.Day.Completed != INDEX_NONE && Data.Day.Checks != INDEX_NONE;
        if (Data.Day.Completed != INDEX_NONE || Data.Day.Checks != INDEX_NONE)
        {
            Sheet.Rect(Margin, MetricY - 23, Left, 1.5f, Rule);
            Metric(Data.Completed, Data.Day.Completed, Margin, MetricY, Both ? Left * .47f : Left,
                   Phone ? 55.f : 64.f, Ink, Soft);
            Metric(Data.Checks, Data.Day.Checks, Margin + (Both ? Left * .533f : 0.f), MetricY,
                   Both ? Left * .467f : Left, Phone ? 55.f : 64.f, Ink, Soft);
        }
        const float Aside = Phone ? Margin : Margin + Inner * .452f;
        const float AsideTop = Phone ? 561.f : Start;
        const float Available = W - Margin - Aside;
        const float Tall = H - AsideTop - (Phone ? 31.f : 64.f);
        if (HasWeek)
        {
            Week(Data, Now, Aside, AsideTop, Available, Tall);
        }
        else
        {
            // A clock dial is the only fallback when no seven-day series was delivered.
            const float Radius = .39f * FMath::Min(Available, Tall);
            const float Cx = Aside + Available * .5f, Cy = AsideTop + Tall * .5f;
            Sheet.Disc(Cx, Cy, Radius, Ink);
            auto PointAt = [=](float Turn, float Distance)
            {
                const float A = (Turn - .25f) * (2.f * UE_PI);
                return FVector2D(Cx + Distance * FMath::Cos(A), Cy + Distance * FMath::Sin(A));
            };
            for (int32 I = 0; I < 60; ++I)
                Sheet.Rule(PointAt(I / 60.f, Radius * (I % 5 ? .891f : .806f)), PointAt(I / 60.f, Radius * .926f),
                           I % 5 ? 1.5f : 3.7f, Sheet.Ground);
            Sheet.Rule({Cx, Cy}, PointAt(DayProgress * 2.f, Radius * .491f), 10.f, Sheet.Ground);
            Sheet.Rule({Cx, Cy}, PointAt(Now.GetMinute() / 60.f, Radius * .724f), 6.f, Sheet.Ground);
            Sheet.Disc(Cx, Cy, 10.f, ColorOf(0xffb35d));
        }
    }
};

struct FReviewPanel
{
    TWeakObjectPtr<UProceduralMeshComponent> Mesh;
    TWeakObjectPtr<UMaterialInstanceDynamic> Material;
    TStrongObjectPtr<UCanvasRenderTarget2D> Target;
    V Centre = V::ZeroVector;
    V Normal = V::RightVector;
    bool Phone = false;
    bool Dirty = true;
    bool Watching = false;
    double Started = 0.;
    int32 LastPixel = INDEX_NONE;
    int64 Minute = -1;
    FSheet Page;

    void Mount(Fabric& Scene, const Fixture* Mark, UMaterialInstanceDynamic* Base, bool Portrait)
    {
        if (!Mark || !Base || !Base->Parent.Get() || !Scene.Host || !Scene.Root || !FMath::IsFinite(Mark->W) ||
            !FMath::IsFinite(Mark->H) || Mark->W < 1. || Mark->H < 1.)
            return;
        UProceduralMeshComponent* Plane = NewObject<UProceduralMeshComponent>(Scene.Host, NAME_None, RF_Transient);
        UMaterialInstanceDynamic* Ink = UMaterialInstanceDynamic::Create(Base->Parent.Get(), Plane);
        if (!Ink)
        {
            Plane->DestroyComponent();
            return;
        }
        Ink->CopyParameterOverrides(Base);
        Phone = Portrait;
        const int32 Width = Phone ? 864 : 1792;
        const int32 Height = Phone ? 1536 : 1008;
        Target.Reset(NewObject<UCanvasRenderTarget2D>(GetTransientPackage(), NAME_None, RF_Transient));
        Target->ClearColor = FColorInk::Black;
        Target->TargetGamma = 1.f;
        Target->Filter = TF_Trilinear;
        Target->bAutoGenerateMips = true;
        Target->AddressX = TA_Clamp;
        Target->AddressY = TA_Clamp;
        Target->InitCustomFormat(Width, Height, PF_B8G8R8A8, true);
        Ink->SetTextureParameterValue(TEXT("Surface"), Target.Get());

        const double A = Mark->W * .5, B = Mark->H * .5;
        const TArray<V> Vertices{{-A, .15, B}, {A, .15, B}, {A, .15, -B}, {-A, .15, -B}};
        const TArray<FVector2D> UV{{0., 0.}, {1., 0.}, {1., 1.}, {0., 1.}};
        const TArray<int32> Indices{0, 1, 2, 0, 2, 3};
        TArray<V> Normals;
        Normals.Init(V::RightVector, 4);
        TArray<FProcMeshTangent> Tangents;
        Tangents.Init(FProcMeshTangent(1.f, 0.f, 0.f), 4);
        Plane->SetCollisionEnabled(ECollisionEnabled::NoCollision);
        Plane->SetCastShadow(false);
        Plane->SetGenerateOverlapEvents(false);
        Plane->SetCanEverAffectNavigation(false);
        Plane->SetupAttachment(Scene.Root);
        Plane->CreateMeshSection_LinearColor(0, Vertices, Indices, Normals, UV, {}, Tangents, false);
        Plane->SetRelativeTransform(Mark->Location);
        Plane->SetMaterial(0, Ink);
        Plane->SetVisibility(false);
        Plane->RegisterComponent();
        Centre = Plane->GetComponentLocation();
        Normal = Plane->GetComponentTransform().GetUnitAxis(EAxis::Y);
        Mesh = Plane;
        Material = Ink;
    }

    ~FReviewPanel()
    {
        if (UProceduralMeshComponent* Plane = Mesh.Get())
            Plane->DestroyComponent();
        Target.Reset();
    }

    void Invalidate()
    {
        Page = {};
        LastPixel = INDEX_NONE;
        Dirty = true;
        Watching = false;
        if (UProceduralMeshComponent* Plane = Mesh.Get())
            Plane->SetVisibility(false);
    }

    int32 Scroll(double Seconds) const
    {
        const double Travel = double(Page.Bottom - Page.Height);
        if (!Watching || Dirty || Travel < 1.)
            return 0;
        const int32 Pages = FMath::Max(1, FMath::CeilToInt(Travel / (Page.Height * .72)));
        // A held first frame, eased reading steps, then a short return to the title.
        const double Elapsed = FMath::Max(0., Seconds - Started);
        const double Time = FMath::FloorToDouble(Elapsed * 16.) / 16.;
        const double Run = Pages * 8.;
        const double At = FMath::Fmod(Time, Run + 9.6);
        if (At < 6.)
            return 0;
        if (At >= Run + 6.)
            return FMath::RoundToInt(Travel + Page.Height * FMath::SmoothStep(Run + 6., Run + 9.6, At));
        const double Row = FMath::FloorToDouble((At - 6.) / 8.);
        const double Phase = At - 6. - Row * 8.;
        return FMath::RoundToInt(Travel * (Row + FMath::SmoothStep(0., 2.7, Phase)) / Pages);
    }

    void Tick(UWorld* World, const FProjection& Data, const FDateTime& Now, double Seconds, V Eye)
    {
        if (!Mesh.IsValid() || !Target.IsValid())
            return;
        const V Offset = Eye - Centre;
        const bool Near =
            V::DotProduct(Offset, Normal) > 0. && Offset.SizeSquared() < FMath::Square(Watching ? 1580. : 1320.);
        if (!Watching || Seconds < Started)
            Started = Seconds;
        Watching = Near;
        const int64 CurrentMinute = Data.Site.Empty() ? Now.GetTicks() / ETimespan::TicksPerMinute : -1;
        if (CurrentMinute != Minute)
            Dirty = true;
        const int32 Pixel = Scroll(Seconds);
        if (!Dirty && Pixel == LastPixel)
            return;

        UCanvas* Canvas = nullptr;
        FVector2D Size;
        FDrawToRenderTargetContext Context;
        UKismetRenderingLibrary::BeginDrawCanvasToRenderTarget(World, Target.Get(), Canvas, Size, Context);
        if (!Canvas)
            return;
        FTypesetter Layout(*Canvas, Page, Phone);
        const bool Ready = Layout.Ready() && Canvas->Canvas && Canvas->SizeX > 0 && Canvas->SizeY > 0;
        if (Ready)
        {
            if (Dirty)
                Layout.Compose(Data, Now);
            Layout.Paint(float(Pixel));
        }
        UKismetRenderingLibrary::EndDrawCanvasToRenderTarget(World, Context);
        if (!Ready)
            return;
        Target->UpdateResourceImmediate(false);
        Dirty = false;
        LastPixel = Pixel;
        Minute = CurrentMinute;
        if (!Mesh->IsVisible())
            Mesh->SetVisibility(true);
    }
};
} // namespace

struct Review::FState
{
    TWeakObjectPtr<UWorld> World;
    TWeakObjectPtr<UMaterialInstanceDynamic> Template;
    FReviewPanel Main, Phone;
    FProjection Current;
    float Brightness = -1.f;

    FState(Fabric& Scene, Library* Space)
    {
        if (!Space || !FApp::CanEverRender() || !IsValid(Scene.Host))
            return;
        World = Scene.Host->GetWorld();
        Template = Scene.Finish(TEXT("Display"));
        if (!World.IsValid() || !Template.IsValid())
            return;
        Main.Mount(Scene, Space->Marks.Find(TEXT("WebMain")), Template.Get(), false);
        Phone.Mount(Scene, Space->Marks.Find(TEXT("WebPhone")), Template.Get(), true);
    }
};

Review::Review(Fabric& Scene, Library* ReviewSpace) : State(MakeUnique<FState>(Scene, ReviewSpace)) {}

Review::~Review() = default;

void Review::Receive(const J& Frame)
{
    FProjection Latest;
    Latest.Read(Frame);
    if (Latest == State->Current)
        return;
    State->Current = MoveTemp(Latest);
    State->Main.Invalidate();
    State->Phone.Invalidate();
}

void Review::Update(double Seconds, V Eye)
{
    UWorld* World = State->World.Get();
    if (!World || !FApp::CanEverRender() || !FMath::IsFinite(Seconds) ||
        (!State->Main.Mesh.IsValid() && !State->Phone.Mesh.IsValid()))
        return;
    if (UMaterialInstanceDynamic* Base = State->Template.Get())
    {
        const float Brightness = Base->K2_GetScalarParameterValue(TEXT("Brightness"));
        if (!FMath::IsNearlyEqual(Brightness, State->Brightness, .005f))
        {
            State->Brightness = Brightness;
            for (FReviewPanel* Panel : {&State->Main, &State->Phone})
                if (UMaterialInstanceDynamic* Material = Panel->Material.Get())
                    Material->SetScalarParameterValue(TEXT("Brightness"), Brightness);
        }
    }
    const FDateTime Now = State->Current.Site.Empty() ? FDateTime::Now() : FDateTime();
    State->Main.Tick(World, State->Current, Now, Seconds, Eye);
    State->Phone.Tick(World, State->Current, Now, Seconds, Eye);
}
} // namespace Canopy
