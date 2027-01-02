#include "Link.h"
#include "Common/UdpSocketBuilder.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "SocketSubsystem.h"
#include "Sockets.h"

namespace Canopy
{
FString Word(const J& O, const TCHAR* Key, const FString& Fallback)
{
    FString Text;
    return O && O->TryGetStringField(Key, Text) ? Text : Fallback;
}
double Num(const J& O, const TCHAR* Key, double Default)
{
    double Number;
    return O && O->TryGetNumberField(Key, Number) && FMath::IsFinite(Number) ? Number : Default;
}
bool Flag(const J& O, const TCHAR* Key, bool Default)
{
    bool Bool;
    return O && O->TryGetBoolField(Key, Bool) ? Bool : Default;
}

Link::Link()
{
    int32 Port = 0;
    FParse::Value(FCommandLine::Get(), TEXT("CanopyPort="), Port);
    FParse::Value(FCommandLine::Get(), TEXT("CanopyNonce="), Ticket);
    LastSeen = FPlatformTime::Seconds();
    if (Port < 1024 || Port > 65535 || Ticket.Len() < 24)
        return;
    Wire = FUdpSocketBuilder(TEXT("Canopy-Station"))
               .AsNonBlocking()
               .BoundToAddress(FIPv4Address::InternalLoopback)
               .BoundToPort(0)
               .WithReceiveBufferSize(1 << 20)
               .WithSendBufferSize(1 << 19)
               .Build();
    if (!Wire)
        return;
    Out = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)->CreateInternetAddr();
    Out->SetIp(0x7f000001);
    Out->SetPort(Port);
    Bytes.SetNumUninitialized(65536);
}
Link::~Link()
{
    if (!Wire)
        return;
    Wire->Close();
    ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)->DestroySocket(Wire);
}
void Link::Read(TFunctionRef<void(const J&)> Callback)
{
    if (!Wire)
        return;
    uint32 Available = 0;
    auto Peer = ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)->CreateInternetAddr();
    for (int32 I = 0; I < 128 && Wire->HasPendingData(Available); ++I)
    {
        int32 Size = 0;
        if (!Wire->RecvFrom(Bytes.GetData(), Bytes.Num() - 1, Size, *Peer))
            break;
        uint32 Address = 0;
        Peer->GetIp(Address);
        if (Size < 24 || Peer->GetPort() != Out->GetPort() || Address != 0x7f000001u)
            continue;
        FUTF8ToTCHAR Data((ANSICHAR*)Bytes.GetData(), Size);
        const FString Message(Data.Length(), Data.Get());
        J Command;
        if (FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Message), Command) &&
            Word(Command, TEXT("nonce")).Equals(Ticket, ESearchCase::CaseSensitive))
        {
            LastSeen = FPlatformTime::Seconds();
            Callback(Command);
        }
    }
}
void Link::Send(const J& Object)
{
    if (!Wire || !Object)
        return;
    Object->SetStringField(TEXT("nonce"), Ticket);
    FString Body;
    auto Writer = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Body);
    FJsonSerializer::Serialize(Object.ToSharedRef(), Writer);
    FTCHARToUTF8 Packet(*Body);
    int32 Sent = 0;
    if (Packet.Length() < 62000)
        Wire->SendTo((uint8*)Packet.Get(), Packet.Length(), Sent, *Out);
}
} // namespace Canopy
