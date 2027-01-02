#pragma once
#include "Fabric.h"
#include "Dom/JsonObject.h"
class FSocket;
class FInternetAddr;
namespace Canopy
{
FString Word(const J& O, const TCHAR* Key, const FString& Fallback = FString());
double Num(const J& O, const TCHAR* Key, double Default = 0);
bool Flag(const J& O, const TCHAR* Key, bool Default = false);

class Link
{
public:
    Link();
    ~Link();
    void Read(TFunctionRef<void(const J&)> Callback);
    void Send(const J& Object);
    bool Valid() const { return Wire != nullptr; }
    double LastSeen = 0;

private:
    FSocket* Wire = nullptr;
    TSharedPtr<FInternetAddr> Out;
    FString Ticket;
    TArray<uint8> Bytes;
};
} // namespace Canopy
