"""Long-running processor: Pub/Sub inbound email subscription."""

from __future__ import annotations

import logging
import signal
import threading

from hysp_mail.config.settings import get_settings
from hysp_mail.processor.health import processor_health, start_health_server, supervised_subscriber
from hysp_mail.processor.ingestion import start_email_subscriber
from hysp_mail.processor.mq.channels import inbound_subscribe_config, rule_eval_subscribe_config
from hysp_mail.processor.mq.subscribe import subscriber_poll_required
from hysp_mail.processor.rule_eval_subscriber import start_rule_eval_subscriber

logger = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    shutdown = threading.Event()

    def _on_signal(*_args: object) -> None:
        logger.info("Shutdown signal received")
        shutdown.set()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    logger.info("hysp-mail processor starting")

    health_port = get_settings().PROCESSOR_HEALTH_PORT
    start_health_server(health_port, shutdown)

    ingest_thread = threading.Thread(
        target=supervised_subscriber,
        kwargs={
            "name": "inbound",
            "fn": start_email_subscriber,
            "shutdown_event": shutdown,
            "health": processor_health,
            "poll_required": subscriber_poll_required(inbound_subscribe_config()),
        },
        name="ingest-subscriber",
        daemon=False,
    )
    rule_thread = threading.Thread(
        target=supervised_subscriber,
        kwargs={
            "name": "rule-eval",
            "fn": start_rule_eval_subscriber,
            "shutdown_event": shutdown,
            "health": processor_health,
            "poll_required": subscriber_poll_required(rule_eval_subscribe_config()),
        },
        name="rule-eval-subscriber",
        daemon=False,
    )
    ingest_thread.start()
    rule_thread.start()
    ingest_thread.join()
    rule_thread.join()

    logger.info("hysp-mail processor stopped")
