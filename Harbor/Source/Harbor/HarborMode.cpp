#include "HarborMode.h"
#include "Camera/CameraActor.h"
#include "Camera/CameraComponent.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/SkyAtmosphereComponent.h"
#include "Components/SkyLightComponent.h"
#include "Engine/GameViewportClient.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "FrameGrabber.h"
#include "IImageWrapper.h"
#include "IImageWrapperModule.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Materials/Material.h"
#include "Serialization/JsonSerializer.h"
#include "Slate/SceneViewport.h"
#include "Widgets/SViewport.h"
#include "SocketSubsystem.h"
#include "Sockets.h"

IMPLEMENT_PRIMARY_GAME_MODULE(FDefaultGameModuleImpl, Harbor, "Harbor");

namespace
{
using V = FVector;
using R = FRotator;
using Node = USceneComponent;
using Batch = UInstancedStaticMeshComponent;
constexpr uint32 Shell = 0xfff1d6, Ink = 0x142536, Brass = 0xee9741, Jade = 0x097878;
constexpr uint32 Glow = 0x1000000, Ice = Glow | 0x60edff, Sun = Glow | 0xffb351;
constexpr uint32 Paint[] = {0x239cef, 0xf06b37, 0x28c69d, 0xaf82ff, 0xe7b632, 0xec6086};
enum Shape { Box, Ball, Drum, Cone };
struct FDock
{
    Node *Base, *Body, *Head, *Logo, *Arm[2], *Leg[2], *Model, *Signal, *Scout;
    FString Mark;
    bool Working = false, Delegating = false;
    int32 Sender = -1;
    Node* Courier;
    int32 Files = 0;
};
}

class FHarborScene
{
    AActor* Root;
    UWorld* World;
    ACameraActor* Camera;
    Node* Land;
    UStaticMesh* Mesh[4];
    UMaterial *Lit, *Light;
    TMap<uint32, UMaterialInstanceDynamic*> Colors;
    TMap<Node*, TMap<uint64, Batch*>> Batches;
    TArray<FDock> Docks;
    TArray<Node*> Fans, Ships, Petals;
    FRandomStream Dice{319};
    TSharedPtr<FFrameGrabber> Capture;
    TSharedPtr<IImageWrapper> Jpeg;
    FSocket* Socket = nullptr;
    FString Folder;
    double Time = 0, Yaw = 0, Pitch = 18, Distance = 550, LastRead = -1;
    int32 Focus = 0;
    V Target{0,0,100};
    float Rand(float A, float B) { return Dice.FRandRange(A,B); }

    template<class T = Node>
    T* Make(Node* Parent, V P = V::ZeroVector, R Angle = R::ZeroRotator)
    {
        T* C = NewObject<T>(Root);
        C->SetMobility(EComponentMobility::Movable);
        if (Parent) C->SetupAttachment(Parent);
        else Root->SetRootComponent(C);
        C->SetRelativeLocationAndRotation(P, Angle);
        C->RegisterComponent();
        return C;
    }

    void Part(Node* Parent, Shape S, V P, V Size, uint32 Color, R Angle = R::ZeroRotator)
    {
        Batch*& B = Batches.FindOrAdd(Parent).FindOrAdd((uint64(S)<<32) | Color);
        if (!B)
        {
            B = Make<Batch>(Parent);
            B->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            B->SetStaticMesh(Mesh[S]);
            auto& M = Colors.FindOrAdd(Color);
            if (!M)
            {
                M = UMaterialInstanceDynamic::Create(Color & Glow ? Light : Lit, Root);
                FLinearColor Tint = FLinearColor::FromSRGBColor(FColor(Color | 0xff000000));
                M->SetVectorParameterValue(TEXT("Tint"), Tint * (Color & Glow ? 3.2f : 1.f));
            }
            B->SetMaterial(0,M);
        }
        B->AddInstance(FTransform(Angle,P,Size/100.));
    }

    void Tree(V P, double Scale, bool Pink)
    {
        Part(Land,Drum,P+V(0,0,63)*Scale,V(19,19,130)*Scale,0x563d39);
        if (Pink)
        {
            for (int i=0;i<13;i++)
            {
                V Q(Rand(-74,74),Rand(-74,74),Rand(104,185));
                Part(Land,Ball,P+Q*Scale,V(120,105,78)*Scale,i%3==0?0xffbac0:i%3==1?0xf77686:0xd54b73);
            }
        }
        else for (int i=0;i<3;i++)
        {
            double W = 122-23*i;
            Part(Land,Cone,P+V(0,0,100+52*i)*Scale,V(W,W,149)*Scale,i==0?0x125359:i==1?0x227570:0x409a7d);
        }
    }

    void Island(V P, double Size)
    {
        Part(Land,Cone,P-V(0,0,Size*.65),V(Size*1.95,Size*1.95,Size*1.28),0x44576a,R(180,0,0));
        Part(Land,Drum,P-V(0,0,42),V(Size*2,Size*2,80),0x335264);
        Part(Land,Drum,P,V(Size*2.02,Size*2.02,23),0x69ae78);
        for (int i=0;i<21;i++)
        {
            V Offset = R(0,i*17.14,0).Vector()*Size*.86;
            Part(Land,Ball,P+Offset-V(0,0,Size*.24),V(.4,.42,Rand(.43f,.75f))*Size,0x416376);
            Part(Land,Ball,P+Offset,V(.35,.34,.12)*Size,i%2?0x509775:0x84b967);
        }
    }

    void Landscape()
    {
        Make<USkyAtmosphereComponent>(Land);
        auto* Key = Make<UDirectionalLightComponent>(Land, V::ZeroVector,R(-38,49,0));
        Key->SetAtmosphereSunLight(true);
        Key->SetIntensity(4);
        Key->SetLightColor(FLinearColor(1,.79f,.59f));
        auto* Sky = Make<USkyLightComponent>(Land);
        Sky->SetIntensity(1.35f);
        Sky->RecaptureSky();
        auto* Fog = Make<UExponentialHeightFogComponent>(Land,V(0,0,-200));
        Fog->SetFogDensity(.041f);
        Fog->SetFogHeightFalloff(.12f);
        Fog->SetFogInscatteringColor(FLinearColor(.32f,.57f,.84f));
        Fog->SetStartDistance(1000);
        for (int i=0;i<60;i++)
        {
            V P = R(0,i*6.,0).Vector()*Rand(8500,16000);
            Part(Land,Cone,P-V(0,0,2100),V(5300,5200,Rand(5200,10200)),0x536e91);
        }
        for (int i=0;i<130;i++)
        {
            V P(Rand(-9900,9900),Rand(-9900,9900),Rand(-1950,-1190));
            for (int j=0;j<4;j++)
                Part(Land,Ball,P+V(Rand(-700,700),Rand(-750,750),Rand(-260,260)),V(2600,2100,1150),0xe5f4ff);
        }
        for (int i=0;i<16;i++)
        {
            V P = R(0,22.5*i+9,0).Vector()*Rand(2600,5300);
            P.Z = Rand(-400,480);
            Island(P,550);
            for (int j=0;j<11;j++) Tree(P+V(Rand(-340,340),Rand(-340,340),10),Rand(.7f,2.1f),j%5==1);
            Part(Land,Cone,P+V(0,0,330),V(185,185,740),Shell);
            Node* Fan = Make(Land,P+V(-59,0,628),R(0,i*22.5,0));
            Fans.Add(Fan);
            Part(Fan,Ball,V::ZeroVector,V(100),Brass);
            for (int j=0;j<3;j++)
            {
                R A(0,0,120*j);
                Part(Fan,Box,A.RotateVector(V(0,0,175)),V(18,45,295),Shell,A);
                Part(Fan,Box,A.RotateVector(V(0,0,295)),V(19,46,48),0xe75d3e,A);
            }
        }
        for (int i=0;i<5;i++)
        {
            Node* Ship = Make(Land);
            Ships.Add(Ship);
            Part(Ship,Ball,V(0),V(720,263,280),Shell);
            for (int j=-1;j<=1;j++)
                Part(Ship,Drum,V(j*172,0,0),V(j?248:284,j?251:286,30),j?Brass:Jade,R(90,0,0));
            Part(Ship,Ball,V(0,0,-150),V(314,120,99),Ink);
            Part(Ship,Box,V(-297,0,50),V(117,16,259),Jade,R(-25,0,0));
            for(int j=-3;j<=3;j++) Part(Ship,Ball,V(j*33,0,-140),V(17,128,24),Sun);
        }
        for (int i=0;i<95;i++)
        {
            auto* Petal = Make(Land);
            Petals.Add(Petal);
            Part(Petal,Ball,V(0),V(6,3,1),i%4?0xff95a2:Sun);
        }
    }

    void Workshop(int32 Index)
    {
        FDock& D = Docks.AddDefaulted_GetRef();
        int X = Index/3, Y = Index%3==0?0:Index%3==1?-1:1;
        V P(790*X+105*FMath::Abs(Y),Y*766,80*X);
        Island(P-V(0,0,45),350);
        Node* B = D.Base = Make(Land,P);
        uint32 Accent = Paint[Index];
        Part(B,Drum,V(0,0,-34),V(605,605,30),Ink);
        Part(B,Drum,V(0,0,-19),V(598,598,6),Ice);
        Part(B,Drum,V(0,0,-10),V(604,604,16),Shell);
        Part(B,Drum,V(0,0,-2),V(545,545,4),0x6a9296);
        for (int i=0;i<48;i++)
        {
            R A(0,7.5*i,0);
            Part(B,Box,A.Vector()*281,V(i%4?10:29,5,3),i%4?Ink:Brass,A);
            if(i%4==0) Part(B,Box,A.Vector()*143,V(255,1,1),Ink,A);
        }
        for (int i=0;i<10;i++)
        {
            R A(0,i*17.-77,0);
            V Q = A.Vector()*265;
            Part(B,Drum,Q+V(0,0,31),V(10,10,62),Ink);
            Part(B,Ball,Q+V(0,0,63),V(14),Sun);
            Part(B,Box,R(0,i*17.-68.5,0).Vector()*262+V(0,0,53),V(5,81,5),Brass,R(0,i*17.-68.5,0));
        }
        Tree(P+V(130,-280,-31),Index%2 ? 1.05 : 1.35,Index%3!=1);
        Tree(P+V(234,197,-31),Index%2 ? 1.58 : 1.03,Index%3==1);
        if(Index%2) Tree(P+V(176,249,-31),.83,false);
        if(Index==3 || Index==1)
        {
            // A striped lighthouse with an illuminated lantern room.
            V Foot(207,-161,0);
            for (int j=0;j<6;j++)
            {
                double Width=87-j*5;
                Part(B,Drum,Foot+V(0,0,23+j*46),V(Width,Width,46),j%2?Shell:Accent);
                Part(B,Ball,Foot+V(-Width*.5,0,24+j*46),V(8,15,23),Ink);
            }
            Part(B,Drum,Foot+V(0,0,280),V(110,110,12),Ink);
            Part(B,Drum,Foot+V(0,0,316),V(52,52,60),Sun);
            Part(B,Cone,Foot+V(0,0,366),V(107,107,48),Accent);
            for(int j=0;j<8;j++)
                Part(B,Drum,Foot+R(0,j*45,0).Vector()*36+V(0,0,316),V(5,5,60),Ink);
        }
        if(Index==4 || Index==5)
        {
            for(int j=0;j<17;j++)
            {
                R A(0,0,j*11.25);
                Part(B,Box,V(230,0,17)+A.RotateVector(V(0,-174,0)),V(30,21,36),j%2?Brass:Shell,A);
            }
        }
        for(int j=0;j<3;j++)
        {
            double Angle=113.+j*8;
            R A(0,Angle,0);
            V Q=A.Vector()*241;
            Part(B,Drum,Q+V(0,0,49),V(5,5,98),Brass);
            Part(B,Box,Q+V(0,0,77),V(4,32,41),j%2?Shell:Accent,A);
            Part(B,Ball,Q+V(0,0,102),V(10),Sun);
        }
        D.Courier = Make(Land);
        Part(D.Courier,Ball,V(0),V(23),Sun);
        for(int j=1;j<=6;j++) Part(D.Courier,Ball,V(-j*18,0,0),V(15-2*j),Ice);
        for(int i=0;i<42;i++)
        {
            V Q=R(0,Rand(-125,125),0).Vector()*Rand(300,335);
            Part(B,Ball,Q-V(0,0,16),V(73,65,Rand(45,99)),i%2?0x2d8363:0x97be58);
            Part(B,Ball,Q+V(0,0,18),V(9),i%2?0xff7071:0xffdd94);
        }
        for (int i=0;i<3;i++)
        {
            V Q(100+i*26,-153+i*18,23+i*12);
            Part(B,Box,Q,V(49,46,46),Brass);
            Part(B,Box,Q,V(51,29,48),Ink);
            Part(B,Box,Q-V(26,0,0),V(2,12,5),Ice);
        }
        // Split console and a rotating miniature skyline, one tower per file.
        V Desk(-30,84,0);
        Part(B,Drum,Desk+V(0,0,11),V(128,128,22),Ink);
        Part(B,Drum,Desk+V(0,0,44),V(85,85,58),Accent);
        Part(B,Drum,Desk+V(0,0,71),V(127,127,11),Shell);
        Part(B,Drum,Desk+V(0,0,79),V(114,114,7),Ink);
        Part(B,Drum,Desk+V(0,0,83),V(97,97,2),Ice);
        Part(B,Drum,Desk+V(0,0,84),V(91,91,2),Jade);
        D.Model = Make(B,Desk+V(0,0,90));
        D.Signal = Make(B,Desk+V(0,0,120));
        for (int i=0;i<18;i++)
            Part(D.Signal,Ball,R(0,i*20,0).Vector()*52,V(i%3?2:5),i%3?Ice:Sun);
        D.Scout = Make(B);
        Part(D.Scout,Ball,V(0),V(37,44,32),Shell);
        Part(D.Scout,Ball,V(-13,0,1),V(18,34,19),Ink);
        for (int S : {-1,1})
        {
            Part(D.Scout,Ball,V(-21,S*7,2),V(5),Ice);
            Part(D.Scout,Ball,V(0,S*28,2),V(28,27,6),Brass);
        }
        D.Body = Make(B,V(0,-29,0));
        Node* T = D.Body;
        Part(T,Ball,V(0,0,73),V(52,56,39),Ink);
        Part(T,Drum,V(0,0,82),V(53,53,14),Brass);
        Part(T,Ball,V(0,0,108),V(64,79,72),Shell);
        Part(T,Ball,V(-24,0,109),V(24,56,48),Accent);
        Part(T,Drum,V(-36,0,111),V(27,27,6),Ink,R(90,0,0));
        Part(T,Drum,V(-40,0,111),V(16,16,5),Ice,R(90,0,0));
        Part(T,Box,V(31,0,108),V(28,56,60),Ink);
        Part(T,Drum,V(0,0,144),V(37,37,29),Ink);
        Part(T,Drum,V(0,0,146),V(41,41,6),Sun);
        for(int i=0;i<2;i++)
        {
            int S=i*2-1;
            Node* Leg = D.Leg[i] = Make(T,V(0,18*S,68));
            Part(Leg,Drum,V(0,0,-27),V(18,18,53),Ink);
            Part(Leg,Ball,V(0,0,-14),V(28,28,40),Shell);
            Part(Leg,Ball,V(0,0,-34),V(27),Ink);
            Part(Leg,Ball,V(-10,0,-34),V(12,21,21),Accent);
            Part(Leg,Drum,V(0,0,-46),V(26,26,19),Shell);
            Part(Leg,Ball,V(-7,0,-57),V(48,33,23),Shell);
            Part(Leg,Ball,V(-7,0,-63),V(50,34,12),Ink);
            Node* Arm = D.Arm[i] = Make(T,V(0,42*S,123));
            Part(Arm,Ball,V(0),V(37),Accent);
            Part(Arm,Drum,V(0,0,-21),V(18,18,35),Ink);
            Part(Arm,Ball,V(0,0,-33),V(24),Brass);
            Part(Arm,Ball,V(-12,0,-46),V(29,29,46),Shell,R(-41,0,0));
            Part(Arm,Ball,V(-28,0,-64),V(24),Ink);
            for (int j=-1;j<2;j++)
                Part(Arm,Ball,V(-37,j*7,-69),V(14,6,12),0x334455);
        }
        D.Head = Make(T,V(0,0,195));
        D.Logo = Make(D.Head);
        Part(D.Head,Ball,V(13,0,0),V(52,81,78),Ink);
        for (int S : {-1,1})
        {
            Part(D.Head,Drum,V(13,S*39,0),V(35,35,13),Accent,R(0,0,90));
            Part(D.Head,Drum,V(13,S*46,0),V(22,22,3),Shell,R(0,0,90));
        }
    }

    void Clear(Node* Parent)
    {
        for(auto& Pair : Batches.FindOrAdd(Parent)) Pair.Value->ClearInstances();
    }

    void Read()
    {
        FString Data;
        if(!FFileHelper::LoadFileToString(Data,*(Folder/TEXT("view.json")))) return;
        TSharedPtr<FJsonObject> View;
        if(!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Data),View)) return;
        Focus = View->GetIntegerField(TEXT("focus"));
        Yaw = View->GetNumberField(TEXT("yaw"));
        Pitch = View->GetNumberField(TEXT("pitch"));
        Distance = View->GetNumberField(TEXT("distance"));
        auto& List = View->GetArrayField(TEXT("docks"));
        for(int i=0;i<Docks.Num();i++)
        {
            FDock& D = Docks[i];
            D.Base->SetVisibility(i<List.Num(),true);
            D.Courier->SetVisibility(false,true);
            D.Sender = -1;
            if(i>=List.Num()) continue;
            auto Item = List[i]->AsObject();
            D.Sender = Item->GetIntegerField(TEXT("sender"));
            D.Working = Item->GetBoolField(TEXT("active"));
            D.Delegating = Item->GetBoolField(TEXT("child"));
            int Count = Item->GetIntegerField(TEXT("files"));
            if(Count!=D.Files)
            {
                Clear(D.Model);
                D.Files=Count;
                for(int j=0;j<Count;j++)
                {
                    double H=20+(j*31)%65;
                    V Q=R(0,j*137.,0).Vector()*(9*FMath::Sqrt(double(j)));
                    Part(D.Model,Box,Q+V(0,0,H*.5),V(11,11,H),0x266896);
                    Part(D.Model,Box,Q+V(0,0,H),V(12,12,3),Sun);
                    for(int k=7;k<H;k+=9) Part(D.Model,Box,Q+V(0,0,k),V(11.5,11.5,2),Ice);
                }
            }
            FString Mark=Item->GetStringField(TEXT("icon"));
            if(D.Mark!=Mark && !Mark.IsEmpty())
            {
                FString Rows;
                if(!FFileHelper::LoadFileToString(Rows,*(Folder/Mark))) continue;
                Clear(D.Logo);
                D.Mark=Mark;
                TArray<FString> Lines;
                Rows.ParseIntoArrayLines(Lines);
                for(const FString& Line:Lines)
                {
                    TArray<FString> Fields;
                    if(Line.ParseIntoArrayWS(Fields)!=4) continue;
                    int X=FCString::Atoi(*Fields[0]), Y=FCString::Atoi(*Fields[1]);
                    int N=FCString::Atoi(*Fields[2]), C=FCString::Atoi(*Fields[3]);
                    Part(D.Logo,Box,V(-14,(X+.5*N-48)*1.04,(47.5-Y)*1.04),V(33,N*1.04,1.055),C);
                }
            }
        }
    }

    void Stream()
    {
        if (!Capture)
        {
            auto* Client = World->GetGameViewport();
            if (!Client || !Client->GetGameViewportWidget()) return;
            auto Viewport = StaticCastSharedPtr<FSceneViewport>(Client->GetGameViewportWidget()->GetViewportInterface().Pin());
            if (!Viewport || Viewport->GetSizeXY().X<=0) return;
            Capture = MakeShared<FFrameGrabber>(Viewport.ToSharedRef(),Viewport->GetSizeXY());
            Capture->StartCapturingFrames();
        }
        Capture->CaptureThisFrame(nullptr);
        auto Frames = Capture->GetCapturedFrames();
        if (!Frames.Num()) return;
        auto& Frame = Frames.Last();
        if(!Jpeg->SetRaw(Frame.ColorBuffer.GetData(),Frame.ColorBuffer.Num()*4,
            Frame.BufferSize.X,Frame.BufferSize.Y,ERGBFormat::BGRA,8)) return;
        auto Bytes = Jpeg->GetCompressed(90);
        int32 Size = Bytes.Num(), Sent = 0;
        if(!Socket->Send(reinterpret_cast<uint8*>(&Size),4,Sent) || Sent!=4)
        {
            FPlatformMisc::RequestExit(false);
            return;
        }
        for(int32 Offset=0;Offset<Size;Offset+=Sent)
            if(!Socket->Send(Bytes.GetData()+Offset,Size-Offset,Sent) || Sent<=0)
            {
                FPlatformMisc::RequestExit(false);
                return;
            }
    }

public:
    explicit FHarborScene(UWorld* InWorld) : World(InWorld)
    {
        Root = World->SpawnActor<AActor>();
        Land = Make(nullptr);
        FString Names[] = {TEXT("Cube"),TEXT("Sphere"),TEXT("Cylinder"),TEXT("Cone")};
        for(int i=0;i<4;i++) Mesh[i]=LoadObject<UStaticMesh>(nullptr,*(TEXT("/Engine/BasicShapes/")+Names[i]));
        Lit=LoadObject<UMaterial>(nullptr,TEXT("/Game/Porcelain"));
        Light=LoadObject<UMaterial>(nullptr,TEXT("/Game/Beacon"));
        Camera=World->SpawnActor<ACameraActor>();
        Camera->GetCameraComponent()->SetFieldOfView(62);
        Camera->GetCameraComponent()->SetConstraintAspectRatio(false);
        Camera->SetActorLocationAndRotation(V(-1600,-300,820),R(-25,10,0));
        World->GetFirstPlayerController()->SetViewTarget(Camera);
        Landscape();
        for(int i=0;i<6;i++) Workshop(i);
        int32 Port=0;
        if(FParse::Value(FCommandLine::Get(),TEXT("HarborPort="),Port))
        {
            Folder=FPaths::ProjectSavedDir()/FString::FromInt(Port);
            ISocketSubsystem* Sys=ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM);
            auto Addr=Sys->CreateInternetAddr();
            Addr->SetLoopbackAddress();
            Addr->SetPort(Port);
            Socket=Sys->CreateSocket(NAME_Stream,TEXT("Harbor"),Addr->GetProtocolType());
            if(!Socket || !Socket->Connect(*Addr)) FPlatformMisc::RequestExit(false);
            Jpeg=FModuleManager::LoadModuleChecked<IImageWrapperModule>("ImageWrapper").CreateImageWrapper(EImageFormat::JPEG);
        }
    }

    ~FHarborScene()
    {
        if(Capture) { Capture->StopCapturingFrames(); Capture->Shutdown(); }
        if(Socket) ISocketSubsystem::Get(PLATFORM_SOCKETSUBSYSTEM)->DestroySocket(Socket);
    }

    void Tick(float Dt)
    {
        Time+=Dt;
        if(Socket && Time-LastRead>.045) { Read(); LastRead=Time; }
        for(int i=0;i<Fans.Num();i++) Fans[i]->SetRelativeRotation(R(0,i*22.5,Time*24+i*73));
        for(int i=0;i<Ships.Num();i++)
        {
            R A(0,Time*1.6+i*72,0);
            Ships[i]->SetRelativeLocationAndRotation(A.Vector()*(2100+i*373)+V(0,0,490+120*sin(Time*.3+i)),R(0,A.Yaw+90,0));
        }
        for(int i=0;i<Petals.Num();i++)
        {
            double T=Time+i*138.713;
            Petals[i]->SetRelativeLocationAndRotation(V(430+609*sin(T*.22),fmod(T*78,2200.)-1100,490-fmod(T*38,530.)),R(T*73,T*89,0));
        }
        for(int i=0;i<Docks.Num();i++)
        {
            FDock& D=Docks[i];
            double T=Time*(1+i*.09)+i, Work=D.Working?1.:0.;
            double Walk=Work*FMath::Max(0.,sin(T*.69));
            if(Docks.IsValidIndex(D.Sender) && D.Sender!=i)
            {
                V From=Docks[D.Sender].Base->GetComponentLocation();
                V To=D.Base->GetComponentLocation();
                double U=fmod(Time*.23+i*.3,1.);
                V Position=FMath::Lerp(From,To,U)+V(0,0,170+275*sin(U*PI));
                D.Courier->SetVisibility(true,true);
                D.Courier->SetRelativeLocationAndRotation(Position,(To-From).Rotation());
            }
            D.Body->SetRelativeLocationAndRotation(V(19*sin(T*.69),-35-36*Walk,2+1.6*sin(T*3)+Walk*4*FMath::Abs(sin(T*6))),R(0,-17-14*sin(T*.69),0));
            D.Head->SetRelativeRotation(R(3+Work*12*sin(T*2),9*sin(T*1.8),4*cos(T*2)));
            for(int j=0;j<2;j++)
            {
                double S=j?1.:-1.;
                D.Leg[j]->SetRelativeRotation(R(S*Walk*26*sin(T*6),0,0));
                D.Arm[j]->SetRelativeRotation(R(-8+S*Walk*23*sin(T*6)-Work*(j?39:15)*(1+.43*sin(T*4+S)),j?-25:12,-S*(13+Work*(j?34:7))));
            }
            D.Signal->SetRelativeLocationAndRotation(V(-30,84,119+25*sin(T*2)),R(0,Time*55,0));
            D.Signal->SetVisibility(D.Working && D.Base->IsVisible(),true);
            D.Model->SetRelativeRotation(R(0,Time*12,0));
            D.Scout->SetVisibility(D.Delegating && D.Base->IsVisible(),true);
            D.Scout->SetRelativeLocation(V(55*cos(T),-122,170+21*sin(T*3)));
        }
        V Aim = Docks.IsValidIndex(Focus)?Docks[Focus].Base->GetComponentLocation()+V(0,17,118):V(360,0,65);
        double Speed=1.-exp(-Dt*5.);
        Target=FMath::Lerp(Target,Aim,Speed);
        R Direction(-Pitch,Yaw,0);
        V Eye=FMath::Lerp(Camera->GetActorLocation(),Target-Direction.Vector()*Distance,Speed);
        Camera->SetActorLocationAndRotation(Eye,(Target-Eye).Rotation());
        if(Socket) Stream();
    }
};

AHarborMode::AHarborMode() { PrimaryActorTick.bCanEverTick = true; DefaultPawnClass = nullptr; }
void AHarborMode::BeginPlay(){ Super::BeginPlay(); Scene=MakeShared<FHarborScene>(GetWorld()); }
void AHarborMode::Tick(float Dt){ Super::Tick(Dt); if(Scene) Scene->Tick(Dt); }
void AHarborMode::EndPlay(const EEndPlayReason::Type Reason){ Scene.Reset(); Super::EndPlay(Reason); }

