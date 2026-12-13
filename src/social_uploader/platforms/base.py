"""Shared types for platform modules."""

from __future__ import annotations

import logging
import sys

log = logging.getLogger("social_uploader")


class UploadError(Exception):
    """An upload failed. limit_reached=True means the account hit its daily limit: stop using it this run."""

    def __init__(self, message: str, limit_reached: bool = False):
        super().__init__(message)
        self.limit_reached = limit_reached


class Reporter:
    """Where progress goes. The base class only logs; the CLI prints; the MCP server keeps a job log."""

    def info(self, message: str) -> None:
        log.info(message)

    def progress(self, label: str, percent: int) -> None:
        pass


class ConsoleReporter(Reporter):
    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self._live = False

    def info(self, message: str) -> None:
        if self._live:
            self.stream.write("\n")
            self._live = False
        log.info(message)
        print(message, file=self.stream, flush=True)

    def progress(self, label: str, percent: int) -> None:
        self.stream.write(f"\r  {label}... {percent}%   ")
        self.stream.flush()
        self._live = percent < 100
        if percent >= 100:
            self.stream.write("\n")
