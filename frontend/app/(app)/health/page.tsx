"use client";
import { useApi } from "@/lib/hooks";
import { dt } from "@/lib/format";
import { Badge, Card, PageTitle, Stat, statusTone, Table, Td } from "@/components/ui";

export default function HealthPage() {
  const { data } = useApi<any>("/api/system/health", 2000);
  const st = data?.trading_state;
  return (
    <div className="space-y-4">
      <PageTitle title="System Health Monitoring" sub="Worker heartbeats, connection latency and trading state." />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Server time (UTC)" value={data ? new Date(data.server_time_utc).toISOString().slice(11, 19) : "—"} />
        <Stat label="Environment" value={data?.environment ?? "—"} />
        <Stat label="Mode" value={st?.mode?.toUpperCase() ?? "—"} tone={st?.mode === "live" ? "text-sell" : "text-accent"} />
        <Stat label="New orders" value={st ? (st.can_trade ? "Allowed" : "Blocked") : "—"} tone={st?.can_trade ? "text-buy" : "text-warn"} sub={st?.block_reason ?? undefined} />
        <Stat label="WebSocket clients" value={data?.websocket_clients ?? 0} />
      </div>
      {data && data.workers_on_app_host === false && (
        <p className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-sm text-warn">
          This API is on a remote server. A worker URL of 127.0.0.1 points at the server, not at a tester’s PC.
          Simulated accounts auto-connect for shared buy/sell tests. Real MT5 needs workers on a Windows host
          {data.worker_public_host ? ` (${data.worker_public_host}:9101+)` : " (set WORKER_PUBLIC_HOST on the server)"}
          reachable from this API.
          {data.public_origin ? ` Public origin: ${data.public_origin}.` : ""}
        </p>
      )}
      <Card title="MT5 workers">
        <Table empty={!data?.workers?.length} head={["Account", "Status", "Healthy", "Latency", "Last sync", "Positions", "Error"]}>
          {data?.workers?.map((w: any) => (
            <tr key={w.account_id}><Td>{w.account_name ?? w.account_id}</Td><Td><Badge tone={statusTone(w.status)}>{w.status}</Badge></Td>
              <Td>{w.healthy ? <Badge tone="green">yes</Badge> : <Badge tone="red">no</Badge>}</Td>
              <Td className="font-mono">{w.latency_ms !== null ? `${Number(w.latency_ms).toFixed(1)} ms` : "—"}</Td>
              <Td className="text-xs">{dt(w.last_sync)}</Td><Td>{w.open_positions}</Td><Td className="text-xs text-sell">{w.error ?? ""}</Td></tr>
          ))}
        </Table>
      </Card>
    </div>
  );
}
