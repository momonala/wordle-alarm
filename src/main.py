import logging
import os
import shutil
from contextlib import contextmanager
from enum import Enum
from pathlib import Path

import typer
from playwright.sync_api import sync_playwright

from src.auth import load_cookies
from src.nyt import NytError
from src.nyt import fetch_today
from src.push import send_push
from src.settings import load_settings
from src.solver import GameMode
from src.solver import WordleSolveError
from src.solver import WordleState
from src.solver import open_board
from src.solver import score_board
from src.solver import solve_wordle
from src.solver import solver_path
from src.today import DayState
from src.today import Game
from src.today import Today
from src.today import load_today
from src.today import save_today

logger = logging.getLogger(__name__)

# Get path relative to project root (parent of src/)
PROJECT_ROOT = Path(__file__).parent.parent

WORDLE_URL = "https://www.nytimes.com/games/wordle/index.html"
WAIT_FOR_LOAD_TIME_MS = 3000
WAIT_FOR_LOAD_TIME_MS_LONG = 10000
RAM_TMP_DIR = Path("/dev/shm")
PLAYWRIGHT_TMP_PATTERNS = ("playwright_chromiumdev_profile-*", "playwright-artifacts-*")


class RunMode(str, Enum):
    REAL = "real"
    TEST = "test"


def configure_logging(mode: RunMode) -> None:
    level = logging.DEBUG if mode == RunMode.TEST else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s - %(levelname)s - %(message)s",
        force=True,
    )


def use_ram_for_browser_temp_files(ram_dir: Path = RAM_TMP_DIR) -> None:
    """Point Playwright's temp profile at a RAM-backed dir, clearing any left by a killed run."""
    if not ram_dir.is_dir():
        return
    for pattern in PLAYWRIGHT_TMP_PATTERNS:
        for leftover in ram_dir.glob(pattern):
            shutil.rmtree(leftover, ignore_errors=True)
    os.environ["TMPDIR"] = str(ram_dir)


@contextmanager
def playwright_context(mode: RunMode = RunMode.REAL):
    use_ram_for_browser_temp_files()
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=mode != RunMode.TEST,
            args=["--disable-gpu", "--disable-extensions"],
        )
        try:
            yield browser
        finally:
            browser.close()


def dump_page_content_to_file(page) -> None:
    """Dump page content to a specified file."""
    page_content = page.content()
    dump_path = PROJECT_ROOT / "tmp" / "wordle_page_dump.html"
    dump_path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(dump_path), "w", encoding="utf-8") as file:
        file.write(page_content)
    logger.debug("Page content dumped to tmp/wordle_page_dump.html")


def refresh_today() -> Today:
    """Look up the answer and the player's game, and work out how the solver would play on."""
    answer, board = fetch_today()
    words = board.guess_words()
    played = [] if board.is_over else words
    path = played + solver_path(played, answer)

    today = load_today()
    today.answer = answer
    today.mine = today.mine if today.autosolve else Game.from_board(board)
    today.solver = Game.from_board(score_board(path, answer), skip=len(played))
    if board.is_over:
        today.set_state(DayState.DONE)
    else:
        today.set_state(DayState.IN_PROGRESS if words else DayState.NOT_STARTED)
    save_today(today)
    return today


def _read_state_or_alert() -> DayState | None:
    try:
        return refresh_today().state
    except NytError as e:
        logger.error(f"Failed to read today's game: {e}")
        send_push("Wordle check failed", str(e))
        return None


def check_wordle_status() -> None:
    """The timed reminder: nag about an unfinished puzzle."""
    state = _read_state_or_alert()
    if state not in (None, DayState.DONE):
        send_push("Wordle not finished" if state is DayState.IN_PROGRESS else "Wordle not played")


def auto_solve(mode: RunMode = RunMode.REAL) -> None:
    """The timed solve: finish the puzzle, even if today's game can't be read."""
    if _read_state_or_alert() is not DayState.DONE:
        solve_in_browser(mode)


def solve_now(mode: RunMode = RunMode.REAL) -> None:
    """Finish today's puzzle now, unless it is already done."""
    if refresh_today().state is not DayState.DONE:
        solve_in_browser(mode)


def solve_in_browser(mode: RunMode = RunMode.REAL) -> None:
    """Finish the puzzle on the player's account, and push the outcome once NYT has saved it."""
    known_answer = load_today().answer
    with playwright_context(mode) as browser:
        context = browser.new_context()
        try:
            context.add_cookies(load_cookies())
            page = context.new_page()
            page.goto(WORDLE_URL, timeout=WAIT_FOR_LOAD_TIME_MS_LONG)
            page.wait_for_timeout(10000)

            game_mode = offered_game_mode(page)
            if game_mode is None:
                logger.info("NYT offers no game to play, so today's is already finished")
                return
            open_board(page, game_mode)
            try:
                board = solve_wordle(page, game_mode, known_answer=known_answer)
            except WordleSolveError as e:
                logger.error(f"Wordle solve failed: {e}")
                board = e.state
            page.wait_for_timeout(WAIT_FOR_LOAD_TIME_MS)
        finally:
            context.close()
    _report_solve(board)


def offered_game_mode(page) -> GameMode | None:
    """Read which start button the Wordle landing page shows; a finished game has neither."""
    return next((mode for mode in GameMode if page.get_by_test_id(mode.value).count()), None)


def _report_solve(board: WordleState) -> None:
    today = load_today()
    today.autosolve = Game.from_board(board)
    save_today(today)

    score = f"{board.num_guesses if board.solved else 'X'}/6"
    try:
        is_saved = refresh_today().state is DayState.DONE
    except NytError as e:
        logger.error(f"Failed to confirm the solve: {e}")
        is_saved = False
    if not board.is_over:
        send_push("Wordle auto-solve got stuck", f"{board.num_guesses}/6")
    elif not is_saved:
        send_push("Wordle solve not confirmed by NYT", score)
    else:
        send_push("Wordle solved" if board.solved else "Wordle lost", score)


def rehearse_solve(mode: RunMode = RunMode.REAL) -> None:
    """Play a throwaway game without cookies, to prove the browser solver still works."""
    with playwright_context(mode) as browser:
        context = browser.new_context()
        try:
            page = context.new_page()
            page.goto(WORDLE_URL, timeout=WAIT_FOR_LOAD_TIME_MS_LONG)
            page.wait_for_timeout(10000)
            open_board(page, GameMode.PLAY)
            try:
                board = solve_wordle(page, GameMode.PLAY)
            except WordleSolveError as e:
                logger.error(f"Practice game failed: {e}")
                board = e.state
        finally:
            context.close()
    if board.solved and load_settings().quiet_once_played and _has_played():
        return
    send_push("Wordle practice game", f"{board.num_guesses if board.solved else 'X'}/6")


def _has_played() -> bool:
    if load_today().state is DayState.DONE:
        return True
    try:
        return refresh_today().state is DayState.DONE
    except NytError as e:
        logger.error(f"Failed to read today's game: {e}")
        return False


def main_cli(
    mode: RunMode = typer.Option(
        RunMode.REAL,
        "--mode",
        "-m",
        help="test: debug logging and visible browser; real: production defaults.",
        case_sensitive=False,
        show_default=True,
    ),
) -> None:
    """Check today's Wordle status."""
    configure_logging(mode)
    check_wordle_status()


def main() -> None:
    typer.run(main_cli)


if __name__ == "__main__":
    main()
