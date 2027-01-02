#pragma once
#include "CoreMinimal.h"

class UTexture2D;
namespace Canopy
{
// One verified source per distinct image, shared between its physical copies.
class PrintStock
{
public:
    PrintStock();
    ~PrintStock();
    static bool IsKey(const FString& Value, int32 Length);
    void Select(const TArray<FString>& Ids);
    bool Advance();
    bool Failed(const FString& Id) const;
    UTexture2D* Find(const FString& Id) const;

private:
    struct Spool;
    TUniquePtr<Spool> State;
};
} // namespace Canopy
