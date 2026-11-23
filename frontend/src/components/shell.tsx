"use client";

import {
  Activity,
  BarChart3,
  Bell,
  Database,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Menu,
  PlugZap,
  ShieldCheck,
  Table2,
  Users,
  Workflow,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth";
import type { Role } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { RoleBadge, Spinner, cx } from "./ui";

interface NavItem { href: string; label: string; icon: React.ElementType; role?: Role; badge?: "alerts" }

const NAV: { title: string; items: NavItem[] }[] = [
  { title: "Analytics", items: [
    { href: "/", label: "Overview", icon: LayoutDashboard },
    { href: "/sales", label: "Sales", icon: BarChart3 },
    { href: "/customers", label: "Customers", icon: Users },
    { href: "/explorer", label: "Dataset explorer", icon: Table2 },
  ] },
  { title: "Data operations", items: [
    { href: "/pipelines", label: "Pipelines", icon: Workflow },
    { href: "/quality", label: "Data quality", icon: ShieldCheck },
    { href: "/sources", label: "Sources", icon: PlugZap },
    { href: "/monitoring", label: "Monitoring", icon: Bell, badge: "alerts" },
  ] },
  { title: "Administration", items: [
    { href: "/users", label: "Users & access", icon: KeyRound, role: "admin" },
  ] },
];

function Logo() {
  return (
    <Link href="/" className="flex items-center gap-2.5 px-2">
      <span className="flex size-8 items-center justify-center rounded-lg bg-gradient-to-br from-brand-500 to-brand-900 text-white shadow-sm">
        <Database className="size-4" />
      </span>
      <span className="text-[15px] font-semibold tracking-tight text-slate-900">CommerceLake</span>
    </Link>
  );
}

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const { user, can, logout } = useAuth();
  const router = useRouter();
  const alerts = useApi<{ id: number }[]>("/alerts?open_only=true&limit=100", 30_000);
  const openAlerts = alerts.data?.length ?? 0;

  return (
    <div className="flex h-full flex-col">
      <div className="py-5"><Logo /></div>
      <nav className="flex-1 space-y-6 overflow-y-auto px-1">
        {NAV.map((group) => {
          const items = group.items.filter((i) => !i.role || can(i.role));
          if (!items.length) return null;
          return (
            <div key={group.title}>
              <p className="mb-1.5 px-3 text-[11px] font-semibold uppercase tracking-wider text-slate-400">{group.title}</p>
              <ul className="space-y-0.5">
                {items.map((item) => {
                  const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
                  return (
                    <li key={item.href}>
                      <Link href={item.href} onClick={onNavigate}
                        className={cx("group flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                          active ? "bg-brand-50 text-brand-700" : "text-slate-600 hover:bg-slate-100 hover:text-slate-900")}>
                        <item.icon className={cx("size-4", active ? "text-brand-600" : "text-slate-400 group-hover:text-slate-600")} />
                        <span className="flex-1">{item.label}</span>
                        {item.badge === "alerts" && openAlerts > 0 && (
                          <span className="rounded-full bg-red-600 px-1.5 py-0.5 text-[10px] font-semibold text-white" aria-label={`${openAlerts} open alerts`}>{openAlerts}</span>
                        )}
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </div>
          );
        })}
      </nav>
      {user && (
        <div className="m-2 rounded-xl border border-slate-200 bg-slate-50/80 p-3">
          <div className="flex items-center gap-3">
            <span className="flex size-9 items-center justify-center rounded-full bg-white text-sm font-semibold text-brand-700 ring-1 ring-slate-200">
              {user.full_name.split(" ").map((p) => p[0]).slice(0, 2).join("").toUpperCase()}
            </span>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-slate-900">{user.full_name}</p>
              <p className="truncate text-xs text-slate-500">{user.email}</p>
            </div>
          </div>
          <div className="mt-3 flex items-center justify-between">
            <RoleBadge role={user.role} />
            <div className="flex gap-1">
              <Link href="/account" onClick={onNavigate} className="whitespace-nowrap rounded-md px-2 py-1 text-xs font-medium text-slate-600 hover:bg-white hover:text-slate-900">Account</Link>
              <button onClick={async () => { await logout(); router.replace("/login"); }}
                className="inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 text-xs font-medium text-slate-600 hover:bg-white hover:text-slate-900">
                <LogOut className="size-3.5" />Sign out
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { status, user } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    if (status === "signed-out") router.replace(`/login?next=${encodeURIComponent(pathname)}`);
    if (status === "signed-in" && user?.must_change_password && pathname !== "/account") router.replace("/account");
  }, [status, user, pathname, router]);

  if (status !== "signed-in") {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <div className="flex items-center gap-3 text-sm text-slate-500"><Spinner />Restoring your session…</div>
      </div>
    );
  }

  return (
    <div className="min-h-screen lg:pl-64">
      <aside className="fixed inset-y-0 left-0 hidden w-64 border-r border-slate-200 bg-white px-3 lg:block">
        <Sidebar />
      </aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-slate-900/30" onClick={() => setMobileOpen(false)} />
          <aside className="animate-in absolute inset-y-0 left-0 w-72 bg-white px-3 shadow-xl">
            <button aria-label="Close menu" onClick={() => setMobileOpen(false)} className="absolute right-3 top-5 rounded-md p-1 text-slate-500 hover:bg-slate-100"><X className="size-5" /></button>
            <Sidebar onNavigate={() => setMobileOpen(false)} />
          </aside>
        </div>
      )}
      <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-slate-200 bg-white/90 px-4 backdrop-blur lg:hidden">
        <button aria-label="Open menu" onClick={() => setMobileOpen(true)} className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100"><Menu className="size-5" /></button>
        <Logo />
      </header>
      <main className="mx-auto max-w-[1400px] px-4 py-6 sm:px-6 lg:px-10 lg:py-8">
        {children}
      </main>
      <footer className="mx-auto flex max-w-[1400px] items-center gap-2 px-4 pb-8 text-xs text-slate-400 sm:px-6 lg:px-10">
        <Activity className="size-3.5" /> CommerceLake · synthetic portfolio data · all numbers come from the warehouse
      </footer>
    </div>
  );
}
