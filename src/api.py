"""HTTP API for the Hub app. Cloudflare Access authenticates requests before they reach it."""

from dataclasses import asdict
from queue import Queue
from threading import Lock

from flask import Flask
from flask import jsonify
from flask import request

from src.push import save_device_token
from src.settings import Settings
from src.settings import load_settings
from src.settings import save_settings
from src.today import DayState
from src.today import Game
from src.today import load_today

CHECK = "check"
SOLVE = "solve"


class RemoteJobs:
    """Browser jobs asked for over HTTP, waiting for the scheduler loop to run them one at a time."""

    def __init__(self) -> None:
        self.queue: Queue[str] = Queue()
        self._unfinished: set[str] = set()
        self._lock = Lock()

    def request(self, job: str) -> None:
        with self._lock:
            if job not in self._unfinished:
                self._unfinished.add(job)
                self.queue.put(job)

    def finish(self, job: str) -> None:
        with self._lock:
            self._unfinished.discard(job)

    @property
    def current(self) -> str | None:
        with self._lock:
            return next((job for job in (SOLVE, CHECK) if job in self._unfinished), None)


def create_app(jobs: RemoteJobs) -> Flask:
    app = Flask(__name__)

    @app.get("/api/status")
    def status():
        job = jobs.current
        today = load_today()
        is_done = today.state is DayState.DONE
        return jsonify(
            date=today.date,
            state=today.state,
            checked_at=today.checked_at,
            job=job,
            mine=_describe(today.mine, reveal=True),
            solver=_describe(today.solver, reveal=is_done),
            autosolve=_describe(today.autosolve, reveal=is_done),
        )

    @app.get("/api/solver")
    def solver():
        """The solver's game with its guesses, for when the player asks to see them early."""
        today = load_today()
        return jsonify(date=today.date, solver=_describe(today.solver, reveal=True))

    @app.post("/api/check")
    def check():
        jobs.request(CHECK)
        return jsonify(job=CHECK), 202

    @app.post("/api/solve")
    def solve():
        jobs.request(SOLVE)
        return jsonify(job=SOLVE), 202

    @app.get("/api/settings")
    def settings():
        return jsonify(asdict(load_settings()))

    @app.put("/api/settings")
    def update_settings():
        try:
            updated = Settings.from_json(request.get_json())
        except (KeyError, TypeError, ValueError) as e:
            return jsonify(error=f"invalid settings: {e}"), 400
        save_settings(updated)
        return jsonify(asdict(updated))

    @app.post("/api/push-token")
    def push_token():
        body = request.get_json()
        try:
            save_device_token(body["token"])
        except (KeyError, TypeError, ValueError):
            return jsonify(error="token must be a hex string"), 400
        return jsonify(status="ok")

    return app


def _describe(game: Game | None, reveal: bool) -> dict | None:
    """Leave the guesses out unless `reveal` is set: they give away the answer."""
    if game is None:
        return None
    return {
        "solved": game.solved,
        "guess_count": len(game.guesses),
        "guesses": [asdict(guess) for guess in game.guesses] if reveal else None,
    }
