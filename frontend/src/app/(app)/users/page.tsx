"use client";

import { Copy, KeyRound, ShieldOff, UserPlus } from "lucide-react";
import { useState } from "react";
import {
  Badge, Button, Callout, Card, EmptyState, ErrorBanner, Field, Input, Modal, PageHeader, RoleBadge,
  Segmented, Select, Skeleton, Table, Td, Th, useToast,
} from "@/components/ui";
import { patch, post, type Role, type User } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ago, dateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";

interface Audit { id: number; at: string; actor_user_id: number | null; action: string; target_user_id: number | null; details: Record<string, unknown> }

const ROLE_HELP: Record<Role, string> = {
  viewer: "Dashboards, explorer, runs and quality (read-only)",
  operator: "+ test sources, run pipelines, retry, rebuild, acknowledge alerts",
  admin: "+ register sources, see raw quarantine payloads, manage users",
};

export default function UsersPage() {
  const { user: me, can } = useAuth();
  const [tab, setTab] = useState<"users" | "audit">("users");
  const users = useApi<User[]>(can("admin") ? "/users" : null);
  const audit = useApi<Audit[]>(can("admin") && tab === "audit" ? "/audit-log?limit=200" : null);
  const [creating, setCreating] = useState(false);
  const [secret, setSecret] = useState<{ email: string; password: string } | null>(null);
  const toast = useToast();

  if (!can("admin")) return <Callout tone="warning" title="Admins only">You need the admin role to manage users.</Callout>;
  const names = new Map((users.data ?? []).map((u) => [u.id, u.full_name]));

  async function update(u: User, body: Partial<Pick<User, "role" | "is_active">>, what: string) {
    try {
      await patch(`/users/${u.id}`, body);
      toast({ tone: "good", title: `${u.full_name}: ${what}`, body: "Takes effect on their next request." });
      users.reload();
    } catch (e) {
      toast({ tone: "critical", title: "Change refused", body: (e as Error).message });
      users.reload();
    }
  }

  async function reset(u: User) {
    if (!confirm(`Reset the password of ${u.full_name}? All their sessions end.`)) return;
    try {
      const r = await post<{ temporary_password: string }>(`/users/${u.id}/reset-password`);
      setSecret({ email: u.email, password: r.temporary_password });
    } catch (e) {
      toast({ tone: "critical", title: "Reset failed", body: (e as Error).message });
    }
  }

  return (
    <>
      <PageHeader eyebrow="Administration" title="Users & access"
        description="Roles are checked by the backend on every request. Changes take effect immediately and are recorded in the audit log."
        actions={<Button variant="primary" onClick={() => setCreating(true)} icon={<UserPlus className="size-4" />}>Invite user</Button>} />

      <div className="mb-4"><Segmented label="View" value={tab} onChange={setTab} options={[{ value: "users", label: "Users" }, { value: "audit", label: "Audit log" }]} /></div>

      {tab === "users" ? (
        <Card padded={false}>
          {users.error && <div className="p-5"><ErrorBanner message={users.error} /></div>}
          {!users.data ? <div className="p-5"><Skeleton className="h-40" /></div> : (
            <Table>
              <thead><tr><Th className="pl-5">User</Th><Th>Role</Th><Th>Status</Th><Th>Last login</Th><Th className="pr-5 text-right">Actions</Th></tr></thead>
              <tbody>
                {users.data.map((u) => {
                  const self = u.id === me?.id;
                  return (
                    <tr key={u.id} className={u.is_active ? "" : "bg-slate-50/60"}>
                      <Td className="pl-5"><p className="font-medium text-slate-900">{u.full_name} {self && <Badge tone="brand">you</Badge>}</p><p className="text-xs text-slate-500">{u.email}</p></Td>
                      <Td>
                        {self ? <RoleBadge role={u.role} /> : (
                          <Select aria-label={`Role of ${u.full_name}`} value={u.role} className="w-32 py-1.5" onChange={(e) => update(u, { role: e.target.value as Role }, `role is now ${e.target.value}`)}>
                            <option value="viewer">viewer</option><option value="operator">operator</option><option value="admin">admin</option>
                          </Select>
                        )}
                      </Td>
                      <Td>
                        {!u.is_active ? <Badge>deactivated</Badge> : u.locked_until && new Date(u.locked_until) > new Date() ? <Badge tone="warning">locked</Badge>
                          : u.must_change_password ? <Badge tone="info">must set password</Badge> : <Badge tone="good">active</Badge>}
                      </Td>
                      <Td className="text-slate-500">{u.last_login_at ? ago(u.last_login_at) : "never"}</Td>
                      <Td className="pr-5">
                        {!self && (
                          <div className="flex justify-end gap-2">
                            <Button size="sm" variant="ghost" onClick={() => reset(u)} icon={<KeyRound className="size-3.5" />}>Reset password</Button>
                            <Button size="sm" variant={u.is_active ? "danger" : "secondary"} onClick={() => update(u, { is_active: !u.is_active }, u.is_active ? "deactivated" : "activated")}
                              icon={<ShieldOff className="size-3.5" />}>{u.is_active ? "Deactivate" : "Activate"}</Button>
                          </div>
                        )}
                      </Td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
          )}
          <div className="grid gap-3 border-t border-slate-100 p-5 text-xs text-slate-500 sm:grid-cols-3">
            {(Object.keys(ROLE_HELP) as Role[]).map((r) => <p key={r}><RoleBadge role={r} /> <span className="ml-1">{ROLE_HELP[r]}</span></p>)}
          </div>
        </Card>
      ) : (
        <Card padded={false}>
          {!audit.data ? <div className="p-5"><Skeleton className="h-40" /></div> : audit.data.length === 0 ? <div className="p-5"><EmptyState title="No changes recorded yet" /></div> : (
            <Table>
              <thead><tr><Th className="pl-5">When</Th><Th>Who</Th><Th>Action</Th><Th>Target</Th><Th className="pr-5">Details</Th></tr></thead>
              <tbody>
                {audit.data.map((a) => (
                  <tr key={a.id}>
                    <Td className="whitespace-nowrap pl-5 text-slate-500">{dateTime(a.at)}</Td>
                    <Td>{a.actor_user_id ? names.get(a.actor_user_id) ?? `#${a.actor_user_id}` : "system"}</Td>
                    <Td><Badge>{a.action.replace(/_/g, " ")}</Badge></Td>
                    <Td>{a.target_user_id ? names.get(a.target_user_id) ?? `#${a.target_user_id}` : "–"}</Td>
                    <Td className="pr-5 font-mono text-xs text-slate-500">{Object.entries(a.details).map(([k, v]) => `${k}: ${v}`).join(" · ") || "–"}</Td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Card>
      )}

      {creating && <CreateUser onClose={() => setCreating(false)} onCreated={(email, password) => { setCreating(false); setSecret({ email, password }); users.reload(); }} />}
      {secret && <SecretModal {...secret} onClose={() => setSecret(null)} />}
    </>
  );
}

function CreateUser({ onClose, onCreated }: { onClose: () => void; onCreated: (email: string, password: string) => void }) {
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ user: User; temporary_password: string }>("/users", { email, full_name: name, role });
      onCreated(r.user.email, r.temporary_password);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal open onClose={onClose} title="Invite a user" footer={<>
      <Button variant="ghost" onClick={onClose}>Cancel</Button>
      <Button variant="primary" onClick={submit} loading={busy} disabled={!email || !name}>Create user</Button>
    </>}>
      <div className="space-y-4">
        {error && <ErrorBanner message={error} />}
        <Field label="Full name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Ana Tamm" autoFocus /></Field>
        <Field label="Email"><Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="ana@company.com" /></Field>
        <Field label="Role" hint={ROLE_HELP[role]}>
          <Segmented label="Role" value={role} onChange={setRole} options={[{ value: "viewer", label: "Viewer" }, { value: "operator", label: "Operator" }, { value: "admin", label: "Admin" }]} />
        </Field>
        <p className="text-xs text-slate-500">The server creates a strong temporary password. It is shown once; the user must change it at first login.</p>
      </div>
    </Modal>
  );
}

function SecretModal({ email, password, onClose }: { email: string; password: string; onClose: () => void }) {
  const toast = useToast();
  return (
    <Modal open onClose={onClose} title="Temporary password" footer={<Button variant="primary" onClick={onClose}>I have saved it</Button>}>
      <Callout tone="warning" title="Shown only once">Give it to {email} through a safe channel. They must choose a new password when they sign in.</Callout>
      <div className="mt-4 flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
        <code className="flex-1 break-all font-mono text-sm text-slate-900">{password}</code>
        <Button size="sm" onClick={() => { navigator.clipboard.writeText(password); toast({ tone: "good", title: "Copied" }); }} icon={<Copy className="size-3.5" />}>Copy</Button>
      </div>
    </Modal>
  );
}
