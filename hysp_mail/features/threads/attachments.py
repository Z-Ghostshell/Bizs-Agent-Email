"""Fetch attachments and inline images from stored .eml blobs."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import HTTPException, status
from fastapi.responses import Response

from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.features.threads.visibility import assert_legacy_message
from hysp_mail.protocol.inline_extract import extract_inline_by_content_id
from hysp_mail.protocol.mime_walk import ExtractedAttachment
from hysp_mail.protocol.parse import extract_attachment_from_eml
from hysp_mail.storage.object_store import fetch_eml


class AttachmentNotFoundError(LookupError):
    pass


class AttachmentStorageError(ValueError):
    pass


def fetch_message_attachment(msg: MailMessage, index: int) -> ExtractedAttachment:
    """Load attachment bytes at ``index`` from the message's stored .eml."""
    assert_legacy_message(msg)
    if index < 0:
        raise ValueError("attachment index must be non-negative")
    if not msg.r2_object_key or not msg.r2_bucket:
        raise AttachmentStorageError("No stored EML for this message")
    raw = fetch_eml(msg.r2_bucket, msg.r2_object_key)
    try:
        return extract_attachment_from_eml(raw, index, html=msg.html_body)
    except IndexError as e:
        raise AttachmentNotFoundError(str(e)) from e


def fetch_message_inline_image(msg: MailMessage, content_id: str) -> ExtractedAttachment:
    """Load an inline CID image from the message's stored .eml (inbound or outbound)."""
    assert_legacy_message(msg)
    if not msg.r2_object_key or not msg.r2_bucket:
        raise AttachmentStorageError("No stored EML for this message")
    raw = fetch_eml(msg.r2_bucket, msg.r2_object_key)
    try:
        return extract_inline_by_content_id(raw, content_id)
    except IndexError as e:
        raise AttachmentNotFoundError(str(e)) from e


def inline_image_response(attachment: ExtractedAttachment) -> Response:
    """Build a binary inline display ``Response``."""
    filename = attachment.filename or "inline"
    ascii_name = filename.encode("ascii", "replace").decode("ascii").replace('"', "")
    utf8_name = quote(filename, safe="")
    disposition = f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"
    return Response(
        content=attachment.content,
        media_type=attachment.content_type or "application/octet-stream",
        headers={"Content-Disposition": disposition},
    )


def attachment_download_response(attachment: ExtractedAttachment) -> Response:
    """Build a binary download ``Response`` with Content-Disposition."""
    filename = attachment.filename or "attachment"
    ascii_name = filename.encode("ascii", "replace").decode("ascii").replace('"', "")
    utf8_name = quote(filename, safe="")
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"
    return Response(
        content=attachment.content,
        media_type=attachment.content_type or "application/octet-stream",
        headers={"Content-Disposition": disposition},
    )


def http_exception_for_attachment_error(exc: Exception) -> HTTPException:
    if isinstance(exc, AttachmentNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attachment not found")
    if isinstance(exc, AttachmentStorageError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    try:
        from botocore.exceptions import ClientError

        if isinstance(exc, ClientError):
            code = exc.response.get("Error", {}).get("Code", "")
            if code in {"NoSuchKey", "404", "NotFound"}:
                return HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Stored EML not found in object storage",
                )
    except ImportError:
        pass
    raise exc
