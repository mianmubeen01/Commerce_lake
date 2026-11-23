"use client";

import { FileSpreadsheet, Globe, PlugZap, Plus, Settings2, Zap } from "lucide-react";
import { useState } from "react";
import {
  Badge, Button, Callout, Card, EmptyState, ErrorBanner, Field, Input, KeyValue, Modal, PageHeader,
  Segmented, Select, Skeleton, StatusBadge, cx, useToast,
} from "@/components/ui";
import { post, put } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { DATASETS, PARENTS, type Source } from "@/lib/types";

const SCHEDULES = [
  { value: "", label: "Not scheduled" }, { value: "15", label: "Every 15 minutes" }, { value: "30", label: "Every 30 minutes" },
  { value: "60", label: "Every hour" }, { value: "360", label: "Every 6 hours" }, { value: "1440", label: "Once a day" },
];

export default function SourcesPage() {
  const { can } = useAuth();
  const sources = useApi<Source[]>("/sources");
  const [adding, setAdding] = useState(false);
  const [configuring, setConfiguring] = useState<Source | null>(null);
  const [testing, setTesting] = useState<string | null>(null);
  const toast = useToast();

  async function test(name: string) {
    setTesting(name);
    try {
      const r = await post<{ ok: boolean; message: string }>(`/sources/${name}/test`);
      toast({ tone: r.ok ? "good" : "critical", title: r.ok ? `${name}: connection OK` : `${name}: connection failed`, body: r.message });
      sources.reload();
    } catch (e) {
      toast({ tone: "critical", title: "Test could not run", body: (e as Error).message });
    } finally {
      setTesting(null);
    }
  }

  return (
    <>
      <PageHeader eyebrow="Data operations" title="Sources"
        description="Where CommerceLake reads shop data from. Secrets are never stored: an API source keeps only the NAME of the environment variable that holds its key."
        actions={can("admin") && <Button variant="primary" onClick={() => setAdding(true)} icon={<Plus className="size-4" />}>Add source</Button>} />

      {sources.error && <ErrorBanner message={sources.error} onRetry={sources.reload} />}
      {!sources.data && !sources.error && <div className="grid gap-6 lg:grid-cols-2"><Skeleton className="h-72" /><Skeleton className="h-72" /></div>}
      {sources.data?.length === 0 && (
        <EmptyState icon={<PlugZap className="size-5" />} title="No sources yet" description="Register a CSV folder or the mock shop API to start loading data."
          action={can("admin") && <Button variant="primary" onClick={() => setAdding(true)} icon={<Plus className="size-4" />}>Add source</Button>} />
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {sources.data?.map((s) => (
          <Card key={s.name} title={
            <span className="flex items-center gap-3">
              <span className={cx("flex size-9 items-center justify-center rounded-lg", s.source_type === "api" ? "bg-violet-50 text-violet-700" : "bg-emerald-50 text-emerald-700")}>
                {s.source_type === "api" ? <Globe className="size-4" /> : <FileSpreadsheet className="size-4" />}
              </span>
              <span><span className="block text-base">{s.name}</span><span className="block text-xs font-normal text-slate-500">{s.source_type === "api" ? "REST API" : "CSV folder"} · added {ago(s.created_at)}</span></span>
            </span>}
            action={<StatusBadge status={s.status} />}>
            <div className={cx("mb-4 rounded-xl border px-4 py-3 text-sm", s.last_test_ok ? "border-emerald-200 bg-emerald-50/50 text-[#006300]" : s.last_test_ok === false ? "border-red-200 bg-red-50 text-red-800" : "border-slate-200 bg-slate-50 text-slate-600")}>
              <p className="font-medium">{s.last_test_ok ? "Connection OK" : s.last_test_ok === false ? "Connection failed" : "Not tested yet"}{s.last_tested_at && <span className="font-normal opacity-70"> · tested {ago(s.last_tested_at)}</span>}</p>
              {s.last_test_message && <p className="mt-0.5 text-xs opacity-80">{s.last_test_message}</p>}
            </div>
            <KeyValue items={[
              ...Object.entries(s.config).map(([k, v]) => [k.replace(/_/g, " "), <span key={k} className="font-mono text-xs">{String(v)}</span>] as [string, React.ReactNode]),
              ["Default mode", <span key="m" className="capitalize">{s.ingest_mode}</span>],
              ["Schedule", s.schedule_minutes ? SCHEDULES.find((x) => x.value === String(s.schedule_minutes))?.label ?? `every ${s.schedule_minutes} min` : "Not scheduled"],
            ]} />
            <div className="mt-4">
              <p className="mb-1.5 text-xs font-medium uppercase tracking-wide text-slate-500">Datasets loaded</p>
              <div className="flex flex-wrap gap-1.5">
                {DATASETS.map((d) => {
                  const on = !s.datasets || s.datasets.includes(d);
                  return <Badge key={d} tone={on ? "brand" : "neutral"} className={on ? "" : "line-through opacity-60"}>{d}</Badge>;
                })}
              </div>
            </div>
            {can("operator") && (
              <div className="mt-5 flex gap-2 border-t border-slate-100 pt-4">
                <Button size="sm" onClick={() => test(s.name)} loading={testing === s.name} icon={<Zap className="size-3.5" />}>Test connection</Button>
                <Button size="sm" onClick={() => setConfiguring(s)} disabled={!s.last_test_ok} title={s.last_test_ok ? undefined : "Pass the connection test first"} icon={<Settings2 className="size-3.5" />}>Configure ingestion</Button>
              </div>
            )}
          </Card>
        ))}
      </div>

      {adding && <AddSource onClose={() => setAdding(false)} onAdded={() => { setAdding(false); sources.reload(); }} />}
      {configuring && <Configure source={configuring} onClose={() => setConfiguring(null)} onSaved={() => { setConfiguring(null); sources.reload(); }} />}
    </>
  );
}

function AddSource({ onClose, onAdded }: { onClose: () => void; onAdded: () => void }) {
  const [name, setName] = useState("");
  const [type, setType] = useState<"csv" | "api">("csv");
  const [path, setPath] = useState("data/source/csv");
  const [baseUrl, setBaseUrl] = useState("http://mock-shop-api:8001");
  const [keyEnv, setKeyEnv] = useState("SHOP_API_KEY");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const nameOk = /^[a-z][a-z0-9_]{1,99}$/.test(name);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const config = type === "csv" ? { path } : { base_url: baseUrl, api_key_env: keyEnv };
      await post("/sources", { name, source_type: type, config });
      toast({ tone: "good", title: `Source ${name} registered`, body: "Next: test its connection." });
      onAdded();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open onClose={onClose} title="Add a data source" footer={<>
      <Button variant="ghost" onClick={onClose}>Cancel</Button>
      <Button variant="primary" onClick={submit} loading={busy} disabled={!nameOk}>Register source</Button>
    </>}>
      <div className="space-y-4">
        {error && <ErrorBanner message={error} />}
        <Field label="Name" hint="Lowercase letters, digits and _ ; starts with a letter. Must be unique."
          error={name && !nameOk ? "Use 2–100 lowercase letters, digits or _ (start with a letter)" : null}>
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="shop_eu" autoFocus />
        </Field>
        <Field label="Type">
          <Segmented label="Type" value={type} onChange={setType} options={[{ value: "csv", label: "CSV folder" }, { value: "api", label: "REST API" }]} />
        </Field>
        {type === "csv" ? (
          <Field label="Folder" hint="One file per dataset: products.csv, orders.csv, … (path inside the API container)">
            <Input value={path} onChange={(e) => setPath(e.target.value)} className="font-mono" />
          </Field>
        ) : (
          <>
            <Field label="Base URL"><Input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} className="font-mono" /></Field>
            <Field label="API key environment variable" hint="The key itself stays in .env on the server; only this name is stored.">
              <Input value={keyEnv} onChange={(e) => setKeyEnv(e.target.value)} className="font-mono" />
            </Field>
          </>
        )}
      </div>
    </Modal>
  );
}

function Configure({ source, onClose, onSaved }: { source: Source; onClose: () => void; onSaved: () => void }) {
  const [datasets, setDatasets] = useState<string[]>(source.datasets ?? [...DATASETS]);
  const [mode, setMode] = useState(source.ingest_mode);
  const [schedule, setSchedule] = useState(source.schedule_minutes ? String(source.schedule_minutes) : "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const available = useApi<{ available: string[] }>(`/sources/${source.name}/datasets`);
  const toast = useToast();

  function toggle(d: string, on: boolean) {
    if (on) {
      const add = new Set([...datasets, d]);
      const todo = [...PARENTS[d]];
      while (todo.length) { const p = todo.pop()!; if (!add.has(p)) { add.add(p); todo.push(...PARENTS[p]); } }
      setDatasets(DATASETS.filter((x) => add.has(x)));
    } else {
      setDatasets(datasets.filter((x) => x !== d && !PARENTS[x].includes(d)));
    }
  }

  async function save() {
    setBusy(true);
    setError(null);
    try {
      await put(`/sources/${source.name}/ingestion`, { datasets, mode, schedule_minutes: schedule ? Number(schedule) : null });
      toast({ tone: "good", title: "Ingestion settings saved", body: `${source.name}: ${datasets.length} datasets, ${mode}` });
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open onClose={onClose} title={`Configure ingestion · ${source.name}`} footer={<>
      <Button variant="ghost" onClick={onClose}>Cancel</Button>
      <Button variant="primary" onClick={save} loading={busy} disabled={!datasets.length}>Save settings</Button>
    </>}>
      <div className="space-y-5">
        {error && <ErrorBanner message={error} />}
        <div>
          <p className="mb-1.5 text-sm font-medium text-slate-700">Datasets</p>
          <p className="mb-2 text-xs text-slate-500">Selecting a dataset also selects what it references (e.g. orders needs customers), because references are validated.</p>
          <div className="grid grid-cols-2 gap-2">
            {DATASETS.map((d) => {
              const offered = !available.data || available.data.available.includes(d);
              return (
                <label key={d} className={cx("flex cursor-pointer items-center justify-between gap-2 rounded-lg border px-3 py-2 text-sm",
                  datasets.includes(d) ? "border-brand-200 bg-brand-50/60 text-brand-900" : "border-slate-200 text-slate-600")}>
                  <span className="flex items-center gap-2"><input type="checkbox" className="accent-brand-600" checked={datasets.includes(d)} onChange={(e) => toggle(d, e.target.checked)} />{d}</span>
                  {!offered && <span className="text-[10px] text-amber-700">not at source</span>}
                </label>
              );
            })}
          </div>
        </div>
        <Field label="Default mode" hint="Used by the scheduler and when a run does not say otherwise.">
          <Segmented label="Mode" value={mode} onChange={setMode} options={[{ value: "incremental", label: "Incremental" }, { value: "historical", label: "Historical" }]} />
        </Field>
        <Field label="Schedule" hint="The scheduler service (make schedule) runs incremental loads + rebuild + freshness alerts.">
          <Select value={schedule} onChange={(e) => setSchedule(e.target.value)}>
            {SCHEDULES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
          </Select>
        </Field>
        {mode === "incremental" && <Callout>Incremental loads need a checkpoint per dataset: run one historical load first.</Callout>}
      </div>
    </Modal>
  );
}

