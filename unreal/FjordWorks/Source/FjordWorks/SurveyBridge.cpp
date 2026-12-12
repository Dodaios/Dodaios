#include "SurveyPawn.h"
#include "WorkpieceStand.h"

#include "Components/StaticMeshComponent.h"
#include "Components/TextRenderComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/StaticMeshActor.h"
#include "Engine/TargetPoint.h"
#include "EngineUtils.h"
#include "LandscapeProxy.h"
#include "Camera/PlayerCameraManager.h"
#include "GameFramework/PlayerController.h"
#include "Components/ActorComponent.h"
#include "Engine/StaticMesh.h"
#include "Materials/MaterialInterface.h"
#include "UObject/UnrealType.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"

namespace
{
FString Field(const TSharedPtr<FJsonObject>& Object, const TCHAR* Name)
{
    FString Value;
    if (Object) Object->TryGetStringField(Name, Value);
    return Value;
}

void SendPacket(UActorComponent* Input, const TSharedRef<FJsonObject>& Reply)
{
    UFunction* Send = Input ? Input->FindFunction(TEXT("SendPixelStreaming2Response")) : nullptr;
    if (!ensure(Send)) return;
    Reply->SetStringField(TEXT("protocol"), TEXT("fjord/1"));
    FString Encoded;
    FJsonSerializer::Serialize(Reply, TJsonWriterFactory<>::Create(&Encoded));
    Input->ProcessEvent(Send, &Encoded);
}
void Respond(UActorComponent* Input, const FString& Key, const FString& Value, const FString& RequestId)
{
    TSharedRef<FJsonObject> Reply = MakeShared<FJsonObject>();
    Reply->SetStringField(Key, Value);
    if (!RequestId.IsEmpty()) Reply->SetStringField(TEXT("requestId"), RequestId);
    SendPacket(Input, Reply);
}
}

void ASurveyPawn::BeginPlay()
{
    Super::BeginPlay();
    for (TActorIterator<ALandscapeProxy> It(GetWorld()); It; ++It)
        if (It->ActorHasTag(TEXT("Fjord.Generated"))) { Landscape = *It; break; }
    for (TActorIterator<AStaticMeshActor> It(GetWorld()); It; ++It)
    {
        auto* Material = It->GetStaticMeshComponent()->GetMaterial(0);
        if (It->GetActorLocation().Z > 0 && Material && Material->GetFName() == TEXT("M_FjordWater"))
        {
            TarnCenter = It->GetActorLocation();
            break;
        }
    }
    FVector Summit;
    if (SiteLocation(TEXT("summit-0"), Summit))
    {
        SetActorLocationAndRotation(Summit + FVector(350, 400, 180), FRotator(0, 110, 0));
    }
    // The engine exposes this component through Blueprint reflection. Its C++
    // implementation is internal to the Pixel Streaming 2 plugin.
    UClass* InputClass = LoadClass<UActorComponent>(nullptr, TEXT("/Script/PixelStreaming2.PixelStreaming2Input"));
    if (ensure(InputClass))
    {
        StreamInput = NewObject<UActorComponent>(this, InputClass, TEXT("DodaiosWorld"));
        AddInstanceComponent(StreamInput);
        auto* Event = FindFProperty<FMulticastDelegateProperty>(InputClass, TEXT("OnInputEvent"));
        if (ensure(Event))
        {
            FScriptDelegate Handler;
            Handler.BindUFunction(this, GET_FUNCTION_NAME_CHECKED(ASurveyPawn, ReceiveWorld));
            Event->AddDelegate(Handler, StreamInput, Event->ContainerPtrToValuePtr<void>(StreamInput.Get()));
        }
        StreamInput->RegisterComponent();
    }
    if (auto* Player = Cast<APlayerController>(GetController()))
    {
        Player->bShowMouseCursor = true;
    }
}

bool ASurveyPawn::SiteLocation(const FString& Plot, FVector& Out) const
{
    FString District, Side;
    if (!Plot.Split(TEXT("-"), &District, &Side) || (Side != TEXT("0") && Side != TEXT("1"))) return false;
    if (District != TEXT("summit") && District != TEXT("valley") && District != TEXT("harbor")) return false;
    const FName Tag(*(TEXT("Fjord.") + District));
    for (TActorIterator<ATargetPoint> It(GetWorld()); It; ++It)
    {
        if (!It->ActorHasTag(Tag)) continue;
        Out = It->GetActorLocation();
        Out.X += Side == TEXT("1") ? 1450.0 : -1450.0;
        return true;
    }
    return false;
}

void ASurveyPawn::ReceiveWorld(const FString& Descriptor)
{
    if (Descriptor.Len() > 32768) return;
    TSharedPtr<FJsonObject> Packet;
    if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Descriptor), Packet) ||
        Field(Packet, TEXT("protocol")) != TEXT("fjord/1")) return;
    FVector Anchor;
    const FString Focus = Field(Packet, TEXT("focus"));
    if (SiteLocation(Focus == TEXT("overview") ? TEXT("summit-0") : Focus, Anchor)) FocusSite(Focus, Anchor);
    const TSharedPtr<FJsonObject>* Pick = nullptr;
    if (Packet->TryGetObjectField(TEXT("pick"), Pick))
    {
        double U, V;
        const FString Id = Field(*Pick, TEXT("requestId"));
        FGuid Parsed;
        if (FGuid::ParseExact(Id, EGuidFormats::DigitsWithHyphens, Parsed) &&
            (*Pick)->TryGetNumberField(TEXT("x"), U) && (*Pick)->TryGetNumberField(TEXT("y"), V) &&
            U >= 0 && U <= 1 && V >= 0 && V <= 1) InspectFrame(U, V, Id);
        return;
    }
    const TArray<TSharedPtr<FJsonValue>>* Sites = nullptr;
    if (!Packet->TryGetArrayField(TEXT("sites"), Sites) || Sites->Num() > 6) return;
    LeadingPieces.Reset();
    LastMarkers = TEXT("new state");
    TSet<FString> LivePlots, LivePieces, LiveCarriers;
    for (const auto& Item : *Sites)
    {
        if (Item->Type != EJson::Object) continue;
        auto Site = Item->AsObject();
        const FString Plot = Field(Site, TEXT("plot"));
        if (!SiteLocation(Plot, Anchor)) continue;
        LivePlots.Add(Plot);
        const FString Stage = Field(Site, TEXT("stage"));
        const TCHAR* Asset = Stage == TEXT("planned") ? TEXT("/Game/Fjord/Industry/SM_FjordFoundations.SM_FjordFoundations")
            : Stage == TEXT("active") ? TEXT("/Game/Fjord/Industry/SM_FjordFrame.SM_FjordFrame")
            : TEXT("/Game/Fjord/Industry/SM_FjordTransfer.SM_FjordTransfer");
        auto* Mesh = LoadObject<UStaticMesh>(nullptr, Asset);
        if (!Mesh) continue;
        if (!Facilities.Contains(Plot))
        {
            auto* Building = GetWorld()->SpawnActor<AStaticMeshActor>(Anchor, FRotator::ZeroRotator);
            if (!Building) continue;
            Building->GetStaticMeshComponent()->SetMobility(EComponentMobility::Movable);
            Facilities.Add(Plot, Building);
        }
        Facilities[Plot]->GetStaticMeshComponent()->SetStaticMesh(Mesh);
        double Workers = 0;
        Site->TryGetNumberField(TEXT("workers"), Workers);
        for (int32 Index = 0; Index < FMath::Clamp(Workers, 0.0, 3.0); ++Index)
        {
            const FString Id = Plot + FString::FromInt(Index);
            LiveCarriers.Add(Id);
            if (Carriers.Contains(Id)) continue;
            auto* CarrierMesh = LoadObject<UStaticMesh>(nullptr, TEXT("/Game/Fjord/Industry/SM_FjordCarrier.SM_FjordCarrier"));
            if (!CarrierMesh) continue;
            const FVector Track = Anchor + FVector(Index * 420 - 420, 1200, 0);
            auto* Carrier = GetWorld()->SpawnActor<AStaticMeshActor>(Track, FRotator::ZeroRotator);
            if (!Carrier) continue;
            Carrier->GetStaticMeshComponent()->SetMobility(EComponentMobility::Movable);
            Carrier->GetStaticMeshComponent()->SetStaticMesh(CarrierMesh);
            Carriers.Add(Id, Carrier);
            CarrierTracks.Add(Id, Track);
        }
        const TArray<TSharedPtr<FJsonValue>>* Pieces = nullptr;
        if (!Site->TryGetArrayField(TEXT("pieces"), Pieces) || Pieces->Num() > 4) continue;
        const FBox Bounds = Facilities[Plot]->GetComponentsBoundingBox();
        for (int32 Index = 0; Index < Pieces->Num(); ++Index)
        {
            if ((*Pieces)[Index]->Type != EJson::Object) continue;
            auto Piece = (*Pieces)[Index]->AsObject();
            FString Handle = Field(Piece, TEXT("handle"));
            FGuid Parsed;
            const bool LegacyNumber = !Handle.IsEmpty() && Handle.Len() <= 16 && Handle.IsNumeric();
            if (!LegacyNumber && !FGuid::ParseExact(Handle, EGuidFormats::DigitsWithHyphens, Parsed)) continue;
            LivePieces.Add(Handle);
            const FVector Position(Bounds.Min.X + 100 + 180 * Index, Bounds.Min.Y - 130, Anchor.Z + 120);
            if (!Workpieces.Contains(Handle))
            {
                auto* Plate = GetWorld()->SpawnActor<AStaticMeshActor>(Position, FRotator::ZeroRotator);
                if (!Plate) continue;
                bool Verdict;
                TOptional<bool> Passed;
                if (Piece->TryGetBoolField(TEXT("passed"), Verdict)) Passed = Verdict;
                FitWorkpieceStand(*Plate, Field(Piece, TEXT("kind")), Passed);
                Workpieces.Add(Handle, Plate);
            }
            Workpieces[Handle]->SetActorLocation(Position);
            NumberWorkpieceStand(*Workpieces[Handle], Index + 1);
            if (Index == 0) LeadingPieces.Add(Handle);
        }
    }
    for (auto It = Facilities.CreateIterator(); It; ++It)
        if (!LivePlots.Contains(It.Key())) { It.Value()->Destroy(); It.RemoveCurrent(); }
    for (auto It = Workpieces.CreateIterator(); It; ++It)
        if (!LivePieces.Contains(It.Key())) { It.Value()->Destroy(); It.RemoveCurrent(); }
    for (auto It = Carriers.CreateIterator(); It; ++It)
        if (!LiveCarriers.Contains(It.Key())) { CarrierTracks.Remove(It.Key()); It.Value()->Destroy(); It.RemoveCurrent(); }
}

void ASurveyPawn::Inspect()
{
    auto* Player = Cast<APlayerController>(GetController());
    FHitResult Hit;
    if (!Player || !Player->GetHitResultUnderCursor(ECC_Visibility, false, Hit)) return;
    ReportHit(Hit, {});
}

void ASurveyPawn::InspectFrame(double U, double V, const FString& RequestId)
{
    auto* Player = Cast<APlayerController>(GetController());
    if (!Player) return;
    int32 Width, Height;
    Player->GetViewportSize(Width, Height);
    FVector RayStart, RayDirection;
    if (Width <= 0 || Height <= 0 ||
        !Player->DeprojectScreenPositionToWorld(U * Width, V * Height, RayStart, RayDirection)) return;
    FHitResult Hit;
    if (GetWorld()->LineTraceSingleByChannel(Hit, RayStart, RayStart + RayDirection * 600000.0, ECC_Visibility,
        FCollisionQueryParams(SCENE_QUERY_STAT(FjordPick), false, this))) ReportHit(Hit, RequestId);
}

void ASurveyPawn::PublishMarkers()
{
    auto* Player = Cast<APlayerController>(GetController());
    if (!Player || !Player->PlayerCameraManager || !StreamInput) return;
    int32 Width, Height;
    Player->GetViewportSize(Width, Height);
    if (Width <= 0 || Height <= 0) return;
    TArray<TSharedPtr<FJsonValue>> Markers;
    FString Signature;
    for (const FString& Handle : LeadingPieces)
    {
        const auto* Found = Workpieces.Find(Handle);
        if (!Found || !IsValid(Found->Get())) continue;
        auto* Stand = Found->Get();
        const FVector Point = Stand->GetActorLocation() + FVector(0, -18, 54);
        FVector2D Screen;
        if (!Player->ProjectWorldLocationToScreen(Point, Screen) || Screen.X < 0 || Screen.Y < 0 ||
            Screen.X > Width || Screen.Y > Height) continue;
        FHitResult Block;
        if (GetWorld()->LineTraceSingleByChannel(Block, Player->PlayerCameraManager->GetCameraLocation(), Point,
            ECC_Visibility, FCollisionQueryParams(SCENE_QUERY_STAT(FjordLabel), false, this)) && Block.GetActor() != Stand) continue;
        auto Marker = MakeShared<FJsonObject>();
        Marker->SetStringField(TEXT("handle"), Handle);
        Marker->SetNumberField(TEXT("x"), Screen.X / Width);
        Marker->SetNumberField(TEXT("y"), Screen.Y / Height);
        Markers.Add(MakeShared<FJsonValueObject>(Marker));
        Signature += FString::Printf(TEXT("%s:%d,%d;"), *Handle, FMath::RoundToInt32(Screen.X), FMath::RoundToInt32(Screen.Y));
    }
    if (Signature == LastMarkers) return;
    LastMarkers = Signature;
    auto Packet = MakeShared<FJsonObject>();
    Packet->SetArrayField(TEXT("markers"), Markers);
    SendPacket(StreamInput, Packet);
}

void ASurveyPawn::ReportHit(const FHitResult& Hit, const FString& RequestId)
{
    for (const auto& Pair : Workpieces)
        if (Pair.Value == Hit.GetActor()) { Respond(StreamInput, TEXT("handle"), Pair.Key, RequestId); return; }
    for (const auto& Pair : Facilities)
        if (Pair.Value == Hit.GetActor()) { Respond(StreamInput, TEXT("plot"), Pair.Key, RequestId); return; }
}
