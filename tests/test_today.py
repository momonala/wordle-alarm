import json

from src import today
from src.today import DayState
from src.today import Game
from src.today import Guess
from src.today import Today
from src.today import load_today
from src.today import save_today


def test_record_survives_a_restart_on_the_same_day():
    record = load_today()
    record.set_state(DayState.IN_PROGRESS)
    record.answer = "crane"
    record.solver = Game(solved=True, guesses=[Guess("crane", ["correct"] * 5)])
    save_today(record)

    assert load_today() == record


def test_yesterdays_record_is_ignored():
    save_today(Today(date="2020-01-01", state=DayState.DONE, answer="crane"))
    assert json.loads(today.TODAY_PATH.read_text())["answer"] == "crane"

    assert load_today().state is None
    assert load_today().answer is None
