#!/usr/bin/env python3
"""Snapshot every open Claude Code CLI session for the session board.

Reads each profile's live-session registry (<config>/sessions/<pid>.json,
written by every running `claude` process) and the matching transcript
(<config>/projects/*/<sessionId>.jsonl). Prints one JSON array, a record per
session, with the facts the board needs and a first-guess status.

Usage:
  scan.py                 every live CLI session in both profiles
  scan.py --prev PREV     also re-read every session in the previous board
                          snapshot (rows from before a reboot), so a later
                          clean /done is noticed
  scan.py ID [ID ...]     same, for explicit session ids
"""
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
PROFILES = {"personal": HOME / ".claude", "scriptura": HOME / ".claude-scriptura"}
DONE_MARK = "Clear to close"
TEXT_CAP = 700
PROMPT_CAP = 1400  # enough for the board's ~200-word hidden search text


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def iso_ms(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat() if ms else None


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


def clip(s, n=TEXT_CAP):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def user_prompt(entry):
    """The human-typed text of a user entry, or None for tool results/meta."""
    if entry.get("isMeta") or entry.get("isSidechain"):
        return None
    msg = entry.get("message") or {}
    content = msg.get("content")
    if isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content
    ):
        return None
    t = text_of(content).strip()
    if not t:
        return None
    m = re.search(r"<command-name>(/[^<]+)</command-name>", t)
    if m:
        args = re.search(r"<command-args>([^<]*)</command-args>", t)
        return (m.group(1) + " " + (args.group(1) if args else "")).strip()
    if t.startswith("<") or t.startswith("Caveat:") or t.startswith("[Request interrupted"):
        return None
    return t


# A prompt that only drives the session board: /sessions board|open|snapshot|save|reboot|shutdown|reopen
# (or the old /session-board name), or a short reply such as "yes" to "want a snapshot?".
BOARD_CMD = re.compile(r"^/(sessions|session-board|reboot-restore)\b", re.I)
SHORT_OK = re.compile(r"^(y|yes|yep|yeah|sure|ok|okay|go|do it|please|snapshot|save|no|nope|thanks|thank you)[.! ]*$", re.I)


MID_MIN_WORDS, MID_KEEP_WORDS = 4, 150  # middle prompts kept for the board's hidden search text, each clipped to 150 words


def search_words(t):
    """Words of a prompt or recap worth searching: drops harness boilerplate, tag blocks (system reminders, pasted
    content), URLs, and the URL half of markdown links."""
    t = t or ""
    if t.startswith("This session is being continued"):
        return []
    t = re.sub(r"<([a-z_-]+)(\s[^>]*)?>.*?</\1>", " ", t, flags=re.S)
    t = re.sub(r"<(pasted_content|system-reminder)\b[^>]*>.*", " ", t, flags=re.S)  # unclosed (clipped) block
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"https?://\S+", " ", t)
    return t.split()


def search_prompt(p):
    """A prompt cleaned for search (at most MID_KEEP_WORDS words), or None if it's noise: harness boilerplate, tag blocks, slash commands, short acks."""
    words = search_words(p)
    p = " ".join(words)
    if len(words) < MID_MIN_WORDS or SHORT_OK.match(p) or (p.startswith("/") and len(words) <= 3):
        return None
    return " ".join(words[:MID_KEEP_WORDS])


def board_only_prompt(p):
    return bool(BOARD_CMD.match(p) or SHORT_OK.match(p.strip()))


def read_transcript(path):
    info = {
        "title": None, "titleCustom": False, "firstPrompt": None, "lastPrompt": None, "prompts": 0,
        "lastAssistant": None, "awaySummary": None, "lastActivity": None,
        "ranDone": False, "doneClean": False, "endsWithToolUse": False,
        "bridge": None, "boardOnly": None,
    }
    custom = ai = None
    mids = []  # every prompt worth searching, in order; first and last are dropped at the end
    last_kind = None  # "user" | "assistant" after the last real event
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = e.get("type")
            ts = e.get("timestamp")
            if t == "custom-title":
                custom = e.get("customTitle") or custom
            elif t == "ai-title":
                ai = e.get("aiTitle") or ai
            elif t == "system" and e.get("subtype") == "away_summary":
                info["awaySummary"] = clip(re.sub(r"\(turn off recaps.*?\)", "", e.get("content", "")))
            elif t == "user" and not e.get("isSidechain"):
                if ts:
                    info["lastActivity"] = ts
                p = user_prompt(e)
                if p:
                    info["prompts"] += 1
                    if info["boardOnly"] is None:
                        info["boardOnly"] = bool(BOARD_CMD.match(p))  # must start with /sessions
                    elif not board_only_prompt(p):
                        info["boardOnly"] = False
                    info["firstPrompt"] = info["firstPrompt"] or clip(p, PROMPT_CAP)
                    info["lastPrompt"] = clip(p, PROMPT_CAP)
                    mids.append(search_prompt(p) if info["prompts"] > 1 else None)
                    if re.search(r"(^|\n)\s*/done", p):
                        info["ranDone"] = True
                    info["doneClean"] = False
                    last_kind = "user"
            elif t == "assistant" and not e.get("isSidechain"):
                if ts:
                    info["lastActivity"] = ts
                content = (e.get("message") or {}).get("content") or []
                txt = text_of(content).strip()
                if txt:
                    info["lastAssistant"] = clip(txt)
                    if DONE_MARK in txt:
                        info["doneClean"] = True
                uses = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
                info["endsWithToolUse"] = bool(uses)
                if any(
                    u.get("name") == "Skill"
                    and (u.get("input") or {}).get("skill") in ("done", "done-main")
                    for u in uses
                ):
                    info["ranDone"] = True
                last_kind = "assistant"
            if '"remote_session_change"' in line or t == "bridge-session":
                m = re.search(r"claude\.ai/code/(session_[A-Za-z0-9]+)", line)
                if m:
                    info["bridge"] = m.group(1)
    info["boardOnly"] = bool(info["boardOnly"])
    info["midPrompts"] = [m for m in mids[:-1] if m]  # between the first and the last prompt
    info["title"] = custom or ai
    info["titleCustom"] = bool(custom)  # named by Alex (/rename): the board never retitles it
    info["lastSpeaker"] = last_kind
    return info


def find_transcript(account, sid):
    hits = list((PROFILES[account] / "projects").glob(f"*/{sid}.jsonl"))
    return max(hits, key=lambda p: p.stat().st_mtime) if hits else None


def guess_status(rec):
    if rec["doneClean"]:
        return "done"
    reg = rec.get("regStatus")
    if rec["alive"] and reg == "busy":
        return "working"
    if rec["alive"] and reg == "waiting":
        return "needs-you"
    last = rec.get("lastAssistant") or ""
    if last.rstrip().endswith("?"):
        return "needs-you"
    if rec["prompts"] == 0:
        return "empty"
    return "idle"


def record(account, sid, reg=None):
    tpath = find_transcript(account, sid)
    rec = {
        "id": sid,
        "account": account,
        "alive": bool(reg) and alive(reg["pid"]),
        "pid": reg.get("pid") if reg else None,
        "tabName": reg.get("name") if reg else None,
        "regStatus": reg.get("status") if reg else None,
        "cwd": reg.get("cwd") if reg else None,
        "startedAt": iso_ms(reg.get("startedAt")) if reg else None,
        "resume": f"claude-session://cli/{account}/{sid}",
        "transcript": str(tpath) if tpath else None,
    }
    info = read_transcript(tpath) if tpath else {
        "title": None, "titleCustom": False, "firstPrompt": None, "lastPrompt": None, "prompts": 0,
        "lastAssistant": None, "awaySummary": None, "lastActivity": None,
        "ranDone": False, "doneClean": False, "endsWithToolUse": False,
        "bridge": None, "lastSpeaker": None,
    }
    rec.update(info)
    bridge = (reg or {}).get("bridgeSessionId") or info.get("bridge")
    rec["web"] = f"https://claude.ai/code/{bridge}" if bridge else None
    rec["app"] = f"claude-session://app/{account}/{bridge}" if bridge else None
    rec.pop("bridge", None)
    if not rec["cwd"] and tpath:
        with open(tpath, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.search(r'"cwd":"([^"]+)"', line)
                if m:
                    rec["cwd"] = m.group(1)
                    break
    rec["status"] = guess_status(rec)
    return rec


def main():
    args = sys.argv[1:]
    extra = set()
    if "--prev" in args:
        i = args.index("--prev")
        prev = Path(args[i + 1])
        del args[i : i + 2]
        if prev.exists():
            extra |= set(json.loads(prev.read_text()).get("sessions", {}))
    extra |= set(args)
    out, seen = [], set()
    me = os.environ.get("CLAUDE_CODE_SESSION_ID")
    for account, root in PROFILES.items():
        for f in sorted((root / "sessions").glob("*.json")):
            try:
                reg = json.loads(f.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            if reg.get("kind") != "interactive" or reg.get("entrypoint") != "cli":
                continue
            if not alive(reg.get("pid", -1)):
                continue
            sid = reg["sessionId"]
            if sid in seen:
                continue
            seen.add(sid)
            rec = record(account, sid, reg)
            rec["isThisSession"] = sid == me
            out.append(rec)
    for sid in extra - seen:
        for account in PROFILES:
            if find_transcript(account, sid):
                rec = record(account, sid)
                rec["isThisSession"] = sid == me
                out.append(rec)
                break
    out.sort(key=lambda r: r.get("lastActivity") or "", reverse=True)
    json.dump(out, sys.stdout, indent=1, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
