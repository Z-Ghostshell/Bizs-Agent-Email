import type { ThemeId } from "../theme/constants";
import {
  buildMailImagePreviewBridge,
  createMailSandboxNonce,
} from "./sandboxedMailImagePreview";

/**
 * Scrollbar + preview canvas tokens aligned with `index.css` per `data-theme`
 * (blob iframe documents cannot inherit parent CSS variables).
 */
const SANDBOX_MAIL_THEME: Record<
  ThemeId,
  {
    colorScheme: "light" | "dark";
    scrollbarTrack: string;
    scrollbarThumb: string;
    scrollbarThumbHover: string;
    bodyBg: string;
    outboundBodyBg: string;
    bodyFg: string;
    inlinePendingBg: string;
    inlinePendingFg: string;
    inlinePendingBorder: string;
    inlineFailedBg: string;
    inlineFailedFg: string;
    inlineFailedBorder: string;
  }
> = {
  light: {
    colorScheme: "light",
    scrollbarTrack: "#f3f4f6",
    scrollbarThumb: "#d1d5db",
    scrollbarThumbHover: "#9ca3af",
    bodyBg: "#ffffff",
    outboundBodyBg: "#f8fbff",
    bodyFg: "#111827",
    inlinePendingBg: "rgba(37, 99, 235, 0.06)",
    inlinePendingFg: "rgba(107, 114, 128, 0.72)",
    inlinePendingBorder: "rgba(37, 99, 235, 0.16)",
    inlineFailedBg: "rgba(254, 242, 242, 0.95)",
    inlineFailedFg: "rgba(185, 28, 28, 0.82)",
    inlineFailedBorder: "rgba(248, 113, 113, 0.55)",
  },
  dark: {
    colorScheme: "dark",
    scrollbarTrack: "#0f172a",
    scrollbarThumb: "#334155",
    scrollbarThumbHover: "#475569",
    bodyBg: "#0f172a",
    outboundBodyBg: "rgba(120, 53, 15, 0.18)",
    bodyFg: "#f1f5f9",
    inlinePendingBg: "rgba(148, 163, 184, 0.12)",
    inlinePendingFg: "rgba(148, 163, 184, 0.72)",
    inlinePendingBorder: "rgba(148, 163, 184, 0.28)",
    inlineFailedBg: "rgba(127, 29, 29, 0.35)",
    inlineFailedFg: "rgba(254, 202, 202, 0.9)",
    inlineFailedBorder: "rgba(239, 68, 68, 0.45)",
  },
  sepia: {
    colorScheme: "light",
    scrollbarTrack: "#ebe4d4",
    scrollbarThumb: "#c9b896",
    scrollbarThumbHover: "#a69078",
    bodyBg: "#fffcf5",
    outboundBodyBg: "rgba(255, 228, 194, 0.28)",
    bodyFg: "#3d2914",
    inlinePendingBg: "rgba(194, 65, 12, 0.08)",
    inlinePendingFg: "rgba(140, 115, 89, 0.78)",
    inlinePendingBorder: "rgba(194, 65, 12, 0.2)",
    inlineFailedBg: "rgba(254, 226, 226, 0.92)",
    inlineFailedFg: "rgba(153, 27, 27, 0.82)",
    inlineFailedBorder: "rgba(220, 38, 38, 0.4)",
  },
};

/** Wrap untrusted HTML in a CSP-hardened document for a sandboxed mail iframe. */
export function buildSandboxedHtmlDocument(
  bodyHtml: string,
  theme: ThemeId = "light",
  options?: { outboundBody?: boolean },
): string {
  const t = SANDBOX_MAIL_THEME[theme];
  const canvasBg = options?.outboundBody ? t.outboundBodyBg : t.bodyBg;
  const scriptNonce = createMailSandboxNonce();
  const csp = [
    "default-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
    "object-src 'none'",
    `script-src 'nonce-${scriptNonce}'`,
    "style-src 'unsafe-inline'",
    "img-src https: data: blob: cid:",
    "font-src https: data:",
  ].join("; ");

  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<base target="_blank" rel="noopener noreferrer">
<style>
html {
  color-scheme: ${t.colorScheme};
  width: 100%;
  box-sizing: border-box;
  overflow: hidden;
}
* {
  scrollbar-width: thin;
  scrollbar-color: ${t.scrollbarThumb} ${t.scrollbarTrack};
}
*::-webkit-scrollbar {
  width: 9px;
  height: 9px;
}
*::-webkit-scrollbar-track {
  background: ${t.scrollbarTrack};
  border-radius: 9999px;
}
*::-webkit-scrollbar-thumb {
  background: ${t.scrollbarThumb};
  border-radius: 9999px;
  border: 2px solid ${t.scrollbarTrack};
}
*::-webkit-scrollbar-thumb:hover {
  background: ${t.scrollbarThumbHover};
}
*::-webkit-scrollbar-corner {
  background: ${t.scrollbarTrack};
}
body {
  margin: 0;
  padding: 12px 14px;
  width: 100%;
  box-sizing: border-box;
  background: ${canvasBg};
  color: ${t.bodyFg};
  font: 14px/1.45 system-ui, -apple-system, sans-serif;
  overflow-wrap: anywhere;
  word-break: break-word;
  overflow-x: hidden;
  overflow-y: hidden;
}
body > center {
  display: block;
  width: 100%;
  max-width: 100%;
}
body > div,
body > table {
  width: 100%;
  max-width: 100%;
}
img { max-width: 100%; height: auto; display: block; }
img:not([data-hysp-inline-pending]) { cursor: zoom-in; }
.hysp-inline-pending-wrap,
.hysp-inline-failed-wrap {
  display: inline-block;
  position: relative;
  max-width: 100%;
  min-width: 6.5rem;
  min-height: 4.5rem;
  vertical-align: middle;
}
.hysp-inline-pending-wrap img[data-hysp-inline-pending] {
  display: block;
  width: 100%;
  min-height: 4.5rem;
  max-width: 100%;
  height: auto;
  opacity: 0;
}
.hysp-inline-failed-wrap img {
  display: none;
}
.hysp-inline-pending-wrap::after {
  content: "Loading image…";
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 10px;
  box-sizing: border-box;
  background: ${t.inlinePendingBg};
  border: 1px dashed ${t.inlinePendingBorder};
  color: ${t.inlinePendingFg};
  font: 12px/1.35 system-ui, -apple-system, sans-serif;
  text-align: center;
  pointer-events: none;
}
.hysp-inline-failed-wrap::after {
  content: "Failed to load image";
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 10px;
  box-sizing: border-box;
  background: ${t.inlineFailedBg};
  border: 1px dashed ${t.inlineFailedBorder};
  color: ${t.inlineFailedFg};
  font: 12px/1.35 system-ui, -apple-system, sans-serif;
  text-align: center;
  pointer-events: none;
}
table {
  max-width: 100%;
}
/* Pixel-width newsletter shells (e.g. width="600") stretch to the preview pane. */
table[width]:not([width*="%"]) {
  width: 100% !important;
  max-width: 100%;
}
</style>
${buildMailImagePreviewBridge(scriptNonce)}
</head>
<body>${bodyHtml}</body>
</html>`;
}
