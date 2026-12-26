using UnrealBuildTool;

public class HarborTarget : TargetRules
{
    public HarborTarget(TargetInfo target) : base(target)
    {
        Type = TargetType.Game;
        DefaultBuildSettings = BuildSettingsVersion.V8;
        ExtraModuleNames.Add("Harbor");
    }
}
