"use client";
import { AccountCards, EmergencyPanel, PnlChart, QuickTradePanel, SummaryCards } from "@/components/trading";
import { Card, PageTitle } from "@/components/ui";

export default function Dashboard() {
  return (
    <div className="space-y-5">
      <PageTitle title="Trading Dashboard" sub="Live multi-account overview. Execution is deterministic; simultaneous fills are not guaranteed." />
      <SummaryCards />
      <AccountCards />
      <div className="grid gap-5 xl:grid-cols-5">
        <div className="space-y-5 xl:col-span-3">
          <QuickTradePanel compact />
        </div>
        <div className="space-y-5 xl:col-span-2">
          <Card title="Combined floating P&L (live)"><PnlChart /></Card>
          <EmergencyPanel />
        </div>
      </div>
    </div>
  );
}
