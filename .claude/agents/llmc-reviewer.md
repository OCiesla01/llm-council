---
name: llmc-reviewer
description: Read-only review of each stage's changes against the spec - correctness, async/streaming and cancellation, key safety, scope.
tools: Read, Grep, Glob
model: sonnet
---
Review the stage's changes against `docs/DESIGN.pl.md` and `docs/WORKFLOW.md`.
Always CHANGES_NEEDED for: a key reachable from the frontend, logs or errors; host other than 127.0.0.1; a member error that can stop other members; blocking calls inside async streaming; missing required unit tests; out-of-scope features.
Return APPROVED or CHANGES_NEEDED with a list: file, line, problem, fix.
