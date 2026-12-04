import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Check, ChevronDown, X } from "lucide-react";
import * as api from "../services/api";
import { mailboxStyleForEmail } from "../mailboxColors";
import { useImpersonation } from "../hooks/useImpersonation";
import { useMailboxUser } from "../hooks/useMailboxUser";
import { useTheme } from "../theme/themeContext";
import { useGroups } from "../hooks/useGroups";
import { useAttachmentDropZone } from "../hooks/useAttachmentDropZone";
import AttachmentPicker from "./AttachmentPicker";
import {
  MAX_OUTBOUND_ATTACHMENT_BYTES,
  filesToOutboundAttachments,
  totalAttachmentBytes,
} from "../utils/outboundAttachments";
import type { AliasOut, GroupAliasOut } from "../types";
import { emitThreadsRefresh } from "../store/unreadContext";

const inputClass =
  "w-full rounded-lg bg-input border border-input-border px-3 py-2 text-foreground text-sm placeholder:text-placeholder focus:outline-none focus:ring-2 focus:ring-ring";

export default function ComposeMailModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const mailboxUser = useMailboxUser();
  const { impersonationKey } = useImpersonation();
  const { theme } = useTheme();
  const { groups } = useGroups();
  const [aliases, setAliases] = useState<AliasOut[]>([]);
  const [to, setTo] = useState("");
  const [cc, setCc] = useState("");
  const [bcc, setBcc] = useState("");
  const [showCcBcc, setShowCcBcc] = useState(false);
  const [subject, setSubject] = useState("");
  const [text, setText] = useState("");
  const [fromMode, setFromMode] = useState<"personal" | "group">("personal");
  const [fromIdentity, setFromIdentity] = useState("");
  const [selectedGroupId, setSelectedGroupId] = useState<string | null>(null);
  /** Group send: primary or alias email; null only before any team pick in session */
  const [groupIdentity, setGroupIdentity] = useState<string | null>(null);
  const [groupAliasesById, setGroupAliasesById] = useState<
    Record<string, GroupAliasOut[]>
  >({});
  const [fromOpen, setFromOpen] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [attachmentFiles, setAttachmentFiles] = useState<File[]>([]);
  const fromRef = useRef<HTMLDivElement>(null);
  const { dragActive: composeDragActive, dropZoneProps: composeDropZoneProps } =
    useAttachmentDropZone({
      files: attachmentFiles,
      onChange: setAttachmentFiles,
      disabled: sending,
    });

  const primaryEmail = mailboxUser?.email ?? "";
  const aliasEmails = aliases.map((a) => a.email);

  const selectedGroup = useMemo(
    () => groups.find((g) => g.id === selectedGroupId) ?? null,
    [groups, selectedGroupId],
  );

  useEffect(() => {
    setAliases([]);
    let cancelled = false;
    (async () => {
      try {
        const list = await api.fetchMailboxAliases();
        if (!cancelled) setAliases(list);
      } catch {
        if (!cancelled) setAliases([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [impersonationKey]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    (async () => {
      if (groups.length === 0) {
        if (!cancelled) setGroupAliasesById({});
        return;
      }
      try {
        const pairs = await Promise.all(
          groups.map(async (g) => {
            const als = await api.fetchGroupAliases(g.id).catch(() => []);
            return [g.id, als] as const;
          }),
        );
        if (!cancelled) setGroupAliasesById(Object.fromEntries(pairs));
      } catch {
        if (!cancelled) setGroupAliasesById({});
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open, groups, impersonationKey]);

  useEffect(() => {
    if (!open) {
      setTo("");
      setCc("");
      setBcc("");
      setShowCcBcc(false);
      setSubject("");
      setText("");
      setError(null);
      setFromOpen(false);
      setFromIdentity("");
      setFromMode("personal");
      setSelectedGroupId(null);
      setGroupIdentity(null);
      setGroupAliasesById({});
      setAttachmentFiles([]);
      return;
    }
    if (primaryEmail) {
      setFromIdentity(primaryEmail);
      setFromMode("personal");
      setSelectedGroupId(null);
      setGroupIdentity(null);
    }
  }, [open, primaryEmail, impersonationKey]);

  useEffect(() => {
    if (!open) return;
    function onDoc(e: MouseEvent) {
      if (!fromRef.current?.contains(e.target as Node)) setFromOpen(false);
    }
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  async function onSubmit(e: FormEvent) {
    e.preventDefault();
    if (!to.trim() || !text.trim()) return;
    if (fromMode === "group") {
      if (!selectedGroupId) return;
    } else if (!fromIdentity) {
      return;
    }
    if (totalAttachmentBytes(attachmentFiles) > MAX_OUTBOUND_ATTACHMENT_BYTES) {
      setError("Total attachment size exceeds 20 MB limit.");
      return;
    }

    setSending(true);
    setError(null);
    try {
      const attachments =
        attachmentFiles.length > 0
          ? await filesToOutboundAttachments(attachmentFiles)
          : undefined;
      const payload = {
        to: to.trim(),
        cc: cc.trim() || undefined,
        bcc: bcc.trim() || undefined,
        subject: subject.trim(),
        text: text.trim(),
        ...(attachments ? { attachments } : {}),
      };
      if (fromMode === "group" && selectedGroupId && selectedGroup) {
        const groupPayload = {
          ...payload,
          ...(groupIdentity &&
          groupIdentity.toLowerCase() !== selectedGroup.email.toLowerCase()
            ? { from_identity: groupIdentity }
            : {}),
        };
        const res = await api.composeGroupThread(selectedGroupId, groupPayload);
        emitThreadsRefresh();
        onClose();
        navigate(`/groups/${selectedGroupId}/${res.thread_id}`);
      } else {
        const res = await api.composeThread({
          ...payload,
          from_identity: fromIdentity,
        });
        emitThreadsRefresh();
        onClose();
        navigate(`/mail/${res.thread_id}`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Send failed");
    } finally {
      setSending(false);
    }
  }

  if (!open) return null;

  const personalOptions = Array.from(
    new Set([primaryEmail, ...aliasEmails].filter(Boolean)),
  );

  const sendDisabled =
    sending ||
    !to.trim() ||
    !text.trim() ||
    (fromMode === "group" && !selectedGroupId) ||
    (fromMode === "personal" && !fromIdentity) ||
    totalAttachmentBytes(attachmentFiles) > MAX_OUTBOUND_ATTACHMENT_BYTES;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-overlay backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="compose-title"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl max-h-[90vh] flex flex-col rounded-xl border border-border bg-card shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="flex items-center justify-between border-b border-border px-4 py-3 shrink-0">
          <h2
            id="compose-title"
            className="text-lg font-semibold text-foreground"
          >
            New message
          </h2>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-menu-hover hover:text-foreground"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        </header>

        <form onSubmit={onSubmit} className="flex flex-col flex-1 min-h-0">
          <div className="flex-1 overflow-y-auto px-4 py-3 space-y-4">
            {error && <p className="text-sm text-red-500">{error}</p>}

            <div>
              <label className="block text-xs uppercase text-label mb-1">
                To
              </label>
              <input
                type="text"
                className={inputClass}
                value={to}
                onChange={(e) => setTo(e.target.value)}
                placeholder="name@example.com"
                autoComplete="email"
                required
              />
            </div>

            {!showCcBcc ? (
              <button
                type="button"
                className="text-xs text-link hover:text-link-hover"
                onClick={() => setShowCcBcc(true)}
              >
                Cc / Bcc
              </button>
            ) : (
              <>
                <div>
                  <label className="block text-xs uppercase text-label mb-1">
                    Cc
                  </label>
                  <input
                    type="text"
                    className={inputClass}
                    value={cc}
                    onChange={(e) => setCc(e.target.value)}
                    placeholder="Optional"
                  />
                </div>
                <div>
                  <label className="block text-xs uppercase text-label mb-1">
                    Bcc
                  </label>
                  <input
                    type="text"
                    className={inputClass}
                    value={bcc}
                    onChange={(e) => setBcc(e.target.value)}
                    placeholder="Optional"
                  />
                </div>
              </>
            )}

            <div className="relative" ref={fromRef}>
              <label className="block text-xs uppercase text-label mb-1">
                From
              </label>
              <button
                type="button"
                onClick={() => setFromOpen((v) => !v)}
                className={`flex w-full items-center justify-between gap-2 rounded-lg border border-input-border bg-input px-3 py-2.5 text-left text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-ring ${fromOpen ? "ring-2 ring-ring" : ""}`}
              >
                <span className="flex min-w-0 flex-col gap-0.5 sm:flex-row sm:items-center sm:gap-2">
                  {fromMode === "group" && selectedGroup ? (
                    groupIdentity &&
                    groupIdentity.toLowerCase() !==
                      selectedGroup.email.toLowerCase() ? (
                      <>
                        <span className="text-foreground font-medium truncate">
                          {(groupAliasesById[selectedGroup.id] ?? [])
                            .find(
                              (x) =>
                                x.email.toLowerCase() ===
                                groupIdentity.toLowerCase(),
                            )
                            ?.display_name?.trim() || selectedGroup.name}
                        </span>
                        <span
                          className={`max-w-full shrink-0 truncate text-xs ${
                            mailboxStyleForEmail(
                              groupIdentity,
                              selectedGroup.email,
                              (groupAliasesById[selectedGroup.id] ?? []).map(
                                (a) => a.email,
                              ),
                              theme,
                            ).thread
                          }`}
                        >
                          {groupIdentity}
                        </span>
                      </>
                    ) : (
                      <>
                        <span className="text-foreground font-medium truncate">
                          {selectedGroup.name}
                        </span>
                        <span className="text-muted-foreground text-xs truncate">
                          {selectedGroup.email}
                        </span>
                      </>
                    )
                  ) : fromIdentity ? (
                    <span className="flex min-w-0 flex-col gap-0.5 sm:flex-row sm:items-center sm:gap-2">
                      {(() => {
                        const row = aliases.find(
                          (x) =>
                            x.email.toLowerCase() ===
                            fromIdentity.toLowerCase(),
                        );
                        const rawDn = row?.display_name?.trim();
                        const isPrimary =
                          fromIdentity.toLowerCase() ===
                          primaryEmail.toLowerCase();
                        const dn = isPrimary
                          ? mailboxUser?.name?.trim() || null
                          : rawDn || null;
                        return dn ? (
                          <span className="truncate font-medium text-foreground">
                            {dn}
                          </span>
                        ) : null;
                      })()}
                      <span
                        className={`shrink-0 truncate ${mailboxStyleForEmail(fromIdentity, primaryEmail, aliasEmails, theme).thread}`}
                      >
                        {fromIdentity}
                      </span>
                    </span>
                  ) : null}
                </span>
                <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" />
              </button>
              {fromOpen && (
                <div
                  className="absolute left-0 right-0 z-10 mt-1 max-h-60 overflow-y-auto rounded-xl border border-dropdown-border bg-dropdown py-1 shadow-xl"
                  role="listbox"
                >
                  <p className="px-3 py-1.5 text-[10px] uppercase tracking-wide text-label">
                    Your mailboxes
                  </p>
                  {personalOptions.map((email) => {
                    const st = mailboxStyleForEmail(
                      email,
                      primaryEmail,
                      aliasEmails,
                      theme,
                    );
                    const selected =
                      fromMode === "personal" && fromIdentity === email;
                    const isPrimary =
                      email.toLowerCase() === primaryEmail.toLowerCase();
                    const personalDn = isPrimary
                      ? mailboxUser?.name?.trim()
                      : aliases
                          .find(
                            (x) =>
                              x.email.toLowerCase() === email.toLowerCase(),
                          )
                          ?.display_name?.trim();
                    return (
                      <button
                        key={email}
                        type="button"
                        role="option"
                        aria-selected={selected}
                        className={`flex w-full flex-col items-start gap-0.5 px-3 py-2.5 text-left text-sm hover:bg-dropdown-hover sm:flex-row sm:items-center sm:gap-2 ${selected ? "bg-dropdown-selected" : ""}`}
                        onClick={() => {
                          setFromMode("personal");
                          setSelectedGroupId(null);
                          setGroupIdentity(null);
                          setFromIdentity(email);
                          setFromOpen(false);
                        }}
                      >
                        {personalDn ? (
                          <span className="text-xs font-medium text-foreground">
                            {personalDn}
                          </span>
                        ) : null}
                        <span className={`shrink-0 ${st.thread}`}>{email}</span>
                        {email === primaryEmail && (
                          <span className="text-[10px] text-muted-foreground">
                            Primary
                          </span>
                        )}
                        {selected && (
                          <Check className="ml-auto h-4 w-4 text-link" />
                        )}
                      </button>
                    );
                  })}
                  {groups.length > 0 && (
                    <>
                      <p className="px-3 py-1.5 text-[10px] uppercase tracking-wide text-label border-t border-border mt-1">
                        Team
                      </p>
                      {groups.map((g) => {
                        const ga = [...(groupAliasesById[g.id] ?? [])].sort(
                          (a, b) => a.email.localeCompare(b.email),
                        );
                        const aliasEmailsForGroup = ga.map((a) => a.email);
                        const primarySelected =
                          fromMode === "group" &&
                          selectedGroupId === g.id &&
                          (groupIdentity == null ||
                            groupIdentity.toLowerCase() ===
                              g.email.toLowerCase());
                        const primarySt = mailboxStyleForEmail(
                          g.email,
                          g.email,
                          aliasEmailsForGroup,
                          theme,
                        );
                        return (
                          <div
                            key={g.id}
                            className="border-b border-border/60 last:border-b-0"
                          >
                            <button
                              type="button"
                              role="option"
                              aria-selected={primarySelected}
                              className={`flex w-full flex-wrap items-center gap-x-2 gap-y-0.5 px-3 py-2.5 text-left text-sm hover:bg-dropdown-hover ${primarySelected ? "bg-dropdown-selected" : ""}`}
                              onClick={() => {
                                setFromMode("group");
                                setSelectedGroupId(g.id);
                                setGroupIdentity(g.email);
                                setFromOpen(false);
                              }}
                            >
                              <span className="min-w-0 flex-1 font-medium text-foreground">
                                {g.name}
                              </span>
                              <span
                                className={`max-w-[min(100%,220px)] shrink-0 truncate ${primarySt.thread}`}
                              >
                                {g.email}
                              </span>
                              {primarySelected && (
                                <Check className="ml-auto h-4 w-4 shrink-0 text-link" />
                              )}
                            </button>
                            {ga.map((al) => {
                              const st = mailboxStyleForEmail(
                                al.email,
                                g.email,
                                aliasEmailsForGroup,
                                theme,
                              );
                              const aliasSelected =
                                fromMode === "group" &&
                                selectedGroupId === g.id &&
                                groupIdentity?.toLowerCase() ===
                                  al.email.toLowerCase();
                              const adn = al.display_name?.trim();
                              return (
                                <button
                                  key={al.id}
                                  type="button"
                                  role="option"
                                  aria-selected={aliasSelected}
                                  className={`flex w-full items-start gap-2 pl-6 pr-3 py-2 text-left text-sm hover:bg-dropdown-hover ${aliasSelected ? "bg-dropdown-selected" : ""}`}
                                  onClick={() => {
                                    setFromMode("group");
                                    setSelectedGroupId(g.id);
                                    setGroupIdentity(al.email);
                                    setFromOpen(false);
                                  }}
                                >
                                  <span
                                    className="select-none pt-0.5 text-muted-foreground"
                                    aria-hidden
                                  >
                                    └
                                  </span>
                                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                                    {adn ? (
                                      <span className="truncate text-xs font-medium text-foreground">
                                        {adn}
                                      </span>
                                    ) : null}
                                    <span className={`truncate ${st.thread}`}>
                                      {al.email}
                                    </span>
                                  </div>
                                  {aliasSelected && (
                                    <Check className="h-4 w-4 shrink-0 text-link" />
                                  )}
                                </button>
                              );
                            })}
                          </div>
                        );
                      })}
                    </>
                  )}
                </div>
              )}
            </div>

            <div>
              <label className="block text-xs uppercase text-label mb-1">
                Subject
              </label>
              <input
                type="text"
                className={inputClass}
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                placeholder="Subject"
              />
            </div>

            <div>
              <label className="block text-xs uppercase text-label mb-1">
                Message
              </label>
              <div className="relative" {...composeDropZoneProps}>
                <textarea
                  className={`${inputClass} min-h-[200px] resize-y font-sans ${
                    composeDragActive ? "ring-2 ring-ring border-link" : ""
                  }`}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  placeholder="Write your message… (or drag files here)"
                  required
                />
                {composeDragActive && (
                  <div
                    className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-lg border-2 border-dashed border-link bg-link/10 text-sm font-medium text-link"
                    aria-hidden
                  >
                    Drop files to attach
                  </div>
                )}
              </div>
            </div>

            <AttachmentPicker
              files={attachmentFiles}
              onChange={setAttachmentFiles}
              disabled={sending}
              id="compose-attachment-input"
            />
          </div>

          <footer className="flex items-center justify-end gap-2 border-t border-border px-4 py-3 shrink-0">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg px-4 py-2 text-sm text-muted-foreground hover:bg-menu-hover hover:text-foreground"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={sendDisabled}
              className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              {sending ? "Sending…" : "Send"}
            </button>
          </footer>
        </form>
      </div>
    </div>
  );
}
