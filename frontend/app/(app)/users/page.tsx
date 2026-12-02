"use client";
import { useState } from "react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { dt } from "@/lib/format";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, PageTitle, Select, Table, Td } from "@/components/ui";

const ROLES = ["super_admin", "admin", "trader", "viewer"];

export default function UsersPage() {
  const { data, reload, error } = useApi<any[]>("/api/users");
  const { data: history } = useApi<any[]>("/api/auth/login-history");
  const [f, setF] = useState<any>(null);
  const [errors, setErrors] = useState<string[] | null>(null);
  const create = async () => {
    try { await api("/api/users", { body: f }); setF(null); reload(); } catch (e: any) { setErrors(e.errors); }
  };
  const patch = async (id: number, body: any) => { try { await api(`/api/users/${id}`, { method: "PATCH", body }); reload(); } catch (e: any) { setErrors(e.errors); } };
  return (
    <div className="space-y-4">
      <PageTitle title="User Management" sub="Roles: Super Admin, Admin, Trader, Viewer. Only traders and admins can execute or close trades."
        actions={<Button onClick={() => setF({ email: "", full_name: "", password: "", role: "trader" })}>+ Add user</Button>} />
      <ErrorBox errors={errors ?? (error ? [error] : null)} />
      <Card title="Users">
        <Table empty={!data?.length} head={["Email", "Name", "Role", "2FA", "Status", "Last login", ""]}>
          {data?.map((u) => (
            <tr key={u.id}><Td>{u.email}</Td><Td>{u.full_name}</Td>
              <Td><Select className="h-8 w-36 text-xs" value={u.role} onChange={(e) => patch(u.id, { role: e.target.value })}>{ROLES.map((r) => <option key={r}>{r}</option>)}</Select></Td>
              <Td>{u.totp_enabled ? <Badge tone="green">on</Badge> : <Badge tone="amber">off</Badge>}</Td>
              <Td>{u.is_active ? <Badge tone="green">active</Badge> : <Badge tone="red">disabled</Badge>}</Td>
              <Td className="text-xs">{dt(u.last_login_at)}</Td>
              <Td><Button size="sm" variant="ghost" onClick={() => patch(u.id, { is_active: !u.is_active })}>{u.is_active ? "Disable" : "Enable"}</Button></Td></tr>
          ))}
        </Table>
      </Card>
      <Card title="Login history (IP tracking)">
        <Table empty={!history?.length} head={["Time", "Email", "IP", "Result", "Device"]}>
          {history?.slice(0, 100).map((h, i) => (
            <tr key={i}><Td className="text-xs">{dt(h.created_at)}</Td><Td>{h.email}</Td><Td className="font-mono">{h.ip}</Td>
              <Td>{h.success ? <Badge tone="green">success</Badge> : <Badge tone="red">{h.reason}</Badge>}</Td><Td className="max-w-xs truncate text-xs">{h.user_agent}</Td></tr>
          ))}
        </Table>
      </Card>
      <Modal open={!!f} title="Add user" onClose={() => setF(null)}>
        {f && <div className="space-y-3">
          <Field label="Email"><Input value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label="Full name"><Input value={f.full_name} onChange={(e) => setF({ ...f, full_name: e.target.value })} /></Field>
          <Field label="Initial password" hint="10+ chars, mixed character classes"><Input type="password" autoComplete="new-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></Field>
          <Field label="Role"><Select value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{ROLES.map((r) => <option key={r}>{r}</option>)}</Select></Field>
          <div className="flex justify-end"><Button onClick={create}>Create</Button></div>
        </div>}
      </Modal>
    </div>
  );
}
