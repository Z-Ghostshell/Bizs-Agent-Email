import { FormEvent, useEffect, useRef, useState } from "react";
import { Download, Paperclip, X } from "lucide-react";
import * as api from "../services/api";
import type { MessageOut } from "../types";
import InlineMailHtml from "./InlineMailHtml";
import MessageMetaHeader from "./MessageMetaHeader";
import DocumentPreviewModal, {
  type DocumentPreviewState,
} from "./DocumentPreviewModal";
import AttachmentPicker from "./AttachmentPicker";
import {
  MAX_OUTBOUND_ATTACHMENT_BYTES,
  filesToOutboundAttachments,
  totalAttachmentBytes,
} from "../utils/outboundAttachments";
import { useAttachmentDropZone } from "../hooks/useAttachmentDropZone";
import {
  resolveDocumentPreviewKind,
  unsupportedPreviewMessage,
} from "../utils/attachmentPreview";

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

interface Props {
  messages: MessageOut[];
  threadId: string;
  groupId?: string;
  replyText: string;
  onReplyChange: (text: string) => void;
  onReply: (
    e: FormEvent,
    attachments?: {
      filename: string;
      content_type: string;
      content_base64: string;
    }[],
  ) => void;
  sending: boolean;
  error?: string | null;
  backLink: string;
  backLabel?: string;
  /** If true, do not render the back link (caller provides navigation elsewhere) */
  hideBackLink?: boolean;
  /** If true, hide the reply form (viewer-only role) */
  readOnly?: boolean;
  /** Mailbox address that will be used as the sender when replying (personal mail) */
  replyFromAddress?: string | null;
  /** Display name for that mailbox (primary uses profile / team name; alias uses alias setting). */
  replyFromDisplayName?: string | null;
  /** Optional thread-level title shown above the message list */
  threadSubject?: string | null;
  /** When false, do not render the thread subject banner (e.g. shown in parent toolbar). Default true. */
  showThreadSubject?: boolean;
}

export default function MessageList({
  messages,
  threadId,
  groupId,
  replyText,
  onReplyChange,
  onReply,
  sending,
  error,
  backLink,
  backLabel = "← Back",
  hideBackLink = false,
  readOnly = false,
  replyFromAddress = null,
  replyFromDisplayName = null,
  threadSubject = null,
  showThreadSubject = true,
}: Props) {
  const [replyOpen, setReplyOpen] = useState(false);
  const [replyAttachments, setReplyAttachments] = useState<File[]>([]);
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null);
  const [loadingPreviewKey, setLoadingPreviewKey] = useState<string | null>(
    null,
  );
  const [documentPreview, setDocumentPreview] =
    useState<DocumentPreviewState | null>(null);
  const { dragActive: replyDragActive, dropZoneProps: replyDropZoneProps } =
    useAttachmentDropZone({
      files: replyAttachments,
      onChange: setReplyAttachments,
      disabled: sending,
    });
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const replyTextareaRef = useRef<HTMLTextAreaElement>(null);
  const wasSendingRef = useRef(false);

  useEffect(() => {
    setReplyOpen(false);
    setReplyAttachments([]);
  }, [threadId]);

  useEffect(() => {
    if (wasSendingRef.current && !sending && !error) {
      setReplyOpen(false);
      setReplyAttachments([]);
    }
    wasSendingRef.current = sending;
  }, [sending, error]);

  useEffect(() => {
    if (replyOpen) {
      replyTextareaRef.current?.focus();
    }
  }, [replyOpen]);

  useEffect(() => {
    return () => {
      if (documentPreview?.blobUrl) {
        URL.revokeObjectURL(documentPreview.blobUrl);
      }
    };
  }, [documentPreview?.blobUrl]);

  function closeDocumentPreview() {
    setDocumentPreview((prev) => {
      if (prev?.blobUrl) URL.revokeObjectURL(prev.blobUrl);
      return null;
    });
  }

  async function onDownloadAttachment(
    messageId: string,
    index: number,
    filename: string,
  ) {
    const key = `${messageId}:${index}`;
    setDownloadingKey(key);
    setDownloadError(null);
    try {
      await api.downloadMessageAttachment(
        threadId,
        messageId,
        index,
        filename,
        groupId,
      );
    } catch (err) {
      setDownloadError(
        err instanceof Error ? err.message : "Failed to download attachment",
      );
    } finally {
      setDownloadingKey(null);
    }
  }

  async function onOpenDocumentPreview(
    messageId: string,
    index: number,
    filename: string,
    contentType: string,
    sizeBytes: number,
  ) {
    const kind = resolveDocumentPreviewKind(filename, contentType, sizeBytes);
    const key = `${messageId}:${index}`;
    setLoadingPreviewKey(key);
    setDownloadError(null);
    try {
      const blob = await api.fetchMessageAttachmentBlob(
        threadId,
        messageId,
        index,
        groupId,
      );
      const blobUrl = URL.createObjectURL(blob);
      const textContent = kind === "text" ? await blob.text() : undefined;
      const unsupportedMessage =
        kind === "unsupported"
          ? unsupportedPreviewMessage(filename, contentType, sizeBytes)
          : undefined;
      setDocumentPreview((prev) => {
        if (prev?.blobUrl) URL.revokeObjectURL(prev.blobUrl);
        return {
          filename,
          kind,
          blob,
          blobUrl,
          textContent,
          unsupportedMessage,
        };
      });
    } catch (err) {
      setDownloadError(
        err instanceof Error ? err.message : "Failed to open preview",
      );
    } finally {
      setLoadingPreviewKey(null);
    }
  }

  return (
    <div className="relative flex min-h-0 w-full min-w-0 flex-1 flex-col overflow-hidden px-3 sm:px-4">
      <div className="shrink-0 space-y-2 pt-3">
        {!hideBackLink && (
          <a
            href={backLink}
            className="block w-fit text-sm text-link hover:text-link-hover"
          >
            {backLabel}
          </a>
        )}
        {showThreadSubject && threadSubject && (
          <h2 className="font-display text-lg leading-snug text-heading sm:text-xl">
            {threadSubject}
          </h2>
        )}
        {error && <p className="text-sm text-red-500">{error}</p>}
        {downloadError && (
          <p className="text-sm text-red-500">{downloadError}</p>
        )}
      </div>

      <div
        className={`min-h-0 flex-1 overflow-y-auto overflow-x-hidden overscroll-contain py-3 ${
          !readOnly && !replyOpen ? "pb-16" : ""
        }`}
      >
        <div className="w-full space-y-3">
          {messages.map((m) => {
            const hasHtml = Boolean(m.html_body && m.html_body.trim());
            const attachments = m.has_attachments
              ? (m.attachment_meta ?? [])
              : [];
            const isOutbound = m.direction === "outbound";
            const bodyBgClass = isOutbound
              ? "bg-bubble-out-body"
              : "bg-mail-preview-body";
            const headerBgClass = isOutbound
              ? "bg-bubble-out"
              : "bg-mail-preview-header";

            return (
              <article
                key={m.id}
                className={`min-w-0 border ${
                  isOutbound
                    ? "border-bubble-out-border bg-bubble-out"
                    : "border-bubble-in-border bg-bubble-in"
                }`}
              >
                <div className={`shrink-0 px-3 pb-2.5 pt-3 ${headerBgClass}`}>
                  <MessageMetaHeader
                    direction={m.direction}
                    fromAddress={m.from_address}
                    toAddress={m.to_address}
                    occurredAt={m.occurred_at}
                    outboundSource={
                      m.direction === "outbound" ? m.outbound_source : undefined
                    }
                    outboundSourceLabel={m.outbound_source_label}
                  />

                  {m.subject && (
                    <p className="mt-1.5 text-sm font-medium text-foreground">
                      {m.subject}
                    </p>
                  )}

                  {attachments.length > 0 && (
                    <ul className="mt-2 flex flex-col gap-2 sm:flex-row sm:flex-wrap">
                      {attachments.map((a, index) => {
                        const dlKey = `${m.id}:${index}`;
                        const downloading = downloadingKey === dlKey;
                        const previewLoading = loadingPreviewKey === dlKey;
                        const busy = downloading || previewLoading;
                        return (
                          <li
                            key={`${m.id}-att-${index}`}
                            className="min-w-0 w-full max-w-full sm:w-auto"
                          >
                            <div className="flex w-full min-w-0 max-w-full items-stretch overflow-hidden rounded-md border border-border bg-secondary/80 text-xs text-foreground sm:w-auto">
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() =>
                                  void onOpenDocumentPreview(
                                    m.id,
                                    index,
                                    a.filename,
                                    a.content_type,
                                    a.size,
                                  )
                                }
                                className="flex min-w-0 flex-1 items-center gap-1.5 px-2 py-1 hover:bg-secondary disabled:opacity-50"
                                title={`${a.content_type} — click to preview`}
                              >
                                <Paperclip className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                                <span className="min-w-0 truncate">
                                  {a.filename}
                                </span>
                                <span className="hidden shrink-0 text-muted-foreground sm:inline">
                                  ({formatFileSize(a.size)})
                                </span>
                              </button>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() =>
                                  void onDownloadAttachment(
                                    m.id,
                                    index,
                                    a.filename,
                                  )
                                }
                                className="inline-flex shrink-0 items-center border-l border-border px-2.5 py-1 text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-50"
                                aria-label={`Download ${a.filename}`}
                                title="Download"
                              >
                                <Download className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>

                {hasHtml ? (
                  <div className={`min-w-0 ${bodyBgClass}`}>
                    <InlineMailHtml
                      htmlBody={m.html_body as string}
                      threadId={threadId}
                      messageId={m.id}
                      groupId={groupId}
                      sizing="content"
                      className={bodyBgClass}
                      outboundBody={isOutbound}
                      title={
                        m.subject ? `HTML: ${m.subject}` : "HTML email preview"
                      }
                    />
                  </div>
                ) : (
                  <div
                    className={`min-w-0 max-w-full overflow-x-auto overflow-y-visible overscroll-x-contain px-2.5 py-2 ${bodyBgClass}`}
                  >
                    <pre className="m-0 min-w-0 max-w-full whitespace-pre-wrap break-words font-sans text-sm leading-relaxed text-foreground">
                      {m.text_body}
                    </pre>
                  </div>
                )}

                {m.forwarded_to && (
                  <p className="flex shrink-0 items-center gap-1 px-3 pb-3 pt-2 text-xs text-success-fg">
                    <span>&#8594;</span>
                    <span>Forwarded to {m.forwarded_to}</span>
                  </p>
                )}
              </article>
            );
          })}
        </div>
      </div>

      {!readOnly && !replyOpen && (
        <button
          type="button"
          onClick={() => setReplyOpen(true)}
          className="absolute bottom-[max(1rem,env(safe-area-inset-bottom))] right-4 z-20 rounded-full bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground shadow-lg hover:opacity-90 sm:right-5"
        >
          Reply
        </button>
      )}

      {!readOnly && replyOpen && (
        <form
          onSubmit={(e) => {
            void (async () => {
              e.preventDefault();
              if (
                totalAttachmentBytes(replyAttachments) >
                MAX_OUTBOUND_ATTACHMENT_BYTES
              ) {
                return;
              }
              const encoded =
                replyAttachments.length > 0
                  ? await filesToOutboundAttachments(replyAttachments)
                  : undefined;
              onReply(e, encoded);
            })();
          }}
          className="shrink-0 space-y-1.5 border-t border-border bg-reply-bar px-0 pb-2 pt-2"
        >
          <div className="flex items-start justify-between gap-2">
            {replyFromAddress ? (
              <p className="min-w-0 flex-1 truncate text-sm leading-snug text-muted-foreground">
                From{" "}
                <span className="font-medium text-link">
                  {replyFromDisplayName ? (
                    <>
                      <span className="text-foreground">
                        &quot;{replyFromDisplayName}&quot;{" "}
                      </span>
                      <span className="font-mono text-link">
                        &lt;{replyFromAddress}&gt;
                      </span>
                    </>
                  ) : (
                    <span className="font-mono">{replyFromAddress}</span>
                  )}
                </span>
              </p>
            ) : (
              <span className="flex-1" />
            )}
            <button
              type="button"
              onClick={() => setReplyOpen(false)}
              className="shrink-0 rounded-md p-1 text-muted-foreground hover:bg-secondary hover:text-foreground"
              aria-label="Close reply"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="relative" {...replyDropZoneProps}>
            <textarea
              ref={replyTextareaRef}
              id="thread-reply"
              aria-label="Reply"
              className={`min-h-[4.5rem] w-full resize-y rounded-md border border-reply-border bg-reply-textarea py-1.5 pl-2.5 pr-[5.25rem] pb-11 text-sm text-reply-fg placeholder:text-placeholder focus:outline-none focus:ring-2 focus:ring-ring ${
                replyDragActive ? "ring-2 ring-ring border-link" : ""
              }`}
              value={replyText}
              onChange={(e) => onReplyChange(e.target.value)}
              placeholder="Write a reply… (or drag files here)"
            />
            {replyDragActive && (
              <div
                className="pointer-events-none absolute inset-0 z-[5] flex items-center justify-center rounded-md border-2 border-dashed border-link bg-link/10 text-xs font-medium text-link"
                aria-hidden
              >
                Drop files to attach
              </div>
            )}
            <button
              type="submit"
              disabled={
                sending ||
                !replyText.trim() ||
                totalAttachmentBytes(replyAttachments) >
                  MAX_OUTBOUND_ATTACHMENT_BYTES
              }
              className="absolute bottom-2.5 right-2.5 z-10 rounded-md bg-primary px-2.5 py-1.5 text-xs font-semibold text-primary-foreground shadow-sm hover:opacity-90 disabled:opacity-50"
            >
              {sending ? "…" : "Send"}
            </button>
          </div>
          <AttachmentPicker
            files={replyAttachments}
            onChange={setReplyAttachments}
            disabled={sending}
            id="reply-attachment-input"
          />
        </form>
      )}
      <DocumentPreviewModal
        preview={documentPreview}
        onClose={closeDocumentPreview}
      />
    </div>
  );
}
