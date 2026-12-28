"""Utility helpers for configuring and creating :class:`BrowserSession` instances.

This module consolidates the thin wrappers that previously lived in
``custom_browser.py``, ``custom_context.py``, and ``config.py``.  The new structure
centralises environment parsing so ``server.py`` can simply request a configured
browser session without re-implementing the translation from environment
variables to ``BrowserSession`` keyword arguments.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

from browser_use import BrowserSession
from browser_use.browser.profile import ProxySettings

logger = logging.getLogger(__name__)

_BOOL_TRUE = {"1", "true", "yes", "on"}


@dataclass(slots=True)
class BrowserPersistenceConfig:
    """Configuration for browser persistence and remote debugging settings."""

    persistent_session: bool = False
    user_data_dir: str | None = None
    debugging_port: int | None = None
    debugging_host: str | None = None

    @classmethod
    def from_env(cls) -> BrowserPersistenceConfig:
        persistent_session = (
            os.getenv("CHROME_PERSISTENT_SESSION", "").lower() in _BOOL_TRUE
        )
        user_data_dir = os.getenv("CHROME_USER_DATA") or None

        debugging_port: int | None
        port_value = os.getenv("CHROME_DEBUGGING_PORT")
        if port_value:
            try:
                parsed_port = int(port_value)
            except ValueError:
                parsed_port = None
            if parsed_port is not None and 1 <= parsed_port <= 65535:
                debugging_port = parsed_port
            else:
                logger.warning(
                    "Invalid CHROME_DEBUGGING_PORT=%r, ignoring debug port setting.",
                    port_value,
                )
                debugging_port = None
        else:
            debugging_port = None

        debugging_host = os.getenv("CHROME_DEBUGGING_HOST") or None

        return cls(
            persistent_session=persistent_session,
            user_data_dir=user_data_dir,
            debugging_port=debugging_port,
            debugging_host=debugging_host,
        )


@dataclass(slots=True)
class BrowserEnvironmentConfig:
    """All runtime settings required for instantiating ``BrowserSession``."""

    headless: bool = False
    disable_security: bool = False
    executable_path: str | None = None
    args: list[str] | None = None
    allowed_domains: list[str] | None = None
    proxy: ProxySettings | None = None
    cdp_url: str | None = None
    user_data_dir: str | None = None

    def to_kwargs(self) -> dict[str, Any]:
        """Convert to keyword arguments understood by :class:`BrowserSession`."""

        kwargs: dict[str, Any] = {
            "headless": self.headless,
            "disable_security": self.disable_security,
            "executable_path": self.executable_path,
            "args": self.args,
            "allowed_domains": self.allowed_domains,
            "proxy": self.proxy,
            "cdp_url": self.cdp_url,
            "user_data_dir": self.user_data_dir,
        }
        # Remove ``None`` values so BrowserSession can rely on its defaults.
        return {key: value for key, value in kwargs.items() if value is not None}

    @classmethod
    def from_env(cls) -> BrowserEnvironmentConfig:
        persistence = BrowserPersistenceConfig.from_env()

        headless = os.getenv("BROWSER_USE_HEADLESS", "false").lower() in _BOOL_TRUE
        disable_security = (
            os.getenv("BROWSER_USE_DISABLE_SECURITY", "false").lower() in _BOOL_TRUE
        )
        executable_path = os.getenv("CHROME_PATH") or None

        extra_args_env = os.getenv("BROWSER_USE_EXTRA_CHROMIUM_ARGS")
        args = None
        if extra_args_env:
            args = [arg.strip() for arg in extra_args_env.split(",") if arg.strip()]

        allowed_domains_env = os.getenv("BROWSER_USE_ALLOWED_DOMAINS")
        allowed_domains = None
        if allowed_domains_env:
            allowed_domains = [
                domain.strip()
                for domain in allowed_domains_env.split(",")
                if domain.strip()
            ]

        proxy_url = os.getenv("BROWSER_USE_PROXY_URL")
        proxy: ProxySettings | None = None
        if proxy_url:
            proxy = ProxySettings(
                server=proxy_url,
                bypass=os.getenv("BROWSER_USE_NO_PROXY"),
                username=os.getenv("BROWSER_USE_PROXY_USERNAME"),
                password=os.getenv("BROWSER_USE_PROXY_PASSWORD"),
            )

        cdp_url = os.getenv("BROWSER_USE_CDP_URL") or None
        if not cdp_url and (persistence.debugging_host or persistence.debugging_port):
            host = persistence.debugging_host or "127.0.0.1"
            port = persistence.debugging_port or 9222
            cdp_url = f"http://{host}:{port}"

        user_data_dir = None
        if persistence.persistent_session:
            if persistence.user_data_dir:
                user_data_dir = persistence.user_data_dir
            else:
                logger.warning(
                    "CHROME_PERSISTENT_SESSION requested but CHROME_USER_DATA "
                    "was not provided."
                )

        return cls(
            headless=headless,
            disable_security=disable_security,
            executable_path=executable_path,
            args=args,
            allowed_domains=allowed_domains,
            proxy=proxy,
            cdp_url=cdp_url,
            user_data_dir=user_data_dir,
        )


def create_browser_session(
    overrides: dict[str, Any] | None = None,
) -> BrowserSession:
    """Instantiate a :class:`BrowserSession` using environment defaults.

    ``overrides`` can be supplied to fine-tune the resulting session.  Any keys
    set to ``None`` are ignored so callers can override only a subset of values.
    """

    config = BrowserEnvironmentConfig.from_env()
    kwargs = config.to_kwargs()

    if overrides:
        for key, value in overrides.items():
            if value is not None:
                kwargs[key] = value
            elif key in kwargs:
                # Explicit ``None`` removes the override letting BrowserSession
                # fall back to its internal default.
                kwargs.pop(key)

    logger.debug(
        "Creating BrowserSession with kwargs: %s",
        {
            key: "<redacted>" if key == "cdp_url" else value
            for key, value in kwargs.items()
            if key != "proxy"
        },
    )
    session = BrowserSession(**kwargs)
    # Use the resolved public profile: BrowserSession normalizes cloud aliases,
    # inherited profiles, and implicit local launches during construction.
    profile = session.browser_profile
    if (
        profile.allowed_domains
        and profile.is_local
        and not profile.cdp_url
        and not profile.use_cloud
        and profile.cloud_browser_params is None
    ):
        # Chromium's startup page can be outside the allowlist and be closed
        # while upstream attaches handlers. Let BrowserSession create its
        # permitted about:blank page instead, preserving caller-owned args.
        args = list(profile.args)
        if not any(arg.split("=", 1)[0] == "--no-startup-window" for arg in args):
            args.append("--no-startup-window")
        profile.args = args
    return session
