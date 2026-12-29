from __future__ import annotations

import logging
import os
import threading

from .api import serve_api
from .collector import Collector
from .config import Config
from .db import Database
from .notifier import NtfyNotifier
from .ravelli import RavelliClient


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    config = Config.from_env()
    database = Database(config.db_path)
    if config.mode == "api":
        serve_api(config, database)
        return
    client = RavelliClient(config.stove_host, config.request_timeout)
    notifier = NtfyNotifier(
        config.ntfy_base_url,
        config.ntfy_topic,
        config.ntfy_token,
        config.request_timeout,
    )
    collector = Collector(config, database, client, notifier)
    if config.mode == "once":
        collector.poll_once()
        return
    if config.mode == "both":
        thread = threading.Thread(target=collector.run_forever, name="collector", daemon=True)
        thread.start()
        try:
            serve_api(config, database)
        finally:
            collector.stop()
            thread.join(timeout=5)
        return
    try:
        collector.run_forever()
    except KeyboardInterrupt:
        collector.stop()


if __name__ == "__main__":
    main()
