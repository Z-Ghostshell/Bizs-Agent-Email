from hysp_mail.database.models.account_delegation import AccountDelegation
from hysp_mail.database.models.admin_operation_audit import AdminOperationAudit
from hysp_mail.database.models.deleted_mail_message import DeletedMailMessage
from hysp_mail.database.models.email_rule import EmailRule
from hysp_mail.database.models.email_thread import EmailThread
from hysp_mail.database.models.login_exchange_token import LoginExchangeToken
from hysp_mail.database.models.mail_group import MailGroup, MailGroupAlias, MailGroupMember
from hysp_mail.database.models.mail_message import MailMessage
from hysp_mail.database.models.mailbox import Mailbox
from hysp_mail.database.models.managed_mail import (
    AddressClaim,
    AddressClaimReview,
    AddressRegistry,
    ManagedMailCommand,
    ManagedMailEpoch,
    ManagedMailEpochPhysicalTarget,
    ManagedMailEpochStorageTarget,
    ManagedMailInboundReceipt,
    ManagedMailPurgeWatermark,
    ManagedMailResource,
    PlatformServiceIdentity,
)
from hysp_mail.database.models.managed_operations import (
    ManagedExportHandoff,
    ManagedExportOperation,
    ManagedMailContentRevision,
    ManagedMailOutbox,
    ManagedOutboundOperation,
)
from hysp_mail.database.models.managed_sso import ManagedMailSSOExchange, ManagedMailWebSession
from hysp_mail.database.models.rule_execution_log import RuleExecutionLog
from hysp_mail.database.models.system_outbound_operation_log import SystemOutboundOperationLog
from hysp_mail.database.models.user import User
from hysp_mail.database.models.user_api_key import UserApiKey
from hysp_mail.database.models.user_email_alias import UserEmailAlias
from hysp_mail.database.models.user_forward_settings import UserForwardSettings

__all__ = [
    "AccountDelegation",
    "AddressClaim",
    "AddressClaimReview",
    "AddressRegistry",
    "AdminOperationAudit",
    "DeletedMailMessage",
    "EmailRule",
    "EmailThread",
    "MailGroup",
    "MailGroupAlias",
    "MailGroupMember",
    "MailMessage",
    "LoginExchangeToken",
    "Mailbox",
    "ManagedExportHandoff",
    "ManagedExportOperation",
    "ManagedMailCommand",
    "ManagedMailContentRevision",
    "ManagedMailOutbox",
    "ManagedOutboundOperation",
    "ManagedMailEpoch",
    "ManagedMailEpochPhysicalTarget",
    "ManagedMailEpochStorageTarget",
    "ManagedMailInboundReceipt",
    "ManagedMailPurgeWatermark",
    "ManagedMailResource",
    "ManagedMailSSOExchange",
    "ManagedMailWebSession",
    "PlatformServiceIdentity",
    "RuleExecutionLog",
    "SystemOutboundOperationLog",
    "User",
    "UserApiKey",
    "UserEmailAlias",
    "UserForwardSettings",
]
