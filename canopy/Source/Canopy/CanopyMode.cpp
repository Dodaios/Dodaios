#include "CanopyMode.h"
#include "Draft.h"
#include "World.h"
#include "Modules/ModuleManager.h"

struct FCanopyModule : FDefaultGameModuleImpl
{
    virtual void StartupModule() override
    {
        // Read the first district while the engine still starts. The scene
        // finds its libraries ready instead of building them one by one.
        int32 Id = 0;
        FParse::Value(FCommandLine::Get(), TEXT("CanopyMap="), Id);
        if (!IsRunningCommandlet() && !GIsEditor)
            Canopy::ExpectDistrict(Canopy::SceneFolder(), FMath::Clamp(Id, 0, 3),
                                   [](const FString&) { return false; });
    }
    virtual void ShutdownModule() override { Canopy::CancelOrders(); }
};
IMPLEMENT_PRIMARY_GAME_MODULE(FCanopyModule, Canopy, "Canopy");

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
