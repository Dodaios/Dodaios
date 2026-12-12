using UnrealBuildTool;

public class Harbor : ModuleRules
{
    public Harbor(ReadOnlyTargetRules target) : base(target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] {
            "Core", "CoreUObject", "Engine", "MovieSceneCapture", "ImageWrapper",
            "RenderCore", "RHI", "Slate", "SlateCore", "Json", "Sockets", "Networking"
        });
    }
}

