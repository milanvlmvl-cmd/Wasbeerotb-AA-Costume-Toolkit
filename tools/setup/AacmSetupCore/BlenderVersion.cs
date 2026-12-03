using System.Text.RegularExpressions;

namespace AacmSetup;

public static class BlenderVersion
{
    private static readonly Regex VersionPattern = new(
        @"Blender\s+(\d+)\.(\d+)(?:\.(\d+))?",
        RegexOptions.IgnoreCase | RegexOptions.CultureInvariant);

    public static readonly Version Minimum = new(4, 0, 0);

    public static bool TryParse(string text, out Version version)
    {
        var match = VersionPattern.Match(text ?? "");
        if (!match.Success)
        {
            version = new Version(0, 0, 0);
            return false;
        }
        var patch = match.Groups[3].Success ? int.Parse(match.Groups[3].Value) : 0;
        version = new Version(int.Parse(match.Groups[1].Value), int.Parse(match.Groups[2].Value), patch);
        return true;
    }

    public static bool IsSupported(string text) =>
        TryParse(text, out var version) && version >= Minimum;
}
