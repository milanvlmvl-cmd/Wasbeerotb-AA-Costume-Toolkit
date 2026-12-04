import type { GearEvent, GuildDump, HomeRow, Ping, PlayerRow } from "./types";

const NULL = "NULL";

function splitValues(blob: string): string[][] {
  const rows: string[][] = [];
  let i = 0;
  const n = blob.length;
  while (i < n) {
    if (blob[i] !== "(") {
      i += 1;
      continue;
    }
    i += 1;
    const fields: string[] = [];
    let buf = "";
    let inStr = false;
    while (i < n) {
      const c = blob[i];
      if (inStr) {
        if (c === "\\") {
          buf += blob[i + 1] ?? "";
          i += 2;
          continue;
        }
        if (c === "'") {
          if (blob[i + 1] === "'") {
            buf += "'";
            i += 2;
            continue;
          }
          inStr = false;
          i += 1;
          continue;
        }
        buf += c;
        i += 1;
        continue;
      }
      if (c === "'") {
        inStr = true;
        i += 1;
        continue;
      }
      if (c === ",") {
        fields.push(buf.trim());
        buf = "";
        i += 1;
        continue;
      }
      if (c === ")") {
        fields.push(buf.trim());
        rows.push(fields);
        i += 1;
        break;
      }
      buf += c;
      i += 1;
    }
  }
  return rows;
}

function extractInserts(text: string): Map<string, { cols: string[]; rows: string[][] }> {
  const tables = new Map<string, { cols: string[]; rows: string[][] }>();
  const re = /INSERT INTO `(\w+)` \(([^)]+)\) VALUES/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(text))) {
    const name = match[1];
    const cols = match[2].split(",").map((c) => c.trim().replace(/`/g, ""));
    const start = match.index + match[0].length;
    let i = start;
    let inStr = false;
    for (; i < text.length; i += 1) {
      const c = text[i];
      if (inStr) {
        if (c === "\\") {
          i += 1;
          continue;
        }
        if (c === "'") {
          if (text[i + 1] === "'") {
            i += 1;
            continue;
          }
          inStr = false;
        }
        continue;
      }
      if (c === "'") {
        inStr = true;
        continue;
      }
      if (c === ";") break;
    }
    const rows = splitValues(text.slice(start, i));
    const existing = tables.get(name);
    if (existing) existing.rows.push(...rows);
    else tables.set(name, { cols, rows });
    re.lastIndex = i + 1;
  }
  return tables;
}

function num(value: string | undefined): number | null {
  if (value == null || value === NULL || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function str(value: string | undefined): string | null {
  if (value == null || value === NULL || value === "") return null;
  return value;
}

function iso(value: string | undefined): string | null {
  const raw = str(value);
  if (!raw) return null;
  const trimmed = raw.slice(0, 19).replace(" ", "T");
  return `${trimmed}Z`;
}

function indexOf(cols: string[]): Map<string, number> {
  return new Map(cols.map((c, i) => [c, i]));
}

export function parsePlayerDbSql(text: string, filename: string): GuildDump {
  if (!/INSERT INTO `players`/i.test(text)) {
    throw new Error(`${filename} is not a PlayerDB guild export (no players table).`);
  }
  const header = text.slice(0, 500);
  const headerMatch = header.match(/members of (.+), (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})/);
  const tables = extractInserts(text);
  const playersTable = tables.get("players");
  if (!playersTable) throw new Error(`${filename} has no players insert.`);

  const pi = indexOf(playersTable.cols);
  const idName = new Map<number, string>();
  const guildCounts = new Map<string, number>();
  const players: PlayerRow[] = [];

  for (const row of playersTable.rows) {
    const id = num(row[pi.get("id") ?? -1]);
    const name = str(row[pi.get("name") ?? -1]);
    if (id == null || !name) continue;
    idName.set(id, name);
    const guild = str(row[pi.get("guild") ?? -1]);
    if (guild) guildCounts.set(guild, (guildCounts.get(guild) ?? 0) + 1);
    players.push({
      name,
      guild,
      family: str(row[pi.get("family") ?? -1]),
      faction: str(row[pi.get("faction") ?? -1]),
      side: str(row[pi.get("side") ?? -1]),
      className: str(row[pi.get("class") ?? -1]),
      gearScore: num(row[pi.get("gear_score") ?? -1]),
      firstSeen: iso(row[pi.get("first_seen") ?? -1]),
      lastSeen: iso(row[pi.get("last_seen") ?? -1]),
      level: num(row[pi.get("level") ?? -1]) ?? 1,
      ancestral: num(row[pi.get("ancestral_level") ?? -1]) ?? 0,
      land: num(row[pi.get("land") ?? -1]),
    });
  }

  let guild = headerMatch?.[1]?.trim() ?? "";
  if (!guild) {
    guild = [...guildCounts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? "Unknown guild";
  }
  const exportedAt = headerMatch ? `${headerMatch[2].replace(" ", "T")}Z` : newestSighting(players);

  const gear: GearEvent[] = [];
  const history = tables.get("history");
  if (history) {
    const hi = indexOf(history.cols);
    for (const row of history.rows) {
      if (row[hi.get("changetype") ?? -1] !== "gear_score") continue;
      const pid = num(row[hi.get("playerid") ?? -1]);
      const from = num(row[hi.get("oldvalue") ?? -1]);
      const to = num(row[hi.get("newvalue") ?? -1]);
      if (pid == null || from == null || to == null) continue;
      gear.push({
        name: idName.get(pid) ?? `#${pid}`,
        at: iso(row[hi.get("changed_at") ?? -1]),
        from,
        to,
      });
    }
  }

  const pings: Ping[] = [];
  const login = tables.get("player_loginpings");
  if (login) {
    const li = indexOf(login.cols);
    for (const row of login.rows) {
      const pid = num(row[li.get("playerid") ?? -1]);
      const start = num(row[li.get("firstseen") ?? -1]);
      const end = num(row[li.get("lastseen") ?? -1]);
      if (pid == null || start == null || end == null) continue;
      pings.push({ name: idName.get(pid) ?? `#${pid}`, start, end });
    }
  }

  const homes: HomeRow[] = [];
  const homeTable = tables.get("homes");
  if (homeTable) {
    const ci = indexOf(homeTable.cols);
    for (const row of homeTable.rows) {
      const pid = num(row[ci.get("playerid") ?? -1]);
      if (pid == null) continue;
      const zone = row[ci.get("newPlayerZone") ?? -1];
      homes.push({
        id: num(row[ci.get("id") ?? -1]) ?? homes.length + 1,
        name: idName.get(pid) ?? `#${pid}`,
        building: str(row[ci.get("buildingname") ?? -1]) ?? "Plot",
        size: num(row[ci.get("buildingsize") ?? -1]) ?? 0,
        region: str(row[ci.get("region") ?? -1]),
        forSale: str(row[ci.get("forsaleprice") ?? -1]) != null,
        salePrice: num(row[ci.get("forsaleprice") ?? -1]),
        newPlayerZone: zone != null && zone !== "0" && zone !== NULL,
        protectedUntil: num(row[ci.get("protecteduntil") ?? -1]),
      });
    }
  }

  return { filename, guild, exportedAt, players, gear, pings, homes };
}

function newestSighting(players: PlayerRow[]): string {
  const stamps = players.map((p) => p.lastSeen).filter((v): v is string => !!v).sort();
  return stamps[stamps.length - 1] ?? new Date(0).toISOString();
}
