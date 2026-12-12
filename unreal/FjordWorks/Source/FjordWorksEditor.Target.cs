using UnrealBuildTool;

public class FjordWorksEditorTarget : TargetRules
{
    public FjordWorksEditorTarget(TargetInfo Target) : base(Target)
    {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.Latest;
        ExtraModuleNames.Add("FjordWorks");
    }
}
