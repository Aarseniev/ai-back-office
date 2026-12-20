"""Starts the office: python -m office.app. One process: the website, the readers, the collectors and the senders."""

import contextlib
import logging
import threading
from collections.abc import Callable
from typing import Any

import uvicorn

from . import collect, config, db, outputs, store, web

log = logging.getLogger("office")
stop = threading.Event()


def every(seconds: float, name: str, job: Callable[[], Any]) -> threading.Thread:
    """Repeats a job. After work it looks again at once, after an error it waits longer."""

    def loop() -> None:
        wait = 0.0
        while not stop.wait(wait):
            try:
                wait = 0.05 if job() is True else seconds
            except Exception as e:
                wait = max(seconds, 15)
                log.error("%s: %s: %s", name, type(e).__name__, str(e)[:200])

    t = threading.Thread(target=loop, name=name, daemon=True)
    t.start()
    return t


@contextlib.asynccontextmanager
async def lifespan(_: Any) -> Any:
    jobs = [every(1, f"reader {i + 1}", store.work_once) for i in range(config.WORKERS)]
    jobs.append(every(3600, "clean-up", store.clean_up))
    if config.IMAP_HOST:
        jobs.append(every(config.CHECK_MINUTES * 60, "mailbox", collect.mail))
    if config.DRIVE_FOLDER_ID:
        jobs.append(every(config.CHECK_MINUTES * 60, "drive", collect.drive))
    if config.SHEET_ID:
        jobs.append(every(10, "sheets", outputs.send_to_sheet))
    if config.TELEGRAM_TOKEN:
        jobs.append(every(60, "telegram", outputs.alert))
    log.info("started, %d jobs", len(jobs))
    yield
    stop.set()
    for t in jobs:
        t.join(5)
    db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for noisy in ("httpx", "httpx2", "anthropic"):  # they would write addresses with tokens into the log
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # Only Caddy can reach this port, so its X-Forwarded-For can be trusted
    uvicorn.run(web.build(lifespan), host="0.0.0.0", port=config.PORT, proxy_headers=True, forwarded_allow_ips="*", access_log=False, server_header=False, timeout_graceful_shutdown=10)  # noqa: S104
