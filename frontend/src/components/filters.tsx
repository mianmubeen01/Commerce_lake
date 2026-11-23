"use client";

import { CalendarRange, Download, Loader2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { download, query } from "@/lib/api";
import { day } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { Input, Segmented, Select, cx, useToast } from "./ui";

export interface Options { segments: string[]; categories: string[]; min_date: string | null; max_date: string | null }
export interface FilterState { start: string; end: string; segment: string; grain: "day" | "week" | "month"; preset: Preset }
type Preset = "30d" | "90d" | "12m" | "ytd" | "all" | "custom";

const PRESETS: { value: Preset; label: string }[] = [
  { value: "30d", label: "Last 30 days" }, { value: "90d", label: "Last 90 days" },
  { value: "12m", label: "Last 12 months" }, { value: "ytd", label: "Year to date" },
  { value: "all", label: "All time" }, { value: "custom", label: "Custom range" },
];

const iso = (d: Date) => d.toISOString().slice(0, 10);
function shift(end: string, days: number) {
  const d = new Date(`${end}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - days);
  return iso(d);
}

/** Presets are relative to the NEWEST data (synthetic data does not end today). */
export function rangeFor(preset: Preset, o: Options, current?: { start: string; end: string }) {
  const end = o.max_date ?? iso(new Date());
  const min = o.min_date ?? end;
  switch (preset) {
    case "30d": return { start: shift(end, 29), end };
    case "90d": return { start: shift(end, 89), end };
    case "12m": return { start: shift(end, 364), end };
    case "ytd": return { start: `${end.slice(0, 4)}-01-01`, end };
    case "all": return { start: min, end };
    default: return current ?? { start: shift(end, 89), end };
  }
}

/** Filter state kept in the URL (?preset=&start=&end=&segment=&grain=) so views can be shared. */
export function useFilters(defaultGrain: FilterState["grain"] = "month") {
  const options = useApi<Options>("/analytics/options");
  const [chosen, setState] = useState<FilterState | null>(null);
  const initial = useMemo(() => {
    if (!options.data) return null;
    const p = new URLSearchParams(window.location.search);
    const preset = (p.get("preset") as Preset) || "90d";
    const range = preset === "custom" && p.get("start") && p.get("end")
      ? { start: p.get("start")!, end: p.get("end")! } : rangeFor(preset, options.data);
    return { ...range, preset, segment: p.get("segment") ?? "", grain: (p.get("grain") as FilterState["grain"]) || defaultGrain };
  }, [options.data, defaultGrain]);
  const state = chosen ?? initial;

  useEffect(() => {
    if (!state) return;
    const qs = query({ preset: state.preset, start: state.preset === "custom" ? state.start : null,
      end: state.preset === "custom" ? state.end : null, segment: state.segment, grain: state.grain === defaultGrain ? null : state.grain });
    window.history.replaceState(null, "", `${window.location.pathname}${qs}`);
  }, [state, defaultGrain]);

  return { options: options.data, optionsError: options.error, state, setState };
}

export function FilterBar({ options, state, setState, showGrain, exports }: {
  options: Options; state: FilterState; setState: (s: FilterState) => void; showGrain?: boolean;
  exports: { report: string; label: string }[];
}) {
  return (
    <div className="mb-6 flex flex-col gap-3 rounded-2xl border border-slate-200/80 bg-white p-3 shadow-[0_1px_2px_rgba(15,23,42,0.04)] lg:flex-row lg:items-center">
      <div className="flex flex-1 flex-wrap items-center gap-2">
        <div className="flex items-center gap-2">
          <CalendarRange className="size-4 text-slate-400" />
          <Select aria-label="Reporting period" value={state.preset} className="w-44"
            onChange={(e) => {
              const preset = e.target.value as Preset;
              setState({ ...state, preset, ...rangeFor(preset, options, state) });
            }}>
            {PRESETS.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
          </Select>
        </div>
        {state.preset === "custom" ? (
          <div className="flex items-center gap-2">
            <Input type="date" aria-label="Start date" value={state.start} min={options.min_date ?? undefined} max={state.end}
              onChange={(e) => e.target.value && setState({ ...state, start: e.target.value })} className="w-40" />
            <span className="text-slate-400">→</span>
            <Input type="date" aria-label="End date" value={state.end} min={state.start} max={options.max_date ?? undefined}
              onChange={(e) => e.target.value && setState({ ...state, end: e.target.value })} className="w-40" />
          </div>
        ) : (
          <span className="tabular rounded-lg bg-slate-50 px-2.5 py-1.5 text-xs text-slate-600">{day(state.start)} – {day(state.end)}</span>
        )}
        <Select aria-label="Customer segment" value={state.segment} className="w-44 capitalize"
          onChange={(e) => setState({ ...state, segment: e.target.value })}>
          <option value="">All segments</option>
          {options.segments.map((s) => <option key={s} value={s} className="capitalize">{s}</option>)}
        </Select>
        {showGrain && (
          <Segmented label="Time grain" value={state.grain} onChange={(grain) => setState({ ...state, grain })}
            options={[{ value: "day", label: "Day" }, { value: "week", label: "Week" }, { value: "month", label: "Month" }]} />
        )}
      </div>
      <ExportMenu state={state} exports={exports} />
    </div>
  );
}

function ExportMenu({ state, exports }: { state: FilterState; exports: { report: string; label: string }[] }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const toast = useToast();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const close = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  async function run(report: string) {
    setBusy(report);
    try {
      const name = await download(`/analytics/export/${report}.csv${query({ start: state.start, end: state.end, segment: state.segment, grain: state.grain })}`);
      toast({ tone: "good", title: "Report downloaded", body: name });
      setOpen(false);
    } catch (e) {
      toast({ tone: "critical", title: "Export failed", body: (e as Error).message });
    } finally {
      setBusy(null);
    }
  }

  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen(!open)} aria-expanded={open}
        className="inline-flex h-9 items-center gap-2 rounded-lg bg-slate-900 px-3.5 text-sm font-medium text-white shadow-sm hover:bg-slate-800">
        <Download className="size-4" />Export CSV
      </button>
      {open && (
        <div className="animate-in absolute right-0 z-20 mt-2 w-72 rounded-xl border border-slate-200 bg-white p-1.5 shadow-xl">
          <p className="px-2.5 pb-1.5 pt-1 text-xs text-slate-500">Uses the filters above. Column names: docs/data-dictionary.md</p>
          {exports.map((x) => (
            <button key={x.report} onClick={() => run(x.report)} disabled={!!busy}
              className={cx("flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-sm text-slate-700 hover:bg-slate-50")}>
              {x.label}
              {busy === x.report ? <Loader2 className="size-4 animate-spin text-slate-400" /> : <span className="font-mono text-[10px] text-slate-400">.csv</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
