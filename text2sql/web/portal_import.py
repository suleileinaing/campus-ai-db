"""포털 성적 화면에서 확장 프로그램이 읽어 온 내용 → students·enrollments 와 같은 모양의 행.

DB 파일에는 쓰지 않는다. 만든 행은 그 학생의 세션 메모리에만 두고, SQL 을 실행할 때
같은 이름의 TEMP 테이블로 덮어 읽는다(executor.run(overlay=...)).

입력(확장 프로그램이 보내는 JSON)
  {"student": {"student_id": "2023123456", "name": "...", "department": "컴퓨터공학부", "major": "컴퓨터공학과"},
   "records": [{"term": "2023/1학기", "code": "SWCON10401", "name": "웹/파이선프로그래밍",
                "category_code": "04", "credits": "3", "grade": "B+", "discard": "재수강성적취득"},
               {"term": "2026/2학기", "code": "CSE40607", "current": true}, ...]}   # current: 수강 중(성적 없음)
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from ..config import CURRENT_TERM

MAX_RECORDS = 400
_TERM = re.compile(r"(20\d{2})\s*[/.\-년]?\s*(1|2|여름|겨울)\s*학기?")
_SEM = {"1": "1", "2": "2", "여름": "summer", "겨울": "winter"}
_FAIL = {"F", "NP", "U"}


class ImportError_(ValueError):
    """사용자에게 그대로 보여 줄 수 있는 가져오기 오류."""


def parse_term(text: str) -> tuple[int, str] | None:
    m = _TERM.search(text or "")
    return (int(m.group(1)), _SEM[m.group(2)]) if m else None


def _find_offering(conn, year: int, sem: str, code: str) -> tuple[int, str] | None:
    """강좌코드 = 과목코드 + 분반. 수강신청 내역은 'CSE406-07'처럼 하이픈으로 나뉘어 있고,
    성적 화면은 'CSE40607'처럼 붙어 있다. 붙은 경우 분반은 보통 2자리(01), 교양은 3자리(G29)라 둘 다 시도한다."""
    code = code.strip().upper().replace(" ", "")
    splits = [tuple(code.split("-", 1))] if "-" in code else [(code[:-k], code[-k:]) for k in (2, 3) if len(code) > k]
    for course, section in splits:
        row = conn.execute(
            "SELECT offering_id, course_code FROM course_offerings "
            "WHERE year = ? AND semester = ? AND course_code = ? AND section = ? LIMIT 1",
            (year, sem, course, section)).fetchone()
        if row:
            return row[0], row[1]
    # DB 에는 분반이 일부(00, 01 …)만 있어서 포털 분반(07 등)이 없을 수 있다.
    # 졸업요건·이수학점은 과목 단위라, 같은 학기의 같은 과목이면 그 강좌로 연결한다.
    for course, _section in splits:
        row = conn.execute(
            "SELECT offering_id, course_code FROM course_offerings "
            "WHERE year = ? AND semester = ? AND course_code = ? ORDER BY section LIMIT 1",
            (year, sem, course)).fetchone()
        if row:
            return row[0], row[1]
    return None


def _category_id(cats_by_code: dict, cats_by_name: dict, code: str, name: str):
    """이수구분: 성적 화면은 번호(04), 수강신청 내역은 이름(전공필수, 배분이수교과)만 있다."""
    code = str(code or "").strip()
    if code.isdigit():
        return cats_by_code.get(code.zfill(2))
    name = re.sub(r"\s+", "", str(name or "")).removesuffix("교과")
    if name == "중핵":
        name = "필수"  # 포털의 '중핵교과'(14) = DB 의 '필수교과'
    for k, v in cats_by_name.items():
        if k.removesuffix("교과") == name:
            return v
    return None


def build_overlay(payload: dict, db_path: Path) -> tuple[int, str, dict, dict]:
    """(학번, 이름, overlay, 보고서). 보고서에는 맞춘 건수와 DB 에서 못 찾은 강좌가 들어간다."""
    student = payload.get("student") or {}
    sid_text = re.sub(r"\D", "", str(student.get("student_id", "")))
    if not re.fullmatch(r"20\d{7,8}", sid_text):
        raise ImportError_("학번을 읽지 못했어요. 포털 첫 화면을 한 번 연 뒤 다시 가져와 주세요.")
    sid = int(sid_text)
    name = str(student.get("name") or "").strip()[:30]
    records = payload.get("records") or []
    if not isinstance(records, list) or not records:
        raise ImportError_("가져온 성적이 없어요. 성적 조회 화면에서 다시 시도해 주세요.")
    if len(records) > MAX_RECORDS:
        raise ImportError_("가져온 과목이 너무 많아요.")

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        # 학과(전공)를 먼저 쓰고, 없으면 첫 화면의 학부. 졸업요건은 학과 단위라 학과가 있어야 정확하다.
        dept = None
        for raw in (student.get("major"), student.get("department")):
            name = (str(raw or "").split() or [""])[-1]
            if name:
                dept = conn.execute("SELECT department_id FROM departments WHERE name = ? "
                                    "ORDER BY department_id LIMIT 1", (name,)).fetchone()
                if dept:
                    break
        cats = dict(conn.execute("SELECT category_code, category_id FROM course_categories").fetchall())
        cats_by_name = dict(conn.execute("SELECT category_name, category_id FROM course_categories").fetchall())
        cur_y, _, cur_s = CURRENT_TERM.partition("-")
        rows, missing, skipped = [], [], 0
        for r in records:
            if str(r.get("withdrawn", "")).strip().upper() in ("Y", "TRUE", "1"):
                skipped += 1  # 수강 철회한 과목
                continue
            term = parse_term(str(r.get("term", "")))
            if not term and r.get("current"):
                term = (int(cur_y), cur_s)  # 수강신청 내역 화면에 학기가 안 보이면 현재 학기
            code = str(r.get("code", "")).strip()
            grade = str(r.get("grade") or "").strip().upper()
            discard = str(r.get("discard") or "").strip()
            if not term or not code:
                skipped += 1
                continue
            current = bool(r.get("current"))  # 수강 중인 과목 페이지에서 읽은 것(성적 없음)
            if not grade and "재수강" not in discard and not current:
                skipped += 1  # 성적 화면에서 성적이 비어 있는 행은 넣지 않는다
                continue
            found = _find_offering(conn, *term, code)
            if not found:
                missing.append(f"{term[0]}-{term[1]} {code} {str(r.get('name', ''))[:20]}")
                continue
            offering_id, course_code = found
            cat_id = _category_id(cats, cats_by_name, r.get("category_code"), r.get("category_name"))
            retaken = "재수강" in discard  # 뒤에 재수강해서 이 성적은 폐기됨
            rows.append({
                "student_id": sid, "offering_id": offering_id, "course_code": course_code,
                "category_id": cat_id, "grade": grade or None,
                # '수강중'은 이수 학점 합계(status='완료')에 들어가지 않고, 이번 학기 시간표 질문에는 나온다
                "status": "재수강전" if retaken else ("수강중" if current and not grade
                                                      else "미이수" if grade in _FAIL else "완료"),
                "is_retake": 0, "retaken": 1 if retaken else 0, "_term": term,
            })
    finally:
        conn.close()

    # 폐기된 성적보다 뒤 학기에 같은 과목을 다시 들었으면 그 기록이 재수강
    order = {"1": 1, "summer": 2, "2": 3, "winter": 4}
    key = lambda t: (t[0], order.get(t[1], 0))
    for r in rows:
        if r["retaken"]:
            later = [x for x in rows if x["course_code"] == r["course_code"] and key(x["_term"]) > key(r["_term"])]
            if later:
                min(later, key=lambda x: key(x["_term"]))["is_retake"] = 1
    for i, r in enumerate(rows, 1):
        r["enrollment_id"] = i
        r.pop("_term")

    overlay = {
        "students": [{
            "student_id": sid, "name": name or "본인", "department_id": dept[0] if dept else None,
            "track": "공통", "admission_year": int(sid_text[:4]), "status": "재학",
            "extra_track_type": "없음", "extra_track_name": None,
        }],
        "enrollments": rows,
    }
    report = {"imported": len(rows), "current": sum(r["status"] == "수강중" for r in rows),
              "missing": missing[:20], "missing_count": len(missing),
              "skipped": skipped, "department_found": bool(dept)}
    return sid, name, overlay, report
