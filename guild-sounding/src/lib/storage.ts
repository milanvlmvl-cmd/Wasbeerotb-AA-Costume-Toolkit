import { DEFAULT_WEIGHTS } from "./score";
import type { Weights } from "./types";

const LOGS = "sounding-logs-v1";
const HIDDEN = "sounding-hidden-v1";
const WEIGHTS = "sounding-weights-v1";

export type StoredLog = { filename: string; text: string };

function read<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

export function loadLogs(): StoredLog[] {
  return read<StoredLog[]>(LOGS, []);
}

export function saveLogs(logs: StoredLog[]) {
  localStorage.setItem(LOGS, JSON.stringify(logs));
}

export function loadHidden(): string[] {
  return read<string[]>(HIDDEN, []);
}

export function saveHidden(names: string[]) {
  localStorage.setItem(HIDDEN, JSON.stringify(names));
}

export function loadWeights(): Weights {
  const stored = read<Partial<Weights>>(WEIGHTS, {});
  const next = { ...DEFAULT_WEIGHTS };
  for (const key of Object.keys(DEFAULT_WEIGHTS) as (keyof Weights)[]) {
    const value = stored[key];
    if (typeof value === "number" && Number.isFinite(value) && value >= 0) next[key] = value;
  }
  return next;
}

export function saveWeights(weights: Weights) {
  localStorage.setItem(WEIGHTS, JSON.stringify(weights));
}
