"use client";

import { ArrowRight, BarChart3, Database, Lock, ShieldCheck, Workflow } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth";
import { Button, ErrorBanner, Field, Input } from "@/components/ui";

const FEATURES = [
  { icon: Workflow, title: "Reliable pipelines", text: "Historical + incremental loads with safe checkpoints and one-click retry." },
  { icon: ShieldCheck, title: "Data quality first", text: "Every record validated; bad ones quarantined with the exact reason." },
  { icon: BarChart3, title: "Analytics you can trust", text: "Sales and customer dashboards straight from a tested star schema." },
];

function nextPath() {
  if (typeof window === "undefined") return "/";
  const next = new URLSearchParams(window.location.search).get("next");
  return next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
}

export default function LoginPage() {
  const { login, status } = useAuth();
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (status === "signed-in") router.replace(nextPath());
  }, [status, router]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const user = await login(email.trim(), password);
      router.replace(user.must_change_password ? "/account" : nextPath());
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-h-screen lg:grid-cols-2">
      <div className="relative hidden overflow-hidden bg-gradient-to-br from-brand-900 via-[#13315f] to-slate-900 p-12 text-white lg:flex lg:flex-col lg:justify-between">
        <div aria-hidden className="absolute -right-24 -top-24 size-96 rounded-full bg-brand-500/20 blur-3xl" />
        <div aria-hidden className="absolute -bottom-32 -left-20 size-96 rounded-full bg-[#1baf7a]/10 blur-3xl" />
        <div className="relative flex items-center gap-2.5">
          <span className="flex size-9 items-center justify-center rounded-lg bg-white/10 ring-1 ring-white/20"><Database className="size-5" /></span>
          <span className="text-lg font-semibold">CommerceLake</span>
        </div>
        <div className="relative max-w-md">
          <h1 className="text-4xl font-semibold leading-tight tracking-tight">From raw shop data to answers, safely.</h1>
          <p className="mt-4 text-base text-blue-100/80">Register sources, load and validate data, build the warehouse and explore sales and customers — all in one place.</p>
          <ul className="mt-10 space-y-5">
            {FEATURES.map((f) => (
              <li key={f.title} className="flex gap-4">
                <span className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-white/10 ring-1 ring-white/15"><f.icon className="size-5" /></span>
                <div><p className="font-medium">{f.title}</p><p className="text-sm text-blue-100/70">{f.text}</p></div>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative text-xs text-blue-100/50">Portfolio project · synthetic data only</p>
      </div>

      <div className="flex items-center justify-center p-6 sm:p-12">
        <form onSubmit={submit} className="w-full max-w-sm">
          <div className="mb-8 lg:hidden"><span className="text-lg font-semibold">CommerceLake</span></div>
          <h2 className="text-2xl font-semibold tracking-tight text-slate-900">Welcome back</h2>
          <p className="mt-1 text-sm text-slate-500">Sign in with the account your administrator created for you.</p>
          <div className="mt-8 space-y-4">
            {error && <ErrorBanner message={error} />}
            <Field label="Email">
              <Input type="email" autoComplete="email" required autoFocus value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" />
            </Field>
            <Field label="Password">
              <Input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••••••" />
            </Field>
            <Button type="submit" variant="primary" loading={busy} className="h-10 w-full" icon={!busy ? <Lock className="size-4" /> : undefined}>
              Sign in <ArrowRight className="size-4" />
            </Button>
          </div>
          <p className="mt-6 text-xs leading-relaxed text-slate-500">
            Forgot your password? Ask an administrator to reset it. After 5 wrong attempts an account is locked for 15 minutes.
          </p>
        </form>
      </div>
    </div>
  );
}
