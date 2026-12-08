using System.Diagnostics;
using System.IO.Compression;
using System.Text.Json;

namespace AacmSetup;

internal static class InstallOps
{
    public static void ExtractPayload(Stream zipStream, string installDir)
    {
        using var archive = new ZipArchive(zipStream, ZipArchiveMode.Read, leaveOpen: true);
        var root = Path.GetFullPath(installDir);
        foreach (var entry in archive.Entries)
        {
            var name = entry.FullName.Replace('\\', '/');
            if (string.IsNullOrEmpty(name) || name.EndsWith('/'))
                continue;
            if (name.StartsWith('/') || name.Split('/').Contains(".."))
                throw new InvalidDataException($"Refusing to extract {entry.FullName}");
            var target = Path.GetFullPath(Path.Combine(root, name.Replace('/', Path.DirectorySeparatorChar)));
            if (!target.StartsWith(root, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException($"Refusing to extract {entry.FullName}");
            Directory.CreateDirectory(Path.GetDirectoryName(target)!);
            if (File.Exists(target))
                File.SetAttributes(target, FileAttributes.Normal);
            entry.ExtractToFile(target, overwrite: true);
        }
    }

    public static async Task CopyPakAsync(string source, string destination, IProgress<double> progress, CancellationToken cancel)
    {
        const int bufferSize = 8 * 1024 * 1024;
        Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
        var partial = destination + ".partial";
        if (File.Exists(partial))
            File.SetAttributes(partial, FileAttributes.Normal);
        await using (var input = new FileStream(source, FileMode.Open, FileAccess.Read, FileShare.Read, bufferSize, FileOptions.SequentialScan))
        await using (var output = new FileStream(partial, FileMode.Create, FileAccess.Write, FileShare.None, bufferSize))
        {
            var buffer = new byte[bufferSize];
            var total = input.Length;
            long done = 0;
            int read;
            while ((read = await input.ReadAsync(buffer, cancel)) > 0)
            {
                await output.WriteAsync(buffer.AsMemory(0, read), cancel);
                done += read;
                if (total > 0)
                    progress.Report(done / (double)total);
            }
        }
        if (File.Exists(destination))
        {
            File.SetAttributes(destination, FileAttributes.Normal);
            File.Delete(destination);
        }
        File.Move(partial, destination);
        File.SetAttributes(destination, FileAttributes.ReadOnly);
    }

    public static PakSourceRecord? ReadSourceRecord(string destination)
    {
        var path = destination + ".aacm-source.json";
        if (!File.Exists(path))
            return null;
        try
        {
            var record = JsonSerializer.Deserialize<PakSourceRecord>(File.ReadAllText(path), JsonOptions);
            return record;
        }
        catch
        {
            return null;
        }
    }

    public static void WriteSourceRecord(string destination, string source)
    {
        var info = new FileInfo(source);
        var record = new PakSourceRecord(Path.GetFullPath(source), info.Length, info.LastWriteTimeUtc);
        File.WriteAllText(destination + ".aacm-source.json", JsonSerializer.Serialize(record, JsonOptions));
    }

    public static async Task<(int Code, string Output)> RunAsync(
        string file,
        IReadOnlyList<string> args,
        string workingDirectory,
        IReadOnlyDictionary<string, string> env,
        Action<string> log,
        CancellationToken cancel)
    {
        var start = new ProcessStartInfo
        {
            FileName = file,
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
            WorkingDirectory = workingDirectory,
        };
        foreach (var arg in args)
            start.ArgumentList.Add(arg);
        foreach (var pair in env)
            start.Environment[pair.Key] = pair.Value;

        using var process = new Process { StartInfo = start };
        if (!process.Start())
            throw new InvalidOperationException($"Could not start {file}");

        var lines = new List<string>();
        var stdout = PumpAsync(process.StandardOutput, lines, log, cancel);
        var stderr = PumpAsync(process.StandardError, lines, log, cancel);
        try
        {
            await process.WaitForExitAsync(cancel);
            await Task.WhenAll(stdout, stderr);
        }
        catch (OperationCanceledException)
        {
            try { process.Kill(entireProcessTree: true); } catch { /* already exited */ }
            throw;
        }
        return (process.ExitCode, string.Join(Environment.NewLine, lines));
    }

    private static async Task PumpAsync(StreamReader reader, List<string> lines, Action<string> log, CancellationToken cancel)
    {
        while (true)
        {
            var line = await reader.ReadLineAsync(cancel);
            if (line == null)
                return;
            lock (lines)
                lines.Add(line);
            log(line);
        }
    }

    public static void CreateShortcut(string shortcutPath, string targetPath, string workingDirectory)
    {
        var shellType = Type.GetTypeFromProgID("WScript.Shell");
        if (shellType == null)
            return;
        dynamic shell = Activator.CreateInstance(shellType)!;
        var link = shell.CreateShortcut(shortcutPath);
        link.TargetPath = targetPath;
        link.WorkingDirectory = workingDirectory;
        link.Description = "AA Costume Maker Setup";
        link.Save();
    }

    private static readonly JsonSerializerOptions JsonOptions = new() { WriteIndented = true };
}
