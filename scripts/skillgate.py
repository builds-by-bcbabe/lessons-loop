#!/usr/bin/env python3
"""skill-gate: check a skill before it is shared, and block secrets from being written.

Standard library only. Run with: python3 -I skillgate.py <command> ...

Commands
  check <path>...      Check skill folders (or SKILL.md files). Exit 1 on any error.
  scan <path>...       Scan files or folders for secrets. Exit 1 on any finding.
  hook-secrets         PreToolUse hook (Write/Edit). Reads JSON on stdin; exit 2 blocks the write.
  hook-skill           PostToolUse hook (Write/Edit). Checks a just-written SKILL.md; exit 2 reports errors.

Personal terms (employer names, usernames, internal system names) are NOT in this repo.
Put them one per line in ~/.config/skill-gate/banned-terms.txt (or the file named by
SKILL_GATE_BANNED). They are matched case-insensitively against every text file in a skill.
"""
import json
import os
import re
import sys
from pathlib import Path

TEXT_SUFFIXES = {".md", ".txt", ".json", ".yml", ".yaml", ".py", ".sh", ".js", ".mjs", ".ts", ".html",
                 ".css", ".toml", ".swift", ".cfg", ".ini", ".plist", ""}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".trash", "_archive"}
MAX_BYTES = 1_000_000

# name, regex. Values are never printed in full.
SECRET_PATTERNS = [
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}\b")),
    ("api-key-sk", re.compile(r"\bsk-[A-Za-z0-9]{32,}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY(?: BLOCK)?-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/\-]{25,}=*")),
    ("assigned-secret", re.compile(
        r"(?i)\b(?:api[_-]?key|secret|token|passwd|password|client[_-]?secret)\b\s*[:=]\s*['\"]?([A-Za-z0-9/+_\-.]{16,})")),
]
PLACEHOLDER = re.compile(r"(?i)(your[_-]|<[^>]+>|example|placeholder|changeme|xxxx|\*{4}|\.\.\.|\$\{|\$\(|%s|redacted|dummy|fake)")

HOME_PATH = re.compile(r"(?:/Users/[A-Za-z0-9._-]+|/home/[A-Za-z0-9._-]+|C:\\Users\\[A-Za-z0-9._-]+)")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)")
EMAIL_OK = re.compile(r"(?i)(@example\.(com|org|net)$|^noreply@|^no-reply@|@users\.noreply\.github\.com$|^you@|^name@|^user@)")
SHELL_USE = re.compile(r"```(?:bash|sh|zsh|shell|console)\b|`(?:python3?|bash|sh|curl|git|npm|node|swift|osascript|open|cp|mv|rm)\s")
OUTWARD = re.compile(r"(?i)\b(send|sends|post|posts|publish|delete|deletes|pay|purchase|submit)\b")
GUARD = re.compile(r"(?i)\b(ask|asks|confirm|confirmation|approval|approve|draft|never send|do not send|don't send|read-only|dry[- ]run)\b")


# ---------- helpers ----------
def banned_terms():
    p = Path(os.environ.get("SKILL_GATE_BANNED") or Path.home() / ".config" / "skill-gate" / "banned-terms.txt")
    try:
        return [t.strip() for t in p.read_text(encoding="utf-8").splitlines() if t.strip() and not t.startswith("#")]
    except OSError:
        return []


def redact(s):
    s = s.strip()
    return (s[:4] + "***") if len(s) > 6 else "***"


def iter_text_files(root):
    root = Path(root)
    if root.is_file():
        yield root
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix.lower() in TEXT_SUFFIXES and p.stat().st_size <= MAX_BYTES and not p.is_symlink():
                yield p


def read(p):
    try:
        return Path(p).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def scan_text(text):
    """Return [(line_no, kind, redacted_value)] for likely secrets in text."""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        for kind, rx in SECRET_PATTERNS:
            for m in rx.finditer(line):
                val = m.group(1) if m.groups() else m.group(0)
                if PLACEHOLDER.search(line) or PLACEHOLDER.search(val):
                    continue
                if kind == "assigned-secret" and not (re.search(r"\d", val) and re.search(r"[A-Za-z]", val)):
                    continue  # plain words are not credentials
                out.append((i, kind, redact(val)))
    return out


def parse_frontmatter(text):
    m = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", text, re.S)
    if not m:
        return None, text
    fm, key = {}, None
    for line in m.group(1).splitlines():
        km = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if km and not line.startswith((" ", "\t")):
            key, val = km.group(1), km.group(2).strip()
            fm[key] = "" if val in (">", ">-", "|", "|-") else val.strip("\"'")
        elif key and line.strip():
            fm[key] = (fm[key] + " " + line.strip()).strip()
    return fm, text[m.end():]


# ---------- checks ----------
def check_skill(path):
    """Return (errors, warnings) for one skill folder or SKILL.md."""
    p = Path(path)
    folder = p.parent if p.is_file() else p
    errors, warns = [], []
    skill_md = folder / "SKILL.md"
    text = read(skill_md)
    if text is None:
        return [f"{folder.name}: no readable SKILL.md"], []
    fm, body = parse_frontmatter(text)
    if fm is None:
        errors.append("SKILL.md has no frontmatter block (--- ... ---)")
        fm = {}
    real_name = Path(os.path.realpath(folder)).name
    if not fm.get("name"):
        errors.append("frontmatter missing `name`")
    elif fm["name"] not in (folder.name, real_name):
        errors.append(f"`name` is '{fm['name']}' but the folder is '{folder.name}'")
    desc = fm.get("description", "")
    if not desc:
        errors.append("frontmatter missing `description`")
    elif len(desc) < 40:
        warns.append("description is very short; say what it does and when to use it")
    elif not re.search(r"(?i)\b(use when|use for|use this|when the user|triggers?|phrases?)\b", desc):
        warns.append("description has no trigger wording (e.g. 'Use when ...')")
    if SHELL_USE.search(text):
        tools = fm.get("allowed-tools", "")
        if not tools:
            errors.append("instructions run shell commands but frontmatter has no `allowed-tools` (needs Bash)")
        elif "bash" not in tools.lower():
            errors.append("instructions run shell commands but `allowed-tools` does not include Bash")
    if OUTWARD.search(body) and not GUARD.search(body):
        warns.append("mentions send/post/delete/pay but never says to ask, confirm or draft first")
    terms = banned_terms()
    for f in iter_text_files(folder):
        t = read(f)
        if t is None:
            continue
        rel = f.relative_to(folder)
        for ln, kind, val in scan_text(t):
            errors.append(f"{rel}:{ln} possible secret ({kind}) {val}")
        for ln, line in enumerate(t.splitlines(), 1):
            for hp in HOME_PATH.finditer(line):
                errors.append(f"{rel}:{ln} absolute home path ({redact(hp.group(0))}); use ~ or a config value")
            for em in EMAIL.finditer(line):
                if not EMAIL_OK.search(em.group(0)):
                    errors.append(f"{rel}:{ln} email address ({redact(em.group(0))})")
            if PHONE.search(line):
                errors.append(f"{rel}:{ln} phone number")
            low = line.lower()
            for term in terms:
                if term.lower() in low:
                    errors.append(f"{rel}:{ln} banned term from your local list ('{term[:2]}***')")
    if not terms:
        warns.append("no local banned-terms list found (~/.config/skill-gate/banned-terms.txt); employer and "
                     "username checks were skipped")
    return errors, warns


def cmd_check(paths):
    bad = 0
    for raw in paths:
        p = Path(raw).expanduser()
        folders = [p] if (p / "SKILL.md").exists() or p.name == "SKILL.md" else \
            [d for d in sorted(p.iterdir()) if (d / "SKILL.md").exists()] if p.is_dir() else []
        if not folders:
            print(f"?? {raw}: no skill found")
            bad += 1
            continue
        for fld in folders:
            errors, warns = check_skill(fld)
            tag = "FAIL" if errors else ("WARN" if warns else "PASS")
            print(f"{tag}  {Path(os.path.realpath(fld)).name if Path(fld).is_dir() else Path(os.path.realpath(fld)).parent.name}")
            for e in errors:
                print(f"   error: {e}")
            for w in warns:
                print(f"   warn:  {w}")
            bad += bool(errors)
    return 1 if bad else 0


def cmd_scan(paths):
    found = 0
    for raw in paths:
        for f in iter_text_files(Path(raw).expanduser()):
            t = read(f)
            if t is None:
                continue
            for ln, kind, val in scan_text(t):
                print(f"{f}:{ln}: {kind} {val}")
                found += 1
    print(f"{found} possible secret(s) found" if found else "clean: no secrets found")
    return 1 if found else 0


def stdin_json():
    try:
        return json.load(sys.stdin)
    except (ValueError, OSError):
        return {}


def hook_secrets():
    data = stdin_json()
    ti = data.get("tool_input") or {}
    content = ti.get("content") or ti.get("new_string") or ""
    path = str(ti.get("file_path", ""))
    if not content or path.endswith((".example", ".sample", ".md.example")):
        return 0
    hits = scan_text(content)
    if not hits:
        return 0
    lines = ", ".join(f"line {ln} ({kind})" for ln, kind, _ in hits[:5])
    sys.stderr.write(
        f"skill-gate blocked this write to {path or 'a file'}: possible secret at {lines}. "
        "Reference the secret by name (an environment variable or password-manager item) instead of "
        "writing the value, then retry.\n")
    return 2


def hook_skill():
    data = stdin_json()
    path = str((data.get("tool_input") or {}).get("file_path", ""))
    if not path.endswith("SKILL.md"):
        return 0
    errors, warns = check_skill(Path(path).parent)
    if not errors:
        return 0
    sys.stderr.write("skill-gate: " + path + " has problems:\n" + "\n".join("  " + e for e in errors) + "\n")
    return 2


def main(argv):
    if not argv or argv[0] not in {"check", "scan", "hook-secrets", "hook-skill"}:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd in {"check", "scan"} and not rest:
        print(f"usage: skillgate.py {cmd} <path>...")
        return 2
    return {"check": lambda: cmd_check(rest), "scan": lambda: cmd_scan(rest),
            "hook-secrets": hook_secrets, "hook-skill": hook_skill}[cmd]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
