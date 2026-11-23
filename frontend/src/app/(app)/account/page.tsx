"use client";

import { CheckCircle2, KeyRound } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Button, Callout, Card, ErrorBanner, Field, Input, KeyValue, PageHeader, RoleBadge, useToast } from "@/components/ui";
import { changePassword } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { dateTime } from "@/lib/format";

export default function AccountPage() {
  const { user } = useAuth();
  const router = useRouter();
  const toast = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const forced = !!user?.must_change_password;

  const checks = [
    { ok: next.length >= 12, label: "At least 12 characters" },
    { ok: next.length > 0 && next === again, label: "Both new passwords match" },
    { ok: next.length > 0 && next !== current, label: "Different from the current password" },
  ];

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await changePassword(current, next);
      toast({ tone: "good", title: "Password changed", body: "Your other sessions were signed out." });
      setCurrent(""); setNext(""); setAgain("");
      if (forced) router.replace("/");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader eyebrow="Account" title="Your account" />
      {forced && <div className="mb-6"><Callout tone="warning" title="Choose your own password">You signed in with a temporary password. Set a new one to continue.</Callout></div>}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card title="Profile">
          {user && <KeyValue items={[["Name", user.full_name], ["Email", user.email], ["Role", <RoleBadge key="r" role={user.role} />], ["Last login", dateTime(user.last_login_at)], ["Member since", dateTime(user.created_at)]]} />}
          <p className="mt-5 text-xs text-slate-500">Your role is set by an administrator.</p>
        </Card>
        <Card title="Change password" description="Changing it signs you out everywhere else.">
          <form onSubmit={submit} className="space-y-4">
            {error && <ErrorBanner message={error} />}
            <Field label={forced ? "Temporary password" : "Current password"}><Input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} required /></Field>
            <Field label="New password"><Input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} required /></Field>
            <Field label="New password again"><Input type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} required /></Field>
            <ul className="space-y-1 text-xs">
              {checks.map((c) => <li key={c.label} className={c.ok ? "text-[#006300]" : "text-slate-500"}><CheckCircle2 className="mr-1 inline size-3.5" />{c.label}</li>)}
            </ul>
            <Button type="submit" variant="primary" loading={busy} disabled={!checks.every((c) => c.ok) || !current} icon={<KeyRound className="size-4" />}>Change password</Button>
          </form>
        </Card>
      </div>
    </>
  );
}
