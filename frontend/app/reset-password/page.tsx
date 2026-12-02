"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { api } from "@/lib/api";
import { Button, ErrorBox, Field, Input } from "@/components/ui";

function ResetForm() {
  const token = useSearchParams().get("token") ?? "";
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string[] | null>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (pw !== pw2) return setError(["Passwords do not match"]);
    try {
      await api("/api/auth/reset", { body: { token, new_password: pw } });
      setDone(true);
    } catch (err: any) {
      setError(err.errors);
    }
  };
  if (!token) {
    return (
      <div className="w-full max-w-sm space-y-4 rounded-xl border border-bg-line bg-bg-panel p-8">
        <h1 className="text-lg font-semibold">Reset link required</h1>
        <p className="text-sm text-ink-dim">Open the link from your password-reset email, or request a new one.</p>
        <Link href="/forgot" className="block text-center text-sm text-accent hover:underline">Request a reset link</Link>
        <Link href="/login" className="block text-center text-xs text-ink-dim hover:text-accent">Back to sign in</Link>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-bg-line bg-bg-panel p-8">
      <h1 className="text-lg font-semibold">Choose a new password</h1>
      <ErrorBox errors={error} />
      {done ? <p className="text-sm text-buy">Password updated. All sessions were signed out.</p> : (
        <>
          <Field label="New password" hint="At least 10 characters; mix of upper, lower, digits, symbols">
            <Input type="password" required value={pw} onChange={(e) => setPw(e.target.value)} /></Field>
          <Field label="Confirm"><Input type="password" required value={pw2} onChange={(e) => setPw2(e.target.value)} /></Field>
          <Button className="w-full">Update password</Button>
        </>
      )}
      <Link href="/login" className="block text-center text-xs text-ink-dim hover:text-accent">Back to sign in</Link>
    </form>
  );
}

export default function ResetPage() {
  return <div className="flex min-h-screen items-center justify-center p-4"><Suspense><ResetForm /></Suspense></div>;
}
