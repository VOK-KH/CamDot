"""The job queue the agents share stays consistent, and only the right role changes a job."""
import importlib.util
import json
import os
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, ".claude", "skills", "cto-dispatch", "scripts", "jobs.py")
spec = importlib.util.spec_from_file_location("camdot_jobs", SCRIPT)
jobs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jobs)


class QueueFile(unittest.TestCase):
    def test_every_job_has_a_known_owner_status_and_dependencies(self):
        data = jobs.load(jobs.DEFAULT_QUEUE)
        ids = [job["id"] for job in data["jobs"]]
        self.assertEqual(len(ids), len(set(ids)))
        for job in data["jobs"]:
            self.assertIn(job["assignee"], data["agents"], job["id"])
            self.assertIn(job["status"], jobs.STATUSES, job["id"])
            self.assertTrue(set(job["depends_on"]) <= set(ids), job["id"])

    def test_every_listed_agent_exists_for_both_editors(self):
        for name in jobs.load(jobs.DEFAULT_QUEUE)["agents"]:
            for editor in (".claude", ".cursor"):
                path = os.path.join(ROOT, editor, "agents", name + ".md")
                self.assertTrue(os.path.isfile(path), path)


class QueueUpdates(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "job.json")
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump({"agents": ["cto", "core-engineer", "qa-tester"], "jobs": []}, handle)
        self.build = jobs.add(self.path, "cto", "Build", "core-engineer", "p", ["works"])["id"]
        self.check = jobs.add(self.path, "cto", "Test", "qa-tester", "p", ["passes"],
                              depends=[self.build])["id"]

    def test_the_test_job_waits_for_the_build_job(self):
        self.assertEqual(jobs.ready(jobs.load(self.path), "qa-tester"), [])
        with self.assertRaises(jobs.QueueError):
            jobs.set_status(self.path, self.check, "qa-tester", "in_progress")
        jobs.set_status(self.path, self.build, "core-engineer", "done", "built")
        ready = jobs.ready(jobs.load(self.path), "qa-tester")
        self.assertEqual([job["id"] for job in ready], [self.check])

    def test_only_the_cto_assigns_and_only_the_owner_reports(self):
        with self.assertRaises(jobs.QueueError):
            jobs.add(self.path, "qa-tester", "x", "qa-tester", "p", ["a"])
        with self.assertRaises(jobs.QueueError):
            jobs.set_status(self.path, self.build, "qa-tester", "done", "not mine")
        with self.assertRaises(jobs.QueueError):
            jobs.set_status(self.path, self.build, "core-engineer", "done")
        self.assertEqual(jobs.find(jobs.load(self.path), self.build)["status"], "pending")
        self.assertFalse(os.path.exists(self.path + ".lock"))


if __name__ == "__main__":
    unittest.main()
