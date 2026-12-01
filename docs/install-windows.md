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

## Option A — Precompiled Release (Recommended)

1. **Download and extract** `aacm-<version>-win-x64.zip` from the GitHub Releases page to a permanent folder, for example:
   ```text
   C:\Tools\aa-costume-maker\
   ```
   Inside you will find:
   - `aacm.exe` (or the wheel + `install-win.ps1` if installing into a Python venv)
   - `paktool.exe` (self-contained .NET binary — no .NET runtime install needed)
   - `aa_costume_maker.zip` (Blender add-on)
   - `aacm.local.example.json`

2. **SmartScreen / Antivirus note:** Because `paktool.exe` and `aacm.exe` are unsigned local binaries, Windows SmartScreen or Defender may prompt on first run. Right-click the `.zip` before extracting → **Properties** → check **Unblock** → **Apply** (or run in PowerShell):
   ```powershell
   Unblock-File -Path "$env:USERPROFILE\Downloads\aacm-*-win-x64.zip"
   ```

3. **Create `aacm.local.json`** in `C:\Tools\aa-costume-maker\`:
   ```json
   {
     "paks": {
       "1.2": "C:/Games/ArcheAge_1.2/game_pak",
       "aac35": "C:/Work/aaclassic-readonly-copy/game_pak"
     },
     "refs_dir": "C:/Tools/aa-costume-maker/refs",
     "db_paths": [
       "C:/Games/ArcheAge_1.2/game/db/compact.sqlite3",
       "C:/Server/AAEmu.Game/Data/compact.sqlite3"
     ],
     "paktool": "C:/Tools/aa-costume-maker/paktool.exe"
   }
   ```
   *(Forward slashes `/` work cleanly in JSON on Windows and avoid double-backslash escaping.)*

4. **Build the reference library** in PowerShell:
   ```powershell
   cd C:\Tools\aa-costume-maker
   .\aacm.exe refs build --target 1.2
   .\aacm.exe refs check --target 1.2
   # Optional (if you configured paks.aac35):
   .\aacm.exe refs build --target aac35
   .\aacm.exe refs check --target aac35
   ```

5. **Install the Blender add-on:**
   - Open Blender → **Edit → Preferences → Add-ons** → top-right dropdown (**∨**) → **Install from Disk...**
   - Select `aa_costume_maker.zip` and enable **Object: AA Costume Maker**.
   - *(Manual alternative: unzip `aa_costume_maker/` into `%APPDATA%\Blender Foundation\Blender\<ver>\scripts\addons\`.)*

6. **Configure Add-on Preferences:**
   - Expand **AA Costume Maker** in Blender's Add-ons list:
     - **aacm CLI Executable:** `C:\Tools\aa-costume-maker\aacm.exe`
     - **Reference Library Folder:** `C:\Tools\aa-costume-maker\refs`
   - Click **Save Preferences**, press **`N`** in the 3D Viewport, open the **AA Costume** tab, and click **CLI** at the bottom of **Project & Metadata**. It should report `aacm 0.1.0` (or the release version).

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
   - **Build from source:** Requires the sibling `AAEmu.Commons` project referenced in `tools/paktool/paktool.csproj` and the .NET 10 SDK:
     ```powershell
     dotnet publish tools\paktool\paktool.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -o tools\paktool\bin\Release
     ```

3. **Create `aacm.local.json`** at the repository root (see Step 3 above) and run:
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
