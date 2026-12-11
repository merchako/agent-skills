---
name: session-board
description: Keep Alex's board of open Claude Code CLI sessions up to date. An open session means unfinished work, so the board lists every running session (both Claude profiles) with a status guess, what it was doing, what's left, and one-click Resume / Mark done. Rows survive a reboot until they're done. Use when Alex says "session board", "which sessions do I have open", "update/refresh the board", "track my sessions", before a reboot, or after a reboot to see what to pick back up.
---

# Session board

Board: https://claude.ai/artifact/CvrLKw4YC9TzAPmWHQnLj2 (page source: `assets/board.html`, db capability).
State folder: `~/.local/state/session-board/` (call it `$D`).

## How the data is laid out

- `scans/<YYYYMMDDTHHMMSSZ>`: one write-once snapshot per refresh, `{at, sessions: {<sessionId>: row}}`. The page shows the newest. Never update one, so no write ever needs a version pin.
- `marks/<sessionId>`: `{done, at}`. Only the page's **Mark done** button writes these. Never write or delete them yourself.

A row's `status` is your judgment, one of:

| status | meaning |
| --- | --- |
| `working` | busy right now (registry status `busy`, or this session) |
| `needs-you` | its last turn waits on Alex: a question, a decision, a draft to review or send, a login |
| `unfinished` | the session itself still has work, or waits on someone else |
| `finished` | the work looks complete, but no clean `/done` |
| `done` | ended with a clean `/done` ("Clear to close" as the final reply). `sync.py` sets this automatically |

`summary` is one or two sentences on what the session was doing. `next` is what's left, phrased as Alex's action for `needs-you`. Write both for Alex scanning: plain, specific, names and numbers kept.

## Refresh

```bash
D=~/.local/state/session-board; S=~/Developer/agent-skills/session-board/scripts; mkdir -p $D
```

1. Get the previous snapshot and the marks:
    - `ArtifactData` `query` on `scans`, `query: {order_by: {field: "at", direction: "desc"}, limit: 1}`, `out_dir: $D/prev`. Then `P=$(ls -t $D/prev/scans/*.json | head -1)`. If none exists, leave `P` empty and drop the `--prev` flags below.
    - `ArtifactData` `list` on `marks`, `query: {limit: 1000}`, `out_dir: $D/m`. The files land in `$D/m/marks/`.
2. Scan: `python3 $S/scan.py --prev $P > $D/scan.json`. This lists every live interactive CLI session in `~/.claude` and `~/.claude-scriptura` and re-reads every row of the previous snapshot.
3. Plan: `python3 $S/sync.py plan $D/scan.json --prev $P`. This prints a digest only for sessions that are new or active since the last snapshot (first and last prompt, the harness recap, the tail of the last reply).
4. Assess: write `$D/assess.json` as `{"<8-char id>": [status, summary, next]}` for every session in the digest, and nothing else. When the digest isn't enough, read the tail of the session's `transcript` path from `scan.json`.
5. Build: `python3 $S/sync.py build $D/scan.json $D/assess.json $D/snapshot.json --prev $P --marks $D/m/marks`. It prints `doc_id`. Rows from the previous snapshot that stopped running stay on the board (`alive: false`) until they're done. Done rows that stopped running drop off after 7 days.
6. Publish: `ArtifactData` `set` on `scans`, `doc_id` from step 5, `file_path: $D/snapshot.json`.
7. Prune: if more than 10 `scans` docs exist (`list` on `scans`), delete the oldest with a `batch` of `delete` entries, each `if_version: 1` (scans are never updated).
8. Report in one or two lines: counts by status, plus anything newly `needs-you`. Link the board.

## Notes

- **Resume links.** `claude-session://cli/<account>/<id>` is handled by `~/Applications/Claude Session Link.app` (vault `Scripts/claude-session-link/`). It resumes the session in Ghostty under the right profile. Custom-scheme links may not open from inside the artifact frame, so the page also has **Copy command** (`cd '<cwd>' && [CLAUDE_CONFIG_DIR=~/.claude-scriptura] claude --resume <id>`).
- **Running sessions.** Resuming a session that's still open starts a second process on the same transcript. Alex should switch to its Ghostty tab instead; the row shows the tab name.
- **Before a reboot.** `reboot-check` covers what a reboot interrupts. Refresh this board right before rebooting, so every unfinished session is recorded while its process is still alive.
- If the board URL above stops working, publish `assets/board.html` as a new artifact with `capabilities: {db: {}}`, run a refresh with no `--prev`, and update the URL here.
