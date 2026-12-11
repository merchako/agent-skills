#!/usr/bin/env python3
"""Reboot the Mac and reopen every open Claude CLI session after login.

  reboot-restore reboot [--yes] [--force] [--dry-run] [--skip ID,ID,...]
      1. Save every running interactive Claude CLI session (both profiles)
         that hasn't ended with a clean /done, and isn't in --skip (full ids or
         8-char prefixes: the board's marked-done rows), to
         ~/.local/state/session-board/reopen.json.
      2. Run reboot-check; stop if a mid-write process is running (unless --force).
      3. Ask for confirmation (skip with --yes), then, in a detached process:
         wait 10 s, end those Claude sessions cleanly (SIGTERM), and ask macOS
         to restart (System Events, so apps can still save or object).
  reboot-restore restore
      Run at login by the com.merc.session-restore LaunchAgent. If a manifest
      younger than 24 h exists, open each session with its claude-session://
      link (a Ghostty window, right profile, right folder), then archive the
      manifest under restored/.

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
REBOOT_CHECK = Path.home() / "Developer/agent-skills/reboot-check/scripts/reboot-check.sh"
MAX_AGE_H = 24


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


def detach_and_restart(pids):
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
    log("asking macOS to restart")
    subprocess.run(["osascript", "-e", 'tell application "System Events" to restart'])
    os._exit(0)


def cmd_reboot(args):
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
            print("\nNot restarting: something is mid-write. Let it finish, or rerun with --force.")
            log("reboot aborted: reboot-check said WAIT")
            return 1
    if "--dry-run" in args:
        MANIFEST.unlink()
        print("\nDry run: not restarting, and the manifest was removed again.")
        return 0
    if "--yes" not in args:
        if not sys.stdin.isatty():
            MANIFEST.unlink()
            print("\nNo terminal to confirm in. Rerun with --yes.")
            return 1
        if input(f"\nEnd {n} Claude sessions and restart? [y/N] ").strip().lower() != "y":
            MANIFEST.unlink()
            print("Cancelled.")
            return 1
    pids = [s["pid"] for s in manifest["sessions"] if s.get("pid")]
    log(f"reboot requested: {n} sessions saved")
    print(f"\nIn 10 s: ending {n} Claude sessions, then restarting. They reopen after you log back in.")
    print("Apps with unsaved work (or a Ghostty tab running something else) may still ask before quitting.")
    detach_and_restart(pids)
    return 0


def cmd_restore(args):
    if not MANIFEST.exists():
        return 0
    manifest = json.loads(MANIFEST.read_text())
    saved = datetime.fromisoformat(manifest["savedAt"])
    age_h = (datetime.now().astimezone() - saved).total_seconds() / 3600
    archive = STATE / "restored"
    archive.mkdir(parents=True, exist_ok=True)
    dest = archive / f"{saved.strftime('%Y%m%dT%H%M%S')}.json"
    if age_h > MAX_AGE_H:
        MANIFEST.rename(dest)
        log(f"manifest {age_h:.0f} h old; archived without reopening")
        return 0
    MANIFEST.rename(dest)  # claim it first so a second login can't reopen twice
    if "--now" not in args:
        time.sleep(20)  # let the login settle
    opened = 0
    for s in manifest["sessions"]:
        url = f"claude-session://cli/{s['account']}/{s['id']}"
        if s.get("cwd"):
            url += "?cwd=" + quote(s["cwd"], safe="")
        subprocess.run(["open", url])
        opened += 1
        time.sleep(2)
    log(f"reopened {opened} sessions from {dest.name}")
    return 0


def main():
    a = sys.argv[1:]
    if not a or a[0] not in ("reboot", "restore"):
        sys.exit(__doc__)
    sys.exit(cmd_reboot(a[1:]) if a[0] == "reboot" else cmd_restore(a[1:]))


if __name__ == "__main__":
    main()
