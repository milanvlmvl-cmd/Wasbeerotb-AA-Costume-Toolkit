import { describe, expect, it } from "vitest";
import { SEED_DUMPS } from "../src/data/seed";
import { parsePlayerDbSql } from "../src/lib/parseSql";
import { persistentSeries, scoreDumps } from "../src/lib/score";
import type { GuildDump, PlayerRow } from "../src/lib/types";

function person(guild: string, name: string): PlayerRow {
  return {
    name,
    guild,
    family: null,
    faction: null,
    side: "West",
    className: "Darkrunner",
    gearScore: 5000,
    firstSeen: "2026-11-20T00:00:00Z",
    lastSeen: "2026-12-03T00:00:00Z",
    level: 55,
    ancestral: 7,
    land: null,
  };
}

function guildOf(guild: string, names: string[]): GuildDump {
  return {
    filename: `${guild}.sql`,
    guild,
    exportedAt: "2026-12-04T10:00:00Z",
    players: names.map((name) => person(guild, name)),
    gear: [],
    pings: names.map((name, index) => ({ name, start: 1795000000 + index, end: 1796000000 })),
    homes: [],
  };
}

const FIXTURE = `
-- PlayerDB export: the members of Sample Guild, 2026-12-04 10:00:00
INSERT INTO \`players\` (\`id\`, \`name\`, \`guild\`, \`family\`, \`faction\`, \`side\`, \`class\`, \`gear_score\`, \`first_seen\`, \`last_seen\`, \`level\`, \`ancestral_level\`, \`history_count\`, \`land\`) VALUES
(1, 'Ada', 'Sample Guild', 'Ada''s Family', 'Crescent Throne', 'West', 'Darkrunner', 5000, '2026-10-07 13:10:24', '2026-12-01 00:00:00', 55, 7, 2, 256),
(2, 'Bea', 'Sample Guild', NULL, 'Crescent Throne', 'West', 'Ranger', 1200, '2026-12-01 00:00:00', '2026-12-01 01:00:00', 1, 0, 0, NULL);

INSERT INTO \`history\` (\`id\`, \`playerid\`, \`changetype\`, \`oldvalue\`, \`newvalue\`, \`changed_at\`) VALUES
(1, 1, 'gear_score', '6000', '4200', '2026-11-01 00:00:00'),
(2, 1, 'gear_score', '4200', '6100', '2026-11-02 00:00:00');

INSERT INTO \`player_loginpings\` (\`id\`, \`playerid\`, \`firstseen\`, \`lastseen\`) VALUES
(1, 1, 1790000000, 1790001000);
INSERT INTO \`player_loginpings\` (\`id\`, \`playerid\`, \`firstseen\`, \`lastseen\`) VALUES
(2, 1, 1792000000, 1792001000);

INSERT INTO \`homes\` (\`id\`, \`playerid\`, \`deg_long\`, \`min_long\`, \`sec_long\`, \`longitude\`, \`deg_lat\`, \`min_lat\`, \`sec_lat\`, \`latitude\`, \`lat\`, \`lon\`, \`buildingname\`, \`buildingtype\`, \`buildingsize\`, \`region\`, \`lastupdate\`, \`firstseen\`, \`protecteduntil\`, \`protectedcheckedat\`, \`forsaleprice\`, \`forsaleat\`, \`forsalesince\`, \`newPlayerZone\`, \`imageBlob\`) VALUES
(9, 1, 1, 2, 3, 'W', 4, 5, 6, 'S', '1.0', '2.0', 'Solar Scarecrow Garden', 1, 256, 'Dewstone Plains', 1790000000, 1790000000, NULL, NULL, NULL, NULL, NULL, 0, NULL);
`;

describe("parser", () => {
  it("reads a guild export, including a split ping insert and an escaped family name", () => {
    const dump = parsePlayerDbSql(FIXTURE, "sample.sql");
    expect(dump.guild).toBe("Sample Guild");
    expect(dump.players).toHaveLength(2);
    expect(dump.players[0].family).toBe("Ada's Family");
    expect(dump.gear).toHaveLength(2);
    expect(dump.pings).toHaveLength(2);
    expect(dump.homes[0].size).toBe(256);
    expect(dump.homes[0].region).toBe("Dewstone Plains");
  });

  it("rejects a file that is not a roster export", () => {
    expect(() => parsePlayerDbSql("SELECT 1;", "nope.sql")).toThrow(/players table/);
  });
});

describe("persistent gear", () => {
  it("ignores a drop that recovers inside two weeks", () => {
    const t = Date.parse("2026-11-01T00:00:00Z");
    const result = persistentSeries(
      [
        { at: t, from: 6000, to: 4200 },
        { at: t + 86_400_000, from: 4200, to: 6100 },
      ],
      { at: t + 20 * 86_400_000, gs: 5000 },
    );
    expect(result.series.at(-1)?.gs).toBe(6100);
    expect(result.dropsIgnored).toBeGreaterThan(0);
    expect(result.confirmedLoss).toBe(false);
  });

  it("keeps a drop the log itself recorded and never recovered", () => {
    const t = Date.parse("2026-11-01T00:00:00Z");
    const result = persistentSeries([{ at: t, from: 6000, to: 5100 }], { at: t + 20 * 86_400_000, gs: 5100 });
    expect(result.series.at(-1)?.gs).toBe(5100);
    expect(result.confirmedLoss).toBe(true);
  });
});

describe("seeded guilds", () => {
  const bundles = scoreDumps(SEED_DUMPS);
  const byName = new Map(bundles.map((bundle) => [bundle.current.guild, bundle]));

  it("merges the two Citron Meuh exports into one roster", () => {
    expect(bundles).toHaveLength(8);
    const citron = byName.get("Citron Meuh");
    expect(citron?.current.logCount).toBe(2);
    expect(citron?.current.roster).toBe(41);
  });

  it("ranks geared numbers and land above a thin squad", () => {
    expect(bundles.map((bundle) => bundle.current.guild)).toEqual([
      "RACISM FAN CLUB",
      "Fallen Heroes",
      "Citron Meuh",
      "Tell No Tales",
      "OnIyHands",
      "RopePlay",
      "REIGN",
      "AFK on Radar",
    ]);
  });

  it("does not score loyalty from raw sighting totals", () => {
    const fallen = byName.get("Fallen Heroes")!.current;
    const reign = byName.get("REIGN")!.current;
    const loyalty = (name: string) => byName.get(name)!.current.components.find((part) => part.key === "loyalty")!;
    expect(loyalty("Fallen Heroes").detail).not.toMatch(/ping/i);
    expect(loyalty("REIGN").detail).not.toMatch(/ping/i);
    expect(fallen.roster).toBeGreaterThan(reign.roster);
  });

  it("treats a family seen in two guilds as split", () => {
    const hands = byName.get("OnIyHands")!.current.families.find((family) => family.name === "Emioxys Family");
    expect(hands?.elsewhere.some((other) => other.guild === "Tell No Tales")).toBe(true);
  });

  it("moves every guild under the three projections without inventing a roster", () => {
    for (const bundle of bundles) {
      expect(bundle.dire.power).toBeLessThanOrEqual(bundle.current.power);
      if (bundle.current.roster >= 15) expect(bundle.dire.power).toBeLessThan(bundle.current.power);
      expect(bundle.prosperity.power).toBeGreaterThanOrEqual(bundle.current.power - 0.2);
      expect(bundle.stable.roster).toBe(bundle.current.roster);
      expect(bundle.prosperity.roster).toBe(bundle.current.roster);
      expect(bundle.dire.roster).toBeLessThanOrEqual(bundle.current.roster);
    }
  });
});

describe("land rules", () => {
  const dump: GuildDump = {
    filename: "sale.sql",
    guild: "Sale Only",
    exportedAt: "2026-12-04T10:00:00Z",
    players: [
      {
        name: "Holder",
        guild: "Sale Only",
        family: null,
        faction: null,
        side: "West",
        className: "Darkrunner",
        gearScore: 6000,
        firstSeen: "2026-10-01T00:00:00Z",
        lastSeen: "2026-12-01T00:00:00Z",
        level: 55,
        ancestral: 7,
        land: 8000,
      },
      {
        name: "Alt",
        guild: "Sale Only",
        family: null,
        faction: null,
        side: "West",
        className: "Ranger",
        gearScore: 1000,
        firstSeen: "2026-12-01T00:00:00Z",
        lastSeen: "2026-11-01T00:00:00Z",
        level: 1,
        ancestral: 0,
        land: 8000,
      },
    ],
    gear: [],
    pings: [],
    homes: [
      {
        id: 1,
        name: "Alt",
        building: "Cottage",
        size: 8000,
        region: "Halcyona",
        forSale: true,
        salePrice: 1000,
        newPlayerZone: false,
        protectedUntil: null,
      },
    ],
  };

  it("does not put sold plots back from the member land total", () => {
    const [bundle] = scoreDumps([dump]);
    const direStability = bundle.dire.components.find((part) => part.key === "stability")!;
    expect(direStability.detail).toContain("land 0 scored size");
    expect(bundle.dire.regions).toHaveLength(0);
  });

  it("cuts loyalty and stability as more guild hoppers show up", () => {
    const stayed = guildOf("Steady", ["Ada", "Bea", "Cal"]);
    const hopped = guildOf("Steady", ["Ada", "Bea", "Cal"]);
    const other = guildOf("Elsewhere", ["Ada", "Bea"]);
    const alone = scoreDumps([stayed])[0];
    const split = scoreDumps([hopped, other]);
    const home = split.find((bundle) => bundle.current.guild === "Steady")!;
    const loyalty = (bundle: typeof alone) => bundle.current.components.find((part) => part.key === "loyalty")!.value;
    const stability = (bundle: typeof alone) => bundle.current.components.find((part) => part.key === "stability")!.value;
    expect(loyalty(home)).toBeLessThan(loyalty(alone));
    expect(stability(home)).toBeLessThan(stability(alone));
    expect(home.current.members.filter((member) => member.hopper)).toHaveLength(2);
  });

  it("treats a geared hop into a stronger guild as leaving, and a quiet stretch as a fade", () => {
    const origin = guildOf("Home", ["Ada", "Bea"]);
    origin.players[0].gearScore = 6400;
    origin.gear = [{ name: "Ada", at: "2026-11-15T00:00:00Z", from: 4800, to: 6400 }];
    origin.players[0].lastSeen = "2026-11-20T00:00:00Z";
    const stronger = guildOf("Summit", ["Ada", "Nyx"]);
    stronger.players.forEach((player) => {
      player.gearScore = 7600;
      player.lastSeen = "2026-12-03T00:00:00Z";
    });
    const weaker = guildOf("Camp", ["Ada", "Nyx"]);
    weaker.players.forEach((player) => {
      player.gearScore = 3000;
      player.lastSeen = "2026-12-03T00:00:00Z";
    });
    const up = scoreDumps([origin, stronger]).find((bundle) => bundle.current.guild === "Home")!;
    const down = scoreDumps([origin, weaker]).find((bundle) => bundle.current.guild === "Home")!;
    const loyalty = (bundle: typeof up) => bundle.current.components.find((part) => part.key === "loyalty")!.value;
    expect(up.current.members.find((member) => member.name === "Ada")?.gearedThenLeft).toBe(true);
    expect(down.current.members.find((member) => member.name === "Ada")?.gearedThenLeft).toBe(false);
    expect(loyalty(up)).toBeLessThan(loyalty(down));

    const faded = guildOf("Quiet", ["Steady", "Ghost"]);
    faded.players[0].gearScore = 8000;
    faded.players[1].gearScore = 2000;
    faded.players[1].lastSeen = "2026-11-16T00:00:00Z";
    faded.pings = [{ name: "Steady", start: 1795000000, end: 1796200000 }];
    const floor = scoreDumps([faded])[0].current.floorGear;
    expect(floor).toBeGreaterThan(5000);
  });

  it("scores a 3,500 floor as a weak baseline", () => {
    const paper = guildOf("Paper", ["A", "B", "C", "D"]);
    paper.players.forEach((player) => {
      player.gearScore = 3500;
    });
    const geared = guildOf("Geared", ["A", "B", "C", "D"]);
    geared.players.forEach((player) => {
      player.gearScore = 6500;
    });
    const paperGear = scoreDumps([paper])[0].current.components.find((part) => part.key === "gear")!.value;
    const gearedGear = scoreDumps([geared])[0].current.components.find((part) => part.key === "gear")!.value;
    expect(paperGear).toBeLessThan(20);
    expect(gearedGear).toBeGreaterThan(paperGear + 40);
  });

  it("does not count a plot holder who was unseen for 21 days", () => {
    const held = {
      ...dump,
      homes: [{ ...dump.homes[0], forSale: false, salePrice: null }],
    };
    const [bundle] = scoreDumps([held]);
    const stability = bundle.current.components.find((part) => part.key === "stability")!;
    expect(stability.detail).toContain("0 owners");
  });
});
