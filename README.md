# lessons-loop

Turns the corrections you type to a coding agent into reviewed, path-scoped rules, skills or workflows, so the same mistake stops coming back. Standard library only. No network. Nothing changes until you run `approve`.

Built for [Claude Code](https://claude.com/claude-code): it reads the session transcript that a Stop hook points to.

## How it works
1. **Capture.** A Stop hook scans only text you typed (not system reminders, pasted material or tool output) and saves messages that look like corrections ("don't...", "I said...", "stop...") or confirmations ("keep doing that") to `~/.claude/lessons/inbox.jsonl`. It is built to fail open: if the input or the transcript is unreadable, the error is swallowed and the hook exits 0.
2. **Score.** `score` groups similar lessons. A group is READY when its score reaches 4: each session it appears in counts 2, each strongly worded message (never, always, don't) adds 1, and a repeat adds 1. A single mention stays on watch, but two strong messages in one session can qualify, so read them before drafting.
3. **Draft.** `draft <id> <name> --as rule|skill|workflow` writes a template with TODO markers into `~/.claude/lessons/drafts/`. Nothing is loaded yet.
4. **Approve.** `approve <name>` refuses leftover TODOs and secrets. Skills must also pass the bundled skill checker, and workflows must have exactly one `## Check` section. You fill in and review every draft; nothing is approved on your behalf. Read each draft before approving: the text you typed goes into it verbatim, and an approved rule loads as a standing instruction in future sessions.
5. **Archive.** `archive` moves stale lessons that never became READY into `archive.jsonl`, where nothing loads them. If a similar lesson shows up again, `capture` restores it so the repeat is counted. `review` runs score and archive together as a weekly pass.

## Install
Copy this folder somewhere stable (for Claude Code, `~/.claude/skills/lessons-loop` also makes it a skill), then add a second Stop hook entry to `~/.claude/settings.json`. Do not replace existing hooks:
```json
{ "hooks": { "Stop": [ { "hooks": [
  { "type": "command",
    "command": "python3 -I \"/path/to/lessons-loop/scripts/lessons.py\" capture",
    "timeout": 10 } ] } ] } }
```
Run the other commands from this folder: `python3 -I scripts/lessons.py <list|score|draft|approve|archive|review|archived>`.

Folders can be changed with `LESSONS_HOME` (default `~/.claude/lessons`), `RULES_DIR` (`~/.claude/rules`), `SKILLS_DIR` (`~/.claude/skills`) and `WORKFLOWS_DIR` (`<SKILLS_DIR>/workflows`).

## What it stores
Messages you typed that match a correction or confirmation pattern, up to 600 characters each, with the session id, time, and the name of the folder you were working in, plus a small `state.json` that records how far into each session it has read. All local, in the lessons folder. It ignores tool results and system-injected tags, but untagged pasted text under 600 characters can still be captured. Because it stores what you typed, an email address or file path in a correction is stored too (see Limits).

## Limits
- **Keyword detection.** Some captures are noise and some corrections are missed. The score step and your approval are the filter.
- **The secret check is narrow.** It uses the bundled `scripts/skillgate.py`, which looks for credential shapes (API keys, tokens, private keys). Text that trips it is skipped. It does **not** screen emails, phone numbers or home paths in captured lessons, so review `inbox.jsonl` and every draft before you share a rule. Skill drafts do get the full skill checker, which does flag emails, paths and phone numbers.
- **If `skillgate.py` cannot be found** (set `SKILLGATE_PATH`, or keep the copy beside the script), capture skips the secret check, and `approve` prints a warning that the skill check was skipped.
- **It rereads the whole transcript on every Stop** (it only analyses new records, but it has no size cap), so very long sessions cost a little each time.
- **The missing-scanner warning** appears on `approve` for every kind of draft, but `capture` skips the secret check silently.
- **Claude Code only.** It depends on Claude Code's hook input and transcript format.
- **Pattern matching, not understanding.** It cannot tell why you corrected something.

## Tests
```bash
python3 -I tests/test_lessons.py    # 17 tests
```

## License
MIT.
