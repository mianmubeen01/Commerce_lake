"use client";

import { Download, RefreshCcw, ShieldCheck, ShieldAlert } from "lucide-react";
import { useMemo, useState } from "react";
import {
  Badge, Button, Callout, Card, EmptyState, ErrorBanner, Modal, PageHeader, RefreshButton, Select,
  Skeleton, StatusBadge, Table, Td, Th, cx, useToast,
} from "@/components/ui";
import { post, query } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { saveCsv } from "@/lib/csv";
import { dateTime, num, pct } from "@/lib/format";
import { urlParam, useApi } from "@/lib/hooks";
import { DATASETS, type QualityResult, type QuarantineRecord, type Source, type ValidationRun } from "@/lib/types";

export default function QualityPage() {
  const { can } = useAuth();
  const [dataset, setDataset] = useState("");
  const [picked, setSelected] = useState<number | null>(() => (urlParam("run") ? Number(urlParam("run")) : null));
  const [reprocessing, setReprocessing] = useState(false);
  const runs = useApi<ValidationRun[]>(`/validation-runs${query({ dataset, limit: 50 })}`, 10_000);

  const fallback = runs.data?.find((r) => r.rows_quarantined > 0) ?? runs.data?.[0];
  const selected = picked ?? fallback?.id ?? null;

  const totals = useMemo(() => {
    const list = runs.data ?? [];
    const checked = list.reduce((s, r) => s + r.rows_checked, 0);
    const bad = list.reduce((s, r) => s + r.rows_quarantined, 0);
    return { checked, bad, failed: list.filter((r) => r.status === "failed").length };
  }, [runs.data]);

  const run = runs.data?.find((r) => r.id === selected);

  return (
    <>
      <PageHeader eyebrow="Data operations" title="Data quality"
        description="Every ingestion run is validated: required fields, types, allowed values, duplicates and references. Bad records go to quarantine with every reason. Raw data is never changed."
        actions={<>
          <RefreshButton onClick={runs.reload} loading={runs.loading} />
          {can("operator") && <Button variant="primary" onClick={() => setReprocessing(true)} icon={<RefreshCcw className="size-4" />}>Reprocess after a fix</Button>}
        </>} />

      <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-3">
        <Stat label="Records checked" value={num(totals.checked)} sub="in the runs below" />
        <Stat label="Quarantined" value={num(totals.bad)} sub={totals.checked ? `${pct(totals.bad / totals.checked, 2)} of checked` : undefined} tone={totals.bad ? "warning" : "good"} />
        <Stat label="Failed validations" value={num(totals.failed)} sub="more than 10% bad = the source is broken" tone={totals.failed ? "critical" : "good"} />
      </div>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <Card title="Validation runs" padded={false}
          action={<Select aria-label="Dataset" value={dataset} onChange={(e) => { setDataset(e.target.value); setSelected(null); }} className="w-36">
            <option value="">All datasets</option>{DATASETS.map((d) => <option key={d} value={d}>{d}</option>)}
          </Select>}>
          {runs.error && <div className="p-5"><ErrorBanner message={runs.error} onRetry={runs.reload} /></div>}
          {!runs.data ? <div className="space-y-2 p-5">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-12" />)}</div>
            : runs.data.length === 0 ? <div className="p-5"><EmptyState icon={<ShieldCheck className="size-5" />} title="No validations yet" description="Validation runs after every ingestion." /></div> : (
            <ul className="max-h-[640px] divide-y divide-slate-100 overflow-y-auto">
              {runs.data.map((r) => {
                const rate = r.rows_checked ? r.rows_valid / r.rows_checked : 1;
                return (
                  <li key={r.id}>
                    <button onClick={() => setSelected(r.id)} className={cx("w-full px-5 py-3 text-left transition-colors", selected === r.id ? "bg-brand-50/60" : "hover:bg-slate-50")}>
                      <div className="flex items-center justify-between gap-3">
                        <span className="text-sm font-medium text-slate-900">{r.dataset} <span className="font-normal text-slate-400">· #{r.id} · ingest #{r.ingest_run_id}</span></span>
                        <StatusBadge status={r.status} />
                      </div>
                      <div className="mt-2 flex items-center gap-3">
                        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-red-100" title={`${pct(rate, 2)} valid`}>
                          <div className="h-full rounded-full bg-[#1baf7a]" style={{ width: `${rate * 100}%` }} />
                        </div>
                        <span className="tabular w-36 text-right text-xs text-slate-500">{num(r.rows_quarantined)} bad of {num(r.rows_checked)}</span>
                      </div>
                      <p className="mt-1 text-xs text-slate-400">{dateTime(r.started_at)} · {r.source}</p>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>

        <div className="min-w-0 space-y-6">
          {run ? <RunQuality run={run} /> : <Card><EmptyState title="Select a validation run" description="Its rules and quarantined records appear here." /></Card>}
        </div>
      </div>

      {reprocessing && <Reprocess onClose={() => setReprocessing(false)} onDone={() => { setReprocessing(false); runs.reload(); setSelected(null); }} />}
    </>
  );
}

function Stat({ label, value, sub, tone = "neutral" }: { label: string; value: string; sub?: string; tone?: "good" | "warning" | "critical" | "neutral" }) {
  const Icon = tone === "good" ? ShieldCheck : ShieldAlert;
  return (
    <div className="flex items-center gap-4 rounded-2xl border border-slate-200/80 bg-white p-5">
      <span className={cx("flex size-10 items-center justify-center rounded-xl",
        tone === "good" && "bg-emerald-50 text-[#006300]", tone === "warning" && "bg-amber-50 text-amber-700",
        tone === "critical" && "bg-red-50 text-red-700", tone === "neutral" && "bg-slate-100 text-slate-600")}><Icon className="size-5" /></span>
      <div><p className="text-sm text-slate-500">{label}</p><p className="tabular text-2xl font-semibold text-slate-900">{value}</p>{sub && <p className="text-xs text-slate-500">{sub}</p>}</div>
    </div>
  );
}

function RunQuality({ run }: { run: ValidationRun }) {
  const { can } = useAuth();
  const rules = useApi<QualityResult[]>(`/quality/results?validation_run_id=${run.id}&limit=500`);
  const records = useApi<QuarantineRecord[]>(`/quarantine?validation_run_id=${run.id}&limit=200`);
  const [expanded, setExpanded] = useState<number | null>(null);
  const sorted = [...(rules.data ?? [])].sort((a, b) => b.failed - a.failed || a.field.localeCompare(b.field));

  return (
    <>
      <Card title={`Rules · ${run.dataset} validation #${run.id}`} description={`${sorted.filter((r) => r.failed).length} of ${sorted.length} rules found problems`}
        action={<Button size="sm" icon={<Download className="size-3.5" />} disabled={!sorted.length}
          onClick={() => saveCsv(`quality_rules_validation_${run.id}.csv`, sorted.map((r) => ({ field: r.field, rule: r.rule, checked: r.checked, failed: r.failed, pass_rate: r.checked ? (r.checked - r.failed) / r.checked : null })))}>CSV</Button>} padded={false}>
        {run.error_message && <div className="px-5 pt-4"><Callout tone="warning" title="This validation failed">{run.error_message}</Callout></div>}
        {!rules.data ? <div className="p-5"><Skeleton className="h-40" /></div> : (
          <Table className="mt-2">
            <thead><tr><Th className="pl-5">Field</Th><Th>Rule</Th><Th right>Checked</Th><Th right>Failed</Th><Th className="pr-5">Pass rate</Th></tr></thead>
            <tbody>
              {sorted.map((q) => {
                const rate = q.checked ? (q.checked - q.failed) / q.checked : 1;
                return (
                  <tr key={q.id} className={q.failed ? "bg-red-50/30" : ""}>
                    <Td className="pl-5" mono>{q.field}</Td><Td>{q.rule}</Td><Td right>{num(q.checked)}</Td>
                    <Td right className={q.failed ? "font-medium text-red-600" : "text-slate-400"}>{num(q.failed)}</Td>
                    <Td className="pr-5"><span className="flex items-center gap-2">
                      <span className="h-1.5 w-20 overflow-hidden rounded-full bg-red-100"><span className="block h-full rounded-full bg-[#1baf7a]" style={{ width: `${rate * 100}%` }} /></span>
                      <span className="tabular text-xs text-slate-500">{pct(rate)}</span></span></Td>
                  </tr>
                );
              })}
            </tbody>
          </Table>
        )}
      </Card>

      <Card title="Quarantined records" description={can("admin") ? "Click a record to see its raw payload." : "Raw payloads are visible to admins only (they can contain personal data)."}
        action={<Button size="sm" icon={<Download className="size-3.5" />} disabled={!records.data?.length}
          onClick={() => saveCsv(`quarantine_validation_${run.id}.csv`, (records.data ?? []).map((r) => ({ dataset: r.dataset, record_key: r.record_key, source_location: r.source_location, source_position: r.source_position, issues: r.issues.map((i) => `${i.field}: ${i.message}${i.value ? ` (${i.value})` : ""}`).join("; ") })))}>CSV</Button>} padded={false}>
        {!records.data ? <div className="p-5"><Skeleton className="h-40" /></div> : records.data.length === 0 ? (
          <div className="p-5"><EmptyState icon={<ShieldCheck className="size-5" />} title="No quarantined records" description="Every record of this run passed all rules." /></div>
        ) : (
          <ul className="divide-y divide-slate-100">
            {records.data.map((rec) => (
              <li key={rec.id} className="px-5 py-3">
                <button className="w-full text-left" onClick={() => setExpanded(expanded === rec.id ? null : rec.id)} aria-expanded={expanded === rec.id}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-sm text-slate-900">{rec.record_key ?? <span className="text-red-600">(no key)</span>}</span>
                    <span className="text-xs text-slate-400">{rec.source_location}{rec.source_position != null && ` · row ${rec.source_position}`}</span>
                  </div>
                  <div className="mt-1.5 flex flex-wrap gap-1.5">
                    {rec.issues.map((i, n) => (
                      <Badge key={n} tone="critical"><span className="font-mono">{i.field}</span>&nbsp;{i.message}{i.value ? <span className="ml-1 max-w-40 truncate opacity-70">“{i.value}”</span> : null}</Badge>
                    ))}
                  </div>
                </button>
                {expanded === rec.id && rec.payload && (
                  <pre className="mt-3 max-h-60 overflow-auto rounded-lg bg-slate-900 p-3 text-xs text-slate-100">{JSON.stringify(rec.payload, null, 2)}</pre>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}

function Reprocess({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const sources = useApi<Source[]>("/sources");
  const [source, setSource] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const chosen = source || sources.data?.[0]?.name || "";

  async function go() {
    setBusy(true);
    try {
      const r = await post<{ message: string }>("/pipeline/reprocess", { source: chosen, with_transform: true });
      toast({ tone: "info", title: "Reprocessing started", body: r.message });
      onDone();
    } catch (e) {
      toast({ tone: "critical", title: "Could not start", body: (e as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open onClose={onClose} title="Reprocess quarantined data" footer={<>
      <Button variant="ghost" onClick={onClose}>Cancel</Button>
      <Button variant="primary" onClick={go} loading={busy} disabled={!chosen} icon={<RefreshCcw className="size-4" />}>Reprocess</Button>
    </>}>
      <div className="space-y-4 text-sm text-slate-600">
        <p>Use this <b>after you corrected a validation rule or a mapping</b>. Every ingestion run with quarantined records is validated again (parents first), then the warehouse is rebuilt.</p>
        <ul className="list-disc space-y-1 pl-5">
          <li>Raw data is never changed.</li>
          <li>Records that now pass flow into the warehouse; the rest stay in quarantine with their reasons.</li>
        </ul>
        <Select aria-label="Source" value={chosen} onChange={(e) => setSource(e.target.value)}>
          {sources.data?.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
        </Select>
      </div>
    </Modal>
  );
}
