from __future__ import annotations

import copy
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import Config
from app.ravelli import ModuleError


FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make_config(db_path: Path, **overrides) -> Config:
    values = {
        "mode": "once",
        "stove_host": "module.test",
        "db_path": db_path,
        "poll_interval": 30.0,
        "request_timeout": 1.0,
        "api_host": "127.0.0.1",
        "api_port": 8080,
        "api_token": "test-token",
        "web_password": "test-password",
        "allow_writes": False,
        "scheduler_enabled": False,
        "ntfy_base_url": None,
        "ntfy_topic": "test-alerts",
        "ntfy_token": None,
        "timezone": ZoneInfo("Europe/Paris"),
        "thermostat_delta": None,
    }
    values.update(overrides)
    return Config(**values)


class FakeClient:
    def __init__(self) -> None:
        self.payload = fixture("model8_category2.json")
        self.system = fixture("model8_status.json")
        self.info = fixture("model8_info.json")
        self.ducting_payload = {
            "model": 8,
            "params": [[175, 3], [184, 20], [185, 20], [187, 6], [188, 1]],
        }
        self.writes: list[tuple[int, int]] = []
        self.power_writes: list[bool] = []
        self.register_reads: list[int] = []
        self.fail_reads = False
        self.fail_write = False

    def get_info(self) -> dict:
        if self.fail_reads:
            raise ModuleError("read failed")
        return copy.deepcopy(self.info)

    def get_registers(self, category: int = 2) -> dict:
        if self.fail_reads:
            raise ModuleError("read failed")
        self.register_reads.append(category)
        if category == 6:
            return copy.deepcopy(self.ducting_payload)
        return copy.deepcopy(self.payload)

    def get_status(self) -> dict:
        if self.fail_reads:
            raise ModuleError("read failed")
        return copy.deepcopy(self.system)

    def set_register(self, register: int, value: int) -> None:
        self.writes.append((register, value))
        if self.fail_write:
            raise ModuleError("write failed")

    def set_power(self, on: bool) -> None:
        self.power_writes.append(on)
        if self.fail_write:
            raise ModuleError("write failed")


class FakeNotifier:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def notify(self, title: str, message: str, priority: str = "high", tags: str = "warning") -> bool:
        self.calls.append(
            {
                "title": title,
                "message": message,
                "priority": priority,
                "tags": tags,
            }
        )
        return True
