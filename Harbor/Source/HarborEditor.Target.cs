using UnrealBuildTool;

public class HarborEditorTarget : TargetRules
{
    public HarborEditorTarget(TargetInfo target) : base(target)
    {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.V8;
        ExtraModuleNames.Add("Harbor");
    }
}
