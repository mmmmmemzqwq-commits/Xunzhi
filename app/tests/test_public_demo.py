"""Public demonstration regression. All accounts live in a disposable directory."""
import os
from pathlib import Path
import tempfile
import unittest

from demo import demo_server
from ict_agent.run_ict import build_runtime


@unittest.skipUnless(os.name == "nt", "uses the Windows key vault")
class LocalDemo(unittest.TestCase):
    def test_seed_feedback_to_teacher_draft_no_automatic_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            httpd, password = demo_server(root)
            with httpd:
                self.assertEqual(httpd.server_address[0], "127.0.0.1")
                runtime = build_runtime(root)
                api = runtime.workflow
                teacher = runtime.identity.login("teacher", password)
                student = runtime.identity.login("student", password)
                cid = runtime.classes.list(teacher.token)[0]["id"]
                self.assertEqual(runtime.classes.list(student.token)[0]["id"], cid)
                self.assertEqual(len(api.questions.list_candidates(teacher.token)), 62)
                before = api.tasks.student_tasks(student.token)
                self.assertEqual(len(before), 2)
                state = api.class_remedial.dashboard(teacher.token, cid)
                self.assertEqual([(i["skill_id"], i["affected_students"]) for i in state["items"] if
                                  i["affected_students"]], [("S01", 1)])
                self.assertEqual(state["template"]["sections"],
                                 [dict(start=1, end=2, question_type="number")])
                draft = api.class_remedial.generate(
                    teacher.token, cid, state["template"]["artifact_ref"], "demo-regression",
                    expected_evidence=state["evidence_version"])
                self.assertEqual(draft["status"], "draft_created")
                self.assertEqual(draft["shortages"], [])
                self.assertEqual(len(api.tasks.student_tasks(student.token)), len(before))
                runtime.identity.logout(student.token)
                runtime.identity.logout(teacher.token)
