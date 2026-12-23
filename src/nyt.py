"""Read today's answer and the player's game from the calls NYT's own Wordle page makes.

They are undocumented, so anything unexpected is raised as NytError.
"""

from datetime import date

import httpx

from src.auth import load_cookies
from src.solver import WordleState
from src.solver import score_board

NYT_URL = "https://www.nytimes.com/svc"
LOGIN_COOKIE = "NYT-S"


class NytError(Exception):
    pass


def fetch_today(transport: httpx.BaseTransport | None = None) -> tuple[str, WordleState]:
    """Return today's answer and the player's board. Raises NytError if NYT refuses either."""
    try:
        return _fetch_today(transport)
    except httpx.HTTPStatusError as e:
        is_refused = e.response.status_code in (401, 403)
        raise NytError("NYT login expired" if is_refused else f"NYT returned {e.response.status_code}") from e
    except httpx.HTTPError as e:
        raise NytError(f"NYT unreachable: {type(e).__name__}") from e
    except (KeyError, TypeError, ValueError) as e:
        raise NytError("NYT changed its reply") from e


def _fetch_today(transport: httpx.BaseTransport | None) -> tuple[str, WordleState]:
    login = {c["name"]: c["value"] for c in load_cookies() if c["name"] == LOGIN_COOKIE}
    with httpx.Client(base_url=NYT_URL, cookies=login, timeout=10, transport=transport) as client:
        puzzle = client.get(f"/wordle/v2/{date.today()}.json").raise_for_status().json()
        games = client.get("/games/state/wordleV2/latests", params={"puzzle_ids": puzzle["id"]})
        states = games.raise_for_status().json()["states"]
    words = [word for state in states for word in state["game_data"]["boardState"] if word]
    return puzzle["solution"], score_board(words, puzzle["solution"])
