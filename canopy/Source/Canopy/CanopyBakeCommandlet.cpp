#include "CanopyBakeCommandlet.h"

#if WITH_EDITOR
#include "SceneMesh.h"
#include "AssetCompilingManager.h"
#include "Dom/JsonObject.h"
#include "Engine/StaticMesh.h"
#include "Engine/Texture2D.h"
#include "Materials/Material.h"
#include "MeshDescription.h"
#include "MeshDescriptionBuilder.h"
#include "Misc/PackageName.h"
#include "StaticMeshAttributes.h"
#include "UObject/SavePackage.h"

namespace
{
template <typename Asset> Asset* NewAsset(const FString& Name)
{
    auto* Package = CreatePackage(*(TEXT("/Game/Build/") + Name));
    Package->MarkAsFullyLoaded();
    return NewObject<Asset>(Package, *Name, RF_Public | RF_Standalone);
}

bool Store(UObject* Asset)
{
    auto* Package = Asset->GetOutermost();
    const auto File =
        FPackageName::LongPackageNameToFilename(Package->GetName(), FPackageName::GetAssetPackageExtension());
    FSavePackageArgs Save;
    Save.TopLevelFlags = RF_Public | RF_Standalone;
    return UPackage::SavePackage(Package, Asset, *File, Save);
}

bool Geometry(FMeshDescription& M, const Canopy::MeshSlice& Slice)
{
    const auto* Data = Slice.Data;
    const int32 Count = Slice.Count, Indices = Slice.Indices;
    const Canopy::Vertex* Input = reinterpret_cast<const Canopy::Vertex*>(Data);
    const uint8* Index = Data + Count * sizeof(Canopy::Vertex);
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
        const Canopy::Vertex& P = Input[I];
        const FVector N = Canopy::VertexNormal(P);
        const FVertexInstanceID Id = B.AppendInstance(B.AppendVertex(FVector(P.X, P.Y, P.Z)));
        B.SetInstanceTangentSpace(Id, N, Canopy::VertexTangent(N), 1.f);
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

bool Tile(const FString& Name, int32 Size)
{
    TArray<uint8> Bytes;
    const auto Source = FPaths::ProjectIntermediateDir() / TEXT("Relief") / (Name + TEXT(".bgra"));
    if (!FFileHelper::LoadFileToArray(Bytes, *Source) || Bytes.Num() != Size * Size * 4)
        return false;
    auto* Texture = NewAsset<UTexture2D>(Name);
    Texture->Source.Init(Size, Size, 1, 1, TSF_BGRA8, Bytes.GetData());
    Texture->SRGB = false;
    Texture->CompressionSettings = TC_Masks;
    Texture->LODGroup = TEXTUREGROUP_World;
    Texture->MipGenSettings = TMGS_SimpleAverage;
    // The UV channels encode material data, so the streamer has no texture
    // density for the local-space projection. Keep both mip chains together.
    Texture->NeverStream = true;
    Texture->PostEditChange();
    return Store(Texture);
}

bool Shell(const FString& Name, UMaterial* Finish)
{
    TArray<uint8> Binary;
    uint32 Size = 0;
    TSharedPtr<FJsonObject> Doc;
    const auto File = FPaths::ProjectSavedDir() / TEXT("Scene") / (Name + TEXT(".cny"));
    if (!Canopy::ReadHeader(File, Binary, Size, Doc))
        return false;
    int64 Offset = Size + 8;
    TSet<FString> Built;
    for (const auto& Value : Doc->GetArrayField(TEXT("groups")))
    {
        const auto Entry = Value->AsObject();
        int32 N = Entry->GetIntegerField(TEXT("vertices")), K = Entry->GetIntegerField(TEXT("indices"));
        const int64 End = Offset + int64(N) * sizeof(Canopy::Vertex) + int64(K) * sizeof(uint32);
        if (N < 3 || K < 3 || K % 3 || End > Binary.Num())
            return false;
        const Canopy::MeshSlice Slice{Binary.GetData() + Offset, N, K};
        const auto Asset =
            Canopy::ShellAsset(Name, Entry->GetStringField(TEXT("name")), Entry->GetBoolField(TEXT("glass")), Slice);
        Offset = End;
        if (Asset.IsEmpty())
            continue;
        if (Built.Contains(Asset))
            return false;
        Built.Add(Asset);
        FMeshDescription M;
        if (!Geometry(M, Slice))
            return false;
        auto* Mesh = NewAsset<UStaticMesh>(Asset);
        Mesh->GetStaticMaterials().Add(FStaticMaterial(Finish, TEXT("Studio"), TEXT("Studio")));
        auto& Settings = Mesh->AddSourceModel().BuildSettings;
        Settings.bGenerateLightmapUVs = false;
        Settings.bRecomputeNormals = false;
        Settings.bRecomputeTangents = false;
        Settings.bUseFullPrecisionUVs = true;
        Settings.MaxLumenMeshCards = 32;
        Mesh->bGenerateMeshDistanceField = true;
        Mesh->SetLightMapCoordinateIndex(0);
        auto& Nanite = Mesh->GetNaniteSettings();
        Nanite.bEnabled = true;
        Nanite.FallbackTarget = ENaniteFallbackTarget::PercentTriangles;
        Nanite.FallbackPercentTriangles = 1.f;
        Nanite.FallbackRelativeError = 0.f;
        // The UV channels hold material identifiers and light output, not coordinates.
        Nanite.bLerpUVs = false;
        Mesh->CreateMeshDescription(0, MoveTemp(M));
        UStaticMesh::FCommitMeshDescriptionParams Commit;
        Commit.bUseHashAsGuid = true;
        Mesh->CommitMeshDescription(0, Commit);
        Mesh->Build(true);
        if (!Store(Mesh))
            return false;
    }
    UE_LOG(LogTemp, Display, TEXT("Canopy prepared %d architectural meshes for %s"), Built.Num(), *Name);
    return !Built.IsEmpty() && Offset == Binary.Num();
}
} // namespace
#endif

int32 UCanopyBakeCommandlet::Main(const FString& Params)
{
#if WITH_EDITOR
    auto* Finish = LoadObject<UMaterial>(nullptr, TEXT("/Game/Surfaces/Finish.Finish"));
    if (!Finish || !Tile(TEXT("Timber"), 4096) || !Tile(TEXT("Mineral"), 2048))
    {
        UE_LOG(LogTemp, Error, TEXT("Canopy could not prepare the surface detail maps"));
        return 1;
    }
    for (const TCHAR* Name : {TEXT("campus"), TEXT("loft"), TEXT("redwood"), TEXT("mesa")})
    {
        if (!Shell(Name, Finish))
        {
            UE_LOG(LogTemp, Error, TEXT("Canopy could not prepare the %s architecture"), Name);
            return 1;
        }
    }
    FAssetCompilingManager::Get().FinishAllCompilation();
    return 0;
#else
    return 1;
#endif
}
