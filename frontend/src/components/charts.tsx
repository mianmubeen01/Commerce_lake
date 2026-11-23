"use client";

/**
 * Charts, following the data-viz rules used across CommerceLake:
 *  - categorical hues in fixed order (blue, orange, aqua), validated for colour-blind safety;
 *    a series keeps its colour when filters change (colour follows the entity)
 *  - one y-axis per chart, thin 2px lines, 4px rounded bar ends, hairline grid
 *  - a legend for 2+ series, hover tooltips on every chart, values in text ink
 *  - magnitude (cohort retention) uses ONE hue light -> dark
 */

import { ArrowDownRight, ArrowUpRight, Minus } from "lucide-react";
import { useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { cx } from "./ui";

export const SERIES = ["#2a78d6", "#eb6834", "#1baf7a"] as const;
const GRID = "#e1e0d9";
const AXIS = "#c3c2b7";
const SEQUENTIAL = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7", "#3987e5",
  "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b"];

// --------------------------------------------------------------- stat tile
export function KpiCard({ label, value, delta, hint, invert = false, loading }: {
  label: string; value: string; delta?: number | null; hint?: string; invert?: boolean; loading?: boolean;
}) {
  const up = (delta ?? 0) > 0.0005;
  const down = (delta ?? 0) < -0.0005;
  const good = invert ? down : up;
  const bad = invert ? up : down;
  return (
    <div className="animate-in rounded-2xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.04)]">
      <p className="text-sm font-medium text-slate-500">{label}</p>
      {loading ? (
        <div className="mt-2 h-8 w-32 animate-pulse rounded-md bg-slate-100" />
      ) : (
        <p className="tabular mt-1.5 text-[28px] font-semibold leading-tight tracking-tight text-slate-900">{value}</p>
      )}
      <div className="mt-2 flex min-h-5 items-center gap-2 text-xs">
        {delta != null && !loading && (
          <span className={cx("inline-flex items-center gap-0.5 rounded-md px-1.5 py-0.5 font-medium",
            good && "bg-emerald-50 text-[#006300]", bad && "bg-red-50 text-red-700",
            !good && !bad && "bg-slate-100 text-slate-600")}>
            {up ? <ArrowUpRight className="size-3.5" /> : down ? <ArrowDownRight className="size-3.5" /> : <Minus className="size-3.5" />}
            {Math.abs(delta * 100).toFixed(1)}%
          </span>
        )}
        {hint && <span className="truncate text-slate-500">{hint}</span>}
      </div>
    </div>
  );
}

// ----------------------------------------------------------------- tooltip
interface TipItem { name?: string | number; value?: number | string; color?: string; dataKey?: string | number }

function ChartTooltip({ active, payload, label, format, labelFormat }: {
  active?: boolean; payload?: TipItem[]; label?: string | number;
  format: (v: number) => string; labelFormat?: (l: string) => string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="min-w-44 rounded-xl border border-slate-200 bg-white/95 px-3 py-2.5 text-xs shadow-lg backdrop-blur">
      <p className="mb-1.5 font-medium text-slate-900">{labelFormat ? labelFormat(String(label)) : label}</p>
      {payload.map((p) => (
        <div key={String(p.dataKey)} className="flex items-center justify-between gap-4 py-0.5">
          <span className="flex items-center gap-2 text-slate-600">
            <span className="size-2.5 rounded-full" style={{ background: p.color }} />{p.name}
          </span>
          <span className="tabular font-medium text-slate-900">{format(Number(p.value))}</span>
        </div>
      ))}
    </div>
  );
}

export function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
      {items.map((i) => (
        <span key={i.label} className="inline-flex items-center gap-1.5">
          <span className="h-0.5 w-3 rounded-full" style={{ background: i.color, height: 3 }} />{i.label}
        </span>
      ))}
    </div>
  );
}

// ------------------------------------------------------------- time series
export interface SeriesDef { key: string; label: string; color: string }

export function TimeSeriesChart({ data, x, series, format, tickFormat, xFormat, height = 280 }: {
  data: Record<string, number | string>[]; x: string; series: SeriesDef[];
  format: (v: number) => string; tickFormat: (v: number) => string; xFormat: (v: string) => string; height?: number;
}) {
  return (
    <div>
      {series.length > 1 && <div className="mb-3"><Legend items={series.map((s) => ({ label: s.label, color: s.color }))} /></div>}
      <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey={x} tickFormatter={xFormat} stroke={AXIS} tickLine={false} axisLine={{ stroke: AXIS }} minTickGap={24} />
            <YAxis tickFormatter={tickFormat} stroke={AXIS} tickLine={false} axisLine={false} width={56} />
            <Tooltip content={<ChartTooltip format={format} labelFormat={xFormat} />} cursor={{ stroke: AXIS, strokeWidth: 1 }} />
            {series.map((s) => (
              <Line key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={s.color} strokeWidth={2}
                dot={data.length <= 2 ? { r: 4, fill: s.color, stroke: "#fff", strokeWidth: 2 } : false}
                activeDot={{ r: 5, stroke: "#fff", strokeWidth: 2 }} isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

export function StackedBarChart({ data, x, series, format, xFormat, height = 260 }: {
  data: Record<string, number | string>[]; x: string; series: SeriesDef[];
  format: (v: number) => string; xFormat: (v: string) => string; height?: number;
}) {
  return (
    <div>
      <div className="mb-3"><Legend items={series.map((s) => ({ label: s.label, color: s.color }))} /></div>
      <div style={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }} barCategoryGap="28%">
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey={x} tickFormatter={xFormat} stroke={AXIS} tickLine={false} axisLine={{ stroke: AXIS }} minTickGap={12} />
            <YAxis tickFormatter={(v) => format(Number(v))} stroke={AXIS} tickLine={false} axisLine={false} width={44} allowDecimals={false} />
            <Tooltip content={<ChartTooltip format={format} labelFormat={xFormat} />} />
            {series.map((s, i) => (
              <Bar key={s.key} dataKey={s.key} name={s.label} stackId="a" fill={s.color} stroke="#ffffff" strokeWidth={2}
                radius={i === series.length - 1 ? [4, 4, 0, 0] : 0} isAnimationActive={false} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

// --------------------------------------------------------- ranked bar list
/** Horizontal ranked bars in ONE colour (nominal categories never get a value ramp). */
export function BarList({ items, format, color = SERIES[0], secondary }: {
  items: { label: string; value: number; sub?: string }[]; format: (v: number) => string; color?: string;
  secondary?: (i: { label: string; value: number; sub?: string }) => React.ReactNode;
}) {
  const max = Math.max(...items.map((i) => i.value), 0) || 1;
  const total = items.reduce((s, i) => s + i.value, 0) || 1;
  return (
    <ul className="space-y-3">
      {items.map((i) => (
        <li key={i.label} className="group" title={`${i.label}: ${format(i.value)} (${((i.value / total) * 100).toFixed(1)}%)`}>
          <div className="mb-1 flex items-baseline justify-between gap-3 text-sm">
            <span className="truncate text-slate-700">{i.label}{i.sub && <span className="ml-2 text-xs text-slate-400">{i.sub}</span>}</span>
            <span className="tabular shrink-0 font-medium text-slate-900">{secondary ? secondary(i) : format(i.value)}</span>
          </div>
          <div className="h-2 rounded-full bg-slate-100">
            <div className="h-2 rounded-full transition-[width] group-hover:opacity-80" style={{ width: `${(i.value / max) * 100}%`, background: color }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------- cohort heatmap
export interface CohortRow { cohort_month: string; cohort_size: number; months: { offset: number; active_customers: number; retention_rate: number }[] }

export function CohortHeatmap({ cohorts, maxOffset = 12, monthLabel }: {
  cohorts: CohortRow[]; maxOffset?: number; monthLabel: (ym: string) => string;
}) {
  const [hover, setHover] = useState<string | null>(null);
  const offsets = Array.from({ length: maxOffset + 1 }, (_, i) => i);
  const shade = (rate: number) => SEQUENTIAL[Math.min(SEQUENTIAL.length - 1, Math.round(rate * (SEQUENTIAL.length - 1)))];
  return (
    <div className="overflow-x-auto">
      <table className={cx("border-separate border-spacing-[2px] text-xs", maxOffset >= 8 ? "w-full" : "w-auto")}>
        <thead>
          <tr>
            <th className="min-w-24 px-2 py-1.5 text-left font-medium text-slate-500">Cohort</th>
            <th className="px-2 py-1.5 text-right font-medium text-slate-500">Customers</th>
            {offsets.map((o) => <th key={o} className="min-w-14 px-1 py-1.5 text-center font-medium text-slate-500">M{o}</th>)}
          </tr>
        </thead>
        <tbody>
          {cohorts.map((c) => {
            const byOffset = new Map(c.months.map((m) => [m.offset, m]));
            return (
              <tr key={c.cohort_month}>
                <td className="whitespace-nowrap px-2 py-1 font-medium text-slate-700">{monthLabel(c.cohort_month)}</td>
                <td className="tabular px-2 py-1 text-right text-slate-500">{c.cohort_size}</td>
                {offsets.map((o) => {
                  const m = byOffset.get(o);
                  const id = `${c.cohort_month}-${o}`;
                  if (!m) return <td key={o} className="rounded bg-slate-50" />;
                  const dark = m.retention_rate >= 0.45;
                  return (
                    <td key={o} onMouseEnter={() => setHover(id)} onMouseLeave={() => setHover(null)}
                      className={cx("tabular relative h-8 rounded text-center font-medium", dark ? "text-white" : "text-slate-800",
                        hover === id && "ring-2 ring-slate-900/70")}
                      style={{ background: shade(m.retention_rate) }}
                      aria-label={`${monthLabel(c.cohort_month)} cohort, month ${o}: ${m.active_customers} of ${c.cohort_size} active (${Math.round(m.retention_rate * 100)}%)`}>
                      {Math.round(m.retention_rate * 100)}
                      {hover === id && (
                        <span className="pointer-events-none absolute bottom-full left-1/2 z-10 mb-2 -translate-x-1/2 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-left text-xs font-normal text-slate-700 shadow-lg">
                          <b className="text-slate-900">{monthLabel(c.cohort_month)}</b> · month {o}<br />
                          {m.active_customers} of {c.cohort_size} customers ordered ({(m.retention_rate * 100).toFixed(1)}%)
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
      <div className="mt-3 flex items-center gap-2 text-xs text-slate-500">
        <span>0%</span>
        <div className="h-2 w-40 rounded-full" style={{ background: `linear-gradient(to right, ${SEQUENTIAL.join(",")})` }} />
        <span>100% of the cohort ordered that month</span>
      </div>
    </div>
  );
}

// -------------------------------------------------------- segmented bar
/** Part-to-whole in one thin bar (orders by status), with a legend that names every part. */
export function SegmentBar({ parts, format }: { parts: { label: string; value: number; color: string }[]; format: (v: number) => string }) {
  const total = parts.reduce((s, p) => s + p.value, 0) || 1;
  return (
    <div>
      <div className="flex h-3 w-full gap-[2px] overflow-hidden rounded-full">
        {parts.filter((p) => p.value > 0).map((p) => (
          <div key={p.label} title={`${p.label}: ${format(p.value)} (${((p.value / total) * 100).toFixed(1)}%)`}
            style={{ width: `${(p.value / total) * 100}%`, background: p.color }} />
        ))}
      </div>
      <ul className="mt-4 space-y-2.5">
        {parts.map((p) => (
          <li key={p.label} className="flex items-center justify-between gap-2 text-sm">
            <span className="flex items-center gap-2 capitalize text-slate-600"><span className="size-2.5 rounded-full" style={{ background: p.color }} />{p.label}</span>
            <span className="tabular font-medium text-slate-900">{format(p.value)} <span className="font-normal text-slate-400">{((p.value / total) * 100).toFixed(0)}%</span></span>
          </li>
        ))}
      </ul>
    </div>
  );
}
