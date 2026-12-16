"""Browser-to-SQLite regression for the public, closed-catalog student demo."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

from content_catalog import ContentCatalog
from demo import APP, demo_server
from ict_agent.chromium_pdf import _OwnedBrowser
from ict_agent.practice_store import PracticeStore
from ict_agent.run_ict import build_runtime
from learning_store import LearningStore


@unittest.skipUnless(os.name == "nt", "Windows demo")
class PublicRetry(unittest.TestCase):
    def test_first_answer_survives_retry_navigation_and_reload(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name)
        server, password = demo_server(root)
        self.addCleanup(server.server_close)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(server.shutdown)
        browser = _OwnedBrowser()
        self.addCleanup(browser.close)
        browser.deadline = browser.ws.deadline = time.monotonic() + 140
        browser.call("Network.setBlockedURLs", {"urls": ["https://*"]})
        browser.call("Page.navigate", {"url": f"http://127.0.0.1:{server.server_port}/ict"})

        def wait(condition):
            until = time.monotonic() + 16
            while time.monotonic() < until:
                if browser.evaluate(condition):
                    return
                time.sleep(.08)
            self.fail("Missing demo UI state: " + condition)

        def click(selector):
            query = "document.querySelector(" + json.dumps(selector) + ")"
            wait(f"{query} && !{query}.matches(':disabled')")
            browser.evaluate(query + ".click();void 0")

        wait("document.querySelector('#auth-panel')?.hidden===false")
        browser.evaluate("document.querySelector('#username').value='student';"
                         "document.querySelector('#password').value=" + json.dumps(password) +
                         ";document.querySelector('#auth-form').requestSubmit();void 0")
        click("#practice-group")
        click("#practice-start-group")
        wait("!!document.querySelector('[data-practice-option=A]')")
        body = browser.evaluate("document.body.innerText")
        source = APP / "core/drafts/xunzhi-seed/draft.json"
        options = json.loads(source.read_text("utf-8"))["questions"]
        question, = [q for q in options if q["stem"] in body]
        answer = question["answer"]
        self.assertIn(answer, ("A", "B"))
        for choice, verdict in (("B" if answer == "A" else "A", "incorrect"), (answer, "correct")):
            click("[data-practice-option=" + choice + "]")
            click("#practice-check")
            wait("!!document.querySelector('[data-verdict=" + verdict + "]')")
            wait("document.querySelector('#practice-sync')?.dataset.pending==='0'")
            self.assertFalse(browser.evaluate("!!document.querySelector('.pr-answer')"))
        click("#practice-next")
        stem = json.dumps(question["stem"])
        wait("!!document.querySelector('#practice-question') && !document.body.innerText.includes(" + stem + ")")
        browser.call("Page.reload", {"ignoreCache": True})
        wait("!!document.querySelector('#practice-question') && !document.body.innerText.includes(" + stem + ")")
        cfg = json.loads((root / "practice-profile.json").read_text("utf-8"))["learning"]
        store = PracticeStore.open(build_runtime(root).store)
        with store.db() as db:
            events = db.execute("SELECT learner, session_id, event_id FROM l_events "
                                "WHERE kind='attempt' AND outcome='accepted' ORDER BY server_seq").fetchall()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0][1], events[1][1])
        content = ContentCatalog(root / "core", cfg["release_id"], content_mode="pilot")
        record = LearningStore(store, config=cfg, catalog=content).project_session(*events[0][:2])
        self.assertEqual(record["first_attempt"]["event_id"], events[0][2])
        self.assertEqual(record["latest_attempt"]["event_id"], events[1][2])
        self.assertFalse(record["independent_pass"])
        self.assertFalse(record["objective_result"])
