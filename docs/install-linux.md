# Installing AA Costume Maker on Linux

This guide covers both the **precompiled release** and **from-source** installation on 64-bit Linux (`x86_64`), including notes for running a local ArcheAge 1.2 test server and client.

---

## Requirements

- **Blender 4.0 or newer** (tested on Blender 5.3 with Python 3.14).
- At least one ArcheAge `game_pak` for reference extraction (`refs/`):
  - Local **ArcheAge 1.2** test client `game_pak` and `compact.sqlite3`.
  - Optional: a **read-only copy** of the **AAClassic 3.5** `game_pak` (never point the tool at a live installed AAClassic directory).
- **From-source only:** Python 3.11+ with `venv`, and the **.NET 10 SDK** (if compiling `paktool` yourself).

---

## Option A — Precompiled Release

1. **Download and extract** `aacm-<version>-linux-x64.tar.gz` from the GitHub Releases page:
   ```bash
   mkdir -p ~/tools/aa-costume-maker
   tar -xzf aacm-*-linux-x64.tar.gz -C ~/tools/aa-costume-maker
   cd ~/tools/aa-costume-maker
   chmod +x paktool
   ```
   If the archive includes a standalone `aacm` binary, also run `chmod +x aacm`. If it ships a Python wheel (`aacm-*.whl`), install it into a venv:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install aacm-*.whl
   ```

2. **Create `aacm.local.json`** in `~/tools/aa-costume-maker/`:
   ```json
   {
     "paks": {
       "1.2": "/path/to/ArcheAge 1.2/game_pak",
       "aac35": "/path/to/aaclassic-readonly-copy/game_pak"
     },
     "refs_dir": "/home/<you>/tools/aa-costume-maker/refs",
     "db_paths": [
       "/path/to/ArcheAge 1.2/game/db/compact.sqlite3",
       "/path/to/AAEmu.Game/Data/compact.sqlite3"
     ],
     "paktool": "/home/<you>/tools/aa-costume-maker/paktool"
   }
   ```

3. **Build the reference library:**
   ```bash
   ./.venv/bin/aacm refs build --target 1.2
   ./.venv/bin/aacm refs check --target 1.2
   # Optional (if paks.aac35 is set):
   ./.venv/bin/aacm refs build --target aac35
   ./.venv/bin/aacm refs check --target aac35
   ```

4. **Install the Blender add-on:**
   - Open Blender → **Edit → Preferences → Add-ons** → **Install from Disk...** → select `aa_costume_maker.zip` → enable **Object: AA Costume Maker**.
   - *(Manual alternative: extract `aa_costume_maker/` into `~/.config/blender/<ver>/scripts/addons/`.)*

5. **Configure Add-on Preferences:**
   - In **Edit → Preferences → Add-ons → AA Costume Maker**:
     - **aacm CLI Executable:** `/home/<you>/tools/aa-costume-maker/.venv/bin/aacm` (or `.../aacm` if using the standalone binary).
     - **Reference Library Folder:** `/home/<you>/tools/aa-costume-maker/refs`.
   - Press **`N`** in the 3D Viewport → **AA Costume** tab → click **CLI** to verify the version prints cleanly.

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
   - **From release:** Copy the precompiled Linux `paktool` binary to `tools/paktool/bin/Release/paktool` and run `chmod +x tools/paktool/bin/Release/paktool`.
   - **From source:** Requires the sibling `AAEmu.Commons` project referenced in `tools/paktool/paktool.csproj` and .NET 10 SDK:
     ```bash
     dotnet publish tools/paktool/paktool.csproj -c Release -r linux-x64 --self-contained true -p:PublishSingleFile=true -o tools/paktool/bin/Release
     ```

3. **Create `aacm.local.json`** at the repository root (see Step 2 above), then build references and run the test suite:
   ```bash
   .venv/bin/aacm refs build --target 1.2
   .venv/bin/pytest -q
   ```

4. **Symlink the Blender add-on (live edits without re-zipping):**
   ```bash
   mkdir -p ~/.config/blender/5.3/scripts/addons
   ln -s "$PWD/addon/aa_costume_maker" ~/.config/blender/5.3/scripts/addons/aa_costume_maker
   ```
   Enable **AA Costume Maker** in Blender Preferences. When symlinked from the repo, `cli_bridge.py` auto-detects `.venv/bin/aacm` and `aacm.local.json` automatically.

---

## Notes for Local 1.2 Testing on Linux

- **Server & Database:** Local AAEmu 1.2 testing typically runs MariaDB alongside `run-server.sh` (which guards against launching duplicate server instances) and the 1.2 client under Wine/Proton (`run-client.sh`).
- **When to restart the server:**
  - First test of a new costume, or any change to **Item Name**, **Description**, **IDs**, **Heel Height**, **Detail Flags**, or **Non-Temperable** updates `compact.sqlite3` — restart both the 1.2 server and client.
  - Iterating on textures, materials, or mesh geometry with **Textures/Meshes Only (Skip DB)** checked only patches `game_pak` — leave the server running and restart only the 1.2 client.
- **Restoring stock files:** Click **Restore 1.2 Pak & DB** in the **Build & Release** panel (or run `aacm restore-12 --restore-db`). `paktool restore` works even while the server is running, as long as the game client is closed.
