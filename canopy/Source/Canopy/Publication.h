#pragma once
#include "Fabric.h"
#include "PrintStock.h"
class USceneCaptureComponent2D;
class UTextureRenderTarget2D;
class UProceduralMeshComponent;
class UPointLightComponent;
namespace CanopyMotion
{
struct FShopCell;
}
namespace Canopy
{
struct Setting;
struct PressMotion;
class Film;
class Publication
{
public:
    explicit Publication(Setting& Floor);
    void Update(double Seconds, const Film& Camera);
    void ProcessSheet(double Seconds, CanopyMotion::FShopCell& Cell);
    void Refit();
    void Start(double When);
    void Accept(const J& Message, double Seconds);
    J PaperReport() const;
    void SetDeskModel(const Placement* Preview);
    UTextureRenderTarget2D* CAD() const;
    UTexture2D* Artwork(const FString& Id) const { return Stock.Find(Id); }

private:
    struct View
    {
        USceneCaptureComponent2D* Lens = nullptr;
        UTextureRenderTarget2D* Source = nullptr;
        V Offset;
        float Fov;
    };
    struct Plate
    {
        UMaterialInstanceDynamic* Ink = nullptr;
        int32 Lens = 0;
        void Set(const TArray<View>& Views, UTexture2D* Texture, bool Blank = false) const;
    };
    void Prepare(View& Focus, int32 Width);
    void Capture(View& Cam, const FBox& Bounds, double Phase, bool Immediate);
    void Expose(int I, double Phase);
    void Mount(const FString& Tag, int Lens, bool Paper, int Edition);
    void BindStock();
    void Seek(const PressMotion& Motion);
    void Roll(double Travel, bool Initialize = false);
    void Feed(double Seconds);
    Setting& Shop;
    TArray<View> Views;
    TArray<UMaterialInstanceDynamic*> Plates;
    FBox Exhibit{ForceInit};
    View Desktop;
    FBox DeskBounds{ForceInit};
    TWeakObjectPtr<UStaticMeshComponent> Selected;
    double DeskAt = -20.;
    bool Borrowed = false;
    bool FreshDesktop = false;
    Plate Output, Proof, Design, Screen, Wall[3];
    UProceduralMeshComponent* Sheet = nullptr;
    UPointLightComponent* Lamp = nullptr;
    USceneComponent* Head = nullptr;
    USceneComponent* Drum = nullptr;
    USceneComponent* Pinch = nullptr;
    USceneComponent* Cart = nullptr;
    V HeadRest = V::ZeroVector, CartRest = V::ZeroVector;
    double PaperWidth = 0., PaperLength = 0., Radius = 10.5, PinchRadius = 3.2;
    double Wound = -1.;
    PrintStock Stock;
    TArray<FString> Gallery;
    FString Ticket, Current;
    double Revision = -1., Fraction = 0., Began = 0.;
    bool Broken = false, Running = false, Cut = false, Reprint = false;
    int32 Warmup = 0;
    int32 Next = 0;
    int32 LastRefresh = -1;
    double MonitorAt = -20.;
    bool WasVisible = false;
};
} // namespace Canopy
