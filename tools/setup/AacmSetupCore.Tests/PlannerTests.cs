using System.Text.Json;
using AacmSetup;

namespace AacmSetup.Tests;

public class PlannerTests
{
    private const string Dest = @"C:\Users\Artist\AppData\Local\AA Costume Maker\paks\aaclassic\game_pak";
    private const string Source = @"D:\Games\AAClassic\game_pak";
    private static readonly DateTime Stamp = new(2026, 6, 1, 12, 0, 0, DateTimeKind.Utc);

    [Fact]
    public void Existing_copy_is_not_replaced_by_a_search_suggestion()
    {
        Assert.False(PakCopyPlanner.ShouldSuggestSource(workingCopyExists: true));
        Assert.True(PakCopyPlanner.ShouldSuggestSource(workingCopyExists: false));
    }

    [Fact]
    public void Blank_source_keeps_an_existing_copy()
    {
        var plan = PakCopyPlanner.Decide(Dest, "  ", true, 5_000_000_000, false, false, null, null, null, null, null);
        Assert.Equal(PakCopyAction.Keep, plan.Action);
        Assert.Equal(Dest, plan.Destination);
    }

    [Fact]
    public void Blank_source_without_a_copy_asks_for_the_pak()
    {
        var plan = PakCopyPlanner.Decide(Dest, "", false, 0, false, false, null, null, null, null, null);
        Assert.Equal(PakCopyAction.Error, plan.Action);
        Assert.Contains("game_pak", plan.Message);
    }

    [Fact]
    public void Missing_file_is_an_error()
    {
        var plan = PakCopyPlanner.Decide(Dest, Source, false, 0, false, false, null, null, null, null, null);
        Assert.Equal(PakCopyAction.Error, plan.Action);
    }

    [Fact]
    public void Directory_is_rejected()
    {
        var plan = PakCopyPlanner.Decide(Dest, Source, false, 0, true, false, null, null, null, null, null);
        Assert.Equal(PakCopyAction.Error, plan.Action);
        Assert.Contains("file itself", plan.Message);
    }

    [Fact]
    public void Pointing_at_the_copy_does_not_copy_again()
    {
        var plan = PakCopyPlanner.Decide(Dest, Dest.Replace('\\', '/'), true, 10, true, true, 10, Stamp, 10, Stamp, Dest);
        Assert.Equal(PakCopyAction.Keep, plan.Action);
    }

    [Fact]
    public void Matching_sidecar_skips_the_copy()
    {
        var plan = PakCopyPlanner.Decide(Dest, Source, true, 99, true, true, 99, Stamp, 99, Stamp, Source);
        Assert.Equal(PakCopyAction.Keep, plan.Action);
    }

    [Fact]
    public void Different_timestamp_copies_again()
    {
        var newer = Stamp.AddMinutes(5);
        var plan = PakCopyPlanner.Decide(Dest, Source, true, 99, true, true, 99, newer, 99, Stamp, Source);
        Assert.Equal(PakCopyAction.Copy, plan.Action);
    }

    [Fact]
    public void Force_copies_even_when_the_sidecar_matches()
    {
        var plan = PakCopyPlanner.Decide(Dest, Source, true, 99, true, true, 99, Stamp, 99, Stamp, Source, forceCopy: true);
        Assert.Equal(PakCopyAction.Copy, plan.Action);
    }

    [Fact]
    public void First_install_copies()
    {
        var plan = PakCopyPlanner.Decide(Dest, Source, false, 0, true, true, 99, Stamp, null, null, null);
        Assert.Equal(PakCopyAction.Copy, plan.Action);
        Assert.Contains("left untouched", plan.Message);
    }
}

public class ConfigWriterTests
{
    [Fact]
    public void Config_points_at_the_copy_not_the_live_pak()
    {
        var install = @"C:\Users\Artist\AppData\Local\AA Costume Maker";
        var copy = PakCopyPlanner.DestinationFor(install);
        var live = @"D:\Games\AAClassic\game_pak";
        var json = LocalConfigWriter.ToJson(
            install,
            copy,
            Path.Combine(install, "paktool.exe"),
            @"D:\Games\ArcheAge12\game_pak",
            @"D:\Games\ArcheAge12\game\db\compact.sqlite3");
        using var doc = JsonDocument.Parse(json);
        var aac = doc.RootElement.GetProperty("paks").GetProperty("aac35").GetString();
        Assert.Equal(LocalConfigWriter.Forward(copy), aac);
        Assert.DoesNotContain(LocalConfigWriter.Forward(live), json);
        Assert.EndsWith("/refs", doc.RootElement.GetProperty("refs_dir").GetString());
        Assert.EndsWith("/paktool.exe", doc.RootElement.GetProperty("paktool").GetString());
        Assert.Equal(2, doc.RootElement.GetProperty("paks").EnumerateObject().Count());
        Assert.Single(doc.RootElement.GetProperty("db_paths").EnumerateArray());
    }

    [Fact]
    public void Optional_paths_are_omitted_when_blank()
    {
        var install = @"C:\Tools\AA Costume Maker";
        var json = LocalConfigWriter.ToJson(install, PakCopyPlanner.DestinationFor(install), "paktool.exe", "  ", null);
        using var doc = JsonDocument.Parse(json);
        Assert.False(doc.RootElement.GetProperty("paks").TryGetProperty("1.2", out _));
        Assert.Empty(doc.RootElement.GetProperty("db_paths").EnumerateArray());
    }
}

public class BlenderAndRankingTests
{
    private const string Source = @"D:\Games\AAClassic\game_pak";
    private static readonly DateTime Stamp = new(2026, 6, 1, 12, 0, 0, DateTimeKind.Utc);

    [Theory]
    [InlineData("Blender 4.2.1", true)]
    [InlineData("Blender 5.3.0\nbuild date", true)]
    [InlineData("Blender 3.6.23", false)]
    [InlineData("not blender", false)]
    public void Parses_blender_version(string text, bool supported)
    {
        Assert.Equal(supported, BlenderVersion.IsSupported(text));
    }

    [Fact]
    public void Source_record_roundtrips_through_json()
    {
        var record = new PakSourceRecord(Source, 99, Stamp);
        var json = JsonSerializer.Serialize(record);
        var back = JsonSerializer.Deserialize<PakSourceRecord>(json);
        Assert.Equal(record, back);
    }

    [Fact]
    public void Classic_pak_ranks_ahead_of_a_generic_one_and_our_copy()
    {
        var ranked = GamePakRanking.Rank(new[]
        {
            @"C:\Users\Artist\AppData\Local\AA Costume Maker\paks\aaclassic\game_pak",
            @"D:\Games\ArcheAge\game_pak",
            @"E:\AAClassic\Live\game_pak",
        });
        Assert.Equal(@"E:\AAClassic\Live\game_pak", ranked[0]);
        Assert.Equal(@"D:\Games\ArcheAge\game_pak", ranked[1]);
    }
}
