# deckd — deckmon integration plan

> Historical plan. The OLED is now an OBS dashboard and no longer shows
> CPU/RAM/temp; see `README.md` for the current protocol and integration.

## What deckmon is (5 lines)

1. A local Go dashboard for an Oppo A5 2020 used as a PC status display over USB.
2. It is a stdlib `net/http` server on `127.0.0.1:8080`; no auth, no LAN exposure; the phone reaches it via `adb reverse`.
3. It runs as a `systemd --user` service from `bin/deckmon` with `DECKMON_CONFIG=config.json`, and restarts on failure.
4. One collector samples `/proc`, `/sys`, hwmon, `playerctl`, and Open-Meteo once per second and keeps a single in-memory snapshot.
5. Six config-defined macro buttons are executed server-side in the user session; media controls use `playerctl`.

Dependencies: Go 1.27.5, no Go modules; Node only to rebuild the UI; runtime helpers `playerctl`, `wmctrl`, `gnome-screenshot`, `gnome-terminal`, `pactl`, `adb`.

## Endpoints and actions

Base URL: `http://127.0.0.1:8080`. No authentication.

| Name | How to call | Returns |
|---|---|---|
| health | `GET /api/health` | `{"ok":true,"ts":<unix>}` |
| stats | `GET /api/stats` | Snapshot JSON: `cpu.usage`, `cpu.tempC`, `mem.percent`, `gpu`, `temps`, `media`, `processes` |
| stream | `GET /api/stream` | SSE, one snapshot per second |
| config | `GET /api/config` | `hostname`, `theme`, buttons with `cmd`/`args` stripped |
| action `lock` | `POST /api/action/lock` | Runs `cinnamon-screensaver-command -l`; `{"ok":true,"action":"lock"}` |
| action `shot` | `POST /api/action/shot` | Runs `gnome-screenshot -a`; `{"ok":true,"action":"shot"}` |
| action `term` | `POST /api/action/term` | Runs `gnome-terminal`; `{"ok":true,"action":"term"}` |
| action `files` | `POST /api/action/files` | Runs `xdg-open /home/nandaffa`; `{"ok":true,"action":"files"}` |
| action `mute` | `POST /api/action/mute` | Runs `pactl set-sink-mute @DEFAULT_SINK@ toggle`; `{"ok":true,"action":"mute"}` |
| action `desk` | `POST /api/action/desk` | Runs `wmctrl -k on`; `{"ok":true,"action":"desk"}` |
| media | `POST /api/media/{action}` | `play-pause`, `play`, `pause`, `next`, `previous`, `stop` via playerctl |

Unknown action IDs return 404; a command that fails to start returns 500. The server does not wait for the command to finish.

## Integration options

### Option 1 — OLED stats from `/api/stats`

- Files: `deckd/deck.py` (replace the psutil source in `oled_message`; keep psutil as fallback), optionally `README.md`.
- New dependencies: none (`urllib.request` is stdlib).
- Risks: a synchronous HTTP call in the 1 Hz serial loop can stall input; `cpu.tempC` is `0` when unavailable, so treat `<= 0` as missing; schema coupling to deckmon.
- Effort: small (~25 lines).

### Option 2 — Deck menu entries call deckmon actions

- Files: `deckd/config.yaml` only; add app entries whose command is `curl -fsS --max-time 2 -X POST http://127.0.0.1:8080/api/action/<id>`. Optional `README.md`.
- New dependencies: `curl` (deckmon's install script already uses it; verify it is installed).
- Risks: IDs must match deckmon's `config.json` or the button fails silently; no error feedback on the TFT; the menu grows from 4 to 10 entries; `deck_gui.py` rewrites YAML but preserves command strings.
- Effort: small (config only, no Python change).

### Option 3 — Now-playing on the TFT subtitle or OLED

- Files: `deckd/deck.py` (`send_tft_locked` and/or `oled_message`); firmware if the OLED is used.
- New dependencies: none.
- Risks: the TFT subtitle is 20 chars and already carries the app index or `Launching...`; the OLED line is fixed at `OLED:cpu|ram|temp`, so media requires a firmware protocol change; needs polling/rotation state.
- Effort: medium.

## Recommendation

**Option 2, config-only.** It needs no Python change, no new runtime dependency, and reuses deckmon's action endpoint and existing commands instead of duplicating them in `deck.py`. Start with `lock`, `shot`, and `desk` to keep the 3-button menu short; add more only if useful. If silent failure is unacceptable, a later ~20-line `urllib` helper can add TFT feedback. Option 1 is a reasonable follow-up if OLED temperature accuracy matters.

## Notes and gaps

- deckmon has no "open screenshots folder" action: `files` opens `/home/nandaffa`, and `shot` saves wherever `gnome-screenshot -a` defaults.
- Calendar is a UI card (disabled in `config.json`), not an action or endpoint.
- All inspected deckmon files read cleanly; the project looks complete (`bin/deckmon` and `bin/deckmon.exe` exist).

## Open questions

1. Which actions and order should deckd expose: all six, or only `lock`/`shot`/`desk`?
2. Is config-only acceptable (button silently does nothing when deckmon is down), or do you want a visible "deckmon off" message?
3. Should `files` open the screenshots folder instead of home? That would be a deckmon config change, not deckd.
4. Do you also want Option 1 now, or keep the OLED on psutil until later?
