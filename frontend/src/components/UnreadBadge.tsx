type Props = {
  count: number;
  className?: string;
};

/** Compact red numeric badge. Hidden when count is 0. Caps at 99+. */
export default function UnreadBadge({ count, className = "" }: Props) {
  if (count <= 0) return null;
  const label = count > 99 ? "99+" : String(count);
  return (
    <span
      className={`inline-flex h-[1.15rem] min-w-[1.15rem] shrink-0 items-center justify-center rounded-full bg-destructive-solid px-1 text-[10px] font-semibold leading-none text-destructive-solid-fg tabular-nums ${className}`}
      aria-label={`${count} unread`}
    >
      {label}
    </span>
  );
}
