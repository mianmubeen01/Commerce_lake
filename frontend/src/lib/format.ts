const EUR = new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });
const EUR2 = new Intl.NumberFormat("en-IE", { style: "currency", currency: "EUR", minimumFractionDigits: 2, maximumFractionDigits: 2 });
const COMPACT = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const INT = new Intl.NumberFormat("en");

export const money = (v: number | null | undefined, cents = false) =>
  v == null ? "–" : (cents ? EUR2 : EUR).format(v);
export const moneyCompact = (v: number) => `€${COMPACT.format(v)}`;
export const num = (v: number | null | undefined) => (v == null ? "–" : INT.format(v));
export const compact = (v: number) => COMPACT.format(v);
export const pct = (v: number | null | undefined, digits = 1) =>
  v == null ? "–" : `${(v * 100).toFixed(digits)}%`;

export function dateTime(iso: string | null | undefined) {
  if (!iso) return "–";
  return new Date(iso).toLocaleString("en-GB", {
    day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
  });
}

export function day(iso: string | null | undefined) {
  if (!iso) return "–";
  return new Date(`${iso.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
  });
}

export function monthLabel(isoOrYm: string) {
  const d = new Date(`${isoOrYm.slice(0, 7)}-01T00:00:00Z`);
  return d.toLocaleDateString("en-GB", { month: "short", year: "2-digit", timeZone: "UTC" });
}

export function periodLabel(iso: string, grain: string) {
  if (grain === "month") return monthLabel(iso);
  return new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric", month: "short", timeZone: "UTC",
  });
}

export function ago(iso: string | null | undefined) {
  if (!iso) return "never";
  const seconds = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  const units: [number, string][] = [[60, "min"], [3600, "h"], [86400, "d"]];
  let out = `${Math.round(seconds / 60)} min`;
  for (const [size, label] of units) if (seconds >= size) out = `${Math.round(seconds / size)} ${label}`;
  return `${out} ago`;
}

export function duration(start: string, end: string | null | undefined) {
  if (!end) return "running…";
  const s = (new Date(end).getTime() - new Date(start).getTime()) / 1000;
  return s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}

/** Change vs previous period, as a fraction (null when there is no base). */
export function delta(now: number, before: number) {
  if (!before) return null;
  return (now - before) / Math.abs(before);
}
