---
name: cto-dispatch
description: Run CamDot's job queue (.cursor/job.json): the cto plans and assigns, specialist agents do the jobs and record results. Use when the user mentions job.json, CTO, dispatch, assigning a task or running queued jobs.
---

# CTO dispatch

One queue, `.cursor/job.json`, shared with the Cursor setup. Change it only through the script, which locks the file:

```bash
python .claude/skills/cto-dispatch/scripts/jobs.py list
```

1. **Assign.** The `cto` agent splits the request into jobs (`add --as cto`), each with an assignee, acceptance and dependencies. A code change gets a `qa-tester` job that depends on it, and download code also gets a `reviewer` job.
2. **Wait for the go-ahead.** `policy.auto_start` is false: run jobs only when the user says to.
3. **Run.** The main session launches each ready job's assignee with the job id (at most `policy.max_parallel` together). Two jobs that edit the same files run one after the other.
4. **Record.** Each agent marks its own job `in_progress`, then `done` or `blocked` with notes (`set --as <role>`).
5. **Report** what ran, the test results, and what is blocked or next.
