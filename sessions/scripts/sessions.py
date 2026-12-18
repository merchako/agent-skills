#!/usr/bin/env python3
"""Save the open Claude CLI sessions, reboot or shut down, and reopen them on request.

  sessions board
      Open the session board page in the browser.
  sessions reboot|shutdown [--yes] [--force] [--dry-run] [--skip ID,ID,...]
      1. Save every running interactive Claude CLI session (both profiles)
         that hasn't ended with a clean /done, and isn't in --skip (full ids or
         8-char prefixes: the board's marked-done rows), to
         ~/.local/state/session-board/reopen.json.
      2. Run reboot-check; stop if a mid-write process is running (unless --force).
      3. Ask for confirmation (skip with --yes), then, in a detached process:
         wait 10 s, end those Claude sessions cleanly (SIGTERM), and ask macOS
         to restart or shut down (System Events, so apps can still save or object).
  sessions reopen [--ids ID,ID,...]
      Resume sessions now, one Ghostty window each: the given ids (the
      handler finds each one's profile and folder), or else everything in the
      last saved manifest. Nothing reopens on its own after a reboot; Alex
      picks what to reopen on the session board.

The board snapshot (what /sessions snapshot does) needs Claude to assess each
session, so it is a skill action only; this command has no snapshot verb.
Run it bare, `sessions reboot` skips the snapshot, so the board's rows still
say "open" until the next one. Prefer `/sessions reboot` in a personal-profile
Claude session.

Old name: reboot-restore (kept as a symlink to this file).
Log: ~/Library/Logs/session-restore.log
"""
import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
STATE = Path.home() / ".local/state/session-board"
MANIFEST = STATE / "reopen.json"
LOG = Path.home() / "Library/Logs/session-restore.log"
BOARD_URL = "https://claude.ai/artifact/CvrLKw4YC9TzAPmWHQnLj2"
REBOOT_CHECK = Path.home() / "Developer/agent-skills/reboot-check/scripts/reboot-check.sh"


def log(msg):
    line = f"{datetime.now().isoformat(timespec='seconds')} {msg}"
    try:
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def save_manifest(skip=()):
    out = subprocess.run([sys.executable, str(HERE / "scan.py")], capture_output=True, text=True, check=True)
    scan = json.loads(out.stdout)
    keep = [r for r in scan if r.get("alive") and not r.get("doneClean")
            and r["id"] not in skip and r["id"][:8] not in skip]
    STATE.mkdir(parents=True, exist_ok=True)
    manifest = {
        "savedAt": datetime.now().astimezone().isoformat(),
        "sessions": [
            {k: r.get(k) for k in ("id", "account", "cwd", "title", "pid", "tabName")} for r in keep
        ],
    }
    MANIFEST.write_text(json.dumps(manifest, indent=1, ensure_ascii=False))
    return manifest, len(scan) - len(keep)


def detach_and_restart(pids, action="restart"):
    """Fork a child in its own session so ending Claude (our likely parent) can't take it down."""
    if os.fork() > 0:
        return
    os.setsid()
    if os.fork() > 0:
        os._exit(0)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    time.sleep(10)
    log(f"ending {len(pids)} Claude sessions")
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = time.time() + 20
    while time.time() < deadline and any(alive(p) for p in pids):
        time.sleep(1)
    left = [p for p in pids if alive(p)]
    if left:
        log(f"still running after 20 s: {left}")
    log(f"asking macOS to {action}")
    verb = "restart" if action == "restart" else "shut down"
    subprocess.run(["osascript", "-e", f'tell application "System Events" to {verb}'])
    os._exit(0)


def cmd_reboot(args, action="restart"):
    word = "restart" if action == "restart" else "shut down"
    skip = set()
    if "--skip" in args:
        skip = {s.strip() for s in args[args.index("--skip") + 1].split(",") if s.strip()}
    manifest, skipped = save_manifest(skip)
    n = len(manifest["sessions"])
    print(f"Saved {n} open Claude sessions to {MANIFEST}" + (f" ({skipped} done or skipped left out)" if skipped else "") + ".")
    if REBOOT_CHECK.exists():
        rc = subprocess.run(["bash", str(REBOOT_CHECK)], capture_output=True, text=True)
        verdict = rc.stdout[rc.stdout.rfind("VERDICT"):] if "VERDICT" in rc.stdout else rc.stdout[-800:]
        print(verdict.strip())
        if "WAIT" in verdict and "--force" not in args:
            MANIFEST.unlink()
            print(f"\nNot going to {word}: something is mid-write. Let it finish, or rerun with --force.")
            log(f"{action} aborted: reboot-check said WAIT")
            return 1
    if "--dry-run" in args:
        MANIFEST.unlink()
        print(f"\nDry run: not going to {word}, and the manifest was removed again.")
        return 0
    if "--yes" not in args:
        if not sys.stdin.isatty():
            MANIFEST.unlink()
            print("\nNo terminal to confirm in. Rerun with --yes.")
            return 1
        if input(f"\nEnd {n} Claude sessions and {word}? [y/N] ").strip().lower() != "y":
            MANIFEST.unlink()
            print("Cancelled.")
            return 1
    pids = [s["pid"] for s in manifest["sessions"] if s.get("pid")]
    log(f"{action} requested: {n} sessions saved")
    print(f"\nIn 10 s: ending {n} Claude sessions, then asking macOS to {word}. Reopen them from the session board after login.")
    print("Apps with unsaved work (or a Ghostty tab running something else) may still ask before quitting.")
    detach_and_restart(pids, action)
    return 0


def cmd_reopen(args):
    """Resume saved sessions now, each in its own Ghostty window."""
    ids = set()
    if "--ids" in args:
        ids = {i.strip() for i in args[args.index("--ids") + 1].split(",") if i.strip()}
    sessions = []
    if MANIFEST.exists():
        sessions = json.loads(MANIFEST.read_text())["sessions"]
    if ids:
        known = {s["id"]: s for s in sessions}
        sessions = [known.get(i) or {"id": i, "account": "personal"} for i in ids]
    if not sessions:
        print("Nothing to reopen: no saved sessions and no --ids.")
        return 1
    for n, s in enumerate(sessions):
        if n:
            time.sleep(1.5)
        url = f"claude-session://cli/{s['account']}/{s['id']}"
        if s.get("cwd"):
            url += "?cwd=" + quote(s["cwd"], safe="")
        subprocess.run(["open", url])
    log(f"reopened {len(sessions)} sessions")
    print(f"Reopened {len(sessions)} sessions.")
    return 0


def main():
    a = sys.argv[1:]
    cmds = ("board", "reboot", "shutdown", "reopen")
    if not a or a[0] not in cmds:
        sys.exit(__doc__)
    if a[0] == "board":
        sys.exit(subprocess.run(["open", BOARD_URL]).returncode)
    if a[0] == "reopen":
        sys.exit(cmd_reopen(a[1:]))
    sys.exit(cmd_reboot(a[1:], "restart" if a[0] == "reboot" else "shut down"))


if __name__ == "__main__":
    main()
