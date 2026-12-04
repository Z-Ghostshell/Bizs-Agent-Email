"""Shared policy constants for the managed-mail control plane."""

# Default customer domain for managed mailboxes. A deployment may override it
# (a dev deployment may use bizs.dev). Address-prefix object keys on that domain are
# ordinary mail and are not reserved.
MANAGED_MAIL_DOMAIN = "bizs.app"


def managed_mail_domain() -> str:
    """Customer domain this deployment may assign. Defaults to bizs.app."""
    from hysp_mail.config.settings import get_settings

    domain = get_settings().MANAGED_MAIL_DOMAIN.strip().lower().rstrip(".")
    return domain or MANAGED_MAIL_DOMAIN


def reserved_mail_domains() -> frozenset[str]:
    """Address prefixes are ordinary mail, on every configured domain.

    Live mail is stored at ``{domain}/{handle}/...``, including ``bizs.app``
    and ``bizs.dev``. Managed objects stay out of that path through the
    ``managed/`` prefix and the receipt inventory, not through a domain ban.
    """
    return frozenset()


CLAIM_SCOPE = "managed-mail:claims"
REVIEW_SCOPE = "managed-mail:claims:review"
RESOURCE_SCOPE = "managed-mail:resources"
READ_SCOPE = "managed-mail:read"
INGRESS_SCOPE = "managed-mail:ingress"
CONTENT_READ_SCOPE = "managed-mail:content:read"
CONTENT_STATUS_SCOPE = "managed-mail:content:status:write"
CONTENT_SEND_SCOPE = "managed-mail:content:send"
CONTENT_EXPORT_SCOPE = "managed-mail:content:export"
SSO_SCOPE = "managed-mail:sso"

MANAGED_MAIL_SCOPES = frozenset(
    {
        CLAIM_SCOPE,
        REVIEW_SCOPE,
        RESOURCE_SCOPE,
        READ_SCOPE,
        INGRESS_SCOPE,
        CONTENT_READ_SCOPE,
        CONTENT_STATUS_SCOPE,
        CONTENT_SEND_SCOPE,
        CONTENT_EXPORT_SCOPE,
        SSO_SCOPE,
    }
)
