"""Snowflake-style 64-bit IDs (same algorithm as bizs-app)."""

from __future__ import annotations

import threading
import time
from typing import ClassVar


class SnowflakeGenerator:
    _lock: ClassVar[threading.Lock] = threading.Lock()
    _last_timestamp: ClassVar[int] = -1
    _sequence: ClassVar[int] = 0

    def __init__(self, machine_id: int = 1):
        if not (0 <= machine_id < 1024):
            raise ValueError("Machine ID must be between 0 and 1023")
        self.machine_id = machine_id
        self._timestamp_shift = 22
        self._machine_id_shift = 12
        self._sequence_mask = 0xFFF
        self._machine_id_mask = 0x3FF

    def generate_id(self) -> int:
        cls = SnowflakeGenerator
        with cls._lock:
            timestamp = self._get_timestamp()

            if timestamp < cls._last_timestamp:
                timestamp = self._wait_for_next_millisecond(cls._last_timestamp)

            if timestamp == cls._last_timestamp:
                cls._sequence = (cls._sequence + 1) & self._sequence_mask
                if cls._sequence == 0:
                    timestamp = self._wait_for_next_millisecond(timestamp)
            else:
                cls._sequence = 0

            cls._last_timestamp = timestamp

            return (
                (timestamp << self._timestamp_shift)
                | ((self.machine_id & self._machine_id_mask) << self._machine_id_shift)
                | (cls._sequence & self._sequence_mask)
            )

    def _get_timestamp(self) -> int:
        return int(time.time() * 1000)

    def _wait_for_next_millisecond(self, last_timestamp: int) -> int:
        timestamp = self._get_timestamp()
        while timestamp <= last_timestamp:
            timestamp = self._get_timestamp()
        return timestamp


_snowflake = SnowflakeGenerator()


def generate_snowflake_id() -> int:
    return _snowflake.generate_id()
