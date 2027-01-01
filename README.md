# Wordle Alarm

[![CI](https://github.com/momonala/wordle-alarm/actions/workflows/ci.yml/badge.svg)](https://github.com/momonala/wordle-alarm/actions/workflows/ci.yml)

Automated NYT Wordle checker that pushes alerts to the Hub iOS app if you haven't played, and auto-solves the puzzle late at night or on request.

## Setup

Needs Python 3.12+ and [uv](https://github.com/astral-sh/uv).

1. Install the dependencies and the browser:
   ```bash
   uv sync
   uv run playwright install chromium
   uv run playwright install-deps
   ```

2. Copy `.env.example` to `.env` and fill in the Apple push (APNs) key:
   ```
   APNS_KEY="-----BEGIN PRIVATE KEY-----
   ...
   -----END PRIVATE KEY-----"
   APNS_KEY_ID=your-key-id
   APNS_TEAM_ID=your-team-id
   ```

3. Log in at nytimes.com/games/wordle, export the cookies as JSON with a browser extension, and save them as
   `secrets/cookies.json`. It is a list of objects with `name`, `value`, `domain`, `path`, `sameSite`, `secure`,
   `httpOnly` and `expirationDate`. The `NYT-S` cookie is the login. When it runs out, Hub gets a
   "NYT login expired" alert and the cookies need exporting again.

On the Pi it runs as `projects_wordle-alarm` on port 5011, and `install/install.sh` also installs Chromium.
`deploy secrets` only syncs `.env`, so copy `secrets/cookies.json` to the Pi yourself.

## Running

```bash
uv run main                # check now, and push an alert if today's puzzle isn't finished
uv run src/scheduler.py    # the service: schedule and HTTP API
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

## How it fits together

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

## Solver

The first guess is always "trace". After that it drops every word in `wordle-answers.csv` that doesn't fit the
tiles so far, and plays the remaining word with the highest `frequency` score. The list holds 14,854 words, more
than NYT accepts, so a guess can be rejected. The solver then plays the known answer, or its next word if it has none (as in
the practice game).

## Project structure

```
src/
├── scheduler.py    # Entry point of the service: timed jobs, and jobs asked for over HTTP
├── main.py         # Checks, solves and the practice game
├── api.py          # HTTP API for Hub
├── nyt.py          # Reads the answer and your game from NYT
├── solver.py       # Solver, and playing its guesses in the browser
├── today.py        # Today's state, answer and games
├── settings.py     # The alarm schedule edited from Hub
├── push.py         # Push notifications through APNs
├── auth.py         # Loads the NYT cookies
├── page_utils.py   # Dismisses NYT's cookie banner
├── config.py       # Port and project name from pyproject.toml
└── env.py          # Loads the APNs key from .env
cache/today.json    # Today's record (gitignored)
data/               # Phone's push token and alarm settings (gitignored)
secrets/            # NYT cookies (gitignored)
```
