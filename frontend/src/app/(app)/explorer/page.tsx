"use client";

import { Download, Lock, Play, Search, Table2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Badge, Button, Card, EmptyState, ErrorBanner, PageHeader, Skeleton, Textarea, cx, useToast } from "@/components/ui";
import { download, post } from "@/lib/api";
import { num } from "@/lib/format";
import { timed, useApi } from "@/lib/hooks";

interface TableInfo { schema_name: string; table: string; columns: { name: string; data_type: string }[] }
interface QueryResult { columns: string[]; rows: unknown[][]; row_count: number; truncated: boolean }

const EXAMPLES = [
  { label: "Revenue by month", sql: "select year_month, sum(net_revenue) as net_revenue, sum(orders) as orders\nfrom mart_sales_daily\ngroup by 1\norder by 1" },
  { label: "Best customers", sql: "select customer_id, customer_name, segment, order_count\nfrom dim_customer\norder by order_count desc\nlimit 20" },
  { label: "Refund reasons", sql: "select reason, count(*) as refunds, sum(refund_amount) as amount\nfrom fact_refunds\ngroup by 1\norder by amount desc" },
  { label: "Stock running low", sql: "select product_name, category, stock_on_hand, stock_as_of\nfrom dim_product\nwhere stock_on_hand < 20\norder by stock_on_hand" },
];

const TYPE_SHORT: Record<string, string> = {
  "character varying": "text", text: "text", integer: "int", bigint: "int", numeric: "num", boolean: "bool",
  date: "date", "timestamp with time zone": "time", "double precision": "num",
};

function describe(table: string) {
  if (table.startsWith("stg_")) return "Clean, typed, latest version per key";
  if (table.startsWith("dim_")) return "Dimension: who / what / when";
  if (table.startsWith("fact_")) return "Fact: what happened, how much";
  if (table.startsWith("mart_")) return "Pre-aggregated for dashboards";
  return "";
}

export default function ExplorerPage() {
  const tables = useApi<TableInfo[]>("/warehouse/tables");
  const [picked, setSelected] = useState<TableInfo | null>(null);
  const [filter, setFilter] = useState("");
  const [sql, setSql] = useState(EXAMPLES[0].sql);
  const [result, setResult] = useState<QueryResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [elapsed, setElapsed] = useState<number | null>(null);
  const toast = useToast();

  const grouped = useMemo(() => {
    const out: Record<string, TableInfo[]> = {};
    for (const t of tables.data ?? []) {
      if (filter && !t.table.includes(filter.toLowerCase())) continue;
      (out[t.schema_name] ??= []).push(t);
    }
    return out;
  }, [tables.data, filter]);

  async function run(text = sql) {
    setRunning(true);
    setError(null);
    try {
      const [out, ms] = await timed(() => post<QueryResult>("/warehouse/query", { sql: text, limit: 500 }));
      setResult(out);
      setElapsed(ms);
    } catch (e) {
      setError((e as Error).message);
      setResult(null);
    } finally {
      setRunning(false);
    }
  }

  function pick(t: TableInfo) {
    setSelected(t);
    const text = `select *\nfrom ${t.schema_name}.${t.table}\nlimit 100`;
    setSql(text);
    run(text);
  }

  const selected = picked ?? tables.data?.find((t) => t.table === "fact_orders") ?? tables.data?.[0] ?? null;

  async function exportCsv() {
    try {
      if (selected && sql.trim() === `select *\nfrom ${selected.schema_name}.${selected.table}\nlimit 100`) {
        const name = await download(`/warehouse/export/${selected.schema_name}/${selected.table}.csv`);
        toast({ tone: "good", title: "Table downloaded", body: name });
      } else {
        await download("/warehouse/query", { method: "POST", body: JSON.stringify({ sql, limit: 1000, format: "csv" }) }, "query.csv");
        toast({ tone: "good", title: "Query result downloaded", body: "Up to 1,000 rows" });
      }
    } catch (e) {
      toast({ tone: "critical", title: "Download failed", body: (e as Error).message });
    }
  }

  return (
    <>
      <PageHeader eyebrow="Analytics" title="Dataset explorer"
        description="Browse the staging and warehouse tables, preview rows and run read-only SQL. Queries run as a database role that can only SELECT, and stop after 5 seconds."
        actions={<Badge tone="good" icon={<Lock className="size-3" />}>Read-only</Badge>} />

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[300px_1fr]">
        <Card title="Tables" description={tables.data ? `${tables.data.length} tables you can read` : undefined} padded={false}>
          <div className="px-4 pb-2 pt-3">
            <div className="relative">
              <Search className="absolute left-2.5 top-2.5 size-4 text-slate-400" />
              <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Find a table…" aria-label="Find a table"
                className="w-full rounded-lg border border-slate-200 py-2 pl-8 pr-3 text-sm focus:border-brand-500 focus:outline-none focus:ring-2 focus:ring-brand-500/20" />
            </div>
          </div>
          {tables.error && <div className="p-4"><ErrorBanner message={tables.error} onRetry={tables.reload} /></div>}
          {!tables.data && !tables.error && <div className="space-y-2 p-4">{[0, 1, 2, 3, 4].map((i) => <Skeleton key={i} className="h-8" />)}</div>}
          <div className="max-h-[640px] overflow-y-auto pb-3">
            {Object.entries(grouped).map(([schema, list]) => (
              <div key={schema} className="mt-2">
                <p className="px-4 py-1 text-[11px] font-semibold uppercase tracking-wider text-slate-400">{schema}</p>
                {list.map((t) => (
                  <button key={t.table} onClick={() => pick(t)}
                    className={cx("flex w-full items-center gap-2 px-4 py-1.5 text-left text-sm transition-colors",
                      selected?.table === t.table && selected.schema_name === schema ? "bg-brand-50 font-medium text-brand-700" : "text-slate-700 hover:bg-slate-50")}>
                    <Table2 className="size-3.5 shrink-0 text-slate-400" />
                    <span className="truncate font-mono text-[13px]">{t.table}</span>
                    <span className="ml-auto text-xs text-slate-400">{t.columns.length}</span>
                  </button>
                ))}
              </div>
            ))}
          </div>
        </Card>

        <div className="min-w-0 space-y-6">
          {selected && (
            <Card title={<span className="font-mono">{selected.schema_name}.{selected.table}</span>} description={describe(selected.table)}>
              <div className="flex flex-wrap gap-1.5">
                {selected.columns.map((c) => (
                  <span key={c.name} title={c.data_type} className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-slate-50 px-2 py-1 font-mono text-xs text-slate-700">
                    {c.name}<span className="text-[10px] text-slate-400">{TYPE_SHORT[c.data_type] ?? c.data_type}</span>
                  </span>
                ))}
              </div>
            </Card>
          )}

          <Card title="SQL" description="One SELECT (or WITH … SELECT). Tables are found without a schema name. Ctrl/⌘ + Enter runs it."
            action={<div className="flex gap-2">
              <Button size="sm" onClick={exportCsv} icon={<Download className="size-3.5" />}>CSV</Button>
              <Button size="sm" variant="primary" onClick={() => run()} loading={running} icon={<Play className="size-3.5" />}>Run</Button>
            </div>}>
            <Textarea aria-label="SQL query" value={sql} onChange={(e) => setSql(e.target.value)} rows={6} spellCheck={false}
              onKeyDown={(e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter") { e.preventDefault(); run(); } }} />
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <span className="text-xs text-slate-500">Try:</span>
              {EXAMPLES.map((x) => (
                <button key={x.label} onClick={() => { setSql(x.sql); run(x.sql); }}
                  className="rounded-full border border-slate-200 px-2.5 py-1 text-xs text-slate-600 hover:border-brand-200 hover:bg-brand-50 hover:text-brand-700">{x.label}</button>
              ))}
            </div>
          </Card>

          <Card title="Result" padded={false}
            description={result ? `${num(result.row_count)} row${result.row_count === 1 ? "" : "s"}${result.truncated ? " (more exist: showing the first 500)" : ""}${elapsed ? ` · ${(elapsed / 1000).toFixed(2)} s` : ""}` : undefined}>
            <div className="p-5 pt-4">
              {error && <ErrorBanner message={error} />}
              {!error && !result && !running && <EmptyState icon={<Table2 className="size-5" />} title="Run a query to see rows" description="Pick a table on the left or one of the examples." />}
              {running && !result && <Skeleton className="h-48" />}
            </div>
            {result && !error && (
              result.rows.length === 0 ? <div className="px-5 pb-5"><EmptyState title="The query returned no rows" /></div> : (
                <div className="max-h-[520px] overflow-auto border-t border-slate-100">
                  <table className="w-full text-left text-[13px]">
                    <thead className="sticky top-0 bg-slate-50">
                      <tr>{result.columns.map((c) => <th key={c} className="whitespace-nowrap border-b border-slate-200 px-3 py-2 font-mono text-xs font-medium text-slate-600">{c}</th>)}</tr>
                    </thead>
                    <tbody>
                      {result.rows.map((row, i) => (
                        <tr key={i} className="odd:bg-white even:bg-slate-50/40 hover:bg-brand-50/40">
                          {row.map((v, j) => (
                            <td key={j} className={cx("max-w-xs truncate whitespace-nowrap border-b border-slate-100 px-3 py-1.5",
                              typeof v === "number" || (typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v)) ? "tabular text-right font-mono text-xs" : "text-slate-700")}>
                              {v === null ? <span className="text-slate-300">null</span> : typeof v === "object" ? JSON.stringify(v) : String(v)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )
            )}
          </Card>
        </div>
      </div>
    </>
  );
}
