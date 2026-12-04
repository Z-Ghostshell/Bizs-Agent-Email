/** True when the iframe is showing the expected blob/document URL. */
export function isIframeDocumentCurrent(
  frame: HTMLIFrameElement,
  expectedSrc: string,
): boolean {
  if (frame.src !== expectedSrc) return false;
  try {
    return frame.contentWindow?.location.href === expectedSrc;
  } catch {
    return false;
  }
}
