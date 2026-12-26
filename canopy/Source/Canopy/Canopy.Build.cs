using UnrealBuildTool;

public class Canopy : ModuleRules
{
    public Canopy(ReadOnlyTargetRules target) : base(target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        bUseUnity = false;
        PublicDependencyModuleNames.AddRange(new[] {
            "Core", "CoreUObject", "Engine", "InputCore", "ProceduralMeshComponent",
            "RenderCore", "RHI", "Json", "Sockets", "Networking", "MeshDescription",
            "StaticMeshDescription", "MeshConversion", "ImageWrapper", "SlateCore", "Slate"
        });
        PrivateDependencyModuleNames.AddRange(new[] { "WebBrowser", "UMG" });
        AddEngineThirdPartyPrivateStaticDependencies(target, "OpenSSL");
    }
}
