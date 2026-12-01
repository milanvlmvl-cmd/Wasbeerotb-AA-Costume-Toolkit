# aacm: ArcheAge costume maker

Builds full-body costumes for the AAEmu 1.2 test client and AAClassic 3.5 from one source project.
The plan and progress log: "ArcheAge costume maker: project plan" (Claude Doc).

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/aacm --version
.venv/bin/pytest
```

## paktool (game_pak access)

```bash
cd tools/paktool && dotnet build -c Release -o bin/Release
```

Writes are journaled next to the pak (`game_pak.aacm-journal/`); `paktool <pak> restore` puts the pak back
byte for byte. Close the game client and server before writing.

## Reference library

Set the pak paths in `aacm.local.json` (not in git), then:

```bash
.venv/bin/aacm refs build --target 1.2
.venv/bin/aacm refs build --target aac35
.venv/bin/aacm refs check --target 1.2
```

Files land in `refs/<target>/` at their pak paths, with skin blocks in `refs/<target>/skin/` and a
`manifest.json` that records every file and its SHA-256.

## .chr files

```bash
.venv/bin/aacm chr info  <file.chr>              # summary: vertices, triangles, subsets, bones
.venv/bin/aacm chr check <file.chr>              # do the chunks agree with each other?
.venv/bin/aacm chr shift <in.chr> <out.chr> --z 0.10   # move the mesh relative to its skeleton
```

The corpus tests read every costume .chr extracted to `../work/chr-corpus/<target>/` (skipped if absent).
