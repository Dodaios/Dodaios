using UnrealBuildTool;

public class FjordWorksTarget : TargetRules
{
    public FjordWorksTarget(TargetInfo Target) : base(Target)
    {
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.Latest;
        ExtraModuleNames.Add("FjordWorks");
    }
}
