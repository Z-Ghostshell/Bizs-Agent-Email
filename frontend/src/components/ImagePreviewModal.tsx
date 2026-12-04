import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { createPortal } from "react-dom";

export type ImagePreviewModalProps = {
  src: string | null;
  alt?: string;
  onClose: () => void;
};

export default function ImagePreviewModal({
  src,
  alt = "",
  onClose,
}: ImagePreviewModalProps) {
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    setLoadFailed(false);
  }, [src]);

  useEffect(() => {
    if (!src) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [src, onClose]);

  useEffect(() => {
    if (!src) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [src]);

  if (!src) return null;

  return createPortal(
    <div
      className="fixed inset-0 z-[200] flex items-center justify-center p-3 sm:p-5"
      role="dialog"
      aria-modal="true"
      aria-label="Image preview"
    >
      <button
        type="button"
        className="absolute inset-0 bg-black/80 backdrop-blur-[2px]"
        aria-label="Close image preview"
        onClick={onClose}
      />
      <button
        type="button"
        onClick={onClose}
        className="absolute right-3 top-3 z-20 rounded-full border border-white/20 bg-black/45 p-2 text-white hover:bg-black/60 sm:right-5 sm:top-5"
        aria-label="Close"
      >
        <X className="h-5 w-5" />
      </button>
      <div className="relative z-10 flex h-[calc(100dvh-1.5rem)] w-[calc(100vw-1.5rem)] items-center justify-center sm:h-[calc(100dvh-2.5rem)] sm:w-[calc(100vw-2.5rem)]">
        {loadFailed ? (
          <p className="rounded-lg border border-destructive-border bg-destructive-bg px-4 py-3 text-sm text-destructive-fg">
            Failed to load image preview
          </p>
        ) : (
          <img
            src={src}
            alt={alt}
            className="max-h-full max-w-full object-contain shadow-2xl"
            draggable={false}
            referrerPolicy="no-referrer"
            onError={() => setLoadFailed(true)}
          />
        )}
      </div>
    </div>,
    document.body,
  );
}
