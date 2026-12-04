namespace AacmSetup;

internal sealed class SetupForm : Form
{
    private readonly TextBox _installDir = new() { Anchor = AnchorStyles.Left | AnchorStyles.Right };
    private readonly TextBox _pakSource = new() { Anchor = AnchorStyles.Left | AnchorStyles.Right };
    private readonly TextBox _pak12 = new() { Anchor = AnchorStyles.Left | AnchorStyles.Right };
    private readonly TextBox _sqlite = new() { Anchor = AnchorStyles.Left | AnchorStyles.Right };
    private readonly CheckBox _forceCopy = new()
    {
        Text = "Copy again even if the working copy already matches",
        AutoSize = true,
    };
    private readonly CheckedListBox _blenders = new() { CheckOnClick = true, IntegralHeight = false };
    private readonly ProgressBar _progress = new() { Minimum = 0, Maximum = 1000, Dock = DockStyle.Fill };
    private readonly TextBox _log = new()
    {
        Multiline = true,
        ReadOnly = true,
        ScrollBars = ScrollBars.Vertical,
        Dock = DockStyle.Fill,
        Font = new Font(FontFamily.GenericMonospace, 8.5f),
    };
    private readonly Button _install = new() { Text = "Install", AutoSize = true };
    private readonly Label _status = new() { AutoSize = true, Text = "Looking for an existing game_pak copy and for Blender…" };
    private CancellationTokenSource? _run;
    private readonly List<(string Exe, string Label)> _blenderHits = new();

    public SetupForm()
    {
        Text = "AA Costume Maker Setup";
        StartPosition = FormStartPosition.CenterScreen;
        MinimumSize = new Size(760, 640);
        Size = new Size(820, 700);
        Font = new Font("Segoe UI", 9f);

        var defaultDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "AA Costume Maker");
        _installDir.Text = defaultDir;

        var intro = new Label
        {
            AutoSize = false,
            Dock = DockStyle.Top,
            Height = 72,
            Padding = new Padding(12, 12, 12, 0),
            Text = "Installs AA Costume Maker for your Windows user. It copies your AAClassic game_pak " +
                   "(the game folder itself is not modified), extracts the costume reference files from that copy, " +
                   "and enables the Blender add-on. Close Blender before you install.",
        };

        var table = new TableLayoutPanel
        {
            Dock = DockStyle.Fill,
            ColumnCount = 3,
            Padding = new Padding(12, 0, 12, 8),
        };
        table.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 168));
        table.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
        table.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 92));

        AddRow(table, "Install folder", _installDir, BrowseButton(_installDir, folder: true));
        AddRow(table, "AAClassic game_pak", _pakSource, BrowseButton(_pakSource, folder: false));
        table.Controls.Add(_forceCopy, 1, table.RowCount);
        table.SetColumnSpan(_forceCopy, 2);
        table.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        table.RowCount++;
        AddRow(table, "1.2 game_pak (optional)", _pak12, BrowseButton(_pak12, folder: false));
        AddRow(table, "1.2 database (optional)", _sqlite, BrowseButton(_sqlite, folder: false, filter: "SQLite (compact.sqlite3)|compact.sqlite3;*.sqlite3|All files|*.*"));

        var blenderLabel = new Label { Text = "Blender 4.0 or newer", AutoSize = true, Anchor = AnchorStyles.Left, Padding = new Padding(0, 8, 0, 0) };
        table.Controls.Add(blenderLabel, 0, table.RowCount);
        var blenderButtons = new FlowLayoutPanel { FlowDirection = FlowDirection.LeftToRight, AutoSize = true, WrapContents = false, Dock = DockStyle.Fill };
        var addBlender = new Button { Text = "Add blender.exe…", AutoSize = true };
        addBlender.Click += (_, _) => AddBlenderExe();
        blenderButtons.Controls.Add(addBlender);
        table.Controls.Add(blenderButtons, 1, table.RowCount);
        table.SetColumnSpan(blenderButtons, 2);
        table.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        table.RowCount++;

        table.Controls.Add(_blenders, 0, table.RowCount);
        table.SetColumnSpan(_blenders, 3);
        table.RowStyles.Add(new RowStyle(SizeType.Absolute, 88));
        table.RowCount++;

        table.Controls.Add(_status, 0, table.RowCount);
        table.SetColumnSpan(_status, 3);
        table.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        table.RowCount++;

        table.Controls.Add(_progress, 0, table.RowCount);
        table.SetColumnSpan(_progress, 3);
        table.RowStyles.Add(new RowStyle(SizeType.Absolute, 22));
        table.RowCount++;

        table.Controls.Add(_log, 0, table.RowCount);
        table.SetColumnSpan(_log, 3);
        table.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
        table.RowCount++;

        var buttons = new FlowLayoutPanel
        {
            Dock = DockStyle.Bottom,
            FlowDirection = FlowDirection.RightToLeft,
            Padding = new Padding(12, 0, 12, 12),
            AutoSize = true,
        };
        var close = new Button { Text = "Close", AutoSize = true };
        close.Click += (_, _) => Close();
        _install.Click += async (_, _) => await InstallAsync();
        buttons.Controls.Add(close);
        buttons.Controls.Add(_install);

        Controls.Add(table);
        Controls.Add(buttons);
        Controls.Add(intro);

        Shown += async (_, _) => await ScanAsync();
        FormClosing += (_, _) => _run?.Cancel();
    }

    private static void AddRow(TableLayoutPanel table, string label, Control field, Control browse)
    {
        var row = table.RowCount;
        table.RowStyles.Add(new RowStyle(SizeType.AutoSize));
        table.Controls.Add(new Label { Text = label, AutoSize = true, Anchor = AnchorStyles.Left, Padding = new Padding(0, 6, 0, 0) }, 0, row);
        field.Margin = new Padding(0, 4, 8, 0);
        field.Dock = DockStyle.Fill;
        table.Controls.Add(field, 1, row);
        browse.Margin = new Padding(0, 4, 0, 0);
        table.Controls.Add(browse, 2, row);
        table.RowCount = row + 1;
    }

    private Button BrowseButton(TextBox target, bool folder, string? filter = null)
    {
        var button = new Button { Text = "Browse…", AutoSize = true, Anchor = AnchorStyles.Left };
        button.Click += (_, _) =>
        {
            if (folder)
            {
                using var dialog = new FolderBrowserDialog { SelectedPath = ExistingParent(target.Text) };
                if (dialog.ShowDialog(this) == DialogResult.OK)
                    target.Text = dialog.SelectedPath;
                return;
            }
            using var file = new OpenFileDialog
            {
                Filter = filter ?? "game_pak|game_pak|All files|*.*",
                CheckFileExists = true,
                InitialDirectory = ExistingParent(target.Text),
            };
            if (file.ShowDialog(this) == DialogResult.OK)
                target.Text = file.FileName;
        };
        return button;
    }

    private static string ExistingParent(string path)
    {
        try
        {
            if (Directory.Exists(path))
                return path;
            var parent = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(parent) && Directory.Exists(parent))
                return parent;
        }
        catch
        {
            /* unusable path */
        }
        return Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
    }

    private async Task ScanAsync()
    {
        try
        {
            var installDir = _installDir.Text.Trim();
            var dest = PakCopyPlanner.DestinationFor(installDir);
            var workingCopyExists = File.Exists(dest) && new FileInfo(dest).Length > 0;
            if (workingCopyExists)
            {
                var length = new FileInfo(dest).Length;
                Log($"Working copy already present ({FormatBytes(length)}): {dest}");
                _status.Text = "A working copy is already installed. Leave the game_pak blank to keep it, or choose a file to replace it.";
            }

            using var scan = new CancellationTokenSource();
            var found = await Task.Run(() => Discovery.FindGamePaks(scan.Token));
            var ranked = GamePakRanking.Rank(found);
            var suggestion = ranked.FirstOrDefault(path => GamePakRanking.Score(path) >= 50 && !IsWorkingCopy(path, dest));
            if (PakCopyPlanner.ShouldSuggestSource(workingCopyExists)
                && !string.IsNullOrEmpty(suggestion)
                && string.IsNullOrWhiteSpace(_pakSource.Text))
            {
                _pakSource.Text = suggestion;
                Log($"Found an AAClassic game_pak: {suggestion}");
            }
            else if (!workingCopyExists && ranked.Count > 0)
            {
                Log($"Found {ranked.Count} file(s) named game_pak. Choose the AAClassic one if the field above is empty.");
            }

            var blenders = await Task.Run(Discovery.FindBlenders);
            SetBlenders(blenders);
            if (blenders.Count == 0)
                Log("No Blender 4.0 or newer was found. Use Add blender.exe if it is installed somewhere else.");
            else
                Log($"Found {blenders.Count} Blender install(s). Each checked version will get the add-on.");
        }
        catch (Exception ex)
        {
            Log("Search failed: " + ex.Message);
        }
    }

    private static bool IsWorkingCopy(string path, string destination) =>
        PakCopyPlanner.Normalize(path) == PakCopyPlanner.Normalize(destination);

    private static bool BlenderIsRunning()
    {
        var running = System.Diagnostics.Process.GetProcessesByName("blender");
        try
        {
            return running.Length > 0;
        }
        finally
        {
            foreach (var process in running)
                process.Dispose();
        }
    }

    private void SetBlenders(List<(string Exe, string Label)> found)
    {
        _blenderHits.Clear();
        _blenderHits.AddRange(found);
        _blenders.Items.Clear();
        foreach (var hit in found)
        {
            _blenders.Items.Add(hit.Label, true);
        }
    }

    private void AddBlenderExe()
    {
        using var dialog = new OpenFileDialog
        {
            Filter = "blender.exe|blender.exe|Programs|*.exe",
            CheckFileExists = true,
        };
        if (dialog.ShowDialog(this) != DialogResult.OK)
            return;
        var version = Discovery.ReadBlenderVersion(dialog.FileName);
        if (!BlenderVersion.IsSupported(version))
        {
            MessageBox.Show(this, "That program is not Blender 4.0 or newer.", Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }
        if (_blenderHits.Any(hit => string.Equals(hit.Exe, dialog.FileName, StringComparison.OrdinalIgnoreCase)))
            return;
        var first = version.Split('\r', '\n').FirstOrDefault(line => line.Contains("Blender", StringComparison.OrdinalIgnoreCase)) ?? "Blender";
        _blenderHits.Add((dialog.FileName, $"{first.Trim()} — {dialog.FileName}"));
        _blenders.Items.Add(_blenderHits[^1].Label, true);
    }

    private async Task InstallAsync()
    {
        if (_run != null)
            return;
        var installDir = _installDir.Text.Trim();
        if (installDir.Length == 0)
        {
            MessageBox.Show(this, "Choose an install folder.", Text, MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }

        while (BlenderIsRunning())
        {
            var answer = MessageBox.Show(
                this,
                "Blender is still running. Its preferences can overwrite the add-on setup when it exits. Close Blender, then click Retry. Click Cancel to stop.",
                Text,
                MessageBoxButtons.RetryCancel,
                MessageBoxIcon.Warning);
            if (answer != DialogResult.Retry)
                return;
        }

        _install.Enabled = false;
        _run = new CancellationTokenSource();
        var cancel = _run.Token;
        try
        {
            await Task.Run(() => RunInstall(installDir, cancel), cancel);
        }
        catch (OperationCanceledException)
        {
            Log("Install cancelled.");
            _status.Text = "Cancelled.";
        }
        catch (Exception ex)
        {
            Log(ex.Message);
            _status.Text = "Install did not finish.";
            MessageBox.Show(this, ex.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            _run.Dispose();
            _run = null;
            _install.Enabled = true;
            _progress.Style = ProgressBarStyle.Continuous;
            _progress.Value = 0;
        }
    }

    private void RunInstall(string installDir, CancellationToken cancel)
    {
        using var payload = Payload.Open();
        if (payload == null)
            throw new InvalidOperationException("This setup program does not contain the AA Costume Maker files. Download the release again.");

        Directory.CreateDirectory(installDir);
        var logFile = Path.Combine(installDir, "setup.log");
        void LogFile(string line)
        {
            Log(line);
            try { File.AppendAllText(logFile, $"[{DateTime.Now:HH:mm:ss}] {line}{Environment.NewLine}"); } catch { /* visible log is enough */ }
        }

        SetStatus("Copying the program files…");
        LogFile("Extracting program files into " + installDir);
        InstallOps.ExtractPayload(payload, installDir);

        var aacm = Path.Combine(installDir, "aacm.exe");
        var paktool = Path.Combine(installDir, "paktool.exe");
        var addonZip = Path.Combine(installDir, "aa_costume_maker.zip");
        var script = Path.Combine(installDir, "setup_blender_addon.py");
        foreach (var required in new[] { aacm, paktool, addonZip, script })
        {
            if (!File.Exists(required))
                throw new FileNotFoundException("The setup payload is missing " + Path.GetFileName(required), required);
        }

        var destination = PakCopyPlanner.DestinationFor(installDir);
        var sourceText = "";
        var force = false;
        Invoke(() =>
        {
            sourceText = _pakSource.Text.Trim();
            force = _forceCopy.Checked;
        });

        var destExists = File.Exists(destination);
        long destLength = destExists ? new FileInfo(destination).Length : 0;
        var recorded = InstallOps.ReadSourceRecord(destination);
        var sourceExists = File.Exists(sourceText);
        var sourceIsFile = sourceExists && File.Exists(sourceText) && !Directory.Exists(sourceText);
        // A path can be a file. Directory.Exists is false for files. If the user picked a folder, Directory.Exists is true and File.Exists is false.
        if (sourceText.Length > 0 && Directory.Exists(sourceText))
        {
            sourceExists = true;
            sourceIsFile = false;
        }
        long? sourceLength = null;
        DateTime? sourceWrite = null;
        if (sourceIsFile)
        {
            var info = new FileInfo(sourceText);
            sourceLength = info.Length;
            sourceWrite = info.LastWriteTimeUtc;
            if (info.Length < 50L * 1024 * 1024)
            {
                var proceed = false;
                Invoke(() =>
                {
                    proceed = MessageBox.Show(
                        this,
                        $"That file is only {FormatBytes(info.Length)}. An AAClassic game_pak is usually several GB. Copy it anyway?",
                        Text,
                        MessageBoxButtons.YesNo,
                        MessageBoxIcon.Warning) == DialogResult.Yes;
                });
                if (!proceed)
                    throw new InvalidOperationException("Choose the full AAClassic game_pak.");
            }
        }

        var plan = PakCopyPlanner.Decide(
            destination,
            sourceText,
            destExists,
            destLength,
            sourceExists || sourceIsFile,
            sourceIsFile,
            sourceLength,
            sourceWrite,
            recorded?.Length,
            recorded?.LastWriteUtc,
            recorded?.Source,
            force);
        LogFile(plan.Message);
        if (plan.Action == PakCopyAction.Error)
            throw new InvalidOperationException(plan.Message);

        if (plan.Action == PakCopyAction.Copy)
        {
            var incoming = new FileInfo(sourceText);
            var root = Path.GetPathRoot(Path.GetFullPath(destination));
            if (!string.IsNullOrEmpty(root))
            {
                var free = new DriveInfo(root).AvailableFreeSpace;
                if (free < incoming.Length + 512L * 1024 * 1024)
                    throw new IOException($"Not enough free space on {root} to copy the game_pak ({FormatBytes(incoming.Length)}).");
            }
            SetStatus("Copying the AAClassic game_pak…");
            LogFile($"Copying {sourceText}");
            LogFile($"     to {destination}");
            var progress = new Progress<double>(fraction =>
            {
                var percent = (int)Math.Clamp(fraction * 1000, 0, 1000);
                BeginInvoke(() =>
                {
                    _progress.Value = percent;
                    _status.Text = $"Copying the AAClassic game_pak… {fraction:P0}";
                });
            });
            InstallOps.CopyPakAsync(sourceText, destination, progress, cancel).GetAwaiter().GetResult();
            InstallOps.WriteSourceRecord(destination, sourceText);
            LogFile("Copy finished. The working copy is marked read-only.");
        }

        string? pak12 = null;
        string? sqlite = null;
        Invoke(() =>
        {
            pak12 = _pak12.Text.Trim();
            sqlite = _sqlite.Text.Trim();
        });
        if (!string.IsNullOrEmpty(pak12) && !File.Exists(pak12))
            throw new FileNotFoundException("The 1.2 game_pak path does not exist.", pak12);
        if (!string.IsNullOrEmpty(sqlite) && !File.Exists(sqlite))
            throw new FileNotFoundException("The 1.2 database path does not exist.", sqlite);

        var configPath = Path.Combine(installDir, "aacm.local.json");
        var json = LocalConfigWriter.ToJson(installDir, destination, paktool, string.IsNullOrEmpty(pak12) ? null : pak12, string.IsNullOrEmpty(sqlite) ? null : sqlite);
        File.WriteAllText(configPath, json);
        LogFile("Wrote " + configPath);
        LogFile("Assets will be read from the copy: " + destination);

        var refs = Path.Combine(installDir, "refs");
        var env = new Dictionary<string, string>
        {
            ["AACM_CONFIG"] = configPath,
            ["AACM_PAKTOOL"] = paktool,
        };

        SetStatus("Extracting game assets from the copy…");
        BeginInvoke(() => _progress.Style = ProgressBarStyle.Marquee);
        LogFile("Running refs build --target aac35");
        var refsRun = InstallOps.RunAsync(
            aacm,
            new[] { "refs", "build", "--target", "aac35", "--pak", destination, "--refs", refs },
            installDir,
            env,
            LogFile,
            cancel).GetAwaiter().GetResult();
        if (refsRun.Code != 0)
            throw new InvalidOperationException("Could not extract the reference assets from the game_pak copy. See the log above.");

        SetStatus("Cataloging AAClassic costumes…");
        LogFile("Running donors list --refresh");
        var donors = InstallOps.RunAsync(
            aacm,
            new[] { "donors", "list", "--target", "aac35", "--refs", refs, "--refresh" },
            installDir,
            env,
            LogFile,
            cancel).GetAwaiter().GetResult();
        if (donors.Code != 0)
            throw new InvalidOperationException("The reference files were extracted, but the costume catalog could not be built. See the log above.");

        var selected = new List<string>();
        Invoke(() =>
        {
            for (var i = 0; i < _blenders.Items.Count; i++)
            {
                if (_blenders.GetItemChecked(i))
                    selected.Add(_blenderHits[i].Exe);
            }
        });
        if (selected.Count == 0)
        {
            var skip = false;
            Invoke(() =>
            {
                skip = MessageBox.Show(
                    this,
                    "No Blender version is selected, so the add-on will not be installed. Continue anyway?",
                    Text,
                    MessageBoxButtons.YesNo,
                    MessageBoxIcon.Warning) == DialogResult.Yes;
            });
            if (!skip)
                throw new InvalidOperationException("Select a Blender 4.0 or newer install, or add blender.exe.");
            LogFile("Skipped the Blender add-on.");
        }

        foreach (var exe in selected)
        {
            cancel.ThrowIfCancellationRequested();
            SetStatus("Installing the Blender add-on…");
            LogFile("Setting up the add-on in " + exe);
            var result = InstallOps.RunAsync(
                exe,
                new[] { "--background", "--python", script, "--", addonZip, aacm, refs },
                installDir,
                env,
                LogFile,
                cancel).GetAwaiter().GetResult();
            if (result.Code != 0 || !result.Output.Contains("AACM_ADDON_OK", StringComparison.Ordinal))
                throw new InvalidOperationException("Blender did not enable the add-on. Close Blender and run setup again. Details are in the log.");
            LogFile("Add-on enabled.");
        }

        var self = Environment.ProcessPath;
        if (!string.IsNullOrEmpty(self) && File.Exists(self))
        {
            var setupCopy = Path.Combine(installDir, "AACostumeMaker-Setup.exe");
            if (!string.Equals(Path.GetFullPath(self), Path.GetFullPath(setupCopy), StringComparison.OrdinalIgnoreCase))
            {
                File.Copy(self, setupCopy, overwrite: true);
                var startMenu = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.StartMenu),
                    "Programs",
                    "AA Costume Maker Setup.lnk");
                try
                {
                    InstallOps.CreateShortcut(startMenu, setupCopy, installDir);
                }
                catch (Exception ex)
                {
                    LogFile("Could not create a Start menu shortcut: " + ex.Message);
                }
            }
        }

        BeginInvoke(() => _progress.Style = ProgressBarStyle.Continuous);
        SetStatus("Installed.");
        var addonSentence = selected.Count == 0
            ? "The Blender add-on was not installed."
            : "The Blender add-on is enabled for each version you selected.";
        LogFile("Done. Open Blender and use the AA Costume tab (press N in the 3D viewport).");
        Invoke(() => MessageBox.Show(
            this,
            "AA Costume Maker is installed.\n\nThe AAClassic game_pak copy and the reference library are in the install folder. " +
            addonSentence + "\n\nOpen Blender and press N in the 3D viewport, then open the AA Costume tab.",
            Text,
            MessageBoxButtons.OK,
            MessageBoxIcon.Information));
    }

    private void SetStatus(string text) => BeginInvoke(() => _status.Text = text);

    private void Log(string line)
    {
        if (IsDisposed)
            return;
        if (InvokeRequired)
        {
            BeginInvoke(() => Log(line));
            return;
        }
        _log.AppendText(line + Environment.NewLine);
    }

    private static string FormatBytes(long bytes)
    {
        string[] units = ["bytes", "KB", "MB", "GB", "TB"];
        double value = bytes;
        var unit = 0;
        while (value >= 1024 && unit < units.Length - 1)
        {
            value /= 1024;
            unit++;
        }
        return unit == 0 ? $"{bytes} {units[unit]}" : $"{value:0.#} {units[unit]}";
    }
}
