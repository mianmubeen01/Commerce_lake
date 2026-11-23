"use client";

import { AlertTriangle, ArrowRight, CheckCircle2, Clock, Database, PlugZap, ShieldCheck, Workflow } from "lucide-react";
import Link from "next/link";
import { KpiCard, SERIES, TimeSeriesChart } from "@/components/charts";
import { Badge, Card, EmptyState, ErrorBanner, PageHeader, RefreshButton, Skeleton, StatusBadge, cx } from "@/components/ui";
import { useAuth } from "@/lib/auth";
import { ago, money, moneyCompact, monthLabel, num, pct } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { Overview, SalesDashboard } from "@/lib/types";

function HealthTile({ icon: Icon, label, value, tone, href, sub }: {
  icon: React.ElementType; label: string; value: React.ReactNode; tone: "good" | "warning" | "critical" | "neutral"; href: string; sub?: string;
}) {
  const ring = { good: "bg-emerald-50 text-[#006300]", warning: "bg-amber-50 text-amber-700", critical: "bg-red-50 text-red-700", neutral: "bg-slate-100 text-slate-600" }[tone];
  return (
    <Link href={href} className="group flex items-center gap-4 rounded-xl border border-slate-200/80 bg-white p-4 transition hover:border-slate-300 hover:shadow-sm">
      <span className={cx("flex size-10 items-center justify-center rounded-xl", ring)}><Icon className="size-5" /></span>
      <div className="min-w-0 flex-1">
        <p className="text-xs font-medium text-slate-500">{label}</p>
        <p className="tabular text-lg font-semibold text-slate-900">{value}</p>
        {sub && <p className="truncate text-xs text-slate-500">{sub}</p>}
      </div>
      <ArrowRight className="size-4 text-slate-300 transition group-hover:translate-x-0.5 group-hover:text-slate-500" />
    </Link>
  );
}

export default function OverviewPage() {
  const { user } = useAuth();
  const overview = useApi<Overview>("/overview", 20_000);
  const sales = useApi<SalesDashboard>("/analytics/sales?grain=month&start=2024-01-01");
  const o = overview.data;
  const s = sales.data;
  const hour = new Date().getHours();
  const greeting = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";

  return (
    <>
      <PageHeader eyebrow="Overview" title={`${greeting}, ${user?.full_name.split(" ")[0]}`}
        description={o?.warehouse_updated_at
          ? <>Warehouse last rebuilt <b className="font-medium text-slate-700">{ago(o.warehouse_updated_at)}</b>. Numbers below cover all data in the warehouse.</>
          : "The warehouse has not been built yet. Register a source and run the pipeline to get started."}
        actions={<RefreshButton onClick={() => { overview.reload(); sales.reload(); }} loading={overview.loading} />} />

      {overview.error && <div className="mb-6"><ErrorBanner message={overview.error} onRetry={overview.reload} /></div>}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiCard label="Net revenue" value={money(s?.kpis.net_revenue)} loading={!s} hint="all time" />
        <KpiCard label="Orders" value={num(s?.kpis.total_orders)} loading={!s} hint={s ? `${num(s.kpis.cancelled_orders)} cancelled` : undefined} />
        <KpiCard label="Average order value" value={money(s?.kpis.average_order_value, true)} loading={!s} hint="completed + processing" />
        <KpiCard label="Refunds" value={money(s?.kpis.refunds)} loading={!s} invert
          hint={s && s.kpis.gross_revenue ? `${pct(s.kpis.refunds / s.kpis.gross_revenue)} of gross` : undefined} />
      </div>

      <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-3">
        <Card className="xl:col-span-2" title="Revenue by month" description="Gross vs net revenue (after discounts and refunds)"
          action={<Link href="/sales" className="text-xs font-medium text-brand-600 hover:text-brand-700">Open sales dashboard →</Link>}>
          {sales.error ? <ErrorBanner message={sales.error} onRetry={sales.reload} />
            : !s ? <Skeleton className="h-72" />
            : !s.has_data ? <EmptyState icon={<Database className="size-5" />} title="No sales yet" description="Run the pipeline to load data into the warehouse." />
            : <TimeSeriesChart data={s.series} x="period" xFormat={monthLabel} format={(v) => money(v)} tickFormat={moneyCompact}
                series={[{ key: "gross_revenue", label: "Gross revenue", color: SERIES[0] }, { key: "net_revenue", label: "Net revenue", color: SERIES[1] }]} />}
        </Card>

        <Card title="Platform health" description="Live status of the data platform">
          {!o ? <div className="space-y-3">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-16" />)}</div> : (
            <div className="space-y-3">
              <HealthTile icon={PlugZap} label="Sources passing their test" href="/sources"
                value={`${o.sources.healthy} / ${o.sources.total}`} tone={o.sources.total && o.sources.healthy === o.sources.total ? "good" : "warning"} />
              <HealthTile icon={Workflow} label="Pipeline runs · last 24 h" href="/pipelines"
                value={<>{o.runs_24h.success} ok{o.runs_24h.failed > 0 && <span className="text-red-600"> · {o.runs_24h.failed} failed</span>}</>}
                tone={o.runs_24h.failed ? "critical" : "good"} sub={o.runs_24h.running ? `${o.runs_24h.running} running now` : undefined} />
              <HealthTile icon={Clock} label="Dataset freshness" href="/monitoring"
                value={`${o.freshness.fresh} fresh`} sub={[o.freshness.stale && `${o.freshness.stale} stale`, o.freshness.never && `${o.freshness.never} never loaded`].filter(Boolean).join(" · ") || "all datasets up to date"}
                tone={o.freshness.stale ? "warning" : o.freshness.never ? "neutral" : "good"} />
              <HealthTile icon={ShieldCheck} label="Records passing validation" href="/quality"
                value={o.quality.valid_rate == null ? "–" : pct(o.quality.valid_rate, 2)}
                sub={`${num(o.quality.quarantine_total)} in quarantine`} tone={o.quality.valid_rate == null ? "neutral" : o.quality.valid_rate > 0.95 ? "good" : "warning"} />
            </div>
          )}
        </Card>
      </div>

      <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-2">
        <Card title="Latest warehouse build" description="dbt build: staging + warehouse + marts, with every test">
          {!o ? <Skeleton className="h-24" /> : !o.last_transform ? (
            <EmptyState title="No build yet" description="A build runs after every successful pipeline load." />
          ) : (
            <div className="flex flex-wrap items-center gap-6">
              <StatusBadge status={o.last_transform.status} />
              <div><p className="text-xs text-slate-500">Models</p><p className="tabular text-lg font-semibold">{o.last_transform.models_built}</p></div>
              <div><p className="text-xs text-slate-500">Tests passed</p><p className="tabular text-lg font-semibold text-[#006300]">{o.last_transform.tests_passed}</p></div>
              <div><p className="text-xs text-slate-500">Tests failed</p><p className={cx("tabular text-lg font-semibold", o.last_transform.tests_failed ? "text-red-600" : "text-slate-900")}>{o.last_transform.tests_failed}</p></div>
              <div><p className="text-xs text-slate-500">Started</p><p className="text-sm font-medium">{ago(o.last_transform.started_at)}</p></div>
              {o.last_transform.error_message && <p className="w-full rounded-lg bg-red-50 p-3 font-mono text-xs text-red-800">{o.last_transform.error_message}</p>}
            </div>
          )}
        </Card>

        <Card title="Recent failures" description="Failed loads are safe: no data was kept and the checkpoint did not move"
          action={o && o.open_alerts > 0 ? <Link href="/monitoring"><Badge tone="critical" icon={<AlertTriangle className="size-3" />}>{o.open_alerts} open alerts</Badge></Link> : undefined}>
          {!o ? <Skeleton className="h-24" /> : o.recent_failures.length === 0 ? (
            <div className="flex items-center gap-3 rounded-xl bg-emerald-50/60 p-4 text-sm text-[#006300]"><CheckCircle2 className="size-5" />No failed runs. Everything loaded cleanly.</div>
          ) : (
            <ul className="divide-y divide-slate-100">
              {o.recent_failures.map((f) => (
                <li key={f.run_id} className="flex items-start gap-3 py-2.5">
                  <StatusBadge status="failed" />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-medium text-slate-900">{f.source}.{f.dataset} <span className="font-normal text-slate-400">· run {f.run_id} · {ago(f.at)}</span></p>
                    <p className="truncate text-xs text-slate-500">{f.error}</p>
                  </div>
                  <Link href={`/pipelines?run=${f.run_id}`} className="shrink-0 text-xs font-medium text-brand-600 hover:text-brand-700">Investigate →</Link>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
    </>
  );
}
