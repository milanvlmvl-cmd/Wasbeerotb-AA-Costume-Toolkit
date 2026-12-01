// game_pak tool for the costume maker.
//
// Read:
//   paktool <pak> find [text]                 list files whose path contains <text> (alias: list)
//   paktool <pak> extract <text> <outdir>     export those files, keeping their folder layout
//   paktool <pak> extractlist <list> <outdir> export exact pak paths (one per line); reports missing ones
//   paktool <pak> hash <pakpath>              SHA-256 of one file inside the pak
// Write (every write is journaled first, so `restore` gives back the original pak byte for byte):
//   paktool <pak> replace <pakpath> <file>    replace an existing file
//   paktool <pak> add <pakpath> <file>        add a file that does not exist yet
//   paktool <pak> apply <listfile>            add or replace many files; one "<pakpath>\t<file>" per line
// Undo:
//   paktool <pak> status                      show the journal (what restore would undo)
//   paktool <pak> restore                     put the pak back exactly as it was before the first write
// Tests:
//   paktool <pak> new                         create a new, empty pak (refuses to overwrite)
//
// Journal: <pak>.aacm-journal/ holds the original file table + header (the pak's tail) and the original
// bytes of every region a write overwrote inside the original data area. New data is always appended
// after the original data, never written into freed space, so the journal stays small.
// Close the game client and server before writing: they keep the pak open.
using System.Security.Cryptography;
using System.Text.Json;
using AAEmu.Commons.Utils.AAPak;

return Cli.Run(args);

internal sealed class PakToolException(string message) : Exception(message);

internal enum WriteMode { Replace, Add, Either }

internal static class Cli
{
    public static int Run(string[] args)
    {
        if (args.Length < 2)
            return Usage();
        var pakPath = Path.GetFullPath(args[0]);
        try
        {
            switch (args[1])
            {
                case "find":
                case "list":
                    return Find(pakPath, args.Length > 2 ? args[2] : "");
                case "extract" when args.Length >= 4:
                    return Extract(pakPath, args[2], args[3]);
                case "extractlist" when args.Length >= 4:
                    return ExtractList(pakPath, args[2], args[3]);
                case "hash" when args.Length >= 3:
                    return Hash(pakPath, args[2]);
                case "replace" when args.Length >= 4:
                    return PakWriter.Write(pakPath, [(args[2], args[3])], WriteMode.Replace);
                case "add" when args.Length >= 4:
                    return PakWriter.Write(pakPath, [(args[2], args[3])], WriteMode.Add);
                case "apply" when args.Length >= 3:
                    return PakWriter.Write(pakPath, ReadList(args[2]), WriteMode.Either);
                case "status":
                    return Journal.Status(pakPath);
                case "restore":
                    return Journal.Restore(pakPath);
                case "new":
                    return NewPak(pakPath);
                default:
                    return Usage();
            }
        }
        catch (PakToolException e)
        {
            Console.Error.WriteLine("error: " + e.Message);
            return 1;
        }
        catch (IOException e)
        {
            Console.Error.WriteLine("error: " + e.Message + " (close the game client, or the server, and retry)");
            return 1;
        }
    }

    private static int Usage()
    {
        Console.Error.WriteLine(
            "usage: paktool <game_pak> find [text] | extract <text> <outdir> | hash <pakpath>\n" +
            "                          replace <pakpath> <file> | add <pakpath> <file> | apply <listfile>\n" +
            "                          status | restore | new");
        return 2;
    }

    public static AAPak OpenReadOnly(string pakPath)
    {
        if (!File.Exists(pakPath))
            throw new PakToolException("no such pak: " + pakPath);
        var pak = new AAPak(pakPath, openAsReadOnly: true);
        if (!pak.isOpen)
            throw new PakToolException("could not open " + pakPath);
        return pak;
    }

    /// <summary>Pak names use forward slashes, no leading slash.</summary>
    public static string NormalizeName(string name) => name.Replace('\\', '/').TrimStart('/');

    /// <summary>Finds a file by name, ignoring case (CryEngine paths are case-insensitive).</summary>
    public static bool TryGetFile(AAPak pak, string name, out AAPakFileInfo pfi)
    {
        name = NormalizeName(name);
        if (pak.GetFileByName(name, out pfi))
            return true;
        foreach (var f in pak.pakFiles.Values)
        {
            if (string.Equals(f.name, name, StringComparison.OrdinalIgnoreCase))
            {
                pfi = f;
                return true;
            }
        }
        return false;
    }

    public static string Sha256(Stream s)
    {
        using var sha = SHA256.Create();
        return Convert.ToHexString(sha.ComputeHash(s)).ToLowerInvariant();
    }

    private static int Find(string pakPath, string text)
    {
        var pak = OpenReadOnly(pakPath);
        var needle = text.ToLowerInvariant();
        var hits = pak.pakFiles.Values.Where(f => f.name.ToLowerInvariant().Contains(needle)).OrderBy(f => f.name).ToList();
        foreach (var f in hits)
            Console.WriteLine($"{f.size,12}  {f.name}");
        Console.WriteLine($"{hits.Count} file(s)");
        pak.ClosePak();
        return 0;
    }

    private static int Extract(string pakPath, string text, string outDir)
    {
        var pak = OpenReadOnly(pakPath);
        var needle = text.ToLowerInvariant();
        var hits = pak.pakFiles.Values.Where(f => f.name.ToLowerInvariant().Contains(needle)).OrderBy(f => f.name).ToList();
        var outRoot = Path.GetFullPath(outDir);
        foreach (var f in hits)
        {
            var rel = NormalizeName(f.name);
            var dest = Path.GetFullPath(Path.Combine(outRoot, rel));
            if (!dest.StartsWith(outRoot + Path.DirectorySeparatorChar))
            {
                Console.Error.WriteLine("skipped unsafe path " + f.name);
                continue;
            }
            Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
            using var src = pak.ExportFileAsStream(f);
            using var dst = File.Create(dest);
            src.CopyTo(dst);
            Console.WriteLine($"{f.size,12}  {rel}");
        }
        Console.WriteLine($"{hits.Count} file(s) -> {outRoot}");
        pak.ClosePak();
        return 0;
    }

    /// <summary>Exports exact pak paths (one per line). Prints "missing <name>" for each one not in the pak.</summary>
    private static int ExtractList(string pakPath, string listFile, string outDir)
    {
        var pak = OpenReadOnly(pakPath);
        var outRoot = Path.GetFullPath(outDir);
        var byLower = new Dictionary<string, AAPakFileInfo>();
        foreach (var f in pak.pakFiles.Values)
            byLower.TryAdd(NormalizeName(f.name).ToLowerInvariant(), f);
        int found = 0, missing = 0;
        foreach (var raw in File.ReadAllLines(listFile))
        {
            var name = NormalizeName(raw.Trim()).ToLowerInvariant();
            if (name.Length == 0 || name.StartsWith('#'))
                continue;
            if (!byLower.TryGetValue(name, out var pfi))
            {
                Console.WriteLine("missing " + name);
                missing++;
                continue;
            }
            var dest = Path.GetFullPath(Path.Combine(outRoot, name));
            if (!dest.StartsWith(outRoot + Path.DirectorySeparatorChar))
                throw new PakToolException("unsafe path " + name);
            Directory.CreateDirectory(Path.GetDirectoryName(dest)!);
            using (var src = pak.ExportFileAsStream(pfi))
            using (var dst = File.Create(dest))
                src.CopyTo(dst);
            Console.WriteLine($"ok {pfi.size} {name}");
            found++;
        }
        Console.WriteLine($"{found} extracted, {missing} missing -> {outRoot}");
        pak.ClosePak();
        return 0;
    }

    private static int Hash(string pakPath, string name)
    {
        var pak = OpenReadOnly(pakPath);
        if (!TryGetFile(pak, name, out var pfi))
            throw new PakToolException("not in pak: " + name);
        using (var s = pak.ExportFileAsStream(pfi))
            Console.WriteLine($"{Sha256(s)}  {pfi.name}");
        pak.ClosePak();
        return 0;
    }

    private static List<(string, string)> ReadList(string listFile)
    {
        var items = new List<(string, string)>();
        var baseDir = Path.GetDirectoryName(Path.GetFullPath(listFile))!;
        foreach (var raw in File.ReadAllLines(listFile))
        {
            var line = raw.Trim();
            if (line.Length == 0 || line.StartsWith('#'))
                continue;
            var parts = line.Split('\t');
            if (parts.Length != 2)
                throw new PakToolException("bad line in list (need <pakpath><TAB><file>): " + raw);
            items.Add((parts[0], Path.GetFullPath(parts[1], baseDir)));
        }
        if (items.Count == 0)
            throw new PakToolException("list is empty: " + listFile);
        return items;
    }

    private static int NewPak(string pakPath)
    {
        if (File.Exists(pakPath))
            throw new PakToolException("refusing to overwrite " + pakPath);
        var pak = new AAPak(pakPath, openAsReadOnly: false, createAsNewPak: true);
        if (!pak.isOpen)
            throw new PakToolException("could not create " + pakPath);
        pak.ClosePak();
        Console.WriteLine("created " + pakPath);
        return 0;
    }
}

internal static class PakWriter
{
    public static int Write(string pakPath, List<(string Name, string Source)> items, WriteMode mode)
    {
        // Check the inputs before touching anything.
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        for (var i = 0; i < items.Count; i++)
        {
            var name = Cli.NormalizeName(items[i].Name);
            if (name.Length == 0)
                throw new PakToolException("empty pak path");
            if (!seen.Add(name))
                throw new PakToolException("pak path listed twice: " + name);
            if (!File.Exists(items[i].Source))
                throw new PakToolException("no such file: " + items[i].Source);
            items[i] = (name, Path.GetFullPath(items[i].Source));
        }

        // Phase 1 (read-only): check every item, then journal the original tail and every original
        // region we will overwrite. A rejected request leaves no journal behind.
        var ro = Cli.OpenReadOnly(pakPath);
        var inPlace = new List<(long Offset, long Length)>();
        foreach (var (name, source) in items)
        {
            var exists = Cli.TryGetFile(ro, name, out var pfi);
            if (mode == WriteMode.Replace && !exists)
                throw new PakToolException("not in pak (use add): " + name);
            if (mode == WriteMode.Add && exists)
                throw new PakToolException("already in pak (use replace): " + name);
            if (exists && new FileInfo(source).Length <= pfi.size + pfi.paddingSize)
                inPlace.Add((pfi.offset, pfi.size + pfi.paddingSize));
        }
        var fatOffset = ro._header.FirstFileInfoOffset;
        ro.ClosePak();

        var journal = Journal.LoadOrCreate(pakPath);
        if (fatOffset < journal.Data.OrigFatOffset)
            throw new PakToolException("pak file table moved before its original position; refusing to write");
        foreach (var (offset, length) in inPlace)
        {
            if (offset < journal.Data.OrigFatOffset)
                journal.SaveRegion(offset, length);
        }

        // Phase 2: write. In place when it fits, otherwise appended after all existing data.
        var pak = new AAPak(pakPath, openAsReadOnly: false);
        if (!pak.isOpen)
            throw new PakToolException("could not open for writing (is the client or server running?): " + pakPath);
        var written = new List<(string Name, string Source)>();
        try
        {
            foreach (var (name, source) in items)
            {
                using var fs = File.OpenRead(source);
                var now = DateTime.Now;
                bool ok;
                string how;
                if (Cli.TryGetFile(pak, name, out var pfi))
                {
                    if (fs.Length <= pfi.size + pfi.paddingSize)
                    {
                        ok = pak.ReplaceFile(ref pfi, fs, now);
                        how = "replaced in place";
                    }
                    else
                    {
                        var keepName = pfi.name;
                        ok = pak.DeleteFile(pfi) && Append(pak, keepName, fs, now);
                        how = "replaced, appended";
                    }
                    written.Add((pfi.name, source));
                }
                else
                {
                    var newName = name.ToLowerInvariant();
                    ok = Append(pak, newName, fs, now);
                    how = "added";
                    written.Add((newName, source));
                }
                if (!ok)
                    throw new PakToolException("write failed for " + name);
                Console.WriteLine($"{fs.Length,12}  {name}  ({how})");
            }
        }
        finally
        {
            pak.ClosePak(); // saves the file table
        }

        // Verify: every written file reads back identical to its source.
        var check = Cli.OpenReadOnly(pakPath);
        foreach (var (name, source) in written)
        {
            if (!Cli.TryGetFile(check, name, out var pfi))
                throw new PakToolException("verify failed, missing after write: " + name);
            string inPak, onDisk;
            using (var s = check.ExportFileAsStream(pfi))
                inPak = Cli.Sha256(s);
            using (var s = File.OpenRead(source))
                onDisk = Cli.Sha256(s);
            if (inPak != onDisk)
                throw new PakToolException("verify failed, content differs: " + name);
        }
        check.ClosePak();
        Console.WriteLine($"{written.Count} file(s) written and verified; undo with: paktool <pak> restore");
        return 0;
    }

    /// <summary>
    /// Appends after all existing data. AAPak would otherwise reuse freed space ("extraFiles"), which can lie
    /// inside the original data area and would then be overwritten without a journal copy.
    /// </summary>
    private static bool Append(AAPak pak, string name, Stream data, DateTime time)
    {
        var spare = new List<AAPakFileInfo>(pak.extraFiles);
        pak.extraFiles.Clear();
        try
        {
            return pak.AddAsNewFile(name, data, time, time, false, out _);
        }
        finally
        {
            pak.extraFiles.AddRange(spare);
        }
    }
}

internal sealed class JournalData
{
    public int Version { get; set; } = 1;
    public string Created { get; set; } = "";
    public long OrigLength { get; set; }
    public long OrigFatOffset { get; set; }
    public string TailSha256 { get; set; } = "";
    public List<JournalRegion> Regions { get; set; } = [];
}

internal sealed class JournalRegion
{
    public long Offset { get; set; }
    public long Length { get; set; }
    public string File { get; set; } = "";
    public string Sha256 { get; set; } = "";
}

internal sealed class Journal
{
    private static readonly JsonSerializerOptions s_json = new() { WriteIndented = true };

    public string Dir { get; }
    public JournalData Data { get; }

    private Journal(string dir, JournalData data)
    {
        Dir = dir;
        Data = data;
    }

    private static string DirFor(string pakPath) => pakPath + ".aacm-journal";

    public static Journal LoadOrCreate(string pakPath)
    {
        var dir = DirFor(pakPath);
        var jsonPath = Path.Combine(dir, "journal.json");
        if (File.Exists(jsonPath))
            return new Journal(dir, Load(jsonPath));
        if (Directory.Exists(dir))
            throw new PakToolException("incomplete journal folder, inspect or remove it: " + dir);

        var pak = Cli.OpenReadOnly(pakPath);
        var fatOffset = pak._header.FirstFileInfoOffset;
        pak.ClosePak();
        var length = new FileInfo(pakPath).Length;

        Directory.CreateDirectory(dir);
        var tailPath = Path.Combine(dir, "tail.bin");
        string tailSha;
        using (var src = new FileStream(pakPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
        {
            src.Position = fatOffset;
            tailSha = CopyAndHash(src, tailPath, length - fatOffset);
        }
        var journal = new Journal(dir, new JournalData
        {
            Created = DateTime.Now.ToString("s"),
            OrigLength = length,
            OrigFatOffset = fatOffset,
            TailSha256 = tailSha,
        });
        journal.Save();
        Console.WriteLine($"journal created: {dir} (tail {length - fatOffset} bytes)");
        return journal;
    }

    /// <summary>Keeps the original bytes of a region. The first copy wins: it is the pristine one.</summary>
    public void SaveRegion(long offset, long length)
    {
        if (offset + length > Data.OrigFatOffset)
            throw new PakToolException($"region {offset}+{length} runs past the original data area");
        if (Data.Regions.Any(r => r.Offset == offset))
            return;
        var file = $"region-{offset}.bin";
        string sha;
        using (var src = new FileStream(PakPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
        {
            src.Position = offset;
            sha = CopyAndHash(src, Path.Combine(Dir, file), length);
        }
        Data.Regions.Add(new JournalRegion { Offset = offset, Length = length, File = file, Sha256 = sha });
        Save();
    }

    private string PakPath => Dir[..^".aacm-journal".Length];

    public static int Status(string pakPath)
    {
        var jsonPath = Path.Combine(DirFor(pakPath), "journal.json");
        if (!File.Exists(jsonPath))
        {
            Console.WriteLine("no journal: paktool has not written to this pak");
            return 0;
        }
        var d = Load(jsonPath);
        Console.WriteLine($"journal since {d.Created}: original length {d.OrigLength}, file table at {d.OrigFatOffset}, " +
                          $"{d.Regions.Count} saved region(s), current length {new FileInfo(pakPath).Length}");
        return 0;
    }

    public static int Restore(string pakPath)
    {
        var dir = DirFor(pakPath);
        var jsonPath = Path.Combine(dir, "journal.json");
        if (!File.Exists(jsonPath))
            throw new PakToolException("no journal, nothing to restore: " + dir);
        var d = Load(jsonPath);

        // Check every saved piece before writing anything.
        var tailPath = Path.Combine(dir, "tail.bin");
        if (HashFile(tailPath) != d.TailSha256)
            throw new PakToolException("journal tail.bin is damaged; pak left untouched");
        foreach (var r in d.Regions)
        {
            if (HashFile(Path.Combine(dir, r.File)) != r.Sha256)
                throw new PakToolException($"journal {r.File} is damaged; pak left untouched");
        }
        if (new FileInfo(pakPath).Length < d.OrigFatOffset)
            throw new PakToolException("pak is shorter than its original data area; refusing to restore");

        // Same sharing as AAPak's own writes, so it works while the AAEmu server has the pak open for reading.
        using (var pak = new FileStream(pakPath, FileMode.Open, FileAccess.ReadWrite, FileShare.Read))
        {
            foreach (var r in d.Regions)
            {
                pak.Position = r.Offset;
                using var src = File.OpenRead(Path.Combine(dir, r.File));
                src.CopyTo(pak);
            }
            pak.Position = d.OrigFatOffset;
            using (var tail = File.OpenRead(tailPath))
                tail.CopyTo(pak);
            pak.SetLength(d.OrigLength);
            pak.Flush(flushToDisk: true);
        }

        // Verify the tail on disk, then that the pak still opens.
        using (var pak = new FileStream(pakPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
        {
            pak.Position = d.OrigFatOffset;
            using var sha = SHA256.Create();
            var buf = new byte[d.OrigLength - d.OrigFatOffset];
            pak.ReadExactly(buf);
            if (Convert.ToHexString(sha.ComputeHash(buf)).ToLowerInvariant() != d.TailSha256)
                throw new PakToolException("restore verify failed: tail differs; journal kept in " + dir);
        }
        Cli.OpenReadOnly(pakPath).ClosePak();

        Directory.Delete(dir, recursive: true);
        Console.WriteLine($"restored {pakPath} ({d.Regions.Count} region(s), length {d.OrigLength}); journal removed");
        return 0;
    }

    private void Save()
    {
        var jsonPath = Path.Combine(Dir, "journal.json");
        var tmp = jsonPath + ".tmp";
        using (var fs = new FileStream(tmp, FileMode.Create, FileAccess.Write))
        {
            JsonSerializer.Serialize(fs, Data, s_json);
            fs.Flush(flushToDisk: true);
        }
        File.Move(tmp, jsonPath, overwrite: true);
    }

    private static JournalData Load(string jsonPath) =>
        JsonSerializer.Deserialize<JournalData>(File.ReadAllText(jsonPath))
        ?? throw new PakToolException("unreadable journal: " + jsonPath);

    private static string CopyAndHash(Stream src, string destPath, long length)
    {
        using var sha = SHA256.Create();
        using var dst = new FileStream(destPath, FileMode.CreateNew, FileAccess.Write);
        var buf = new byte[1 << 20];
        var left = length;
        while (left > 0)
        {
            var n = src.Read(buf, 0, (int)Math.Min(buf.Length, left));
            if (n <= 0)
                throw new PakToolException("unexpected end of pak while journaling");
            sha.TransformBlock(buf, 0, n, null, 0);
            dst.Write(buf, 0, n);
            left -= n;
        }
        sha.TransformFinalBlock([], 0, 0);
        dst.Flush(flushToDisk: true);
        return Convert.ToHexString(sha.Hash!).ToLowerInvariant();
    }

    private static string HashFile(string path)
    {
        using var s = File.OpenRead(path);
        return Cli.Sha256(s);
    }
}
