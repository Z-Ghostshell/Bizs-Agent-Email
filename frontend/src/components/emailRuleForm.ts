import type { EmailRule, RuleAction } from "../types";

const DEFAULT_BODY_CONTEXT_CHARS = 200_000;

export type EmailRuleFormState = {
  name: string;
  prompt: string;
  action: RuleAction;
  forward_to: string;
  reply_prompt: string;
  sendto_prompt: string;
  llm_model: string;
  ocr_model: string;
  vision_model: string;
  image_classify_model: string;
  body_context_chars: number;
  stop_on_match: boolean;
};

export function emptyEmailRuleForm(): EmailRuleFormState {
  return {
    name: "",
    prompt: "",
    action: "nop",
    forward_to: "",
    reply_prompt: "",
    sendto_prompt: "",
    llm_model: "",
    ocr_model: "",
    vision_model: "",
    image_classify_model: "",
    body_context_chars: DEFAULT_BODY_CONTEXT_CHARS,
    stop_on_match: true,
  };
}

export function emailRuleToFormState(
  rule: EmailRule,
  overrides: Partial<EmailRuleFormState> = {},
): EmailRuleFormState {
  return {
    name: rule.name,
    prompt: rule.prompt,
    action: rule.action,
    forward_to: rule.forward_to ?? "",
    reply_prompt: rule.reply_prompt ?? "",
    sendto_prompt: rule.sendto_prompt ?? "",
    llm_model: rule.llm_model ?? "",
    ocr_model: rule.ocr_model ?? "",
    vision_model: rule.vision_model ?? "",
    image_classify_model: rule.image_classify_model ?? "",
    body_context_chars: rule.body_context_chars,
    stop_on_match: rule.stop_on_match,
    ...overrides,
  };
}

export function duplicateRuleName(name: string): string {
  const trimmed = name.trimEnd();
  const copyMatch = trimmed.match(/^(.*) \(copy\)(?: (\d+))?$/);
  if (!copyMatch) return `${trimmed} (copy)`;
  const base = copyMatch[1].trimEnd();
  const n = copyMatch[2] ? Number(copyMatch[2]) + 1 : 2;
  return `${base} (copy) ${n}`;
}
