import { useMemo } from "react";
import SandboxedHtmlIframe, {
  type MailHtmlSizing,
} from "./SandboxedHtmlIframe";
import { markHtmlForLazyInlineImages } from "../utils/resolveInlineMailImages";

type Props = {
  htmlBody: string;
  threadId: string;
  messageId: string;
  groupId?: string;
  title: string;
  className?: string;
  sizing?: MailHtmlSizing;
  outboundBody?: boolean;
};

function htmlNeedsCidResolve(html: string): boolean {
  return /\bcid:/i.test(html);
}

/**
 * Renders mail HTML in a sandboxed iframe. Inline cid images load on demand through
 * a shared serial queue (one request at a time).
 */
export default function InlineMailHtml({
  htmlBody,
  threadId,
  messageId,
  groupId,
  title,
  className,
  sizing = "content",
  outboundBody = false,
}: Props) {
  const lazyInline = htmlNeedsCidResolve(htmlBody);

  const displayHtml = useMemo(
    () => (lazyInline ? markHtmlForLazyInlineImages(htmlBody) : htmlBody),
    [htmlBody, lazyInline],
  );

  const inlineImageContext = useMemo(
    () => (lazyInline ? { threadId, messageId, groupId } : undefined),
    [lazyInline, threadId, messageId, groupId],
  );

  return (
    <SandboxedHtmlIframe
      htmlBody={displayHtml}
      title={title}
      className={className}
      sizing={sizing}
      outboundBody={outboundBody}
      inlineImageContext={inlineImageContext}
    />
  );
}
