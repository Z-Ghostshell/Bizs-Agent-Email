import { FormEvent, useEffect, useState } from "react";
import { Navigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../hooks/useAuth";

const BIZS_LOGO = "https://res.bizs.app/web/icon/webp/main.webp";

export default function LoginPage() {
  const { user, ready, login, loginWithExchangeToken } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [tokenExchanging, setTokenExchanging] = useState(false);

  useEffect(() => {
    const token = searchParams.get("token");
    if (!token || !ready || user || tokenExchanging) return;
    let cancelled = false;
    setTokenExchanging(true);
    setError(null);
    void loginWithExchangeToken(token)
      .then(() => {
        if (cancelled) return;
        setSearchParams({}, { replace: true });
      })
      .catch((err) => {
        if (cancelled) return;
        setError(
          err instanceof Error ? err.message : "Invalid or expired login link",
        );
        setSearchParams({}, { replace: true });
      })
      .finally(() => {
        if (!cancelled) setTokenExchanging(false);
      });
    return () => {
      cancelled = true;
    };
  }, [
    searchParams,
    ready,
    user,
    tokenExchanging,
    loginWithExchangeToken,
    setSearchParams,
  ]);

  if (ready && user) {
    return <Navigate to="/mail" replace />;
  }

  if (!ready || tokenExchanging) {
    return (
      <div className="login-page min-h-screen relative flex items-center justify-center p-6">
        <p className="text-sm font-medium text-slate-500">Signing you in…</p>
      </div>
    );
  }

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await login(email, password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setLoading(false);
    }
  }

  const inputClass =
    "w-full rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-slate-800 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 focus:border-indigo-400 transition-colors";

  return (
    <div className="login-page min-h-screen relative flex items-center justify-center p-6">
      <div className="login-page-glow" aria-hidden="true" />

      <div className="relative w-full max-w-[26rem]">
        <div className="mb-8 flex flex-col items-center text-center">
          <img
            src={BIZS_LOGO}
            alt="Bizs"
            className="h-12 w-12 rounded-[0.625rem] shadow-sm"
          />
          <h1 className="mt-4 text-[1.75rem] font-extrabold tracking-tight text-slate-900">
            <span className="text-indigo-600">Bizs</span> Agent Mail
          </h1>
          <p className="mt-2 max-w-xs text-sm font-medium text-slate-500">
            Sign in to your agent mailbox
          </p>
        </div>

        <div className="rounded-2xl border border-slate-100 bg-white p-8 shadow-[0_12px_40px_rgba(15,23,42,0.08)]">
          <form onSubmit={onSubmit} className="space-y-5">
            <div>
              <label
                htmlFor="login-email"
                className="mb-1.5 block text-sm font-medium text-slate-600"
              >
                Email
              </label>
              <input
                id="login-email"
                type="email"
                autoComplete="username"
                className={inputClass}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </div>
            <div>
              <label
                htmlFor="login-password"
                className="mb-1.5 block text-sm font-medium text-slate-600"
              >
                Password
              </label>
              <input
                id="login-password"
                type="password"
                autoComplete="current-password"
                className={inputClass}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            {error && (
              <p className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-600">
                {error}
              </p>
            )}
            <button
              type="submit"
              disabled={loading}
              className="w-full rounded-xl bg-indigo-600 py-3 text-sm font-bold text-white shadow-[0_4px_14px_rgba(79,70,229,0.3)] transition-all hover:-translate-y-0.5 hover:bg-indigo-700 hover:shadow-[0_8px_24px_rgba(79,70,229,0.4)] disabled:translate-y-0 disabled:opacity-50 disabled:hover:shadow-[0_4px_14px_rgba(79,70,229,0.3)]"
            >
              {loading ? "Signing in…" : "Sign in"}
            </button>
          </form>
        </div>

        <p className="mt-6 text-center text-xs font-medium text-slate-400">
          Part of{" "}
          <a
            href="https://bizs.dev"
            className="text-indigo-600 hover:text-indigo-700"
            target="_blank"
            rel="noopener noreferrer"
          >
            Bizs.dev
          </a>
        </p>
      </div>
    </div>
  );
}
