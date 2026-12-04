import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  Copy,
  Pencil,
  Plus,
  Trash2,
  Zap,
} from "lucide-react";
import EmailRuleFormModal from "../components/EmailRuleFormModal";
import {
  duplicateRuleName,
  emailRuleToFormState,
  emptyEmailRuleForm,
  type EmailRuleFormState,
} from "../components/emailRuleForm";
import GroupRulePermissionHint from "../components/GroupRulePermissionHint";
import * as api from "../services/api";
import type { EmailRule, RuleScope } from "../types";
import { useGroups } from "../hooks/useGroups";
import { useUi } from "../contexts/uiContext";
import { useAuth } from "../hooks/useAuth";
import {
  canManageGroupRules,
  lacksGroupRulePermission,
} from "../lib/groupRulePermissions";

const ACTION_LABELS: Record<string, string> = {
  nop: "Ignore",
  reply: "Reply",
  forward: "Forward",
  sendto: "Send to",
};

const metaBadgeClass =
  "inline-flex shrink-0 items-center rounded-full px-2 py-0.5 text-[11px] font-medium leading-none";

const ACTION_BADGE: Record<string, string> = {
  nop: "bg-slate-500/15 text-slate-700 dark:text-slate-300",
  reply: "bg-blue-500/15 text-blue-700 dark:text-blue-300",
  forward: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  sendto: "bg-violet-500/15 text-violet-700 dark:text-violet-300",
};

const DISABLED_BADGE = "bg-red-500/10 text-red-700 dark:text-red-300";

const iconBtnClass =
  "rounded p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-muted-foreground";

function Section({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <section className="rounded-xl border border-border bg-card p-6 space-y-4">
      <h2 className="text-base font-semibold text-foreground">{title}</h2>
      {children}
    </section>
  );
}

export default function EmailRulesPage() {
  const { groups } = useGroups();
  const { user } = useAuth();
  const { toast, confirm } = useUi();
  const isSiteAdmin = user?.role === "admin";
  const [scope, setScope] = useState<RuleScope>("personal");
  const [groupId, setGroupId] = useState<string>("");
  const [rules, setRules] = useState<EmailRule[]>([]);
  const [rulesLoading, setRulesLoading] = useState(true);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [duplicating, setDuplicating] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<EmailRuleFormState>(emptyEmailRuleForm);
  const [saving, setSaving] = useState(false);
  const hasGroups = groups.length > 0;
  const selectedGroup =
    scope === "group" ? groups.find((g) => g.id === groupId) : undefined;
  const groupRulesDenied =
    scope === "group" &&
    !!groupId &&
    lacksGroupRulePermission(selectedGroup?.my_role);

  const loadRules = useCallback(async () => {
    setRulesLoading(true);
    try {
      const gid = scope === "group" ? groupId : undefined;
      if (scope === "group" && !gid) {
        setRules([]);
        return;
      }
      if (groupRulesDenied) {
        setRules([]);
        return;
      }
      const r = await api.fetchEmailRules(scope, gid);
      setRules(r);
    } catch (e) {
      toast(e instanceof Error ? e.message : "Failed to load rules", "error");
    } finally {
      setRulesLoading(false);
    }
  }, [scope, groupId, groupRulesDenied, toast]);

  useEffect(() => {
    void loadRules();
  }, [loadRules]);

  useEffect(() => {
    if (!hasGroups && scope !== "personal") {
      setScope("personal");
      setGroupId("");
      setShowForm(false);
    }
  }, [hasGroups, scope]);

  useEffect(() => {
    if (scope === "group" && !groupId && groups.length > 0) {
      const manageable = groups.find((g) => canManageGroupRules(g.my_role));
      setGroupId(manageable?.id ?? groups[0].id);
    }
  }, [scope, groupId, groups]);

  function closeForm() {
    setShowForm(false);
    setEditingId(null);
    setDuplicating(false);
  }

  function openCreate() {
    setEditingId(null);
    setDuplicating(false);
    setForm(emptyEmailRuleForm());
    setShowForm(true);
  }

  function openEdit(rule: EmailRule) {
    setEditingId(rule.id);
    setDuplicating(false);
    setForm(emailRuleToFormState(rule));
    setShowForm(true);
  }

  function openDuplicate(rule: EmailRule) {
    setEditingId(null);
    setDuplicating(true);
    setForm(emailRuleToFormState(rule, { name: duplicateRuleName(rule.name) }));
    setShowForm(true);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    try {
      const gid = scope === "group" ? groupId : undefined;
      const payload = {
        scope,
        group_id: gid,
        name: form.name.trim(),
        prompt: form.prompt.trim(),
        action: form.action,
        forward_to:
          form.action === "forward" || form.action === "sendto"
            ? form.forward_to.trim()
            : null,
        reply_prompt:
          form.action === "reply" && form.reply_prompt.trim()
            ? form.reply_prompt.trim()
            : null,
        sendto_prompt:
          form.action === "sendto" && form.sendto_prompt.trim()
            ? form.sendto_prompt.trim()
            : null,
        stop_on_match: form.stop_on_match,
      };
      if (isSiteAdmin) {
        Object.assign(payload, {
          llm_model: form.llm_model.trim() || null,
          ocr_model: form.ocr_model.trim() || null,
          vision_model: form.vision_model.trim() || null,
          image_classify_model: form.image_classify_model.trim() || null,
          body_context_chars: form.body_context_chars,
        });
      }
      if (editingId) {
        const updatePayload: Parameters<typeof api.updateEmailRule>[1] = {
          name: payload.name,
          prompt: payload.prompt,
          action: payload.action,
          forward_to: payload.forward_to,
          reply_prompt: payload.reply_prompt,
          sendto_prompt: payload.sendto_prompt,
          stop_on_match: payload.stop_on_match,
        };
        if (isSiteAdmin) {
          updatePayload.llm_model = form.llm_model.trim() || null;
          updatePayload.ocr_model = form.ocr_model.trim() || null;
          updatePayload.vision_model = form.vision_model.trim() || null;
          updatePayload.image_classify_model =
            form.image_classify_model.trim() || null;
          updatePayload.body_context_chars = form.body_context_chars;
        }
        await api.updateEmailRule(editingId, updatePayload);
        toast("Rule updated", "success");
      } else {
        await api.createEmailRule(payload);
        toast("Rule created", "success");
      }
      closeForm();
      await loadRules();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Save failed", "error");
    } finally {
      setSaving(false);
    }
  }

  async function toggleEnabled(rule: EmailRule) {
    try {
      await api.updateEmailRule(rule.id, { is_enabled: !rule.is_enabled });
      await loadRules();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Update failed", "error");
    }
  }

  async function handleDelete(rule: EmailRule) {
    const ok = await confirm({
      title: "Delete rule?",
      message: `Permanently delete "${rule.name}"? This cannot be undone.`,
      confirmLabel: "Delete",
      destructive: true,
    });
    if (!ok) return;
    try {
      await api.deleteEmailRule(rule.id);
      toast("Rule deleted", "success");
      await loadRules();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Delete failed", "error");
    }
  }

  async function moveRule(index: number, direction: -1 | 1) {
    const next = index + direction;
    if (next < 0 || next >= rules.length) return;
    const ids = [...rules.map((r) => r.id)];
    [ids[index], ids[next]] = [ids[next], ids[index]];
    try {
      await api.reorderEmailRules(
        scope,
        ids,
        scope === "group" ? groupId : undefined,
      );
      await loadRules();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Reorder failed", "error");
    }
  }

  return (
    <div className="flex-1 overflow-y-auto p-4 md:p-6 max-w-4xl mx-auto space-y-6 w-full">
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2">
          <Zap className="h-6 w-6 shrink-0 text-amber-500" />
          <h1 className="text-xl font-display leading-none text-heading">
            Smart Rules
          </h1>
        </div>
        <button
          type="button"
          onClick={openCreate}
          disabled={
            groupRulesDenied || (hasGroups && scope === "group" && !groupId)
          }
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-primary px-3 py-2 text-sm text-primary-foreground hover:opacity-90 disabled:opacity-50"
        >
          <Plus className="h-4 w-4" />
          Add rule
        </button>
      </div>

      <p className="text-sm text-muted-foreground">
        Describe scenarios in plain language. When mail arrives, rules run in
        order; matching rules can ignore, reply, forward, or send to an address.
      </p>

      {hasGroups && (
        <div className="flex flex-wrap gap-3 items-end">
          <label className="text-sm space-y-1">
            <span className="text-label">Scope</span>
            <select
              className="block rounded-lg border border-border bg-background px-3 py-2 text-sm"
              value={scope}
              onChange={(e) => {
                setScope(e.target.value as RuleScope);
                closeForm();
              }}
            >
              <option value="personal">Personal</option>
              <option value="group">Group</option>
            </select>
          </label>
          {scope === "group" && (
            <label className="text-sm space-y-1 min-w-[12rem]">
              <span className="text-label">Group</span>
              <select
                className="block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm"
                value={groupId}
                onChange={(e) => setGroupId(e.target.value)}
              >
                {groups.map((g) => (
                  <option key={g.id} value={g.id}>
                    {g.name}
                    {!canManageGroupRules(g.my_role) ? " (view only)" : ""}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      )}

      {groupRulesDenied && selectedGroup && (
        <GroupRulePermissionHint
          groupName={selectedGroup.name}
          role={selectedGroup.my_role}
        />
      )}

      <Section title="Rules">
        {groupRulesDenied ? (
          <p className="text-sm text-muted-foreground">
            Select a group where you are an owner or manager to view rules.
          </p>
        ) : rulesLoading ? (
          <p className="text-sm text-muted-foreground">Loading…</p>
        ) : rules.length === 0 ? (
          <p className="text-sm text-muted-foreground">No rules yet.</p>
        ) : (
          <ul className="space-y-2">
            {rules.map((rule, idx) => (
              <li
                key={rule.id}
                className={`overflow-hidden rounded-lg bg-card ${
                  rule.stop_on_match
                    ? "border-2 border-amber-400/75"
                    : "border border-border"
                }`}
              >
                <div className="px-3 py-3 sm:px-4">
                  <div className="flex min-w-0 items-center gap-2">
                    <span
                      className="shrink-0 text-xs font-medium tabular-nums text-muted-foreground"
                      aria-label={`Order ${idx + 1}`}
                    >
                      #{idx + 1}
                    </span>
                    <span
                      className="min-w-0 flex-1 truncate font-medium text-foreground"
                      title={rule.name}
                    >
                      {rule.name}
                    </span>
                    <div className="flex shrink-0 items-center gap-1.5">
                      {!rule.is_enabled && (
                        <span className={`${metaBadgeClass} ${DISABLED_BADGE}`}>
                          Disabled
                        </span>
                      )}
                      <span
                        className={`${metaBadgeClass} ${ACTION_BADGE[rule.action]}`}
                      >
                        {ACTION_LABELS[rule.action]}
                      </span>
                    </div>
                  </div>
                  <p className="mt-1.5 text-sm text-muted-foreground line-clamp-2">
                    {rule.prompt}
                  </p>
                </div>
                <div className="flex items-center justify-between gap-3 border-t border-border/70 bg-secondary/15 px-3 py-2 sm:px-4">
                  <div className="flex min-w-0 items-center gap-2">
                    <label className="flex shrink-0 cursor-pointer items-center gap-1.5 text-xs text-muted-foreground">
                      <input
                        type="checkbox"
                        checked={rule.is_enabled}
                        onChange={() => void toggleEnabled(rule)}
                      />
                      On
                    </label>
                    {rule.stop_on_match && (
                      <span
                        className="truncate text-xs text-amber-700 dark:text-amber-400"
                        title="No further rules run after this one matches"
                      >
                        Stop on match
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-0.5">
                    <button
                      type="button"
                      className={iconBtnClass}
                      disabled={idx === 0}
                      onClick={() => void moveRule(idx, -1)}
                      aria-label="Move up"
                    >
                      <ChevronUp className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      className={iconBtnClass}
                      disabled={idx === rules.length - 1}
                      onClick={() => void moveRule(idx, 1)}
                      aria-label="Move down"
                    >
                      <ChevronDown className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      className={iconBtnClass}
                      onClick={() => openEdit(rule)}
                      aria-label="Edit"
                    >
                      <Pencil className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      className={iconBtnClass}
                      onClick={() => openDuplicate(rule)}
                      aria-label="Duplicate"
                      title="Duplicate"
                    >
                      <Copy className="h-4 w-4" />
                    </button>
                    <button
                      type="button"
                      className={`${iconBtnClass} text-destructive hover:text-destructive`}
                      onClick={() => void handleDelete(rule)}
                      aria-label="Delete"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <EmailRuleFormModal
        open={showForm}
        title={
          editingId ? "Edit rule" : duplicating ? "Duplicate rule" : "New rule"
        }
        form={form}
        saving={saving}
        showAdminAdvancedFields={isSiteAdmin}
        onChange={setForm}
        onSubmit={(e) => void handleSubmit(e)}
        onClose={closeForm}
      />
    </div>
  );
}
