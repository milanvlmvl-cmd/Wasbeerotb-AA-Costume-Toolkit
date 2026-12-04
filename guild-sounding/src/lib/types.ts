export type PlayerRow = {
  name: string;
  guild: string | null;
  family: string | null;
  faction: string | null;
  side: string | null;
  className: string | null;
  gearScore: number | null;
  firstSeen: string | null;
  lastSeen: string | null;
  level: number;
  ancestral: number;
  land: number | null;
};

export type GearEvent = {
  name: string;
  at: string | null;
  from: number;
  to: number;
};

export type Ping = {
  name: string;
  start: number;
  end: number;
};

export type HomeRow = {
  id: number;
  name: string;
  building: string;
  size: number;
  region: string | null;
  forSale: boolean;
  salePrice: number | null;
  newPlayerZone: boolean;
  protectedUntil: number | null;
};

/** One PlayerDB guild export, coordinates already discarded. */
export type GuildDump = {
  filename: string;
  guild: string;
  exportedAt: string;
  players: PlayerRow[];
  gear: GearEvent[];
  pings: Ping[];
  homes: HomeRow[];
};

export type Weights = {
  gear: number;
  numbers: number;
  spread: number;
  progression: number;
  loyalty: number;
  stability: number;
  land: number;
  family: number;
  regrade: number;
};

export type ComponentKey = keyof Weights;

export type ScenarioId = "current" | "dire" | "stable" | "prosperity";

export type ComponentScore = {
  key: ComponentKey;
  value: number;
  points: number;
  detail: string;
  thin: boolean;
};

export type MemberView = {
  name: string;
  family: string | null;
  className: string | null;
  faction: string | null;
  level: number;
  ancestral: number;
  liveGear: number | null;
  persistentGear: number;
  combatant: boolean;
  gearedThenLeft: boolean;
  hopper: boolean;
  mentor: boolean;
  activeDays: number;
  weeklyRate: number | null;
  dropsIgnored: number;
  confirmedLoss: boolean;
  plotSize: number;
  plotCount: number;
};

export type FamilyView = {
  name: string;
  here: number;
  elsewhere: { guild: string; count: number }[];
  homogeneity: number;
};

export type LandRegion = {
  region: string;
  plots: number;
  size: number;
  forSale: number;
};

export type WeekPoint = {
  label: string;
  medianGear: number;
  measured: number;
};

export type GuildScore = {
  guild: string;
  side: string | null;
  exportedAt: string;
  logCount: number;
  roster: number;
  combatants: number;
  fighters: number;
  depth: number;
  meanGear: number;
  medianGear: number;
  floorGear: number;
  ceilGear: number;
  power: number;
  components: ComponentScore[];
  members: MemberView[];
  families: FamilyView[];
  regions: LandRegion[];
  weeks: WeekPoint[];
  notes: string[];
  gearBins: { label: string; count: number }[];
};

export type ScenarioBundle = {
  current: GuildScore;
  dire: GuildScore;
  stable: GuildScore;
  prosperity: GuildScore;
};
