using System.Diagnostics;
using System.Text.RegularExpressions;
using Microsoft.Win32;

namespace AacmSetup;

internal static class Discovery
{
    public static IEnumerable<string> GamePakSearchRoots()
    {
        var home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        foreach (var name in new[] { "Desktop", "Documents", "Downloads", "Games" })
            yield return Path.Combine(home, name);

        foreach (var drive in DriveInfo.GetDrives())
        {
            if (!drive.IsReady || drive.DriveType != DriveType.Fixed)
                continue;
            var root = drive.RootDirectory.FullName;
            foreach (var name in new[] { "Games", "AAClassic", "ArcheAge", "XLGames" })
                yield return Path.Combine(root, name);
        }
    }

    public static List<string> FindGamePaks(CancellationToken cancel)
    {
        var found = new List<string>();
        foreach (var root in GamePakSearchRoots().Distinct(StringComparer.OrdinalIgnoreCase))
        {
            if (cancel.IsCancellationRequested)
                break;
            if (!Directory.Exists(root))
                continue;
            FindNamed(root, "game_pak", 4, found, cancel);
        }
        return found;
    }

    private static void FindNamed(string dir, string name, int depth, List<string> found, CancellationToken cancel)
    {
        if (depth < 0 || cancel.IsCancellationRequested)
            return;
        try
        {
            found.AddRange(Directory.GetFiles(dir, name));
        }
        catch
        {
            return;
        }
        if (depth == 0)
            return;
        string[] subs;
        try
        {
            subs = Directory.GetDirectories(dir);
        }
        catch
        {
            return;
        }
        foreach (var sub in subs)
        {
            var leaf = Path.GetFileName(sub);
            if (leaf.StartsWith('$') || leaf.Equals("Windows", StringComparison.OrdinalIgnoreCase))
                continue;
            FindNamed(sub, name, depth - 1, found, cancel);
        }
    }

    public static List<(string Exe, string Label)> FindBlenders()
    {
        var exes = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var root in BlenderRoots())
        {
            if (!Directory.Exists(root))
                continue;
            FindNamedExe(root, 3, exes);
        }
        AddFromUninstall(Registry.LocalMachine, @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", exes);
        AddFromUninstall(Registry.LocalMachine, @"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", exes);
        AddFromUninstall(Registry.CurrentUser, @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", exes);
        AddSteamLibraries(exes);

        var list = new List<(string, string)>();
        foreach (var exe in exes.OrderBy(path => path, StringComparer.OrdinalIgnoreCase))
        {
            var versionText = ReadBlenderVersion(exe);
            if (!BlenderVersion.IsSupported(versionText))
                continue;
            var first = versionText.Split('\r', '\n').FirstOrDefault(line => line.Contains("Blender", StringComparison.OrdinalIgnoreCase))
                        ?? versionText.Trim();
            list.Add((exe, $"{first.Trim()} — {exe}"));
        }
        return list;
    }

    private static IEnumerable<string> BlenderRoots()
    {
        var pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        var pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
        var local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        yield return Path.Combine(pf, "Blender Foundation");
        yield return Path.Combine(pf86, "Blender Foundation");
        yield return Path.Combine(local, "Blender Foundation");
        yield return Path.Combine(local, "Programs");
        yield return Path.Combine(pf, "Steam", "steamapps", "common", "Blender");
        yield return Path.Combine(pf86, "Steam", "steamapps", "common", "Blender");
    }

    private static void FindNamedExe(string dir, int depth, HashSet<string> found)
    {
        if (depth < 0 || !Directory.Exists(dir))
            return;
        var direct = Path.Combine(dir, "blender.exe");
        if (File.Exists(direct))
            found.Add(Path.GetFullPath(direct));
        if (depth == 0)
            return;
        IEnumerable<string> subs;
        try
        {
            subs = Directory.EnumerateDirectories(dir);
        }
        catch
        {
            return;
        }
        foreach (var sub in subs)
            FindNamedExe(sub, depth - 1, found);
    }

    private static void AddFromUninstall(RegistryKey hive, string subkey, HashSet<string> exes)
    {
        using var key = hive.OpenSubKey(subkey);
        if (key == null)
            return;
        foreach (var name in key.GetSubKeyNames())
        {
            using var app = key.OpenSubKey(name);
            var display = app?.GetValue("DisplayName") as string ?? "";
            if (!display.Contains("Blender", StringComparison.OrdinalIgnoreCase))
                continue;
            var location = app?.GetValue("InstallLocation") as string;
            if (string.IsNullOrWhiteSpace(location))
                continue;
            var exe = Path.Combine(location.Trim().Trim('"'), "blender.exe");
            if (File.Exists(exe))
                exes.Add(Path.GetFullPath(exe));
        }
    }

    private static void AddSteamLibraries(HashSet<string> exes)
    {
        var pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
        var pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
        foreach (var vdf in new[]
        {
            Path.Combine(pf86, "Steam", "steamapps", "libraryfolders.vdf"),
            Path.Combine(pf, "Steam", "steamapps", "libraryfolders.vdf"),
        })
        {
            if (!File.Exists(vdf))
                continue;
            string text;
            try
            {
                text = File.ReadAllText(vdf);
            }
            catch
            {
                continue;
            }
            foreach (Match match in Regex.Matches(text, "\"path\"\\s+\"([^\"]+)\""))
            {
                var lib = match.Groups[1].Value.Replace("\\\\", "\\");
                var exe = Path.Combine(lib, "steamapps", "common", "Blender", "blender.exe");
                if (File.Exists(exe))
                    exes.Add(Path.GetFullPath(exe));
            }
        }
    }

    public static string ReadBlenderVersion(string exe)
    {
        try
        {
            using var process = new Process();
            process.StartInfo = new ProcessStartInfo
            {
                FileName = exe,
                Arguments = "--version",
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
            };
            if (!process.Start())
                return "";
            if (!process.WaitForExit(20_000))
            {
                try { process.Kill(entireProcessTree: true); } catch { /* already gone */ }
                return "";
            }
            var output = process.StandardOutput.ReadToEnd() + "\n" + process.StandardError.ReadToEnd();
            return output;
        }
        catch
        {
            return "";
        }
    }
}
