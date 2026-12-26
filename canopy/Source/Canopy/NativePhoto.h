#pragma once

#include "CoreMinimal.h"

class FViewport;
class UWorld;

namespace Canopy
{
// One requested game-viewport frame at a time, including encoding and publication.
class NativePhoto
{
public:
    explicit NativePhoto(UWorld* Space);
    ~NativePhoto();
    void Request(const FString& Id);

    NativePhoto(const NativePhoto&) = delete;
    NativePhoto& operator=(const NativePhoto&) = delete;

private:
    struct Job;
    void Rendered(FViewport* Viewport, FString Destination);

    TWeakObjectPtr<UWorld> Scene;
    FString Folder;
    FDelegateHandle Pending;
    TSharedPtr<Job, ESPMode::ThreadSafe> Active;
    double Requested = 0;
};
} // namespace Canopy
