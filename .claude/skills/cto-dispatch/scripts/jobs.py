"""Read and update the job queue in .cursor/job.json. One queue for every agent.

    jobs.py list
    jobs.py show JOB-001
    jobs.py next qa-tester
    jobs.py add --as cto --title T --assignee R --prompt P --accept A [--depends ID] [--priority N]
    jobs.py set JOB-001 --as qa-tester --status done --notes "what ran and the result"
"""
import argparse
import contextlib
import json
import os
import sys
import time
from datetime import datetime, timezone

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
DEFAULT_QUEUE = os.path.join(ROOT, ".cursor", "job.json")
STATUSES = ("pending", "assigned", "in_progress", "blocked", "done", "cancelled")
MANAGER = "cto"


class QueueError(Exception):
    pass


def load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


@contextlib.contextmanager
def locked(path, wait=10.0):
    """One writer at a time, so agents running together do not lose each other's updates."""
    lock = path + ".lock"
    deadline = time.monotonic() + wait
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            if time.monotonic() > deadline:
                raise QueueError(f"{lock} is still there; delete it if no agent is writing")
            time.sleep(0.05)
    try:
        yield
    finally:
        os.remove(lock)


def save(path, data):
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(temp, path)


def find(data, job_id):
    for job in data["jobs"]:
        if job["id"] == job_id:
            return job
    raise QueueError(f"no job {job_id}")


def waiting_on(data, job):
    return [dep for dep in job.get("depends_on", []) if find(data, dep)["status"] != "done"]


def ready(data, assignee):
    jobs = [job for job in data["jobs"]
            if job["assignee"] == assignee and job["status"] in ("pending", "assigned")
            and not waiting_on(data, job)]
    return sorted(jobs, key=lambda job: (job["priority"], job["id"]))


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def add(path, role, title, assignee, prompt, accept, depends=(), priority=2, files=()):
    if role != MANAGER:
        raise QueueError("only the cto adds and assigns jobs")
    with locked(path):
        data = load(path)
        if assignee not in data["agents"]:
            raise QueueError(f"unknown assignee {assignee}")
        for dep in depends:
            find(data, dep)
        numbers = [int(job["id"].split("-")[1]) for job in data["jobs"]]
        job = {
            "id": f"JOB-{max(numbers, default=0) + 1:03d}", "title": title,
            "assignee": assignee, "status": "pending", "priority": priority,
            "depends_on": list(depends), "files": list(files), "prompt": prompt,
            "acceptance": list(accept), "notes": "", "updated_at": now(),
        }
        data["jobs"].append(job)
        save(path, data)
    return job


def set_status(path, job_id, role, status, notes="", assignee=""):
    if status not in STATUSES:
        raise QueueError(f"status must be one of {', '.join(STATUSES)}")
    with locked(path):
        data = load(path)
        job = find(data, job_id)
        if role != MANAGER and role != job["assignee"]:
            raise QueueError(f"{job_id} is assigned to {job['assignee']}, not {role}")
        if assignee:
            if role != MANAGER:
                raise QueueError("only the cto reassigns jobs")
            if assignee not in data["agents"]:
                raise QueueError(f"unknown assignee {assignee}")
            job["assignee"] = assignee
        if status in ("in_progress", "done") and waiting_on(data, job):
            raise QueueError(f"{job_id} is waiting on {', '.join(waiting_on(data, job))}")
        if status in ("done", "blocked") and not notes.strip():
            raise QueueError(f"say what happened: --notes is required for {status}")
        job["status"] = status
        if notes:
            job["notes"] = notes
        job["updated_at"] = now()
        save(path, data)
    return job


def main(argv=None):
    parser = argparse.ArgumentParser(description="CamDot job queue")
    parser.add_argument("--queue", default=DEFAULT_QUEUE)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("show").add_argument("id")
    commands.add_parser("next").add_argument("assignee")
    new = commands.add_parser("add")
    new.add_argument("--as", dest="role", required=True)
    for name in ("title", "assignee", "prompt"):
        new.add_argument(f"--{name}", required=True)
    new.add_argument("--accept", action="append", required=True)
    new.add_argument("--depends", action="append", default=[])
    new.add_argument("--files", action="append", default=[])
    new.add_argument("--priority", type=int, default=2)
    change = commands.add_parser("set")
    change.add_argument("id")
    change.add_argument("--as", dest="role", required=True)
    change.add_argument("--status", required=True)
    change.add_argument("--notes", default="")
    change.add_argument("--assignee", default="")
    args = parser.parse_args(argv)

    if args.command == "add":
        print(add(args.queue, args.role, args.title, args.assignee, args.prompt, args.accept,
                  args.depends, args.priority, args.files)["id"])
    elif args.command == "set":
        job = set_status(args.queue, args.id, args.role, args.status, args.notes, args.assignee)
        print(job["id"], job["status"])
    else:
        data = load(args.queue)
        if args.command == "show":
            print(json.dumps(find(data, args.id), indent=2, ensure_ascii=False))
        else:
            jobs = data["jobs"] if args.command == "list" else ready(data, args.assignee)
            for job in jobs:
                print(f"{job['id']} [{job['status']}] p{job['priority']} "
                      f"{job['assignee']}: {job['title']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    try:
        main()
    except QueueError as error:
        sys.exit(f"jobs: {error}")
