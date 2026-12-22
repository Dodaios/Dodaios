#include "Fabric.h"
#include "Misc/Base64.h"
#include "SceneMesh.h"
#include "Wake.h"
#include "Sight.h"
#include "Components/HierarchicalInstancedStaticMeshComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/StaticMesh.h"
#include "Engine/Texture2D.h"
#include "Engine/World.h"
#include "Materials/Material.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "MaterialShared.h"
#include "Misc/App.h"
#include "RHIGlobals.h"
#include "RHIStrings.h"
#include "MeshDescription.h"
#include "MeshDescriptionBuilder.h"
#include "MeshUVChannelInfo.h"
#include "StaticMeshAttributes.h"
#include "StaticMeshResources.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"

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
} // namespace
void Fabric::Configure(UStaticMeshComponent* Part, USceneComponent* Anchor, UStaticMesh* Mesh, bool Glass,
                       bool CaptureOnly) const
{
    Part->SetMobility(EComponentMobility::Movable);
    Part->SetupAttachment(Anchor);
    Part->SetCollisionEnabled(ECollisionEnabled::NoCollision);
    Part->SetGenerateOverlapEvents(false);
    Part->SetCanEverAffectNavigation(false);
    // Set flags before SetStaticMesh starts pass-specific PSO preparation.
    Part->SetCastShadow(!Glass && !CaptureOnly);
    if (CaptureOnly)
        Part->SetVisibleInSceneCaptureOnly(true);
    Part->SetStaticMesh(Mesh);
    if (!Mesh->HasAnyFlags(RF_Transient))
        Part->SetMaterial(0, Finish(TEXT("Finish")));
}

V Point(double X, double Y, double Z)
{
    return V(X * 100., -Y * 100., Z * 100.);
}
FString Serial(const TCHAR* Prefix, int I)
{
    return FString::Printf(TEXT("%s_%02d"), Prefix, I);
}

Fabric::Fabric(UWorld* Space)
{
    Home = FPaths::ProjectSavedDir() / TEXT("Scene");
    FParse::Value(FCommandLine::Get(), TEXT("CanopyRoot="), Home);
    Host = Space->SpawnActor<AActor>();
    Root = Pivot(nullptr, T::Identity);
    const auto Platform = GetFeatureLevelShaderPlatform(Space->GetFeatureLevel());
    for (const TCHAR* Type : {TEXT("Finish"), TEXT("Glazing"), TEXT("Display"), TEXT("Strata"), TEXT("Pigment"),
                              TEXT("Viewport"), TEXT("River"), TEXT("Airframe"), TEXT("Vapor")})
    {
        FString Asset = FString::Printf(TEXT("/Game/Surfaces/%s.%s"), Type, Type);
        UMaterial* M = LoadObject<UMaterial>(nullptr, *Asset);
        if (!M || M->IsDefaultMaterial())
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy missing surface %s"), Type);
            return;
        }
        // A cooked asset can load even when the active GPU has no usable
        // shader map for it. The editor may still be compiling asynchronously.
        if (FPlatformProperties::RequiresCookedData() && FApp::CanEverRender())
        {
            const auto* Resource = M->GetMaterialResource(Platform);
            if (!M->GetUsageByFlag(MATUSAGE_InstancedStaticMeshes) || !Resource ||
                !Resource->HasValidGameThreadShaderMap() || !Resource->IsGameThreadShaderMapComplete())
            {
                UE_LOG(LogTemp, Error, TEXT("Canopy unusable surface %s on %s"), Type, *LexToString(Platform));
                return;
            }
        }
        auto* Inst = UMaterialInstanceDynamic::Create(M, Host);
        Inst->AddToRoot();
        Materials.Add(Type, Inst);
    }
    if (!Quality.Eco)
    {
        auto* FinishMaterial = Finish(TEXT("Finish"));
        auto* Timber = LoadObject<UTexture2D>(nullptr, TEXT("/Game/Build/Timber.Timber"));
        auto* Mineral = LoadObject<UTexture2D>(nullptr, TEXT("/Game/Build/Mineral.Mineral"));
        if (!Timber || !Mineral)
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy missing surface detail maps"));
            return;
        }
        FinishMaterial->SetTextureParameterValue(TEXT("Timber"), Timber);
        FinishMaterial->SetTextureParameterValue(TEXT("Mineral"), Mineral);
        FinishMaterial->SetScalarParameterValue(TEXT("Relief"), Quality.Detailed ? 1.f : .75f);
        UE_LOG(LogTemp, Display, TEXT("Canopy relief ready: timber %dx%d, mineral %dx%d"), Timber->GetSizeX(),
               Timber->GetSizeY(), Mineral->GetSizeX(), Mineral->GetSizeY());
    }
    bSurfacesReady = true;
    UE_LOG(LogTemp, Display, TEXT("Canopy surfaces ready: %d on %s"), Materials.Num(), *LexToString(Platform));
}
Fabric::~Fabric()
{
    for (auto M : Held)
        if (IsValid(M))
            M->RemoveFromRoot();
    for (auto& Pair : Materials)
        if (IsValid(Pair.Value))
            Pair.Value->RemoveFromRoot();
}
UMaterialInstanceDynamic* Fabric::Finish(const FString& Type) const
{
    return Materials.FindRef(Type);
}
USceneComponent* Fabric::Pivot(USceneComponent* Parent, const T& Rel)
{
    auto* Node = NewObject<USceneComponent>(Host);
    Node->SetMobility(EComponentMobility::Movable);
    if (Parent)
        Node->SetupAttachment(Parent);
    else
        Host->SetRootComponent(Node);
    Node->SetRelativeTransform(Rel);
    Node->RegisterComponent();
    return Node;
}
bool Geometry(FMeshDescription& M, const MeshSlice& Slice)
{
    const auto* Data = Slice.Data;
    const int32 Count = Slice.Count, Indices = Slice.Indices;
    const Vertex* Input = reinterpret_cast<const Vertex*>(Data);
    const uint8* Index = Data + Count * sizeof(Vertex);
    FStaticMeshAttributes Attr(M);
    Attr.Register();
    FMeshDescriptionBuilder B;
    B.SetMeshDescription(&M);
    B.SetNumUVLayers(2);
    B.ReserveNewVertices(Count);
    const auto Group = B.AppendPolygonGroup(TEXT("Studio"));
    TArray<FVertexInstanceID> Instances;
    Instances.Reserve(Count);
    for (int I = 0; I < Count; ++I)
    {
        const Vertex& P = Input[I];
        V N = V(P.NX, P.NY, P.NZ).GetSafeNormal(1.e-12, V::UpVector);
        V Axis = FMath::Abs(N.Z) < .92 ? V::UpVector : V::RightVector;
        const FVertexInstanceID Id = B.AppendInstance(B.AppendVertex(V(P.X, P.Y, P.Z)));
        B.SetInstanceTangentSpace(Id, N, V::CrossProduct(Axis, N).GetSafeNormal(), 1.f);
        const FLinearColor C = FLinearColor::FromSRGBColor(FColor(P.Red, P.Green, P.Blue));
        B.SetInstanceColor(Id, FVector4f(C.R, C.G, C.B, 1.f));
        B.SetInstanceUV(Id, FVector2D(P.Grain / 255., P.Metal / 255.), 0);
        B.SetInstanceUV(Id, FVector2D(P.Kind, P.Emission), 1);
        Instances.Add(Id);
    }
    for (int I = 0; I < Indices; I += 3)
    {
        uint32 Ids[3];
        FMemory::Memcpy(Ids, Index + I * sizeof(uint32), sizeof(Ids));
        uint32 A = Ids[0], D = Ids[1], E = Ids[2];
        if (A >= uint32(Count) || D >= uint32(Count) || E >= uint32(Count))
            return false;
        if (A == D || A == E || D == E)
            continue;
        B.AppendTriangle(Instances[A], Instances[D], Instances[E], Group);
    }
    return M.Triangles().Num() > 0;
}

UStaticMesh* Fabric::Create(const MeshSlice& Full, const TCHAR* Surface, const MeshSlice* Far, bool Printable,
                            const MeshSlice* Middle, float TrailScreenSize)
{
    FMeshDescription M;
    if (!Geometry(M, Full))
        return nullptr;
    TArray<const FMeshDescription*> Levels{&M};
    TOptional<FMeshDescription> Medium;
    if (Middle)
    {
        Medium.Emplace();
        if (!Geometry(Medium.GetValue(), *Middle))
            return nullptr;
        Levels.Add(&Medium.GetValue());
    }
    TOptional<FMeshDescription> Reduced;
    if (Far)
    {
        Reduced.Emplace();
        if (!Geometry(Reduced.GetValue(), *Far))
            return nullptr;
        Levels.Add(&Reduced.GetValue());
    }
    UStaticMesh* Mesh = NewObject<UStaticMesh>(Host, NAME_None, RF_Transient);
    FStaticMaterial Mat(Finish(Surface), TEXT("Studio"));
    Mat.UVChannelData = FMeshUVChannelInfo(1.f);
    Mesh->GetStaticMaterials().Add(Mat);
    UStaticMesh::FBuildMeshDescriptionsParams Params;
    Params.bFastBuild = true;
    // Print bays intersect real LOD0 triangles. The landscape and rig never
    // need a second, CPU-readable copy of their render buffers.
    Params.bAllowCpuAccess = Printable;
    Params.bMarkPackageDirty = false;
    Params.bCommitMeshDescription = false;
    if (!Mesh->BuildFromMeshDescriptions(Levels, Params))
        return nullptr;
    if (Middle)
    {
        // A wide orbit can bring ridge trees to within metres of the lens.
        // Let GPU scene culling select a crown per individual instance.
        auto* RenderData = Mesh->GetRenderData();
        if (!RenderData || RenderData->LODResources.Num() != 3)
            return nullptr;
        RenderData->ScreenSize[0].Default = 1.f;
        RenderData->ScreenSize[1].Default = .34f;
        RenderData->ScreenSize[2].Default = .119f;
    }
    else if (TrailScreenSize > 0.f)
    {
        auto* RenderData = Mesh->GetRenderData();
        if (!RenderData || RenderData->LODResources.Num() != 2)
            return nullptr;
        RenderData->ScreenSize[0].Default = 1.f;
        RenderData->ScreenSize[1].Default = TrailScreenSize;
    }
    else if (Far)
    {
        // Every body part switches at the same projected world scale. A
        // 1.8 m standing worker is about 130 pixels tall at the UHD cut.
        // The individual three-dimensional head emblems retain full detail.
        auto* RenderData = Mesh->GetRenderData();
        RenderData->ScreenSize[1].Default = RenderData->Bounds.SphereRadius * (2.f * 130.f / (180.f * 2160.f));
    }
    Mesh->AddToRoot();
    Held.Add(Mesh);
    return Mesh;
}

Library* Fabric::Receive(const FString& Code)
{
    if (Code.Len() != 24)
        return nullptr;
    for (auto Letter : Code)
        if (!FChar::IsHexDigit(Letter))
            return nullptr;
    FString Depot;
    if (!FParse::Value(FCommandLine::Get(), TEXT("CanopyObjects="), Depot) || Depot.IsEmpty())
        return nullptr;
    TGuardValue<FString> SwapRoot(Home, Depot);
    return Load(Code);
}
void Fabric::Release(const FString& Code)
{
    if (Code.Len() != 24)
        return;
    if (auto* Found = Libraries.Find(Code))
    {
        for (auto& P : (*Found)->Parts)
        {
            if (Held.Remove(P.Mesh) && IsValid(P.Mesh))
                P.Mesh->RemoveFromRoot();
        }
        Libraries.Remove(Code);
    }
}
Library* Fabric::Load(const FString& Name)
{
    if (auto* Old = Libraries.Find(Name))
        return Old->Get();
    const double Start = FPlatformTime::Seconds();
    TArray<uint8> Binary;
    const FString File = Home / (Name + TEXT(".cny"));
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
    TUniquePtr<Library> Built = MakeUnique<Library>();
    auto* Set = Built.Get();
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
    int64 Offset = 8 + Size;
    int32 ReducedParts = 0, CookedParts = 0, Cards = 0, Fields = 0;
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
        UStaticMesh* Mesh = nullptr;
        if (Plant)
            Mesh = Create(*Plant, TEXT("Finish"), &Primary, false, nullptr, TrailThreshold(GroupName));
        else if (Crown)
            Mesh = Create(*Crown, TEXT("Finish"), &Primary, false, Middle);
        else
        {
            const bool EstuaryWater = Name == TEXT("redwood") && GroupName == TEXT("Tidal reach");
            if (EstuaryWater)
            {
                Set->Soundings = MakeShared<Estuary::Bed>();
                const auto* Samples = reinterpret_cast<const Vertex*>(Primary.Data);
                for (int I = 0; I < N; ++I)
                    Set->Soundings->Sound(.01 * Samples[I].X, .01 * Samples[I].Y, Samples[I].Emission - 8.f);
            }
            const bool Airframe = Name == TEXT("kestrel") && GroupName.StartsWith(TEXT("CP Airframe - "));
            const auto Asset = Quality.Nanite && !Airframe ? ShellAsset(Name, GroupName, Glass, Primary) : FString();
            if (!Asset.IsEmpty())
            {
                const auto Path = FString::Printf(TEXT("/Game/Build/%s.%s"), *Asset, *Asset);
                Mesh = LoadObject<UStaticMesh>(nullptr, *Path);
                if (Mesh && Mesh->HasValidNaniteData())
                {
                    Mesh->AddToRoot();
                    Held.Add(Mesh);
                    ++CookedParts;
                    const auto& Levels = Mesh->GetRenderData()->LODResources;
                    if (!Levels.IsEmpty())
                    {
                        Cards += Levels[0].CardRepresentationData != nullptr;
                        Fields += Levels[0].DistanceFieldData != nullptr;
                    }
                }
                else
                {
                    Mesh = nullptr;
                    UE_LOG(LogTemp, Warning, TEXT("Canopy reverting to runtime geometry for %s"), *GroupName);
                }
            }
            if (!Mesh)
                Mesh = Create(Primary,
                              Airframe       ? TEXT("Airframe")
                              : EstuaryWater ? TEXT("River")
                              : Glass        ? TEXT("Glazing")
                                             : TEXT("Finish"),
                              Far, Printable);
        }
        if (!Mesh)
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy geometry build error in %s"), *Name);
            return nullptr;
        }
        if (Name == TEXT("redwood") && GroupName == TEXT("Bow spray"))
        {
            Set->Spray = Mesh;
            Offset = End;
            continue;
        }
        if (Name == TEXT("stations") && GroupName.StartsWith(TEXT("Guide_")))
        {
            Set->Neighbors.Add(GroupName.RightChop(6), Mesh);
            Offset = End;
            continue;
        }
        if (Name == TEXT("redwood") && GroupName.StartsWith(TEXT("Neighbor_")))
        {
            Set->Neighbors.Add(GroupName.RightChop(9), Mesh);
            Offset = End;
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
                Set->Parts.Add({Mesh, PlaceAt, Slot, Glass});
                if (Name == TEXT("redwood") && Slot < 0 && !Glass &&
                    (GroupName == TEXT("Way light") || GroupName == TEXT("Path lantern") ||
                     GroupName == TEXT("Forest line interchange")))
                    Set->Luminaires.FindOrAdd(GroupName).Add(PlaceAt);
                if (Set->Blockers && Slot < 0 &&
                    Sight::Region().Intersect(Mesh->GetBoundingBox().TransformBy(PlaceAt)))
                {
                    const auto* Coords = reinterpret_cast<const Vertex*>(Binary.GetData() + Offset);
                    const auto* Faces = Binary.GetData() + Offset + int64(N) * sizeof(Vertex);
                    TArray<FVector3f> Points;
                    Points.Reserve(N);
                    for (int I = 0; I < N; ++I)
                    {
                        const auto& P = Coords[I];
                        Points.Add(FVector3f(PlaceAt.TransformPosition(V(P.X, P.Y, P.Z))));
                    }
                    for (int I = 0; I < K; I += 3)
                    {
                        uint32 F[3];
                        FMemory::Memcpy(F, Faces + I * 4, sizeof(F));
                        // Material ids follow Art/weave.py. Leaves and water are permeable.
                        const uint8 Kind = Coords[F[0]].Kind;
                        if (Exterior && Kind == 6)
                            continue;
                        Set->Blockers->Add(Points[F[0]], Points[F[1]], Points[F[2]], Glass, Kind == 10);
                    }
                }
            }
        }
        Offset = End;
    }
    if (Offset != Binary.Num())
        return nullptr;
    if (CookedParts > 0)
        UE_LOG(LogTemp, Display, TEXT("Canopy %s: %d Nanite meshes, %d card sets, %d distance fields"), *Name,
               CookedParts, Cards, Fields);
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
    Libraries.Add(Name, MoveTemp(Built));
    UE_LOG(LogTemp, Display, TEXT("Canopy model %s: %d pieces, %d anchors, %.3f seconds"), *Name, Set->Parts.Num(),
           Set->Marks.Num(), FPlatformTime::Seconds() - Start);
    return Set;
}

Placement Fabric::Place(Library* Parts, const T& At, bool Mobile, FName Head, UMaterialInterface* Override,
                        bool CaptureOnly)
{
    Placement Set;
    if (!Parts)
        return Set;
    Set.Parent = Pivot(Root, At);
    bool Match =
        Parts->Nodes.ContainsByPredicate([Head](const Joint& L) { return L.Role == TEXT("head") && L.Name == Head; });
    if (!Match)
        Head = TEXT("generic");
    for (const auto& Joint : Parts->Nodes)
    {
        auto* Node = Joint.Parent < 0 ? Set.Parent : Set.Pivots[Joint.Parent];
        if (Joint.Role == TEXT("head") && Joint.Name != Head)
            Node = nullptr;
        Set.Pivots.Add(Node ? Pivot(Node, Joint.Rest) : nullptr);
    }
    TMap<UStaticMesh*, TArray<T>> Duplicates;
    for (const auto& P : Parts->Parts)
    {
        auto* Node = P.Node < 0 ? Set.Parent : Set.Pivots.IsValidIndex(P.Node) ? Set.Pivots[P.Node] : nullptr;
        if (!Node)
            continue;
        Triangles += P.Mesh->GetNumTriangles(0);
        if (P.Node < 0 && !Mobile && !P.Glass && !Override && !CaptureOnly)
        {
            Duplicates.FindOrAdd(P.Mesh).Add(P.Relative);
            continue;
        }
        UStaticMeshComponent* Part = NewObject<UStaticMeshComponent>(Host);
        Configure(Part, Node, P.Mesh, P.Glass, CaptureOnly);
        if (Override)
            Part->SetMaterial(0, Override);
        Part->SetRelativeTransform(P.Relative);
        Part->RegisterComponent();
        Set.Pieces.Add(Part);
        if (P.Node >= 0 || Mobile)
            Set.Articulated.Add(Part);
        ++DrawSets;
    }
    for (auto& Pair : Duplicates)
    {
        if (Pair.Value.Num() > 1)
        {
            auto* Inst = NewObject<UInstancedStaticMeshComponent>(Host);
            Configure(Inst, Set.Parent, Pair.Key, false);
            Inst->AddInstances(Pair.Value, false, false, false);
            Inst->RegisterComponent();
            Set.Pieces.Add(Inst);
        }
        else
        {
            auto* Part = NewObject<UStaticMeshComponent>(Host);
            Configure(Part, Set.Parent, Pair.Key, false);
            Part->SetRelativeTransform(Pair.Value[0]);
            Part->RegisterComponent();
            Set.Pieces.Add(Part);
        }
        ++DrawSets;
    }
    return Set;
}

UInstancedStaticMeshComponent* Fabric::Movers(UStaticMesh* Geometry)
{
    auto* Mesh = NewObject<UInstancedStaticMeshComponent>(Host);
    Configure(Mesh, Root, Geometry, false);
    Mesh->SetHasPerInstancePrevTransforms(true);
    Mesh->RegisterComponent();
    ++DrawSets;
    return Mesh;
}

void Fabric::ClearStage()
{
    // Drop placements, not the evaluated static mesh buffers. A second visit
    // can reuse its geometry without rebuilding a single mesh description.
    TInlineComponentArray<UActorComponent*> Components;
    Host->GetComponents(Components);
    for (auto* Component : Components)
        if (Component != Root && IsValid(Component))
            Component->UnregisterComponent();
    for (int I = Components.Num() - 1; I >= 0; --I)
    {
        auto* Component = Components[I];
        if (Component != Root && IsValid(Component))
            Component->DestroyComponent();
    }
    Pines.Reset();
    Triangles = 0;
    DrawSets = 0;
}
void Fabric::Drop(Placement& Set)
{
    if (!Set.Parent)
        return;
    for (auto* Component : Set.Pieces)
    {
        if (UStaticMesh* Geo = Component->GetStaticMesh())
            Triangles -= Geo->GetNumTriangles(0);
        --DrawSets;
    }
    TArray<USceneComponent*> Children;
    Set.Parent->GetChildrenComponents(true, Children);
    for (int32 I = Children.Num() - 1; I >= 0; --I)
        Children[I]->DestroyComponent();
    Set.Parent->DestroyComponent();
    Set = Placement();
}
void Fabric::Grove(Library* Trees, const TArray<T>& Positions, int32 Horizon)
{
    if (!Trees || !Positions.Num())
        return;
    for (const auto& P : Trees->Parts)
    {
        auto* Inst = NewObject<UInstancedStaticMeshComponent>(Host);
        Configure(Inst, Root, P.Mesh, P.Glass);
        Inst->SetHasPerInstancePrevTransforms(true);
        Inst->SetCullDistances(0, Horizon);
        Inst->SetBoundsScale(1.035f);
        TArray<T> Poses;
        for (auto& Entry : Positions)
            Poses.Add(P.Relative * Entry);
        Inst->AddInstances(Poses, false, false, false);
        Inst->RegisterComponent();
        Stand& Planting = Pines.AddDefaulted_GetRef();
        Planting.Foliage = Inst;
        Planting.Last = Planting.Bind = Poses;
        Planting.Present = Poses;
        Triangles += int64(P.Mesh->GetNumTriangles(0)) * Poses.Num();
        ++DrawSets;
    }
}
} // namespace Canopy
