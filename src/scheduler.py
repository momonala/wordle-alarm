import logging
import subprocess
import sys
from collections.abc import Callable
from queue import Empty
from threading import Thread

import schedule

from src.api import SOLVE
from src.api import RemoteJobs
from src.api import create_app
from src.config import FLASK_PORT
from src.main import auto_solve
from src.main import check_wordle_status
from src.main import refresh_today
from src.main import rehearse_solve
from src.main import solve_now
from src.push import send_push
from src.settings import Settings
from src.settings import load_settings
from src.today import DayState
from src.today import load_today

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
for noisy in ("werkzeug", "httpx"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


def _run_and_alert_on_failure(job: Callable[[], object]) -> None:
    try:
        job()
    except Exception as e:
        logger.exception("Job failed")
        send_push(f"Wordle {job.__name__} failed", type(e).__name__)


def _is_played() -> bool:
    return load_today().state is DayState.DONE


def _check_wordle_status() -> None:
    if _is_played():
        logger.info("Wordle already played today, skipping check")
        return
    _run_and_alert_on_failure(check_wordle_status)


def _auto_solve() -> None:
    if not _is_played():
        _run_and_alert_on_failure(auto_solve)


def _rehearse_solve() -> None:
    _run_and_alert_on_failure(rehearse_solve)


def _refresh_quietly() -> None:
    try:
        refresh_today()
    except Exception:
        logger.exception("Refresh failed")


def _install_browser() -> None:
    """Fetch the Chromium build the installed Playwright expects; a no-op when it is already present."""
    result = subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        logger.error(f"Playwright browser install failed: {result.stderr}")
        send_push("Wordle alarm could not install Chromium")


def run_remote_job(jobs: RemoteJobs, timeout: float = 1) -> None:
    """Run the next job asked for over HTTP, waiting up to `timeout` seconds for one."""
    try:
        job = jobs.queue.get(timeout=timeout)
    except Empty:
        return
    try:
        if _is_played():
            return
        if job == SOLVE:
            _run_and_alert_on_failure(solve_now)
        else:
            _refresh_quietly()
    finally:
        jobs.finish(job)


def schedule_jobs(settings: Settings) -> None:
    """Replace every timed job with the ones `settings` turns on."""
    schedule.clear()
    for reminder in settings.reminders:
        if reminder.enabled:
            schedule.every().day.at(reminder.time).do(_check_wordle_status)
    if settings.auto_solve.enabled:
        schedule.every().day.at(settings.auto_solve.time).do(_auto_solve)
    if settings.practice_enabled:
        schedule.every().monday.at("10:05").do(_rehearse_solve)
    logger.info(f"⏰ {schedule.get_jobs()}")


if __name__ == "__main__":
    _install_browser()
    logger.info("Init scheduler!")
    remote_jobs = RemoteJobs()
    api = create_app(remote_jobs)
    Thread(target=api.run, kwargs={"host": "127.0.0.1", "port": FLASK_PORT}, daemon=True).start()
    scheduled = None
    while True:
        # `schedule` isn't thread-safe, so settings saved by the API thread are applied here.
        if (settings := load_settings()) != scheduled:
            schedule_jobs(settings)
            scheduled = settings
        schedule.run_pending()
        run_remote_job(remote_jobs)
