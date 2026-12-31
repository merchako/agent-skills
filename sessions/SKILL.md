---
name: sessions
description: "/sessions <action>: Alex's board of open Claude Code CLI sessions (both Claude profiles), and rebooting or shutting down the Mac without losing them. Actions: (none) or board opens the board; snapshot (alias save) refreshes it; reboot and shutdown snapshot, save the open sessions, then restart or power off; reopen resumes sessions after login. An open session means unfinished work, so the board lists each one with a status guess, what it was doing, what's left, and Resume / Open in Claude.app / Mark done. Use when Alex says \"sessions\", \"session board\", \"which sessions do I have open\", \"snapshot the sessions\", \"save my sessions\", \"refresh the board\", and whenever he wants to reboot, restart or shut down the Mac (\"reboot and keep my sessions\") — this skill owns the reboot and shutdown command, `sessions`."
---

# Sessions

## Actions

`/sessions <action>`. The text after the skill name picks the action; with none, do **board**.

| Action | Does |
| --- | --- |
| `board` (default) | Run `sessions board`, which opens the board in the browser. Say when the newest snapshot was taken (its `at`), and offer a snapshot if it's old. |
| `snapshot` (alias `save`) | Take a fresh snapshot of the open sessions and publish it to the board. See [Snapshot](#snapshot). |
| `reboot` | Snapshot with `--closing`, save the open sessions, restart the Mac. Read `references/reboot.md` first. |
| `shutdown` | Same as `reboot`, but power off. |
| `reopen [ids]` | Run `sessions reopen [--ids …]`. Read `references/reboot.md` first. |

The shell command `sessions` has the matching verbs `board`, `reboot`, `shutdown` and `reopen`. It has no `snapshot`: writing each session's status and summary needs Claude, so snapshot is a skill action only. The old name `reboot-restore` stays as an alias.

## Board

Board: https://claude.ai/artifact/CvrLKw4YC9TzAPmWHQnLj2 (page source: `assets/board.html`, db capability).
State folder: `~/.local/state/session-board/` (call it `$D`).

## How the data is laid out

- `scans/<YYYYMMDDTHHMMSSZ>`: one write-once snapshot per snapshot run, `{at, sessions: {<sessionId>: row}}`. The page shows the newest and merges rows that appear only in the last 10 scans into a collapsed "Old sessions" group. A toolbar filters everything by text search, status, scope and account, a side rail lists every session, and a checkbox on every card feeds one selection bar (Reopen, Copy reopen command, Mark done). Each row also carries `search`, hidden text the page searches but doesn't show; `build` writes it (see `sync.py`). Rows missing fields in the newest scan are filled field by field from older scans, but still publish every field (`web`, `tabName`, `app`, `resume`) on every row of each scan. Never update one, so no write ever needs a version pin.
- `marks/<sessionId>`: `{done, at, note?, noteAt?, pinned?, pinAt?}`. Only the page writes these: **Mark done** sets `done`, **Add note** sets `note`, Alex's message to the agent (how done a session is, a link to the email that closed it, what's left), and the pin button sets `pinned`. Pinned rows show in a Pinned group at the top and `build` never drops them. Never write or delete marks yourself.
- Sessions whose every prompt is a `/sessions` command (or a short "yes" after one) are board-only. `scan.py` flags them `boardOnly`, and `plan` and `build` leave them out, except the session taking the snapshot. The next snapshot drops that one too.

A row's `status` is your judgment, one of:

| status | meaning |
| --- | --- |
| `working` | busy right now (registry status `busy`, or this session) |
| `needs-you` | its last turn waits on Alex: a question, a decision, a draft to review or send, a login |
| `unfinished` | the session itself still has work, or waits on someone else |
| `finished` | the work looks complete, but no clean `/done` |
| `done` | ended with a clean `/done` ("Clear to close" as the final reply). `sync.py` sets this automatically |

`summary` is one or two sentences on what the session was doing. `next` is what's left, phrased as Alex's action for `needs-you`. Write both for Alex scanning: plain, specific, names and numbers kept.

`title` names the whole session in 3 to 7 words, sentence case, like a good tab label: what it's about, not how it started (`Quarterly budget spreadsheet cleanup`, not `Help with a file`). Claude Code's own title often describes only the first prompt. Keep the previous title when it still fits, so cards don't get renamed at every snapshot. A title Alex set with `/rename` is never replaced: the digest marks it `(named by Alex: keep)`, and `build` ignores a title given for it. Claude Code's title stays in the hidden search text.

## Snapshot

```bash
D=~/.local/state/session-board; S=~/Developer/agent-skills/sessions/scripts; mkdir -p $D
```

Keep every db read out of context: pass `as_file: true` (or `out_dir` with `ArtifactData`) and read the saved file only with `python3`/`jq`, never `cat`. Board slug: `60995905-b3cd-4cc5-9f06-a1eab492d9e9`.

1. Previous snapshot and marks:
    - `P=$D/snapshot.json`, the last build. It holds every row, and only this Mac takes snapshots, so don't fetch the board's scan. If the file is missing, `db_query` `scans` ordered by `at` desc, limit 1, `as_file: true`, and save its `data` object as `$D/snapshot.json`; if the board has none, leave `P` empty and drop the `--prev` flags.
    - `db_list` `marks`, `limit: 1000`, `as_file: true`. Write each document's `data` to `$D/m/marks/<id>.json` with `python3` (clear the folder first).
2. Scan: `python3 $S/scan.py --prev $P > $D/scan.json`. This lists every live interactive CLI session in `~/.claude` and `~/.claude-scriptura` and re-reads every row of the previous snapshot.
3. Plan: `python3 $S/sync.py plan $D/scan.json --prev $P --marks $D/m/marks`. This prints a digest only for sessions that are new or active since the last snapshot, or that carry a note Alex saved since then, running or not (first and last prompt, the harness recap, the tail of the last reply, `ALEX'S NOTE`).
4. Assess: write `$D/assess.json` as `{"<8-char id>": [status, summary, next, title]}` for every session in the digest, and nothing else. Leave `title` out only for sessions named by Alex. When the digest isn't enough, run `python3 $S/sync.py tail <id> [N]` (the last N text turns, no tool output). Never cat `scan.json` or a raw transcript.
    - **Alex's note outranks the transcript.** If it says the work is done, set `finished` (or `done` if he says it's closed) and fold the specifics into `summary`: what closed it, and the link if he gave one. If it says what's left, put that in `next`. Open a link he gives only when the note asks you to check something there.
5. Build: `python3 $S/sync.py build $D/scan.json $D/assess.json $D/snapshot.json --prev $P --marks $D/m/marks`. It prints `doc_id`. Rows from the previous snapshot that stopped running stay on the board (`alive: false`) until they're done. Done rows that stopped running drop off after 7 days.
6. Publish from the file: `db_write_files` with `{op: "set", path: "scans/<doc_id>", file_path: "$D/snapshot.json"}` (or `ArtifactData` `set` with `file_path`). Always publish the whole snapshot: a row missing from the newest scan shows under "Old sessions". Only if no tool can write from a file, paste `python3 $S/sync.py ops $D/snapshot.json` into `db_write` `ops` verbatim (20k+ tokens); never retype or trim rows.
7. Prune: if more than 10 `scans` docs exist, delete the oldest with one `db_write` of `delete` ops, each `ifVersion: 1` (scans are never updated). Get the ids from `db_list` `scans` with `as_file: true`, reading only each line's `id` with `python3`: the file holds every scan's rows.
8. Report in one or two lines: counts by status, plus anything newly `needs-you`. Link the board.

Only a personal-profile session can take a snapshot: the board belongs to the personal claude.ai account. Resume links, Claude.app links, install and recovery notes are in `references/reboot.md`.
