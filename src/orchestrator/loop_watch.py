"""Event-loop stall detector.

Every pipeline, probe and page shares one event loop. A blocking call on it (a SQLite
write waiting out ``busy_timeout``, a synchronous network read) stops all of them at
once: probes time out together and routes read as down although nothing is wrong with
them (OR-106). This task sleeps a fixed tick and logs when it woke up much later than
asked, so such a stall shows in the log with its length and time.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from orchestrator.logging_setup import get_logger

log = get_logger(__name__)


async def watch_loop(
    *,
    tick_s: float = 1.0,
    threshold_s: float = 2.0,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Run until cancelled; log ``event_loop.stalled`` for each late wake-up."""
    while True:
        before = clock()
        await asyncio.sleep(tick_s)
        late = clock() - before - tick_s
        if late >= threshold_s:
            log.warning(
                "event_loop.stalled",
                stalled_s=round(late, 1),
                impact="Probes, pipelines and pages all waited this long; probes that "
                "timed out in this window report a failure that was the orchestrator's own.",
            )
