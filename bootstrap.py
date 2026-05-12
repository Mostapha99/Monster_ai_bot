from __future__ import annotations
import asyncio
import logging
import sys
from pathlib import Path

from config.loader import load_config
from container import Container
from lifecycle_manager import LifecycleManager


def setup_logging(log_level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, log_level),
        format="%(asctime)s %(levelname)-8s %(name)-30s %(message)s",
    )


async def bootstrap(config_path: Path | None = None) -> None:
    """
    Startup sequence:
      1. Load + validate config   (blocking — exit(1) on failure)
      2. Setup logging
      3. Build container (DI)
      4. Start lifecycle manager
    """
    config = load_config(config_path)
    setup_logging(config.system.log_level)

    log = logging.getLogger(__name__)
    log.info("bootstrap_started mode=%s", config.system.mode.value)

    container = Container(config=config)
    lifecycle = LifecycleManager(container=container)

    await lifecycle.start()
