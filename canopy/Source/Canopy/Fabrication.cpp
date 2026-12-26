#include "Fabrication.h"
#include "PrintPath.h"
#include "Components/PointLightComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Engine/StaticMesh.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "ProceduralMeshComponent.h"
#include "StaticMeshResources.h"

namespace Canopy
{
namespace
{
V VectorOf(const Deposition::Point& P)
{
    return V(P.X, P.Y, P.Z);
}
Deposition::Point Coordinates(const V& P)
{
    return {P.X, P.Y, P.Z};
}

// Read exactly the rendered assembly, including nested piece transforms.
// Only the model libraries retain their LOD0 CPU buffers after upload.
bool TrianglesOf(const Placement& Part, std::vector<Deposition::Triangle>& Faces, FBox& Bounds)
{
    for (auto* Piece : Part.Pieces)
    {
        const UStaticMesh* Mesh = Piece->GetStaticMesh();
        const auto* Data = Mesh ? Mesh->GetRenderData() : nullptr;
        if (!Data || Data->LODResources.Num() == 0)
            return false;
        const auto& LOD = Data->LODResources[0];
        const auto& Positions = LOD.VertexBuffers.PositionVertexBuffer;
        if (!LOD.IndexBuffer.GetAllowCPUAccess() || !Positions.GetAllowCPUAccess() || !Positions.GetVertexData())
            return false;
        const auto Indices = LOD.IndexBuffer.GetArrayView();
        const auto& Transform = Piece->GetComponentTransform();
        TArray<V> Points;
        Points.Reserve(Positions.GetNumVertices());
        for (uint32 I = 0; I < Positions.GetNumVertices(); ++I)
        {
            const V P = Transform.TransformPosition(V(Positions.VertexPosition(I)));
            if (P.ContainsNaN())
                return false;
            Points.Add(P);
        }
        Faces.reserve(Faces.size() + Indices.Num() / 3);
        for (int32 I = 0; I + 2 < Indices.Num(); I += 3)
        {
            const V& A = Points[Indices[I]];
            const V& B = Points[Indices[I + 1]];
            const V& C = Points[Indices[I + 2]];
            Bounds += A;
            Bounds += B;
            Bounds += C;
            Faces.push_back({Coordinates(A), Coordinates(B), Coordinates(C)});
        }
    }
    return Bounds.IsValid != 0;
}

struct Axis
{
    USceneComponent* Node = nullptr;
    V Rest = V::ZeroVector;

    bool Bind(const Library& Desks, const Placement& Fixtures, const TCHAR* Prefix, int32 Bay)
    {
        const FName Id(*FString::Printf(TEXT("%s%d"), Prefix, Bay));
        const int32 Slot = Desks.Nodes.IndexOfByPredicate([Id](const Joint& Jt) { return Jt.Name == Id; });
        if (!Fixtures.Pivots.IsValidIndex(Slot) || !Fixtures.Pivots[Slot])
            return false;
        Node = Fixtures.Pivots[Slot];
        Rest = Node->GetComponentLocation();
        return true;
    }
};

// A flattened strand with longitudinal normals. Consecutive segments share
// rings. The second UV channel carries the exact arrival time at each ring,
// so a single material scalar advances it in lockstep with the outlet.
void Strand(FProcMeshSection& Section, const Deposition::Path& Path, const Deposition::Pass& L, int Begin, int End)
{
    constexpr int Sides = 7;
    constexpr double X[Sides] = {-.78, -1., -.83, 0., .83, 1., .78};
    constexpr double Z[Sides] = {.0, .39, .87, 1., .87, .39, .0};
    constexpr double NZ[Sides] = {-.22, 0., .68, 1., .68, 0., -.22};
    const double Height = L.Top - L.Bottom;
    const double Radius = FMath::Clamp(.55 * Height, .22, .82);
    const auto P = [&Path](int I) { return VectorOf(Path.Steps[I].To); };
    const bool Loop = Begin + 2 <= End && P(Begin - 1).Equals(P(End), .0001);
    auto& Vertices = Section.ProcVertexBuffer;
    auto& Indices = Section.ProcIndexBuffer;
    for (int I = Begin - 1; I <= End; ++I)
    {
        const V Mid = P(I);
        const V Before = I >= Begin ? P(I - 1) : Loop ? P(End - 1) : Mid;
        const V After = I < End ? P(I + 1) : Loop ? P(Begin) : Mid;
        const V Along = (Mid - Before).GetSafeNormal() + (After - Mid).GetSafeNormal();
        const V Forward = Along.GetSafeNormal(1.e-10, V::ForwardVector);
        const V Side(-Forward.Y, Forward.X, 0.);
        const auto Time = Path.Stamp(L, I);
        const uint32 Start = Vertices.Num();
        for (int J = 0; J < Sides; ++J)
        {
            auto& Vertex = Vertices.AddDefaulted_GetRef();
            Vertex.Position = Mid + Side * (X[J] * Radius);
            Vertex.Position.Z = L.Bottom + Z[J] * Height;
            Vertex.Normal = (Side * X[J] + V::UpVector * NZ[J]).GetSafeNormal();
            Vertex.Tangent = FProcMeshTangent(Forward, false);
            Vertex.Color = FColor(244, 154, 68);
            Vertex.UV0 = FVector2D(.36, .12);
            Vertex.UV1 = FVector2D(16., Time);
            Section.SectionLocalBox += Vertex.Position;
            if (J && I >= Begin)
            {
                const uint32 B = Start + J, A = B - Sides;
                Indices.Append({A - 1, A, B, A - 1, B, B - 1});
            }
        }
    }
}
} // namespace

struct Fabrication::Program
{
    Deposition::Path Path;
    Axis Nozzle, Bridge, Elevator;
    V Bed = V::ZeroVector;
    UMaterialInstanceDynamic* Skin = nullptr;
    UProceduralMeshComponent* Thread = nullptr;
    UPointLightComponent* Heater = nullptr;
    int32 Current = INDEX_NONE, Window = INDEX_NONE;
    double Progress = -1.;

    void Filament(const Deposition::Pose& State)
    {
        if (State.Settled == static_cast<int>(Path.Layers.size()))
        {
            if (Current != INDEX_NONE)
            {
                Thread->ClearAllMeshSections();
                Current = Window = INDEX_NONE;
            }
            return;
        }
        const auto& L = Path.Layers[State.Settled];
        // Cap transient vertex memory on pathological near-vertical soups.
        // Ordinary layers are submitted once, never rebuilt per frame.
        constexpr int Chunk = 8192;
        const int Segment = FMath::Max(0, State.Step - L.First) / Chunk;
        if (Current == State.Settled && Window == Segment)
            return;
        Current = State.Settled;
        Window = Segment;
        FProcMeshSection Section;
        const int First = FMath::Max(L.First, L.First + Segment * Chunk - 512);
        const int Last = FMath::Min(L.Last, L.First + (Segment + 1) * Chunk - 1);
        Section.ProcVertexBuffer.Reserve((Last - First + 2) * 7);
        Section.ProcIndexBuffer.Reserve((Last - First + 1) * 36);
        for (int I = First; I <= Last; ++I)
        {
            if (!Path.Steps[I].Printing)
                continue;
            const int Begin = I;
            while (I < Last && Path.Steps[I + 1].Printing)
                ++I;
            Strand(Section, Path, L, Begin, I);
        }
        Thread->SetProcMeshSection(0, Section);
    }
};

Fabrication::Fabrication() = default;
Fabrication::~Fabrication() = default;

bool Fabrication::Mount(Fabric& Draw, const Library& Desks, const Placement& Fixtures, int32 Bay, Placement& Part,
                        UMaterialInstanceDynamic* Strata)
{
    Reset();
    const auto* Mark = Desks.Marks.Find(Serial(TEXT("PrintBed"), Bay));
    if (!Mark || !Strata || !Part.Parent || Mark->W <= 0. || Mark->H <= 0.)
        return false;
    auto Job = MakeUnique<Program>();
    if (!Job->Nozzle.Bind(Desks, Fixtures, TEXT("Nozzle"), Bay) ||
        !Job->Bridge.Bind(Desks, Fixtures, TEXT("Bridge"), Bay) ||
        !Job->Elevator.Bind(Desks, Fixtures, TEXT("Elevator"), Bay))
        return false;
    std::vector<Deposition::Triangle> Faces;
    FBox Bounds(ForceInit);
    if (!TrianglesOf(Part, Faces, Bounds))
    {
        UE_LOG(LogTemp, Warning, TEXT("Canopy bay %d has no CPU-readable model triangles"), Bay);
        return false;
    }
    // Fit after rotation, centre in XY and ground the lowest vertex. Leave a
    // submillimetre gap to the platen to avoid coplanar horizontal surfaces.
    Job->Bed = Mark->Location.GetLocation() + V(0., 0., .075);
    const V Full = Bounds.GetSize();
    const V Base(Bounds.GetCenter().X, Bounds.GetCenter().Y, Bounds.Min.Z);
    const double Ratio =
        FMath::Min(1., FMath::Min3(Mark->W / FMath::Max(Full.X, .001), Mark->H / FMath::Max(Full.Y, .001),
                                   Deposition::HeightLimit / FMath::Max(Full.Z, .001)));
    auto Fit = [Base, Ratio](Deposition::Point& P) { P = Coordinates((VectorOf(P) - Base) * Ratio); };
    for (auto& Face : Faces)
    {
        Fit(Face.A);
        Fit(Face.B);
        Fit(Face.C);
    }
    if (!Job->Path.Build(Faces, Coordinates(Job->Nozzle.Rest - Job->Bed)))
        return false;
    T Pose = Part.Parent->GetComponentTransform();
    Pose.SetLocation(Job->Bed + (Pose.GetLocation() - Base) * Ratio);
    Pose.SetScale3D(Pose.GetScale3D() * Ratio);
    Part.Parent->SetWorldTransform(Pose);

    Job->Skin = Strata;
    auto* Thread = NewObject<UProceduralMeshComponent>(Draw.Host);
    Thread->SetMobility(EComponentMobility::Movable);
    Thread->SetupAttachment(Draw.Root);
    Thread->SetRelativeLocation(Draw.Root->GetComponentTransform().InverseTransformPosition(Job->Bed));
    Thread->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Thread->SetGenerateOverlapEvents(false);
    Thread->SetCanEverAffectNavigation(false);
    Thread->SetCastShadow(false);
    Thread->SetMaterial(0, Strata);
    Thread->RegisterComponent();
    Job->Thread = Thread;

    auto* Heater = NewObject<UPointLightComponent>(Draw.Host);
    Heater->SetMobility(EComponentMobility::Movable);
    Heater->SetupAttachment(Job->Nozzle.Node);
    Heater->SetRelativeLocation(V(0., .8, 1.8));
    Heater->SetCastShadows(false);
    Heater->SetLightColor(FLinearColor(1.f, .26f, .039f), false);
    Heater->SetIntensityUnits(ELightUnits::Candelas);
    Heater->SetAttenuationRadius(24.f);
    Heater->SetSourceRadius(1.7f);
    Heater->SetIntensity(.026f);
    Heater->RegisterComponent();
    Job->Heater = Heater;
    Run = MoveTemp(Job);
    Passes = static_cast<int32>(Run->Path.Layers.size());
    Steps = static_cast<int32>(Run->Path.Steps.size()) - 1;
    Seconds = Run->Path.Duration;
    Seek(0.);
    return true;
}

void Fabrication::Seek(double Fraction)
{
    if (!Run || !FMath::IsFinite(Fraction))
        return;
    const double Progress = FMath::Clamp(Fraction, 0., 1.);
    if (Progress == Run->Progress)
        return;
    Run->Progress = Progress;
    const auto State = Run->Path.At(Progress);
    Extruding = State.Printing;
    Finished = double(State.Settled) / Passes;
    Position = Run->Bed + VectorOf(State.Tip);
    Cut = Run->Bed.Z + State.Cut;
    Run->Nozzle.Node->SetWorldLocation(Position);
    Run->Bridge.Node->SetWorldLocation(V(Run->Bridge.Rest.X, Position.Y, Position.Z));
    Run->Elevator.Node->SetWorldLocation(V(Run->Elevator.Rest.X, Run->Elevator.Rest.Y, Position.Z));
    Run->Skin->SetScalarParameterValue(TEXT("Layer"), float(Cut));
    Run->Skin->SetScalarParameterValue(TEXT("Bead"), float(State.Bead));
    Run->Skin->SetScalarParameterValue(TEXT("Seconds"), float(Progress * Seconds));
    Run->Heater->SetVisibility(Progress > 0. && Finished < 1.);
    Run->Filament(State);
}

void Fabrication::Reset()
{
    if (!Run)
        return;
    if (IsValid(Run->Thread))
        Run->Thread->DestroyComponent();
    if (IsValid(Run->Heater))
        Run->Heater->DestroyComponent();
    for (auto* Mount : {&Run->Nozzle, &Run->Bridge, &Run->Elevator})
        if (IsValid(Mount->Node))
            Mount->Node->SetWorldLocation(Mount->Rest);
    Position = Run->Nozzle.Rest;
    Run.Reset();
    Cut = Seconds = Finished = 0.;
    Passes = Steps = 0;
    Extruding = false;
}
} // namespace Canopy
