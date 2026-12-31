from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .config import SETPOINT_MAX, SETPOINT_MIN


class ModuleError(RuntimeError):
    pass


class ModuleResponseError(ModuleError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


class RavelliClient:
    def __init__(self, host: str, timeout: float = 5.0) -> None:
        if not host or "://" in host or "/" in host or any(char.isspace() for char in host):
            raise ValueError("STOVE_HOST must contain only a hostname or IP address")
        self._base_url = f"http://{host}"
        self._timeout = timeout
        self._opener = build_opener(_NoRedirect)

    def _post(self, path: str, fields: dict[str, Any] | None = None) -> dict[str, Any]:
        request = Request(
            f"{self._base_url}{path}",
            data=urlencode(fields or {}).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                status = response.status
                raw = response.read(1_000_001)
        except HTTPError as error:
            raise ModuleResponseError(f"HTTP {error.code}") from None
        except (URLError, TimeoutError, OSError) as error:
            raise ModuleError(type(error).__name__) from None
        if status != 200:
            raise ModuleResponseError(f"HTTP {status}")
        if len(raw) > 1_000_000:
            raise ModuleResponseError("module answer is too large")
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ModuleResponseError("module answer is not JSON") from None
        if not isinstance(payload, dict):
            raise ModuleResponseError("module answer must be an object")
        if payload.get("result") is False:
            raise ModuleResponseError("module refused the request")
        return payload

    def get_info(self) -> dict[str, Any]:
        return self._post("/ajax/get-registers", {"key": "019"})

    def get_registers(self, category: int = 2) -> dict[str, Any]:
        return self._post("/ajax/get-registers", {"key": "020", "category": category})

    def get_status(self) -> dict[str, Any]:
        return self._post("/ajax/get-status")

    def get_schedule(self) -> dict[str, Any]:
        return self._post("/ajax/get-registers", {"key": "033"})

    def set_register(self, register: int, value: int) -> None:
        if type(register) is not int or type(value) is not int:
            raise ValueError("register and value must be integers")
        if register != 50:
            raise ValueError("only setpoint register 50 may be written")
        if not SETPOINT_MIN <= value <= SETPOINT_MAX:
            raise ValueError("setpoint must be within 5..28")
        payload = self._post(
            "/ajax/set-register",
            {
                "key": "002",
                "memory": 1,
                "regId": register,
                "value": value,
                "result": "false",
            },
        )
        if payload.get("result") is not True:
            raise ModuleResponseError("module did not confirm the write")

    def set_power(self, on: bool) -> None:
        if type(on) is not bool:
            raise ValueError("power state must be a boolean")
        payload = self._post(
            "/ajax/get-registers",
            {"key": "022", "status": int(on)},
        )
        if payload.get("result") is not True:
            raise ModuleResponseError("module did not confirm the power command")
