import { useState } from "react";
import { ChevronDown } from "lucide-react";
import { formatMailAddress } from "../utils/fromAddressHeader";
import type { OutboundSource } from "../types";

type Props = {
  direction: string;
  fromAddress: string;
  toAddress: string;
  occurredAt: string;
  outboundSource?: OutboundSource | null;
  outboundSourceLabel?: string | null;
};

function OutboundSourcePill({
  source,
  label,
}: {
  source: OutboundSource;
  label?: string | null;
}) {
  const text = source === "smart_rule" ? "Rule" : "Agent";
  return (
    <span
      className="rounded-full bg-secondary px-1.5 py-0.5 text-[10px] text-muted-foreground"
      title={label ?? undefined}
    >
      {text}
    </span>
  );
}

/** Compact 2-line mail header; expands to show the other party on a third line. */
export default function MessageMetaHeader({
  direction,
  fromAddress,
  toAddress,
  occurredAt,
  outboundSource,
  outboundSourceLabel,
}: Props) {
  const [expanded, setExpanded] = useState(false);
  const isOutbound = direction === "outbound";
  const typeLabel = isOutbound ? "Sent" : "Received";
  const primaryLabel = isOutbound ? "to" : "from";
  const primaryAddress = isOutbound ? toAddress : fromAddress;
  const secondaryLabel = isOutbound ? "from" : "to";
  const secondaryAddress = isOutbound ? fromAddress : toAddress;

  return (
    <button
      type="button"
      onClick={() => setExpanded((v) => !v)}
      className="w-full rounded-md text-left text-xs text-muted-foreground transition-colors hover:bg-secondary/40 -mx-1 px-1 py-0.5"
      aria-expanded={expanded}
    >
      <div className="flex items-center justify-between gap-3">
        <time className="tabular-nums" dateTime={occurredAt}>
          {new Date(occurredAt).toLocaleString()}
        </time>
        <span className="flex shrink-0 items-center gap-1.5 font-semibold text-label">
          {typeLabel}
          {isOutbound && outboundSource ? (
            <OutboundSourcePill
              source={outboundSource}
              label={outboundSourceLabel}
            />
          ) : null}
          <ChevronDown
            className={`h-3.5 w-3.5 transition-transform ${expanded ? "rotate-180" : ""}`}
            aria-hidden
          />
        </span>
      </div>
      <p className="mt-1 min-w-0 truncate">
        <span className="text-label">{primaryLabel}</span>{" "}
        {formatMailAddress(primaryAddress)}
      </p>
      {expanded && (
        <p className="mt-1 min-w-0 break-words">
          <span className="text-label">{secondaryLabel}</span>{" "}
          {formatMailAddress(secondaryAddress)}
        </p>
      )}
    </button>
  );
}
