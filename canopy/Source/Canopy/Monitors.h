#pragma once

#include "CoreMinimal.h"

class AActor;
class FJsonObject;
class UMaterialInterface;
class UTexture;
class UWorld;

namespace CanopyMotion
{
class FTypist;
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
             DeskBrowser& Desktop, DeskBrowser& Board);
    ~Monitors();

    Monitors(const Monitors&) = delete;
    Monitors& operator=(const Monitors&) = delete;

    void Add(int32 Seat, const FTransform& Frame, float WidthCm, float HeightCm, const TCHAR* Prefix);
    void Update(int32 Seat, TSharedPtr<FJsonObject> Job);
    // The screens present the same timeline that moves this operator's hands.
    void Follow(int32 Seat, const CanopyMotion::FTypist& Typist);
    // Each loan lasts one tick. With no matching author the panel returns to
    // the action list even if the scene is paused.
    void Product(int32 Seat, const FString& Receipt, const FString& Format, UTexture* Texture, int32 Triangles,
                 bool Replaced);
    void Tick(double Seconds, double Rate, const Film& Camera);
    // The display pages may start.
    bool Awake = false;
    // Occupied desks around the camera, nearest first. The station may answer
    // with their steps. It applies the person's source permission.
    const TArray<int32>& Near() const;
    void Language(TSharedPtr<FJsonObject> Lexicon);

private:
    struct FState;
    TUniquePtr<FState> State;
};
} // namespace Canopy
