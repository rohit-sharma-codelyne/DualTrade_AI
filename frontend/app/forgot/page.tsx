"use client";
import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api";
import { Button, ErrorBox, Field, Input } from "@/components/ui";

export default function ForgotPage() {
  const [email, setEmail] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string[] | null>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const r = await api("/api/auth/forgot", { body: { email } });
      setMsg(r.message);
    } catch (err: any) {
      setError(err.errors);
    }
  };
  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-bg-line bg-bg-panel p-8">
        <h1 className="text-lg font-semibold">Reset password</h1>
        <ErrorBox errors={error} />
        {msg ? <p className="text-sm text-buy">{msg}</p> : (
          <>
            <Field label="Email"><Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
            <Button className="w-full">Send reset link</Button>
          </>
        )}
        <Link href="/login" className="block text-center text-xs text-ink-dim hover:text-accent">Back to sign in</Link>
      </form>
    </div>
  );
}
