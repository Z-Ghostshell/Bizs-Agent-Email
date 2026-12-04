import { useCallback, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { ConfirmOptions, ToastVariant, UiContextValue } from "./uiContext";
import { UiContext } from "./uiContext";

type ToastItem = { id: string; message: string; variant: ToastVariant };

function ToastStack({
  items,
  onDismiss,
}: {
  items: ToastItem[];
  onDismiss: (id: string) => void;
}) {
  return (
    <div
      className="fixed bottom-4 right-4 z-[100] flex flex-col gap-2 max-w-sm pointer-events-none"
      aria-live="polite"
    >
      {items.map((t) => (
        <div
          key={t.id}
          role="status"
          className={`pointer-events-auto flex items-start gap-3 rounded-lg border px-4 py-3 text-sm shadow-lg ${
            t.variant === "success"
              ? "border-success-border bg-success-bg text-success-fg"
              : t.variant === "error"
                ? "border-red-700/50 bg-red-950 text-red-50"
                : "border-dropdown-border bg-card text-foreground"
          }`}
        >
          <span className="flex-1 min-w-0">{t.message}</span>
          <button
            type="button"
            onClick={() => onDismiss(t.id)}
            className="shrink-0 text-muted-foreground hover:text-foreground"
            aria-label="Dismiss"
          >
            ×
          </button>
        </div>
      ))}
    </div>
  );
}

function ConfirmModal({
  open,
  options,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  options: ConfirmOptions | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  if (!open || !options) return null;

  return createPortal(
    <div
      className="fixed inset-0 z-[200] flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="confirm-dialog-title"
    >
      <button
        type="button"
        className="absolute inset-0 bg-overlay"
        aria-label="Close"
        onClick={onCancel}
      />
      <div className="relative w-full max-w-md rounded-xl border border-border bg-card p-6 shadow-xl">
        <h2
          id="confirm-dialog-title"
          className={
            options.title
              ? "text-lg font-semibold text-foreground mb-2"
              : "sr-only"
          }
        >
          {options.title ?? "Confirm"}
        </h2>
        <p className="text-sm text-muted-foreground whitespace-pre-wrap">
          {options.message}
        </p>
        <div className="mt-6 flex justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-lg border border-border px-4 py-2 text-sm font-medium text-foreground hover:bg-secondary"
          >
            {options.cancelLabel ?? "Cancel"}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            className={`rounded-lg px-4 py-2 text-sm font-semibold ${
              options.destructive
                ? "bg-red-600 text-white hover:bg-red-500"
                : "bg-primary text-primary-foreground hover:opacity-90"
            }`}
          >
            {options.confirmLabel ?? "OK"}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

export function UiProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [confirmOptions, setConfirmOptions] = useState<ConfirmOptions | null>(
    null,
  );
  const confirmResolverRef = useRef<((v: boolean) => void) | null>(null);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const toast = useCallback(
    (message: string, variant: ToastVariant = "info") => {
      const id =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? crypto.randomUUID()
          : `${Date.now()}-${Math.random()}`;
      setToasts((prev) => [...prev, { id, message, variant }]);
      window.setTimeout(() => dismissToast(id), 5000);
    },
    [dismissToast],
  );

  const confirm = useCallback((options: ConfirmOptions) => {
    return new Promise<boolean>((resolve) => {
      confirmResolverRef.current = resolve;
      setConfirmOptions(options);
      setConfirmOpen(true);
    });
  }, []);

  const finishConfirm = useCallback((value: boolean) => {
    confirmResolverRef.current?.(value);
    confirmResolverRef.current = null;
    setConfirmOpen(false);
    setConfirmOptions(null);
  }, []);

  const value = useMemo<UiContextValue>(
    () => ({ toast, confirm }),
    [toast, confirm],
  );

  return (
    <UiContext.Provider value={value}>
      {children}
      <ToastStack items={toasts} onDismiss={dismissToast} />
      <ConfirmModal
        open={confirmOpen}
        options={confirmOptions}
        onConfirm={() => finishConfirm(true)}
        onCancel={() => finishConfirm(false)}
      />
    </UiContext.Provider>
  );
}
