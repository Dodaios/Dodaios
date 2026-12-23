#include "Draft.h"
#include "Async/ParallelFor.h"
#include "Dom/JsonObject.h"
#include "Misc/Base64.h"
#include "Misc/FileHelper.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "SceneMesh.h"
#include "Sight.h"
#include "Tasks/Task.h"
#include "Wake.h"

namespace Canopy
{
bool ReadHeader(const FString& File, TArray<uint8>& Binary, uint32& Size, J& Doc)
{
    if (!FFileHelper::LoadFileToArray(Binary, *File) || Binary.Num() < 10 ||
        FMemory::Memcmp(Binary.GetData(), "CNY7", 4) != 0)
        return false;
    FMemory::Memcpy(&Size, Binary.GetData() + 4, 4);
    if (Size > uint32(Binary.Num() - 8) || Size > (64u << 20))
        return false;
    FUTF8ToTCHAR Header((const ANSICHAR*)Binary.GetData() + 8, Size);
    const FString Text(Header.Length(), Header.Get());
    return FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Doc) && Doc.IsValid();
}

namespace
{
enum class EGeometrySet : uint8
{
    Bodies,
    Cedars,
    Trail
};

float TrailThreshold(const FString& Name)
{
    // Projected diameter, evaluated for each instance by the mesh renderer.
    // Long branches carry their silhouette further than a single fern blade.
    static constexpr struct
    {
        const TCHAR* Prefix;
        TCHAR Last;
        float Fraction;
    } Families[] = {{TEXT("Douglas fir "), '7', .228f},        {TEXT("Bay maple slope "), '3', .172f},
                    {TEXT("Bay maple walk "), '7', .172f},     {TEXT("Bay sapling "), '2', .12f},
                    {TEXT("Groundcover "), '3', .058f},        {TEXT("Wild bramble "), '3', .073f},
                    {TEXT("Ground flora grass "), '1', .042f}, {TEXT("Ground flora ferns "), '1', .055f},
                    {TEXT("Ground flora scrub "), '1', .055f}};
    for (const auto& Family : Families)
        if (Name.Len() == FCString::Strlen(Family.Prefix) + 1 &&
            Name.StartsWith(Family.Prefix, ESearchCase::CaseSensitive) && Name[Name.Len() - 1] >= '0' &&
            Name[Name.Len() - 1] <= Family.Last)
            return Family.Fraction;
    return 0.f;
}

bool ReadLevels(const FString& File, TArray<uint8>& Binary, TMap<FString, MeshSlice>& Slices, EGeometrySet Set)
{
    const bool Forest = Set == EGeometrySet::Cedars;
    const bool Trail = Set == EGeometrySet::Trail;
    uint32 Size = 0;
    J Doc;
    const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
    if (!ReadHeader(File, Binary, Size, Doc) || !Doc->TryGetArrayField(TEXT("groups"), Items) || !Items ||
        Items->Num() != (Forest  ? 32
                         : Trail ? 37
                                 : 36))
        return false;
    int64 Offset = Size + 8;
    for (const auto& Item : *Items)
    {
        const J* Entry = nullptr;
        FString Name;
        int32 Vertices = 0, Indices = 0;
        if (!Item || !Item->TryGetObject(Entry) || !Entry || !Entry->IsValid() ||
            !(*Entry)->TryGetStringField(TEXT("name"), Name) ||
            (Trail ? TrailThreshold(Name) <= 0.f
                   : !Name.StartsWith(Forest ? TEXT("Ridge cedar ") : TEXT("Worker | "))) ||
            Slices.Contains(Name) || !(*Entry)->TryGetNumberField(TEXT("vertices"), Vertices) ||
            !(*Entry)->TryGetNumberField(TEXT("indices"), Indices) || Vertices < 3 || Vertices > 100000 ||
            Indices < 3 || Indices > 300000 || Indices % 3)
            return false;
        const int64 End = Offset + int64(Vertices) * sizeof(Vertex) + int64(Indices) * sizeof(uint32);
        bool Glass = false;
        if (Trail && (!(*Entry)->TryGetBoolField(TEXT("glass"), Glass) || Glass))
            return false;
        if (Forest && (!(*Entry)->TryGetBoolField(TEXT("glass"), Glass) || Glass || Name.Len() != 15 ||
                       Name[13] != ' ' || Name[12] < '0' || Name[12] > '3' || Name[14] < '0' || Name[14] > '7'))
            return false;
        if (End > Binary.Num())
            return false;
        Slices.Add(Name, MeshSlice{Binary.GetData() + Offset, Vertices, Indices});
        Offset = End;
    }
    return Offset == Binary.Num();
}
T ReadTransform(const J& From)
{
    const auto& A = From->GetArrayField(TEXT("t"));
    auto Q = [&A](int I) { return A[I]->AsNumber(); };
    FQuat Rot(Q(3), Q(4), Q(5), Q(6));
    Rot.Normalize();
    return T(Rot, V(Q(0), Q(1), Q(2)), V(Q(7), Q(8), Q(9)));
}

bool Fill(FStaticMeshLODResources& Level, const MeshSlice& Slice, bool Readable, FBoxSphereBounds* Bounds)
{
    const auto* Input = reinterpret_cast<const Vertex*>(Slice.Data);
    const uint8* Faces = Slice.Data + int64(Slice.Count) * sizeof(Vertex);
    TArray<uint32> Indices;
    Indices.Reserve(Slice.Indices);
    TBitArray<> Used(false, Slice.Count);
    uint32 Low = MAX_uint32, High = 0;
    for (int32 I = 0; I < Slice.Indices; I += 3)
    {
        uint32 Ids[3];
        FMemory::Memcpy(Ids, Faces + int64(I) * sizeof(uint32), sizeof(Ids));
        if (FMath::Max3(Ids[0], Ids[1], Ids[2]) >= uint32(Slice.Count))
            return false;
        if (Ids[0] == Ids[1] || Ids[0] == Ids[2] || Ids[1] == Ids[2])
            continue;
        for (const uint32 Id : Ids)
        {
            Indices.Add(Id);
            Used[Id] = true;
            Low = FMath::Min(Low, Id);
            High = FMath::Max(High, Id);
        }
    }
    if (Indices.IsEmpty())
        return false;

    auto& Buffers = Level.VertexBuffers;
    Buffers.PositionVertexBuffer.Init(Slice.Count, Readable);
    Buffers.StaticMeshVertexBuffer.Init(Slice.Count, 2, Readable);
    Buffers.ColorVertexBuffer.Init(Slice.Count, Readable);
    FBox Box(ForceInit);
    for (int32 I = 0; I < Slice.Count; ++I)
    {
        const Vertex& P = Input[I];
        const FVector3f At(P.X, P.Y, P.Z);
        const V Normal = VertexNormal(P);
        const FVector3f N(Normal), X(VertexTangent(Normal));
        Buffers.PositionVertexBuffer.VertexPosition(I) = At;
        Buffers.StaticMeshVertexBuffer.SetVertexTangents(I, X, FVector3f::CrossProduct(N, X).GetSafeNormal(), N);
        Buffers.StaticMeshVertexBuffer.SetVertexUV(I, 0, FVector2f(float(P.Grain / 255.), float(P.Metal / 255.)));
        Buffers.StaticMeshVertexBuffer.SetVertexUV(I, 1, FVector2f(P.Kind, P.Emission));
        Buffers.ColorVertexBuffer.VertexColor(I) = FColor(P.Red, P.Green, P.Blue);
        if (Bounds && Used[I])
            Box += V(At);
    }
    if (Bounds)
    {
        Box.GetCenterAndExtents(Bounds->Origin, Bounds->BoxExtent);
        double Radius = 0.;
        for (TConstSetBitIterator<> It(Used); It; ++It)
        {
            const Vertex& P = Input[It.GetIndex()];
            Radius = FMath::Max(Radius, (V(P.X, P.Y, P.Z) - Bounds->Origin).SizeSquared());
        }
        Bounds->SphereRadius = FMath::Sqrt(Radius);
    }

    auto& Section = Level.Sections.AddDefaulted_GetRef();
    Section.MaterialIndex = 0;
    Section.FirstIndex = 0;
    Section.NumTriangles = Indices.Num() / 3;
    Section.MinVertexIndex = Low;
    Section.MaxVertexIndex = High;
    Section.bEnableCollision = true;
    Section.bCastShadow = true;
    Level.IndexBuffer.TrySetAllowCPUAccess(Readable);
    Level.IndexBuffer.SetIndices(Indices,
                                 High > MAX_uint16 ? EIndexBufferStride::Force32Bit : EIndexBufferStride::Force16Bit);
    Level.bHasColorVertexData = true;
    return true;
}

struct Order
{
    FString File;
    UE::Tasks::TTask<TUniquePtr<Draft>> Work;
};
// Only the game thread adds and removes orders.
TArray<Order>& Orders()
{
    static TArray<Order> Pending;
    return Pending;
}
FString FileOf(const FString& Home, const FString& Name)
{
    return Home / (Name + TEXT(".cny"));
}
int32 Find(const FString& Home, const FString& Name)
{
    const FString File = FileOf(Home, Name);
    return Orders().IndexOfByPredicate([&](const Order& Item) { return Item.File == File; });
}

/** The levels of one mesh, from the full detail to the horizon. */
struct Job
{
    TArray<MeshSlice, TInlineAllocator<3>> Levels;
    // Projected diameter below which the next level takes over.
    float Screen[2] = {.75f, .75f};
    MeshSlice Primary{};
};

void Obstruct(Sight& Blockers, const MeshSlice& Slice, const T& PlaceAt, bool Glass, bool Exterior)
{
    const auto* Coords = reinterpret_cast<const Vertex*>(Slice.Data);
    const auto* Faces = Slice.Data + int64(Slice.Count) * sizeof(Vertex);
    TArray<FVector3f> Points;
    Points.Reserve(Slice.Count);
    for (int I = 0; I < Slice.Count; ++I)
    {
        const auto& P = Coords[I];
        Points.Add(FVector3f(PlaceAt.TransformPosition(V(P.X, P.Y, P.Z))));
    }
    for (int I = 0; I < Slice.Indices; I += 3)
    {
        uint32 F[3];
        FMemory::Memcpy(F, Faces + int64(I) * sizeof(uint32), sizeof(F));
        // Material ids follow Art/weave.py. Leaves and water are permeable.
        const uint8 Kind = Coords[F[0]].Kind;
        if (Exterior && Kind == 6)
            continue;
        Blockers.Add(Points[F[0]], Points[F[1]], Points[F[2]], Glass, Kind == 10);
    }
}

TUniquePtr<Draft> Read(const FString& Home, const FString& Name, bool Urgent)
{
    const double Start = FPlatformTime::Seconds();
    auto Made = MakeUnique<Draft>();
    TArray<uint8> Binary;
    auto& Memory = Made->Memory;
    const FString File = FileOf(Home, Name);
    uint32 Size = 0;
    J Doc;
    if (!ReadHeader(File, Binary, Size, Doc))
    {
        UE_LOG(LogTemp, Warning, TEXT("Canopy missing or incomplete geometry: %s"), *Name);
        return nullptr;
    }
    TArray<uint8> ReducedData;
    TMap<FString, MeshSlice> Bodies;
    if (Name == TEXT("robots") && FPaths::FileExists(Home / TEXT("robots_far.cny")) &&
        !FParse::Param(FCommandLine::Get(), TEXT("CanopyFullBodies")))
    {
        if (!ReadLevels(Home / TEXT("robots_far.cny"), ReducedData, Bodies, EGeometrySet::Bodies))
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy could not read the secondary rig"));
            return nullptr;
        }
        Memory += ReducedData.Num();
    }
    TArray<uint8> CrownData, LimbData;
    TMap<FString, MeshSlice> Crowns, Limbs;
    if (Name == TEXT("redwood") &&
        (FPaths::FileExists(Home / TEXT("cedars.cny")) || FPaths::FileExists(Home / TEXT("cedars_mid.cny"))))
    {
        if (!ReadLevels(Home / TEXT("cedars.cny"), CrownData, Crowns, EGeometrySet::Cedars) ||
            !ReadLevels(Home / TEXT("cedars_mid.cny"), LimbData, Limbs, EGeometrySet::Cedars))
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy could not read the cedar mesh levels"));
            return nullptr;
        }
        Memory += CrownData.Num() + LimbData.Num();
    }
    TArray<uint8> TrailData;
    TMap<FString, MeshSlice> Trail;
    if (Name == TEXT("redwood") && FPaths::FileExists(Home / TEXT("trail.cny")))
    {
        if (!ReadLevels(Home / TEXT("trail.cny"), TrailData, Trail, EGeometrySet::Trail))
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy could not read the close woodland library"));
            return nullptr;
        }
        Memory += TrailData.Num();
    }
    TSet<FString> Joined, TrailMatches;
    Made->Set = MakeUnique<Library>();
    auto* Set = Made->Set.Get();
    if (Name == TEXT("kestrel"))
    {
        const TArray<TSharedPtr<FJsonValue>>* Maps = nullptr;
        if (Doc->TryGetArrayField(TEXT("airspace"), Maps) && Maps->Num() == 4)
            for (const auto& Field : *Maps)
            {
                auto& Tile = Set->Airspace.AddDefaulted_GetRef();
                if (!FBase64::Decode(Field->AsString(), Tile) ||
                    (Tile.Num() != 544 * 544 && Tile.Num() != 1024 * 1024 && Tile.Num() != 1536 * 1536))
                    return nullptr;
            }
    }
    const bool Exterior =
        Name == TEXT("redwood") || Name == TEXT("mesa") || Name == TEXT("circuit") || Name == TEXT("harbor");
    if (Exterior || Name == TEXT("campus") || Name == TEXT("loft") || Name == TEXT("garden") ||
        Name == TEXT("stations") || Name == TEXT("archive") || Name == TEXT("review") ||
        Name == TEXT("instruments") || Name == TEXT("pitlane") || Name == TEXT("sandstone"))
        Set->Blockers = MakeShared<Sight>();
    for (const auto& K : Doc->GetObjectField(TEXT("anchors"))->Values)
    {
        auto O = K.Value->AsObject();
        Set->Marks.Add(FString(FStringView(K.Key)), Fixture{ReadTransform(O), O->GetNumberField(TEXT("w")) * 100.,
                                                            O->GetNumberField(TEXT("h")) * 100.});
    }
    for (auto& VJ : Doc->GetArrayField(TEXT("nodes")))
    {
        auto Node = VJ->AsObject();
        const int32 P = Node->GetIntegerField(TEXT("parent"));
        if (P < -1 || P >= Set->Nodes.Num())
            return nullptr;
        Set->Nodes.Add({FName(*Node->GetStringField(TEXT("name"))), FName(*Node->GetStringField(TEXT("role"))), P,
                        ReadTransform(Node)});
    }
    if (Exterior)
        for (const auto& K : Set->Marks)
            if (K.Key.StartsWith(TEXT("Tree_")))
                Set->Blockers->Trunk(K.Value.Location);
    TArray<Job> Jobs;
    int64 Offset = 8 + Size;
    int32 ReducedParts = 0;
    int64 FullCount = 0, FarCount = 0;
    const bool Printable = Name.Len() == 24 || Name == TEXT("apex") || Name == TEXT("resin") ||
                           Name == TEXT("frame") || Name == TEXT("cage");
    for (const auto& Value : Doc->GetArrayField(TEXT("groups")))
    {
        auto Info = Value->AsObject();
        const int32 N = Info->GetIntegerField(TEXT("vertices")), K = Info->GetIntegerField(TEXT("indices"));
        const bool Glass = Info->GetBoolField(TEXT("glass"));
        const int64 End = Offset + int64(N) * sizeof(Vertex) + int64(K) * 4;
        if (N <= 0 || N > 5000000 || K <= 0 || K > 15000000 || K % 3 || End > Binary.Num())
            return nullptr;
        const FString GroupName = Info->GetStringField(TEXT("name"));
        const auto* Far = Bodies.IsEmpty() ? nullptr : Bodies.Find(GroupName);
        if (Far)
        {
            ++ReducedParts;
            FullCount += K / 3;
            FarCount += Far->Indices / 3;
        }
        const MeshSlice Primary{Binary.GetData() + Offset, N, K};
        const auto* Crown = Crowns.IsEmpty() ? nullptr : Crowns.Find(GroupName);
        const auto* Middle = Crown ? Limbs.Find(GroupName) : nullptr;
        if (Crown)
        {
            if (Glass || !Middle || Middle->Indices <= K || Crown->Indices <= Middle->Indices ||
                Joined.Contains(GroupName))
                return nullptr;
            Joined.Add(GroupName);
        }
        const auto* Plant = Trail.IsEmpty() ? nullptr : Trail.Find(GroupName);
        if (Plant)
        {
            if (Glass || Far || Crown || Plant->Indices <= K || TrailMatches.Contains(GroupName))
                return nullptr;
            TrailMatches.Add(GroupName);
        }
        auto& Cut = Made->Patterns.AddDefaulted_GetRef();
        auto& Work = Jobs.AddDefaulted_GetRef();
        Cut.Name = GroupName;
        Cut.First = Set->Parts.Num();
        Work.Primary = Primary;
        if (Plant)
        {
            Work.Levels = {*Plant, Primary};
            Work.Screen[0] = TrailThreshold(GroupName);
        }
        else if (Crown)
        {
            // A wide orbit can bring ridge trees to within metres of the lens.
            // Let GPU scene culling select a crown per individual instance.
            Work.Levels = {*Crown, *Middle, Primary};
            Work.Screen[0] = .34f;
            Work.Screen[1] = .119f;
        }
        else
        {
            Work.Levels.Add(Primary);
            if (Far)
                Work.Levels.Add(*Far);
            if (Name == TEXT("redwood") && GroupName == TEXT("Tidal reach"))
            {
                Cut.Surface = TEXT("River");
                Set->Soundings = MakeShared<Estuary::Bed>();
                const auto* Samples = reinterpret_cast<const Vertex*>(Primary.Data);
                for (int I = 0; I < N; ++I)
                    Set->Soundings->Sound(.01 * Samples[I].X, .01 * Samples[I].Y, Samples[I].Emission - 8.f);
            }
            else if (Name == TEXT("kestrel") && GroupName.StartsWith(TEXT("CP Airframe - ")))
                Cut.Surface = TEXT("Airframe");
            else
            {
                Cut.Surface = Glass ? TEXT("Glazing") : TEXT("Finish");
                Cut.Asset = ShellAsset(Name, GroupName, Glass, Primary);
            }
        }
        Offset = End;
        if (Name == TEXT("redwood") && GroupName == TEXT("Bow spray"))
        {
            Cut.Spray = true;
            continue;
        }
        if (Name == TEXT("stations") && GroupName.StartsWith(TEXT("Guide_")))
        {
            Cut.Neighbor = GroupName.RightChop(6);
            continue;
        }
        if (Name == TEXT("redwood") && GroupName.StartsWith(TEXT("Neighbor_")))
        {
            Cut.Neighbor = GroupName.RightChop(9);
            continue;
        }
        const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
        if (Info->TryGetArrayField(TEXT("instances"), Items))
        {
            for (const auto& Item : *Items)
            {
                auto Row = Item->AsObject();
                const T PlaceAt = ReadTransform(Row);
                const int32 Slot = Row->GetIntegerField(TEXT("node"));
                Set->Parts.Add({nullptr, PlaceAt, Slot, Glass});
                if (Name == TEXT("redwood") && Slot < 0 && !Glass &&
                    (GroupName == TEXT("Way light") || GroupName == TEXT("Path lantern") ||
                     GroupName == TEXT("Forest line interchange")))
                    Set->Luminaires.FindOrAdd(GroupName).Add(PlaceAt);
            }
        }
        Cut.Count = Set->Parts.Num() - Cut.First;
    }
    if (Offset != Binary.Num())
        return nullptr;

    // Every mesh is independent. This is most of the work of an opening.
    std::atomic<bool> Sound = true;
    ParallelFor(
        TEXT("CanopyWeave"), Jobs.Num(), 1,
        [&](int32 Index)
        {
            const auto& Job = Jobs[Index];
            auto Data = MakeUnique<FStaticMeshRenderData>();
            Data->AllocateLODResources(Job.Levels.Num());
            for (int32 Level = 0; Level < Job.Levels.Num(); ++Level)
            {
                // Print bays intersect real LOD0 triangles. The landscape and rig never
                // need a second, CPU-readable copy of their render buffers.
                if (!Fill(Data->LODResources[Level], Job.Levels[Level], Printable, Level ? nullptr : &Data->Bounds))
                {
                    Sound = false;
                    return;
                }
                Data->ScreenSize[Level].Default = Level ? Job.Screen[Level - 1] : 1.f;
            }
            // Every body part switches at the same projected world scale. A
            // 1.8 m standing worker is about 130 pixels tall at the UHD cut.
            // The individual three-dimensional head emblems retain full detail.
            if (!Bodies.IsEmpty() && Job.Levels.Num() == 2)
                Data->ScreenSize[1].Default = Data->Bounds.SphereRadius * (2.f * 130.f / (180.f * 2160.f));
            Made->Patterns[Index].Data = MoveTemp(Data);
        },
        Urgent ? EParallelForFlags::Unbalanced
               : EParallelForFlags::Unbalanced | EParallelForFlags::BackgroundPriority);
    if (!Sound)
    {
        UE_LOG(LogTemp, Error, TEXT("Canopy geometry build error in %s"), *Name);
        return nullptr;
    }
    if (Set->Blockers)
        for (int32 Index = 0; Index < Jobs.Num(); ++Index)
        {
            const auto& Cut = Made->Patterns[Index];
            const FBox Box = Cut.Data->Bounds.GetBox();
            for (int32 Part = Cut.First; Part < Cut.First + Cut.Count; ++Part)
            {
                const auto& Piece = Set->Parts[Part];
                if (Piece.Node < 0 && Sight::Region().Intersect(Box.TransformBy(Piece.Relative)))
                    Obstruct(*Set->Blockers, Jobs[Index].Primary, Piece.Relative, Piece.Glass, Exterior);
            }
        }
    if (!Trail.IsEmpty())
    {
        if (TrailMatches.Num() != Trail.Num())
            return nullptr;
        UE_LOG(LogTemp, Display, TEXT("Canopy trail: %d woodland meshes with two geometry levels"),
               TrailMatches.Num());
    }
    if (!Crowns.IsEmpty())
    {
        if (Joined.Num() != Crowns.Num())
            return nullptr;
        UE_LOG(LogTemp, Display, TEXT("Canopy forest: %d crowns with three geometry levels"), Joined.Num());
    }
    if (!Bodies.IsEmpty())
    {
        if (ReducedParts != Bodies.Num() || FarCount >= FullCount)
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy secondary rig does not match the primary rig"));
            return nullptr;
        }
        UE_LOG(LogTemp, Display, TEXT("Canopy rig: %d articulated meshes, %lld to %lld triangles"), ReducedParts,
               FullCount, FarCount);
    }
    Memory += Binary.Num();
    Binary.Empty();
    Made->Seconds = FPlatformTime::Seconds() - Start;
    return Made;
}
} // namespace

FString SceneFolder()
{
    FString Home = FPaths::ProjectSavedDir() / TEXT("Scene");
    FParse::Value(FCommandLine::Get(), TEXT("CanopyRoot="), Home);
    return Home;
}

bool Expected(const FString& Home, const FString& Name)
{
    return Find(Home, Name) != INDEX_NONE;
}

void Expect(const FString& Home, const FString& Name, bool Urgent)
{
    if (Expected(Home, Name) || !FPaths::FileExists(FileOf(Home, Name)))
        return;
    Orders().Add({FileOf(Home, Name),
                  UE::Tasks::Launch(
                      TEXT("CanopyLibrary"), [Home, Name, Urgent] { return Read(Home, Name, Urgent); },
                      Urgent ? UE::Tasks::ETaskPriority::High : UE::Tasks::ETaskPriority::BackgroundNormal)});
}

void ExpectDistrict(const FString& Home, int32 Id, TFunctionRef<bool(const FString&)> Known)
{
    // The largest libraries first, so that the small ones fill the idle workers.
    TArray<const TCHAR*> Names{Districts[Id], Id == 2 ? TEXT("loft") : TEXT("campus")};
    if (Id != 2)
        Names.Add(TEXT("garden"));
    if (Id == 1)
        Names.Add(TEXT("pitlane"));
    if (Id == 3)
        Names.Add(TEXT("sandstone"));
    Names.Append({TEXT("kestrel"), TEXT("stations"), TEXT("tug"), TEXT("robots"), TEXT("apex"), TEXT("archive"),
                  TEXT("forest"), TEXT("review"), TEXT("instruments")});
    for (const TCHAR* Name : Names)
        if (!Known(Name))
            Expect(Home, Name, true);
}

bool Collectable(const FString& Home, const FString& Name)
{
    const int32 Index = Find(Home, Name);
    return Index != INDEX_NONE && Orders()[Index].Work.IsCompleted();
}

TUniquePtr<Draft> Collect(const FString& Home, const FString& Name)
{
    const int32 Index = Find(Home, Name);
    if (Index == INDEX_NONE)
        return Read(Home, Name, true);
    auto Made = MoveTemp(Orders()[Index].Work.GetResult());
    Orders().RemoveAt(Index);
    return Made;
}

void CancelOrders()
{
    for (auto& Item : Orders())
        Item.Work.Wait();
    Orders().Empty();
}
} // namespace Canopy
