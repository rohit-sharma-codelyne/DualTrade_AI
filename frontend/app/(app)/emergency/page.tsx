"use client";
import { useApi } from "@/lib/hooks";
import { useLive } from "@/lib/live";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { Badge, Button, Card, PageTitle, Table, Td } from "@/components/ui";
import { EmergencyPanel } from "@/components/trading";

export default function EmergencyPage() {
  const { state } = useLive();
  const { data: events, reload } = useApi<any[]>("/api/risk/events?limit=50", 5000);
  return (
    <div className="space-y-5">
      <PageTitle title="Emergency Control Center" sub="Pause blocks new orders while existing positions stay monitored. Closures are only reported after broker confirmation." />
      <EmergencyPanel />
      <Card title="Active trading blocks">
        {state && Object.keys(state.blocks).length === 0 && !state.paused && !state.kill_switch && <p className="text-sm text-buy">No blocks. New orders are allowed.</p>}
        <ul className="space-y-2">
          {state && Object.entries(state.blocks).map(([k, v]) => (
            <li key={k} className="flex items-center justify-between rounded-md bg-bg px-3 py-2 text-sm">
              <span><Badge tone="amber">{k}</Badge> <span className="ml-2">{v}</span></span>
              <Button size="sm" variant="outline" onClick={() => api(`/api/emergency/unblock/${encodeURIComponent(k)}`, { method: "POST" })}>
                Acknowledge &amp; unblock
              </Button>
            </li>
          ))}
        </ul>
        <p className="mt-2 text-xs text-ink-faint">Unblock only after verifying broker positions. Groups needing reconciliation can be re-checked from Trade Groups.</p>
      </Card>
      <Card title="Recent risk events">
        <Table head={["Time", "Severity", "Type", "Message", ""]} empty={!events?.length}>
          {events?.map((e) => (
            <tr key={e.id}>
              <Td className="text-xs">{dt(e.created_at)}</Td>
              <Td><Badge tone={e.severity === "critical" ? "red" : e.severity === "warning" ? "amber" : "gray"}>{e.severity}</Badge></Td>
              <Td className="font-mono text-xs">{e.type}</Td><Td className="max-w-xl whitespace-normal text-xs">{e.message}</Td>
              <Td>{e.resolved_at ? <span className="text-xs text-ink-faint">resolved</span> :
                <Button size="sm" variant="ghost" onClick={async () => { await api(`/api/risk/events/${e.id}/resolve`, { method: "POST" }); reload(); }}>Resolve</Button>}</Td>
            </tr>
          ))}
        </Table>
      </Card>
    </div>
  );
}
