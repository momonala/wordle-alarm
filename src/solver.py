import logging
from dataclasses import dataclass
from dataclasses import field
from enum import Enum
from pathlib import Path
from time import sleep

import pandas as pd
from bs4 import BeautifulSoup

from src.page_utils import dismiss_cookie_banner

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

# Get path relative to project root (parent of src/)
PROJECT_ROOT = Path(__file__).parent.parent
WORDLE_WORDS = pd.read_csv(PROJECT_ROOT / "wordle-answers.csv")

MAX_GUESSES = 6
# Our word list is wider than the list NYT accepts, so a guess can be rejected without
# landing on the board. Cap total attempts so that can never loop forever.
MAX_ATTEMPTS = MAX_GUESSES + 2


class GameMode(Enum):
    """Enum for Wordle game modes."""

    PLAY = "Play"
    CONTINUE = "Continue"


class GuessNumber(Enum):
    """Enum for Wordle guess numbers."""

    FIRST = 1
    SECOND = 2
    THIRD = 3
    FOURTH = 4
    FIFTH = 5
    SIXTH = 6


@dataclass
class Tile:
    pos: int
    letter: str
    state: str


@dataclass
class WordleState:
    """Represents the state of a Wordle game."""

    guesses: dict[GuessNumber, list[Tile] | None] = field(
        default_factory=lambda: {num: None for num in GuessNumber}
    )

    def get_guess(self, guess_num: GuessNumber) -> list[Tile] | None:
        """Get the tiles for a specific guess number."""
        return self.guesses[guess_num]

    def set_guess(self, guess_num: GuessNumber, tiles: list[Tile] | None) -> None:
        """Set the tiles for a specific guess number."""
        self.guesses[guess_num] = tiles

    @property
    def solved(self) -> bool:
        """Check if the game is solved (any guess has all correct tiles)."""
        return any(
            guess is not None and all(tile.state == "correct" for tile in guess)
            for guess in self.guesses.values()
        )

    @property
    def unsolved(self) -> bool:
        """Check if the game is unsolved (no guess has all correct tiles)."""
        return not self.solved

    @property
    def num_guesses(self) -> int:
        """Get the number of guesses made."""
        return len([g for g in self.guesses.values() if g is not None])

    @property
    def max_guesses_reached(self) -> bool:
        """Check if maximum guesses (6) have been reached."""
        return self.num_guesses >= 6

    def guess_words(self) -> list[str]:
        """Return guessed words in order (1..6)."""
        return [
            "".join(t.letter for t in self.guesses[GuessNumber(n)])
            for n in range(1, 7)
            if self.guesses[GuessNumber(n)] is not None
        ]


def guess_word(page, word: str):
    for char in word:
        page.keyboard.type(char, delay=100)
    page.keyboard.press("Enter")
    sleep(2)


def parse_wordle_tiles(html: str, wordle_state: WordleState) -> WordleState:
    soup = BeautifulSoup(html, "html.parser")
    rows = soup.find_all("div", {"class": "Row-module_row__pwpBq"})

    for idx, row in enumerate(rows):
        tiles = row.find_all("div", {"data-testid": "tile"})
        guess = []
        for i, tile in enumerate(tiles):
            letter = tile.text.lower()
            state = tile.get("data-state")
            if state and state != "empty":
                tile = Tile(pos=i + 1, letter=letter, state=state)
                guess.append(tile)
        if guess:
            wordle_state.set_guess(GuessNumber(idx + 1), guess)

    return wordle_state


def filter_possible_words(wordle_state: WordleState) -> list[str]:
    """Filter possible words based on all guesses in the WordleState."""
    # Collect all guesses
    guesses = [wordle_state.get_guess(num) for num in GuessNumber]

    # If no guesses have been made, return all words
    if not any(guesses):
        return WORDLE_WORDS

    correct_pos = {}
    present_letters = set()
    absent_letters = set()
    wrong_pos = {}
    guessed_words = set()

    # Process each guess
    for guess in guesses:
        if not guess:
            continue

        # Collect the guessed word
        guessed_word = "".join(tile.letter for tile in guess)
        guessed_words.add(guessed_word)

        for tile in guess:
            letter, pos, state = tile.letter, tile.pos - 1, tile.state
            if state == "correct":
                correct_pos[pos] = letter
            elif state == "present":
                present_letters.add(letter)
                wrong_pos.setdefault(letter, set()).add(pos)
            elif state == "absent":
                absent_letters.add(letter)

    def is_valid(word: str) -> bool:
        # Skip words that have already been guessed
        if word in guessed_words:
            return False

        # Check correct positions
        for pos, letter in correct_pos.items():
            if word[pos] != letter:
                return False

        # Check present letters and their wrong positions
        for letter, bad_positions in wrong_pos.items():
            if letter not in word:
                return False
            if any(word[pos] == letter for pos in bad_positions):
                return False

        # Check that all present letters are in the word
        if not present_letters.issubset(set(word)):
            return False

        # Check absent letters
        for letter in absent_letters:
            if letter in word and letter not in present_letters and letter not in correct_pos.values():
                return False

        return True

    # Filter words and sort by frequency
    valid_words = WORDLE_WORDS[WORDLE_WORDS["word"].apply(is_valid)]
    return valid_words.sort_values("frequency", ascending=False)


class WordleSolveError(RuntimeError):
    """Raised when the solver cannot finish the puzzle, carrying the partial game state."""

    def __init__(self, message: str, state: WordleState, answer: str | None = None):
        super().__init__(message)
        self.state = state
        self.answer = answer


def extract_revealed_answer(page) -> str | None:
    """Scrape the answer NYT reveals in a toast once the game is lost.

    Returns None if the toast is absent or does not hold a plain 5-letter word.
    """
    try:
        toasts = page.locator('[class*="Toast-module_toast"]')
        for i in range(toasts.count()):
            text = toasts.nth(i).inner_text().strip()
            if len(text) == 5 and text.isalpha():
                return text.lower()
    except Exception as e:
        logger.warning(f"Failed to read revealed answer: {e}")
    return None


def solve_wordle(page, mode: GameMode, known_answer: str | None = None) -> WordleState:
    """Play out today's puzzle.

    If `known_answer` is given (from an earlier run that already saw the answer) it is
    played as the first guess. Should it turn out to be wrong — a stale cache, or NYT
    rejecting it — solving falls back to deriving guesses normally.
    """
    if dismiss_cookie_banner(page):
        page.get_by_test_id(mode.value).click()
        close_button = page.get_by_role("button", name="Close")
        ad_continue_button = page.get_by_role("button", name="Continue to Wordle")
        close_button.or_(ad_continue_button).first.wait_for()
        if ad_continue_button.is_visible():
            ad_continue_button.click()
        close_button.click()
        page.wait_for_timeout(2000)
        if close_button.is_visible():
            # NYT sometimes reopens the How To Play modal right after it is closed
            close_button.click()
            page.wait_for_timeout(1000)

    wordle_state = WordleState()

    if mode == GameMode.CONTINUE:
        # Pick up whatever has already been played today
        wordle_state = parse_wordle_tiles(page.content(), wordle_state)
        logger.debug("Parsed existing game state")
        logger.debug(wordle_state)
    elif not known_answer:
        # Open with "trace" — pointless when the answer is already known
        first_guess = "trace"
        guess_word(page, first_guess)
        wordle_state = parse_wordle_tiles(page.content(), wordle_state)
        logger.debug(f"First guess: {first_guess}")
        logger.debug(wordle_state)

    # Continue guessing until we win or run out of guesses
    answer_tried = False
    attempts = 0
    while not wordle_state.max_guesses_reached and attempts < MAX_ATTEMPTS:
        attempts += 1
        guess_num = wordle_state.num_guesses + 1
        if known_answer and not answer_tried:
            # Take the free win; only worth one attempt in case the answer is stale
            next_guess = known_answer
            answer_tried = True
            logger.debug(f"Guess {guess_num}: {next_guess} (cached answer)")
        else:
            filtered_words = filter_possible_words(wordle_state)
            logger.debug(f"Filtered {len(filtered_words)} words")

            if len(filtered_words) == 0:
                logger.error("No valid words found!")
                raise WordleSolveError("No valid words found!", wordle_state, extract_revealed_answer(page))

            next_guess = filtered_words.iloc[0]["word"]
            logger.debug(f"Guess {guess_num}: {next_guess}")

        guesses_before = wordle_state.num_guesses
        guess_word(page, next_guess)

        wordle_state = parse_wordle_tiles(page.content(), wordle_state)
        logger.debug(wordle_state)

        if wordle_state.num_guesses == guesses_before:
            logger.warning(f"Guess '{next_guess}' was rejected by NYT — not counted as a guess")

        if wordle_state.solved:
            logger.debug(f"Won in {wordle_state.num_guesses} guesses!")
            return wordle_state

    raise WordleSolveError("Failed to solve Wordle in 6 guesses", wordle_state, extract_revealed_answer(page))


def solve_wordle_for_target(target_word: str, first_guess: str = "trace") -> WordleState:
    """Solve Wordle for a specific target word and return the complete WordleState.

    Args:
        target_word: The 5-letter target word to solve for
        first_guess: The first word to guess (default: "trace")

    Returns:
        WordleState with all guesses and their results

    Raises:
        ValueError: If target_word is not 5 letters
        RuntimeError: If unable to solve in 6 guesses
    """
    if len(target_word) != 5:
        raise ValueError(f"Target word must be 5 letters, got {len(target_word)}")

    target_word = target_word.lower()
    wordle_state = WordleState()

    # Make first guess
    first_tiles = _evaluate_guess(first_guess, target_word)
    wordle_state.set_guess(GuessNumber.FIRST, first_tiles)

    # Continue guessing until we win or run out of guesses
    for guess_num in range(2, 7):
        filtered_words = filter_possible_words(wordle_state)

        if len(filtered_words) == 0:
            logger.warning("No valid words found!")
            return wordle_state

        next_guess = filtered_words.iloc[0]["word"]
        next_tiles = _evaluate_guess(next_guess, target_word)
        wordle_state.set_guess(GuessNumber(guess_num), next_tiles)

        # Check if we won
        if all(tile.state == "correct" for tile in next_tiles):
            logger.debug(f"🥳 Solved '{target_word}' in {guess_num} guesses!")
            return wordle_state

    logger.warning(f"😭 Failed to solve '{target_word}' in 6 guesses")
    return wordle_state


def _evaluate_guess(guess: str, target: str) -> list[Tile]:
    """Evaluate a guess against a target word and return the tile states.

    Args:
        guess: The 5-letter word being guessed
        target: The 5-letter target word

    Returns:
        List of Tile objects representing the guess result
    """
    tiles = []
    target_letters = list(target)
    guess_letters = list(guess)

    # First pass: mark correct letters
    for i, (guess_letter, target_letter) in enumerate(zip(guess_letters, target_letters, strict=True)):
        if guess_letter == target_letter:
            tiles.append(Tile(pos=i + 1, letter=guess_letter, state="correct"))
            target_letters[i] = None  # Mark as used
        else:
            tiles.append(Tile(pos=i + 1, letter=guess_letter, state="absent"))

    # Second pass: mark present letters (but not in correct position)
    for tile in tiles:
        if tile.state == "absent":
            guess_letter = tile.letter
            if guess_letter in target_letters:
                tile.state = "present"
                # Remove the first occurrence from target_letters
                target_letters[target_letters.index(guess_letter)] = None

    return tiles
