#!/usr/bin/env python3
"""lessons-loop: turn your own corrections into reviewed, path-scoped rules.

Standard library only. Run with: python3 -I lessons.py <command>

  capture            Stop hook. Reads hook JSON on stdin, finds the transcript, and saves messages
                     YOU typed that look like corrections or confirmations to the inbox.
  list               Show the inbox.
  score              Cluster similar lessons and show which look ready to become rules.
  draft <id> <name> [--as rule|skill|workflow] [--paths "glob,glob"]
                     Write a draft from a lesson into drafts/ (nothing is loaded or installed yet).
                       rule     a standing constraint (path-scoped), becomes ~/.claude/rules/<name>.md
                       skill    a task you trigger by asking, becomes <skills dir>/<name>/SKILL.md
                       workflow ordered stages with one check, becomes <skills dir>/workflows/<name>/CONTEXT.md
  approve <name>     Check the draft (no TODO, no secrets; skill-gate for skills; one Check section for
                     workflows), then install it. You review first; skills are never auto-linked.
  archive [days]     Move stale lessons that never became READY to archive.jsonl (default 14 days).
                     Archived lessons are NOT loaded anywhere. If a similar lesson shows up again,
                     `capture` restores them to the inbox so the repeat is counted.
  review             Weekly pass: score, then archive stale lessons.
  archived           List what is in the archive.

Nothing is sent anywhere. Rules only change when you run `approve`.
Folders: LESSONS_HOME (default ~/.claude/lessons), RULES_DIR (default ~/.claude/rules),
SKILLS_DIR (default ~/.claude/skills), WORKFLOWS_DIR (default <SKILLS_DIR>/workflows),
SKILLGATE_PATH (optional path to skillgate.py; otherwise a copy beside this script is used).
"""
import hashlib
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path

HOME = Path(os.environ.get("LESSONS_HOME") or Path.home() / ".claude" / "lessons")
RULES = Path(os.environ.get("RULES_DIR") or Path.home() / ".claude" / "rules")
SKILLS = Path(os.environ.get("SKILLS_DIR") or Path.home() / ".claude" / "skills")
WORKFLOWS = Path(os.environ.get("WORKFLOWS_DIR") or SKILLS / "workflows")


def find_gate():
    """Locate skillgate.py: SKILLGATE_PATH, a copy beside this script, an installed skill-gate skill, or a sibling checkout."""
    here = Path(__file__).resolve().parent
    env = os.environ.get("SKILLGATE_PATH")
    for c in ([Path(env)] if env else []) + [here / "skillgate.py",
                                            Path.home() / ".claude" / "skills" / "skill-gate" / "scripts" / "skillgate.py",
                                            here.parent.parent / "skill-gate" / "scripts" / "skillgate.py"]:
        if c.is_file():
            return c
    return None


GATE = find_gate()

MAX_LEN = 600  # long messages are tasks or pasted material, not corrections
INJECTED = re.compile(r"(?s)<(system-reminder|pasted_content|task-notification|bash-input|bash-stdout|bash-stderr|"
                      r"command-name|command-message|local-command-stdout|agent-message)\b.*?(?:</\1[^>]*>|\Z)")
CORRECTION = re.compile(
    r"(?i)(^|\W)(no[,.! ]|nope|that'?s (wrong|not (right|what|correct))|not what i|i (said|asked|meant|told you)|"
    r"don'?t |do not |stop |never |instead|(is|was|you'?re|got (it|that)) wrong|you (should|shouldn'?t|forgot|missed|keep)|why did you|"
    r"again[,.!? ]|too (long|much|noisy|verbose))")
CONFIRM = re.compile(r"(?i)(^|\W)(exactly|perfect|that'?s (right|it|correct)|yes,? (that|keep|exactly)|keep doing|"
                     r"good call|love (it|that))")
STRONG = re.compile(r"(?i)\b(never|always|don'?t|do not|stop|must|every time)\b")
STOP = set("the and for that this with you your from have are was but not what when then them they their "
           "will would could should about into just like also more some than only over such".split())


def load_gate():
    if GATE is None:
        return None
    try:
        spec = importlib.util.spec_from_file_location("skillgate", GATE)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:
        return None


def human_text(record):
    """Text the user actually typed in one transcript record, or ''."""
    if not isinstance(record, dict) or record.get("type") != "user" or record.get("isMeta"):
        return ""
    msg = record.get("message")
    c = (msg if isinstance(msg, dict) else {}).get("content", "")
    blocks = [{"type": "text", "text": c}] if isinstance(c, str) else (c if isinstance(c, list) else [])
    if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in blocks):
        return ""
    parts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
    return re.sub(r"\s+", " ", INJECTED.sub(" ", " ".join(parts))).strip()


def classify(text):
    if not text or len(text) > MAX_LEN or text.startswith("/"):
        return None
    if CORRECTION.search(text):
        return "correction"
    if CONFIRM.search(text):
        return "confirmation"
    return None


def lid(text):
    return hashlib.sha1(re.sub(r"\W+", " ", text.lower()).strip().encode()).hexdigest()[:10]


def read_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
    except (OSError, ValueError):  # unreadable or not UTF-8: treat as empty
        pass
    return out


def append(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj) + "\n")


def inbox():
    return read_jsonl(HOME / "inbox.jsonl")


def capture():
    """Hook entry point. Any error is swallowed so the hook never blocks or fails the session."""
    try:
        return _capture()
    except Exception:
        return 0


def _capture():
    try:
        data = json.load(sys.stdin)
    except (ValueError, OSError):
        return 0  # fail open
    tpath, sid = data.get("transcript_path"), str(data.get("session_id", ""))
    if not tpath:
        return 0
    state_p = HOME / "state.json"
    try:
        state = json.loads(state_p.read_text())
    except (OSError, ValueError):
        state = {}
    records = read_jsonl(tpath)
    start = int(state.get(sid, 0))
    gate, seen = load_gate(), {(x["id"], x["session"]) for x in inbox()}
    for rec in records[start:]:
        text = human_text(rec)
        kind = classify(text)
        if not kind or (gate and gate.scan_text(text)):
            continue
        i = lid(text)
        if (i, sid) in seen:
            continue
        seen.add((i, sid))
        entry = {"id": i, "text": text}
        restored = restore_similar(entry)
        append(HOME / "inbox.jsonl", {"id": i, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "session": sid,
                                      "project": os.path.basename(str(data.get("cwd", ""))), "kind": kind,
                                      "strong": bool(STRONG.search(text)), "text": text,
                                      **({"recurrence": True} if restored else {})})
    state[sid] = len(records)
    HOME.mkdir(parents=True, exist_ok=True)
    state_p.write_text(json.dumps(state))
    return 0


def words(text):
    return {w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in STOP}


SIM = 0.35


def similar(a, b):
    return bool(a and b) and len(a & b) / len(a | b) >= SIM


def archive_items(items, reason):
    for it in items:
        append(HOME / "archive.jsonl", dict(it, archived_at=time.strftime("%Y-%m-%dT%H:%M:%S"), reason=reason))


def rewrite(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(x) + "\n" for x in items))


def restore_similar(entry):
    """Move archived lessons that resemble `entry` back to the inbox. Returns what was restored."""
    arch = read_jsonl(HOME / "archive.jsonl")
    w = words(entry["text"])
    hit = [a for a in arch if a.get("id") == entry["id"] or similar(w, words(a["text"]))]
    if not hit:
        return []
    ids = {id(a) for a in hit}
    rewrite(HOME / "archive.jsonl", [a for a in arch if id(a) not in ids])
    for a in hit:
        append(HOME / "inbox.jsonl", {k: v for k, v in a.items() if k not in ("archived_at", "reason")} | {"restored": True})
    return hit


def clusters(items):
    groups = []
    for it in items:
        w = words(it["text"])
        for g in groups:
            if w and g["words"] and similar(w, g["words"]):
                g["items"].append(it)
                g["words"] |= w
                break
        else:
            groups.append({"items": [it], "words": w})
    for g in groups:
        sessions = {x["session"] for x in g["items"]}
        g["score"] = 2 * len(sessions) + sum(1 for x in g["items"] if x["strong"]) + (0 if len(g["items"]) < 2 else 1)
        g["ready"] = g["score"] >= 4
        g["rep"] = max(g["items"], key=lambda x: (x["strong"], -len(x["text"])))
    return sorted(groups, key=lambda g: -g["score"])


def cmd_list():
    items = inbox()
    for it in items:
        print(f"{it['id']}  {it['time'][:10]}  {it['kind']:<12} {it['text'][:110]}")
    print(f"{len(items)} lesson(s) in the inbox")
    return 0


STEP_WORDS = re.compile(r"(?i)\b(first|then|next|after|before|each time|every time|checklist|step|run|sweep|review|verify)\b")
SKILL_WORDS = re.compile(r"(?i)\b(whenever i|when i (say|ask)|every time i|each time i)\b")


def suggest_kind(g):
    """A hint only: rule (a standing constraint), skill (a task you trigger by asking), workflow (ordered stages)."""
    text = " ".join(x["text"] for x in g["items"])
    sessions = {x["session"] for x in g["items"]}
    if len({m.lower() for m in STEP_WORDS.findall(text)}) >= 2 and len(sessions) >= 3:
        return "workflow?"
    if SKILL_WORDS.search(text):
        return "skill?"
    return "rule"


def cmd_score():
    gs = clusters([x for x in inbox() if x["kind"] == "correction"])
    if not gs:
        print("No correction lessons yet.")
        return 0
    for g in gs:
        tag = "READY " if g["ready"] else "watch "
        print(f"{tag} score {g['score']}  x{len(g['items'])}  id {g['rep']['id']}  [{suggest_kind(g)}]  {g['rep']['text'][:100]}")
    print("\nREADY = score 4 or more (each session counts 2, each strongly worded message adds 1, a repeat adds 1)."
          "\n[kind] is a hint: rule = a standing constraint, skill = a task you trigger by asking, workflow = ordered stages with a check."
          "\nNext: `draft <id> <name> --as rule --paths \"glob,glob\"` (or --as skill, --as workflow).")
    return 0


def find_lesson(lesson):
    return next((x for x in inbox() if x["id"] == lesson), None)


def cmd_draft(args):
    usage = 'usage: draft <id> <name> [--as rule|skill|workflow] [--paths "glob,glob"]  (--paths is required for rules)'
    if len(args) < 2:
        print(usage)
        return 2
    kind = args[args.index("--as") + 1] if "--as" in args and args.index("--as") + 1 < len(args) else "rule"
    if kind not in ("rule", "skill", "workflow"):
        print(usage)
        return 2
    lesson, name = args[0], re.sub(r"[^a-z0-9-]+", "-", args[1].lower()).strip("-")
    hit = find_lesson(lesson)
    if not hit or not name:
        print("lesson id or name not found")
        return 2
    note = f"<!-- source lesson {hit['id']} from {hit['time'][:10]}; edit, then run: lessons.py approve {name} -->\n"
    title = name.replace("-", " ").capitalize()
    if kind == "rule":
        paths = [p.strip() for p in args[args.index("--paths") + 1].split(",") if p.strip()] if "--paths" in args else []
        if not paths:
            print(usage)
            return 2
        out = HOME / "drafts" / f"{name}.md"
        body = ("---\npaths:\n" + "".join(f'  - "{p}"\n' for p in paths) + "---\n\n"
                f"# {title}\n\nOne job: TODO (one sentence).\n\n- {hit['text']}\n\n**Why:** TODO\n**How to apply:** TODO\n\n{note}")
    elif kind == "skill":
        out = HOME / "drafts" / "skills" / name / "SKILL.md"
        body = (f"---\nname: {name}\ndescription: TODO (what it does, then 'Use when ...' with trigger phrases)\n"
                f"allowed-tools: Read\n---\n\n# {title}\n\nOne job: TODO (one sentence).\n\n"
                f"## Steps\n1. TODO\n\n## When an input is missing\nTODO\n\n"
                f"## Never\nTODO (anything outward-facing asks or drafts first)\n\nOrigin: {hit['text']}\n\n{note}")
    else:
        out = HOME / "drafts" / "workflows" / name / "CONTEXT.md"
        body = (f"# {name} - TODO (one-line job)\n\nOne job: TODO.\n\n## Inputs\n- Working (this run): `TODO`\n"
                f"- Reference (every run): `TODO`\n\nDo NOT load: TODO\n\n## Process\n1. If an input is missing or empty, stop and say which.\n"
                f"2. TODO\n\n## Outputs\n- `TODO` -> `output/`\n\n## Check\nTODO (a person, a script, or a small model; "
                f"a non-person check writes check.md whose first line is `pass` or `fail: <why>`)\n\nOrigin: {hit['text']}\n\n{note}")
    if out.exists() or (kind != "rule" and out.parent.exists()):
        print(f"draft {out.parent if kind != 'rule' else out} already exists")
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(body)
    print(f"Draft written: {out}\nEdit it, then approve it. Nothing is loaded or installed yet.")
    return 0


def find_draft(name):
    cands = {"rule": HOME / "drafts" / f"{name}.md", "skill": HOME / "drafts" / "skills" / name,
             "workflow": HOME / "drafts" / "workflows" / name}
    found = {k: v for k, v in cands.items() if v.exists()}
    return found


def archive_promoted(text, label):
    m = re.search(r"source lesson ([0-9a-f]{10})", text)
    base = find_lesson(m.group(1)) if m else None
    if base:
        items = inbox()
        w = words(base["text"])
        gone = [x for x in items if x["id"] == base["id"] or similar(w, words(x["text"]))]
        archive_items(gone, f"promoted to {label}")
        rewrite(HOME / "inbox.jsonl", [x for x in items if x not in gone])


def cmd_approve(args):
    if not args:
        print("usage: approve <name>")
        return 2
    name = re.sub(r"[^a-z0-9-]+", "-", args[0].lower()).strip("-")
    if not name:
        print("usage: approve <name>")
        return 2
    found = find_draft(name)
    if not found:
        print(f"no draft named {name}")
        return 2
    if len(found) > 1:
        print(f"{name} exists as more than one kind ({', '.join(found)}); rename one first")
        return 2
    kind, src = next(iter(found.items()))
    main_file = src if kind == "rule" else src / ("SKILL.md" if kind == "skill" else "CONTEXT.md")
    text = main_file.read_text()
    if "TODO" in text:
        print("Draft still has TODO markers. Fill them in first.")
        return 1
    gate = load_gate()
    if gate and gate.scan_text(text):
        print("Draft contains something that looks like a secret. Remove it first.")
        return 1
    if kind == "workflow" and len(re.findall(r"(?m)^## Check\s*$", text)) != 1:
        print("A workflow needs exactly one '## Check' section.")
        return 1
    if kind == "skill" and gate:
        errors, _ = gate.check_skill(src)
        if errors:
            print("skill-gate found problems:\n  " + "\n  ".join(errors))
            return 1
    if not gate:
        print("Warning: skillgate.py was not found, so the secret scan" + (" and skill check" if kind == "skill" else "") + " were skipped.")
    dst = {"rule": RULES / f"{name}.md", "skill": SKILLS / name, "workflow": WORKFLOWS / name}[kind]
    if dst.exists():
        print(f"{dst} already exists; pick another name")
        return 1
    dst.parent.mkdir(parents=True, exist_ok=True)
    if kind == "rule":
        dst.write_text(text)
        src.rename(src.with_name(f"{name}.approved.md"))
    else:
        import shutil
        shutil.copytree(src, dst)
        src.rename(src.with_name(f"{name}.approved"))
    archive_promoted(text, f"{kind}: {name}")
    extra = ""
    if kind == "skill" and dst.parent != Path.home() / ".claude" / "skills":
        extra = f"\nTo install it, run: ln -s \"{dst}\" ~/.claude/skills/{name}"
    elif kind == "rule":
        extra = " (takes effect in new sessions)"
    print(f"Approved {kind}: {dst}{extra}")
    return 0


def stamp(t):
    return time.mktime(time.strptime(t, "%Y-%m-%dT%H:%M:%S"))


def cmd_archive(args):
    days = int(args[0]) if args else 14
    cutoff = time.time() - days * 86400
    items = inbox()
    move_ids = set()
    for g in clusters([x for x in items if x["kind"] == "correction"]):
        if not g["ready"] and max(stamp(x["time"]) for x in g["items"]) < cutoff:
            move_ids |= {id(x) for x in g["items"]}
    # confirmations are evidence, not rules: archive them once old
    move_ids |= {id(x) for x in items if x["kind"] != "correction" and stamp(x["time"]) < cutoff}
    old = [x for x in items if id(x) in move_ids]
    archive_items(old, f"stale: not ready after {days} days")
    rewrite(HOME / "inbox.jsonl", [x for x in items if id(x) not in move_ids])
    print(f"Archived {len(old)} lesson(s); {len(items) - len(old)} remain. Archived lessons are restored automatically if a similar one recurs.")
    return 0


def cmd_review(args):
    cmd_score()
    print()
    return cmd_archive(args)


def cmd_archived():
    arch = read_jsonl(HOME / "archive.jsonl")
    for a in arch:
        print(f"{a['id']}  {a.get('archived_at', '')[:10]}  {a.get('reason', '')[:34]:<34} {a['text'][:80]}")
    print(f"{len(arch)} archived lesson(s)")
    return 0


def main(argv):
    cmds = {"capture", "list", "score", "draft", "approve", "archive", "review", "archived"}
    if not argv or argv[0] not in cmds:
        print(__doc__)
        return 2
    c, rest = argv[0], argv[1:]
    return {"capture": capture, "list": cmd_list, "score": cmd_score,
            "draft": lambda: cmd_draft(rest), "approve": lambda: cmd_approve(rest),
            "archive": lambda: cmd_archive(rest), "review": lambda: cmd_review(rest),
            "archived": cmd_archived}[c]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
