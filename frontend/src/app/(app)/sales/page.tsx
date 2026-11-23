"use client";

import { Info, PackageSearch } from "lucide-react";
import { BarList, KpiCard, SERIES, SegmentBar, TimeSeriesChart } from "@/components/charts";
import { FilterBar, useFilters } from "@/components/filters";
import { Card, EmptyState, ErrorBanner, PageHeader, Segmented, Skeleton, Table, Td, Th } from "@/components/ui";
import { query } from "@/lib/api";
import { delta, money, moneyCompact, num, periodLabel, pct } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { SalesDashboard } from "@/lib/types";
import { useState } from "react";

const STATUS_COLORS: Record<string, string> = {
  completed: SERIES[0], processing: SERIES[1], pending: SERIES[2], cancelled: "#a3a3a3",
};

export default function SalesPage() {
  const { options, optionsError, state, setState } = useFilters("month");
  const path = state ? `/analytics/sales${query({ start: state.start, end: state.end, segment: state.segment, grain: state.grain })}` : null;
  const { data, error, reload, loading } = useApi<SalesDashboard>(path, undefined, true);
  const [metric, setMetric] = useState<"revenue" | "orders">("revenue");
  const k = data?.kpis;
  const p = data?.previous;
  const vs = "vs prior period";

  return (
    <>
      <PageHeader eyebrow="Analytics" title="Sales" description="Revenue, orders and best-selling products from the warehouse. Pick a period and segment; exports use the same filters." />
      {optionsError && <div className="mb-6"><ErrorBanner message={optionsError} /></div>}
      {options && state ? <FilterBar options={options} state={state} setState={setState} showGrain exports={[
        { report: "sales_kpis", label: "KPI summary" }, { report: "sales_by_period", label: "Revenue by period" },
        { report: "top_products", label: "Revenue by product" }, { report: "sales_by_category", label: "Revenue by category" },
        { report: "orders_by_status", label: "Orders by status" },
      ]} /> : <Skeleton className="mb-6 h-16" />}

      {error && <div className="mb-6"><ErrorBanner message={error} onRetry={reload} /></div>}

      <div className={loading && data ? "opacity-60 transition-opacity" : "transition-opacity"}>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
          <KpiCard label="Net revenue" value={money(k?.net_revenue)} loading={!k} delta={k && p ? delta(k.net_revenue, p.net_revenue) : null} hint={vs} />
          <KpiCard label="Gross revenue" value={money(k?.gross_revenue)} loading={!k} delta={k && p ? delta(k.gross_revenue, p.gross_revenue) : null} hint={vs} />
          <KpiCard label="Total orders" value={num(k?.total_orders)} loading={!k} delta={k && p ? delta(k.total_orders, p.total_orders) : null} hint={vs} />
          <KpiCard label="Average order value" value={money(k?.average_order_value, true)} loading={!k} delta={k && p ? delta(k.average_order_value, p.average_order_value) : null} hint={vs} />
          <KpiCard label="Refunds" value={money(k?.refunds)} loading={!k} invert delta={k && p ? delta(k.refunds, p.refunds) : null}
            hint={k && k.gross_revenue ? `${pct(k.refunds / k.gross_revenue)} of gross` : vs} />
        </div>

        {data && !data.has_data ? (
          <div className="mt-6"><EmptyState icon={<PackageSearch className="size-5" />} title="No orders in this period"
            description="Try a longer period or another segment. If the warehouse is empty, run the pipeline first." /></div>
        ) : (
          <>
            <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-3">
              <Card className="xl:col-span-2" title={metric === "revenue" ? "Revenue over time" : "Orders over time"}
                description={metric === "revenue" ? "Gross = item totals · Net = gross − discounts − refunds" : "Orders placed (any status) vs revenue orders (completed + processing)"}
                action={<Segmented label="Metric" value={metric} onChange={setMetric} options={[{ value: "revenue", label: "Revenue" }, { value: "orders", label: "Orders" }]} />}>
                {!data ? <Skeleton className="h-72" /> : metric === "revenue" ? (
                  <TimeSeriesChart data={data.series} x="period" xFormat={(v) => periodLabel(v, state?.grain ?? "month")} format={(v) => money(v)} tickFormat={moneyCompact}
                    series={[{ key: "gross_revenue", label: "Gross revenue", color: SERIES[0] }, { key: "net_revenue", label: "Net revenue", color: SERIES[1] }, { key: "refunds", label: "Refunds", color: SERIES[2] }]} />
                ) : (
                  <TimeSeriesChart data={data.series} x="period" xFormat={(v) => periodLabel(v, state?.grain ?? "month")} format={num} tickFormat={(v) => num(v)}
                    series={[{ key: "orders", label: "All orders", color: SERIES[0] }, { key: "revenue_orders", label: "Revenue orders", color: SERIES[1] }]} />
                )}
              </Card>
              <Card title="Orders by status" description="Share of orders placed in the period">
                {!data ? <Skeleton className="h-40" /> : (
                  <SegmentBar format={num} parts={["completed", "processing", "pending", "cancelled"].map((s) => ({
                    label: s, value: data.by_status.find((x) => x.status === s)?.orders ?? 0, color: STATUS_COLORS[s],
                  }))} />
                )}
                {data && (
                  <div className="mt-6 border-t border-slate-100 pt-5">
                    <p className="mb-3 text-xs font-medium uppercase tracking-wide text-slate-500">Net revenue by segment</p>
                    <BarList format={(v) => money(v)} items={data.by_segment.map((s) => ({ label: s.segment, value: s.net_revenue, sub: `${num(s.orders)} orders` }))} />
                  </div>
                )}
              </Card>
            </div>

            <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-3">
              <Card className="xl:col-span-2" title="Top products" description="Item revenue of completed + processing orders (before order-level discounts)" padded={false}>
                {!data ? <div className="p-5"><Skeleton className="h-64" /></div> : (
                  <Table>
                    <thead><tr><Th className="pl-5">#</Th><Th>Product</Th><Th>Category</Th><Th right>Units</Th><Th right>Orders</Th><Th right className="pr-5">Revenue</Th></tr></thead>
                    <tbody>
                      {data.top_products.map((t, i) => (
                        <tr key={t.product_id} className="hover:bg-slate-50/60">
                          <Td className="pl-5 text-slate-400">{i + 1}</Td>
                          <Td><p className="font-medium text-slate-900">{t.product_name}</p><p className="text-xs text-slate-400">{t.brand} · {t.product_id}</p></Td>
                          <Td>{t.category}</Td>
                          <Td right>{num(t.units)}</Td>
                          <Td right>{num(t.orders)}</Td>
                          <Td right className="pr-5 font-medium text-slate-900">{money(t.item_revenue, true)}</Td>
                        </tr>
                      ))}
                    </tbody>
                  </Table>
                )}
              </Card>
              <Card title="Revenue by category" description="Item revenue, same basis as top products">
                {!data ? <Skeleton className="h-64" /> : <BarList format={(v) => money(v)} items={data.by_category.map((c) => ({ label: c.category, value: c.item_revenue, sub: `${num(c.units)} units` }))} />}
              </Card>
            </div>

            <p className="mt-6 flex items-start gap-2 text-xs text-slate-500">
              <Info className="mt-0.5 size-3.5 shrink-0" />
              Revenue is attributed to the order date (UTC). Refunds count against the order they belong to. Pending and cancelled orders bring no revenue. Full definitions: docs/metrics.md.
            </p>
          </>
        )}
      </div>
    </>
  );
}
