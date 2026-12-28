import pytest
import schedule

from src import push
from src import scheduler
from src.api import RemoteJobs
from src.api import create_app
from src.nyt import NytError
from src.settings import Alarm
from src.settings import Settings
from src.today import DayState
from src.today import Game
from src.today import Guess
from src.today import load_today
from src.today import save_today

CRANE = Game(solved=True, guesses=[Guess("crane", ["correct"] * 5)])


@pytest.fixture
def jobs() -> RemoteJobs:
    return RemoteJobs()


@pytest.fixture
def client(jobs):
    return create_app(jobs).test_client()


@pytest.fixture
def runs(monkeypatch) -> list[str]:
    log: list[str] = []
    monkeypatch.setattr(scheduler, "refresh_today", lambda: log.append("check"))
    monkeypatch.setattr(scheduler, "solve_now", lambda: log.append("solve"))
    monkeypatch.setattr(scheduler, "send_push", lambda title, body="": log.append(title))
    return log


def _save(state: DayState | None) -> None:
    today = load_today()
    today.state = state
    today.answer = "crane"
    today.solver = CRANE
    save_today(today)


@pytest.mark.parametrize("state", [None, DayState.NOT_STARTED, DayState.IN_PROGRESS])
def test_status_never_contains_the_answer_before_the_puzzle_is_done(client, state):
    _save(state)

    response = client.get("/api/status")

    assert "crane" not in response.text
    assert response.json["solver"] == {"solved": True, "guess_count": 1, "guesses": None}


def test_guesses_are_revealed_once_the_puzzle_is_done(client):
    _save(DayState.DONE)

    status = client.get("/api/status").json

    assert status["state"] == "done"
    assert status["solver"]["guesses"] == [{"word": "crane", "tiles": ["correct"] * 5}]
    assert status["autosolve"] is None


def test_players_own_guesses_are_shown_mid_game(client):
    today = load_today()
    today.state = DayState.IN_PROGRESS
    today.mine = Game(solved=False, guesses=[Guess("trace", ["absent"] * 5)])
    save_today(today)

    assert client.get("/api/status").json["mine"]["guesses"] == [{"word": "trace", "tiles": ["absent"] * 5}]


def test_solver_guesses_can_be_asked_for_early(client):
    assert client.get("/api/solver").json["solver"] is None

    _save(DayState.IN_PROGRESS)

    assert client.get("/api/solver").json["solver"]["guesses"] == [
        {"word": "crane", "tiles": ["correct"] * 5}
    ]


def test_repeated_solve_requests_run_once(client, jobs, runs):
    assert client.post("/api/solve").status_code == 202
    assert client.post("/api/solve").status_code == 202
    assert client.get("/api/status").json["job"] == "solve"

    scheduler.run_remote_job(jobs, timeout=0.01)
    scheduler.run_remote_job(jobs, timeout=0.01)

    assert runs == ["solve"]
    assert client.get("/api/status").json["job"] is None


def test_solve_does_nothing_once_the_puzzle_is_done(client, jobs, runs):
    _save(DayState.DONE)
    client.post("/api/solve")

    scheduler.run_remote_job(jobs, timeout=0.01)

    assert runs == []
    assert jobs.current is None


def test_failed_job_alerts_and_can_be_requested_again(client, jobs, runs, monkeypatch):
    def solve_now():
        raise RuntimeError("browser died")

    monkeypatch.setattr(scheduler, "solve_now", solve_now)
    client.post("/api/solve")

    scheduler.run_remote_job(jobs, timeout=0.01)

    assert runs == ["Wordle solve_now failed"]
    assert jobs.current is None


def test_failed_check_is_silent_because_the_app_shows_it(client, jobs, runs, monkeypatch):
    def refresh_today():
        raise NytError("NYT login expired")

    monkeypatch.setattr(scheduler, "refresh_today", refresh_today)
    client.post("/api/check")

    scheduler.run_remote_job(jobs, timeout=0.01)

    assert runs == []
    assert jobs.current is None


def test_settings_are_saved_only_if_complete_and_valid(client):
    defaults = client.get("/api/settings").json
    assert [r["time"] for r in defaults["reminders"]] == ["10:00", "17:00", "20:00", "22:30"]
    assert defaults["auto_solve"] == {"time": "23:30", "enabled": True}
    changed = defaults | {"quiet_once_played": False, "auto_solve": {"time": "21:15", "enabled": False}}

    assert client.put("/api/settings", json=changed).status_code == 200
    for invalid in (
        {},
        changed | {"auto_solve": {"time": "25:00", "enabled": True}},
        changed | {"practice_enabled": "no"},
        changed | {"reminders": []},
    ):
        assert client.put("/api/settings", json=invalid).status_code == 400

    assert client.get("/api/settings").json == changed


def test_only_enabled_alarms_are_scheduled():
    settings = Settings(auto_solve=Alarm("21:15"), practice_enabled=False)
    settings.reminders[0].enabled = False

    scheduler.schedule_jobs(settings)

    assert sorted(str(job.at_time) for job in schedule.get_jobs()) == [
        "17:00:00",
        "20:00:00",
        "21:15:00",
        "22:30:00",
    ]
    schedule.clear()


def test_push_token_is_saved_only_if_hex(client):
    assert client.post("/api/push-token", json={"token": "ab12"}).status_code == 200
    assert client.post("/api/push-token", json={"token": "../x"}).status_code == 400
    assert client.post("/api/push-token", json={}).status_code == 400

    assert push.DEVICE_TOKEN_PATH.read_text() == "ab12"
