import { useEffect } from "react";
import { Download, X } from "lucide-react";
import { createPortal } from "react-dom";
import {
  type DocumentPreviewKind,
  UNSUPPORTED_PREVIEW_MESSAGE,
} from "../utils/attachmentPreview";
import { downloadBlob } from "../utils/downloadBlob";

export type DocumentPreviewState = {
  filename: string;
  kind: DocumentPreviewKind;
  blob: Blob;
  blobUrl: string;
  textContent?: string;
  unsupportedMessage?: string;
};

export type DocumentPreviewModalProps = {
  preview: DocumentPreviewState | null;
  onClose: () => void;
};

export default function DocumentPreviewModal({
  preview,
  onClose,
}: DocumentPreviewModalProps) {
  useEffect(() => {
    if (!preview) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [preview, onClose]);

  useEffect(() => {
    if (!preview) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [preview]);

  if (!preview) return null;

  return createPortal(
    <div
      className="fixed inset-0 z-[200] flex items-center justify-center p-2 sm:p-16 lg:p-20"
      role="dialog"
      aria-modal="true"
      aria-label={`Document preview: ${preview.filename}`}
    >
      <button
        type="button"
        className="absolute inset-0 bg-black/70 backdrop-blur-[2px]"
        aria-label="Close document preview"
        onClick={onClose}
      />
      <div className="relative z-10 flex h-full w-full max-h-full max-w-full flex-col overflow-hidden rounded-lg border border-border bg-card shadow-2xl">
        <div className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-2.5 sm:px-4">
          <p className="min-w-0 flex-1 truncate text-sm font-medium text-foreground">
            {preview.filename}
          </p>
          <button
            type="button"
            onClick={() => downloadBlob(preview.blob, preview.filename)}
            className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-border bg-secondary px-2.5 py-1.5 text-xs font-medium text-foreground hover:bg-secondary/80"
          >
            <Download className="h-3.5 w-3.5" />
            Download
          </button>
          <button
            type="button"
            onClick={onClose}
            className="shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-secondary hover:text-foreground"
            aria-label="Close"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-hidden bg-mail-preview-body">
          {preview.kind === "pdf" ? (
            <iframe
              title={preview.filename}
              src={preview.blobUrl}
              className="block h-full w-full border-0"
            />
          ) : preview.kind === "image" ? (
            <div className="flex h-full items-center justify-center overflow-auto p-2 sm:p-3">
              <img
                src={preview.blobUrl}
                alt={preview.filename}
                className="max-h-full max-w-full object-contain"
                draggable={false}
                referrerPolicy="no-referrer"
              />
            </div>
          ) : preview.kind === "text" ? (
            <pre className="m-0 h-full overflow-auto whitespace-pre-wrap break-words p-2 font-mono text-sm leading-relaxed text-foreground sm:p-3">
              {preview.textContent ?? ""}
            </pre>
          ) : (
            <div className="flex h-full items-center justify-center p-6">
              <p className="text-center text-sm text-muted-foreground">
                {preview.unsupportedMessage ?? UNSUPPORTED_PREVIEW_MESSAGE}
              </p>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
