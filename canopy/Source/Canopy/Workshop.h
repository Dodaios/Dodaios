#pragma once

#include "Fabrication.h"

namespace CanopyMotion
{
struct FShopInput;
}

namespace Canopy
{
struct Setting;
class Film;

// The station owns the queue. Unreal owns the physical motion and acknowledges
// the in-progress ticket after the tool has cleared the finished surface.
class Workshop
{
public:
    explicit Workshop(Setting& Owner) : Shop(Owner) {}
    ~Workshop();
    void Apply(const J& Message, double Seconds);
    void Step(double Seconds, Film& Camera, bool Authorize);
    void Motion(CanopyMotion::FShopInput& Input) const;
    void Retire(const FString& Old);
    double Progress(const FString& Code) const;
    J Report() const;
    void Preserve(const J& Orders) const;

private:
    struct Job
    {
        FString Code, Ticket, Owner, Receipt, Format;
        Placement Model;
    };
    struct Cell : Job
    {
        Fabrication Tool;
        double Start = 0., Fraction = 0.;
        bool Error = false;
        bool Sample = false;
    };
    void StartCell(int32 Index, const J& Item, double Seconds);
    void Display(int32 Index, const J& Item);
    void Viewport(int32 Index, bool Authorize);
    void Assign(Job& Slot, const J& Item);
    Setting& Shop;
    Cell Bays[3];
    Job Results[3];
    TArray<Job> Products;
    Placement Detail;
    FString CADCode;
    int32 DetailTriangles = 0;
    int64 Revision = -1;
};
} // namespace Canopy
