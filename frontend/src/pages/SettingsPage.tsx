import { FormEvent, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useTheme } from "../theme/themeContext";
import * as api from "../services/api";
import type {
  AliasOut,
  DelegationOut,
  ForwardingOut,
  ManualApiKeyOut,
} from "../types";
import { useUi } from "../contexts/uiContext";
import { useAuth } from "../hooks/useAuth";
import { domainOf, fullEmailFromLocalPart } from "../config";
import { THEMES } from "../theme/constants";

type SettingsTab = "appearance" | "account" | "mail";

const SETTINGS_TABS: { id: SettingsTab; label: string }[] = [
  { id: "appearance", label: "Appearance" },
  { id: "account", label: "Account" },
  { id: "mail", label: "Mail" },
];

function isSettingsTab(value: string | null): value is SettingsTab {
  return SETTINGS_TABS.some((tab) => tab.id === value);
}

function tabBtnClass(active: boolean) {
  return `min-w-0 truncate px-2 py-2.5 text-center text-sm font-medium border-b-2 -mb-px transition-colors sm:px-4 ${
    active
      ? "border-primary text-foreground"
      : "border-transparent text-muted-foreground hover:text-foreground"
  }`;
}

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-xl border border-border bg-card p-4 space-y-4 sm:p-6">
      <h2 className="text-base font-semibold text-foreground">{title}</h2>
      {children}
    </section>
  );
}

function AliasDisplayNameInput({
  alias,
  onSaved,
  readOnly = false,
}: {
  alias: AliasOut;
  onSaved: (row: AliasOut) => void;
  readOnly?: boolean;
}) {
  const [value, setValue] = useState(alias.display_name ?? "");
  const [saving, setSaving] = useState(false);
  const [showSaved, setShowSaved] = useState(false);
  const savedClearRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    setValue(alias.display_name ?? "");
  }, [alias.display_name, alias.id]);

  useEffect(() => {
    return () => {
      if (savedClearRef.current) clearTimeout(savedClearRef.current);
    };
  }, []);

  async function save() {
    const next = value.trim() === "" ? null : value.trim();
    const prev = alias.display_name ?? null;
    if (next === prev) return;
    setSaving(true);
    try {
      const row = await api.updateAlias(alias.id, { display_name: next });
      onSaved(row);
      if (savedClearRef.current) clearTimeout(savedClearRef.current);
      setShowSaved(true);
      savedClearRef.current = setTimeout(() => {
        setShowSaved(false);
        savedClearRef.current = null;
      }, 2200);
    } catch {
      setValue(alias.display_name ?? "");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex min-w-0 flex-1 items-center gap-1.5">
      {readOnly ? (
        <span className="min-w-0 text-sm text-muted-foreground truncate">
          {alias.display_name?.trim() || "—"}
        </span>
      ) : (
        <>
          <input
            type="text"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onBlur={() => void save()}
            disabled={saving}
            placeholder="Display name (optional)"
            aria-label={`Display name for ${alias.email}`}
            className="min-w-0 w-full sm:max-w-xs rounded-md border border-input-border bg-input px-2 py-1.5 text-sm text-foreground placeholder:text-placeholder focus:outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
          />
          <span
            className="shrink-0 w-11 text-right text-[11px] leading-none text-success-fg tabular-nums"
            aria-live="polite"
          >
            {showSaved ? "Saved" : "\u00a0"}
          </span>
        </>
      )}
    </div>
  );
}

// ── Countdown timer ───────────────────────────────────────────────────────

function ExpiryCountdown({ expiresAt }: { expiresAt: string }) {
  const [remaining, setRemaining] = useState("");

  useEffect(() => {
    function update() {
      const diff = new Date(expiresAt).getTime() - Date.now();
      if (diff <= 0) {
        setRemaining("Expired");
        return;
      }
      const mins = Math.floor(diff / 60000);
      const secs = Math.floor((diff % 60000) / 1000);
      setRemaining(`${mins}:${secs.toString().padStart(2, "0")}`);
    }
    update();
    const timer = setInterval(update, 1000);
    return () => clearInterval(timer);
  }, [expiresAt]);

  const expired = remaining === "Expired";
  return (
    <span className={expired ? "text-red-500" : "text-muted-foreground"}>
      Code expires in {remaining}
    </span>
  );
}

// ── Forwarding panel ──────────────────────────────────────────────────────

export default function SettingsPage() {
  const { user } = useAuth();
  const { theme, setTheme } = useTheme();
  const { confirm, toast } = useUi();
  const [searchParams, setSearchParams] = useSearchParams();
  const tabParam = searchParams.get("tab");
  const tab: SettingsTab = isSettingsTab(tabParam) ? tabParam : "appearance";

  const panelScrollRef = useRef<HTMLDivElement>(null);

  function setTab(next: SettingsTab) {
    if (next === tab) return;
    setSearchParams(next === "appearance" ? {} : { tab: next }, {
      replace: true,
      preventScrollReset: true,
    });
    panelScrollRef.current?.scrollTo({ top: 0 });
  }
  const [forwarding, setForwarding] = useState<
    ForwardingOut | null | undefined
  >(
    undefined, // undefined = loading
  );
  const [globalError, setGlobalError] = useState<string | null>(null);

  const [aliases, setAliases] = useState<AliasOut[] | undefined>(undefined);
  const [aliasInput, setAliasInput] = useState("");
  const [newAliasDisplayName, setNewAliasDisplayName] = useState("");
  const [aliasError, setAliasError] = useState<string | null>(null);
  const [aliasSaving, setAliasSaving] = useState(false);

  const [delegations, setDelegations] = useState<DelegationOut[] | undefined>(
    undefined,
  );
  const [delegateEmailInput, setDelegateEmailInput] = useState("");
  const [delegationError, setDelegationError] = useState<string | null>(null);
  const [delegationSaving, setDelegationSaving] = useState(false);

  const [apiKeys, setApiKeys] = useState<ManualApiKeyOut[] | undefined>(
    undefined,
  );
  const [apiKeyName, setApiKeyName] = useState("Bizs Agent Mail");
  const [apiKeyCanSend, setApiKeyCanSend] = useState(false);
  const [apiKeyError, setApiKeyError] = useState<string | null>(null);
  const [apiKeySaving, setApiKeySaving] = useState(false);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [passwordSaving, setPasswordSaving] = useState(false);

  // "set address" form
  const [inputEmail, setInputEmail] = useState("");
  const [setError, setSetError] = useState<string | null>(null);
  const [setSaving, setSetSaving] = useState(false);

  // "verify" form
  const [codeInput, setCodeInput] = useState("");
  const [verifyError, setVerifyError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);

  // "resend" state
  const [resending, setResending] = useState(false);
  const [resendError, setResendError] = useState<string | null>(null);
  const [resendCooldown, setResendCooldown] = useState(0);
  const cooldownRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    api
      .getForwarding()
      .then((f) => setForwarding(f))
      .catch(() => setForwarding(null));
    return () => {
      if (cooldownRef.current) clearInterval(cooldownRef.current);
    };
  }, []);

  useEffect(() => {
    api
      .fetchAliases()
      .then((a) => setAliases(a))
      .catch(() => setAliases([]));
  }, []);

  useEffect(() => {
    api
      .fetchDelegations()
      .then((d) => setDelegations(d))
      .catch(() => setDelegations([]));
  }, []);

  useEffect(() => {
    api
      .fetchManualApiKeys()
      .then((keys) => setApiKeys(keys))
      .catch(() => setApiKeys([]));
  }, []);

  async function onChangePassword(e: FormEvent) {
    e.preventDefault();
    setPasswordError(null);
    if (newPassword !== confirmPassword) {
      setPasswordError("New passwords do not match.");
      return;
    }
    if (newPassword.length < 6) {
      setPasswordError("New password must be at least 6 characters.");
      return;
    }
    setPasswordSaving(true);
    try {
      await api.changePassword({
        current_password: currentPassword,
        new_password: newPassword,
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      toast("Password updated", "success");
    } catch (err) {
      setPasswordError(
        err instanceof Error ? err.message : "Password update failed",
      );
    } finally {
      setPasswordSaving(false);
    }
  }

  async function onAddDelegation(e: FormEvent) {
    e.preventDefault();
    setDelegationError(null);
    const email = delegateEmailInput.trim();
    if (!email) return;
    setDelegationSaving(true);
    try {
      const row = await api.addDelegation(email);
      setDelegations((prev) => [...(prev ?? []), row]);
      setDelegateEmailInput("");
      toast("Delegate added", "success");
    } catch (err) {
      setDelegationError(err instanceof Error ? err.message : "Failed to add");
    } finally {
      setDelegationSaving(false);
    }
  }

  async function onRemoveDelegation(row: DelegationOut) {
    const ok = await confirm({
      title: "Remove delegate",
      message: `Remove ${row.delegate_email}? They will no longer be able to impersonate your account.`,
      confirmLabel: "Remove",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.removeDelegation(row.id);
      setDelegations((prev) => prev?.filter((d) => d.id !== row.id) ?? []);
      toast("Delegate removed", "success");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to remove", "error");
    }
  }

  async function onCreateApiKey(e: FormEvent) {
    e.preventDefault();
    setApiKeyError(null);
    const name = apiKeyName.trim();
    if (!name) return;
    setApiKeySaving(true);
    try {
      const created = await api.createManualApiKey(name, apiKeyCanSend);
      setApiKeys((prev) => [...(prev ?? []), created]);
      setApiKeyName("Bizs Agent Mail");
      setApiKeyCanSend(false);
      toast(apiKeyCanSend ? "Send key created" : "API key created", "success");
    } catch (err) {
      setApiKeyError(err instanceof Error ? err.message : "Failed to create");
    } finally {
      setApiKeySaving(false);
    }
  }

  async function onRevokeApiKey(row: ManualApiKeyOut) {
    const ok = await confirm({
      title: "Revoke API key",
      message: row.scopes.includes("email:write")
        ? `Revoke ${row.name} (${row.key_prefix}…)? Apps using this key will no longer be able to read or send your mail.`
        : `Revoke ${row.name} (${row.key_prefix}…)? Bizs Agent Mail using this key will stop seeing unread mail.`,
      confirmLabel: "Revoke",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.revokeManualApiKey(row.id);
      setApiKeys((prev) => prev?.filter((key) => key.id !== row.id) ?? []);
      toast("API key revoked", "success");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to revoke", "error");
    }
  }

  async function onCopyApiKey(value: string) {
    try {
      await navigator.clipboard.writeText(value);
      toast("API key copied", "success");
    } catch {
      toast("Could not copy the API key", "error");
    }
  }

  function startCooldown(seconds: number) {
    setResendCooldown(seconds);
    if (cooldownRef.current) clearInterval(cooldownRef.current);
    cooldownRef.current = setInterval(() => {
      setResendCooldown((v) => {
        if (v <= 1) {
          clearInterval(cooldownRef.current!);
          return 0;
        }
        return v - 1;
      });
    }, 1000);
  }

  async function onSetForwarding(e: FormEvent) {
    e.preventDefault();
    setSetError(null);
    setSetSaving(true);
    try {
      const result = await api.setForwarding(inputEmail.trim());
      setForwarding(result);
      setInputEmail("");
      setCodeInput("");
    } catch (err) {
      setSetError(
        err instanceof Error ? err.message : "Failed to set forwarding",
      );
    } finally {
      setSetSaving(false);
    }
  }

  async function onVerify(e: FormEvent) {
    e.preventDefault();
    setVerifyError(null);
    setVerifying(true);
    try {
      const result = await api.verifyForwarding(codeInput.trim());
      setForwarding(result);
      setCodeInput("");
    } catch (err) {
      setVerifyError(
        err instanceof Error ? err.message : "Verification failed",
      );
    } finally {
      setVerifying(false);
    }
  }

  async function onResendCode() {
    setResendError(null);
    setResending(true);
    try {
      const result = await api.resendForwardingCode();
      setForwarding(result);
      startCooldown(60);
    } catch (err) {
      // Extract wait seconds from 429 body if possible
      const msg = err instanceof Error ? err.message : "";
      const match = msg.match(/(\d+) seconds/);
      if (match) startCooldown(parseInt(match[1], 10));
      setResendError(msg || "Failed to resend");
    } finally {
      setResending(false);
    }
  }

  async function onAddAlias(e: FormEvent) {
    e.preventDefault();
    setAliasError(null);
    const userDomain = user?.email ? domainOf(user.email) : "";
    const full = fullEmailFromLocalPart(aliasInput, userDomain);
    if (!full) {
      if (aliasInput.trim().toLowerCase().includes("@")) {
        setAliasError(
          "Enter only the mailbox name (the part before @). The domain is fixed.",
        );
      } else {
        setAliasError("Enter a mailbox name.");
      }
      return;
    }
    setAliasSaving(true);
    try {
      const row = await api.createAlias(full, {
        display_name: newAliasDisplayName.trim() || null,
      });
      setAliases((prev) =>
        [...(prev ?? []), row].sort((a, b) => a.email.localeCompare(b.email)),
      );
      setAliasInput("");
      setNewAliasDisplayName("");
      toast("Alias added", "success");
    } catch (err) {
      setAliasError(err instanceof Error ? err.message : "Failed to add alias");
    } finally {
      setAliasSaving(false);
    }
  }

  async function onRemoveAlias(id: string, email: string) {
    const ok = await confirm({
      title: "Remove alias",
      message: `Remove ${email}? New mail to this address will no longer be routed to your inbox after the allowlist updates.`,
      confirmLabel: "Remove",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteAlias(id);
      setAliases((prev) => (prev ?? []).filter((a) => a.id !== id));
      toast("Alias removed", "success");
    } catch (err) {
      setGlobalError(
        err instanceof Error ? err.message : "Failed to remove alias",
      );
    }
  }

  async function onDeleteForwarding() {
    const ok = await confirm({
      title: "Remove forwarding",
      message: "Remove forwarding configuration?",
      confirmLabel: "Remove",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteForwarding();
      setForwarding(null);
      setInputEmail("");
      toast("Forwarding removed", "success");
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : "Failed to remove");
    }
  }

  // ── Aliases (admin can manage; others read-only) ─────────────────────────
  const canManageAliases = user?.role === "admin";

  return (
    <div className="mx-auto flex min-h-0 w-full min-w-0 max-w-5xl flex-1 flex-col">
      <div className="shrink-0 space-y-3 px-4 pt-4 sm:space-y-4 sm:px-6 sm:pt-6">
        <h1 className="font-display text-xl text-heading sm:text-2xl">
          Settings
        </h1>

        {globalError && <p className="text-red-500 text-sm">{globalError}</p>}

        <div
          role="tablist"
          aria-label="Settings sections"
          className="grid grid-cols-3 overflow-hidden border-b border-border"
        >
          {SETTINGS_TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              id={`settings-tab-${item.id}`}
              aria-selected={tab === item.id}
              aria-controls={`settings-panel-${item.id}`}
              tabIndex={tab === item.id ? 0 : -1}
              onClick={() => setTab(item.id)}
              className={tabBtnClass(tab === item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      <div
        ref={panelScrollRef}
        className="min-h-0 min-w-0 flex-1 overflow-y-auto overflow-x-hidden px-4 pb-4 pt-4 sm:px-6 sm:pb-6 [overflow-anchor:none]"
      >
        <div
          role="tabpanel"
          id="settings-panel-appearance"
          aria-labelledby="settings-tab-appearance"
          hidden={tab !== "appearance"}
          className="space-y-6"
        >
          <Section title="Appearance">
            <p className="text-sm text-muted-foreground">
              Color theme for this browser. Your choice is saved locally.
            </p>
            <div className="grid grid-cols-3 gap-2">
              {THEMES.map((t) => (
                <button
                  key={t.id}
                  type="button"
                  onClick={() => setTheme(t.id)}
                  className={`rounded-lg border px-3 py-2 text-sm font-medium transition-colors sm:px-4 ${
                    theme === t.id
                      ? "border-thread-active-border bg-nav-active text-nav-active-fg"
                      : "border-border bg-input text-foreground hover:bg-secondary"
                  }`}
                >
                  {t.label}
                </button>
              ))}
            </div>
          </Section>
        </div>

        <div
          role="tabpanel"
          id="settings-panel-account"
          aria-labelledby="settings-tab-account"
          hidden={tab !== "account"}
          className="space-y-6"
        >
          {/* Account info */}
          <Section title="Profile">
            <div className="flex min-w-0 items-center gap-3">
              <div className="w-10 h-10 rounded-full bg-admin-badge-bg flex items-center justify-center text-admin-badge-fg font-semibold text-base shrink-0">
                {user?.name?.[0]?.toUpperCase() ??
                  user?.email?.[0]?.toUpperCase()}
              </div>
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm text-foreground">
                  {user?.name || user?.email}
                </p>
                <p className="truncate text-xs text-muted-foreground">
                  {user?.email}
                </p>
              </div>
              {user?.role === "admin" && (
                <span className="shrink-0 text-xs bg-admin-badge-bg text-admin-badge-fg px-2 py-0.5 rounded-full">
                  admin
                </span>
              )}
            </div>
          </Section>

          <Section title="Password">
            <p className="text-sm text-muted-foreground">
              Change the password you use to sign in to Bizs Agent Mail.
            </p>
            <form onSubmit={onChangePassword} className="space-y-3">
              <div>
                <label
                  htmlFor="settings-current-password"
                  className="block text-xs uppercase tracking-wide text-muted-foreground mb-1"
                >
                  Current password
                </label>
                <input
                  id="settings-current-password"
                  type="password"
                  autoComplete="current-password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  required
                  className="w-full rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              <div>
                <label
                  htmlFor="settings-new-password"
                  className="block text-xs uppercase tracking-wide text-muted-foreground mb-1"
                >
                  New password
                </label>
                <input
                  id="settings-new-password"
                  type="password"
                  autoComplete="new-password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  required
                  minLength={6}
                  className="w-full rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              <div>
                <label
                  htmlFor="settings-confirm-password"
                  className="block text-xs uppercase tracking-wide text-muted-foreground mb-1"
                >
                  Confirm new password
                </label>
                <input
                  id="settings-confirm-password"
                  type="password"
                  autoComplete="new-password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  required
                  minLength={6}
                  className="w-full rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
              {passwordError ? (
                <p role="alert" className="text-red-500 text-sm">
                  {passwordError}
                </p>
              ) : null}
              <button
                type="submit"
                disabled={
                  passwordSaving ||
                  !currentPassword ||
                  !newPassword ||
                  !confirmPassword
                }
                className="w-full rounded-lg bg-primary text-primary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90 disabled:opacity-50 sm:w-auto"
              >
                {passwordSaving ? "Updating…" : "Update password"}
              </button>
            </form>
          </Section>

          <Section title="Account delegation">
            <p className="text-sm text-muted-foreground">
              Allow other users in Bizs Agent Mail to impersonate your account.
              They can read and send your personal mail and use your group
              memberships. They cannot change your settings or use site admin
              tools on your behalf. Maximum 10 delegates.
            </p>
            {delegations === undefined ? (
              <p className="text-sm text-muted-foreground">Loading…</p>
            ) : (
              <>
                <form onSubmit={onAddDelegation} className="space-y-2">
                  <label className="block text-xs uppercase tracking-wide text-muted-foreground">
                    Delegate email
                  </label>
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <input
                      type="email"
                      value={delegateEmailInput}
                      onChange={(e) => setDelegateEmailInput(e.target.value)}
                      placeholder="colleague@example.com"
                      className="min-w-0 w-full flex-1 rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                      autoComplete="off"
                    />
                    <button
                      type="submit"
                      disabled={delegationSaving || !delegateEmailInput.trim()}
                      className="w-full shrink-0 rounded-lg bg-primary text-primary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90 disabled:opacity-50 sm:w-auto"
                    >
                      {delegationSaving ? "Adding…" : "Add delegate"}
                    </button>
                  </div>
                  {delegationError ? (
                    <p role="alert" className="text-red-500 text-sm">
                      {delegationError}
                    </p>
                  ) : null}
                </form>
                {delegations.length > 0 && (
                  <ul className="divide-y divide-divider border border-border rounded-lg overflow-hidden">
                    {delegations.map((d) => (
                      <li
                        key={d.id}
                        className="flex items-center justify-between gap-3 px-3 py-3 text-sm"
                      >
                        <div className="min-w-0">
                          <p className="text-foreground font-mono text-xs sm:text-sm truncate">
                            {d.delegate_email}
                          </p>
                          {d.delegate_name ? (
                            <p className="text-xs text-muted-foreground truncate">
                              {d.delegate_name}
                            </p>
                          ) : null}
                        </div>
                        <button
                          type="button"
                          onClick={() => void onRemoveDelegation(d)}
                          className="shrink-0 text-sm text-red-500 hover:text-red-400"
                        >
                          Remove
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </Section>

          <Section title="Personal API keys">
            <p className="text-sm text-muted-foreground">
              Create a key for this mailbox. Leave send off for the Bizs Agent
              Mail menu bar: that key can only read mail. Turn send on to add{" "}
              <span className="text-foreground">email:write</span>, so the key
              can also send and reply as your address. The full key stays in
              this list. Copy it into an app together with this site&apos;s
              domain. Maximum 10 keys. Keys issued when a mailbox is provisioned
              are separate and are not listed here.
            </p>
            {apiKeys === undefined ? (
              <p className="text-sm text-muted-foreground">Loading…</p>
            ) : (
              <>
                <form onSubmit={onCreateApiKey} className="space-y-2">
                  <label
                    htmlFor="settings-api-key-name"
                    className="block text-xs uppercase tracking-wide text-muted-foreground"
                  >
                    Key name
                  </label>
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <input
                      id="settings-api-key-name"
                      type="text"
                      value={apiKeyName}
                      onChange={(e) => setApiKeyName(e.target.value)}
                      maxLength={80}
                      className="min-w-0 w-full flex-1 rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
                      autoComplete="off"
                    />
                    <button
                      type="submit"
                      disabled={apiKeySaving || !apiKeyName.trim()}
                      className="w-full shrink-0 rounded-lg bg-primary text-primary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90 disabled:opacity-50 sm:w-auto"
                    >
                      {apiKeySaving ? "Creating…" : "Create key"}
                    </button>
                  </div>
                  <label className="flex items-start gap-2 text-sm text-foreground">
                    <input
                      type="checkbox"
                      checked={apiKeyCanSend}
                      onChange={(e) => setApiKeyCanSend(e.target.checked)}
                      className="mt-1"
                    />
                    <span>
                      Allow this key to send mail
                      <span className="mt-0.5 block text-xs text-muted-foreground">
                        Adds email:write on top of email:read, so this key can
                        send. Leave this off for the menu bar.
                      </span>
                    </span>
                  </label>
                  {apiKeyError ? (
                    <p role="alert" className="text-red-500 text-sm">
                      {apiKeyError}
                    </p>
                  ) : null}
                </form>
                {apiKeys.length > 0 && (
                  <ul className="divide-y divide-divider border border-border rounded-lg overflow-hidden">
                    {apiKeys.map((key) => (
                      <li key={key.id} className="space-y-2 px-3 py-3 text-sm">
                        <div className="flex items-center justify-between gap-3">
                          <div className="min-w-0">
                            <p className="truncate text-foreground">
                              {key.name}
                            </p>
                            <p className="font-mono text-xs text-muted-foreground">
                              {key.scopes.join(" · ") || "email:read"}
                            </p>
                          </div>
                          <button
                            type="button"
                            onClick={() => void onRevokeApiKey(key)}
                            className="shrink-0 text-sm text-red-500 hover:text-red-400"
                          >
                            Revoke
                          </button>
                        </div>
                        {key.api_key ? (
                          <div className="flex items-start gap-2">
                            <p className="min-w-0 flex-1 break-all font-mono text-xs text-foreground">
                              {key.api_key}
                            </p>
                            <button
                              type="button"
                              onClick={() => {
                                if (key.api_key) void onCopyApiKey(key.api_key);
                              }}
                              className="shrink-0 rounded-lg border border-border px-3 py-1.5 text-xs text-foreground hover:bg-secondary"
                            >
                              Copy
                            </button>
                          </div>
                        ) : (
                          <p className="font-mono text-xs text-muted-foreground">
                            {key.key_prefix}…
                          </p>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </Section>
        </div>

        <div
          role="tabpanel"
          id="settings-panel-mail"
          aria-labelledby="settings-tab-mail"
          hidden={tab !== "mail"}
          className="space-y-6"
        >
          {/* Email aliases */}
          <Section title="Email aliases">
            <p className="text-sm text-muted-foreground">
              Add an extra mailbox name on{" "}
              <span className="text-foreground">
                @{user?.email ? domainOf(user.email) : "…"}
              </span>
              . Mail sent to that address is delivered to this account. Names
              must be unique across all users and groups. Optional{" "}
              <span className="text-foreground">display name</span> controls how
              your name appears when you send from that alias; leave it blank to
              send as the address only.
              {!canManageAliases && (
                <>
                  {" "}
                  Only administrators can add or change aliases; contact your
                  admin if you need one.
                </>
              )}
            </p>
            {aliases === undefined ? (
              <p className="text-sm text-muted-foreground">Loading…</p>
            ) : (
              <>
                {canManageAliases && (
                  <form onSubmit={onAddAlias} className="space-y-2">
                    <div className="space-y-1">
                      <label className="block text-xs uppercase tracking-wide text-muted-foreground">
                        New alias (local part only)
                      </label>
                      <div className="flex flex-col gap-2 sm:flex-row sm:items-stretch">
                        <div className="flex min-w-0 w-full flex-1 overflow-hidden rounded-lg border border-input-border bg-input focus-within:ring-2 focus-within:ring-ring">
                          <input
                            type="text"
                            inputMode="email"
                            autoComplete="off"
                            value={aliasInput}
                            onChange={(e) => setAliasInput(e.target.value)}
                            placeholder="e.g. support"
                            className="min-w-0 flex-1 bg-transparent px-3 py-2 text-foreground text-sm focus:outline-none"
                          />
                          <span className="shrink-0 max-w-[45%] truncate px-2 py-2 text-sm text-muted-foreground border-l border-input-border bg-secondary sm:max-w-none sm:px-3">
                            @{user?.email ? domainOf(user.email) : "…"}
                          </span>
                        </div>
                        <button
                          type="submit"
                          disabled={aliasSaving || !aliasInput.trim()}
                          className="w-full shrink-0 rounded-lg bg-primary text-primary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90 disabled:opacity-50 min-h-[42px] sm:w-auto"
                        >
                          {aliasSaving ? "Adding…" : "Add"}
                        </button>
                      </div>
                      <div className="space-y-1">
                        <label className="block text-xs uppercase tracking-wide text-muted-foreground">
                          Display name (optional)
                        </label>
                        <input
                          type="text"
                          value={newAliasDisplayName}
                          onChange={(e) =>
                            setNewAliasDisplayName(e.target.value)
                          }
                          placeholder="How your name appears when sending from this alias"
                          className="w-full rounded-lg border border-input-border bg-input px-3 py-2 text-sm text-foreground placeholder:text-placeholder focus:outline-none focus:ring-2 focus:ring-ring"
                        />
                      </div>
                    </div>
                    {aliasError ? (
                      <p
                        role="alert"
                        className="text-red-500 text-sm leading-snug"
                      >
                        {aliasError}
                      </p>
                    ) : null}
                  </form>
                )}
                {aliases.length > 0 ? (
                  <ul className="divide-y divide-divider border border-border rounded-lg overflow-hidden">
                    {aliases.map((a) => (
                      <li
                        key={a.id}
                        className="flex flex-col gap-2 px-3 py-3 text-sm sm:flex-row sm:items-center sm:justify-between sm:gap-3"
                      >
                        <span
                          className="min-w-0 break-all font-mono text-xs text-foreground sm:shrink-0 sm:text-sm"
                          title={a.email}
                        >
                          {a.email}
                        </span>
                        <AliasDisplayNameInput
                          alias={a}
                          readOnly={!canManageAliases}
                          onSaved={(row) =>
                            setAliases((prev) =>
                              (prev ?? []).map((x) =>
                                x.id === row.id ? row : x,
                              ),
                            )
                          }
                        />
                        {canManageAliases && (
                          <button
                            type="button"
                            onClick={() => onRemoveAlias(a.id, a.email)}
                            className="text-xs text-red-500 hover:text-red-600 shrink-0 self-end sm:self-center"
                          >
                            Remove
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                ) : (
                  !canManageAliases && (
                    <p className="text-sm text-muted-foreground">No aliases.</p>
                  )
                )}
              </>
            )}
          </Section>

          {/* Forwarding */}
          <Section title="Email Forwarding">
            <p className="text-sm text-muted-foreground">
              Forward a copy of incoming mail to a personal address. The address
              must be verified before forwarding activates.
            </p>

            {forwarding === undefined ? (
              <p className="text-sm text-muted-foreground">Loading…</p>
            ) : (
              <>
                {/* State 1: not configured or change */}
                {(!forwarding || forwarding.is_verified) && (
                  <form onSubmit={onSetForwarding} className="space-y-3">
                    {forwarding?.is_verified && (
                      <div className="flex min-w-0 items-center gap-3 p-3 rounded-lg bg-success-bg border border-success-border">
                        <span className="text-success-fg text-lg shrink-0">
                          ✓
                        </span>
                        <div className="min-w-0 flex-1">
                          <p className="text-sm text-success-fg font-medium">
                            Forwarding active
                          </p>
                          <p className="text-xs text-muted-foreground truncate">
                            {forwarding.forward_email}
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={onDeleteForwarding}
                          className="shrink-0 text-xs text-red-500 hover:text-red-600"
                        >
                          Remove
                        </button>
                      </div>
                    )}
                    <div>
                      <label className="block text-xs uppercase tracking-wide text-muted-foreground mb-1">
                        {forwarding?.is_verified
                          ? "Change forwarding address"
                          : "Forward to"}
                      </label>
                      <div className="flex flex-col gap-2 sm:flex-row">
                        <input
                          type="email"
                          required
                          placeholder="personal@gmail.com"
                          value={inputEmail}
                          onChange={(e) => setInputEmail(e.target.value)}
                          className="min-w-0 w-full flex-1 rounded-lg bg-input border border-input-border px-3 py-2 text-foreground text-sm focus:outline-none focus:ring-2 focus:ring-ring"
                        />
                        <button
                          type="submit"
                          disabled={setSaving || !inputEmail.trim()}
                          className="w-full shrink-0 rounded-lg bg-primary text-primary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90 disabled:opacity-50 sm:w-auto"
                        >
                          {setSaving
                            ? "Sending…"
                            : forwarding?.is_verified
                              ? "Change"
                              : "Set up"}
                        </button>
                      </div>
                      {setError && (
                        <p className="text-red-500 text-xs mt-1">{setError}</p>
                      )}
                    </div>
                  </form>
                )}

                {/* State 2: pending verification */}
                {forwarding && !forwarding.is_verified && (
                  <div className="space-y-4">
                    <div className="p-3 rounded-lg bg-warning-bg border border-warning-border">
                      <p className="text-sm text-warning-fg font-medium mb-0.5">
                        Verification required
                      </p>
                      <p className="text-xs text-muted-foreground">
                        A 6-digit code was sent to{" "}
                        <span className="text-foreground">
                          {forwarding.forward_email}
                        </span>
                        . Enter it below to activate forwarding.
                      </p>
                    </div>

                    <form onSubmit={onVerify} className="space-y-2">
                      <label className="block text-xs uppercase tracking-wide text-muted-foreground">
                        Verification code
                      </label>
                      <div className="flex gap-2">
                        <input
                          type="text"
                          inputMode="numeric"
                          maxLength={6}
                          pattern="\d{6}"
                          required
                          placeholder="123456"
                          value={codeInput}
                          onChange={(e) =>
                            setCodeInput(e.target.value.replace(/\D/g, ""))
                          }
                          className="w-36 rounded-lg bg-input border border-input-border px-3 py-2 text-foreground text-sm tracking-widest focus:outline-none focus:ring-2 focus:ring-ring"
                        />
                        <button
                          type="submit"
                          disabled={verifying || codeInput.length < 6}
                          className="rounded-lg bg-primary text-primary-foreground font-semibold px-4 py-2 text-sm hover:opacity-90 disabled:opacity-50"
                        >
                          {verifying ? "Verifying…" : "Verify"}
                        </button>
                      </div>
                      {verifyError && (
                        <p className="text-red-500 text-xs">{verifyError}</p>
                      )}
                    </form>

                    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-muted-foreground">
                      {forwarding.code_expires_at && (
                        <ExpiryCountdown
                          expiresAt={forwarding.code_expires_at}
                        />
                      )}
                      <button
                        type="button"
                        onClick={onResendCode}
                        disabled={resending || resendCooldown > 0}
                        className="text-link hover:text-link-hover disabled:opacity-50 disabled:cursor-not-allowed"
                      >
                        {resending
                          ? "Sending…"
                          : resendCooldown > 0
                            ? `Resend in ${resendCooldown}s`
                            : "Resend code"}
                      </button>
                    </div>
                    {resendError && (
                      <p className="text-red-500 text-xs">{resendError}</p>
                    )}

                    <button
                      type="button"
                      onClick={onDeleteForwarding}
                      className="text-xs text-muted-foreground hover:text-foreground underline"
                    >
                      Cancel and remove this configuration
                    </button>
                  </div>
                )}
              </>
            )}
          </Section>
        </div>
      </div>
    </div>
  );
}
