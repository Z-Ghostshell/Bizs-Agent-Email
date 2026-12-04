import { FormEvent, useState } from "react";
import { createPortal } from "react-dom";
import { ChevronDown, X } from "lucide-react";
import type { RuleAction } from "../types";
import type { EmailRuleFormState } from "./emailRuleForm";

const inputClass =
  "w-full rounded-lg bg-input border border-input-border px-3 py-2 text-foreground text-sm placeholder:text-placeholder focus:outline-none focus:ring-2 focus:ring-ring";

const MAX_BODY_CONTEXT_CHARS = 1_000_000;

const ACTION_HINTS: Record<RuleAction, string> = {
  nop: "Log the match only; no email is sent.",
  reply: "Reply in the same thread to the sender.",
  forward: "Forward the original subject and body to an external address.",
  sendto: "Send an LLM-composed message to an external address.",
};

type Props = {
  open: boolean;
  title: string;
  form: EmailRuleFormState;
  saving: boolean;
  showAdminAdvancedFields?: boolean;
  onChange: (form: EmailRuleFormState) => void;
  onSubmit: (e: FormEvent) => void;
  onClose: () => void;
};

export default function EmailRuleFormModal({
  open,
  title,
  form,
  saving,
  showAdminAdvancedFields = false,
  onChange,
  onSubmit,
  onClose,
}: Props) {
  const [advancedOpen, setAdvancedOpen] = useState(false);

  if (!open) return null;

  const titleId = "email-rule-form-title";

  return createPortal(
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center bg-overlay p-3 backdrop-blur-sm sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
    >
      <div className="flex max-h-[min(88dvh,820px)] w-full max-w-lg flex-col overflow-hidden rounded-xl border border-border bg-card shadow-2xl">
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-border px-4 py-3">
          <h2 id={titleId} className="text-lg font-semibold text-foreground">
            {title}
          </h2>
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-menu-hover hover:text-foreground disabled:opacity-50"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        </header>

        <form
          onSubmit={onSubmit}
          className="flex min-h-0 flex-1 flex-col overflow-hidden"
        >
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4">
            <div>
              <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                Name
              </label>
              <input
                required
                autoFocus
                className={inputClass}
                value={form.name}
                onChange={(e) => onChange({ ...form, name: e.target.value })}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                Prompt
              </label>
              <textarea
                required
                rows={4}
                placeholder="e.g. Emails from vendors asking for invoice payment…"
                className={`${inputClass} resize-y min-h-[5.5rem]`}
                value={form.prompt}
                onChange={(e) => onChange({ ...form, prompt: e.target.value })}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                Action
              </label>
              <select
                className={inputClass}
                value={form.action}
                onChange={(e) =>
                  onChange({
                    ...form,
                    action: e.target.value as RuleAction,
                  })
                }
              >
                <option value="nop">Ignore</option>
                <option value="reply">Reply</option>
                <option value="forward">Forward</option>
                <option value="sendto">Send to</option>
              </select>
              <p className="mt-1.5 text-xs text-muted-foreground">
                {ACTION_HINTS[form.action]}
              </p>
            </div>
            {(form.action === "forward" || form.action === "sendto") && (
              <div>
                <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                  Send to
                </label>
                <input
                  type="email"
                  required
                  className={inputClass}
                  value={form.forward_to}
                  onChange={(e) =>
                    onChange({ ...form, forward_to: e.target.value })
                  }
                />
              </div>
            )}
            {form.action === "reply" && (
              <div>
                <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                  Reply guidance{" "}
                  <span className="normal-case text-label">(optional)</span>
                </label>
                <textarea
                  rows={2}
                  className={`${inputClass} resize-y`}
                  value={form.reply_prompt}
                  onChange={(e) =>
                    onChange({ ...form, reply_prompt: e.target.value })
                  }
                />
              </div>
            )}
            {form.action === "sendto" && (
              <div>
                <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                  Sendto guidance{" "}
                  <span className="normal-case text-label">(optional)</span>
                </label>
                <textarea
                  rows={2}
                  placeholder="e.g. One line: Receive, plus original subject and sender…"
                  className={`${inputClass} resize-y`}
                  value={form.sendto_prompt}
                  onChange={(e) =>
                    onChange({ ...form, sendto_prompt: e.target.value })
                  }
                />
              </div>
            )}
            {showAdminAdvancedFields && (
              <div className="border-t border-border/60 pt-3">
                <button
                  type="button"
                  onClick={() => setAdvancedOpen((open) => !open)}
                  aria-expanded={advancedOpen}
                  className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground"
                >
                  <ChevronDown
                    className={`h-3.5 w-3.5 shrink-0 transition-transform ${advancedOpen ? "" : "-rotate-90"}`}
                    aria-hidden
                  />
                  Advanced configuration
                </button>
                {advancedOpen && (
                  <div className="mt-3 space-y-4">
                    <div>
                      <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                        LLM model{" "}
                        <span className="normal-case text-label">
                          (optional)
                        </span>
                      </label>
                      <input
                        placeholder="Default: gpt-5.6-terra"
                        className={inputClass}
                        value={form.llm_model}
                        onChange={(e) =>
                          onChange({ ...form, llm_model: e.target.value })
                        }
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                        OCR model{" "}
                        <span className="normal-case text-label">
                          (optional)
                        </span>
                      </label>
                      <input
                        placeholder="Default: mistral-ocr-4-0"
                        className={inputClass}
                        value={form.ocr_model}
                        onChange={(e) =>
                          onChange({ ...form, ocr_model: e.target.value })
                        }
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                        Vision model{" "}
                        <span className="normal-case text-label">
                          (optional)
                        </span>
                      </label>
                      <input
                        placeholder="Default: gpt-5.6-terra"
                        className={inputClass}
                        value={form.vision_model}
                        onChange={(e) =>
                          onChange({ ...form, vision_model: e.target.value })
                        }
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                        Image classify model{" "}
                        <span className="normal-case text-label">
                          (optional)
                        </span>
                      </label>
                      <input
                        placeholder="Default: gpt-5.6-luna"
                        className={inputClass}
                        value={form.image_classify_model}
                        onChange={(e) =>
                          onChange({
                            ...form,
                            image_classify_model: e.target.value,
                          })
                        }
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs uppercase tracking-wide text-label">
                        Body context limit (chars)
                      </label>
                      <input
                        type="number"
                        min={0}
                        max={MAX_BODY_CONTEXT_CHARS}
                        step={1000}
                        required
                        className={inputClass}
                        value={form.body_context_chars}
                        onChange={(e) =>
                          onChange({
                            ...form,
                            body_context_chars: Number(e.target.value),
                          })
                        }
                      />
                      <p className="mt-1.5 text-xs text-muted-foreground">
                        Max characters of email body sent to the LLM. From, To,
                        subject, date, and rule text are always included.
                        Default: 200,000.
                      </p>
                    </div>
                  </div>
                )}
              </div>
            )}
            <label className="flex items-start gap-2.5 text-sm text-foreground">
              <input
                type="checkbox"
                className="mt-0.5"
                checked={form.stop_on_match}
                onChange={(e) =>
                  onChange({ ...form, stop_on_match: e.target.checked })
                }
              />
              <span>Stop processing more rules after this one matches</span>
            </label>
          </div>

          <footer className="flex shrink-0 items-center justify-end gap-2 border-t border-border px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
            <button
              type="button"
              className="rounded-lg px-4 py-2 text-sm text-muted-foreground hover:bg-menu-hover hover:text-foreground"
              onClick={onClose}
              disabled={saving}
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded-lg bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground hover:opacity-90 disabled:opacity-50"
            >
              {saving ? "Saving…" : "Save"}
            </button>
          </footer>
        </form>
      </div>
    </div>,
    document.body,
  );
}
