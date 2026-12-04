import * as api from "../services/api";
import { inlineImageLoadQueue } from "./serialTaskQueue";

const CID_SRC_QUOTED_RE = /(\bsrc\s*=\s*)(["'])(cid:[^"']+)\2/gi;
const CID_SRC_UNQUOTED_RE = /(\bsrc\s*=\s*)(cid:[^\s>]+)/gi;
const IMG_CID_QUOTED_RE =
  /<img\b([^>]*\bsrc\s*=\s*)(["'])(cid:[^"']+)\2([^>]*)>/gi;
const IMG_CID_UNQUOTED_RE = /<img\b([^>]*\bsrc\s*=\s*)(cid:[^\s>]+)([^>]*)>/gi;

const INLINE_IMAGE_PLACEHOLDER_SRC =
  "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";

export { INLINE_IMAGE_PLACEHOLDER_SRC };

export function normalizeContentId(raw: string): string | null {
  let s = raw.trim();
  if (!s) return null;
  if (s.toLowerCase().startsWith("cid:")) s = s.slice(4);
  if (s.startsWith("<") && s.endsWith(">")) s = s.slice(1, -1);
  s = s.trim();
  return s ? s.toLowerCase() : null;
}

/** Normalized Content-IDs referenced in HTML, unique, first-seen order. */
export function extractCidRefs(html: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  const spans: Array<[number, number]> = [];

  const consider = (url: string, span: [number, number]) => {
    if (spans.some(([s, e]) => s < span[1] && e > span[0])) return;
    spans.push(span);
    const norm = normalizeContentId(url);
    if (!norm || seen.has(norm)) return;
    seen.add(norm);
    out.push(norm);
  };

  for (const match of html.matchAll(CID_SRC_QUOTED_RE)) {
    const url = match[3];
    if (url) consider(url, [match.index, match.index + match[0].length]);
  }
  for (const match of html.matchAll(CID_SRC_UNQUOTED_RE)) {
    const url = match[2];
    if (url) consider(url, [match.index, match.index + match[0].length]);
  }
  return out;
}

function replaceCidInHtml(
  html: string,
  cid: string,
  replacement: string,
): string {
  const replaceQuoted = (
    _full: string,
    attr: string,
    quote: string,
    url: string,
  ) => {
    if (normalizeContentId(url) !== cid) return _full;
    return `${attr}${quote}${replacement}${quote}`;
  };
  const replaceUnquoted = (_full: string, attr: string, url: string) => {
    if (normalizeContentId(url) !== cid) return _full;
    return `${attr}"${replacement}"`;
  };
  let out = html.replace(CID_SRC_QUOTED_RE, replaceQuoted);
  out = out.replace(CID_SRC_UNQUOTED_RE, replaceUnquoted);
  return out;
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") resolve(reader.result);
      else reject(new Error("Failed to read image blob"));
    };
    reader.onerror = () =>
      reject(reader.error ?? new Error("Failed to read image blob"));
    reader.readAsDataURL(blob);
  });
}

export type ResolveInlineMailImagesContext = {
  threadId: string;
  messageId: string;
  groupId?: string;
};

/** Prepare HTML for lazy inline loads: placeholder src + data attributes on cid images. */
export function markHtmlForLazyInlineImages(html: string): string {
  const markQuoted = (
    full: string,
    before: string,
    quote: string,
    url: string,
    after: string,
  ) => {
    const norm = normalizeContentId(url);
    if (!norm) return full;
    return `<span class="hysp-inline-pending-wrap"><img${before}${quote}${INLINE_IMAGE_PLACEHOLDER_SRC}${quote} data-hysp-cid="${norm}" data-hysp-inline-pending${after}></span>`;
  };
  const markUnquoted = (
    full: string,
    before: string,
    url: string,
    after: string,
  ) => {
    const norm = normalizeContentId(url);
    if (!norm) return full;
    return `<span class="hysp-inline-pending-wrap"><img${before}"${INLINE_IMAGE_PLACEHOLDER_SRC}" data-hysp-cid="${norm}" data-hysp-inline-pending${after}></span>`;
  };

  let out = html.replace(IMG_CID_QUOTED_RE, markQuoted);
  out = out.replace(IMG_CID_UNQUOTED_RE, markUnquoted);
  return out;
}

function releaseInlineImagePlaceholder(img: HTMLImageElement): void {
  img.removeAttribute("data-hysp-inline-pending");
  const wrap = img.parentElement;
  if (wrap?.classList.contains("hysp-inline-pending-wrap") && wrap.parentNode) {
    wrap.parentNode.insertBefore(img, wrap);
    wrap.remove();
  }
}

function markInlineImageLoadFailed(img: HTMLImageElement): void {
  img.removeAttribute("data-hysp-inline-pending");
  const wrap = img.parentElement;
  if (!wrap?.classList.contains("hysp-inline-pending-wrap")) return;
  wrap.classList.remove("hysp-inline-pending-wrap");
  wrap.classList.add("hysp-inline-failed-wrap");
  wrap.setAttribute("data-hysp-inline-failed", "");
}

async function fetchInlineImageDataUrl(
  ctx: ResolveInlineMailImagesContext,
  cid: string,
): Promise<string> {
  const blob = await api.fetchMessageInlineImageBlob(
    ctx.threadId,
    ctx.messageId,
    cid,
    ctx.groupId,
  );
  return blobToDataUrl(blob);
}

/** Replace remaining ``cid:`` img src values with ``data:`` URLs (works inside blob iframes). */
export async function resolveInlineMailImages(
  html: string,
  ctx: ResolveInlineMailImagesContext,
): Promise<string> {
  const cids = extractCidRefs(html);
  if (cids.length === 0) {
    return html;
  }

  let out = html;
  for (const cid of cids) {
    const item = await inlineImageLoadQueue.run(async () => {
      try {
        const dataUrl = await fetchInlineImageDataUrl(ctx, cid);
        return { cid, dataUrl };
      } catch {
        return null;
      }
    });
    if (!item) continue;
    out = replaceCidInHtml(out, item.cid, item.dataUrl);
  }

  return out;
}

export async function loadLazyInlineImage(
  img: HTMLImageElement,
  ctx: ResolveInlineMailImagesContext,
): Promise<void> {
  const cid = img.getAttribute("data-hysp-cid");
  if (!cid || !img.hasAttribute("data-hysp-inline-pending")) return;

  await inlineImageLoadQueue.run(async () => {
    if (!img.isConnected || !img.hasAttribute("data-hysp-inline-pending")) {
      return;
    }
    try {
      const dataUrl = await fetchInlineImageDataUrl(ctx, cid);
      if (!img.isConnected || !img.hasAttribute("data-hysp-inline-pending")) {
        return;
      }
      await new Promise<void>((resolve, reject) => {
        const onLoad = () => {
          cleanup();
          resolve();
        };
        const onError = () => {
          cleanup();
          reject(new Error("Image decode failed"));
        };
        const cleanup = () => {
          img.removeEventListener("load", onLoad);
          img.removeEventListener("error", onError);
        };
        img.addEventListener("load", onLoad, { once: true });
        img.addEventListener("error", onError, { once: true });
        img.src = dataUrl;
      });
      if (!img.isConnected) return;
      releaseInlineImagePlaceholder(img);
    } catch {
      if (!img.isConnected) return;
      markInlineImageLoadFailed(img);
    }
  });
}
