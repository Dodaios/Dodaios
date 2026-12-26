#pragma once
#include "Fabric.h"
#include "Typist.h"
#include "UObject/StrongObjectPtr.h"

class UCanvasRenderTarget2D;
class UProceduralMeshComponent;
namespace Canopy
{
// Printed key caps for every desk, and a light under each key that is down.
// The legends make a stroke readable: the lit key is the typed character.
class Keyboard final
{
public:
    Keyboard(Fabric& Scene, const TArray<T>& Desks);
    void Press(int32 Desk, CanopyMotion::FKeyRef Key);
    // Draws the keys that were pressed since the last call.
    void Show();

private:
    void Print();
    TArray<T> Seats;
    TArray<TPair<int32, CanopyMotion::FKeyRef>> Down, Lit;
    TStrongObjectPtr<UCanvasRenderTarget2D> Legends;
    int32 Age = 0;
    UProceduralMeshComponent* Caps = nullptr;
    UProceduralMeshComponent* Lights = nullptr;
};
} // namespace Canopy
