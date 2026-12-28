import pytest

from src import main
from src.nyt import NytError
from src.settings import Settings
from src.settings import save_settings
from src.solver import GameMode
from src.solver import WordleSolveError
from src.solver import WordleState
from src.solver import score_board
from src.today import DayState
from src.today import load_today
from src.today import save_today

ANSWER = "hedge"


class FakePage:
    def __init__(self, button: GameMode | None):
        self._button = button

    def get_by_test_id(self, test_id: str) -> "FakePage":
        self._asked = test_id
        return self

    def count(self) -> int:
        return int(self._button is not None and self._asked == self._button.value)

    def goto(self, url, timeout):
        pass

    def wait_for_timeout(self, ms):
        pass


class FakeContext:
    def __init__(self, page: FakePage):
        self._page = page
        self.closed = False

    def new_page(self) -> FakePage:
        return self._page

    def add_cookies(self, cookies):
        pass

    def close(self):
        self.closed = True


class FakeNyt:
    """The player's account: guesses made in the browser show up in the next API read, as on NYT."""

    def __init__(self, words: list[str]):
        self.words = words
        self.solver_plays = [ANSWER]
        self.error: NytError | None = None
        self.saves = True
        self.solves: list[tuple] = []
        self.context = FakeContext(FakePage(None))

    def fetch_today(self) -> tuple[str, WordleState]:
        if self.error:
            raise self.error
        return ANSWER, score_board(self.words, ANSWER)

    def new_context(self) -> FakeContext:
        is_over = score_board(self.words, ANSWER).is_over
        button = None if is_over else GameMode.CONTINUE if self.words else GameMode.PLAY
        self.context = FakeContext(FakePage(button))
        return self.context

    def solve_wordle(self, page, mode, known_answer=None) -> WordleState:
        self.solves.append((mode, known_answer))
        board = score_board(self.words + self.solver_plays, ANSWER)
        if self.saves:
            self.words = board.guess_words()
        if not board.solved:
            raise WordleSolveError("failed", board)
        return board


@pytest.fixture
def pushes(monkeypatch) -> list[tuple[str, str]]:
    log: list[tuple[str, str]] = []
    monkeypatch.setattr(main, "send_push", lambda title, body="": log.append((title, body)))
    return log


@pytest.fixture
def account(monkeypatch, pushes):
    def _open(words: list[str]) -> FakeNyt:
        nyt = FakeNyt(words)

        class _Browser:
            def __init__(self, mode):
                pass

            def __enter__(self):
                return nyt

            def __exit__(self, *exc):
                return False

        monkeypatch.setattr(main, "playwright_context", _Browser)
        monkeypatch.setattr(main, "load_cookies", lambda: [])
        monkeypatch.setattr(main, "open_board", lambda page, mode: None)
        monkeypatch.setattr(main, "fetch_today", nyt.fetch_today)
        monkeypatch.setattr(main, "solve_wordle", nyt.solve_wordle)
        return nyt

    return _open


def _words(game) -> list[str]:
    return [guess.word for guess in game.guesses]


@pytest.mark.parametrize(
    ("words", "state", "solver"),
    [
        ([], DayState.NOT_STARTED, ["trace", "while", "house", "hedge"]),
        (["trace", "spine", "globe"], DayState.IN_PROGRESS, ["judge", "hedge"]),
        (["trace", "spine", "globe", "hedge"], DayState.DONE, ["trace", "while", "house", "hedge"]),
        (["brick"] * 6, DayState.DONE, ["trace", "while", "house", "hedge"]),
    ],
)
def test_solver_plays_on_from_an_unfinished_game_and_from_scratch_otherwise(
    account, pushes, words, state, solver
):
    account(words)

    main.refresh_today()

    today = load_today()
    assert today.state is state
    assert _words(today.mine) == words
    assert _words(today.solver) == solver
    assert pushes == []


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        ([], [("Wordle not played", "")]),
        (["trace"], [("Wordle not finished", "")]),
        ([ANSWER], []),
    ],
)
def test_reminder_alerts_only_while_the_puzzle_is_unfinished(account, pushes, words, expected):
    nyt = account(words)

    main.check_wordle_status()

    assert pushes == expected
    assert nyt.solves == []


@pytest.mark.parametrize(
    ("words", "expected"),
    [([], [("Wordle solved", "1/6")]), (["trace"], [("Wordle solved", "2/6")]), ([ANSWER], [])],
)
def test_auto_solve_finishes_only_an_unfinished_puzzle(account, pushes, words, expected):
    account(words)

    main.auto_solve()

    assert pushes == expected


def test_remote_solve_passes_the_known_answer_at_any_hour(account, pushes):
    nyt = account(["trace"])

    main.solve_now()

    assert nyt.solves == [(GameMode.CONTINUE, ANSWER)]
    assert pushes == [("Wordle solved", "2/6")]
    today = load_today()
    assert today.state is DayState.DONE
    assert _words(today.mine) == ["trace"]
    assert _words(today.autosolve) == ["trace", "hedge"]


def test_remote_solve_leaves_a_finished_game_alone(account, pushes):
    nyt = account([ANSWER])

    main.solve_now()

    assert (nyt.solves, pushes) == ([], [])


def test_streak_is_still_saved_by_auto_solve_when_the_api_fails(account, pushes):
    nyt = account([])
    nyt.error = NytError("NYT changed its reply")

    main.auto_solve()

    assert len(nyt.solves) == 1
    assert pushes == [
        ("Wordle check failed", "NYT changed its reply"),
        ("Wordle solve not confirmed by NYT", "1/6"),
    ]


def test_solve_nyt_did_not_save_is_not_reported_as_solved(account, pushes):
    nyt = account([])
    nyt.saves = False

    main.solve_now()

    assert pushes == [("Wordle solve not confirmed by NYT", "1/6")]
    assert load_today().state is DayState.NOT_STARTED


@pytest.mark.parametrize(
    ("plays", "state", "push"),
    [
        (["brick"] * 6, DayState.DONE, ("Wordle lost", "X/6")),
        (["brick"] * 3, DayState.IN_PROGRESS, ("Wordle auto-solve got stuck", "3/6")),
    ],
)
def test_failed_solve_is_done_only_when_guesses_run_out(account, pushes, plays, state, push):
    account([]).solver_plays = plays

    main.solve_now()

    assert pushes == [push]
    assert load_today().state is state


def test_rehearsal_reports_its_score_without_recording_a_solve(account, pushes):
    nyt = account([])
    nyt.solver_plays = ["trace", ANSWER]
    nyt.saves = False

    main.rehearse_solve()

    assert pushes == [("Wordle practice game", "2/6")]
    assert load_today().autosolve is None


@pytest.mark.parametrize(
    ("played", "quiet", "solves", "count"),
    [(True, True, True, 0), (True, False, True, 1), (False, True, True, 1), (True, True, False, 1)],
)
def test_practice_result_is_quiet_once_played_unless_it_failed(account, pushes, played, quiet, solves, count):
    save_settings(Settings(quiet_once_played=quiet))
    if played:
        today = load_today()
        today.state = DayState.DONE
        save_today(today)
    nyt = account([])
    nyt.solver_plays = ["trace", ANSWER] if solves else ["brick"] * 5
    nyt.saves = False

    main.rehearse_solve()

    assert len(pushes) == count


def test_browser_context_closes_when_a_step_raises(monkeypatch, account):
    nyt = account([])

    def broken(page, mode):
        raise RuntimeError("dialog broke")

    monkeypatch.setattr(main, "open_board", broken)

    with pytest.raises(RuntimeError, match="dialog broke"):
        main.solve_now()
    assert nyt.context.closed
