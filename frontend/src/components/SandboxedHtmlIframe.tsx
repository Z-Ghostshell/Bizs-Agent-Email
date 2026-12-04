import { useCallback, useEffect, useRef, useState } from "react";
import ImagePreviewModal from "./ImagePreviewModal";
import { useLazyInlineMailImages } from "../hooks/useLazyInlineMailImages";
import { useMailHtmlImagePreview } from "../hooks/useMailHtmlImagePreview";
import { useTheme } from "../theme/themeContext";
import type { ResolveInlineMailImagesContext } from "../utils/resolveInlineMailImages";
import { buildSandboxedHtmlDocument } from "../utils/sandboxedMailHtml";

export type MailHtmlSizing = "content" | "fill";

type Props = {
  htmlBody: string;
  /** Short label for accessibility */
  title: string;
  className?: string;
  /** content: iframe height matches HTML; fill: stretch to parent flex area */
  sizing?: MailHtmlSizing;
  /** Lighter outbound canvas inside the sandbox document */
  outboundBody?: boolean;
  /** When set, cid inline images load lazily via a global serial queue. */
  inlineImageContext?: ResolveInlineMailImagesContext;
};

function measureDocumentHeight(doc: Document): number {
  const body = doc.body;
  const html = doc.documentElement;
  return Math.max(
    body?.scrollHeight ?? 0,
    body?.offsetHeight ?? 0,
    html?.scrollHeight ?? 0,
    html?.offsetHeight ?? 0,
  );
}

/**
 * Renders untrusted mail HTML in an isolated blob iframe (sandbox + CSP via buildSandboxedHtmlDocument).
 */
export default function SandboxedHtmlIframe({
  htmlBody,
  title,
  className,
  sizing = "content",
  outboundBody = false,
  inlineImageContext,
}: Props) {
  const { theme } = useTheme();
  const [src, setSrc] = useState<string | null>(null);
  const [contentHeight, setContentHeight] = useState<number | null>(null);
  const iframeRef = useRef<HTMLIFrameElement>(null);

  const syncContentHeight = useCallback(() => {
    if (sizing !== "content") return;
    const iframe = iframeRef.current;
    const doc = iframe?.contentDocument;
    if (!doc) return;
    const h = measureDocumentHeight(doc);
    if (h > 0) setContentHeight(h);
  }, [sizing]);

  useEffect(() => {
    if (!htmlBody.trim()) {
      setSrc((prev) => {
        if (prev) URL.revokeObjectURL(prev);
        return null;
      });
      return;
    }
    const doc = buildSandboxedHtmlDocument(htmlBody, theme, { outboundBody });
    const blob = new Blob([doc], { type: "text/html;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    setContentHeight(null);
    setSrc((prev) => {
      if (prev) URL.revokeObjectURL(prev);
      return url;
    });
    return () => {
      URL.revokeObjectURL(url);
    };
  }, [htmlBody, theme, outboundBody]);

  useEffect(() => {
    if (sizing !== "content" || !src) return;
    const iframe = iframeRef.current;
    if (!iframe) return;

    let resizeObserver: ResizeObserver | null = null;
    let raf = 0;

    function scheduleSync() {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => syncContentHeight());
    }

    function attach() {
      scheduleSync();
      const doc = iframe?.contentDocument;
      if (!doc?.body) return;
      resizeObserver?.disconnect();
      resizeObserver = new ResizeObserver(() => scheduleSync());
      resizeObserver.observe(doc.body);
      if (doc.documentElement) {
        resizeObserver.observe(doc.documentElement);
      }
      doc.querySelectorAll("img").forEach((img) => {
        if (!img.complete) {
          img.addEventListener("load", scheduleSync, { once: true });
          img.addEventListener("error", scheduleSync, { once: true });
        }
      });
      // Images may finish decoding after the initial load event.
      scheduleSync();
      window.setTimeout(scheduleSync, 0);
      window.setTimeout(scheduleSync, 100);
    }

    iframe.addEventListener("load", attach);
    if (iframe.contentDocument?.readyState === "complete") {
      attach();
    }

    return () => {
      cancelAnimationFrame(raf);
      iframe.removeEventListener("load", attach);
      resizeObserver?.disconnect();
    };
  }, [src, sizing, syncContentHeight]);

  useLazyInlineMailImages(
    iframeRef,
    inlineImageContext,
    src,
    sizing === "content" ? syncContentHeight : undefined,
  );

  const { preview, closePreview } = useMailHtmlImagePreview(iframeRef);

  if (!src) return null;

  const layoutClass =
    sizing === "fill"
      ? "block h-full min-h-0 w-full flex-1 border-0 overflow-hidden"
      : "block w-full border-0 overflow-hidden";
  const bgClass = className ?? "bg-mail-preview-body";

  return (
    <>
      <iframe
        ref={iframeRef}
        title={title}
        src={src}
        className={`${layoutClass} ${bgClass}`}
        style={
          sizing === "content"
            ? { height: contentHeight ? `${contentHeight}px` : "120px" }
            : undefined
        }
        // allow-same-origin: parent reads contentDocument for height + lazy inline images.
        // allow-scripts: runs only our nonce-gated preview bridge (mail HTML scripts blocked by CSP).
        sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"
        scrolling="no"
        referrerPolicy="no-referrer"
      />
      <ImagePreviewModal
        src={preview?.src ?? null}
        alt={preview?.alt}
        onClose={closePreview}
      />
    </>
  );
}
