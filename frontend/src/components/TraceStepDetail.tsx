import type { TraceDisplayBlock } from "../types";

type Props = {
  blocks: TraceDisplayBlock[];
};

export default function TraceStepDetail({ blocks }: Props) {
  if (!blocks.length) return null;

  return (
    <div className="trace-detail">
      {blocks.map((block, i) => {
        const key = `${block.kind}-${i}`;
        if (block.kind === "heading" && block.text) {
          return (
            <p key={key} className="trace-detail__title">
              {block.text}
            </p>
          );
        }
        if (block.kind === "kv" && block.rows?.length) {
          return (
            <dl key={key} className="trace-detail__kv">
              {block.rows.map((row) => (
                <div key={row.label} className="trace-detail__kv-row">
                  <dt>{row.label}</dt>
                  <dd>{row.value}</dd>
                </div>
              ))}
            </dl>
          );
        }
        if (block.kind === "list" && block.items?.length) {
          return (
            <div key={key} className="trace-detail__list-wrap">
              {block.title ? (
                <p className="trace-detail__list-title">{block.title}</p>
              ) : null}
              <ul className="trace-detail__list">
                {block.items.map((item, j) => (
                  <li key={j}>{item}</li>
                ))}
              </ul>
            </div>
          );
        }
        if (block.kind === "preview" && block.text) {
          return (
            <div key={key} className="trace-detail__preview-wrap">
              {block.title ? (
                <p className="trace-detail__preview-title">{block.title}</p>
              ) : null}
              <pre className="trace-detail__preview">{block.text}</pre>
            </div>
          );
        }
        return null;
      })}
    </div>
  );
}
