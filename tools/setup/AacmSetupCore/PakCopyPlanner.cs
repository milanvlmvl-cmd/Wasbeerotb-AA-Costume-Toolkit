namespace AacmSetup;

public enum PakCopyAction
{
    Copy,
    Keep,
    Error,
}

public sealed record PakCopyPlan(PakCopyAction Action, string Destination, string Message);

public sealed record PakSourceRecord(string Source, long Length, DateTime LastWriteUtc);

/// <summary>
/// Decides whether setup must copy the AAClassic game_pak into the install folder.
/// The toolkit is only ever pointed at that copy.
/// </summary>
public static class PakCopyPlanner
{
    public const string CopyRelativePath = "paks/aaclassic/game_pak";

    public static string DestinationFor(string installDir) =>
        Path.Combine(installDir, "paks", "aaclassic", "game_pak");

    /// <summary>
    /// A discovered game_pak is only filled in when no working copy is installed.
    /// An existing copy is kept by leaving the source field blank.
    /// </summary>
    public static bool ShouldSuggestSource(bool workingCopyExists) => !workingCopyExists;

    public static string Normalize(string path) =>
        path.Replace('/', '\\').Trim().TrimEnd('\\').ToLowerInvariant();

    public static bool SameWriteTime(DateTime? left, DateTime? right)
    {
        if (left is null || right is null)
            return false;
        var delta = left.Value.ToUniversalTime() - right.Value.ToUniversalTime();
        return Math.Abs(delta.TotalSeconds) < 2;
    }

    public static PakCopyPlan Decide(
        string destination,
        string? source,
        bool destinationExists,
        long destinationLength,
        bool sourceExists,
        bool sourceIsFile,
        long? sourceLength,
        DateTime? sourceWriteUtc,
        long? recordedLength,
        DateTime? recordedWriteUtc,
        string? recordedSource,
        bool forceCopy = false)
    {
        var chosen = (source ?? "").Trim();
        if (chosen.Length == 0)
        {
            if (destinationExists && destinationLength > 0)
            {
                return new PakCopyPlan(
                    PakCopyAction.Keep,
                    destination,
                    "Using the AAClassic game_pak copy already in the install folder.");
            }
            return new PakCopyPlan(
                PakCopyAction.Error,
                destination,
                "Choose your AAClassic game_pak. Setup copies it and reads game assets only from that copy.");
        }

        if (!sourceExists)
        {
            return new PakCopyPlan(PakCopyAction.Error, destination, "That game_pak path does not exist.");
        }
        if (!sourceIsFile)
        {
            return new PakCopyPlan(
                PakCopyAction.Error,
                destination,
                "Choose the game_pak file itself, not the folder that contains it.");
        }
        if (Normalize(chosen) == Normalize(destination))
        {
            return new PakCopyPlan(
                PakCopyAction.Keep,
                destination,
                "That file is already the working copy.");
        }

        var matches =
            destinationExists
            && destinationLength > 0
            && sourceLength is long length
            && destinationLength == length
            && recordedLength == length
            && !string.IsNullOrWhiteSpace(recordedSource)
            && Normalize(recordedSource) == Normalize(chosen)
            && SameWriteTime(recordedWriteUtc, sourceWriteUtc);

        if (matches && !forceCopy)
        {
            return new PakCopyPlan(
                PakCopyAction.Keep,
                destination,
                "The working copy already matches that game_pak. Leaving it in place.");
        }

        return new PakCopyPlan(
            PakCopyAction.Copy,
            destination,
            "Copying the AAClassic game_pak into the install folder. The original game folder is left untouched.");
    }
}
