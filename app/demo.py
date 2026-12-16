"""循知本地演示。每次在新临时目录创建合成班级、练习索引和两个临时账号。"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import secrets
import tempfile
import time

from content_catalog import CHECKS, content_hash, exposure_key
from ict_agent.papers import QUALITY_CHECKS
from ict_agent.practice_runtime import activate_practice
from ict_agent.run_ict import build_runtime
from ict_agent.store import _hash
from ict_agent.web import make_server
from learning_config import load_learning_config
from library import Library

APP = Path(__file__).resolve().parent
RELEASE = "xunzhi-demo-v1"


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True).encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def create_practice_profile(root: Path, catalog):
    """Build a fixture for the original isolated pilot loader, never a classroom release."""
    lesson = catalog.catalog()["catalog"]
    release = root / "core" / "releases" / RELEASE
    release.mkdir(parents=True)
    items, cards = [], []
    for row in catalog.reviewed_questions():
        q = deepcopy(row["snapshot"]["question"])
        if q["evaluation_only"] or q["pool"] != "practice" or q["media"]:
            raise ValueError("unexpected_demo_content")
        q.pop("draft_gaps", None)
        q.update(release_id=RELEASE, unit_id="equations", variant_kind="numeric")
        h = content_hash(q)
        q["ref"] = dict(namespace="core", question_id="C-" + h[:24], content_hash=h)
        q["exposure_key"] = exposure_key(q)
        # The pilot loader requires a complete review record. These are labelled
        # synthetic fixtures restricted to this temporary demonstration.
        q["review"] = dict(status="approved", reviewer="SYNTHETIC DEMO ONLY",
                           reviewed_at="2026-12-16", reason="仅供本机演示，未作教学审定",
                           usage_scope="demo", checks=dict.fromkeys(CHECKS, True), content_hash=h)
        items.append(q)
        if q["question_type"] == "choice":
            card = dict(id=q["draft_id"], stage="junior", grade=7, question_type="choice",
                        stem=q["stem"], options=[dict(id=o["id"], text=o["text"]) for o in q["options"]],
                        answer=q["answer"], explanation=q["explanation"], review_status="approved",
                        pool="practice", quality_flags=[], media=[], knowledge=[],
                        sources=[dict(source="循知自编", license="demo only")],
                        structure_check=dict(version=1, status="verified", issues=[]))
            card["content_hash"] = _hash(card)
            cards.append(card)
    if len(items) != 62 or not cards:
        raise ValueError("incomplete_demo_content")
    reviews = [dict(ref=q["ref"], review=q["review"]) for q in items]
    files = {"catalog.json": encode(lesson),
             "questions.jsonl": b"\n".join(map(encode, items)),
             "reviews.jsonl": b"\n".join(map(encode, reviews))}
    for name, content in files.items():
        (release / name).write_bytes(content)
    (root / "core/catalog.json").write_bytes(files["catalog.json"])
    manifest = dict(schema_version=1, release_id=RELEASE, kind="pilot",
                    scope_id=lesson["scope_id"], curriculum_id=lesson["curriculum_id"],
                    questions_sha256=sha(files["questions.jsonl"]),
                    catalog_sha256=sha(files["catalog.json"]),
                    review_log_sha256=sha(files["reviews.jsonl"]),
                    source_mapping={q["ref"]["question_id"]: q["source_refs"] for q in items})
    (release / "manifest.json").write_bytes(encode(manifest))
    library = root / "cards"
    library.mkdir()
    (library / "questions.jsonl").write_bytes(b"\n".join(map(encode, cards)) + b"\n")
    index = root / "cards.sqlite3"
    Library(library, index, root / "progress.sqlite3", demo_pending=False)
    config = load_learning_config()
    config.update(enabled=True, content_mode="pilot", scope_id=lesson["scope_id"],
                  curriculum_id=lesson["curriculum_id"], release_id=RELEASE)
    profile = dict(schema_version=1, core_root="core", library_root=library.name,
                   library_index=index.name, library_index_sha256=sha(index.read_bytes()), learning=config)
    path = root / "practice-profile.json"
    path.write_bytes(encode(profile))
    return path.name


def seed_class(runtime, password):
    """Use ordinary service calls to create one example class and two example tasks."""
    identity, classes, api = runtime.identity, runtime.classes, runtime.workflow
    for role, label in (("teacher", "示例教师"), ("student", "示例学生")):
        identity.register(role, password, role, display_name=label)
    teacher, student = (identity.login(role, password) for role in ("teacher", "student"))
    try:
        cid = classes.create(teacher.token, "七年级 · 示例班", command_id="setup-class")["id"]
        code = classes.get_invite(teacher.token, cid)["code"]
        intent = classes.preview_join(student.token, code)
        classes.confirm_join(student.token, intent["intent_token"], command_id="setup-join")
        report = api.questions.install_reviewed_bank(teacher.account["id"])
        if len(report["installed"]) != 62:
            raise RuntimeError("incomplete_teacher_bank")
        bank = {q["content"]["stem"]: q for q in api.questions.list_candidates(teacher.token)}
        by_id = {s["snapshot"]["draft_id"]: bank[s["content"]["stem"]]
                 for s in api.catalog.reviewed_questions()}

        def assign(ids, title, key):
            questions = [by_id[i] for i in ids]
            skills = list(dict.fromkeys(q["content"]["primary_skill"] for q in questions))
            req = dict(paper_type="unit", requested_items=len(questions),
                       total_points=sum(q["canonical"]["rubric"]["max_score"] for q in questions),
                       max_minutes=None, question_types=list(dict.fromkeys(
                           q["content"]["question_type"] for q in questions)),
                       allow_family_repeat=False, avoid_recent=False, target_skills=skills)
            paper = api.papers.create(teacher.token, class_id=cid, title=title,
                                      question_refs=[q["artifact_ref"] for q in questions],
                                      teaching_goal="练习有理数运算，检查方程的解。", requirements=req,
                                      command_id=key)
            pid, ref = paper["id"], paper["artifact_ref"]
            review = api.papers.review(teacher.token, pid, expected_ref=ref, checks=sorted(QUALITY_CHECKS),
                                       verdict="pass", review_reason="合成工作流演示，仅用于本地示例。",
                                       command_id=key + "-review")
            api.papers.approve(teacher.token, pid, expected_ref=ref, review_ref=review["review_ref"],
                               confirmed=True, command_id=key + "-approve")
            task = api.tasks.publish(teacher.token, paper_ref=ref, recipient_ids=[student.account["id"]],
                                     deadline=time.time() + 86400, command_id=key + "-publish")
            return task["id"]

        task = assign(["S01-P01"], "有理数加法 · 示例反馈", "example")
        event = api.tasks.save_answer(student.token, task, "1", "-5", client_event_id="example-answer")
        sub = api.tasks.submit(student.token, task, last_event_id=event["event_id"], command_id="example-submit")
        marks = [dict(number="1", criteria_scores=[dict(criterion_id="final", score=0)],
                      teacher_comment="异号相加时，结果的符号跟绝对值较大的加数相同。比较 7 和 12 再算一次。")]
        sid = student.account["id"]
        grade = api.grading.grade(teacher.token, task, sid, expected_submission_ref=sub["submission_ref"],
                                  expected_grading_ref=None, items=marks, review_reason="示例错答，观察符号判断。",
                                  command_id="example-grade")
        api.grading.release_feedback(teacher.token, task, sid, expected_grading_ref=grade["grading_ref"],
                                     include_answers=True, command_id="example-release")
        # The contest's 14-item template needs a larger bank. Keep the original
        # family filter and save a short template only for this temporary class.
        api.class_remedial.save_template(
            teacher.token, cid, [dict(start=1, end=2, question_type="number")],
            expected_ref=None, command_id="demo-short-paper")
        assign(["S01-P02", "S02-P01", "S06-P01"], "从运算到代入检验", "practice")
    finally:
        identity.logout(teacher.token)
        identity.logout(student.token)


def demo_server(root, port=0):
    rt = build_runtime(root, initialize=True)
    profile = create_practice_profile(root, rt.workflow.catalog)
    practice = activate_practice(rt, profile, initialize=True)
    password = secrets.token_urlsafe(15)
    seed_class(rt, password)
    server = make_server(rt.store, rt.identity, rt.classes, rt.records, port=port,
                         workflow=rt.workflow, practice=practice)
    return server, password


def main():
    parser = argparse.ArgumentParser(description="循知 · 临时演示班")
    parser.add_argument("--port", type=int, default=0, help="本机端口，默认由系统分配")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("本地服务需要 Windows 的 DPAPI。")
    if not 0 <= args.port <= 65535:
        parser.error("端口应在 0 到 65535 之间。")
    with tempfile.TemporaryDirectory(prefix="xunzhi-demo-") as temp:
        server, password = demo_server(Path(temp), args.port)
        with server:
            print(f"循知    http://127.0.0.1:{server.server_port}/ict")
            print("学生    student     教师    teacher")
            print(f"本轮临时密码    {password}")
            print("示例班含模拟作答和教师反馈。请使用合成材料。按 Ctrl+C 正常退出并清理本轮数据。", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
