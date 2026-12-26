#include "Publication.h"
#include "PressMotion.h"
#include "Dom/JsonObject.h"
#include "Engine/Texture2D.h"
#include "Engine/TextureRenderTarget2D.h"
#include "Materials/MaterialInstanceDynamic.h"

namespace Canopy
{
namespace
{
struct Order
{
    FString Ticket, Id;
    double Fraction = 0.;

    bool Read(const TSharedPtr<FJsonValue>& Value)
    {
        if (!Value || Value->Type != EJson::Object)
            return false;
        const auto& Data = Value->AsObject();
        FString Format;
        if (!Data || !Data->HasTypedField<EJson::String>(TEXT("ticket")) ||
            !Data->TryGetStringField(TEXT("ticket"), Ticket) || !PrintStock::IsKey(Ticket, 20))
            return false;
        if (!Data->HasTypedField<EJson::Number>(TEXT("fraction")) ||
            !Data->TryGetNumberField(TEXT("fraction"), Fraction) || !FMath::IsFinite(Fraction) || Fraction < 0. ||
            Fraction > 1.)
        {
            Fraction = 0.;
            return false;
        }
        return Data->HasTypedField<EJson::String>(TEXT("id")) && Data->TryGetStringField(TEXT("id"), Id) &&
               PrintStock::IsKey(Id, 24) && Data->HasTypedField<EJson::String>(TEXT("format")) &&
               Data->TryGetStringField(TEXT("format"), Format) &&
               (Format.Equals(TEXT("png")) || Format.Equals(TEXT("jpg")) || Format.Equals(TEXT("webp")));
    }
};
} // namespace

void Publication::Plate::Set(const TArray<View>& Views, UTexture2D* Texture, bool Blank) const
{
    if (!Ink)
        return;
    const float Ratio = Texture ? float(Texture->GetSizeX()) / Texture->GetSizeY() : (Blank ? -1.f : 0.f);
    Ink->SetTextureParameterValue(TEXT("Plate"), Texture ? static_cast<UTexture*>(Texture) : Views[Lens].Source);
    Ink->SetScalarParameterValue(TEXT("ImageAspect"), Ratio);
}

void Publication::BindStock()
{
    const bool Live = !Gallery.IsEmpty() || !Ticket.IsEmpty();
    auto* Newest = Gallery.IsEmpty() ? nullptr : Stock.Find(Gallery[0]);
    auto* Actual = Current.IsEmpty() ? nullptr : Stock.Find(Current);
    // The preflight monitor can inspect the source immediately. The physical
    // copies retain the preceding edition until the final line has dried.
    auto* Finished = Cut && Actual ? Actual : Newest;
    auto* Active = Reprint ? nullptr : (Actual ? Actual : Newest);
    Screen.Set(Views, Active, Live && !Reprint);
    Output.Set(Views, Active, Live && !Reprint);
    Design.Set(Views, Finished, Live);
    Proof.Set(Views, Finished, Live);
    for (int32 I = 0; I < 3; ++I)
        Wall[I].Set(Views, Gallery.IsValidIndex(I) ? Stock.Find(Gallery[I]) : nullptr, Live);
}

void Publication::Accept(const J& Message, double Seconds)
{
    FString Type;
    double Incoming;
    const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
    if (!Message || !Message->TryGetStringField(TEXT("type"), Type) || Type != TEXT("workshop") ||
        !Message->HasTypedField<EJson::Number>(TEXT("revision")) ||
        !Message->TryGetNumberField(TEXT("revision"), Incoming) || !FMath::IsFinite(Incoming) || Incoming < 0. ||
        Incoming != std::floor(Incoming) || Incoming <= Revision ||
        !Message->TryGetArrayField(TEXT("gallery"), Items) || !Items || Items->Num() > 3)
        return;
    const auto Paper = Message->TryGetField(TEXT("paper"));
    if (!Paper)
        return;
    Order NextOrder;
    const bool Invalid = Paper->Type != EJson::Null && !NextOrder.Read(Paper);
    if (Invalid && !PrintStock::IsKey(NextOrder.Ticket, 20))
        return;
    TArray<FString> Mounts;
    for (const auto& Item : *Items)
    {
        Order Print;
        Mounts.Add(Print.Read(Item) && Print.Fraction == 1. ? Print.Id : FString());
    }
    Revision = Incoming;
    const bool Changed = NextOrder.Ticket != Ticket;
    if (!Changed && Mounts == Gallery)
        return;
    if (Changed || (Ticket.IsEmpty() && !Mounts.IsEmpty()))
    {
        Ticket = NextOrder.Ticket;
        Current = Invalid ? FString() : NextOrder.Id;
        Broken = Invalid || (!Ticket.IsEmpty() && (!Sheet || !Output.Ink || !Head || !Drum));
        // A failure on a resumed ticket must not roll back its confirmed
        // fraction, or the station would discard the failure as an old sample.
        Fraction = NextOrder.Fraction;
        Running = Cut = Reprint = false;
        Began = Seconds;
        Seek(Ticket.IsEmpty() ? PressMotion{} : PressMotion::At(0.));
    }
    Gallery = MoveTemp(Mounts);
    TArray<FString> Wanted;
    if (!Current.IsEmpty() && !Broken)
        Wanted.Add(Current);
    for (const FString& Id : Gallery)
        if (!Id.IsEmpty())
            Wanted.AddUnique(Id);
    Stock.Select(Wanted);
    BindStock();
    Feed(Seconds);
}

void Publication::Start(double When)
{
    // Explicit legacy model reprints use the same physical carriage, but
    // never claim a workshop ticket or displace a queued image.
    if (!Ticket.IsEmpty())
        return;
    Reprint = Running = true;
    Cut = false;
    Began = When;
    Fraction = 0.;
    BindStock();
    Seek(PressMotion::At(0.));
}

void Publication::Feed(double Seconds)
{
    if (Stock.Advance())
        BindStock();
    if (Broken)
        return;
    if (!Ticket.IsEmpty() && !Running && !Cut)
    {
        if (Stock.Failed(Current))
        {
            Broken = true;
            return;
        }
        if (!Stock.Find(Current))
            return;
        Running = true;
        Began = Seconds - Fraction * PressMotion::Duration;
        Seek(PressMotion::At(Fraction));
    }
    if (!Running)
        return;
    const double Progress = FMath::Clamp((Seconds - Began) / PressMotion::Duration, Fraction, 1.);
    if (Progress != Fraction)
    {
        Fraction = Progress;
        Seek(PressMotion::At(Fraction));
    }
    if (!Cut && Fraction * PressMotion::Duration >= PressMotion::Cut)
    {
        Cut = true;
        BindStock();
    }
    if (Fraction >= 1.)
        Running = false;
}

J Publication::PaperReport() const
{
    if (Ticket.IsEmpty())
        return nullptr;
    J Report = MakeShared<FJsonObject>();
    Report->SetStringField(TEXT("ticket"), Ticket);
    Report->SetNumberField(TEXT("fraction"), Fraction);
    Report->SetNumberField(TEXT("duration"), PressMotion::Duration);
    Report->SetBoolField(TEXT("feeding"), Running && !Cut);
    Report->SetBoolField(TEXT("complete"), !Broken && Cut && Fraction >= 1.);
    Report->SetBoolField(TEXT("failed"), Broken);
    return Report;
}
} // namespace Canopy
