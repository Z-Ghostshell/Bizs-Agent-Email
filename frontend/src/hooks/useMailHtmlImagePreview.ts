import { useCallback, useEffect, useState, type RefObject } from "react";
import {
  isPreviewableImageSrc,
  MAIL_IMAGE_PREVIEW_MESSAGE_TYPE,
} from "../utils/sandboxedMailImagePreview";

export type MailImagePreviewState = {
  src: string;
  alt: string;
} | null;

type PreviewMessage = {
  type?: unknown;
  src?: unknown;
  alt?: unknown;
};

/**
 * Listens for image-preview postMessage events from the trusted mail iframe bridge.
 */
export function useMailHtmlImagePreview(
  iframeRef: RefObject<HTMLIFrameElement | null>,
): {
  preview: MailImagePreviewState;
  closePreview: () => void;
} {
  const [preview, setPreview] = useState<MailImagePreviewState>(null);
  const closePreview = useCallback(() => setPreview(null), []);

  useEffect(() => {
    function onMessage(event: MessageEvent<PreviewMessage>) {
      const frameWindow = iframeRef.current?.contentWindow;
      if (!frameWindow || event.source !== frameWindow) return;
      if (event.data?.type !== MAIL_IMAGE_PREVIEW_MESSAGE_TYPE) return;
      if (typeof event.data.src !== "string") return;
      if (!isPreviewableImageSrc(event.data.src)) return;

      setPreview({
        src: event.data.src,
        alt: typeof event.data.alt === "string" ? event.data.alt : "",
      });
    }

    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [iframeRef]);

  return { preview, closePreview };
}
