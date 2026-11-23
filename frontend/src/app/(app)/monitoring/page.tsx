"use client";

import { BellRing, Check, CheckCircle2, Clock, Mail, Radar } from "lucide-react";
import { useState } from "react";
import {
  Badge, Button, Card, EmptyState, ErrorBanner, PageHeader, RefreshButton, Segmented, Select, Skeleton,
  StatusBadge, Table, Td, Th, cx, useToast,
} from "@/components/ui";
import { post, query } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago, dateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { DATASETS, type Alert, type Checkpoint, type Freshness } from "@/lib/types";

const KIND_LABEL: Record<string, string> = {
  ingest_failed: "Load failed", validation_failed: "Validation failed", transform_failed: "Warehouse build failed",
  stale_data: "Stale data", run_interrupted: "Run interrupted",
};

export default function MonitoringPage() {
  const { can } = useAuth();
  const [hours, setHours] = useState("24");
  const [show, setShow] = useState<"open" | "all">("open");
  const freshness = useApi<Freshness[]>(`/freshness?max_age_hours=${hours}`, 30_000);
  const alerts = useApi<Alert[]>(`/alerts${query({ open_only: show === "open", limit: 100 })}`, 15_000);
  const checkpoints = useApi<Checkpoint[]>("/checkpoints", 30_000);
  const [checking, setChecking] = useState(false);
  const toast = useToast();

  const sources = [...new Set((freshness.data ?? []).map((f) => f.source))];

  async function checkNow() {
    setChecking(true);
    try {
      const raised = await post<Alert[]>(`/alerts/check-freshness?max_age_hours=${hours}`);
      toast({ tone: raised.length ? "critical" : "good", title: raised.length ? `${raised.length} new stale-data alert(s)` : "All configured datasets are fresh",
        body: raised.length ? "See the alert list." : `Nothing older than ${hours} h.` });
      alerts.reload();
    } catch (e) {
      toast({ tone: "critical", title: "Check failed", body: (e as Error).message });
    } finally {
      setChecking(false);
    }
  }

  async function ack(id: number) {
    try {
      await post(`/alerts/${id}/ack`);
      alerts.reload();
    } catch (e) {
      toast({ tone: "critical", title: "Could not acknowledge", body: (e as Error).message });
    }
  }

  return (
    <>
      <PageHeader eyebrow="Data operations" title="Monitoring"
        description="How fresh each dataset is, every alert the platform raised, and the incremental checkpoints."
        actions={<>
          <RefreshButton onClick={() => { freshness.reload(); alerts.reload(); checkpoints.reload(); }} loading={freshness.loading} />
          {can("operator") && <Button variant="primary" onClick={checkNow} loading={checking} icon={<Radar className="size-4" />}>Check freshness now</Button>}
        </>} />

      <Card title="Data freshness" description="Age of the newest successfully validated load per dataset"
        action={<div className="flex items-center gap-2 text-xs text-slate-500">Stale after
          <Select aria-label="Freshness threshold" value={hours} onChange={(e) => setHours(e.target.value)} className="w-28 py-1.5">
            <option value="1">1 hour</option><option value="6">6 hours</option><option value="24">24 hours</option><option value="72">3 days</option><option value="168">7 days</option>
          </Select></div>}>
        {freshness.error && <ErrorBanner message={freshness.error} onRetry={freshness.reload} />}
        {!freshness.data ? <Skeleton className="h-32" /> : sources.length === 0 ? <EmptyState title="No sources yet" /> : (
          <div className="space-y-5">
            {sources.map((src) => (
              <div key={src}>
                <p className="mb-2 text-sm font-medium text-slate-900">{src}</p>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
                  {DATASETS.map((d) => {
                    const f = freshness.data!.find((x) => x.source === src && x.dataset === d);
                    if (!f) return null;
                    return (
                      <div key={d} className={cx("rounded-xl border p-3",
                        f.status === "fresh" && "border-emerald-200 bg-emerald-50/40", f.status === "stale" && "border-amber-300 bg-amber-50",
                        f.status === "never" && "border-slate-200 bg-slate-50")}>
                        <div className="flex items-center justify-between gap-1"><p className="truncate text-sm font-medium text-slate-900">{d}</p></div>
                        <div className="mt-1.5"><StatusBadge status={f.status} /></div>
                        <p className="mt-2 flex items-center gap-1 text-xs text-slate-500"><Clock className="size-3" />{f.last_good_at ? ago(f.last_good_at) : "never loaded"}</p>
                      </div>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>

      <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,7fr)_minmax(0,5fr)]">
        <Card title="Alerts" description="Failed loads, validations, builds and stale data. Delivered to the configured channel (log or webhook)."
          action={<Segmented label="Show" value={show} onChange={setShow} options={[{ value: "open", label: "Open" }, { value: "all", label: "All" }]} />} padded={false}>
          {alerts.error && <div className="p-5"><ErrorBanner message={alerts.error} onRetry={alerts.reload} /></div>}
          {!alerts.data ? <div className="p-5"><Skeleton className="h-40" /></div> : alerts.data.length === 0 ? (
            <div className="p-5"><EmptyState icon={<CheckCircle2 className="size-5" />} title={show === "open" ? "No open alerts" : "No alerts yet"} description="When something breaks, it shows up here first." /></div>
          ) : (
            <ul className="divide-y divide-slate-100">
              {alerts.data.map((a) => (
                <li key={a.id} className={cx("flex gap-4 px-5 py-4", a.acknowledged_at && "opacity-60")}>
                  <span className={cx("mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg",
                    a.severity === "critical" ? "bg-red-50 text-red-700" : "bg-amber-50 text-amber-700")}><BellRing className="size-4" /></span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="text-sm font-medium text-slate-900">{KIND_LABEL[a.kind] ?? a.kind}</p>
                      <Badge tone={a.severity === "critical" ? "critical" : "warning"}>{a.severity}</Badge>
                      {(a.source || a.dataset) && <span className="font-mono text-xs text-slate-500">{a.source}{a.dataset && `.${a.dataset}`}</span>}
                    </div>
                    <p className="mt-1 text-sm text-slate-600">{a.message}</p>
                    <p className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400">
                      <span>{dateTime(a.at)}</span>
                      <span className="inline-flex items-center gap-1"><Mail className="size-3" />{a.channel} · {a.delivered ? "delivered" : <span className="text-red-600">not delivered{a.delivery_error && `: ${a.delivery_error}`}</span>}</span>
                      {a.ref_type === "pipeline_run" && a.ref_id && <a className="font-medium text-brand-600 hover:text-brand-700" href={`/pipelines?run=${a.ref_id}`}>Open run #{a.ref_id} →</a>}
                      {a.ref_type === "validation_run" && a.ref_id && <a className="font-medium text-brand-600 hover:text-brand-700" href={`/quality?run=${a.ref_id}`}>Open validation #{a.ref_id} →</a>}
                      {a.acknowledged_at && <span>acknowledged {ago(a.acknowledged_at)}</span>}
                    </p>
                  </div>
                  {!a.acknowledged_at && can("operator") && <Button size="sm" onClick={() => ack(a.id)} icon={<Check className="size-3.5" />}>Acknowledge</Button>}
                </li>
              ))}
            </ul>
          )}
        </Card>

        <Card title="Checkpoints" description="How far each dataset is safely loaded. Moves only forward, only after validation." padded={false}>
          {!checkpoints.data ? <div className="p-5"><Skeleton className="h-40" /></div> : checkpoints.data.length === 0 ? (
            <div className="p-5"><EmptyState title="No checkpoints yet" description="A historical load sets them." /></div>
          ) : (
            <Table>
              <thead><tr><Th className="pl-5">Dataset</Th><Th>Checkpoint</Th><Th className="pr-5">Set by</Th></tr></thead>
              <tbody>
                {checkpoints.data.map((c) => (
                  <tr key={`${c.source}-${c.dataset}`}>
                    <Td className="pl-5"><span className="font-medium text-slate-900">{c.dataset}</span><span className="ml-1.5 text-xs text-slate-400">{c.source}</span></Td>
                    <Td mono className="whitespace-nowrap" >{c.cursor_value?.replace("T", " ").replace(/(:\d\d)?Z$/, "")}</Td>
                    <Td className="whitespace-nowrap pr-5 text-xs text-slate-500">{c.run_id ? <a href={`/pipelines?run=${c.run_id}`} className="hover:text-brand-700">run #{c.run_id}</a> : "–"} · {ago(c.updated_at)}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
      </div>
    </>
  );
}
