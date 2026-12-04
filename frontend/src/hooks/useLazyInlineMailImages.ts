import { useEffect, useRef, type RefObject } from "react";
import { isIframeDocumentCurrent } from "../utils/iframeDocument";
import {
  loadLazyInlineImage,
  type ResolveInlineMailImagesContext,
} from "../utils/resolveInlineMailImages";

const LAZY_INLINE_ROOT_MARGIN = "160px";

export function useLazyInlineMailImages(
  iframeRef: RefObject<HTMLIFrameElement | null>,
  ctx: ResolveInlineMailImagesContext | undefined,
  iframeSrc: string | null,
  onImageLoaded?: () => void,
): void {
  const onImageLoadedRef = useRef(onImageLoaded);
  onImageLoadedRef.current = onImageLoaded;

  useEffect(() => {
    if (!ctx || !iframeSrc) return;
    const expectedSrc = iframeSrc;

    const imageCtx = ctx;
    const iframeEl = iframeRef.current;
    if (!iframeEl) return;

    let cancelled = false;
    const observers: IntersectionObserver[] = [];
    const queued = new WeakSet<HTMLImageElement>();

    function queueImage(img: HTMLImageElement) {
      if (queued.has(img)) return;
      queued.add(img);
      void loadLazyInlineImage(img, imageCtx).then(() => {
        if (!cancelled) onImageLoadedRef.current?.();
      });
    }

    function attach(frame: HTMLIFrameElement) {
      if (cancelled || !isIframeDocumentCurrent(frame, expectedSrc)) return;
      const doc = frame.contentDocument;
      if (!doc) return;

      const pending = doc.querySelectorAll<HTMLImageElement>(
        "img[data-hysp-cid][data-hysp-inline-pending]",
      );

      pending.forEach((img) => {
        const io = new IntersectionObserver(
          (entries) => {
            for (const entry of entries) {
              if (!entry.isIntersecting) continue;
              io.unobserve(entry.target);
              queueImage(entry.target as HTMLImageElement);
            }
          },
          { root: null, rootMargin: LAZY_INLINE_ROOT_MARGIN },
        );
        io.observe(img);
        observers.push(io);
      });
    }

    const onLoad = () => {
      const frame = iframeRef.current;
      if (frame) attach(frame);
    };

    iframeEl.addEventListener("load", onLoad);
    attach(iframeEl);

    return () => {
      cancelled = true;
      iframeEl.removeEventListener("load", onLoad);
      observers.forEach((io) => io.disconnect());
    };
  }, [ctx, iframeRef, iframeSrc]);
}
