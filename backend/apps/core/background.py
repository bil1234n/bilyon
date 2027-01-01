"""Small jobs that shouldn't make anyone wait, or let the waiting time give something away (did an SMS go out?)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

from django.conf import settings
from django.db import close_old_connections

log = logging.getLogger("bilyon.background")
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="bilyon-later")
_running: set[Future[None]] = set()


def _run(fn: Callable[..., Any], args: tuple[Any, ...]) -> None:
    try:
        fn(*args)
    except Exception:  # noqa: BLE001 - nobody is waiting for the answer
        log.exception("background job failed")
    finally:
        close_old_connections()


def later(fn: Callable[..., Any], *args: Any) -> None:
    if settings.BILYON.get("RUN_INLINE"):
        fn(*args)
        return
    job = _pool.submit(_run, fn, args)
    _running.add(job)
    job.add_done_callback(_running.discard)


async def finish(seconds: float = 60) -> None:
    """Wait for the jobs still running. config/asgi.py calls this when an answer has already gone out: on hosts like
    Vercel the whole process is put to sleep as soon as no request is open, and a job asleep is a job not done."""
    if jobs := [asyncio.wrap_future(j) for j in list(_running)]:
        await asyncio.wait(jobs, timeout=seconds)
