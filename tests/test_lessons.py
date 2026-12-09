"""Tests for lessons.py. Run: python3 -I tests/test_lessons.py  (from the lessons-loop folder)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "lessons.py"


def user(text, **kw):
    return {"type": "user", "message": {"role": "user", "content": text}, **kw}


def run(home, rules, *args, stdin=None):
    env = dict(os.environ, LESSONS_HOME=str(home), RULES_DIR=str(rules), SKILLS_DIR=str(Path(rules).parent / "skills"),
               WORKFLOWS_DIR=str(Path(rules).parent / "skills" / "workflows"))
    return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], input=stdin, text=True,
                          capture_output=True, env=env)


class Lessons(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home, self.rules = self.tmp / "lessons", self.tmp / "rules"

    def transcript(self, records, name="t.jsonl"):
        p = self.tmp / name
        p.write_text("".join(json.dumps(r) + "\n" for r in records))
        return p

    def hook(self, path, sid="s1"):
        return run(self.home, self.rules, "capture",
                   stdin=json.dumps({"transcript_path": str(path), "session_id": sid, "cwd": "/x/proj"}))

    def inbox(self):
        p = self.home / "inbox.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def test_captures_only_human_typed_corrections(self):
        recs = [
            user("No, don't send it, draft only."),                                   # captured
            user("<system-reminder>Never do X. Don't do Y.</system-reminder>"),         # injected
            user([{"type": "tool_result", "content": "No, never mind"}]),              # tool result
            user("<pasted_content id='a'>you should never stop</pasted_content>"),     # pasted
            user("<task-notification>don't panic</task-notification>"),                 # injected
            user("Please build the report", isMeta=True),                               # meta
            user("Run the sweep for me"),                                               # not a signal
            user("Perfect, keep doing it that way."),                                   # confirmation
            user("x " * 400 + "never"),                                                 # too long
        ]
        self.assertEqual(self.hook(self.transcript(recs)).returncode, 0)
        kinds = [(i["kind"], i["text"][:20]) for i in self.inbox()]
        self.assertEqual(kinds, [("correction", "No, don't send it, d"), ("confirmation", "Perfect, keep doing ")])

    def test_second_run_does_not_duplicate(self):
        t = self.transcript([user("Never paste codes into reports.")])
        self.hook(t)
        self.hook(t)
        self.assertEqual(len(self.inbox()), 1)

    def test_secret_like_text_is_not_stored(self):
        fake = "gh" + "p_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
        self.hook(self.transcript([user("No, don't use token " + fake)]))
        self.assertEqual(self.inbox(), [])

    def test_bad_input_fails_open(self):
        self.assertEqual(run(self.home, self.rules, "capture", stdin="not json").returncode, 0)

    def test_score_draft_approve_flow(self):
        self.hook(self.transcript([user("Never send emails without asking me first.")], "a.jsonl"), "s1")
        self.hook(self.transcript([user("Don't send emails without asking first.")], "b.jsonl"), "s2")
        score = run(self.home, self.rules, "score").stdout
        self.assertIn("READY", score)
        lesson = self.inbox()[0]["id"]
        d = run(self.home, self.rules, "draft", lesson, "ask-before-send", "--paths", "**/SKILL.md,**/*.md")
        self.assertEqual(d.returncode, 0, d.stdout)
        # still has TODOs: approve must refuse and write nothing
        self.assertEqual(run(self.home, self.rules, "approve", "ask-before-send").returncode, 1)
        self.assertFalse((self.rules / "ask-before-send.md").exists())
        draft = self.home / "drafts" / "ask-before-send.md"
        draft.write_text(draft.read_text().replace("TODO (one sentence)", "ask before sending")
                         .replace("**Why:** TODO", "**Why:** it is outward-facing")
                         .replace("**How to apply:** TODO", "**How to apply:** draft first"))
        ok = run(self.home, self.rules, "approve", "ask-before-send")
        self.assertEqual(ok.returncode, 0, ok.stdout)
        text = (self.rules / "ask-before-send.md").read_text()
        self.assertTrue(text.startswith("---\npaths:"))
        # approving again must not overwrite
        self.assertEqual(run(self.home, self.rules, "approve", "ask-before-send").returncode, 2)


    def seed(self, rows):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "inbox.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))

    def row(self, i, text, session, days_old, kind="correction", strong=False):
        import time as _t
        return {"id": i, "time": _t.strftime("%Y-%m-%dT%H:%M:%S", _t.localtime(_t.time() - days_old * 86400)),
                "session": session, "project": "p", "kind": kind, "strong": strong, "text": text}

    def archive(self):
        p = self.home / "archive.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []

    def test_same_text_in_two_sessions_counts_as_recurrence(self):
        self.hook(self.transcript([user("Never paste codes into reports.")], "a.jsonl"), "s1")
        self.hook(self.transcript([user("Never paste codes into reports.")], "b.jsonl"), "s2")
        self.assertEqual(len(self.inbox()), 2)
        self.assertIn("READY", run(self.home, self.rules, "score").stdout)

    def test_archive_moves_stale_unready_but_keeps_ready_and_recent(self):
        self.seed([
            self.row("aaaaaaaaaa", "Use shorter summaries for status updates", "s1", 30),          # stale, single
            self.row("bbbbbbbbbb", "Never send mail without asking first", "s2", 30, strong=True),  # seen in 2 sessions -> READY
            self.row("dddddddddd", "Never send mail without asking me first", "s4", 30, strong=True),
            self.row("cccccccccc", "Prefer tables for comparison output", "s3", 2),                # recent
        ])
        out = run(self.home, self.rules, "archive").stdout
        self.assertIn("Archived 1", out)
        self.assertEqual([a["id"] for a in self.archive()], ["aaaaaaaaaa"])
        self.assertEqual(sorted(x["id"] for x in self.inbox()), ["bbbbbbbbbb", "cccccccccc", "dddddddddd"])

    def test_recurrence_restores_archived_lesson_and_becomes_ready(self):
        self.seed([self.row("aaaaaaaaaa", "Keep status summaries short and scannable", "s1", 30)])
        run(self.home, self.rules, "archive")
        self.assertEqual(self.inbox(), [])
        self.hook(self.transcript([user("Again, keep the status summaries short and scannable.")]), "s9")
        ids = {x["id"] for x in self.inbox()}
        self.assertIn("aaaaaaaaaa", ids)                     # restored
        self.assertEqual(self.archive(), [])
        self.assertIn("READY", run(self.home, self.rules, "score").stdout)

    def test_approve_archives_the_promoted_cluster(self):
        self.seed([self.row("aaaaaaaaaa", "Never send emails without asking first", "s1", 1, strong=True),
                   self.row("bbbbbbbbbb", "Don't send emails without asking first", "s2", 1, strong=True),
                   self.row("cccccccccc", "Prefer tables for comparison output", "s3", 1)])
        run(self.home, self.rules, "draft", "aaaaaaaaaa", "ask-first", "--paths", "**/SKILL.md")
        d = self.home / "drafts" / "ask-first.md"
        d.write_text(d.read_text().replace("TODO (one sentence)", "ask first").replace("**Why:** TODO", "**Why:** x")
                     .replace("**How to apply:** TODO", "**How to apply:** y"))
        self.assertEqual(run(self.home, self.rules, "approve", "ask-first").returncode, 0)
        self.assertEqual([x["id"] for x in self.inbox()], ["cccccccccc"])
        self.assertTrue(all(a["reason"].startswith("promoted") for a in self.archive()))
        self.assertEqual(len(self.archive()), 2)


    def two_lessons(self):
        self.seed([self.row("aaaaaaaaaa", "Whenever I ask for a status brief, lead with blockers first", "s1", 1, strong=True),
                   self.row("bbbbbbbbbb", "When I ask for a status brief, lead with blockers first", "s2", 1, strong=True)])

    def test_skill_promotion_checks_gate_and_never_autolinks(self):
        self.two_lessons()
        self.assertEqual(run(self.home, self.rules, "draft", "aaaaaaaaaa", "status-brief", "--as", "skill").returncode, 0)
        self.assertEqual(run(self.home, self.rules, "approve", "status-brief").returncode, 1)   # TODO markers
        d = self.home / "drafts" / "skills" / "status-brief" / "SKILL.md"
        d.write_text("---\nname: status-brief\ndescription: Writes a short status brief that leads with blockers. "
                     "Use when the user asks for a status brief or update.\nallowed-tools: Read\n---\n\n# Status brief\n\n"
                     "One job: write a brief.\n\n## Steps\n1. Lead with blockers.\n\n## When an input is missing\nAsk.\n\n"
                     "## Never\nSend it; draft first.\n\n<!-- source lesson aaaaaaaaaa from 2026-12-05 -->\n")
        ok = run(self.home, self.rules, "approve", "status-brief")
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertTrue((self.tmp / "skills" / "status-brief" / "SKILL.md").exists())
        self.assertIn("ln -s", ok.stdout)                       # tells the user; does not link by itself
        self.assertEqual(self.inbox(), [])                       # cluster archived
        self.assertTrue(all(a["reason"].startswith("promoted to skill") for a in self.archive()))

    def test_missing_gate_is_reported_not_hidden(self):
        import shutil
        lone = self.tmp / "ll" / "scripts"
        lone.mkdir(parents=True)
        shutil.copy(SCRIPT, lone / "lessons.py")          # a copy with no skillgate.py anywhere it looks
        env = dict(os.environ, HOME=str(self.tmp), LESSONS_HOME=str(self.home), RULES_DIR=str(self.rules),
                   SKILLS_DIR=str(self.tmp / "skills"), WORKFLOWS_DIR=str(self.tmp / "skills" / "workflows"))
        env.pop("SKILLGATE_PATH", None)

        def lone_run(*a):
            return subprocess.run([sys.executable, "-I", str(lone / "lessons.py"), *a], text=True, capture_output=True, env=env)
        self.two_lessons()
        self.assertEqual(lone_run("draft", "aaaaaaaaaa", "status-brief", "--as", "skill").returncode, 0)
        d = self.home / "drafts" / "skills" / "status-brief" / "SKILL.md"
        d.write_text("---\nname: status-brief\ndescription: Writes a short status brief. Use when the user asks for one.\n"
                     "allowed-tools: Read\n---\n\n# Status brief\n\nOne job: write a brief.\n")
        ok = lone_run("approve", "status-brief")
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertIn("skillgate.py was not found", ok.stdout)

    def test_capture_survives_bad_transcripts(self):
        bad_bytes = self.tmp / "bad.jsonl"
        bad_bytes.write_bytes(b"\xff\xfe not utf8 \x80\n")
        odd = self.transcript([["not", "an", "object"], 7, {"type": "user", "message": "plain string"}], name="odd.jsonl")
        for path in (bad_bytes, odd):
            r = self.hook(path)
            self.assertEqual((r.returncode, r.stderr), (0, ""), path.name)

    def test_approve_cannot_escape_the_rules_folder(self):
        self.rules.mkdir(parents=True)
        (self.home / "drafts").mkdir(parents=True)
        (self.home / "drafts" / "y.md").write_text("never do x\n")
        r = run(self.home, self.rules, "approve", "../drafts/y")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.tmp / "drafts").exists())
        self.assertEqual(list(self.rules.iterdir()), [])

    def test_skill_with_gate_errors_is_refused(self):
        self.two_lessons()
        run(self.home, self.rules, "draft", "aaaaaaaaaa", "bad-skill", "--as", "skill")
        d = self.home / "drafts" / "skills" / "bad-skill" / "SKILL.md"
        d.write_text("---\nname: wrong-name\ndescription: Use when asked. Does a thing for the user in a clear way.\n---\n\n# X\n"
                     "<!-- source lesson aaaaaaaaaa from 2026-12-05 -->\n")
        r = run(self.home, self.rules, "approve", "bad-skill")
        self.assertEqual(r.returncode, 1)
        self.assertIn("skill-gate", r.stdout)
        self.assertFalse((self.tmp / "skills" / "bad-skill").exists())

    def test_workflow_needs_exactly_one_check(self):
        self.two_lessons()
        self.assertEqual(run(self.home, self.rules, "draft", "aaaaaaaaaa", "weekly-pass", "--as", "workflow").returncode, 0)
        d = self.home / "drafts" / "workflows" / "weekly-pass" / "CONTEXT.md"
        good = ("# weekly-pass - weekly review\n\nOne job: review.\n\n## Inputs\n- Working (this run): `in.md`\n\n"
                "## Process\n1. Read.\n\n## Outputs\n- `out.md` -> `output/`\n\n## Check\nA person reads it.\n"
                "\n<!-- source lesson aaaaaaaaaa from 2026-12-05 -->\n")
        d.write_text(good + "\n## Check\nTwo checks is one too many.\n")
        self.assertEqual(run(self.home, self.rules, "approve", "weekly-pass").returncode, 1)
        d.write_text(good)
        self.assertEqual(run(self.home, self.rules, "approve", "weekly-pass").returncode, 0)
        self.assertTrue((self.tmp / "skills" / "workflows" / "weekly-pass" / "CONTEXT.md").exists())

    def test_rule_still_requires_paths(self):
        self.two_lessons()
        self.assertEqual(run(self.home, self.rules, "draft", "aaaaaaaaaa", "r1").returncode, 2)

    def test_score_hints_kind(self):
        self.seed([self.row("a1", "First run the checks, then review the output before sending", "s1", 1),
                   self.row("a2", "First run the checks, then review the output before sending it", "s2", 1),
                   self.row("a3", "First run the checks then review output before you send", "s3", 1),
                   self.row("b1", "Whenever I ask for a brief, keep it short", "s4", 1)])
        out = run(self.home, self.rules, "score").stdout
        self.assertIn("[workflow?]", out)
        self.assertIn("[skill?]", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
