namespace AacmSetup;

public static class GamePakRanking
{
    /// <summary>
    /// Prefer an AAClassic pak over a generic ArcheAge pak, and list our own working copy last.
    /// </summary>
    public static IReadOnlyList<string> Rank(IEnumerable<string> paths)
    {
        return paths
            .Where(p => !string.IsNullOrWhiteSpace(p))
            .Select(p => p.Replace('/', '\\'))
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .OrderByDescending(Score)
            .ThenBy(p => p.Length)
            .ToList();
    }

    public static int Score(string path)
    {
        var lower = path.Replace('/', '\\').ToLowerInvariant();
        var score = 0;
        if (lower.Contains("aaclassic") || lower.Contains("aa classic") || lower.Contains("aac35"))
            score += 100;
        else if (lower.Contains("classic"))
            score += 50;
        if (lower.Contains("archeage"))
            score += 10;
        if (lower.Contains("\\paks\\aaclassic\\"))
            score -= 200;
        return score;
    }
}
