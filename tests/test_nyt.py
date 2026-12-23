from datetime import date

import httpx
import pytest

from src import nyt
from src.nyt import NytError
from src.nyt import fetch_today

BOARD = ["trace", "globe", "", "", "", ""]


def _game(board: list[str]) -> dict:
    return {"states": [{"game_data": {"boardState": board, "currentRowIndex": 2, "status": "IN_PROGRESS"}}]}


@pytest.fixture(autouse=True)
def cookies(monkeypatch):
    saved = [{"name": "NYT-S", "value": "login"}, {"name": "tracking", "value": "private"}]
    monkeypatch.setattr(nyt, "load_cookies", lambda: saved)


def _serve(game: httpx.Response, requests: list[httpx.Request] | None = None) -> httpx.MockTransport:
    def respond(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(request)
        if "/wordle/v2/" in request.url.path:
            return httpx.Response(200, json={"id": 2039, "solution": "hedge"})
        return game

    return httpx.MockTransport(respond)


def test_reads_the_answer_and_the_players_scored_guesses():
    requests: list[httpx.Request] = []

    answer, board = fetch_today(_serve(httpx.Response(200, json=_game(BOARD)), requests))

    assert answer == "hedge"
    assert board.guess_words() == ["trace", "globe"]
    assert [t.state for t in list(board.guesses.values())[1]] == [
        "present",
        "absent",
        "absent",
        "absent",
        "correct",
    ]
    assert [str(r.url) for r in requests] == [
        f"https://www.nytimes.com/svc/wordle/v2/{date.today()}.json",
        "https://www.nytimes.com/svc/games/state/wordleV2/latests?puzzle_ids=2039",
    ]
    assert requests[1].headers["cookie"] == "NYT-S=login"


def test_unplayed_puzzle_has_no_guesses():
    _, board = fetch_today(_serve(httpx.Response(200, json={"states": []})))

    assert board.num_guesses == 0


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(403, json={"error": "forbidden"}), "NYT login expired"),
        (httpx.Response(500), "NYT returned 500"),
        (httpx.Response(200, json={"renamed": []}), "NYT changed its reply"),
        (httpx.Response(200, text="<html>"), "NYT changed its reply"),
    ],
)
def test_anything_unexpected_is_an_error_not_an_unplayed_game(response, message):
    with pytest.raises(NytError, match=message):
        fetch_today(_serve(response))
