"use client";
import { useState } from "react";
import { useApi } from "@/lib/hooks";
import { dt } from "@/lib/format";
import { Badge, Card, Input, PageTitle, Table, Td } from "@/components/ui";

export default function LogsPage() {
  const { data } = useApi<any[]>("/api/logs/execution?limit=500", 3000);
  const [q, setQ] = useState("");
  const rows = (data ?? []).filter((r) => !q || `${r.event} ${r.message}`.toLowerCase().includes(q.toLowerCase()));
  return (
    <div className="space-y-4">
      <PageTitle title="Execution Logs" sub="Every validation, dispatch, reconciliation and close step." actions={<Input className="w-64" placeholder="Filter…" value={q} onChange={(e) => setQ(e.target.value)} />} />
      <Card>
        <Table empty={!rows.length} head={["Time", "Level", "Event", "Group", "Account", "Message"]}>
          {rows.map((r) => (
            <tr key={r.id}><Td className="text-xs">{dt(r.created_at)}</Td>
              <Td><Badge tone={r.level === "critical" || r.level === "error" ? "red" : r.level === "warning" ? "amber" : "gray"}>{r.level}</Badge></Td>
              <Td className="font-mono text-xs">{r.event}</Td><Td>{r.trade_group_id ?? "—"}</Td><Td>{r.account_id ?? "—"}</Td>
              <Td className="max-w-3xl whitespace-normal font-mono text-xs">{r.message}{r.data ? ` ${JSON.stringify(r.data)}` : ""}</Td></tr>
          ))}
        </Table>
      </Card>
    </div>
  );
}
