"use client";

import { Info, Users } from "lucide-react";
import { BarList, CohortHeatmap, KpiCard, SERIES, StackedBarChart } from "@/components/charts";
import { FilterBar, useFilters } from "@/components/filters";
import { Badge, Card, EmptyState, ErrorBanner, PageHeader, Skeleton, Table, Td, Th } from "@/components/ui";
import { query } from "@/lib/api";
import { delta, money, monthLabel, num, pct } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import type { CustomerDashboard } from "@/lib/types";

export default function CustomersPage() {
  const { options, optionsError, state, setState } = useFilters("month");
  const path = state ? `/analytics/customers${query({ start: state.start, end: state.end, segment: state.segment })}` : null;
  const { data, error, reload, loading } = useApi<CustomerDashboard>(path, undefined, true);
  const k = data?.kpis;
  const p = data?.previous;
  const vs = "vs prior period";

  return (
    <>
      <PageHeader eyebrow="Analytics" title="Customers" description="Acquisition, retention and cohorts. A customer's cohort is the month of their first non-cancelled order." />
      {optionsError && <div className="mb-6"><ErrorBanner message={optionsError} /></div>}
      {options && state ? <FilterBar options={options} state={state} setState={setState} exports={[
        { report: "customer_kpis", label: "KPI summary" }, { report: "customers_monthly", label: "New vs returning by month" },
        { report: "cohorts", label: "Cohort retention" }, { report: "customers_by_segment", label: "Customers by segment" },
        { report: "top_customers", label: "Revenue by customer" },
      ]} /> : <Skeleton className="mb-6 h-16" />}
      {error && <div className="mb-6"><ErrorBanner message={error} onRetry={reload} /></div>}

      <div className={loading && data ? "opacity-60 transition-opacity" : "transition-opacity"}>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
          <KpiCard label="Total customers" value={num(k?.total_customers)} loading={!k} hint="signed up by period end" />
          <KpiCard label="New customers" value={num(k?.new_customers)} loading={!k} delta={k && p ? delta(k.new_customers, p.new_customers) : null} hint={vs} />
          <KpiCard label="Returning customers" value={num(k?.returning_customers)} loading={!k} delta={k && p ? delta(k.returning_customers, p.returning_customers) : null} hint={vs} />
          <KpiCard label="Repeat purchase rate" value={pct(k?.repeat_purchase_rate)} loading={!k} delta={k && p ? delta(k.repeat_purchase_rate, p.repeat_purchase_rate) : null}
            hint={k ? `${num(k.repeat_customers)} of ${num(k.active_customers)} buyers` : undefined} />
          <KpiCard label="Customer revenue" value={money(k?.customer_revenue)} loading={!k} delta={k && p ? delta(k.customer_revenue, p.customer_revenue) : null}
            hint={k ? `${money(k.revenue_per_customer, true)} per buyer` : undefined} />
        </div>

        {data && !data.has_data ? (
          <div className="mt-6"><EmptyState icon={<Users className="size-5" />} title="No customers yet" description="Run the pipeline to load customers and orders." /></div>
        ) : (
          <>
            <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-3">
              <Card className="xl:col-span-2" title="New vs returning customers" description="Customers who placed a non-cancelled order, per month">
                {!data ? <Skeleton className="h-64" /> : data.monthly.length === 0 ? <EmptyState title="No activity in this period" /> : (
                  <StackedBarChart data={data.monthly} x="year_month" xFormat={monthLabel} format={num}
                    series={[{ key: "new_customers", label: "New", color: SERIES[0] }, { key: "returning_customers", label: "Returning", color: SERIES[1] }]} />
                )}
              </Card>
              <Card title="Segments" description="Customers and revenue per segment">
                {!data ? <Skeleton className="h-64" /> : (
                  <BarList format={(v) => money(v)} items={data.by_segment.map((s) => ({ label: s.segment, value: s.net_revenue }))}
                    secondary={(i) => {
                      const seg = data.by_segment.find((s) => s.segment === i.label)!;
                      return <span>{money(i.value)} <span className="font-normal text-slate-400">· {num(seg.active_customers)}/{num(seg.customers)} active</span></span>;
                    }} />
                )}
              </Card>
            </div>

            <Card className="mt-6" title="Cohort retention" description="Share of each cohort that ordered again N months after their first order (M0 is always 100%)">
              {!data ? <Skeleton className="h-72" /> : data.cohorts.length === 0 ? <EmptyState title="No cohorts start in this period" description="Pick a longer period to see more cohorts." /> : (
                <CohortHeatmap cohorts={[...data.cohorts].reverse()} monthLabel={monthLabel} maxOffset={Math.min(12, Math.max(...data.cohorts.map((c) => c.months.at(-1)?.offset ?? 0)))} />
              )}
            </Card>

            <Card className="mt-6" title="Top customers" description="By net revenue in the period" padded={false}>
              {!data ? <div className="p-5"><Skeleton className="h-64" /></div> : (
                <Table>
                  <thead><tr><Th className="pl-5">Customer</Th><Th>Segment</Th><Th>Country</Th><Th>Cohort</Th><Th right>Orders</Th><Th right className="pr-5">Net revenue</Th></tr></thead>
                  <tbody>
                    {data.top_customers.map((c) => (
                      <tr key={c.customer_id} className="hover:bg-slate-50/60">
                        <Td className="pl-5"><p className="font-medium text-slate-900">{c.customer_name}</p><p className="text-xs text-slate-400">{c.customer_id}</p></Td>
                        <Td><Badge tone={c.segment === "vip" ? "brand" : "neutral"}>{c.segment}</Badge></Td>
                        <Td>{c.country}</Td>
                        <Td>{c.cohort_month ? monthLabel(c.cohort_month) : "–"}</Td>
                        <Td right>{num(c.orders)}</Td>
                        <Td right className="pr-5 font-medium text-slate-900">{money(c.net_revenue, true)}</Td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              )}
            </Card>

            <p className="mt-6 flex items-start gap-2 text-xs text-slate-500">
              <Info className="mt-0.5 size-3.5 shrink-0" />
              New = first non-cancelled order inside the period. Returning = ordered in the period and before it. Repeat purchase rate = share of the period&apos;s buyers with 2+ orders up to the period end. Definitions: docs/metrics.md.
            </p>
          </>
        )}
      </div>
    </>
  );
}
