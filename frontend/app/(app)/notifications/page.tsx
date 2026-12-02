"use client";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { dt } from "@/lib/format";
import { Badge, Button, Card, PageTitle } from "@/components/ui";

export default function NotificationsPage() {
  const { data, reload } = useApi<any[]>("/api/notifications", 3000);
  const enableBrowser = () => "Notification" in window && Notification.requestPermission();
  return (
    <div className="space-y-4">
      <PageTitle title="Notifications" sub="In-app center. Telegram, email and WhatsApp Business are delivered when configured on the server."
        actions={<><Button variant="outline" onClick={enableBrowser}>Enable browser notifications</Button><Button variant="outline" onClick={() => api("/api/notifications/read-all", { method: "POST" }).then(reload)}>Mark all read</Button></>} />
      <Card>
        <ul className="divide-y divide-bg-line">
          {data?.map((n) => (
            <li key={n.id} className={`flex gap-3 py-3 ${n.read ? "opacity-60" : ""}`}>
              <Badge tone={n.severity === "critical" ? "red" : n.severity === "warning" ? "amber" : "blue"}>{n.severity}</Badge>
              <div className="flex-1"><div className="font-medium">{n.title}</div>{n.body && <div className="text-sm text-ink-dim">{n.body}</div>}
                {n.delivery && <div className="mt-1 text-xs text-ink-faint">{Object.entries(n.delivery).map(([k, v]) => `${k}: ${v}`).join(" · ")}</div>}</div>
              <div className="text-xs text-ink-faint">{dt(n.created_at)}</div>
            </li>
          ))}
          {!data?.length && <p className="py-8 text-center text-sm text-ink-faint">No notifications.</p>}
        </ul>
      </Card>
    </div>
  );
}
