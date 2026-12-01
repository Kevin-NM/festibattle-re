using System;
using System.IO;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEngine;

public static class LanCoopBuild
{
    [InitializeOnLoadMethod]
    private static void ConfigureLanPlayer()
    {
        if (PlayerSettings.insecureHttpOption != InsecureHttpOption.AlwaysAllowed)
            PlayerSettings.insecureHttpOption = InsecureHttpOption.AlwaysAllowed;
        if (PlayerSettings.productName != "LAN Co-op")
            PlayerSettings.productName = "LAN Co-op";
        if (PlayerSettings.companyName != "FestibattleRE")
            PlayerSettings.companyName = "FestibattleRE";
    }

    [MenuItem("Lan Co-op/Build Windows Player")]
    public static void BuildWindows()
    {
        string target = Path.GetFullPath(Path.Combine(Application.dataPath, "..", "Builds", "Windows", "LanCoop.exe"));
        var report = BuildPipeline.BuildPlayer(new[] { "Assets/Arena.unity" }, target,
            BuildTarget.StandaloneWindows64, BuildOptions.None);
        if (report.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"Windows build ended with {report.summary.result}.");
        Debug.Log($"Built LAN Co-op at {target}");
    }
}
