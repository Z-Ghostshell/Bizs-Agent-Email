import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { ExternalLink, Loader2, X } from "lucide-react";
import * as api from "../services/api";
import type {
  RuleLogEntry,
  RuleMatchReplayResult,
  RuleMatchTrace,
} from "../types";
import RuleMatchTraceTable from "./RuleMatchTraceTable";

type DetailTab = "logged" | "replay";

type Props = {
  open: boolean;
  log: RuleLogEntry | null;
  mailboxLabel: string;
  threadHref: string | null;
  showReplay?: boolean;
  onClose: () => void;
};

const tabBtnClass = (active: boolean) =>
  `rounded-t-md px-3 py-1.5 text-xs font-medium border-b-2 -mb-px ${
    active
      ? "border-primary text-foreground"
      : "border-transparent text-muted-foreground hover:text-foreground"
  }`;

function MatchTraceSection({ trace }: { trace: RuleMatchTrace }) {
  return (
    <div>
      <p className="text-[10px] text-muted-foreground mb-1">
        Matching: {trace.llm_rounds ?? 0} rounds, {trace.tool_reads ?? 0} reads
        {trace.llm_model ? ` · ${trace.llm_model}` : ""}
        {trace.ocr_model ? ` · OCR ${trace.ocr_model}` : ""}
        {trace.vision_model ? ` · Vision ${trace.vision_model}` : ""}
        {trace.image_classify_model
          ? ` · Classify ${trace.image_classify_model}`
          : ""}
        {trace.limits?.hit ? ` · limit: ${trace.limits.hit}` : ""}
      </p>
      <p className="text-[10px] text-muted-foreground mb-2">
        Click a step to expand structured fields.
      </p>
      <RuleMatchTraceTable steps={trace.steps ?? []} defaultExpanded />
    </div>
  );
}

function LoggedContent({
  log,
  mailboxLabel,
  timeLabel,
}: {
  log: RuleLogEntry;
  mailboxLabel: string;
  timeLabel: string;
}) {
  const trace = log.match_trace;

  return (
    <>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
        <dt className="text-label">Time</dt>
        <dd>{timeLabel}</dd>
        <dt className="text-label">Mailbox</dt>
        <dd>{mailboxLabel}</dd>
        <dt className="text-label">Rule</dt>
        <dd>{log.rule_name}</dd>
        <dt className="text-label">Matched</dt>
        <dd>{log.matched ? "Yes" : "No"}</dd>
        <dt className="text-label">Action</dt>
        <dd>{log.action_executed ?? "—"}</dd>
        <dt className="text-label">Success</dt>
        <dd>
          {log.action_success == null ? "—" : log.action_success ? "Yes" : "No"}
        </dd>
        {log.elapsed_ms != null ? (
          <>
            <dt className="text-label">Elapsed</dt>
            <dd>{log.elapsed_ms} ms</dd>
          </>
        ) : null}
        <dt className="text-label">Detail</dt>
        <dd className="whitespace-pre-wrap break-words">
          {log.action_detail?.trim() || "—"}
        </dd>
      </dl>
      {trace ? <MatchTraceSection trace={trace} /> : null}
    </>
  );
}

function ReplayContent({
  log,
  loading,
  error,
  result,
  showRaw,
  onToggleRaw,
}: {
  log: RuleLogEntry;
  loading: boolean;
  error: string | null;
  result: RuleMatchReplayResult | null;
  showRaw: boolean;
  onToggleRaw: () => void;
}) {
  if (loading) {
    return (
      <div className="flex items-center gap-2 text-muted-foreground py-8 justify-center">
        <Loader2 className="h-5 w-5 animate-spin shrink-0" />
        <span>Matching… may take up to a few minutes</span>
      </div>
    );
  }

  if (error) {
    return <p className="text-destructive">{error}</p>;
  }

  if (!result) {
    return (
      <p className="text-sm text-muted-foreground py-4">
        Dry-run replay — no action taken, not saved to log.
      </p>
    );
  }

  const trace = result.match_trace;

  return (
    <>
      <p className="text-xs text-muted-foreground">
        Dry-run — not saved to log. Rule:{" "}
        <span className="text-foreground">{log.rule_name}</span>
        {result.rule_name !== log.rule_name ? (
          <span> (current: {result.rule_name})</span>
        ) : null}
      </p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
        <dt className="text-label">Matched</dt>
        <dd>{result.matched ? "Yes" : "No"}</dd>
        {result.elapsed_ms != null ? (
          <>
            <dt className="text-label">Elapsed</dt>
            <dd>{result.elapsed_ms} ms</dd>
          </>
        ) : null}
        <dt className="text-label">Reasoning</dt>
        <dd className="whitespace-pre-wrap">{result.reasoning || "—"}</dd>
      </dl>

      {result.matched && result.reply_text ? (
        <div>
          <p className="text-label text-xs mb-1">
            Reply text (would have been used)
          </p>
          <pre className="rounded-lg border border-border bg-input/40 p-3 text-xs whitespace-pre-wrap">
            {result.reply_text}
          </pre>
        </div>
      ) : null}

      {result.matched && result.sendto_text ? (
        <div>
          <p className="text-label text-xs mb-1">
            Send-to body (would have been used)
          </p>
          <pre className="rounded-lg border border-border bg-input/40 p-3 text-xs whitespace-pre-wrap">
            {result.sendto_text}
          </pre>
          {result.sendto_subject ? (
            <p className="text-xs text-muted-foreground mt-1">
              Subject: {result.sendto_subject}
            </p>
          ) : null}
        </div>
      ) : null}

      {trace ? <MatchTraceSection trace={trace} /> : null}

      {result.llm_raw_response ? (
        <div>
          <button
            type="button"
            className="text-xs text-primary hover:underline"
            onClick={onToggleRaw}
          >
            {showRaw ? "Hide" : "Show"} raw LLM response
          </button>
          {showRaw ? (
            <pre className="mt-2 max-h-48 overflow-auto rounded-lg border border-border bg-input/40 p-3 text-[10px] whitespace-pre-wrap">
              {result.llm_raw_response}
            </pre>
          ) : null}
        </div>
      ) : null}
    </>
  );
}

export default function RuleExecutionLogDetailModal({
  open,
  log,
  mailboxLabel,
  threadHref,
  showReplay = false,
  onClose,
}: Props) {
  const [activeTab, setActiveTab] = useState<DetailTab>("logged");
  const [replayStarted, setReplayStarted] = useState(false);
  const [replayLoading, setReplayLoading] = useState(false);
  const [replayError, setReplayError] = useState<string | null>(null);
  const [replayResult, setReplayResult] =
    useState<RuleMatchReplayResult | null>(null);
  const [showRaw, setShowRaw] = useState(false);
  const logId = log?.id;

  useEffect(() => {
    setActiveTab("logged");
    setReplayStarted(false);
    setReplayLoading(false);
    setReplayError(null);
    setReplayResult(null);
    setShowRaw(false);
  }, [logId]);

  if (!open || !log) return null;

  const titleId = "rule-execution-log-detail-title";
  const timeLabel = new Date(log.created_at).toLocaleString();
  const replayDisabled = !showReplay || log.rule_id == null;
  const showTabs = replayStarted;

  async function runReplay() {
    if (replayDisabled || replayLoading) return;
    setReplayStarted(true);
    setActiveTab("replay");
    setReplayLoading(true);
    setReplayError(null);
    setReplayResult(null);
    setShowRaw(false);
    try {
      const replay = await api.replayRuleMatch(log!.id);
      setReplayResult(replay);
    } catch (e) {
      setReplayError(e instanceof Error ? e.message : "Replay failed");
    } finally {
      setReplayLoading(false);
    }
  }

  return createPortal(
    <div
      className="fixed inset-0 z-[100] flex items-center justify-center bg-overlay p-3 backdrop-blur-sm sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
    >
      <div className="flex max-h-[min(88dvh,820px)] w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-border bg-card shadow-2xl">
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-border px-4 py-3">
          <div className="min-w-0">
            <h2 id={titleId} className="text-lg font-semibold text-foreground">
              Execution details
            </h2>
            <p className="text-xs text-muted-foreground mt-0.5 truncate">
              {log.rule_name} · {timeLabel}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={replayLoading}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-menu-hover hover:text-foreground disabled:opacity-50"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        </header>

        {showTabs ? (
          <div
            className="flex shrink-0 gap-1 border-b border-border px-4 pt-2"
            role="tablist"
          >
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "logged"}
              className={tabBtnClass(activeTab === "logged")}
              onClick={() => setActiveTab("logged")}
            >
              Logged
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "replay"}
              className={tabBtnClass(activeTab === "replay")}
              onClick={() => setActiveTab("replay")}
            >
              Replay
              {replayLoading ? "…" : null}
            </button>
          </div>
        ) : null}

        <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-4 text-sm">
          {activeTab === "logged" || !showTabs ? (
            <LoggedContent
              log={log}
              mailboxLabel={mailboxLabel}
              timeLabel={timeLabel}
            />
          ) : (
            <ReplayContent
              log={log}
              loading={replayLoading}
              error={replayError}
              result={replayResult}
              showRaw={showRaw}
              onToggleRaw={() => setShowRaw((v) => !v)}
            />
          )}
        </div>

        <footer className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t border-border px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
          <div className="flex flex-wrap items-center gap-3 min-w-0">
            {threadHref ? (
              <Link
                to={threadHref}
                className="inline-flex items-center gap-1.5 text-sm font-medium text-primary hover:underline"
                onClick={onClose}
              >
                <ExternalLink className="h-4 w-4 shrink-0" />
                Open email thread
              </Link>
            ) : (
              <span className="text-sm text-muted-foreground">
                Email thread unavailable
              </span>
            )}
            {showReplay ? (
              <button
                type="button"
                className="rounded-lg border border-border px-3 py-1.5 text-sm font-medium hover:bg-secondary/40 disabled:cursor-not-allowed disabled:opacity-50"
                disabled={replayDisabled || replayLoading}
                title={
                  log.rule_id == null
                    ? "Rule deleted"
                    : "Dry-run replay match (not saved)"
                }
                onClick={() => void runReplay()}
              >
                {replayLoading
                  ? "Replaying…"
                  : replayResult
                    ? "Replay again"
                    : "Replay match"}
              </button>
            ) : null}
          </div>
          <button
            type="button"
            className="rounded-lg px-4 py-2 text-sm text-muted-foreground hover:bg-menu-hover hover:text-foreground"
            onClick={onClose}
            disabled={replayLoading}
          >
            Close
          </button>
        </footer>
      </div>
    </div>,
    document.body,
  );
}
