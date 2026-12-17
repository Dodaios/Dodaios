#pragma once

#include "CoreMinimal.h"

class AActor;
class FJsonObject;
class UMaterialInterface;
class UTexture;
class UWorld;

namespace CanopyMotion
{
struct FDeskReplay;
}

namespace Canopy
{
class Film;
class DeskBrowser;
// Each desk shares one bounded projection between its editor, files and actions.
class Monitors final
{
public:
    Monitors(UWorld* World, AActor* Owner, UMaterialInterface* ScreenBase, UMaterialInterface* ViewBase,
             DeskBrowser& Desktop);
    ~Monitors();

    Monitors(const Monitors&) = delete;
    Monitors& operator=(const Monitors&) = delete;

    void Add(int32 Seat, const FTransform& Frame, float WidthCm, float HeightCm, const TCHAR* Prefix);
    void Update(int32 Seat, TSharedPtr<FJsonObject> Job, const CanopyMotion::FDeskReplay& Replay);
    // Each loan lasts one tick. With no matching author the panel returns to
    // the action list even if the scene is paused.
    void Product(int32 Seat, const FString& Receipt, const FString& Format, UTexture* Texture, int32 Triangles,
                 bool Replaced);
    void Tick(double Seconds, const Film& Camera);
    void Language(TSharedPtr<FJsonObject> Lexicon);

private:
    struct FState;
    TUniquePtr<FState> State;
};
} // namespace Canopy
