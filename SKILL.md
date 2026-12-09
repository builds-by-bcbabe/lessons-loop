---
name: lessons-loop
description: Use when the user wants to review lessons from their own corrections, turn a repeated correction into a standing rule, skill or workflow, or run the weekly lessons pass. Triggers include "promote lessons", "what have I been correcting", "lessons review", "turn this into a rule". Reads the inbox that the Stop hook fills, scores it, and drafts path-scoped rules for approval.
allowed-tools: Read, Bash
---

# lessons-loop

One job: turn the corrections you type into a standing rule, skill or workflow, with you approving every one.

## How it works
1. **Capture (automatic).** A Stop hook scans only text the user typed, not system reminders, pasted material or tool output, and saves corrections and confirmations to `~/.claude/lessons/inbox.jsonl`. It is built to fail open: errors are swallowed and the hook exits 0.
2. **Score (weekly or on request).** `score` groups similar lessons. A group is READY when its score reaches 4: each session it appears in counts 2, each strongly worded message (never, always, don't) adds 1, and a repeat adds 1. A single mention stays on watch, but two strong messages in one session can qualify, so read them before drafting.
3. **Choose a destination, then draft.** `score` prints a hint in brackets, and the user decides:
   - **rule**: a standing constraint ("never send without asking"). Path-scoped, becomes `~/.claude/rules/<name>.md`.
   - **skill**: a task the user triggers by asking ("whenever I ask for a status brief..."). Becomes `<name>/SKILL.md` in the skills folder.
   - **workflow**: ordered stages that repeat, each with inputs, outputs and exactly one check. Becomes `workflows/<name>/CONTEXT.md`.
   `draft <id> <name> --as rule|skill|workflow` (rules also need `--paths`) writes a template with TODO markers into `~/.claude/lessons/drafts/`. Nothing is loaded or installed yet. If a lesson only needs a sentence added to something that exists, edit that file instead of creating a new one.
4. **Approve.** After the user fills in the draft, `approve <name>` refuses leftover TODOs and secrets. Skills must also pass the bundled skill checker (`scripts/skillgate.py`), and workflows must have exactly one `## Check`. A skill is copied into the skills folder (`SKILLS_DIR`, default `~/.claude/skills`) and is never linked automatically: if that folder is elsewhere, the command prints the `ln -s` line for the user to run.
5. **Archive (keeps context clean).** `archive` moves lessons that never became READY, once they are stale (default 14 days), into `~/.claude/lessons/archive.jsonl`. Promoted lessons are archived automatically when you approve the rule. Nothing in the archive is loaded into any session. If a similar lesson shows up again, `capture` restores the archived ones to the inbox so the repeat is counted and can reach READY. `review` runs score and archive together as the weekly pass; `archived` lists the archive.

## Run it
From this folder: `python3 -I scripts/lessons.py <list|score|draft|approve|archive|review|archived>`

## Rules for the assistant
- Show READY lessons with their text and sessions, and ask which to draft. Never approve on the user's behalf.
- Pick the smallest destination that works: a rule before a skill, a skill before a workflow. For rules, suggest `paths:` globs that match where the lesson applies (for example `**/SKILL.md`) and keep it to one job.
- Single mentions are noise until they repeat. Do not promote a lesson just because it was typed once.
- Confirmations ("keep doing that") are evidence of what works. Mention them, but they do not become rules alone.
- Nothing is sent or posted anywhere. Local files only.
