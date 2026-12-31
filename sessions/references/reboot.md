# Reboot, shutdown and reopen

Loaded by the `sessions` skill for `reboot`, `shutdown` and `reopen`. The Snapshot steps are in SKILL.md.

## Reboot and shutdown

When Alex wants to reboot, restart or shut down the Mac, use this; it's the reboot command. `sessions shutdown` takes the same flags as `sessions reboot` and powers off instead of restarting. Run it from a **personal-profile** session (see Notes); from a Scriptura session, tell Alex to ask in a personal one.

1. Tell Alex up front: this session ends too, and nothing reopens on its own. After login he picks what to reopen on the board.
2. Take a snapshot (SKILL.md, Snapshot), building with `--closing` in step 5, so after login every row already reads "not running" and gets a reopen checkbox.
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
