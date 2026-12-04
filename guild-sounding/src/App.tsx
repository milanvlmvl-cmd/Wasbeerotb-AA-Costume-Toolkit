import { useEffect, useMemo, useRef, useState } from "react";
import { SEED_DUMPS } from "./data/seed";
import { formatDelta, formatInt, formatPower, formatWhen } from "./lib/format";
import { parsePlayerDbSql } from "./lib/parseSql";
import { DEFAULT_WEIGHTS, FORMULA_VERSION, WEIGHT_COPY, scoreDumps, sortBundles } from "./lib/score";
import { loadHidden, loadLogs, loadWeights, saveHidden, saveLogs, saveWeights, type StoredLog } from "./lib/storage";
import type { ComponentKey, GuildScore, MemberView, ScenarioBundle, ScenarioId, Weights } from "./lib/types";

type Tab = "board" | "method" | "logs";
type SortKey = "gear" | "days" | "plots" | "name";

const SCENARIOS: { id: ScenarioId; label: string; hint: string }[] = [
  { id: "current", label: "Measured", hint: "As logged" },
  { id: "dire", label: "Dire", hint: "28-day shock" },
  { id: "stable", label: "Stable", hint: "28-day pace" },
  { id: "prosperity", label: "Prosperity", hint: "28-day climb" },
];

function chips(bundle: ScenarioBundle): { label: string; warn: boolean }[] {
  const out: { label: string; warn: boolean }[] = [];
  const drop = bundle.current.power - bundle.dire.power;
  if (drop >= 8) out.push({ label: "Brittle", warn: true });
  else if (drop <= 4) out.push({ label: "Resilient", warn: false });
  if (bundle.prosperity.power - bundle.current.power >= 3) out.push({ label: "Room to climb", warn: false });
  return out;
}

export function App() {
  const [tab, setTab] = useState<Tab>("board");
  const [logs, setLogs] = useState<StoredLog[]>(() => loadLogs());
  const [hidden, setHidden] = useState<string[]>(() => loadHidden());
  const [weights, setWeights] = useState<Weights>(() => loadWeights());
  const [scenario, setScenario] = useState<ScenarioId>("current");
  const [selected, setSelected] = useState<string | null>(null);
  const [parseErrors, setParseErrors] = useState<{ filename: string; message: string }[]>([]);
  const [sortKey, setSortKey] = useState<SortKey>("gear");
  const [over, setOver] = useState(false);
  const sheetRef = useRef<HTMLElement>(null);
  const jumped = useRef(false);

  const parsed = useMemo(() => {
    const extra = [];
    const errors: { filename: string; message: string }[] = [];
    for (const log of logs) {
      try {
        extra.push(parsePlayerDbSql(log.text, log.filename));
      } catch (error) {
        errors.push({ filename: log.filename, message: error instanceof Error ? error.message : "Could not parse that file." });
      }
    }
    const visible = [...SEED_DUMPS, ...extra].filter((dump) => !hidden.includes(dump.guild));
    return { extra, errors, visible };
  }, [logs, hidden]);

  const bundles = useMemo(() => sortBundles(scoreDumps(parsed.visible, weights), scenario), [parsed.visible, weights, scenario]);
  const activeName = bundles.some((b) => b.current.guild === selected) ? selected : (bundles[0]?.current.guild ?? null);
  const active = bundles.find((b) => b.current.guild === activeName) ?? null;

  useEffect(() => {
    if (!jumped.current || tab !== "board") return;
    if (!window.matchMedia("(max-width: 980px)").matches) return;
    sheetRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [activeName, tab]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (tab !== "board" || !bundles.length) return;
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const target = event.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;
      event.preventDefault();
      const index = Math.max(0, bundles.findIndex((b) => b.current.guild === activeName));
      const next = event.key === "ArrowDown" ? Math.min(bundles.length - 1, index + 1) : Math.max(0, index - 1);
      setSelected(bundles[next].current.guild);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [tab, bundles, activeName]);

  async function addFiles(files: File[]) {
    const next = [...logs];
    const errors: { filename: string; message: string }[] = [];
    const revealed = new Set<string>();
    let focus: string | null = null;
    for (const file of files) {
      if (file.size > 2_000_000) {
        errors.push({ filename: file.name, message: "File is over 2 MB. Export a single guild, not the whole database." });
        continue;
      }
      const text = await file.text();
      try {
        const dump = parsePlayerDbSql(text, file.name);
        const index = next.findIndex((log) => log.filename === file.name);
        if (index >= 0) next[index] = { filename: file.name, text };
        else next.push({ filename: file.name, text });
        focus = dump.guild;
        revealed.add(dump.guild);
      } catch (error) {
        errors.push({ filename: file.name, message: error instanceof Error ? error.message : "Could not parse that file." });
      }
    }
    if (revealed.size) {
      setHidden((current) => {
        const unhidden = current.filter((name) => !revealed.has(name));
        saveHidden(unhidden);
        return unhidden;
      });
    }
    setLogs(next);
    saveLogs(next);
    setParseErrors(errors);
    if (focus) {
      setSelected(focus);
      setTab("board");
      setScenario("current");
    } else if (errors.length) setTab("logs");
  }

  function updateWeight(key: ComponentKey, value: number) {
    const next = { ...weights, [key]: value };
    setWeights(next);
    saveWeights(next);
  }

  const view = active ? active[scenario] : null;
  const maxPower = bundles[0]?.[scenario].power || 1;

  return (
    <div className="app">
      <header className="top">
        <div className="brand">
          <h1>Sounding</h1>
          <p>Guild power from PlayerDB sightings</p>
        </div>
        <nav className="nav" aria-label="Sections">
          <button type="button" aria-pressed={tab === "board"} onClick={() => setTab("board")}>Board</button>
          <button type="button" aria-pressed={tab === "method"} onClick={() => setTab("method")}>Method</button>
          <button type="button" aria-pressed={tab === "logs"} onClick={() => setTab("logs")}>Logs</button>
        </nav>
        <div className="scenarios" role="group" aria-label="Projection">
          {SCENARIOS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={item.id}
              aria-pressed={scenario === item.id}
              onClick={() => setScenario(item.id)}
            >
              <small>{item.hint}</small>
              <strong>{item.label}</strong>
            </button>
          ))}
        </div>
      </header>

      {tab === "board" && (
        <div className="layout">
          <section className="board" aria-label="Power ranking">
            {bundles.map((bundle, index) => {
              const score = bundle[scenario];
              const delta = score.power - bundle.current.power;
              return (
                <button
                  key={bundle.current.guild}
                  type="button"
                  className={bundle.current.guild === activeName ? "rank selected" : "rank"}
                  onClick={() => {
                    jumped.current = true;
                    setSelected(bundle.current.guild);
                  }}
                >
                  <span className="num">{String(index + 1).padStart(2, "0")}</span>
                  <span>
                    <span className="name">{bundle.current.guild}</span>
                    <span className="meta" style={{ display: "block" }}>
                      {score.roster} on the roll · mean {formatInt(score.meanGear)}
                      {scenario !== "current" ? ` · ${formatDelta(delta)} vs measured` : ""}
                    </span>
                  </span>
                  <span className="power">{formatPower(score.power)}</span>
                  <span className={`bar ${scenario === "dire" ? "clay" : scenario === "prosperity" ? "sea" : ""}`}>
                    <span style={{ width: `${(score.power / maxPower) * 100}%` }} />
                  </span>
                  <span className="chips">
                    {chips(bundle).map((chip) => (
                      <span key={chip.label} className={chip.warn ? "chip warn" : "chip"}>{chip.label}</span>
                    ))}
                  </span>
                </button>
              );
            })}
            {!bundles.length && <p className="muted">Every guild is hidden. Restore one from Logs.</p>}
          </section>
          <section className="sheet" ref={sheetRef}>{view && active ? <Dossier bundle={active} view={view} scenario={scenario} onScenario={setScenario} sortKey={sortKey} onSort={setSortKey} /> : null}</section>
        </div>
      )}

      {tab === "method" && (
        <Method
          weights={weights}
          onWeight={updateWeight}
          onReset={() => {
            setWeights(DEFAULT_WEIGHTS);
            saveWeights(DEFAULT_WEIGHTS);
          }}
        />
      )}

      {tab === "logs" && (
        <Logs
          seedCount={SEED_DUMPS.length}
          logs={logs}
          hidden={hidden}
          errors={[...parsed.errors, ...parseErrors]}
          over={over}
          guilds={[...new Set([...SEED_DUMPS, ...parsed.extra].map((d) => d.guild))]}
          onOver={setOver}
          onFiles={(files) => void addFiles(files)}
          onDelete={(filename) => {
            const next = logs.filter((log) => log.filename !== filename);
            setLogs(next);
            saveLogs(next);
          }}
          onToggle={(guild) => {
            const next = hidden.includes(guild) ? hidden.filter((name) => name !== guild) : [...hidden, guild];
            setHidden(next);
            saveHidden(next);
          }}
        />
      )}
    </div>
  );
}

function Dossier({
  bundle,
  view,
  scenario,
  onScenario,
  sortKey,
  onSort,
}: {
  bundle: ScenarioBundle;
  view: GuildScore;
  scenario: ScenarioId;
  onScenario: (id: ScenarioId) => void;
  sortKey: SortKey;
  onSort: (key: SortKey) => void;
}) {
  const members = [...view.members].sort((a, b) => compareMembers(a, b, sortKey));
  const maxBin = Math.max(1, ...view.gearBins.map((bin) => bin.count));
  return (
    <article>
      <div className="dossier-head">
        <div>
          <p className="kicker">{view.side ?? "Side unknown"} · {view.logCount} log{view.logCount === 1 ? "" : "s"} · {formatWhen(view.exportedAt)}</p>
          <h2>{view.guild}</h2>
          <p className="muted">
            {view.combatants} still carrying weight, of {view.roster} logged · baseline {formatInt(view.floorGear)} · median {formatInt(view.medianGear)} · p90 {formatInt(view.ceilGear)}
          </p>
        </div>
        <div className="big">
          {formatPower(view.power)}
          <small>{SCENARIOS.find((item) => item.id === scenario)?.label} power index</small>
        </div>
      </div>

      <div className="scenario-row">
        {SCENARIOS.map((item) => {
          const score = bundle[item.id];
          const delta = score.power - bundle.current.power;
          return (
            <button key={item.id} type="button" aria-pressed={scenario === item.id} onClick={() => onScenario(item.id)}>
              <span className="muted">{item.label}</span>
              <strong>{formatPower(score.power)}</strong>
              <em>{item.id === "current" ? "baseline" : `${formatDelta(delta)} vs measured`}</em>
            </button>
          );
        })}
      </div>

      <div className="grid-2">
        <div className="card">
          <h3>Index parts</h3>
          {view.components.map((part) => (
            <div className="comp" key={part.key}>
              <div className="label">{WEIGHT_COPY[part.key].title}</div>
              <div className="track" aria-hidden="true"><span style={{ width: `${part.value}%` }} /></div>
              <div className="pts">{part.value.toFixed(0)}</div>
              <div className="detail">
                {part.detail}
                {part.thin ? <span className="thin"> · thin sample</span> : null}
                {` · ${part.points.toFixed(1)} pts`}
              </div>
            </div>
          ))}
        </div>
        <div>
          <div className="card">
            <h3>{SCENARIOS.find((item) => item.id === scenario)?.label} assumptions</h3>
            <ul className="notes">
              {view.notes.map((note) => <li key={note}>{note}</li>)}
            </ul>
          </div>
          <div className="card">
            <h3>Persistent gearscore of the current roll</h3>
            <div className="hist" role="img" aria-label={`Histogram of persistent gearscore. ${view.gearBins.map((bin) => `${bin.label} has ${bin.count}`).join(", ")}.`}>
              {view.gearBins.map((bin) => (
                <div key={bin.label}>
                  <i style={{ height: `${(bin.count / maxBin) * 100}%` }} />
                  <span>{bin.label}</span>
                </div>
              ))}
            </div>
            <p className="caption">Bins of 1,000 gearscore, from 0, for members who still carry weight. Weight fades toward 21 days unseen, faster when they are quieter than their own guild. Source: loaded PlayerDB logs.</p>
          </div>
        </div>
      </div>

      {view.weeks.length >= 2 && (
        <div className="card">
          <h3>Weekly median persistent gearscore</h3>
          <WeekChart weeks={view.weeks} />
          <p className="caption">
            The line follows members already known in the first part of this guild's own timeline. A quiet week keeps their last gearscore.
            Weeks where less than half of that cohort is known are left out. Dates are Amsterdam weeks.
          </p>
        </div>
      )}

      <div className="card">
        <h3>Members</h3>
        <div className="scroll">
          <table className="wide">
            <thead>
              <tr>
                <th><button type="button" onClick={() => onSort("name")}>Name</button></th>
                <th>Class</th>
                <th>Family</th>
                <th><button type="button" onClick={() => onSort("gear")}>Persistent GS</button></th>
                <th><button type="button" onClick={() => onSort("days")}>Active days</button></th>
                <th><button type="button" onClick={() => onSort("plots")}>Land</button></th>
              </tr>
            </thead>
            <tbody>
              {members.map((member) => (
                <tr key={member.name} className={member.combatant ? undefined : "dim"}>
                  <td>
                    {member.name}
                    {member.mentor ? <span className="muted"> · mentor</span> : null}
                    {member.hopper ? <span className="loss"> · guild hopper</span> : null}
                    {member.gearedThenLeft ? <span className="loss"> · geared up and left</span> : null}
                    {member.confirmedLoss ? <span className="loss"> · loss held</span> : null}
                    {member.dropsIgnored > 0 ? <span className="muted"> · dip ignored</span> : null}
                  </td>
                  <td>{member.className ?? "—"}</td>
                  <td>{member.family ?? "—"}</td>
                  <td>
                    {formatInt(member.persistentGear)}
                    {member.liveGear != null && Math.abs(member.liveGear - member.persistentGear) > 40 ? (
                      <span className="muted"> live {formatInt(member.liveGear)}</span>
                    ) : null}
                    {member.weeklyRate != null ? <span className="muted"> · {member.weeklyRate >= 0 ? "+" : ""}{member.weeklyRate}/wk</span> : null}
                  </td>
                  <td>{member.activeDays}</td>
                  <td>{member.plotCount ? `${member.plotCount} · ${formatInt(member.plotSize)}` : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="caption swipe-hint">Swipe the table sideways for gear, days, and land.</p>
        <p className="caption">Active days are distinct Amsterdam dates with a ping, compared only inside this guild. Dim rows have faded out: 21 days unseen, or absent from the latest export. Going quiet is not leaving. Leaving is gearing up by 200 or more and then showing up in a stronger or tighter guild.</p>
      </div>

      <div className="grid-2">
        <div className="card">
          <h3>Land by region</h3>
          {view.regions.length ? (
            <table>
              <thead><tr><th>Region</th><th>Plots</th><th>Size</th><th>For sale</th></tr></thead>
              <tbody>
                {view.regions.map((region) => (
                  <tr key={region.region}>
                    <td>{region.region}</td>
                    <td>{region.plots}</td>
                    <td>{formatInt(region.size)}</td>
                    <td>{region.forSale || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <p className="muted">No plots in the loaded logs.</p>}
        </div>
        <div className="card">
          <h3>Families</h3>
          {view.families.length ? (
            <table>
              <thead><tr><th>Family</th><th>Here</th><th>Also in</th></tr></thead>
              <tbody>
                {view.families.map((family) => (
                  <tr key={family.name}>
                    <td>{family.name}</td>
                    <td>{family.here}</td>
                    <td>{family.elsewhere.length ? family.elsewhere.map((other) => `${other.guild} (${other.count})`).join(", ") : "This guild only"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <p className="muted">No family tags in this log. Homogeneity stays near the prior, because a split was not observed.</p>}
        </div>
      </div>
    </article>
  );
}

function WeekChart({ weeks }: { weeks: GuildScore["weeks"] }) {
  const width = 640;
  const height = 180;
  const pad = 28;
  const min = Math.min(...weeks.map((w) => w.medianGear));
  const max = Math.max(...weeks.map((w) => w.medianGear));
  const span = Math.max(80, max - min);
  const lo = min - span * 0.15;
  const hi = max + span * 0.15;
  const x = (i: number) => pad + (i / Math.max(1, weeks.length - 1)) * (width - pad * 2);
  const y = (v: number) => height - pad - ((v - lo) / (hi - lo)) * (height - pad * 2);
  const d = weeks.map((w, i) => `${i === 0 ? "M" : "L"} ${x(i).toFixed(1)} ${y(w.medianGear).toFixed(1)}`).join(" ");
  return (
    <svg className="chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Weekly median persistent gearscore from ${weeks[0].label} to ${weeks[weeks.length - 1].label}.`}>
      <line x1={pad} y1={height - pad} x2={width - pad} y2={height - pad} stroke="#3a4634" />
      <line x1={pad} y1={pad} x2={pad} y2={height - pad} stroke="#3a4634" />
      <text x={pad} y={18} fill="#a7ae9b" fontSize="18">Median GS {formatInt(hi)}</text>
      <text x={pad} y={height - 8} fill="#a7ae9b" fontSize="18">{weeks[0].label}</text>
      <text x={width - pad} y={height - 8} fill="#a7ae9b" fontSize="18" textAnchor="end">{weeks[weeks.length - 1].label}</text>
      <path d={d} fill="none" stroke="#e0b15c" strokeWidth="2" />
      {weeks.map((w, i) => <circle key={w.label + i} cx={x(i)} cy={y(w.medianGear)} r="2.5" fill="#e0b15c" />)}
    </svg>
  );
}

function compareMembers(a: MemberView, b: MemberView, key: SortKey): number {
  if (key === "name") return a.name.localeCompare(b.name);
  if (key === "days") return b.activeDays - a.activeDays || b.persistentGear - a.persistentGear;
  if (key === "plots") return b.plotSize - a.plotSize || b.persistentGear - a.persistentGear;
  return b.persistentGear - a.persistentGear;
}

function Method({ weights, onWeight, onReset }: { weights: Weights; onWeight: (key: ComponentKey, value: number) => void; onReset: () => void }) {
  const sum = (Object.values(weights) as number[]).reduce((a, b) => a + b, 0) || 1;
  return (
    <div className="method">
      <p className="kicker">Formula {FORMULA_VERSION}</p>
      <h2>How a guild is scored</h2>
      <p>
        The index is 0–100. Each part is also 0–100, then weighted. Default weights sum to 100, so a part’s points equal its score times its weight.
        Gear, headcount, and land use fixed ArcheAge scales. They are not re-ranked against whoever else you have loaded, so adding a log does not rewrite everyone else’s gear score.
        Activity is the exception on purpose: sighting volume depends on who was scouted, so loyalty uses the shape of activity inside the guild and nothing else.
      </p>
      <p>A member's weight starts full if they were just seen and are at least as active as the middle of their own guild. It fades in a straight line to zero at 21 days unseen, and it fades faster when they show up less than their guildmates. Past 21 days they drop out of strength. That fade is not a resignation. The loyalty hit for leaving is only a hopper who gained 200 or more gearscore and is later seen in a loaded guild with a higher gear floor or median, or a tighter gear spread. Loyal members at 6,000 or more who keep showing up are mentors: they add combat strength, stability, and growth. A floor parked around 3,500 does not. That baseline scores about 10 on the gear curve, and it drags progression down.</p>
      {(Object.keys(WEIGHT_COPY) as ComponentKey[]).map((key) => (
        <section key={key}>
          <div className="weight">
            <strong>{WEIGHT_COPY[key].title}</strong>
            <input
              type="range"
              min={0}
              max={30}
              step={1}
              value={weights[key]}
              aria-label={`${WEIGHT_COPY[key].title} weight`}
              onChange={(event) => onWeight(key, Number(event.target.value))}
            />
            <span>{Math.round((weights[key] / sum) * 100)}%</span>
          </div>
          <p className="formula">{WEIGHT_COPY[key].formula}</p>
        </section>
      ))}
      <button type="button" className="ghost" onClick={onReset}>Reset weights</button>
      <h2 style={{ marginTop: 36 }}>The three projections</h2>
      <p>Each projection reruns the same formulas on a changed roster. Nothing here is a promise. It is the measured guild, pushed 28 days along one assumption.</p>
      <p><strong>Dire.</strong> If the busiest member has at least 4 active days, everyone under the guild’s own 40th percentile of active days is dropped. Remaining gearscore falls 2% and progression stops. Plots for sale are lost, held plots shrink 15%, and protection is treated as gone.</p>
      <p><strong>Stable.</strong> Each member with a measured rate keeps it for 28 days, clamped between −3% and +5% of their persistent gearscore. The roll and the land stay put.</p>
      <p><strong>Prosperity.</strong> Those rates run at 1.25×, clamped between 0% and +8%. Members under the guild’s own median active days are lifted to that median, which repairs the activity shape without inventing recruits. Plots that are not for sale are scored 10% larger.</p>
      <p className="muted">Regrade luck is deliberately a one-point term. These exports record gearscore changes and almost never a failed roll, so the term sits on a Laplace prior until a log shows breaks.</p>
    </div>
  );
}

function Logs({
  seedCount,
  logs,
  hidden,
  errors,
  over,
  guilds,
  onOver,
  onFiles,
  onDelete,
  onToggle,
}: {
  seedCount: number;
  logs: StoredLog[];
  hidden: string[];
  errors: { filename: string; message: string }[];
  over: boolean;
  guilds: string[];
  onOver: (over: boolean) => void;
  onFiles: (files: File[]) => void;
  onDelete: (filename: string) => void;
  onToggle: (guild: string) => void;
}) {
  return (
    <div className="logs">
      <p className="kicker">PlayerDB</p>
      <h2 style={{ fontFamily: "Palatino, Georgia, serif", fontWeight: 500, fontSize: 34, margin: "0 0 8px" }}>Add a guild log</h2>
      <p className="muted">Drop a guild export. Same guild name merges with what is already loaded: later export wins the roster row, gear steps and pings accumulate, duplicate rows are dropped. Plot coordinates are not kept.</p>
      <div
        className={over ? "drop over" : "drop"}
        onDragOver={(event) => { event.preventDefault(); onOver(true); }}
        onDragLeave={() => onOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          onOver(false);
          onFiles([...event.dataTransfer.files]);
        }}
      >
        <div>SQL export from the guild screen</div>
        <label className="file-btn">
          Choose files
          <input
            type="file"
            accept=".sql,.txt,text/plain"
            multiple
            hidden
            onChange={(event) => {
              onFiles([...(event.target.files ?? [])]);
              event.target.value = "";
            }}
          />
        </label>
      </div>
      {errors.map((error) => <p key={error.filename + error.message} className="error">{error.filename}: {error.message}</p>)}
      <h3>Shipped with this build · {seedCount} exports</h3>
      <p className="muted">Tell No Tales sightings from the weeks up to 4 Dec 2026. Two Citron Meuh exports are the same roster and merge into one guild.</p>
      <h3>Your files</h3>
      {logs.length === 0 && <p className="muted">None yet. Added files stay in this browser.</p>}
      {logs.map((log) => (
        <div className="log-row" key={log.filename}>
          <span>{log.filename}</span>
          <button type="button" className="ghost" onClick={() => onDelete(log.filename)}>Remove</button>
        </div>
      ))}
      <h3>Guilds in the index</h3>
      {guilds.map((guild) => (
        <div className="hide-row" key={guild}>
          <span>{guild}</span>
          <button type="button" className="ghost" onClick={() => onToggle(guild)}>{hidden.includes(guild) ? "Restore" : "Hide"}</button>
        </div>
      ))}
    </div>
  );
}
