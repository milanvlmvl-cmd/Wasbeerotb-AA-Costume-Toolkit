import type {
  ComponentKey,
  ComponentScore,
  FamilyView,
  GearEvent,
  GuildDump,
  GuildScore,
  HomeRow,
  LandRegion,
  MemberView,
  Ping,
  PlayerRow,
  ScenarioBundle,
  ScenarioId,
  WeekPoint,
  Weights,
} from "./types";

export const FORMULA_VERSION = 4;

const RECENT_DAYS = 21;
const GEAR_UP_GAIN = 200;

export const DEFAULT_WEIGHTS: Weights = {
  gear: 22,
  numbers: 16,
  spread: 12,
  progression: 14,
  loyalty: 12,
  stability: 12,
  land: 8,
  family: 3,
  regrade: 1,
};

export const WEIGHT_COPY: Record<ComponentKey, { title: string; formula: string }> = {
  gear: {
    title: "Gear baseline",
    formula:
      "Each member's weight fades toward zero as they approach 21 days unseen, and fades faster when they are less active than the rest of their own guild. Consistent members carry the score. Baseline strength is 60% of the curve at the weighted 25th percentile and 25% at the weighted median. The last 15% is the gear of loyal high-gear members who still show up, the mentor core. Curve: 0 → 0, 2,500 → 4, 3,500 → 10, 4,500 → 28, 5,500 → 52, 6,500 → 72, 7,500 → 88, 8,500 → 100. A roll whose floor sits around 3,500 barely registers.",
  },
  numbers: {
    title: "Numbers",
    formula:
      "Headcount is the sum of member weights, not a raw name count. Depth is the weighted count at 5,500 gearscore or more. Score = 100 × (0.45 × (1 − e^(−weight/5.5)) + 0.55 × (1 − e^(−depth/4.5))). A handful of fighters still sits clearly below a full roster. By about 12 weighted members, with a core at 5,500 or more, the guild is already in the large band, so Fallen Heroes having more bodies than Tell No Tales or Citron Meuh is a small edge, not a different tier. Bodies stuck at 3,500 still add little depth.",
  },
  spread: {
    title: "Gear stability",
    formula:
      "Stability of the same full roll. Floor ratio is the 25th percentile divided by the median. Span is how far the 10th-to-90th range stretches around that median. Score = 100 × (0.60 × floor ratio + 0.40 × tightness of that span). A roster that sits together scores high. Heavy hitters over a low baseline score low, even when the top end is excellent.",
  },
  progression: {
    title: "Gear progression",
    formula:
      "Persistent series per member: the first recorded value, each later reading, then the live gearscore if it differs. A drop is thrown out when a reading within 14 days climbs back to within 150 gearscore or 97% of the pre-drop value. A final cliff steeper than 15% is also thrown out when it exists only as the live snapshot and was never written as its own gear change. Weekly rate = net persistent gain ÷ days × 7. A series shorter than 3 days is spread over 7 days so one equip session is not a habit. The guild rate is the weight-adjusted median of members who still count. Curve: −10/week → 18, flat → 42, +40 → 64, +90 → 80, +150 → 92, +240 → 100. Under 8 measured members the score is pulled toward 50. A baseline under 4,200 pulls growth down: a mass stuck near 3,500 is not going anywhere. Active loyal members at 6,000 or more are mentors, and their own rate is mixed in at 35%.",
  },
  loyalty: {
    title: "Loyalty and activity shape",
    formula:
      "Activity shape stays internal, on members who still carry weight: 1 minus the Gini of their active-day counts, averaged with the share at or above half their own median. Going unseen is not leaving. Leaving is a hopper who gained at least 200 gearscore and whose later sighting is in another loaded guild that is stronger (higher gear floor or median) or more organized (tighter gear cohesion). That poach rate is 45% of loyalty. The other 55% is the activity shape. Hoppers of any kind still trim the result, up to 32 points as their share of the log grows. A mentor core adds up to 10 points back.",
  },
  stability: {
    title: "Stability",
    formula:
      "The line follows members already known in the first 45% of the guild's own timeline who still carry weight, so a late first sighting does not walk into the median and look like a spike. Once known, a quiet week keeps their last persistent gearscore. A week is used when at least half that cohort is known. A straight line is fitted through those weekly medians. Smoothness falls as the residual wobble grows (450 gearscore of residual wipes it). A modest wobble does not separate two active guilds. A flat or rising median is stable. How fast it rises is progression, not stability. A falling median is weak, and a single week that holds more than 55% of the net rise cuts the pace by a fifth. Stability is 55% smoothness and 45% that pace. Fewer than 3 usable weeks sits at 58. Hoppers then cut up to 32 points by their share of the log. Loyal active members at 6,000 gearscore or more add up to 18 points back: they are the part of the roster that holds.",
  },
  land: {
    title: "Land",
    formula:
      "Plots are counted for members still on the roll. New-player-zone plots count at 25%. Plots listed for sale count at 35%. A protected plot that is not for sale counts at 108%. Mass = 100 × (1 − e^(−size/12,000)). Breadth is the share of the roll who own a plot that is not for sale. Land is 75% mass and 25% breadth. If a dump has owner totals but no plot rows, those totals are used instead. Once a log had plots and a shock removes them, the member land total is not put back.",
  },
  family: {
    title: "Families",
    formula:
      "Variety rewards more families, with diminishing return past about ten (1 − e^(−families/10)). A family that holds more than 35% of the guild's family-tagged members is penalised up to a full loss of the dominance term at 100%. Homogeneity is the size-weighted share of each family's known members, across every loaded log, who sit in this guild. A family seen only here scores 1. No family tags at all: variety 0, homogeneity 0.70 (unknown, not a recorded split). Score = 100 × (0.40 × variety + 0.35 × homogeneity + 0.25 × dominance term).",
  },
  regrade: {
    title: "Regrade luck",
    formula:
      "A regrade-sized step is a persistent change of 40–200 gearscore that is not inside a two-hour burst containing a 400+ swap (that burst is a set change, not a roll). Rises count as successes, drops of that size as breaks. Laplace rate = (successes + 1) / (successes + breaks + 2), mapped from 0–100. Fewer than 8 such steps pulls the result back to 50. These exports rarely store failed rolls, so the term stays a one-point tie-break until a log actually shows breaks.",
  },
};

const DAY_MS = 86_400_000;
const WEEK_MS = 7 * DAY_MS;

type SeriesPoint = { t: number; gs: number };

type WorkingMember = {
  name: string;
  family: string | null;
  className: string | null;
  faction: string | null;
  side: string | null;
  level: number;
  ancestral: number;
  liveGear: number | null;
  firstSeen: number | null;
  lastSeen: number | null;
  land: number | null;
  gear: { at: number; from: number; to: number }[];
  pings: Ping[];
  homes: HomeRow[];
  series: SeriesPoint[];
  dropsIgnored: number;
  confirmedLoss: boolean;
  activeDays: number;
  weeklyRate: number | null;
  persistentGear: number;
  plotSize: number;
  plotCount: number;
  listedGuild: string | null;
  latestExportSeen: number;
  onRoll: boolean;
  leftGuild: boolean;
  leftNote: string | null;
  gearedUp: boolean;
  hopper: boolean;
  weight: number;
  mentor: boolean;
  poached: boolean;
};

type WorkingGuild = {
  guild: string;
  side: string | null;
  exportedAt: number;
  logCount: number;
  members: WorkingMember[];
  /** True when a loaded export listed plots. An empty list after that means they were lost, not that the log never had them. */
  trackedLand: boolean;
  gearUps: number;
  gearDepartures: number;
  /** Share of logged members whose name also appears in another loaded guild. */
  hopperShare: number;
  hoppers: number;
  poaches: number;
};

function clamp(n: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, n));
}

function median(values: number[]): number {
  if (!values.length) return 0;
  const s = [...values].sort((a, b) => a - b);
  const mid = Math.floor(s.length / 2);
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
}

function percentile(values: number[], q: number): number {
  if (!values.length) return 0;
  const s = [...values].sort((a, b) => a - b);
  if (s.length === 1) return s[0];
  const i = q * (s.length - 1);
  const lo = Math.floor(i);
  const hi = Math.ceil(i);
  return s[lo] * (1 - (i - lo)) + s[hi] * (i - lo);
}

function gini(values: number[]): number {
  const xs = values.map((v) => Math.max(0, v)).sort((a, b) => a - b);
  const n = xs.length;
  const sum = xs.reduce((a, b) => a + b, 0);
  if (!n || !sum) return 0;
  let acc = 0;
  for (let i = 0; i < n; i += 1) acc += (i + 1) * xs[i];
  return (2 * acc) / (n * sum) - (n + 1) / n;
}

function piecewise(x: number, pts: [number, number][]): number {
  if (x <= pts[0][0]) {
    if (pts[0][0] <= 0) return pts[0][1];
    return Math.max(0, (pts[0][1] * x) / pts[0][0]);
  }
  if (x >= pts[pts.length - 1][0]) return pts[pts.length - 1][1];
  for (let i = 0; i < pts.length - 1; i += 1) {
    const [x0, y0] = pts[i];
    const [x1, y1] = pts[i + 1];
    if (x >= x0 && x <= x1) return y0 + ((x - x0) / (x1 - x0)) * (y1 - y0);
  }
  return pts[pts.length - 1][1];
}

function gearCurve(gs: number): number {
  return piecewise(gs, [
    [0, 0],
    [2500, 4],
    [3500, 10],
    [4500, 28],
    [5500, 52],
    [6500, 72],
    [7500, 88],
    [8500, 100],
  ]);
}

function progressionCurve(perWeek: number): number {
  return piecewise(perWeek, [
    [-10, 18],
    [0, 42],
    [40, 64],
    [90, 80],
    [150, 92],
    [240, 100],
  ]);
}

function paceCurve(perWeek: number): number {
  return piecewise(perWeek, [
    [-80, 12],
    [0, 48],
    [30, 78],
    [80, 94],
    [150, 100],
    [220, 86],
  ]);
}

export function parseStamp(value: string | null): number | null {
  if (!value) return null;
  const t = Date.parse(value);
  return Number.isFinite(t) ? t : null;
}

function amsterdamDay(unixSeconds: number): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Europe/Amsterdam",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(unixSeconds * 1000));
}

function weekLabel(ms: number): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Amsterdam",
    day: "numeric",
    month: "short",
  }).format(new Date(ms));
}

/**
 * Persistent gear path. Temporary unequips are removed; a loss that stays
 * down is kept.
 */
export function persistentSeries(
  events: { at: number; from: number; to: number }[],
  live: { at: number; gs: number } | null,
): { series: SeriesPoint[]; dropsIgnored: number; confirmedLoss: boolean } {
  const pts: (SeriesPoint & { source: "hist" | "live" })[] = [];
  const ordered = [...events].sort((a, b) => a.at - b.at);
  if (ordered.length) {
    pts.push({ t: ordered[0].at - 1000, gs: ordered[0].from, source: "hist" });
    for (const ev of ordered) pts.push({ t: ev.at, gs: ev.to, source: "hist" });
  }
  if (live && (!pts.length || Math.abs(pts[pts.length - 1].gs - live.gs) > 1)) {
    pts.push({ t: live.at, gs: live.gs, source: "live" });
  }
  if (!pts.length) return { series: [], dropsIgnored: 0, confirmedLoss: false };

  const kept: SeriesPoint[] = [{ t: pts[0].t, gs: pts[0].gs }];
  let dropsIgnored = 0;
  let confirmedLoss = false;
  let i = 1;
  while (i < pts.length) {
    const point = pts[i];
    const prev = kept[kept.length - 1].gs;
    if (point.gs >= prev - 40) {
      kept.push({ t: point.t, gs: point.gs });
      i += 1;
      continue;
    }
    let recover = -1;
    for (let j = i + 1; j < pts.length; j += 1) {
      if (pts[j].t - point.t > 14 * DAY_MS) break;
      if (pts[j].gs >= prev * 0.97 || pts[j].gs >= prev - 150) {
        recover = j;
        break;
      }
    }
    if (recover >= 0) {
      dropsIgnored += recover - i;
      i = recover;
      continue;
    }
    // A steep drop that exists only as the live snapshot, with no logged gear
    // change behind it, is an unequip at the moment of sighting.
    if (point.source === "live" && point.gs < prev * 0.85) {
      dropsIgnored += 1;
      break;
    }
    confirmedLoss = true;
    kept.push({ t: point.t, gs: point.gs });
    i += 1;
  }
  return { series: kept, dropsIgnored, confirmedLoss };
}

function buildMember(row: PlayerRow, gear: GearEvent[], pings: Ping[], homes: HomeRow[]): WorkingMember {
  const events = gear
    .map((g) => ({ at: parseStamp(g.at) ?? 0, from: g.from, to: g.to }))
    .filter((g) => g.at > 0);
  const lastSeen = parseStamp(row.lastSeen);
  const live =
    row.gearScore != null && lastSeen != null ? { at: lastSeen, gs: row.gearScore } : null;
  const { series, dropsIgnored, confirmedLoss } = persistentSeries(events, live);
  const days = new Set<string>();
  for (const ping of pings) {
    days.add(amsterdamDay(ping.start));
    if (ping.end !== ping.start) days.add(amsterdamDay(ping.end));
  }
  let weeklyRate: number | null = null;
  if (series.length >= 2) {
    const net = series[series.length - 1].gs - series[0].gs;
    let spanDays = (series[series.length - 1].t - series[0].t) / DAY_MS;
    if (spanDays < 3) spanDays = 7;
    weeklyRate = (net / spanDays) * 7;
  }
  const persistentGear = series.length ? series[series.length - 1].gs : (row.gearScore ?? 0);
  const ownHomes = homes.filter((h) => h.name === row.name);
  return {
    name: row.name,
    family: row.family,
    className: row.className,
    faction: row.faction,
    side: row.side,
    level: row.level,
    ancestral: row.ancestral,
    liveGear: row.gearScore,
    firstSeen: parseStamp(row.firstSeen),
    lastSeen,
    land: row.land,
    gear: events,
    pings,
    homes: ownHomes,
    series,
    dropsIgnored,
    confirmedLoss,
    activeDays: days.size,
    weeklyRate,
    persistentGear,
    plotSize: ownHomes.reduce((s, h) => s + h.size, 0),
    plotCount: ownHomes.length,
    listedGuild: row.guild ?? null,
    latestExportSeen: 0,
    onRoll: false,
    leftGuild: false,
    leftNote: null,
    gearedUp: false,
    hopper: false,
    weight: 0,
    mentor: false,
    poached: false,
  };
}

function mergeDumps(dumps: GuildDump[]): WorkingGuild[] {
  const grouped = new Map<string, GuildDump[]>();
  for (const dump of dumps) {
    const key = dump.guild.trim();
    const list = grouped.get(key) ?? [];
    list.push(dump);
    grouped.set(key, list);
  }
  const guilds: WorkingGuild[] = [];
  for (const [guild, list] of grouped) {
    const ordered = [...list].sort((a, b) => Date.parse(a.exportedAt) - Date.parse(b.exportedAt));
    const gearBy = new Map<string, GearEvent[]>();
    const pingBy = new Map<string, Ping[]>();
    const homeBy = new Map<string, HomeRow[]>();
    const rows = new Map<string, PlayerRow>();
    const latestExportByName = new Map<string, number>();
    let newestExport = 0;
    for (const dump of ordered) {
      const exported = Date.parse(dump.exportedAt);
      if (Number.isFinite(exported)) newestExport = Math.max(newestExport, exported);
      for (const g of dump.gear) gearBy.set(g.name.toLowerCase(), dedupeGear([...(gearBy.get(g.name.toLowerCase()) ?? []), g]));
      for (const p of dump.pings) pingBy.set(p.name.toLowerCase(), dedupePings([...(pingBy.get(p.name.toLowerCase()) ?? []), p]));
      for (const h of dump.homes) homeBy.set(h.name.toLowerCase(), dedupeHomes([...(homeBy.get(h.name.toLowerCase()) ?? []), h]));
      for (const row of dump.players) {
        const key = row.name.toLowerCase();
        rows.set(key, row);
        if (Number.isFinite(exported)) latestExportByName.set(key, exported);
      }
    }
    const members = [...rows.entries()].map(([key, row]) => {
      const member = buildMember(row, gearBy.get(key) ?? [], pingBy.get(key) ?? [], homeBy.get(key) ?? []);
      member.latestExportSeen = latestExportByName.get(key) ?? 0;
      if (ordered.length > 1 && member.latestExportSeen < newestExport) {
        member.leftGuild = true;
        member.leftNote = "missing from the later guild export";
      }
      if (member.listedGuild && member.listedGuild.trim() !== guild) {
        member.leftGuild = true;
        member.leftNote = `listed in ${member.listedGuild}`;
      }
      return member;
    });
    const side = mode(members.map((m) => m.side).filter((s): s is string => !!s));
    const exportedAt = Math.max(...ordered.map((d) => Date.parse(d.exportedAt)));
    guilds.push({
      guild,
      side,
      exportedAt,
      logCount: ordered.length,
      members,
      trackedLand: ordered.some((dump) => dump.homes.length > 0),
      gearUps: 0,
      gearDepartures: 0,
      hopperShare: 0,
      hoppers: 0,
      poaches: 0,
    });
  }
  return guilds;
}

function dedupeGear(events: GearEvent[]): GearEvent[] {
  const seen = new Set<string>();
  const out: GearEvent[] = [];
  for (const g of events) {
    const key = `${g.at}|${g.from}|${g.to}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(g);
  }
  return out;
}

function dedupePings(pings: Ping[]): Ping[] {
  const seen = new Set<string>();
  const out: Ping[] = [];
  for (const p of pings) {
    const key = `${p.start}|${p.end}`;
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(p);
  }
  return out;
}

function dedupeHomes(homes: HomeRow[]): HomeRow[] {
  const map = new Map<string, HomeRow>();
  for (const h of homes) {
    map.set(String(h.id), h);
  }
  return [...map.values()];
}

function mode(values: string[]): string | null {
  const counts = new Map<string, number>();
  for (const v of values) counts.set(v, (counts.get(v) ?? 0) + 1);
  return [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? null;
}

function memberLastActivity(member: WorkingMember): number | null {
  const times: number[] = [];
  if (member.lastSeen) times.push(member.lastSeen);
  for (const ping of member.pings) times.push(ping.end * 1000);
  for (const event of member.gear) times.push(event.at);
  return times.length ? Math.max(...times) : null;
}

type GuildShape = { p25: number; median: number; cohesion: number };

function stillListed(member: WorkingMember, guildName: string, newestExport: number): boolean {
  if (member.listedGuild && member.listedGuild.trim() !== guildName) return false;
  if (newestExport > 0 && member.latestExportSeen > 0 && member.latestExportSeen < newestExport) return false;
  return true;
}

function memberWeight(member: WorkingMember, exportedAt: number, medianDays: number): number {
  const last = memberLastActivity(member);
  if (last == null) return 0;
  const unseenDays = (exportedAt - last) / DAY_MS;
  if (unseenDays >= RECENT_DAYS) return 0;
  const recency = 1 - unseenDays / RECENT_DAYS;
  const activity = medianDays > 0 ? clamp(member.activeDays / medianDays, 0, 1) : 1;
  return recency * (0.35 + 0.65 * activity);
}

function annotateRoster(guilds: WorkingGuild[]) {
  const best = new Map<string, { guild: string; last: number }>();
  const seenIn = new Map<string, Set<string>>();
  for (const guild of guilds) {
    for (const member of guild.members) {
      const last = memberLastActivity(member) ?? 0;
      const key = member.name.toLowerCase();
      const current = best.get(key);
      if (!current || last > current.last) best.set(key, { guild: guild.guild, last });
      const guildsForName = seenIn.get(key) ?? new Set<string>();
      guildsForName.add(guild.guild);
      seenIn.set(key, guildsForName);
    }
  }
  const shapes = new Map<string, GuildShape>();
  for (const guild of guilds) {
    const newest = Math.max(0, ...guild.members.map((member) => member.latestExportSeen));
    const activeDays = guild.members
      .filter((member) => stillListed(member, guild.guild, newest) && member.activeDays > 0)
      .map((member) => member.activeDays);
    const medianDays = activeDays.length ? median(activeDays) : 0;
    let hoppers = 0;
    let ups = 0;
    for (const member of guild.members) {
      const key = member.name.toLowerCase();
      const net = member.series.length >= 2 ? member.series[member.series.length - 1].gs - member.series[0].gs : 0;
      member.gearedUp = net >= GEAR_UP_GAIN;
      if (member.gearedUp) ups += 1;
      member.hopper = (seenIn.get(key)?.size ?? 0) > 1;
      if (member.hopper) hoppers += 1;
      const listed = stillListed(member, guild.guild, newest);
      member.weight = listed ? memberWeight(member, guild.exportedAt, medianDays) : 0;
      member.onRoll = member.weight > 0;
      const home = best.get(key);
      const stillHere = !home || home.guild === guild.guild || home.last <= (memberLastActivity(member) ?? 0);
      member.mentor =
        member.weight >= 0.55 &&
        member.persistentGear >= 6000 &&
        (medianDays === 0 || member.activeDays >= medianDays * 0.85) &&
        stillHere;
    }
    shapes.set(guild.guild, guildShape(guild.members));
    guild.gearUps = ups;
    guild.hoppers = hoppers;
    guild.hopperShare = membersShare(hoppers, guild.members.length);
  }
  for (const guild of guilds) {
    const origin = shapes.get(guild.guild) ?? { p25: 0, median: 0, cohesion: 0 };
    let poaches = 0;
    for (const member of guild.members) {
      member.poached = false;
      if (!member.hopper || !member.gearedUp) continue;
      const home = best.get(member.name.toLowerCase());
      const last = memberLastActivity(member) ?? 0;
      if (!home || home.guild === guild.guild || home.last <= last) continue;
      const destination = shapes.get(home.guild) ?? { p25: 0, median: 0, cohesion: 0 };
      const stronger = destination.p25 >= origin.p25 + 150 || destination.median >= origin.median + 200;
      const organized = destination.cohesion >= origin.cohesion + 0.06 && destination.median >= origin.median - 300;
      if (stronger || organized) {
        member.poached = true;
        member.leftGuild = true;
        member.leftNote = `geared up and moved to ${home.guild}`;
        poaches += 1;
      }
    }
    guild.poaches = poaches;
    guild.gearDepartures = poaches;
  }
}

function guildShape(members: WorkingMember[]): GuildShape {
  const weighted = members.filter((member) => member.weight > 0).map((member) => ({ v: member.persistentGear, w: member.weight }));
  const p25 = weightedPercentile(weighted, 0.25);
  const mid = weightedPercentile(weighted, 0.5);
  const p10 = weightedPercentile(weighted, 0.1);
  const p90 = weightedPercentile(weighted, 0.9);
  const span = mid > 0 ? (p90 - p10) / mid : 1;
  const cohesion = weighted.length ? 0.6 * clamp(mid > 0 ? p25 / mid : 0, 0, 1) + 0.4 * clamp(1 - span, 0, 1) : 0;
  return { p25, median: mid, cohesion };
}

function weightedPercentile(rows: { v: number; w: number }[], q: number): number {
  const ordered = rows.filter((row) => row.w > 0).sort((a, b) => a.v - b.v);
  const total = ordered.reduce((sum, row) => sum + row.w, 0);
  if (!total || !ordered.length) return 0;
  let covered = 0;
  const target = q * total;
  for (const row of ordered) {
    covered += row.w;
    if (covered >= target) return row.v;
  }
  return ordered[ordered.length - 1].v;
}

function membersShare(count: number, roster: number): number {
  return roster > 0 ? count / roster : 0;
}

function hopperCut(share: number): number {
  return 32 * clamp(share, 0, 1);
}

function familyIndex(guilds: WorkingGuild[]): Map<string, Map<string, number>> {
  const index = new Map<string, Map<string, number>>();
  for (const g of guilds) {
    for (const m of g.members) {
      if (m.weight <= 0 || !m.family) continue;
      const row = index.get(m.family) ?? new Map<string, number>();
      row.set(g.guild, (row.get(g.guild) ?? 0) + 1);
      index.set(m.family, row);
    }
  }
  return index;
}

function plotWeight(home: HomeRow, exportedAt: number): number {
  let w = home.size;
  if (home.newPlayerZone) w *= 0.25;
  if (home.forSale) w *= 0.35;
  else if (home.protectedUntil != null && home.protectedUntil * 1000 > exportedAt) w *= 1.08;
  return w;
}

function linreg(ys: number[]): { slope: number; residualStd: number; mean: number } {
  const n = ys.length;
  let sx = 0;
  let sy = 0;
  let sxx = 0;
  let sxy = 0;
  for (let i = 0; i < n; i += 1) {
    sx += i;
    sy += ys[i];
    sxx += i * i;
    sxy += i * ys[i];
  }
  const denom = n * sxx - sx * sx;
  const slope = denom === 0 ? 0 : (n * sxy - sx * sy) / denom;
  const intercept = (sy - slope * sx) / n;
  let rss = 0;
  for (let i = 0; i < n; i += 1) {
    const e = ys[i] - (intercept + slope * i);
    rss += e * e;
  }
  return { slope, residualStd: Math.sqrt(rss / n), mean: sy / n };
}

function regradeStats(members: WorkingMember[]): { up: number; down: number } {
  let up = 0;
  let down = 0;
  for (const m of members) {
    const ev = [...m.gear].sort((a, b) => a.at - b.at);
    for (let i = 0; i < ev.length; i += 1) {
      const d = ev[i].to - ev[i].from;
      const burst = ev.some(
        (other, j) => j !== i && Math.abs(other.at - ev[i].at) <= 2 * 60 * 60 * 1000 && Math.abs(other.to - other.from) >= 400,
      );
      if (burst || Math.abs(d) >= 400) continue;
      if (d >= 40 && d <= 200) up += 1;
      if (d <= -40 && d >= -200) down += 1;
    }
  }
  return { up, down };
}

function gearAt(member: WorkingMember, t: number): number | null {
  if (!member.series.length || member.series[0].t > t) return null;
  let gs = member.series[0].gs;
  for (const point of member.series) {
    if (point.t <= t) gs = point.gs;
    else break;
  }
  return gs;
}

function weeklySeries(members: WorkingMember[]): { weeks: WeekPoint[]; medians: number[] } {
  const stamps: number[] = [];
  for (const m of members) {
    for (const p of m.series) stamps.push(p.t);
  }
  if (stamps.length < 2) return { weeks: [], medians: [] };
  const start = Math.min(...stamps);
  const end = Math.max(...stamps);
  const span = Math.max(1, end - start);
  // Follow people already known early. A member first sighted late would
  // otherwise walk into the median and look like a gear spike.
  const cohort = members.filter((m) => m.series.length && m.series[0].t <= start + span * 0.45);
  const tracked = cohort.length >= 5 ? cohort : members.filter((m) => m.series.length);
  const weeks: WeekPoint[] = [];
  const medians: number[] = [];
  const count = Math.max(1, Math.ceil(span / WEEK_MS));
  for (let w = 0; w < count; w += 1) {
    const t = Math.min(end, start + (w + 1) * WEEK_MS - 1);
    const values: number[] = [];
    for (const m of tracked) {
      const gs = gearAt(m, t);
      if (gs != null) values.push(gs);
    }
    const needed = Math.max(3, Math.ceil(tracked.length * 0.5));
    if (values.length < needed) continue;
    const med = median(values);
    medians.push(med);
    weeks.push({ label: weekLabel(start + w * WEEK_MS), medianGear: Math.round(med), measured: values.length });
  }
  return { weeks, medians };
}

function blendThin(value: number, confidence: number, neutral = 58): number {
  const c = clamp(confidence, 0, 1);
  return value * c + neutral * (1 - c);
}

function round1(n: number): number {
  return Math.round(n * 10) / 10;
}

function scoreGuild(
  guild: WorkingGuild,
  families: Map<string, Map<string, number>>,
  weights: Weights,
  notes: string[],
): GuildScore {
  const members = guild.members;
  const pool = members.filter((m) => m.weight > 0);
  const weighted = pool.map((m) => ({ v: m.persistentGear, w: m.weight }));
  const presence = weighted.reduce((sum, row) => sum + row.w, 0);
  const meanGear = presence ? weighted.reduce((sum, row) => sum + row.v * row.w, 0) / presence : 0;
  const p10 = weightedPercentile(weighted, 0.1);
  const p25 = weightedPercentile(weighted, 0.25);
  const p50 = weightedPercentile(weighted, 0.5);
  const p90 = weightedPercentile(weighted, 0.9);
  const mentors = pool.filter((m) => m.mentor);
  const mentorGear = mentors.length ? mentors.reduce((sum, m) => sum + m.persistentGear, 0) / mentors.length : p50;
  const gearValue = pool.length ? 0.6 * gearCurve(p25) + 0.25 * gearCurve(p50) + 0.15 * gearCurve(mentorGear) : 0;

  const fighters = presence;
  const depth = pool.filter((m) => m.persistentGear >= 5500).reduce((sum, m) => sum + m.weight, 0);
  const numbersValue = 100 * (0.45 * (1 - Math.exp(-fighters / 5.5)) + 0.55 * (1 - Math.exp(-depth / 4.5)));

  const span = p50 > 0 ? (p90 - p10) / p50 : 1;
  const cohesion = pool.length ? 0.6 * clamp(p50 > 0 ? p25 / p50 : 0, 0, 1) + 0.4 * clamp(1 - span, 0, 1) : 0;
  const spreadValue = 100 * clamp(cohesion, 0, 1);

  const rated = pool.filter((m) => m.weeklyRate != null && m.weight >= 0.35);
  const rates = rated.map((m) => m.weeklyRate as number);
  const medianRate = rated.length ? weightedPercentile(rated.map((m) => ({ v: m.weeklyRate as number, w: m.weight })), 0.5) : 0;
  const progRaw = rates.length ? progressionCurve(medianRate) : 50;
  const progConf = rates.length >= 8 ? 1 : rates.length >= 4 ? 0.7 : rates.length > 0 ? 0.35 : 0;
  let progressionValue = blendThin(progRaw, progConf, 50);
  if (p25 > 0 && p25 < 4200) {
    const stall = clamp((4200 - p25) / 1200, 0, 1);
    progressionValue *= 1 - 0.6 * stall;
  }
  const mentorRates = mentors.map((m) => m.weeklyRate).filter((rate): rate is number => rate != null);
  if (mentorRates.length) {
    progressionValue = 0.65 * progressionValue + 0.35 * progressionCurve(median(mentorRates));
  }
  const dropsIgnored = pool.reduce((s, m) => s + m.dropsIgnored, 0);

  const dayCounts = pool.map((m) => m.activeDays);
  const gi = gini(dayCounts);
  const positive = dayCounts.filter((d) => d > 0);
  const dayMed = positive.length ? median(positive) : 0;
  const benchLine = Math.max(1, dayMed * 0.5);
  const bench = dayCounts.filter((d) => d >= benchLine).length / (dayCounts.length || 1);
  const maxDays = dayCounts.length ? Math.max(...dayCounts) : 0;
  const loyConf = clamp((maxDays - 2) / 6, 0, 1);
  const loyaltyRaw = 100 * (0.5 * (1 - gi) + 0.5 * bench);
  const activityValue = pool.length ? blendThin(loyaltyRaw, loyConf, 58) : 58;
  const ups = guild.gearUps;
  const poachRate = ups > 0 ? guild.poaches / ups : 0;
  const poachScore = ups > 0 ? 100 * (1 - poachRate) : 72;
  const retained = ups >= 4 ? poachScore : blendThin(poachScore, ups / 4, 72);
  const mentorMass = presence ? mentors.reduce((sum, m) => sum + m.weight, 0) / presence : 0;
  const loyaltyValue = clamp(0.55 * activityValue + 0.45 * retained - hopperCut(guild.hopperShare) + 10 * mentorMass, 0, 100);

  const { weeks, medians } = weeklySeries(pool);
  let stabilityValue = 58;
  let slope = 0;
  let residual = 0;
  let spiked = false;
  if (medians.length >= 3) {
    const fit = linreg(medians);
    slope = fit.slope;
    residual = fit.residualStd;
    const smooth = clamp(1 - residual / 450, 0, 1);
    let pace = slope < 0 ? paceCurve(slope) : 90;
    const deltas: number[] = [];
    for (let i = 1; i < medians.length; i += 1) deltas.push(medians[i] - medians[i - 1]);
    const rise = deltas.filter((d) => d > 0).reduce((a, b) => a + b, 0);
    const biggest = deltas.reduce((a, b) => Math.max(a, b), 0);
    if (rise > 50 && biggest > 0.55 * rise) {
      spiked = true;
      pace *= 0.8;
    }
    stabilityValue = 100 * (0.55 * smooth + 0.45 * (pace / 100));
  }
  stabilityValue = clamp(stabilityValue - hopperCut(guild.hopperShare) + 18 * mentorMass, 0, 100);

  let usable = 0;
  const owners = new Set<string>();
  const regionMap = new Map<string, LandRegion>();
  const homes = pool.flatMap((m) => m.homes);
  const poolNames = new Set(pool.map((m) => m.name));
  if (homes.length) {
    for (const h of homes) {
      usable += plotWeight(h, guild.exportedAt);
      if (!h.forSale && poolNames.has(h.name)) owners.add(h.name);
      const key = h.region ?? "Unknown region";
      const row = regionMap.get(key) ?? { region: key, plots: 0, size: 0, forSale: 0 };
      row.plots += 1;
      row.size += h.size;
      if (h.forSale) row.forSale += 1;
      regionMap.set(key, row);
    }
  } else if (!guild.trackedLand) {
    for (const m of pool) {
      if (m.land && m.land > 0 && poolNames.has(m.name)) {
        usable += m.land;
        owners.add(m.name);
      }
    }
  }
  const mass = 100 * (1 - Math.exp(-usable / 12000));
  const breadth = 100 * Math.min(1, owners.size / (pool.length || 1));
  const landValue = 0.75 * mass + 0.25 * breadth;

  const famCounts = new Map<string, number>();
  for (const m of pool) {
    if (!m.family) continue;
    famCounts.set(m.family, (famCounts.get(m.family) ?? 0) + 1);
  }
  const famMembers = [...famCounts.values()].reduce((a, b) => a + b, 0);
  const largest = famMembers ? Math.max(...famCounts.values()) : 0;
  const dominance = famMembers ? largest / famMembers : 0;
  const variety = famCounts.size ? 1 - Math.exp(-famCounts.size / 10) : 0;
  const domTerm = dominance < 0.35 ? 1 : 1 - (dominance - 0.35) / 0.65;
  let homoWeighted = 0;
  let homoWeight = 0;
  const familyViews: FamilyView[] = [];
  for (const [name, here] of [...famCounts.entries()].sort((a, b) => b[1] - a[1])) {
    const known = families.get(name) ?? new Map([[guild.guild, here]]);
    const total = [...known.values()].reduce((a, b) => a + b, 0) || here;
    homoWeighted += here * (here / total);
    homoWeight += here;
    const elsewhere = [...known.entries()]
      .filter(([g]) => g !== guild.guild)
      .map(([g, count]) => ({ guild: g, count }));
    familyViews.push({ name, here, elsewhere, homogeneity: here / total });
  }
  const homo = homoWeight ? homoWeighted / homoWeight : 0.7;
  const familyValue = 100 * (0.4 * variety + 0.35 * homo + 0.25 * clamp(domTerm, 0, 1));

  const { up, down } = regradeStats(pool);
  const evidence = up + down;
  const rate = (up + 1) / (up + down + 2);
  const regradeRaw = 50 + (rate - 0.5) * 100;
  const regradeValue = evidence >= 8 ? regradeRaw : regradeRaw * (evidence / 8) + 50 * (1 - evidence / 8);

  const raw: Record<ComponentKey, { value: number; detail: string; thin: boolean }> = {
    gear: {
      value: gearValue,
      detail: `Baseline ${Math.round(p25).toLocaleString("en-GB")} · median ${Math.round(p50).toLocaleString("en-GB")} · ${mentors.length} loyal mentors at ${Math.round(mentorGear).toLocaleString("en-GB")}`,
      thin: pool.length < 5,
    },
    numbers: {
      value: numbersValue,
      detail: `${fighters.toFixed(1)} weighted members · ${depth.toFixed(1)} weighted at 5,500+`,
      thin: false,
    },
    spread: {
      value: spreadValue,
      detail: `Middle ${Math.round(p50).toLocaleString("en-GB")} · floor ${Math.round(p25).toLocaleString("en-GB")} · p10–p90 span ${Math.round(p90 - p10).toLocaleString("en-GB")}`,
      thin: pool.length < 5,
    },
    progression: {
      value: progressionValue,
      detail: rates.length
        ? `Median ${medianRate >= 0 ? "+" : ""}${Math.round(medianRate)} GS/week across ${rates.length} measured members · ${dropsIgnored} temporary drops ignored`
        : "No member has two gear readings",
      thin: rates.length < 8,
    },
    loyalty: {
      value: loyaltyValue,
      detail: `${guild.poaches} of ${guild.gearUps} geared players hopped to a stronger or tighter guild · ${guild.hoppers} hoppers · ${mentors.length} mentors · Gini ${gi.toFixed(2)}`,
      thin: loyConf < 0.85,
    },
    stability: {
      value: stabilityValue,
      detail:
        medians.length >= 3
          ? `Median slope ${slope >= 0 ? "+" : ""}${Math.round(slope)} GS/week · residual ±${Math.round(residual)}${spiked ? " · one week holds the rise" : ""} · ${guild.hoppers} guild hoppers`
          : `Fewer than three weeks with a measured median · ${guild.hoppers} guild hoppers`,
      thin: medians.length < 4,
    },
    land: {
      value: landValue,
      detail: `${Math.round(usable).toLocaleString("en-GB")} scored size · ${owners.size} owners`,
      thin: homes.length === 0 && usable === 0,
    },
    family: {
      value: familyValue,
      detail: famCounts.size
        ? `${famCounts.size} families · largest holds ${Math.round(dominance * 100)}% · homogeneity ${Math.round(homo * 100)}%`
        : "No family tags in the log",
      thin: !famCounts.size,
    },
    regrade: {
      value: regradeValue,
      detail: `${up} modest rises · ${down} breaks${evidence < 8 ? " · held near 50 until more rolls show up" : ""}`,
      thin: evidence < 8,
    },
  };

  const weightSum = (Object.values(weights) as number[]).reduce((a, b) => a + b, 0) || 1;
  const components: ComponentScore[] = (Object.keys(raw) as ComponentKey[]).map((key) => {
    const value = clamp(raw[key].value, 0, 100);
    const points = (value * weights[key]) / weightSum;
    return { key, value: round1(value), points: round1(points), detail: raw[key].detail, thin: raw[key].thin };
  });
  const power = round1(components.reduce((s, c) => s + c.points, 0));

  const bins: { label: string; count: number }[] = [];
  for (let edge = 0; edge < 9000; edge += 1000) {
    const count = pool.filter((m) => m.persistentGear >= edge && m.persistentGear < edge + 1000).length;
    bins.push({ label: `${(edge / 1000).toFixed(1)}k`, count });
  }

  const memberViews: MemberView[] = members
    .map((m) => ({
      name: m.name,
      family: m.family,
      className: m.className,
      faction: m.faction,
      level: m.level,
      ancestral: m.ancestral,
      liveGear: m.liveGear,
      persistentGear: Math.round(m.persistentGear),
      combatant: m.onRoll,
      gearedThenLeft: m.poached,
      hopper: m.hopper,
      mentor: m.mentor,
      activeDays: m.activeDays,
      weeklyRate: m.weeklyRate == null ? null : Math.round(m.weeklyRate),
      dropsIgnored: m.dropsIgnored,
      confirmedLoss: m.confirmedLoss,
      plotSize: m.plotSize,
      plotCount: m.plotCount,
    }))
    .sort((a, b) => b.persistentGear - a.persistentGear);

  return {
    guild: guild.guild,
    side: guild.side,
    exportedAt: new Date(guild.exportedAt).toISOString(),
    logCount: guild.logCount,
    roster: members.length,
    combatants: pool.length,
    fighters,
    depth,
    meanGear: Math.round(meanGear),
    medianGear: Math.round(p50),
    floorGear: Math.round(p25),
    ceilGear: Math.round(p90),
    power,
    components,
    members: memberViews,
    families: familyViews,
    regions: [...regionMap.values()].sort((a, b) => b.size - a.size),
    weeks,
    notes,
    gearBins: bins,
  };
}

function cloneGuild(guild: WorkingGuild): WorkingGuild {
  return {
    ...guild,
    members: guild.members.map((m) => ({
      ...m,
      series: m.series.map((p) => ({ ...p })),
      gear: m.gear.map((g) => ({ ...g })),
      pings: m.pings.map((p) => ({ ...p })),
      homes: m.homes.map((h) => ({ ...h })),
    })),
  };
}

function projectRate(m: WorkingMember, weeks: number, minPct: number, maxPct: number) {
  const base = m.persistentGear;
  const delta = (m.weeklyRate ?? 0) * weeks;
  const clamped = clamp(delta, (base * minPct) / 100, (base * maxPct) / 100);
  m.persistentGear = Math.max(0, Math.round(base + clamped));
  m.liveGear = m.persistentGear;
}

function applyScenario(guild: WorkingGuild, scenario: ScenarioId): { guild: WorkingGuild; notes: string[] } {
  if (scenario === "current") {
    return {
      guild,
      notes: ["Measured index. No projection. Temporary gear dips are already out of the persistent series."],
    };
  }
  const next = cloneGuild(guild);
  if (scenario === "dire") {
    const days = next.members.map((m) => m.activeDays);
    const maxDays = days.length ? Math.max(...days) : 0;
    let removed = 0;
    if (maxDays >= 4 && next.members.length > 3) {
      const line = percentile(days, 0.4);
      const kept = next.members.filter((m) => m.activeDays >= line && m.activeDays > 0);
      removed = next.members.length - kept.length;
      if (kept.length >= 3) next.members = kept;
      else removed = 0;
    }
    for (const m of next.members) {
      m.persistentGear = Math.max(0, Math.round(m.persistentGear * 0.98));
      m.liveGear = m.persistentGear;
      m.weeklyRate = Math.min(0, m.weeklyRate ?? 0);
      m.homes = m.homes.filter((h) => !h.forSale).map((h) => ({ ...h, size: Math.round(h.size * 0.85), protectedUntil: null }));
      m.plotSize = m.homes.reduce((s, h) => s + h.size, 0);
      m.plotCount = m.homes.length;
    }
    return {
      guild: next,
      notes: [
        removed
          ? `${removed} members under the guild's own 40th percentile of active days are treated as gone.`
          : "The activity log is too thin to drop a fringe, so the whole roster stays and only the gear and land shocks apply.",
        "Remaining persistent gearscore is cut 2%, and no further progression is credited.",
        "Plots for sale are lost. Held plots are scored 15% smaller, with protection gone.",
      ],
    };
  }
  if (scenario === "stable") {
    for (const m of next.members) projectRate(m, 4, -3, 5);
    return {
      guild: next,
      notes: [
        "Each measured member keeps their own persistent weekly rate for 28 days.",
        "The move is clamped between −3% and +5% of their current persistent gearscore.",
        "Roster, activity shape, and land stay as logged.",
      ],
    };
  }
  const days = next.members.map((m) => m.activeDays).filter((d) => d > 0);
  const med = days.length ? median(days) : 0;
  for (const m of next.members) {
    projectRate(m, 4 * 1.25, 0, 8);
    if (med > 0 && m.activeDays < med) m.activeDays = med;
    m.homes = m.homes.map((h) => (h.forSale ? h : { ...h, size: Math.round(h.size * 1.1) }));
    m.plotSize = m.homes.reduce((s, h) => s + h.size, 0);
  }
  return {
    guild: next,
    notes: [
      "Personal gear rates run for 28 days at 1.25×, clamped between 0% and +8%.",
      "Members under the guild's own median active days are brought up to that median. No new recruits are invented.",
      "Plots that are not for sale are scored 10% larger.",
    ],
  };
}

export function scoreDumps(dumps: GuildDump[], weights: Weights = DEFAULT_WEIGHTS): ScenarioBundle[] {
  const base = mergeDumps(dumps);
  annotateRoster(base);
  const bundles: ScenarioBundle[] = [];
  const scenarios: ScenarioId[] = ["current", "dire", "stable", "prosperity"];
  for (const guild of base) {
    const scored = {} as ScenarioBundle;
    for (const scenario of scenarios) {
      const applied = base.map((g) => (g.guild === guild.guild ? applyScenario(g, scenario).guild : g));
      const notes = applyScenario(guild, scenario).notes;
      const families = familyIndex(applied);
      const working = applied.find((g) => g.guild === guild.guild)!;
      scored[scenario] = scoreGuild(working, families, weights, notes);
    }
    bundles.push(scored);
  }
  bundles.sort((a, b) => b.current.power - a.current.power);
  return bundles;
}

export function sortBundles(bundles: ScenarioBundle[], scenario: ScenarioId): ScenarioBundle[] {
  return [...bundles].sort((a, b) => b[scenario].power - a[scenario].power || b.current.power - a.current.power);
}
