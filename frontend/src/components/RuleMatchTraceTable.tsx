import { Fragment, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import type { TraceStepDisplay } from "../types";
import TraceStepDetail from "./TraceStepDetail";

function stepKey(step: TraceStepDisplay, index: number): string {
  return String(step.seq ?? `${step.round}-${step.type}-${index}`);
}

export default function RuleMatchTraceTable({
  steps,
  defaultExpanded = false,
}: {
  steps: TraceStepDisplay[];
  defaultExpanded?: boolean;
}) {
  const [expanded, setExpanded] = useState<Set<string>>(() =>
    defaultExpanded ? new Set(steps.map((s, i) => stepKey(s, i))) : new Set(),
  );

  if (steps.length === 0) return null;

  function toggle(key: string) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  return (
    <div className="mt-2 space-y-1">
      {steps.map((step, index) => {
        const key = stepKey(step, index);
        const isOpen = expanded.has(key);
        const hasDetail = (step.blocks?.length ?? 0) > 0;

        return (
          <Fragment key={key}>
            <button
              type="button"
              className="w-full flex items-start gap-2 rounded border border-border/60 bg-secondary/10 px-2 py-1.5 text-left text-[10px] hover:bg-secondary/25"
              onClick={() => hasDetail && toggle(key)}
              disabled={!hasDetail}
            >
              <span className="mt-0.5 shrink-0 text-muted-foreground">
                {hasDetail ? (
                  isOpen ? (
                    <ChevronDown className="h-3 w-3" />
                  ) : (
                    <ChevronRight className="h-3 w-3" />
                  )
                ) : (
                  <span className="inline-block w-3" />
                )}
              </span>
              <span className="shrink-0 font-mono text-muted-foreground">
                #{step.seq ?? index + 1}
              </span>
              <span className="shrink-0 rounded bg-secondary/50 px-1 py-0.5 font-mono">
                r{step.round ?? "?"}
              </span>
              <span className="shrink-0 rounded bg-primary/10 px-1 py-0.5 font-mono text-primary">
                {step.type ?? "?"}
              </span>
              <span className="min-w-0 flex-1 text-foreground break-words">
                {step.summary}
              </span>
              {step.elapsed_ms != null ? (
                <span className="shrink-0 text-muted-foreground">
                  {step.elapsed_ms} ms
                </span>
              ) : null}
            </button>
            {isOpen && hasDetail ? (
              <div className="ml-5 mr-1 mb-1 max-h-64 overflow-auto rounded border border-border/40 bg-input/30 p-2 text-[10px]">
                <TraceStepDetail blocks={step.blocks} />
              </div>
            ) : null}
          </Fragment>
        );
      })}
    </div>
  );
}
