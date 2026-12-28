"""The alarm schedule, as edited from Hub."""

import json
import logging
import re
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

logger = logging.getLogger(__name__)

SETTINGS_PATH = Path(__file__).parent.parent / "data" / "settings.json"
REMINDER_TIMES = ("10:00", "17:00", "20:00", "22:30")


@dataclass
class Alarm:
    time: str
    enabled: bool = True

    def __post_init__(self) -> None:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", self.time):
            raise ValueError(f"not a time: {self.time}")
        _require_bool(self.enabled)


@dataclass
class Settings:
    reminders: list[Alarm] = field(default_factory=lambda: [Alarm(time) for time in REMINDER_TIMES])
    auto_solve: Alarm = field(default_factory=lambda: Alarm("23:30"))
    practice_enabled: bool = True
    quiet_once_played: bool = True

    def __post_init__(self) -> None:
        if len(self.reminders) != len(REMINDER_TIMES):
            raise ValueError(f"expected {len(REMINDER_TIMES)} reminders")
        _require_bool(self.practice_enabled)
        _require_bool(self.quiet_once_played)

    @classmethod
    def from_json(cls, saved: dict) -> "Settings":
        """Raise ValueError, KeyError or TypeError unless `saved` is a complete set of settings."""
        return cls(
            reminders=[Alarm(**reminder) for reminder in saved["reminders"]],
            auto_solve=Alarm(**saved["auto_solve"]),
            practice_enabled=saved["practice_enabled"],
            quiet_once_played=saved["quiet_once_played"],
        )


def load_settings() -> Settings:
    """Return the saved settings, or the defaults if none are saved."""
    try:
        return Settings.from_json(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return Settings()
    except (OSError, ValueError, KeyError, TypeError) as e:
        logger.error(f"Failed to read {SETTINGS_PATH.name}: {e}")
        return Settings()


def save_settings(settings: Settings) -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    partial = SETTINGS_PATH.with_suffix(".partial")
    partial.write_text(json.dumps(asdict(settings)), encoding="utf-8")
    partial.replace(SETTINGS_PATH)


def _require_bool(value: object) -> None:
    if not isinstance(value, bool):
        raise ValueError(f"not a boolean: {value!r}")
