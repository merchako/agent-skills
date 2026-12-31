#!/usr/bin/env python3
"""Build the session board's snapshot document from a scan.

The board's database holds two collections:
  scans/<id>   one write-once snapshot per refresh: {at, sessions: {sid: row}}
               (the page shows the newest; never updated, so never needs a
               version pin)
  marks/<sid>  {done, at, note?, noteAt?, pinned?, pinAt?}, written only by the
               page: "Mark done" sets done; "Add note" sets Alex's note to the
               agent; the pin button sets pinned (pinned rows are never dropped)

Subcommands
  plan  SCAN [--prev PREV] [--marks MARKSDIR]
        Print a compact digest of every session that needs a fresh
        assessment (new, active since the previous snapshot, or carrying a
        note from Alex saved since then, running or not). Claude reads it
        and writes ASSESS.
  build SCAN ASSESS OUT [--prev PREV] [--marks MARKSDIR] [--closing]
        Write the new snapshot document to OUT and print its doc id.
        Sessions without a new assessment keep the previous one. Sessions
        from the previous snapshot that are no longer running stay on the
        board (alive: false) until they're done; done ones that stopped
        running drop off after 7 days. --closing (right before a reboot)
        marks every row not running, so the board is right after login.
  ops   SNAPSHOT
        Last resort, when no db tool can write from a file: print the
        ready-to-paste db_write `ops` array for the whole snapshot (every row,
        every field; about 20k+ tokens). A scan that leaves rows out is not
        safe: the board shows a row missing from the newest scan under
        "Old sessions".
  tail  ID [N]
        Print the last N (default 6) user and assistant text turns of a
        session's transcript, each clipped, with no tool calls or results.
        Use it when the plan digest isn't enough to assess a session.

SCAN     scan.py output
PREV     the previous scans/<id> doc (ArtifactData query with out_dir)
ASSESS   {"<sid or 8-char prefix>": [status, summary, next, title?]}; title
         replaces Claude Code's auto title (kept as boardTitle), never one
         Alex set with /rename (titleCustom)
MARKSDIR the dumped marks/ collection (ArtifactData list with out_dir); the
         folder holding <sid>.json files
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCAN_FIELDS = (
    "title", "account", "alive", "tabName", "lastActivity", "resume", "app", "web", "cwd",
    "ranDone", "doneClean", "boardOnly", "titleCustom",
)
SEARCH_WORDS = 200  # word budget for a row's hidden `search` text
SEARCH_RESERVE = {"first": 50, "last": 40, "recap": 30}  # words each gets before middle prompts are added


MID_MIN_SHARE = 12  # fewest words worth keeping from one middle prompt


def smart_cut(words, n):
    """The first n words, ended at a sentence or clause break in the last 40% if there is one, else mid-clause with an ellipsis."""
    if len(words) <= n:
        return " ".join(words)
    head = words[:n]
    for marks in (".?!", ";:", ","):
        for i in range(len(head) - 1, int(n * 0.6) - 1, -1):
            if head[i][-1:] in marks:
                return " ".join(head[: i + 1]) + " …"
    return " ".join(head) + " …"


def fill(lengths, budget):
    """Split budget across items as evenly as possible; an item shorter than its share gives the rest to the others."""
    caps, open_ = [0] * len(lengths), list(range(len(lengths)))
    while budget > 0 and open_:
        share = max(1, budget // len(open_))
        for i in list(open_):
            add = min(share, lengths[i] - caps[i], budget)
            caps[i] += add
            budget -= add
            if caps[i] >= lengths[i]:
                open_.remove(i)
            if budget <= 0:
                break
    return caps


def search_text(r):
    """Hidden text the board searches but doesn't show, about SEARCH_WORDS words, in session order:
    first prompt, middle prompts, last prompt, recap. First, last and recap get a reserved share. Middle prompts
    share the rest evenly; a short one keeps all its words and gives the remainder to the others, and a long one is
    cut at a sentence or clause break (smart_cut). With too many to give each MID_MIN_SHARE words, an evenly spaced
    sample across the session is kept. Words still unused go back to first, last and recap. A row with no
    midPrompts (older scans) just splits the budget."""
    from scan import search_words  # same folder; one cleaning rule for prompts and recap
    first, last, recap = (search_words(r.get(k)) for k in ("firstPrompt", "lastPrompt", "awaySummary"))
    if r.get("lastPrompt") == r.get("firstPrompt"):
        last = []
    fixed = {"first": first, "last": last, "recap": recap}
    caps = {k: min(len(w), SEARCH_RESERVE[k]) for k, w in fixed.items()}
    left = SEARCH_WORDS - sum(caps.values())
    mids = [m.split() for m in (r.get("midPrompts") or [])]
    if mids and left // len(mids) < MID_MIN_SHARE:  # too many: keep an evenly spaced sample
        k = max(1, left // MID_MIN_SHARE)
        idx = sorted({round(i * (len(mids) - 1) / max(1, k - 1)) for i in range(k)}) if k > 1 else [len(mids) // 2]
        mids = [mids[i] for i in idx]
    mcaps = fill([len(m) for m in mids], left)
    left -= sum(mcaps)
    for k, add in zip(fixed, fill([len(w) - caps[k] for k, w in fixed.items()], left)):
        caps[k] += add
    parts = [smart_cut(fixed["first"], caps["first"])]
    parts += [smart_cut(m, c) for m, c in zip(mids, mcaps)]
    parts += [smart_cut(fixed["last"], caps["last"]), smart_cut(fixed["recap"], caps["recap"])]
    return " ¶ ".join(x for x in parts if x.strip(" …")) or None
KEEP_DONE_DAYS = 7


def opt(args, name):
    if name in args:
        i = args.index(name)
        val = args[i + 1]
        del args[i : i + 2]
        return val
    return None


def load_prev(path):
    return load_prev_doc(path).get("sessions", {})


def load_prev_doc(path):
    if not path or not Path(path).exists():
        return {}
    return json.loads(Path(path).read_text())


def load_marks(marks_dir):
    marks = {}
    if marks_dir and Path(marks_dir).is_dir():
        for f in Path(marks_dir).glob("*.json"):
            try:
                m = json.loads(f.read_text())
            except json.JSONDecodeError:
                continue
            marks[m.get("id") or f.stem] = m.get("data", m) if isinstance(m.get("data"), dict) else m
    return marks


def new_note(mark, since):
    """Alex's note text if he saved it after `since` (the previous snapshot), else None."""
    if not mark or not mark.get("note"):
        return None
    return mark["note"] if not since or (mark.get("noteAt") or "") > since else None


def apply_title(row, a, p, own):
    """Use the snapshot's title (a[3], else the last one written) unless Alex named the session himself.
    Claude Code's own title stays searchable."""
    if row.get("titleCustom"):
        row.pop("boardTitle", None)
        return
    t = (a[3] if a and len(a) > 3 else None) or p.get("boardTitle")
    if not t:
        return
    row["title"] = row["boardTitle"] = t
    own = p.get("ownTitle") if own == t else own  # a carried-over row already holds the board title
    if own and own != t:
        row["ownTitle"] = own
        if own not in (row.get("search") or ""):
            row["search"] = own + " ¶ " + (row.get("search") or "")


def plan(args):
    prev_doc = load_prev_doc(opt(args, "--prev"))
    prev = prev_doc.get("sessions", {})
    since = prev_doc.get("at")
    marks = load_marks(opt(args, "--marks"))
    scan = json.loads(Path(args[0]).read_text())
    seen = {r["id"] for r in scan}
    n = 0
    for r in scan:
        if r.get("boardOnly") and not r.get("isThisSession"):
            continue
        p = prev.get(r["id"])
        note = new_note(marks.get(r["id"]), since)
        if not note and p and p.get("summary") and p.get("lastActivity") == r.get("lastActivity") and not r.get("isThisSession"):
            continue
        n += 1
        flag = "DONE" if r.get("doneClean") else ("ran /done, then more" if r.get("ranDone") else "")
        print(f"## {r['id'][:8]} {r['account']} guess={r['status']} reg={r.get('regStatus')} "
              f"last={(r.get('lastActivity') or '')[:16]} prompts={r['prompts']} {flag} | {r.get('title')}{' (named by Alex: keep)' if r.get('titleCustom') else ''}")
        if p:
            print(f"  previous: [{p.get('status')}] {p.get('summary')} | next: {p.get('next')}"
                  + (f" | title: {p['boardTitle']}" if p.get("boardTitle") else ""))
        first, last = (r.get("firstPrompt") or "")[:200], (r.get("lastPrompt") or "")[:200]
        print(f"  first> {first}")
        if last != first:
            print(f"  last>  {last}")
        if r.get("awaySummary"):
            print(f"  recap: {r['awaySummary'][:320]}")
        print(f"  reply: …{(r.get('lastAssistant') or '')[-(200 if r.get('awaySummary') else 320):]}")
        if note:
            print(f"  ALEX'S NOTE: {note}")
    # Closed sessions (kept from the previous snapshot) that got a new note.
    for sid, p in prev.items():
        note = new_note(marks.get(sid), since)
        if sid in seen or not note:
            continue
        n += 1
        print(f"## {sid[:8]} {p.get('account')} not running last={(p.get('lastActivity') or '')[:16]} | {p.get('title')}")
        print(f"  previous: [{p.get('status')}] {p.get('summary')} | next: {p.get('next')}")
        print(f"  ALEX'S NOTE: {note}")
    print(f"\n{n} of {len(scan)} sessions need an assessment.", file=sys.stderr)


def build(args):
    prev = load_prev(opt(args, "--prev"))
    marks_dir = opt(args, "--marks")
    closing = "--closing" in args
    args = [a for a in args if a != "--closing"]
    scan_path, assess_path, out_path = args
    scan = json.loads(Path(scan_path).read_text())
    assess = json.loads(Path(assess_path).read_text()) if Path(assess_path).exists() else {}
    marks = load_marks(marks_dir)
    now = datetime.now(timezone.utc)
    rows, unassessed = {}, []
    board_only = {r["id"] for r in scan if r.get("boardOnly") and not r.get("isThisSession")}
    for r in scan:
        sid = r["id"]
        if r.get("boardOnly") and not r.get("isThisSession"):
            continue  # a session that only ran /sessions; the snapshot after it concludes it
        row = {k: r.get(k) for k in SCAN_FIELDS}
        p = prev.get(sid, {})
        a = assess.get(sid) or assess.get(sid[:8])
        if a:
            row["status"], row["summary"], row["next"] = a[:3]
        elif p.get("summary"):
            row["status"], row["summary"], row["next"] = p.get("status"), p.get("summary"), p.get("next")
        else:
            row["status"], row["summary"], row["next"] = r.get("status"), None, None
            unassessed.append(sid)
        if r.get("doneClean"):
            row["status"] = "done"
        row["search"] = search_text(r) or p.get("search")
        apply_title(row, a, p, r.get("title"))
        row["firstSeen"] = p.get("firstSeen") or now.isoformat()
        if not r.get("alive"):
            row["closedAt"] = p.get("closedAt") or now.isoformat()
        rows[sid] = row
    for sid, p in prev.items():
        if sid in rows or p.get("boardOnly") or sid in board_only:
            continue
        row = dict(p)
        a = assess.get(sid) or assess.get(sid[:8])
        if a:  # a closed session re-assessed because of a new note from Alex
            row["status"], row["summary"], row["next"] = a[:3]
            apply_title(row, a, p, p.get("title"))
        row["alive"] = False
        row["closedAt"] = p.get("closedAt") or now.isoformat()
        rows[sid] = row
    if closing:  # about to reboot: every session is about to stop
        for row in rows.values():
            if row.get("alive"):
                row["alive"] = False
                row["closedAt"] = now.isoformat()
                row["closedBy"] = "reboot"
    # Drop finished history: done (clean /done or marked) and not running for a week. Pinned rows stay.
    for sid in list(rows):
        row = rows[sid]
        done = row.get("status") == "done" or (marks.get(sid) or {}).get("done")
        closed = row.get("closedAt")
        if (marks.get(sid) or {}).get("pinned"):
            continue
        if done and not row.get("alive") and closed:
            if now - datetime.fromisoformat(closed.replace("Z", "+00:00")) > timedelta(days=KEEP_DONE_DAYS):
                del rows[sid]
    doc_id = now.strftime("%Y%m%dT%H%M%SZ")
    Path(out_path).write_text(json.dumps({"at": now.isoformat(), "sessions": rows}, ensure_ascii=False))
    print(json.dumps({"doc_id": doc_id, "file": out_path, "rows": len(rows),
                      "running": sum(1 for r in rows.values() if r.get("alive")),
                      "unassessed": unassessed}, indent=1))


def ops(args):
    doc = json.loads(Path(args[0]).read_text())
    rows = doc["sessions"]
    stamp = datetime.fromisoformat(doc["at"]).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    missing = [k[:8] for k, v in rows.items() if not v.get("resume") or not v.get("web")]
    if missing:
        print("note: no resume/web link on " + ", ".join(missing) + " (fine if Remote Control was off)", file=sys.stderr)
    op = {"op": "set", "path": "scans/" + stamp, "data": {"at": doc["at"], "sessions": rows}}
    print(json.dumps([op], ensure_ascii=False, separators=(",", ":")))


def tail(args):
    from scan import text_of, user_prompt
    sid, n = args[0], int(args[1]) if len(args) > 1 else 6
    hits = [p for base in (Path.home() / ".claude", Path.home() / ".claude-scriptura")
            for p in (base / "projects").glob(f"*/{sid}*.jsonl")]
    if not hits:
        sys.exit(f"no transcript for {sid}")
    turns = []
    with open(max(hits, key=lambda p: p.stat().st_mtime), encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e.get("isSidechain"):
                continue
            if e.get("type") == "user":
                t = user_prompt(e)
                who = "ALEX"
            elif e.get("type") == "assistant":
                t = text_of((e.get("message") or {}).get("content") or []).strip()
                who = "CLAUDE"
            else:
                continue
            if t:
                turns.append(f"{who}: {t[:600]}" + (" …" if len(t) > 600 else ""))
    print("\n\n".join(turns[-n:]))


if __name__ == "__main__":
    a = sys.argv[1:]
    cmds = {"plan": plan, "build": build, "ops": ops, "tail": tail}
    if not a or a[0] not in cmds:
        sys.exit(__doc__)
    cmds[a[0]](a[1:])
