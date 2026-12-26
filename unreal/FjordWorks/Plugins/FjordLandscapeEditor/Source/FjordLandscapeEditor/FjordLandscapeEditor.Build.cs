using UnrealBuildTool;

public class FjordLandscapeEditor : ModuleRules
{
    public FjordLandscapeEditor(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine" });
        PrivateDependencyModuleNames.AddRange(new[] { "Landscape", "UnrealEd" });
    }
}
