"""Shared access to the NVR: one place decides whether a login may be attempted."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TypeVar

from .config import Config
from .dvrip import AuthError, DvripClient, DvripError

log = logging.getLogger(__name__)
T = TypeVar("T")

AUTH_BACKOFF = 300.0
AUTH_BACKOFF_MAX = 3600.0


class LoginSuspended(DvripError):
    """Logins are paused after a refusal, so that the NVR does not lock us out."""

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        super().__init__(f"logins suspended for {seconds:.0f}s after a refused login")


class Device:
    """Opens sessions on behalf of every component.

    XiongMai devices lock the account after a few refused logins. Logins are
    therefore serialised, and one refusal pauses all of them.
    """

    def __init__(self, config: Config) -> None:
        self.config = config
        self._login_lock = threading.Lock()
        self._command_lock = threading.Lock()
        self._blocked_until = 0.0
        self._backoff = AUTH_BACKOFF

    @contextmanager
    def session(self) -> Iterator[DvripClient]:
        config = self.config
        client = DvripClient(
            config.nvr_host, config.nvr_port, config.nvr_username, config.nvr_password
        )
        try:
            with self._login_lock:
                self._login(client)
            yield client
        finally:
            client.close()

    def _login(self, client: DvripClient) -> None:
        remaining = self._blocked_until - time.monotonic()
        if remaining > 0:
            raise LoginSuspended(remaining)
        try:
            client.connect()
        except AuthError as exc:
            self._blocked_until = time.monotonic() + self._backoff
            log.error(
                "The NVR refused the login (%s). Check the credentials; next attempt in %.0f s",
                exc,
                self._backoff,
            )
            self._backoff = min(self._backoff * 2, AUTH_BACKOFF_MAX)
            raise
        self._backoff = AUTH_BACKOFF

    def run(self, action: Callable[[DvripClient], T]) -> T:
        """Run a short command in its own session, one at a time."""
        with self._command_lock, self.session() as client:
            return action(client)
