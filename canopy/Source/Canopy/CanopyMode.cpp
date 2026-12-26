#include "CanopyMode.h"
#include "World.h"
#include "Modules/ModuleManager.h"
IMPLEMENT_PRIMARY_GAME_MODULE(FDefaultGameModuleImpl, Canopy, "Canopy");

ACanopyMode::ACanopyMode()
{
    DefaultPawnClass = nullptr;
    PrimaryActorTick.bCanEverTick = true;
    PrimaryActorTick.bStartWithTickEnabled = true;
}
void ACanopyMode::BeginPlay()
{
    Super::BeginPlay();
    Campus = new Canopy::World(GetWorld());
}
void ACanopyMode::Tick(float DeltaSeconds)
{
    Super::Tick(DeltaSeconds);
    if (Campus)
        Campus->Tick(DeltaSeconds);
}
void ACanopyMode::EndPlay(const EEndPlayReason::Type Why)
{
    delete Campus;
    Campus = nullptr;
    Super::EndPlay(Why);
}
