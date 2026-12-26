#include "Workshop.h"
#include "ShopMotion.h"
#include "World.h"
#include "Publication.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Engine/Texture2D.h"
#include "Engine/TextureRenderTarget2D.h"
#include "StaticMeshResources.h"
#include "Materials/MaterialInstanceDynamic.h"

namespace Canopy
{
namespace
{
bool IsId(const FString& Token, int32 N)
{
    if (Token.Len() != N)
        return false;
    for (TCHAR C : Token)
        if (!(C >= '0' && C <= '9') && !(C >= 'a' && C <= 'f'))
            return false;
    return true;
}

J ItemAt(const J& Packet, const TCHAR* Key, int32 Index)
{
    const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
    if (!Packet || !Packet->TryGetArrayField(Key, Items) || !Items || !Items->IsValidIndex(Index))
        return {};
    const auto& Value = (*Items)[Index];
    if (!Value || Value->Type != EJson::Object)
        return {};
    J Item = Value->AsObject();
    return IsId(Word(Item, TEXT("id")), 24) && IsId(Word(Item, TEXT("ticket")), 20) ? Item : J();
}

T FixturePose(const Fixture& Fixture, double Scale)
{
    const FQuat Q(V::UpVector, UE_DOUBLE_PI * .5);
    return T(Q, Fixture.Location.GetLocation() + V(0., 0., .075), V(Scale));
}
} // namespace

Workshop::~Workshop()
{
    for (auto& Bay : Bays)
        Bay.Tool.Reset();
}

void Workshop::Assign(Job& Slot, const J& Item)
{
    Slot.Code = Word(Item, TEXT("id"));
    Slot.Ticket = Word(Item, TEXT("ticket"));
    Slot.Owner = Word(Item, TEXT("owner"));
    Slot.Receipt = Word(Item, TEXT("receipt"));
    Slot.Format = Word(Item, TEXT("format"));
}

void Workshop::StartCell(int32 Index, const J& Item, double Seconds)
{
    Cell& Seat = Bays[Index];
    if (Seat.Ticket == Word(Item, TEXT("ticket")))
    {
        if (Item && Seat.Code == Word(Item, TEXT("id")))
            Assign(Seat, Item);
        return;
    }
    Seat.Tool.Reset();
    Shop.Draw.Drop(Seat.Model);
    Seat.Error = false;
    // Keep an acknowledged checkpoint even when a restored mesh cannot
    // mount. The station correctly rejects any regressing progress report.
    Seat.Fraction = Item ? FMath::Clamp(Num(Item, TEXT("fraction")), 0., 1.) : 0.;
    Assign(Seat, Item);
    if (!Item)
        return;
    Seat.Sample = Word(Item, TEXT("source")) == TEXT("example") && Seat.Code == FString::ChrN(24, '0');
    auto* Library = Seat.Sample ? Shop.Apex : Shop.Draw.Receive(Seat.Code);
    auto* Mark = Shop.Desks->Marks.Find(Serial(TEXT("PrintBed"), Index));
    auto* Base = Shop.Draw.Finish(TEXT("Strata"));
    if (!Library || !Mark || !Base)
    {
        Seat.Error = true;
        return;
    }
    auto* Skin = UMaterialInstanceDynamic::Create(Base->Parent.Get(), Shop.Draw.Host);
    Skin->SetScalarParameterValue(TEXT("Layer"), -100000.f);
    Seat.Model = Shop.Draw.Place(Library, FixturePose(*Mark, .604), true, NAME_None, Skin);
    if (!Seat.Tool.Mount(Shop.Draw, *Shop.Desks, Shop.Fixtures, Index, Seat.Model, Skin))
    {
        Shop.Draw.Drop(Seat.Model);
        Seat.Error = true;
        return;
    }
    Seat.Start = Seconds - Seat.Fraction * Seat.Tool.Duration();
    Seat.Tool.Seek(Seat.Fraction);
}

void Workshop::Display(int32 Index, const J& Item)
{
    auto& Result = Results[Index];
    if (Result.Ticket == Word(Item, TEXT("ticket")))
        return;
    Shop.Draw.Drop(Result.Model);
    Assign(Result, Item);
    if (!Item)
        return;
    auto* Part = Shop.Draw.Receive(Result.Code);
    auto* Anchor = Shop.Desks->Marks.Find(Serial(TEXT("Output"), Index));
    if (Part && Anchor)
        Result.Model = Shop.Draw.Place(Part, FixturePose(*Anchor, .285), true);
}

void Workshop::Retire(const FString& Old)
{
    if (Old.IsEmpty() || Old == Shop.Exhibited || Old == CADCode)
        return;
    for (int32 I = 0; I < 3; ++I)
        if (Old == Bays[I].Code || Old == Results[I].Code)
            return;
    Shop.Draw.Release(Old);
}

void Workshop::Apply(const J& Message, double Seconds)
{
    const int64 Incoming = int64(Num(Message, TEXT("revision")));
    if (Incoming < Revision)
        return;
    Shop.Press->Accept(Message, Seconds);
    if (Incoming == Revision)
        return;
    Revision = Incoming;
    TSet<FString> Old;
    for (int32 I = 0; I < 3; ++I)
    {
        Old.Add(Bays[I].Code);
        Old.Add(Results[I].Code);
        StartCell(I, ItemAt(Message, TEXT("bays"), I), Seconds);
        Display(I, ItemAt(Message, TEXT("finished"), I));
    }
    // One focused model, three active and three completed builds, one
    // working print and three gallery sheets bound the loan set.
    Products.Reset();
    const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
    if (Message->TryGetArrayField(TEXT("desk_products"), Items) && Items && Items->Num() <= 11)
        for (int32 I = 0; I < Items->Num(); ++I)
            if (J Entry = ItemAt(Message, TEXT("desk_products"), I))
                Assign(Products.AddDefaulted_GetRef(), Entry);
    for (const FString& Code : Old)
        Retire(Code);
}

void Workshop::Viewport(int32 Index, bool Authorize)
{
    const Job* Wanted = nullptr;
    if (Authorize && Index >= 0 && Index < 38 && Shop.People && Shop.People->Cast.IsValidIndex(Index))
    {
        const auto& Agent = Shop.People->Cast[Index].Job;
        const FString Id = Word(Agent, TEXT("id"));
        const FString Stamp = Word(Agent, TEXT("receipt"));
        if (IsId(Id, 20) && IsId(Stamp, 20))
        {
            Wanted = Products.FindByPredicate([&](const Job& Candidate)
                                              { return Candidate.Owner == Id && Candidate.Receipt == Stamp; });
        }
    }
    const bool Model =
        Wanted && (Wanted->Format == TEXT("glb") || Wanted->Format == TEXT("stl") || Wanted->Format == TEXT("obj"));
    const FString Next = Model ? Wanted->Code : FString();
    const bool Replaced = Next != CADCode;
    if (Replaced)
    {
        Shop.Press->SetDeskModel(nullptr);
        Shop.Draw.Drop(Detail);
        DetailTriangles = 0;
        const FString Prior = CADCode;
        CADCode = Next;
        Retire(Prior);
        if (!Next.IsEmpty())
        {
            auto* Parts = Shop.Draw.Receive(Next);
            auto* Anchor = Shop.Desks->Marks.Find(TEXT("HeroModel"));
            if (Parts && Anchor)
            {
                Detail = Shop.Draw.Place(Parts, FixturePose(*Anchor, .635), true, NAME_None, nullptr, true);
                for (auto* Piece : Detail.Pieces)
                {
                    const UStaticMesh* Mesh = Piece ? Piece->GetStaticMesh() : nullptr;
                    const auto* Data = Mesh ? Mesh->GetRenderData() : nullptr;
                    if (Data && !Data->LODResources.IsEmpty())
                        DetailTriangles += Data->LODResources[0].GetNumTriangles();
                }
                Shop.Press->SetDeskModel(&Detail);
            }
        }
    }
    if (Model && Detail.Parent)
        Shop.Screens->Product(Index, Wanted->Receipt, Wanted->Format, Shop.Press->CAD(), DetailTriangles, Replaced);
    else if (Wanted &&
             (Wanted->Format == TEXT("png") || Wanted->Format == TEXT("jpg") || Wanted->Format == TEXT("webp")))
        if (UTexture2D* Paper = Shop.Press->Artwork(Wanted->Code))
            Shop.Screens->Product(Index, Wanted->Receipt, Wanted->Format, Paper, 0, Replaced);
}

void Workshop::Step(double Seconds, Film& Camera, bool Authorize)
{
    for (auto& Bay : Bays)
    {
        if (Bay.Error || Bay.Ticket.IsEmpty())
            continue;
        Bay.Fraction = FMath::Clamp((Seconds - Bay.Start) / FMath::Max(.01, Bay.Tool.Duration()), 0., 1.);
        Bay.Tool.Seek(Bay.Fraction);
    }
    Viewport(Camera.Seat, Authorize);
}

void Workshop::Motion(CanopyMotion::FShopInput& Input) const
{
    for (int32 I = 0; I < 3; ++I)
    {
        const auto& Bay = Bays[I];
        if (Results[I].Model.Parent && !Results[I].Ticket.IsEmpty())
            Input.Finished[I] = uint64(GetTypeHash(Results[I].Ticket)) + 1;
        if (Bay.Error || Bay.Sample || Bay.Ticket.IsEmpty())
            continue;
        auto& Signal = Input.Bays[I];
        Signal.Ticket = uint64(GetTypeHash(Bay.Ticket)) + 1;
        Signal.Fraction = Bay.Fraction;
        Signal.Active = Bay.Tool.Depositing();
        Signal.Done = Bay.Fraction >= 1.;
    }
}

double Workshop::Progress(const FString& Code) const
{
    if (!Code.IsEmpty())
        for (const auto& Bay : Bays)
            if (Code == Bay.Code)
                return Bay.Fraction;
    return 1.;
}

void Workshop::Preserve(const J& Orders) const
{
    if (!Orders)
        return;
    for (int32 I = 0; I < 3; ++I)
    {
        J Order = ItemAt(Orders, TEXT("bays"), I);
        if (Order && Word(Order, TEXT("ticket")) == Bays[I].Ticket)
            Order->SetNumberField(TEXT("fraction"), Bays[I].Fraction);
    }
    const J* Paper = nullptr;
    if (Orders->TryGetObjectField(TEXT("paper"), Paper) && Paper && *Paper)
    {
        J Sample = Shop.Press->PaperReport();
        if (Sample && Word(*Paper, TEXT("ticket")) == Word(Sample, TEXT("ticket")))
            (*Paper)->SetNumberField(TEXT("fraction"), Num(Sample, TEXT("fraction")));
    }
}

J Workshop::Report() const
{
    J Packet = MakeShared<FJsonObject>();
    TArray<TSharedPtr<FJsonValue>> Values;
    for (const auto& Bay : Bays)
    {
        if (Bay.Ticket.IsEmpty())
        {
            Values.Add(MakeShared<FJsonValueNull>());
            continue;
        }
        J Element = MakeShared<FJsonObject>();
        Element->SetStringField(TEXT("ticket"), Bay.Ticket);
        Element->SetBoolField(TEXT("failed"), Bay.Error);
        Element->SetBoolField(TEXT("complete"), Bay.Fraction >= 1. && !Bay.Error);
        Element->SetNumberField(TEXT("fraction"), Bay.Fraction);
        Element->SetNumberField(TEXT("duration"), Bay.Tool.Duration());
        Element->SetNumberField(TEXT("layers"), Bay.Tool.Layers());
        Element->SetNumberField(TEXT("layer"), FMath::RoundToInt(Bay.Tool.Settled() * Bay.Tool.Layers()));
        Element->SetNumberField(TEXT("moves"), Bay.Tool.Moves());
        Element->SetNumberField(TEXT("height"), FMath::Max(0., Bay.Tool.Layer()));
        Element->SetBoolField(TEXT("depositing"), Bay.Tool.Depositing());
        const V Tip = Bay.Tool.Tip();
        TArray<TSharedPtr<FJsonValue>> Point;
        for (double Component : {Tip.X, Tip.Y, Tip.Z})
            Point.Add(MakeShared<FJsonValueNumber>(Component));
        Element->SetArrayField(TEXT("tip"), MoveTemp(Point));
        Values.Add(MakeShared<FJsonValueObject>(Element));
    }
    Packet->SetArrayField(TEXT("bays"), MoveTemp(Values));
    if (J Paper = Shop.Press->PaperReport())
        Packet->SetObjectField(TEXT("paper"), Paper);
    return Packet;
}
} // namespace Canopy
