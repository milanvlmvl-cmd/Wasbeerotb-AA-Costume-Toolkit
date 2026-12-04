# Installing AA Costume Maker on Windows

This guide covers both the **precompiled release** (recommended for artists) and **from-source** installation (for developers) on Windows 10/11 (64-bit).

---

## Requirements

- **Blender 4.0 or newer** (tested on Blender 5.3).
- At least one ArcheAge `game_pak` to extract the reference library (`refs/`):
  - Local **ArcheAge 1.2** test client `game_pak` (and `compact.sqlite3` if testing in-game).
  - Optional: a **read-only copy** of the **AAClassic 3.5** `game_pak` (never point the tool at your live installed AAClassic folder).
- **From-source only:** Python 3.11+ (`python` in PATH) and the **.NET 10 SDK** (only needed if compiling `paktool` from source).

---

## Option A — Setup program (Recommended)

1. **Download** `AACostumeMaker-<version>-Setup-win-x64.exe` from the GitHub Releases page.
2. **SmartScreen:** the setup program is an unsigned local build. If Windows blocks it, choose **More info → Run anyway**. You can also right-click the file → **Properties** → check **Unblock** → **OK**.
3. **Close Blender**, then run the setup program. It installs into `%LOCALAPPDATA%\AA Costume Maker` (no administrator rights). You can pick another folder.
4. **AAClassic `game_pak`:**
   - If this PC does not already have a working copy, browse to the `game_pak` file in your AAClassic install.
   - Setup **copies** that file to `%LOCALAPPDATA%\AA Costume Maker\paks\aaclassic\game_pak` and marks the copy read-only. The game folder is not modified, and the tools never read assets from it.
   - If a copy is already there and still matches the file you pick, setup leaves it in place. Leave the field blank to keep the copy that is already installed.
5. **Optional ArcheAge 1.2 paths** (not copied). Fill these in only if you test costumes on a local 1.2 client. `Test on 1.2` writes to that live `game_pak` through a journal, which is separate from the AAClassic copy.
6. **Blender:** every detected Blender 4.0 or newer is checked. Use **Add blender.exe…** if yours lives somewhere else. Setup installs `aa_costume_maker`, enables it, and sets **aacm CLI Executable** and **Reference Library Folder**.
7. Wait for the copy and for **refs build** / the costume catalog. A full `game_pak` is several GB, so the copy takes a while.
8. Open Blender, press **`N`** in the 3D Viewport, and open the **AA Costume** tab. **CLI** at the bottom of **Project & Metadata** should report `aacm 0.7.0` (or the release you installed).

Run **AA Costume Maker Setup** from the Start menu later if you need to point it at a different `game_pak` or another Blender version.

`aacm-<version>-win-x64.zip` on the same release page is the same `aacm.exe`, `paktool.exe`, and add-on without the guided setup. Use it only if you want to place the files yourself. In that case create `aacm.local.json` next to `aacm.exe` and set `paks.aac35` to **your copy** of `game_pak`, not the live game folder:

```json
{
  "paks": {
    "aac35": "C:/Users/you/AppData/Local/AA Costume Maker/paks/aaclassic/game_pak"
  },
  "refs_dir": "C:/Users/you/AppData/Local/AA Costume Maker/refs",
  "db_paths": [],
  "paktool": "C:/Users/you/AppData/Local/AA Costume Maker/paktool.exe"
}
```

Then run `.\aacm.exe refs build --target aac35` and `.\aacm.exe donors list --target aac35 --refresh`, and install `aa_costume_maker.zip` from Blender's **Install from Disk…**.

---

## Option B — From Source (Developers)

1. **Clone the repository and create a virtual environment:**
   ```powershell
   git clone <repo-url> costume-maker
   cd costume-maker
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -e ".[dev]"
   aacm --version
   ```

2. **Obtain or build `paktool.exe`:**
   - **Easiest:** Copy `paktool.exe` from the Windows release bundle into `tools\paktool\bin\Release\paktool.exe` (or set `"paktool"` in `aacm.local.json` / `$env:AACM_PAKTOOL`).
   - **Build from source:** The .NET 10 SDK is enough. `tools/paktool/Vendor` already contains the MIT-licensed AAPak sources:
     ```powershell
     dotnet publish tools\paktool\paktool.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -o tools\paktool\bin\Release
     ```

3. **Create `aacm.local.json`** at the repository root (same fields as the example under Option A) and run:
   ```powershell
   aacm refs build --target 1.2
   pytest -q
   ```

4. **Install the Blender add-on:**
   - Either package and install `addon/aa_costume_maker` as a zip, or create a directory junction (no admin needed on Windows 10/11 with Developer Mode, or run PowerShell as Administrator):
     ```powershell
     New-Item -ItemType Junction `
       -Path "$env:APPDATA\Blender Foundation\Blender\5.3\scripts\addons\aa_costume_maker" `
       -Target "$PWD\addon\aa_costume_maker"
     ```
   - In Blender Add-on Preferences, point **aacm CLI Executable** to `<repo>\.venv\Scripts\aacm.exe` and **Reference Library Folder** to `<repo>\refs`.

---

## Troubleshooting (Windows)

- **`paktool not built` error:** Verify `"paktool"` in `aacm.local.json` points to `paktool.exe` (including the `.exe` extension), or set the environment variable `AACM_PAKTOOL`.
- **Blender cannot find `aacm`:** Set **aacm CLI Executable** explicitly in **Edit → Preferences → Add-ons → AA Costume Maker** to the full path of `aacm.exe` (or `.venv\Scripts\aacm.exe`).
- **Path length / permissions:** Avoid installing inside `C:\Program Files\` where writing `refs/` or `costume.json` requires elevation.
