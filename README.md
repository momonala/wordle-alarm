# Wordle Alarm

[![CI](https://github.com/momonala/wordle-alarm/actions/workflows/ci.yml/badge.svg)](https://github.com/momonala/wordle-alarm/actions/workflows/ci.yml)

Automated NYT Wordle checker that pushes alerts to the Hub iOS app if you haven't played, and auto-solves the puzzle late at night or on request.

## Prerequisites

- Python 3.12
- uv (Python package manager)
- Chromium (installed via Playwright)
- An Apple push (APNs) key: `.p8` file, key ID and team ID
- NYT Wordle cookies (for authenticated session)

## Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/momonala/wordle-alarm.git
   cd wordle-alarm
   ```

2. Install dependencies:
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   uv sync
   ```

3. Install Playwright browsers:
   ```bash
   uv run playwright install chromium
   uv run playwright install-deps
   ```

4. Copy `.env.example` to `.env` and fill in your credentials:
   ```
   APNS_KEY="-----BEGIN PRIVATE KEY-----
   ...
   -----END PRIVATE KEY-----"
   APNS_KEY_ID=your-key-id
   APNS_TEAM_ID=your-team-id
   ```

5. Export NYT cookies to `secrets/cookies.json`:
   - Log into nytimes.com/games/wordle
   - Use a browser extension to export cookies as JSON
   - Save to `secrets/cookies.json`

   Required cookie format:
   ```json
   [
     {
       "name": "cookie-name",
       "value": "cookie-value",
       "domain": ".nytimes.com",
       "path": "/",
       "sameSite": "Lax",
       "secure": true,
       "httpOnly": false,
       "expirationDate": 1234567890
     }
   ]
   ```

## Running

**Manual check:**
```bash
uv run main
```

**Scheduled daemon:**
```bash
uv run src/scheduler.py
```

By default, reminders run daily at 10:00, 17:00, 20:00 and 22:30, auto-solve at 23:30, and a practice game on Mondays at 10:05. Hub's Wordle settings can turn each one off and change the reminder and auto-solve times, which are in the server's local time. Changes apply without a restart.

### How checks and solves work

- **Checks** read today's answer and your guesses from the calls NYT's own Wordle page makes. They are undocumented, so any unexpected reply raises an alert.
- **Solves** play your real game in a browser, so NYT saves the game and streak itself. They play the solver's own guesses, and use the known answer only on the sixth guess or if the solver gets stuck. "Solved" is only reported once NYT confirms it.
- **Auto-solve** finishes an unfinished puzzle, even if the check failed.
- **The practice game** plays without your login, to show that the browser solver still works. With "Quiet once played" on, it only alerts after you've finished today's puzzle if it fails.

## HTTP API

The scheduler also serves an API for Hub on port 5011. It has no login of its own: it listens on
localhost only and relies on Cloudflare Access in front of `wordle-alarm.mnalavadi.org`.

| Endpoint | Description |
|----------|-------------|
| `GET /api/status` | Today's state, last check time, running job, and three games: `mine` (your guesses), `solver` (how the solver would play on from them, or from scratch if you haven't started or have finished) and `autosolve` (the game if the alarm finished it). The last two have `null` guesses until the puzzle is finished, because they give away the answer |
| `GET /api/solver` | The `solver` game with its guesses, even before the puzzle is finished |
| `POST /api/check` | Look up today's state now, without alerting |
| `POST /api/solve` | Finish today's puzzle now; does nothing if it is already done |
| `GET /api/settings` | `reminders` (four of `{time, enabled}`), `auto_solve` (`{time, enabled}`), `practice_enabled` and `quiet_once_played` |
| `PUT /api/settings` | Replace all the settings, in the same shape; `400` if anything is missing or invalid |
| `POST /api/push-token` | Store the phone's push token (`{"token": "<hex>"}`) |

Checks and solves return `202` and run in the scheduler loop, so only one browser is ever open.

Pushes use Apple's sandbox host because Hub is development-signed. A failed push is only logged.

## Project Structure

```
wordle-alarm/
├── src/
│   ├── main.py               # Entry point, Wordle status checker
│   ├── solver.py             # Auto-solver algorithm and game state
│   ├── scheduler.py          # Cron-like scheduler daemon
│   ├── api.py                # HTTP API for Hub, and the queue of requested jobs
│   ├── nyt.py                # Reads the answer and your game from NYT
│   ├── today.py              # Today's state, answer and games
│   ├── settings.py           # The alarm schedule edited from Hub
│   ├── push.py               # Push notifications through APNs
│   ├── auth.py               # Cookie loading/formatting for Playwright
│   ├── page_utils.py         # Cookie-banner dismissal and other page helpers
│   ├── config.py             # Non-secret config from pyproject.toml [tool.config]
│   └── env.py                # Loads the APNs key from .env
├── .env.example              # Stub credentials used in CI; copy to .env (gitignored)
├── wordle-answers.csv        # Word list with frequency scores
├── pyproject.toml            # Project dependencies
├── secrets/
│   └── cookies.json          # NYT session cookies (gitignored)
├── install/
│   ├── install.sh            # Linux setup script
│   └── projects_wordle-alarm.service  # systemd unit file
├── cache/                    # Today's record (gitignored)
├── data/                     # Phone's push token and settings (gitignored)
└── tmp/                      # Debug dumps (HTML pages)
```

## Architecture

```mermaid
flowchart LR
    subgraph External
        NYT[NYT Wordle]
        APNs[Apple push]
        Hub[Hub iOS app]
    end
    subgraph Storage
        CSV[(wordle-answers.csv)]
        Cookies[cookies.json]
        Today[(today.json)]
    end
    subgraph App
        Scheduler[src/scheduler.py]
        API[src/api.py]
        Main[src/main.py]
        Solver[src/solver.py]
    end

    Scheduler -->|scheduled checks| Main
    Cookies -->|auth| Main
    Hub -->|status, check, solve| API
    API -->|queued jobs| Scheduler
    Main -->|state, answer, games| Today
    Today -->|known answer| Main
    Today --> API
    Main -->|read answer and guesses| NYT
    Main -->|solve in a browser| NYT
    Main -->|alerts| APNs
    APNs --> Hub
    CSV -->|word list| Solver
    Main -->|auto-solve| Solver
```

## Key Concepts

| Concept | Description |
|---------|-------------|
| `GameMode.PLAY` | Game not started today |
| `GameMode.CONTINUE` | Game started but incomplete |
| `WordleState` | Tracks all guesses and tile states |
| `Tile` | Single letter with position and state (`correct`, `present`, `absent`) |
| `frequency` | Word commonality score in CSV, higher = more likely answer |

## Data Models

```
WordleState
├── guesses: dict[GuessNumber, list[Tile]]
│   └── GuessNumber: FIRST through SIXTH
└── Tile
    ├── pos: int (1-5)
    ├── letter: str
    └── state: str (correct|present|absent)
```

## Solver Algorithm

1. Start with "trace" as first guess
2. Parse tile states from page HTML
3. Filter word list by:
   - Correct letters in correct positions
   - Present letters not in wrong positions
   - Absent letters excluded (unless present elsewhere)
4. Select highest-frequency remaining word
5. Repeat until solved or 6 guesses exhausted

## Storage

| File | Purpose |
|------|---------|
| `secrets/cookies.json` | NYT authentication cookies |
| `wordle-answers.csv` | 14,856 five-letter words with frequency scores |
| `tmp/wordle_page_dump.html` | Debug: last page HTML dump |

The push key comes from `.env`; NYT cookies from `secrets/cookies.json`.
