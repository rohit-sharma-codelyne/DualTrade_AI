"use client";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Gauge } from "lucide-react";
import { api, setToken } from "@/lib/api";
import { Button, ErrorBox, Field, Input } from "@/components/ui";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const [error, setError] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (!mfaToken) {
        const r = await api("/api/auth/login", { body: { email, password } });
        if (r.mfa_required) { setMfaToken(r.mfa_token); return; }
        setToken(r.access_token);
      } else {
        const r = await api(`/api/auth/2fa/verify?mfa_token=${encodeURIComponent(mfaToken)}`, { body: { code } });
        setToken(r.access_token);
      }
      router.replace("/");
    } catch (err: any) {
      setError(err.errors ?? [err.message]);
    } finally {
      setPassword("");
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="w-full max-w-sm space-y-4 rounded-xl border border-bg-line bg-bg-panel p-8 shadow-2xl">
      <div className="flex items-center gap-2"><Gauge className="h-6 w-6 text-accent" /><span className="text-lg font-semibold">DualTrade <span className="text-accent">AI</span></span></div>
      <p className="text-sm text-ink-dim">{mfaToken ? "Enter the 6-digit code from your authenticator app." : "Sign in to the trading console."}</p>
      {params.get("expired") && !error && <ErrorBox errors="Your session expired. Please sign in again." />}
      <ErrorBox errors={error} />
      {!mfaToken ? (
        <>
          <Field label="Email"><Input type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          <Field label="Password"><Input type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
        </>
      ) : (
        <Field label="Authentication code"><Input inputMode="numeric" autoFocus maxLength={8} value={code} onChange={(e) => setCode(e.target.value)} /></Field>
      )}
      <Button className="w-full" disabled={busy}>{busy ? "Please wait…" : mfaToken ? "Verify" : "Sign in"}</Button>
      <div className="text-center text-xs"><Link href="/forgot" className="text-ink-dim hover:text-accent">Forgot password?</Link></div>
    </form>
  );
}

export default function LoginPage() {
  return <div className="flex min-h-screen items-center justify-center p-4"><Suspense><LoginForm /></Suspense></div>;
}
