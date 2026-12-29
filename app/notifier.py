from __future__ import annotations

from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NotificationError(RuntimeError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


class NtfyNotifier:
    def __init__(self, base_url: str | None, topic: str, token: str | None, timeout: float = 5.0) -> None:
        if base_url and not base_url.startswith(("http://", "https://")):
            raise ValueError("NTFY_BASE_URL must use HTTP or HTTPS")
        if not topic or "/" in topic or any(char.isspace() for char in topic):
            raise ValueError("NTFY_TOPIC is invalid")
        self._base_url = base_url.rstrip("/") if base_url else None
        self._topic = topic
        self._token = token
        self._timeout = timeout
        self._opener = build_opener(_NoRedirect)

    def notify(self, title: str, message: str, priority: str = "high", tags: str = "warning") -> bool:
        if not self._base_url:
            return False
        headers = {
            "Title": title,
            "Priority": priority,
            "Tags": tags,
            "Content-Type": "text/plain; charset=utf-8",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        request = Request(
            f"{self._base_url}/{quote(self._topic, safe='')}",
            data=message.encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                if response.status not in {200, 201, 202}:
                    raise NotificationError(f"HTTP {response.status}")
        except HTTPError as error:
            raise NotificationError(f"HTTP {error.code}") from None
        except (URLError, TimeoutError, OSError) as error:
            raise NotificationError(type(error).__name__) from None
        return True
