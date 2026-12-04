export function formatWhen(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const date = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Europe/Amsterdam",
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(d);
  return `${date} Amsterdam`;
}

export function formatInt(n: number): string {
  return Math.round(n).toLocaleString("en-GB");
}

export function formatPower(n: number): string {
  return n.toFixed(1);
}

export function formatDelta(n: number): string {
  const v = n.toFixed(1);
  return n > 0 ? `+${v}` : v;
}
