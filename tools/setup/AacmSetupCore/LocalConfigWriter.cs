using System.Text.Json;

namespace AacmSetup;

public static class LocalConfigWriter
{
    public static string ToJson(
        string installDir,
        string aacPakCopy,
        string paktoolExe,
        string? pak12,
        string? sqlitePath)
    {
        var paks = new Dictionary<string, string>
        {
            ["aac35"] = Forward(aacPakCopy),
        };
        if (!string.IsNullOrWhiteSpace(pak12))
            paks["1.2"] = Forward(pak12.Trim());

        var dbPaths = string.IsNullOrWhiteSpace(sqlitePath)
            ? Array.Empty<string>()
            : new[] { Forward(sqlitePath.Trim()) };

        var root = new Dictionary<string, object>
        {
            ["paks"] = paks,
            ["refs_dir"] = Forward(Path.Combine(installDir, "refs")),
            ["db_paths"] = dbPaths,
            ["paktool"] = Forward(paktoolExe),
        };
        return JsonSerializer.Serialize(root, new JsonSerializerOptions { WriteIndented = true }) + Environment.NewLine;
    }

    public static string Forward(string path) => path.Replace('\\', '/');
}
