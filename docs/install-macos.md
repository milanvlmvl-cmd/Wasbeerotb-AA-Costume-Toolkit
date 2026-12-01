# Installing AA Costume Maker on macOS

This guide covers both the **precompiled release** and **from-source** installation on macOS (Apple Silicon `osx-arm64` and Intel `osx-x64`).

> **Scope note for macOS:** macOS supports the complete **authoring, viewport preview, validation, and AAClassic 3.5 handoff export** workflow natively in Blender. Running the ArcheAge 1.2 game client to inspect costumes live in-game requires Windows or a Wine/CrossOver/VM setup; you can still author and build 1.2 releases on macOS and copy the release folder to a Windows/Linux test machine if needed.

---

## Requirements

- **Blender 4.0 or newer** (Apple Silicon or Intel build matching your Mac).
- A **read-only copy** of an ArcheAge `game_pak` (1.2 and/or AAClassic 3.5) for extracting the reference library (`refs/`).
- **From-source only:** Python 3.11+ (e.g. via Homebrew `brew install python@3.12`) and the **.NET 10 SDK** (if building `paktool` from source).

---

## Option A — Precompiled Release

1. **Download the archive matching your CPU:**
   - Apple Silicon (M1/M2/M3/M4): `aacm-<version>-osx-arm64.tar.gz`
   - Intel Mac: `aacm-<version>-osx-x64.tar.gz`

2. **Extract and remove the macOS Gatekeeper quarantine attribute:**
   Because the bundled `paktool` (and standalone `aacm`, if present) binaries are unsigned, macOS Gatekeeper will block them until quarantine is cleared:
   ```bash
   mkdir -p ~/Tools/aa-costume-maker
   tar -xzf aacm-*-osx-*.tar.gz -C ~/Tools/aa-costume-maker
   cd ~/Tools/aa-costume-maker
   xattr -dr com.apple.quarantine .
   chmod +x paktool
   ```
   If the archive ships a Python wheel (`aacm-*.whl`) instead of a standalone `aacm` binary:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install aacm-*.whl
   ```

3. **Create `aacm.local.json`** in `~/Tools/aa-costume-maker/`:
   ```json
   {
     "paks": {
       "aac35": "/Users/<you>/Work/aaclassic-readonly-copy/game_pak"
     },
     "refs_dir": "/Users/<you>/Tools/aa-costume-maker/refs",
     "paktool": "/Users/<you>/Tools/aa-costume-maker/paktool"
   }
   ```
   *(Add `"1.2"` under `"paks"` and `"db_paths"` if you also have a local 1.2 `game_pak` and `compact.sqlite3`.)*

4. **Build the reference library:**
   ```bash
   ./.venv/bin/aacm refs build --target aac35
   ./.venv/bin/aacm refs check --target aac35
   ```

5. **Install the Blender add-on:**
   - Open Blender → **Blender → Settings (Preferences) → Add-ons** → **Install from Disk...** → select `aa_costume_maker.zip` → enable **Object: AA Costume Maker**.
   - *(Manual alternative: unzip `aa_costume_maker/` into `~/Library/Application Support/Blender/<ver>/scripts/addons/`.)*

6. **Configure Add-on Preferences:**
   - Expand **AA Costume Maker** in Blender's Add-ons settings:
     - **aacm CLI Executable:** `/Users/<you>/Tools/aa-costume-maker/.venv/bin/aacm` (or `.../aacm`).
     - **Reference Library Folder:** `/Users/<you>/Tools/aa-costume-maker/refs`.
   - Press **`N`** in the 3D Viewport → **AA Costume** tab → click **CLI** to verify it responds with the version number.

---

## Option B — From Source (Developers)

1. **Clone and set up the Python environment:**
   ```bash
   git clone <repo-url> costume-maker
   cd costume-maker
   python3 -m venv .venv
   .venv/bin/pip install -e ".[dev]"
   .venv/bin/aacm --version
   ```

2. **Obtain or build `paktool`:**
   - **From release:** Copy the matching `osx-arm64` or `osx-x64` `paktool` binary into `tools/paktool/bin/Release/paktool`, then run `xattr -d com.apple.quarantine tools/paktool/bin/Release/paktool && chmod +x tools/paktool/bin/Release/paktool`.
   - **From source:** Requires the sibling `AAEmu.Commons` project referenced in `tools/paktool/paktool.csproj` and the .NET 10 SDK:
     ```bash
     # Apple Silicon:
     dotnet publish tools/paktool/paktool.csproj -c Release -r osx-arm64 --self-contained true -p:PublishSingleFile=true -o tools/paktool/bin/Release
     # Intel:
     dotnet publish tools/paktool/paktool.csproj -c Release -r osx-x64 --self-contained true -p:PublishSingleFile=true -o tools/paktool/bin/Release
     ```

3. **Symlink the Blender add-on:**
   ```bash
   mkdir -p ~/Library/Application\ Support/Blender/5.3/scripts/addons
   ln -s "$PWD/addon/aa_costume_maker" ~/Library/Application\ Support/Blender/5.3/scripts/addons/aa_costume_maker
   ```

4. **Create `aacm.local.json`**, build `refs/`, and verify tests:
   ```bash
   .venv/bin/aacm refs build --target aac35
   .venv/bin/pytest -q
   ```

---

## Troubleshooting (macOS)

- **"paktool cannot be opened because the developer cannot be verified":** Run `xattr -dr com.apple.quarantine /path/to/aa-costume-maker` in Terminal.
- **Wrong architecture error (`Bad CPU type in executable`):** Make sure you downloaded `osx-arm64` for Apple Silicon (M1–M4) or `osx-x64` for Intel Macs.
- **Headless Blender not found for LOD decimation:** Ensure `blender` is on your `PATH` (e.g. `ln -s /Applications/Blender.app/Contents/MacOS/Blender /usr/local/bin/blender` or `/opt/homebrew/bin/blender`).
