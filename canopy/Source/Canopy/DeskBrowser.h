#pragma once

#include "CoreMinimal.h"

class UTextureRenderTarget2D;

namespace Canopy
{
// One offscreen app surface, split into the three physical screens by Monitors.
// Call on the game thread. Receipt scopes a seat to an actor and authorized turn.
class DeskBrowser final
{
public:
    DeskBrowser();
    ~DeskBrowser();
    DeskBrowser(const DeskBrowser&) = delete;
    DeskBrowser& operator=(const DeskBrowser&) = delete;

    static FIntPoint Extent() { return FIntPoint(3968, 1152); }
    void Project(int32 Seat, const FString& Receipt, const FString& Json);
    void Clear();
    void Tick();
    // The page plays each keystroke itself. Only the studio clock crosses over.
    void Clock(double Seconds, double Rate);

    // Null while loading, on invalidation, or before the first authorized paint.
    UTextureRenderTarget2D* Atlas() const;
    uint64 Serial() const;
    bool Active() const;

private:
    struct FState;
    TUniquePtr<FState> State;
};
} // namespace Canopy
