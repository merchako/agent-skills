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
| `reboot` | Snapshot with `--closing`, save the open sessions, restart the Mac. See [Reboot and shutdown](#reboot-and-shutdown). |
| `shutdown` | Same as `reboot`, but power off. |
| `reopen [ids]` | Run `sessions reopen [--ids …]`. See [After a reboot](#after-a-reboot). |

The shell command `sessions` has the matching verbs `board`, `reboot`, `shutdown` and `reopen`. It has no `snapshot`: writing each session's status and summary needs Claude, so snapshot is a skill action only. The old name `reboot-restore` stays as an alias.

## Board

Board: https://claude.ai/artifact/CvrLKw4YC9TzAPmWHQnLj2 (page source: `assets/board.html`, db capability).
State folder: `~/.local/state/session-board/` (call it `$D`).

## How the data is laid out

- `scans/<YYYYMMDDTHHMMSSZ>`: one write-once snapshot per snapshot run, `{at, sessions: {<sessionId>: row}}`. The page shows the newest and merges rows that appear only in the last 10 scans into a collapsed "Old sessions" group. A toolbar filters everything by text search, status, scope and account, a side rail lists every session, and a checkbox on every card feeds one selection bar (Reopen, Copy reopen command, Mark done). Each row also carries `search`, hidden text the page searches but doesn't show (about 200 words: the first prompt, the middle prompts sharing what's left evenly and cut at a sentence or clause break, the last prompt and the harness recap; URLs and pasted blocks stripped; `scan.py` collects `midPrompts`, which only `build` uses); `build` writes it, so never trim it from published rows. Rows missing fields in the newest scan are filled field by field from older scans, but still publish every field (`web`, `tabName`, `app`, `resume`) on every row of each scan. Never update one, so no write ever needs a version pin.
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

1. Get the previous snapshot and the marks:
    - `ArtifactData` `query` on `scans`, `query: {order_by: {field: "at", direction: "desc"}, limit: 1}`, `out_dir: $D/prev`. Then `P=$(ls -t $D/prev/scans/*.json | head -1)`. If none exists, leave `P` empty and drop the `--prev` flags below.
    - `ArtifactData` `list` on `marks`, `query: {limit: 1000}`, `out_dir: $D/m`. The files land in `$D/m/marks/`.
2. Scan: `python3 $S/scan.py --prev $P > $D/scan.json`. This lists every live interactive CLI session in `~/.claude` and `~/.claude-scriptura` and re-reads every row of the previous snapshot.
3. Plan: `python3 $S/sync.py plan $D/scan.json --prev $P --marks $D/m/marks`. This prints a digest only for sessions that are new or active since the last snapshot, or that carry a note Alex saved since then, running or not (first and last prompt, the harness recap, the tail of the last reply, `ALEX'S NOTE`).
4. Assess: write `$D/assess.json` as `{"<8-char id>": [status, summary, next, title]}` for every session in the digest, and nothing else. Leave `title` out only for sessions named by Alex. When the digest isn't enough, read the tail of the session's `transcript` path from `scan.json`.
    - **Alex's note outranks the transcript.** If it says the work is done, set `finished` (or `done` if he says it's closed) and fold the specifics into `summary`: what closed it, and the link if he gave one. If it says what's left, put that in `next`. Open a link he gives only when the note asks you to check something there.
5. Build: `python3 $S/sync.py build $D/scan.json $D/assess.json $D/snapshot.json --prev $P --marks $D/m/marks`. It prints `doc_id`. Rows from the previous snapshot that stopped running stay on the board (`alive: false`) until they're done. Done rows that stopped running drop off after 7 days.
6. Publish: `ArtifactData` `set` on `scans`, `doc_id` from step 5, `file_path: $D/snapshot.json`.
    - If `ArtifactData` isn't available (the `claude-artifacts` MCP has `db_query`, `db_list`, `db_write` instead, with no `out_dir` or `file_path`): use the last `$D/snapshot.json` as `--prev` (it holds every row; the board's own newest scan may hold only a few), `db_list` marks and write them to `$D/m/marks/` yourself, and publish with `python3 $S/sync.py ops $D/snapshot.json [--max N | --ids ...]`. Paste its output into `db_write` `ops` **verbatim**. Never retype or trim rows by hand: that once dropped `web` and `tabName` from the board. The page fills missing fields from older scans, but only for sessions that appear in them.
7. Prune: if more than 10 `scans` docs exist (`list` on `scans` with `out_dir: $D/all`, so the contents stay out of context), delete the oldest with a `batch` of `delete` entries, each `if_version: 1` (scans are never updated).
8. Report in one or two lines: counts by status, plus anything newly `needs-you`. Link the board.

## Reboot and shutdown

When Alex wants to reboot, restart or shut down the Mac, use this; it's the reboot command. `sessions shutdown` takes the same flags as `sessions reboot` and powers off instead of restarting. Run it from a **personal-profile** session (see Notes); from a Scriptura session, tell Alex to ask in a personal one.

1. Tell Alex up front: this session ends too, and nothing reopens on its own. After login he picks what to reopen on the board.
2. Take a snapshot (above), building with `--closing` in step 5, so after login every row already reads "not running" and gets a reopen checkbox.
3. Run `sessions reboot --yes --skip <ids>` (or `sessions shutdown …`). `<ids>` is the comma-separated session ids whose `marks/` doc (fetched in the snapshot) has `done: true`. It saves every running CLI session without a clean `/done` to `$D/reopen.json` as a backup list, then runs `reboot-check`. If a process is mid-write it stops and removes the list; pass `--force` only on Alex's say-so. Otherwise it detaches, waits 10 s, ends the Claude sessions with SIGTERM (this one included), and asks macOS to restart. Apps with unsaved work, or a Ghostty tab running another program, may still ask before quitting.

`--dry-run` does everything but the restart and removes the list. Alex can also run `sessions reboot` in a terminal (it asks first), but then the board isn't snapshotted with `--closing`; the rows still say "open" until the next snapshot.

## After a reboot

The board has a **Reopen** bar listing the unfinished sessions that aren't running, with a checkbox on each row. **Reopen N** sends one `claude-session://multi/?s=<account>:<uuid>,...` link; the handler resumes each in its own Ghostty window, under the right profile and in the right folder. **Copy command** gives `sessions reopen --ids <ids>` for when the link doesn't fire from the page. `sessions reopen` with no ids reopens the whole saved list, so run it only when Alex asks for all of them. When Alex asks "what was I working on" after a reboot, take a snapshot and point him to it.

## Notes

- **Open in Claude.app.** Rows with Remote Control on carry `claude-session://app/<account>/session_…`, which opens the session in the desktop app. That works live only while the CLI session is running; after a reboot the app shows history until the session is resumed. The app is signed into one account at a time.

- **Resume links.** `claude-session://cli/<account>/<id>` is handled by `~/Applications/Claude Session Link.app` (vault `Scripts/claude-session-link/`). It resumes the session in Ghostty under the right profile. Custom-scheme links may not open from inside the artifact frame, so the page also has **Copy command** (`cd '<cwd>' && [CLAUDE_CONFIG_DIR=~/.claude-scriptura] claude --resume <id>`).
- **Running sessions.** Resuming a session that's still open starts a second process on the same transcript. Alex should switch to its Ghostty tab instead; the row shows the tab name.
- **Both profiles.** `scan.py` reads `~/.claude` and `~/.claude-scriptura`, so the board covers both. The board artifact belongs to the personal claude.ai account, though, and the Scriptura profile's Artifact tools sign in as Scriptura, so only a personal-profile session can take a snapshot. `scan.py` and `sessions` work from either.
- **Reopen at login is off on purpose.** Alex chooses what to reopen; there's no login agent.
- **Install the command:** `ln -sf ~/Developer/agent-skills/sessions/scripts/sessions.py ~/.local/bin/sessions` and the same for `~/.local/bin/reboot-restore`, the old name. Log: `~/Library/Logs/session-restore.log`.
- If the board URL above stops working, publish `assets/board.html` as a new artifact with `capabilities: {db: {}}`, take a snapshot with no `--prev`, and update the URL here.
