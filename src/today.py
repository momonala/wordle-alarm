"""What is known about today's puzzle, kept in one dated file that expires when the date rolls over."""

import json
import logging
from dataclasses import asdict
from dataclasses import dataclass
from datetime import UTC
from datetime import date
from datetime import datetime
from enum import Enum
from pathlib import Path

from src.solver import WordleState

logger = logging.getLogger(__name__)

TODAY_PATH = Path(__file__).parent.parent / "cache" / "today.json"


class DayState(str, Enum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    DONE = "done"


@dataclass
class Guess:
    word: str
    tiles: list[str]


@dataclass
class Game:
    solved: bool
    guesses: list[Guess]

    @classmethod
    def from_board(cls, board: WordleState, skip: int = 0) -> "Game":
        """Copy the board's guesses, leaving out the first `skip`."""
        rows = [tiles for tiles in board.guesses.values() if tiles][skip:]
        return cls(
            solved=board.solved,
            guesses=[Guess("".join(t.letter for t in row), [t.state for t in row]) for row in rows],
        )


@dataclass
class Today:
    date: str
    state: DayState | None = None
    checked_at: str | None = None
    answer: str | None = None
    mine: Game | None = None
    solver: Game | None = None
    autosolve: Game | None = None

    def set_state(self, state: DayState) -> None:
        self.state = state
        self.checked_at = datetime.now(UTC).isoformat(timespec="seconds")


def load_today() -> Today:
    """Return today's record, or an empty one if nothing has been saved today."""
    empty = Today(date=date.today().isoformat())
    try:
        saved = json.loads(TODAY_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return empty
    except (OSError, json.JSONDecodeError) as e:
        logger.error(f"Failed to read {TODAY_PATH.name}: {e}")
        return empty
    if saved["date"] != empty.date:
        return empty
    return Today(
        date=saved["date"],
        state=DayState(saved["state"]) if saved["state"] else None,
        checked_at=saved["checked_at"],
        answer=saved["answer"],
        mine=_game(saved["mine"]),
        solver=_game(saved["solver"]),
        autosolve=_game(saved["autosolve"]),
    )


def save_today(today: Today) -> None:
    """Replace the record in one step, so the web server never reads a half-written file."""
    TODAY_PATH.parent.mkdir(parents=True, exist_ok=True)
    partial = TODAY_PATH.with_suffix(".partial")
    partial.write_text(json.dumps(asdict(today)), encoding="utf-8")
    partial.replace(TODAY_PATH)


def _game(saved: dict | None) -> Game | None:
    return saved and Game(saved["solved"], [Guess(**guess) for guess in saved["guesses"]])
