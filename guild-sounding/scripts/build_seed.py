"""Turn PlayerDB guild dumps into the seed the app ships with.

Plot coordinates and image blobs are dropped. Land scoring uses size,
region, sale state, and protection time, not a pin on the map.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def split_values(blob: str) -> list[list[str]]:
    rows: list[list[str]] = []
    i = 0
    n = len(blob)
    while i < n:
        if blob[i] != "(":
            i += 1
            continue
        i += 1
        fields: list[str] = []
        buf: list[str] = []
        in_str = False
        while i < n:
            c = blob[i]
            if in_str:
                if c == "\\":
                    if i + 1 < n:
                        buf.append(blob[i + 1])
                        i += 2
                        continue
                if c == "'":
                    if i + 1 < n and blob[i + 1] == "'":
                        buf.append("'")
                        i += 2
                        continue
                    in_str = False
                    i += 1
                    continue
                buf.append(c)
                i += 1
                continue
            if c == "'":
                in_str = True
                i += 1
                continue
            if c == ",":
                fields.append("".join(buf).strip())
                buf = []
                i += 1
                continue
            if c == ")":
                fields.append("".join(buf).strip())
                rows.append(fields)
                i += 1
                break
            buf.append(c)
            i += 1
    return rows


def inserts(text: str) -> dict[str, tuple[list[str], list[list[str]]]]:
    tables: dict[str, tuple[list[str], list[list[str]]]] = {}
    for match in re.finditer(r"INSERT INTO `(\w+)` \(([^)]+)\) VALUES", text):
        name = match.group(1)
        cols = [c.strip().strip("`") for c in match.group(2).split(",")]
        start = match.end()
        i = start
        in_str = False
        while i < len(text):
            c = text[i]
            if in_str:
                if c == "\\":
                    i += 2
                    continue
                if c == "'":
                    if i + 1 < len(text) and text[i + 1] == "'":
                        i += 2
                        continue
                    in_str = False
                i += 1
                continue
            if c == "'":
                in_str = True
                i += 1
                continue
            if c == ";":
                blob = text[start:i]
                break
            i += 1
        else:
            continue
        rows = split_values(blob)
        if name not in tables:
            tables[name] = (cols, [])
        tables[name][1].extend(rows)
    return tables


def num(value: str):
    if value in ("NULL", ""):
        return None
    if "." in value:
        return float(value)
    return int(value)


def iso(value: str):
    if value in ("NULL", ""):
        return None
    return value[:19].replace(" ", "T") + "Z"


def convert(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    header = text.split("\n", 1)[0]
    match = re.search(r"members of (.+), (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", header)
    if not match:
        raise SystemExit(f"no guild header in {path}")
    guild, exported = match.group(1), match.group(2).replace(" ", "T") + "Z"
    tables = inserts(text)

    def idx(table: str):
        cols, rows = tables[table]
        return {c: i for i, c in enumerate(cols)}, rows

    pi, prows = idx("players")
    players = []
    id_name = {}
    for row in prows:
        pid = int(row[pi["id"]])
        name = row[pi["name"]]
        id_name[pid] = name
        players.append(
            {
                "name": name,
                "family": None if row[pi["family"]] == "NULL" else row[pi["family"]],
                "faction": None if row[pi["faction"]] == "NULL" else row[pi["faction"]],
                "side": None if row[pi["side"]] == "NULL" else row[pi["side"]],
                "className": None if row[pi["class"]] == "NULL" else row[pi["class"]],
                "gearScore": num(row[pi["gear_score"]]),
                "firstSeen": iso(row[pi["first_seen"]]),
                "lastSeen": iso(row[pi["last_seen"]]),
                "level": int(row[pi["level"]]),
                "ancestral": int(row[pi["ancestral_level"]]),
                "land": num(row[pi["land"]]),
            }
        )

    hi, hrows = idx("history")
    gear = []
    for row in hrows:
        if row[hi["changetype"]] != "gear_score":
            continue
        gear.append(
            {
                "name": id_name.get(int(row[hi["playerid"]]), f"#{row[hi['playerid']]}"),
                "at": iso(row[hi["changed_at"]]),
                "from": int(row[hi["oldvalue"]]),
                "to": int(row[hi["newvalue"]]),
            }
        )

    li, lrows = idx("player_loginpings")
    pings = []
    for row in lrows:
        pings.append(
            {
                "name": id_name.get(int(row[li["playerid"]]), f"#{row[li['playerid']]}"),
                "start": int(row[li["firstseen"]]),
                "end": int(row[li["lastseen"]]),
            }
        )

    ci, crows = idx("homes")
    homes = []
    for row in crows:
        homes.append(
            {
                "id": int(row[ci["id"]]),
                "name": id_name.get(int(row[ci["playerid"]]), f"#{row[ci['playerid']]}"),
                "building": row[ci["buildingname"]],
                "size": int(num(row[ci["buildingsize"]]) or 0),
                "region": None if row[ci["region"]] == "NULL" else row[ci["region"]],
                "forSale": row[ci["forsaleprice"]] != "NULL",
                "salePrice": num(row[ci["forsaleprice"]]),
                "newPlayerZone": row[ci["newPlayerZone"]] not in ("0", "NULL"),
                "protectedUntil": num(row[ci["protecteduntil"]]),
            }
        )

    return {
        "filename": path.name,
        "guild": guild,
        "exportedAt": exported,
        "players": players,
        "gear": gear,
        "pings": pings,
        "homes": homes,
    }


def main() -> None:
    source = Path(sys.argv[1])
    out = Path(sys.argv[2])
    dumps = [convert(path) for path in sorted(source.glob("*.sql*"))]
    out.write_text(json.dumps(dumps, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size} bytes, {len(dumps)} dumps)")


if __name__ == "__main__":
    main()
