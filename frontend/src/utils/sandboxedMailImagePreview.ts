import { INLINE_IMAGE_PLACEHOLDER_SRC } from "./resolveInlineMailImages";

/** postMessage type from the trusted iframe image-preview bridge script. */
export const MAIL_IMAGE_PREVIEW_MESSAGE_TYPE = "hysp-mail-image-preview";

export function isPreviewableImageSrc(src: string): boolean {
  const normalized = src.trim();
  if (!normalized || normalized === INLINE_IMAGE_PLACEHOLDER_SRC) return false;
  return /^(data:|blob:|https?:)/i.test(normalized);
}

function createDocumentNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

/** Trusted bridge: image clicks inside the sandbox postMessage to the parent app. */
export function buildMailImagePreviewBridge(nonce: string): string {
  const placeholder = INLINE_IMAGE_PLACEHOLDER_SRC.replace(/'/g, "\\'");
  return `<script nonce="${nonce}">
document.addEventListener("click", function (event) {
  var target = event.target;
  if (!target || !target.closest) return;
  if (target.closest("[data-hysp-inline-failed]")) return;
  var img = target.tagName === "IMG" ? target : target.closest("img");
  if (!img || img.hasAttribute("data-hysp-inline-pending")) return;
  var src = img.currentSrc || img.src || "";
  if (!src || src === '${placeholder}') return;
  if (!/^(data:|blob:|https?:)/i.test(src)) return;
  event.preventDefault();
  event.stopPropagation();
  parent.postMessage({
    type: "${MAIL_IMAGE_PREVIEW_MESSAGE_TYPE}",
    src: src,
    alt: img.alt || ""
  }, "*");
}, true);
</script>`;
}

export function createMailSandboxNonce(): string {
  return createDocumentNonce();
}
