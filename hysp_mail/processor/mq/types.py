"""MQ channel configuration types."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

MessageHandler = Callable[[bytes], bool]


@dataclass(frozen=True)
class PublishConfig:
    message_type: str
    pubsub_project: str = ""
    pubsub_topic: str = ""
    azure_topic: str = ""


@dataclass(frozen=True)
class SubscribeConfig:
    message_type: str
    pubsub_project: str = ""
    pubsub_subscription: str = ""
    azure_topic: str = ""
    azure_subscription: str = ""
    lock_renewal_seconds: int | None = None
