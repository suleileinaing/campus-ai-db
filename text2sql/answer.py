"""LLM 이 만든 답변 틀에 DB 결과를 로컬에서 채워 자연어 답변을 만든다.

조회 결과 행은 LLM 에 보내지 않는다. LLM 은 SQL 과 함께 값 자리만 비운 틀을 낸다.
  ANSWER: 담당 교수님은 {professor_name} 교수님이에요.
  ANSWER: 다른 과목은 [[{course_code}-{section}]] 이렇게 {count}개예요.
- {컬럼}: 결과가 한 행이면 그 값, 여러 행이면 그 컬럼 값을 쉼표로 이어 붙인다.
- [[ ... ]]: 안의 틀을 행마다 채워 쉼표로 이어 붙인다.
- {count}: 결과 행 수.
틀이 없거나 채울 수 없으면(없는 컬럼 등) 결과를 간단히 나열하는 기본 문장을 쓴다.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

ANSWER_TOKEN = "ANSWER"
MAX_LISTED = 20  # 답변 문장에 나열할 최대 행 수

_ANSWER_LINE = re.compile(rf"^\s*{ANSWER_TOKEN}\s*:\s*(.+?)\s*$", flags=re.M)
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_REPEAT = re.compile(r"\[\[(.+?)\]\]", flags=re.S)


LABELS_TOKEN = "LABELS"
_LABELS_LINE = re.compile(rf"^\s*{LABELS_TOKEN}\s*:\s*(.+?)\s*$", flags=re.M)


def split_labels(text: str) -> tuple[str, dict[str, str]]:
    """응답에서 'LABELS: col=한국어 이름; col2=...' 줄을 떼어 낸다. (나머지 텍스트, {열: 이름})
    표 머리글에만 쓰는 이름이라 짧은 것만 받고, 이상한 값은 버린다."""
    m = _LABELS_LINE.search(text)
    if not m:
        return text, {}
    labels = {}
    for part in re.split(r"[;；]", m.group(1)):
        k, sep, v = part.partition("=")
        k, v = k.strip().strip("`'\""), v.strip().strip("`'\"")
        if sep and re.fullmatch(r"\w+", k) and 0 < len(v) <= 30 and "{" not in v:
            labels[k] = v
    return text[: m.start()] + text[m.end():], labels


def split_answer_template(text: str) -> tuple[str, str | None]:
    """응답에서 'ANSWER: ...' 줄을 떼어 낸다. (나머지 텍스트, 틀)"""
    m = _ANSWER_LINE.search(text)
    if not m:
        return text, None
    return text[: m.start()] + text[m.end():], m.group(1)


# DB 에 영어 코드로 저장된 값 → 답변에 보일 한국어. 값만 봐도 뜻이 분명한 코드는 항상 바꾸고,
# 'NONE'·'TBD' 처럼 흔한 단어는 컬럼 이름으로 어떤 값인지 알 수 있을 때만 바꾼다.
_CODE_KO = {
    "FULL": "영어 전체 강의", "PARTIAL": "영어 일부 강의", "SECOND_FOREIGN_LANGUAGE": "제2외국어 강의",
    "OFFLINE": "대면", "ONLINE": "비대면", "HYBRID": "혼합(대면+비대면)",
    "SCHEDULED": "시간표 있음", "ASYNCHRONOUS": "비동기(시간 미지정)", "INTENSIVE": "집중 이수",
    "ROOM_ONLY": "강의실만 배정",
    "REQUIRED": "필수", "RECOMMENDED": "권장",
    "CORE_REQUIRED": "필수교과", "DISTRIBUTION": "배분이수", "FREE_ELECTIVE": "자유이수",
    "monday": "월요일", "tuesday": "화요일", "wednesday": "수요일", "thursday": "목요일",
    "friday": "금요일", "saturday": "토요일", "sunday": "일요일",
}
_CONTEXT_CODE_KO = {  # 컬럼 이름에 들어 있는 말 → 그 컬럼에서만 바꿀 값
    "english": {"NONE": "해당 없음"},
    "delivery": {"TBD": "미정"},
    "schedule": {"TBD": "미정"},
    "mode": {"TBD": "미정"},
}


def format_value(v, column: str | None = None) -> str:
    if v is None:
        return "없음"
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        # 평점 등 소수는 넷째 자리에서 반올림해 셋째 자리까지(3.84615… → 3.846, 3.8 → 3.8).
        # round() 는 이진 소수 오차로 3.8885 → 3.888 처럼 내려갈 수 있어 Decimal 로 사사오입한다.
        d = Decimal(repr(v)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        s = format(d, "f").rstrip("0").rstrip(".")
        return "0" if s in ("-0", "") else s
    if isinstance(v, str):
        if v in _CODE_KO:
            return _CODE_KO[v]
        col = (column or "").lower()
        for hint, table in _CONTEXT_CODE_KO.items():
            if hint in col and v in table:
                return table[v]
    return str(v)


def _lookup(values: dict[str, str], key: str) -> str:
    """틀의 {이름} 에 맞는 값. 정확히 같은 컬럼이 없으면 대소문자 무시 → 한쪽이 다른 쪽으로 끝나는
    컬럼이 하나뿐일 때 그것을 쓴다(예: 모델이 'AS' 뒤 공백을 빠뜨려 생긴 'AScredit_shortfall')."""
    if key in values:
        return values[key]
    k = key.lower()
    for cands in ([c for c in values if c.lower() == k],
                  [c for c in values if c != "count" and (c.lower().endswith(k) or k.endswith(c.lower()))]):
        if len(cands) == 1:
            return values[cands[0]]
    raise KeyError(key)


def _fill(template: str, values: dict[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda m: _lookup(values, m.group(1)), template)


def _join(items: list[str], total: int) -> str:
    s = ", ".join(items)
    return s + (f" 외 {total - len(items)}건" if total > len(items) else "")


def render_answer(template: str | None, columns: list[str], rows: list[tuple]) -> str:
    if not rows:
        return "조건에 맞는 결과가 없어요."
    if template:
        try:
            return _render(template, columns, rows)
        except (KeyError, ValueError):
            pass  # 틀이 결과 컬럼과 맞지 않으면 기본 문장으로
    return default_answer(columns, rows)


def _render(template: str, columns: list[str], rows: list[tuple]) -> str:
    shown = rows[:MAX_LISTED]
    per_row = [{c: format_value(v, c) for c, v in zip(columns, r)} for r in shown]

    def repeat(m: re.Match) -> str:
        return _join([_fill(m.group(1), vals) for vals in per_row], len(rows))

    text = _REPEAT.sub(repeat, template)
    if len(rows) == 1:
        values = dict(per_row[0])
    else:  # 여러 행이면 컬럼 값을 이어 붙인다(같은 값은 한 번만)
        values = {}
        for j, c in enumerate(columns):
            uniq = list(dict.fromkeys(format_value(r[j], c) for r in rows))
            values[c] = _join(uniq[:MAX_LISTED], len(uniq))
    values["count"] = str(len(rows))
    return _fill(text, values)


# 기본 문장에서 영어 컬럼 이름을 그대로 보이지 않도록 단어 단위로 한국어로 바꾼다.
_WORD_KO = {
    "student": "학생", "id": "번호", "name": "이름", "names": "이름", "professor": "교수",
    "professors": "교수", "instructor": "교수", "instructors": "교수", "list": "목록", "course": "과목", "title": "과목명",
    "code": "코드", "section": "분반", "offering": "강좌", "year": "연도", "semester": "학기", "term": "학기",
    "credit": "학점", "credits": "학점", "grade": "성적", "score": "점수", "points": "점수", "point": "점수",
    "department": "학과", "dept": "학과", "college": "단과대", "category": "이수구분", "track": "트랙",
    "status": "상태", "email": "이메일", "office": "연구실", "phone": "전화번호", "room": "강의실",
    "day": "요일", "time": "시간", "start": "시작", "end": "종료", "minutes": "분", "hours": "시간",
    "total": "총", "sum": "합계", "count": "수", "num": "수", "avg": "평균", "average": "평균",
    "min": "최소", "max": "최대", "required": "필요", "remaining": "남은", "shortfall": "부족", "shortage": "부족",
    "earned": "취득", "completed": "이수", "areas": "영역 수", "area": "영역", "perarea": "영역당",
    "percentage": "비율", "ratio": "비율", "rate": "비율", "midterm": "중간고사", "final": "기말", "exam": "시험",
    "assignment": "과제", "attendance": "출석", "general": "교양", "major": "전공", "distribution": "배분이수",
    "difference": "차이", "diff": "차이", "reduction": "감소", "overlap": "겹침", "cohort": "학번",
    "satisfied": "충족 여부", "meets": "충족", "both": "모두", "is": "", "has": "", "the": "",
    # 생성된 SQL 별칭에서 자주 나오지만 빠져 있던 단어
    "pct": "비율(%)", "percent": "비율(%)", "first": "첫째", "second": "둘째", "third": "셋째",
    "contribution": "기여", "requirement": "요건", "requirements": "요건", "type": "유형", "other": "기타",
    "textbook": "교재", "textbooks": "교재", "reduced": "감축", "detail": "상세", "details": "상세",
    "target": "대상", "note": "비고", "notes": "비고", "decrease": "감소", "decreased": "감소",
    "increase": "증가", "english": "영어", "prerequisite": "선수과목", "prerequisites": "선수과목",
    "industry": "산업체", "source": "출처", "base": "기본", "retaken": "재수강", "retake": "재수강",
    "fulfilled": "충족", "met": "충족", "minimum": "최소", "maximum": "최대", "record": "기록",
    "recorded": "기록", "syllabus": "강의계획서", "content": "내용", "contents": "내용",
    "enrollment": "수강", "enrollments": "수강", "group": "그룹", "weekly": "주차별", "week": "주차",
    "class": "수업", "condition": "조건", "isbn": "ISBN", "schedule": "시간표", "operation": "운영",
    "author": "저자", "publisher": "출판사", "minus": "차감", "expected": "예상", "minute": "분",
    "sequence": "순서", "method": "방법", "methods": "방법", "missing": "부족", "lacking": "부족",
    "label": "구분", "dist": "배분이수", "pass": "통과", "fail": "미통과", "taken": "수강",
    "need": "필요", "needed": "필요", "left": "남은", "current": "현재", "previous": "이전",
    "language": "언어", "lecture": "강의", "lectures": "강의", "location": "장소", "building": "건물",
    "weight": "비중", "evaluation": "평가", "project": "프로젝트", "quiz": "퀴즈", "presentation": "발표",
    "participation": "참여", "description": "설명", "goal": "목표", "objective": "목표", "of": "", "and": "·",
    "in": "", "progress": "수강 중", "ongoing": "수강 중", "planned": "이수 예정", "after": "이후",
}


def column_label(col: str, partial: bool = False) -> str | None:
    """'per_area_min_credits' → '영역당 최소 학점'.
    partial=False(답변 문장): 모르는 단어가 하나라도 있으면 None — 문장에 영어 이름이 새지 않게 숨긴다.
    partial=True(표 머리글): 아는 단어만 바꾸고 숫자(2026)·과목 코드(CSE406)·모르는 단어는 그대로 둔다.
    아는 단어가 하나도 없으면 None(→ 표에서는 원래 열 이름을 보여 준다)."""
    words = [w for w in re.split(r"[_\s]+", col.strip().lower().replace("per_area", "perarea")) if w]
    if not words or not any(w in _WORD_KO for w in words):
        return None
    if not partial and any(w not in _WORD_KO for w in words):
        return None
    out = []
    for w in words:
        if w in _WORD_KO:
            if _WORD_KO[w]:
                out.append(_WORD_KO[w])
        elif re.fullmatch(r"[a-z]{2,6}\d+[a-z]?\d*", w):
            out.append(w.upper())  # 과목 코드
        else:
            out.append(w)  # 숫자·모르는 단어는 그대로
    return " ".join(out) or None


def _labeled(col: str, v) -> str:
    label = column_label(col) if re.fullmatch(r"[A-Za-z0-9_]+", col) else col  # 한글 별칭은 그대로
    return f"{label}: {format_value(v, col)}" if label else format_value(v, col)


def default_answer(columns: list[str], rows: list[tuple]) -> str:
    if len(rows) == 1 and len(columns) == 1:
        return f"결과는 {format_value(rows[0][0], columns[0])}이에요."
    lines = [" / ".join(_labeled(c, v) for c, v in zip(columns, r)) for r in rows[:MAX_LISTED]]
    more = f"\n(외 {len(rows) - MAX_LISTED}건)" if len(rows) > MAX_LISTED else ""
    return f"결과 {len(rows)}건이에요.\n" + "\n".join(f"- {l}" for l in lines) + more
