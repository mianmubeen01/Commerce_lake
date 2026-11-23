"use client";

import { ArrowRight, Check, Database, Hammer, History, Play, RotateCcw, Workflow, XCircle } from "lucide-react";
import { useCallback, useState } from "react";
import {
  Badge, Button, Callout, Card, Drawer, EmptyState, ErrorBanner, Field, KeyValue, Modal, PageHeader,
  RefreshButton, Segmented, Select, Skeleton, StatusBadge, Table, Td, Th, cx, useToast,
} from "@/components/ui";
import { post, query } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago, dateTime, duration, num } from "@/lib/format";
import { urlParam, useApi } from "@/lib/hooks";
import { DATASETS, PARENTS, type DatasetResult, type Run, type RunDetail, type Source, type TransformRun } from "@/lib/types";

export default function PipelinesPage() {
  const { can } = useAuth();
  const [tab, setTab] = useState<"runs" | "builds">("runs");
  const [filters, setFilters] = useState({ source: "", dataset: "", status: "" });
  const [limit, setLimit] = useState(25);
  const [openRun, setOpenRun] = useState<number | null>(() => (urlParam("run") ? Number(urlParam("run")) : null));
  const [starting, setStarting] = useState(false);
  const toast = useToast();

  const runs = useApi<Run[]>(`/runs${query({ ...filters, limit })}`, 5000);
  const builds = useApi<TransformRun[]>("/transform-runs?limit=30", 5000);
  const sources = useApi<Source[]>("/sources");
  const [rebuilding, setRebuilding] = useState(false);

  const open = useCallback((id: number | null) => {
    setOpenRun(id);
    window.history.replaceState(null, "", id ? `/pipelines?run=${id}` : "/pipelines");
  }, []);

  async function rebuild() {
    setRebuilding(true);
    try {
      const r = await post<{ message: string }>("/transform");
      toast({ tone: "info", title: "Warehouse build started", body: r.message });
      setTab("builds");
      builds.reload();
    } catch (e) {
      toast({ tone: "critical", title: "Could not start the build", body: (e as Error).message });
    } finally {
      setRebuilding(false);
    }
  }

  return (
    <>
      <PageHeader eyebrow="Data operations" title="Pipelines"
        description="Every load of every dataset, with its validation and checkpoint. Failed runs keep no data, so retrying is always safe."
        actions={<>
          <RefreshButton onClick={() => { runs.reload(); builds.reload(); }} loading={runs.loading} />
          {can("operator") && <Button onClick={rebuild} loading={rebuilding} icon={<Hammer className="size-4" />}>Rebuild warehouse</Button>}
          {can("operator") && <Button variant="primary" onClick={() => setStarting(true)} icon={<Play className="size-4" />}>Run pipeline</Button>}
        </>} />

      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <Segmented label="View" value={tab} onChange={setTab} options={[{ value: "runs", label: "Ingestion runs" }, { value: "builds", label: "Warehouse builds" }]} />
        {tab === "runs" && (
          <div className="flex flex-wrap gap-2">
            <Select aria-label="Source" value={filters.source} onChange={(e) => setFilters({ ...filters, source: e.target.value })} className="w-36">
              <option value="">All sources</option>
              {sources.data?.map((s) => <option key={s.name} value={s.name}>{s.name}</option>)}
            </Select>
            <Select aria-label="Dataset" value={filters.dataset} onChange={(e) => setFilters({ ...filters, dataset: e.target.value })} className="w-36">
              <option value="">All datasets</option>
              {DATASETS.map((d) => <option key={d} value={d}>{d}</option>)}
            </Select>
            <Select aria-label="Status" value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })} className="w-32">
              <option value="">Any status</option><option value="success">success</option><option value="failed">failed</option><option value="running">running</option>
            </Select>
          </div>
        )}
      </div>

      {tab === "runs" ? (
        <Card padded={false}>
          {runs.error && <div className="p-5"><ErrorBanner message={runs.error} onRetry={runs.reload} /></div>}
          {!runs.data && !runs.error && <div className="space-y-2 p-5">{[0, 1, 2, 3, 4, 5].map((i) => <Skeleton key={i} className="h-10" />)}</div>}
          {runs.data && runs.data.length === 0 && (
            <div className="p-5"><EmptyState icon={<Workflow className="size-5" />} title="No runs yet"
              description={filters.source || filters.dataset || filters.status ? "No runs match these filters." : "Start your first load with Run pipeline."} /></div>
          )}
          {runs.data && runs.data.length > 0 && (
            <>
              <Table>
                <thead><tr><Th className="pl-5">Run</Th><Th>Dataset</Th><Th>Mode</Th><Th>Status</Th><Th right>Read</Th><Th right>Stored</Th><Th>Started</Th><Th right>Took</Th><Th className="pr-5" /></tr></thead>
                <tbody>
                  {runs.data.map((r) => (
                    <tr key={r.id} onClick={() => open(r.id)} className="cursor-pointer hover:bg-slate-50/80">
                      <Td className="pl-5 font-mono text-xs text-slate-500">#{r.id}{r.attempt > 1 && <Badge className="ml-2" tone="info">try {r.attempt}</Badge>}</Td>
                      <Td><span className="font-medium text-slate-900">{r.dataset}</span><span className="ml-1.5 text-xs text-slate-400">{r.source}</span></Td>
                      <Td><span className="capitalize">{r.mode}</span>{r.cursor_from && <span className="ml-1 text-xs text-slate-400">since {r.cursor_from.slice(0, 10)}</span>}</Td>
                      <Td><StatusBadge status={r.status} /></Td>
                      <Td right>{num(r.rows_read)}</Td>
                      <Td right>{num(r.rows_stored)}</Td>
                      <Td className="whitespace-nowrap text-slate-500" >{dateTime(r.started_at)}</Td>
                      <Td right className="whitespace-nowrap text-slate-500">{duration(r.started_at, r.finished_at)}</Td>
                      <Td className="pr-5 text-right"><ArrowRight className="ml-auto size-4 text-slate-300" /></Td>
                    </tr>
                  ))}
                </tbody>
              </Table>
              {runs.data.length >= limit && (
                <div className="border-t border-slate-100 p-3 text-center"><Button variant="ghost" size="sm" onClick={() => setLimit(limit + 25)}>Show more runs</Button></div>
              )}
            </>
          )}
        </Card>
      ) : (
        <Card padded={false}>
          {!builds.data ? <div className="p-5"><Skeleton className="h-40" /></div> : builds.data.length === 0 ? (
            <div className="p-5"><EmptyState icon={<Database className="size-5" />} title="No warehouse builds yet" description="A build runs automatically after a fully successful pipeline load." /></div>
          ) : (
            <Table>
              <thead><tr><Th className="pl-5">Build</Th><Th>Status</Th><Th right>Models</Th><Th right>Tests passed</Th><Th right>Tests failed</Th><Th>Started</Th><Th right>Took</Th><Th className="pr-5">Problem</Th></tr></thead>
              <tbody>
                {builds.data.map((b) => (
                  <tr key={b.id} className="align-top">
                    <Td className="pl-5 font-mono text-xs text-slate-500">#{b.id}</Td>
                    <Td><StatusBadge status={b.status} /></Td>
                    <Td right>{b.models_built}</Td>
                    <Td right className="text-[#006300]">{b.tests_passed}</Td>
                    <Td right className={b.tests_failed ? "font-medium text-red-600" : ""}>{b.tests_failed}</Td>
                    <Td className="whitespace-nowrap text-slate-500">{dateTime(b.started_at)}</Td>
                    <Td right className="whitespace-nowrap text-slate-500">{duration(b.started_at, b.finished_at)}</Td>
                    <Td className="max-w-md pr-5 text-xs text-red-700">{b.error_message ?? <span className="text-slate-400">—</span>}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
          <div className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500">
            Builds are atomic: dbt builds into separate schemas and swaps them in only when every model and test passed. A failed build never changes the live warehouse.
          </div>
        </Card>
      )}

      <RunDrawer id={openRun} onClose={() => open(null)} onChanged={() => { runs.reload(); builds.reload(); }} />
      {starting && sources.data && <StartPipeline sources={sources.data} onClose={() => setStarting(false)}
        onStarted={() => { setStarting(false); setTab("runs"); runs.reload(); }} />}
    </>
  );
}

// ------------------------------------------------------------ run details
function Step({ label, state, detail }: { label: string; state: "done" | "failed" | "skipped" | "running"; detail?: string }) {
  return (
    <li className="flex items-start gap-3">
      <span className={cx("mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full ring-4 ring-white",
        state === "done" && "bg-emerald-100 text-[#006300]", state === "failed" && "bg-red-100 text-red-700",
        state === "skipped" && "bg-slate-100 text-slate-400", state === "running" && "bg-sky-100 text-sky-700")}>
        {state === "done" ? <Check className="size-3.5" /> : state === "failed" ? <XCircle className="size-3.5" /> : <span className="size-1.5 rounded-full bg-current" />}
      </span>
      <div><p className={cx("text-sm font-medium", state === "skipped" ? "text-slate-400" : "text-slate-900")}>{label}</p>{detail && <p className="text-xs text-slate-500">{detail}</p>}</div>
    </li>
  );
}

function RunDrawer({ id, onClose, onChanged }: { id: number | null; onClose: () => void; onChanged: () => void }) {
  const { can } = useAuth();
  const detail = useApi<RunDetail>(id ? `/runs/${id}` : null, 5000);
  const [retrying, setRetrying] = useState(false);
  const toast = useToast();
  const r = detail.data;

  async function retry() {
    if (!r) return;
    setRetrying(true);
    try {
      const out = await post<DatasetResult>(`/runs/${r.id}/retry`);
      if (out.ok) {
        toast({ tone: "good", title: `Retry succeeded (run #${out.run_id})`,
          body: out.transform_status === "success" ? "Data loaded, validated and the warehouse was rebuilt."
            : out.transform_problem ? `Data loaded. Warehouse: ${out.transform_problem}` : "Data loaded and validated." });
      } else {
        toast({ tone: "critical", title: "Retry failed again", body: `${out.problem}. The failure is recorded; the previous history is kept.` });
      }
      detail.reload();
      onChanged();
    } catch (e) {
      toast({ tone: "critical", title: "Retry not possible", body: (e as Error).message });
    } finally {
      setRetrying(false);
    }
  }

  const ingestState = !r ? "running" : r.status === "failed" ? "failed" : r.status === "running" ? "running" : "done";
  const validationState = !r || r.status !== "success" ? "skipped" : !r.validation ? "skipped" : r.validation.status === "success" ? "done" : r.validation.status === "running" ? "running" : "failed";

  return (
    <Drawer open={id !== null} onClose={onClose}
      title={<span className="flex items-center gap-3">Run #{id} {r && <StatusBadge status={r.status} />}</span>}
      subtitle={r ? <>{r.source} · <b className="font-medium text-slate-700">{r.dataset}</b> · {r.mode} · attempt {r.attempt}</> : undefined}
      footer={r && can("operator") && r.status === "failed" ? (
        <div className="flex items-center justify-between gap-4">
          <p className="text-xs text-slate-500">{r.retryable ? "A retry reads from the same checkpoint and rebuilds the warehouse if everything else is good." : r.retry_blocked_reason}</p>
          <Button variant="primary" onClick={retry} loading={retrying} disabled={!r.retryable} icon={<RotateCcw className="size-4" />}>Retry run</Button>
        </div>
      ) : undefined}>
      {detail.error && <ErrorBanner message={detail.error} />}
      {!r ? <div className="space-y-3"><Skeleton className="h-24" /><Skeleton className="h-40" /></div> : (
        <div className="space-y-6">
          {r.error_message && (
            <div className="rounded-xl border border-red-200 bg-red-50 p-4">
              <p className="text-xs font-semibold uppercase tracking-wide text-red-700">{r.failed_step === "validate" ? "Validation failed" : "Ingestion failed"} · {r.error_type}</p>
              <p className="mt-1 font-mono text-[13px] text-red-900">{r.error_message}</p>
            </div>
          )}
          {r.validation?.status === "failed" && r.validation.error_message && (
            <div className="rounded-xl border border-red-200 bg-red-50 p-4">
              <p className="text-xs font-semibold uppercase tracking-wide text-red-700">Validation failed · {r.validation.error_type}</p>
              <p className="mt-1 text-sm text-red-900">{r.validation.error_message}</p>
            </div>
          )}

          <section>
            <h3 className="mb-3 text-sm font-semibold text-slate-900">What happened</h3>
            <ol className="relative space-y-4 before:absolute before:bottom-2 before:left-3 before:top-2 before:w-px before:bg-slate-200">
              <Step label="Extract from source" state={ingestState} detail={`${num(r.rows_read)} records read${r.cursor_from ? ` · changes since ${r.cursor_from}` : " · full history"}`} />
              <Step label="Store in raw (one transaction)" state={ingestState} detail={r.status === "failed" ? "Rolled back: nothing was kept" : `${num(r.rows_stored)} records stored`} />
              <Step label="Validate records" state={validationState}
                detail={r.validation ? `${num(r.validation.rows_valid)} valid · ${num(r.validation.rows_quarantined)} quarantined of ${num(r.validation.rows_checked)}` : "Not run"} />
              <Step label="Move checkpoint" state={validationState === "done" ? "done" : "skipped"}
                detail={validationState === "done" ? "Moved forward with the valid records" : "Unchanged, so nothing is lost"} />
            </ol>
          </section>

          <section>
            <h3 className="mb-3 text-sm font-semibold text-slate-900">Details</h3>
            <KeyValue items={[
              ["Started", dateTime(r.started_at)], ["Duration", duration(r.started_at, r.finished_at)],
              ["Source type", r.source_type], ["Retry of", r.retry_of_run_id ? `#${r.retry_of_run_id}` : "—"],
              ["Checkpoint now", r.checkpoint?.cursor_value ?? "none yet"], ["Checkpoint set by", r.checkpoint?.run_id ? `run #${r.checkpoint.run_id} · ${ago(r.checkpoint.updated_at)}` : "—"],
            ]} />
          </section>

          {r.failed_rules.length > 0 && (
            <section>
              <h3 className="mb-2 text-sm font-semibold text-slate-900">Rules with failures</h3>
              <Table>
                <thead><tr><Th>Field</Th><Th>Rule</Th><Th right>Failed</Th><Th right>Checked</Th></tr></thead>
                <tbody>{r.failed_rules.map((q) => (
                  <tr key={q.id}><Td mono>{q.field}</Td><Td>{q.rule}</Td><Td right className="text-red-600">{num(q.failed)}</Td><Td right>{num(q.checked)}</Td></tr>
                ))}</tbody>
              </Table>
              <a href={`/quality?run=${r.validation?.id}`} className="mt-2 inline-block text-xs font-medium text-brand-600 hover:text-brand-700">See the quarantined records →</a>
            </section>
          )}

          {r.attempts.length > 1 && (
            <section>
              <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold text-slate-900"><History className="size-4 text-slate-400" />Attempts</h3>
              <ul className="space-y-2">
                {r.attempts.map((a) => (
                  <li key={a.id} className={cx("flex items-center justify-between rounded-lg border px-3 py-2 text-sm", a.id === r.id ? "border-brand-200 bg-brand-50/50" : "border-slate-200")}>
                    <span className="flex items-center gap-3"><span className="font-mono text-xs text-slate-500">#{a.id}</span>try {a.attempt}<StatusBadge status={a.status} /></span>
                    <span className="text-xs text-slate-500">{dateTime(a.started_at)}</span>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}
    </Drawer>
  );
}

// ------------------------------------------------------- start a pipeline
function StartPipeline({ sources, onClose, onStarted }: { sources: Source[]; onClose: () => void; onStarted: () => void }) {
  const usable = sources.filter((s) => s.last_test_ok);
  const [source, setSource] = useState(usable[0]?.name ?? "");
  const first = sources.find((s) => s.name === source);
  const [mode, setMode] = useState<"historical" | "incremental">(first?.ingest_mode ?? "incremental");
  const [datasets, setDatasets] = useState<string[]>(first?.datasets ?? [...DATASETS]);
  const [transform, setTransform] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const toast = useToast();

  function chooseSource(name: string) {
    const s = sources.find((x) => x.name === name);
    setSource(name);
    if (s) {
      setMode(s.ingest_mode);
      setDatasets(s.datasets ?? [...DATASETS]);
    }
  }

  const missingParents = [...new Set(datasets.flatMap((d) => PARENTS[d]).filter((p) => !datasets.includes(p)))];

  async function start() {
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ message: string }>("/pipeline/run", { source, mode, datasets, with_transform: transform });
      toast({ tone: "info", title: "Pipeline started", body: r.message });
      onStarted();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open onClose={onClose} title="Run pipeline" footer={<>
      <Button variant="ghost" onClick={onClose}>Cancel</Button>
      <Button variant="primary" onClick={start} loading={busy} disabled={!source || !datasets.length} icon={<Play className="size-4" />}>Start</Button>
    </>}>
      {usable.length === 0 ? (
        <Callout tone="warning" title="No source is ready">Register a source and pass its connection test on the Sources page first.</Callout>
      ) : (
        <div className="space-y-5">
          {error && <ErrorBanner message={error} />}
          <Field label="Source">
            <Select value={source} onChange={(e) => chooseSource(e.target.value)}>
              {usable.map((s) => <option key={s.name} value={s.name}>{s.name} ({s.source_type})</option>)}
            </Select>
          </Field>
          <Field label="Mode" hint={mode === "incremental" ? "Only records changed since each dataset's checkpoint. Needs a historical load first." : "Reads everything the source has. Raw keeps every version; staging keeps the latest."}>
            <Segmented label="Mode" value={mode} onChange={setMode} options={[{ value: "incremental", label: "Incremental" }, { value: "historical", label: "Historical" }]} />
          </Field>
          <div>
            <p className="mb-1.5 text-sm font-medium text-slate-700">Datasets</p>
            <div className="grid grid-cols-2 gap-2">
              {DATASETS.map((d) => (
                <label key={d} className={cx("flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2 text-sm", datasets.includes(d) ? "border-brand-200 bg-brand-50/60 text-brand-900" : "border-slate-200 text-slate-600")}>
                  <input type="checkbox" className="accent-brand-600" checked={datasets.includes(d)}
                    onChange={(e) => setDatasets(e.target.checked ? [...datasets, d] : datasets.filter((x) => x !== d))} />
                  {d}
                </label>
              ))}
            </div>
            {missingParents.length > 0 && <p className="mt-2 text-xs text-amber-700">Heads-up: {missingParents.join(", ")} must already be loaded; the chosen datasets are validated against them.</p>}
          </div>
          <label className="flex items-start gap-3 rounded-lg border border-slate-200 p-3 text-sm">
            <input type="checkbox" className="mt-0.5 accent-brand-600" checked={transform} onChange={(e) => setTransform(e.target.checked)} />
            <span><span className="font-medium text-slate-900">Rebuild the warehouse afterwards</span><br /><span className="text-slate-500">Only happens when every dataset loaded and validated, so the warehouse never mixes old and new data.</span></span>
          </label>
        </div>
      )}
    </Modal>
  );
}
