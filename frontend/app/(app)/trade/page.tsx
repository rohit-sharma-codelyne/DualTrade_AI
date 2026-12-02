"use client";
import { PageTitle } from "@/components/ui";
import { QuickTradePanel } from "@/components/trading";

export default function QuickTradePage() {
  return (
    <div className="mx-auto max-w-5xl">
      <PageTitle title="Quick Trade Terminal" sub="Two-account reverse execution. Every trade is previewed and confirmed before dispatch." />
      <QuickTradePanel />
    </div>
  );
}
