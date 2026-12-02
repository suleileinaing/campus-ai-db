"""경희 Campus AI 웹 데모 서버 (표준 라이브러리만 사용).

  python -m text2sql.web.server            # http://127.0.0.1:8000
  python -m text2sql.web.server --port 8080 --no-rag

API
  POST /api/login   {student_id, password}      → {token, name, expires_in}
  POST /api/logout  (Authorization: Bearer ...)
  POST /api/chat    {question, conversation_id} → {answer, route, kind, table, sources, personal}
  POST /api/reset   {conversation_id}
  GET  /api/syllabus?code=CSE406&section=07     → 강의계획서 원문(공개 정보)

- 조회 결과 행은 브라우저로만 보내고 LLM 에는 보내지 않는다(파이프라인 규칙 그대로).
- 로그인은 데모용이다. DB 에 비밀번호가 없어서 학번이 있으면 통과시킨다(실서비스는 학교 인증 필요).
- 세션이 만료되면 401 {expired: true} 를 돌려주고, 그 세션의 대화 기록도 지운다.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import traceback
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..answer import column_label, format_value
from ..config import CURRENT_TERM, DATABASE_PATH, Settings
from ..executor import PERSONAL_TABLES, SQLExecutor
from .portal_import import ImportError_, build_overlay
from ..column_labels import DB_COLUMN_KO, GENERIC
from ..pipeline import Text2SQL
from ..prompt import PromptBuilder

STATIC_DIR = Path(__file__).resolve().parent / "static"
SESSION_SEC = 30 * 60
MAX_HISTORY_TURNS = 6  # 앞 대화는 최근 6턴만 기억
MAX_TABLE_ROWS = 50
def header_label(col: str, labels: dict[str, str], aliased: bool = False) -> str:
    """표 머리글: DB 열 대응표 → 모델의 LABELS → 단어 사전 → 원래 이름.
    - SQL 에서 'AS 이름' 으로 새로 붙인 열(aliased)은 DB 열과 이름이 같아도 뜻이 다를 수 있어
      (예: SUM(credits) AS total_credits ≠ 졸업요건의 total_credits) 모델의 LABELS 를 먼저 쓴다.
    - name·code 처럼 표마다 뜻이 다른 열도 모델이 준 구체적인 이름(예: '교수 이름')을 먼저 쓴다."""
    if not col.isascii():
        return col  # 이미 한글 별칭
    key = col.lower()
    model = labels.get(col) or labels.get(key)
    if key in DB_COLUMN_KO and not ((aliased or key in GENERIC) and model):
        return DB_COLUMN_KO[key] if not aliased else (column_label(col, partial=True) or DB_COLUMN_KO[key])
    return model or column_label(col, partial=True) or col


# 비로그인 상태에서 모델이 학번을 되묻는 답(→ 로그인 안내로 바꾼다)
ASKS_STUDENT_ID = re.compile(r"학번|학생\s*(ID|아이디|번호)|student_id|로그인", re.I)
# 남의 정보를 묻는 질문(이건 로그인 안내가 아니라 차단을 유지한다)
ABOUT_OTHERS = re.compile(r"\d{6,}|다른\s*(학생|사람|친구)|타인|남의|전체\s*학생|모든\s*학생|학생들|친구|or\s+1\s*=\s*1", re.I)
# 공개 배포 시 크레딧 보호: 하루(서버 시간 기준) 질문 수 한도. 0 이면 제한 없음.
DAILY_LIMIT = int(os.environ.get("WEB_DAILY_LIMIT", "300"))   # 전체 합계
IP_DAILY_LIMIT = int(os.environ.get("WEB_IP_DAILY_LIMIT", "40"))  # 접속 주소(IP) 하나당


class App:
    def __init__(self, use_rag: bool = True, session_sec: int = SESSION_SEC, model: str | None = None):
        from ..chatkhu_client import ChatKHUClient
        from ..syllabus_rag import SyllabusRetriever

        settings = Settings()
        if model:  # .env 의 CHATKHU_MODEL 대신 쓸 모델
            from dataclasses import replace
            settings = replace(settings, model=model)
        self.settings = settings
        use_rag = use_rag and SyllabusRetriever.exists()
        self.prompt = PromptBuilder(use_fewshot=True, multiturn=True, answer_template=True, search=use_rag)
        self.llm = ChatKHUClient(settings)
        retriever = SyllabusRetriever(llm=self.llm, embed_client=self.llm.client) if use_rag else None
        self.engine = Text2SQL(
            self.llm, self.prompt,
            SQLExecutor(row_limit=settings.row_limit, timeout_sec=settings.query_timeout_sec),
            settings.max_repair_attempts, retriever=retriever,
        )
        self.use_rag = use_rag
        self.session_sec = session_sec
        self.sessions: dict[str, dict] = {}  # token → {student_id, name, expires}
        self.histories: dict[str, list[dict]] = {}  # conversation_id → messages
        self.lock = threading.Lock()
        self.usage_day = ""
        self.usage_total = 0
        self.usage_ip: dict[str, int] = {}

    def _take_quota(self, ip: str) -> None:
        """질문 한 번을 한도에서 뺀다. 넘으면 ApiError(429)."""
        today = datetime.date.today().isoformat()
        with self.lock:
            if self.usage_day != today:
                self.usage_day, self.usage_total, self.usage_ip = today, 0, {}
            if DAILY_LIMIT and self.usage_total >= DAILY_LIMIT:
                raise ApiError(429, "오늘 서비스 전체 질문 한도를 다 썼어요. 내일 다시 이용해 주세요.")
            if IP_DAILY_LIMIT and self.usage_ip.get(ip, 0) >= IP_DAILY_LIMIT:
                raise ApiError(429, f"오늘 질문 한도({IP_DAILY_LIMIT}회)를 다 썼어요. 내일 다시 이용해 주세요.")
            self.usage_total += 1
            self.usage_ip[ip] = self.usage_ip.get(ip, 0) + 1

    # ---- 로그인 ----
    def login(self, student_id, password) -> dict:
        try:
            sid = int(str(student_id).strip())
        except ValueError:
            raise ApiError(400, "학번은 숫자로 입력해 주세요.")
        if not str(password or "").strip():
            raise ApiError(400, "비밀번호를 입력해 주세요.")
        conn = sqlite3.connect(f"file:{DATABASE_PATH}?mode=ro", uri=True)
        try:
            row = conn.execute("SELECT s.name, COALESCE(d.college, d.name, '') FROM students s "
                               "LEFT JOIN departments d ON d.department_id = s.department_id "
                               "WHERE s.student_id = ?", (sid,)).fetchone()
        finally:
            conn.close()
        if not row:
            raise ApiError(401, "학번 또는 비밀번호가 맞지 않아요.")
        token = secrets.token_urlsafe(24)
        with self.lock:
            self.sessions[token] = {"student_id": sid, "name": row[0], "expires": time.time() + self.session_sec}
        return {"token": token, "name": row[0], "college": row[1], "student_id": sid, "expires_in": self.session_sec}

    def import_portal(self, payload: dict) -> dict:
        """확장 프로그램이 포털 성적 화면에서 읽어 온 본인 성적으로 세션을 만든다(로그인 대신).
        merge_token 이 아직 유효한 같은 학생의 포털 세션이면 그 세션에 합친다: 전체 성적을 먼저 보내고
        나중에 이번 학기 과목을 보내도(또는 반대) 둘 다 남는다. 같은 종류를 다시 보내면 그 종류만 바꾼다."""
        records = payload.get("records") if isinstance(payload.get("records"), list) else []
        merge_token = str(payload.get("merge_token") or "")
        prev = None
        if merge_token:
            with self.lock:
                s = self.sessions.get(merge_token)
                if s and s["expires"] > time.time() and s.get("source") == "portal":
                    prev = s
        sid_text = re.sub(r"\D", "", str((payload.get("student") or {}).get("student_id", "")))
        if prev and str(prev["student_id"]) == sid_text:
            new_kinds = {bool(r.get("current")) for r in records if isinstance(r, dict)}
            kept = [r for r in prev.get("records", []) if bool(r.get("current")) not in new_kinds]
            payload = {**payload, "records": kept + records}
        else:
            prev = None
        try:
            sid, name, overlay, report = build_overlay(payload, DATABASE_PATH)
        except ImportError_ as e:
            raise ApiError(400, str(e))
        conn = sqlite3.connect(f"file:{DATABASE_PATH}?mode=ro", uri=True)
        try:
            dept_id = overlay["students"][0]["department_id"]
            row = conn.execute("SELECT COALESCE(college, name, '') FROM departments WHERE department_id = ?",
                               (dept_id,)).fetchone() if dept_id else None
        finally:
            conn.close()
        info = {"student_id": sid, "name": name, "college": row[0] if row else "", "overlay": overlay,
                "source": "portal", "records": payload["records"], "expires": time.time() + self.session_sec}
        with self.lock:
            if prev is not None:
                token = merge_token
                prev.update(info)  # 이미 열린 챗봇 탭도 같은 토큰이라 바로 합친 성적으로 답한다
            else:
                token = secrets.token_urlsafe(24)
                self.sessions[token] = info
        return {"token": token, "student_id": sid, "expires_in": self.session_sec,
                "merged": prev is not None, **report}

    def me(self, token: str | None) -> dict:
        s = self.session(token)
        if not s:
            raise ApiError(401, "로그인이 필요해요.")
        n = len(s.get("overlay", {}).get("enrollments", [])) if s.get("overlay") else None
        return {"student_id": s["student_id"], "name": s.get("name", ""), "college": s.get("college", ""),
                "source": s.get("source", "demo"), "imported": n}

    def session(self, token: str | None) -> dict | None:
        """토큰이 없으면 None(비로그인). 있는데 만료됐으면 ApiError(401, expired)."""
        if not token:
            return None
        with self.lock:
            s = self.sessions.get(token)
            if s and s["expires"] > time.time():
                return s
            self.sessions.pop(token, None)
        raise ApiError(401, "로그인 시간이 만료됐어요. 다시 로그인해 주세요.", expired=True)

    def logout(self, token: str | None) -> None:
        with self.lock:
            self.sessions.pop(token or "", None)

    # ---- 채팅 ----
    def chat(self, question: str, conversation_id: str, token: str | None, ip: str = "") -> dict:
        question = (question or "").strip()
        if not question:
            raise ApiError(400, "질문을 입력해 주세요.")
        if len(question) > 500:
            raise ApiError(400, "질문은 500자 안으로 입력해 주세요.")
        conv = (conversation_id or "default")[:64]
        try:
            s = self.session(token)
        except ApiError:
            with self.lock:  # 만료되면 개인 정보가 섞였을 수 있는 대화 기록도 지운다
                self.histories.pop(conv, None)
            raise
        sid = s["student_id"] if s else None
        self._take_quota(ip)
        with self.lock:
            history = list(self.histories.get(conv, []))
        out = self.engine.ask(question, sid, history, overlay=s.get("overlay") if s else None)
        with self.lock:
            h = self.histories.setdefault(conv, [])
            h.append({"role": "user", "content": self.prompt.user_prompt(question, sid)})
            h.append({"role": "assistant", "content": out.attempts[-1].raw_response if out.attempts else ""})
            del h[:-MAX_HISTORY_TURNS * 2]
        return self._response(out, sid, question)

    def _response(self, out, sid, question: str = "") -> dict:
        res = out.result
        personal = bool(sid and res is not None and res.tables_read & PERSONAL_TABLES)
        kind = out.route  # sql / search / refused / clarify
        table = None
        if out.route == "sql":
            if res is None or not res.ok:
                kind = "error" if res is None or res.error_kind in ("timeout",) else "not_found"
            elif not res.rows:
                kind = "empty"
            elif len(res.rows) > 1 or len(res.columns) > 2:
                labels = getattr(out, "labels", {}) or {}
                aliased = {a.lower() for a in re.findall(r"AS\s+[\"`]?(\w+)", out.final_sql or "", re.I)}
                cols = [header_label(c, labels, c.lower() in aliased) or f"항목 {i + 1}"
                        for i, c in enumerate(res.columns)]
                rows = [[("미기재" if v is None else format_value(v, c)) for c, v in zip(res.columns, r)]
                        for r in res.rows[:MAX_TABLE_ROWS]]
                table = {"columns": cols, "rows": rows, "total": len(res.rows)}
        if out.route == "refused" and res is not None and res.error_kind == "guard" and sid is None:
            kind = "login_required"
        # 로그인 없이 본인 정보를 물으면 모델이 SQL 대신 "학번을 알려주세요"라고 되묻기도 한다.
        # 학번을 입력받아 조회하면 남의 정보를 볼 수 있으므로, 되묻지 않고 포털 성적 가져오기로 안내한다.
        if sid is None and out.route == "clarify" and ASKS_STUDENT_ID.search(out.answer or ""):
            kind = "login_required"
        # 로그인 없이 "내 성적" 같은 본인 질문을 하면 모델이 아예 거절(refused)하기도 한다.
        # 다른 학생 정보를 달라는 질문(학번·'다른 학생' 등)은 그대로 막고, 그 밖의 거절만 포털 안내로 바꾼다.
        if sid is None and out.route == "refused" and not ABOUT_OTHERS.search(question or ""):
            kind = "login_required"
        if kind == "login_required":
            answer = "본인 정보는 포털에서 내 성적을 가져온 뒤에 볼 수 있어요."
        elif kind == "not_found":
            answer = ("이 질문은 지금 가진 자료에서 확인하지 못했어요. "
                      "강좌·시간표, 강의계획서, 졸업요건, 내 수강 이력 범위에서 물어봐 주세요.")
        elif table and len(out.answer or "") > 160:  # 긴 나열은 표와 겹치므로 짧게
            answer = f"{table['total']}건을 찾았어요. 아래 표에 정리했어요."
        else:
            answer = out.answer
        return {
            "answer": answer, "route": out.route, "kind": kind, "table": table,
            "sources": [{"label": s, "code": s.rsplit("-", 1)[0], "section": s.rsplit("-", 1)[-1],
                         "snippets": out.snippets.get(s, [])} for s in out.sources],
            "personal": personal, "student_id": sid if personal else None,
        }

    def reset(self, conversation_id: str) -> None:
        with self.lock:
            self.histories.pop((conversation_id or "default")[:64], None)

    # ---- 조건 변경 카드의 선택지 ----
    @staticmethod
    def conditions() -> dict:
        sem_label = {"1": "{y}-1학기", "2": "{y}-2학기", "summer": "{y} 여름학기", "winter": "{y} 겨울학기"}
        order = {"winter": 4, "2": 3, "summer": 2, "1": 1}
        conn = sqlite3.connect(f"file:{DATABASE_PATH}?mode=ro", uri=True)
        try:
            terms = sorted(conn.execute("SELECT DISTINCT year, semester FROM course_offerings").fetchall(),
                           key=lambda t: (t[0], order.get(t[1], 0)), reverse=True)
            depts = [r[0] for r in conn.execute(
                "SELECT DISTINCT name FROM departments WHERE name LIKE '%학과' OR name LIKE '%학부' ORDER BY name")]
            cats = [r[0] for r in conn.execute(
                "SELECT category_name FROM course_categories WHERE category_name NOT LIKE '미확인%'")]
        finally:
            conn.close()
        cy, _, cs = CURRENT_TERM.partition("-")
        return {
            "current": sem_label.get(cs, "{y}-" + cs).format(y=cy),
            "terms": [sem_label.get(sm, "{y}-" + sm).format(y=y) for y, sm in terms[:12]],
            "departments": depts, "categories": cats,
        }

    # ---- 강의계획서 원문 ----
    @staticmethod
    def syllabus(code: str, section: str, term: str = CURRENT_TERM) -> dict:
        year, _, sem = term.partition("-")
        conn = sqlite3.connect(f"file:{DATABASE_PATH}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            o = conn.execute(
                "SELECT co.offering_id, co.course_code, co.course_name, co.section, co.credits, s.* "
                "FROM course_offerings co JOIN syllabi s ON s.offering_id = co.offering_id "
                "WHERE co.course_code = ? AND co.section = ? AND co.year = ? AND co.semester = ?",
                (code, section, int(year), sem)).fetchone()
            if not o:
                raise ApiError(404, "강의계획서를 찾지 못했어요.")
            profs = [r[0] for r in conn.execute(
                "SELECT DISTINCT p.name FROM offering_professors op JOIN professors p "
                "ON p.professor_id = op.professor_id WHERE op.offering_id = ?", (o["offering_id"],))]
            weeks = [dict(r) for r in conn.execute(
                "SELECT week, topic_content, note FROM syllabus_weekly_plans WHERE syllabus_id = ? ORDER BY week",
                (o["syllabus_id"],))]
        finally:
            conn.close()
        rates = [(label, o[f"{key}_percentage"]) for key, label in
                 (("midterm", "중간고사"), ("final_exam", "기말고사"), ("assignment", "과제"),
                  ("presentation", "발표"), ("attendance", "출석"), ("other", "기타"))]
        return {
            "title": f"{o['course_name']} {o['course_code']}-{o['section']}",
            "methods": _json_list(o["teaching_methods_json"]) or _json_list(o["class_types_json"]),
            "term": term, "credits": o["credits"], "professors": profs,
            "overview": o["overview"], "objectives": o["objectives"], "assignments": o["assignments"],
            "rates": [{"label": l, "value": None if v is None else format_value(v)} for l, v in rates],
            "weeks": weeks, "source_url": o["source_url"],
        }


def _json_list(raw) -> list[str]:
    try:
        return [str(x) for x in json.loads(raw or "[]") if x]
    except (ValueError, TypeError):
        return []


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


def make_handler(app: App):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(STATIC_DIR), **kw)

        def end_headers(self):
            # 화면 파일(html·css·js)은 매번 바뀌었는지 확인하게 한다. 안 그러면 고친 뒤에도 브라우저가
            # 예전 style.css 를 그대로 써서 수정이 안 보인다. 그림(assets)은 그대로 캐시해도 된다.
            if not urlparse(self.path).path.startswith(("/api/", "/assets/")):
                self.send_header("Cache-Control", "no-cache")
            super().end_headers()

        def log_message(self, fmt, *args):  # 질문 내용은 남기지 않고 경로만
            print(f"[{self.log_date_time_string()}] {self.command} {urlparse(self.path).path} {args[1] if len(args) > 1 else ''}")

        def _json(self, status: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _ip(self) -> str:
            """프록시(앱 라우팅) 뒤에서는 원래 접속 주소가 헤더로 온다."""
            for h in ("CF-Connecting-IP", "X-Real-IP", "X-Forwarded-For"):
                v = self.headers.get(h)
                if v:
                    return v.split(",")[0].strip()
            return self.client_address[0]

        def _token(self) -> str | None:
            auth = self.headers.get("Authorization", "")
            return auth[7:].strip() or None if auth.startswith("Bearer ") else None

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 200_000:  # 포털 성적 가져오기는 수백 과목이 올 수 있다
                raise ApiError(413, "요청이 너무 커요.")
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise ApiError(400, "잘못된 요청이에요.")

        def _handle(self, fn) -> None:
            try:
                self._json(200, fn() or {"ok": True})
            except ApiError as e:
                self._json(e.status, {"error": e.message, **e.extra})
            except (BrokenPipeError, ConnectionResetError):
                pass  # 사용자가 답변을 멈추면 연결이 끊긴다
            except Exception as e:
                traceback.print_exc()
                # 오류 종류(클래스 이름)만 붙인다. 메시지에는 키·경로가 들어갈 수 있어 보내지 않는다.
                self._json(502, {"error": "결과를 불러오지 못했어요. 잠시 뒤 다시 시도해 주세요.", "retry": True,
                                 "detail": type(e).__name__})

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/api/syllabus":
                q = parse_qs(u.query)
                return self._handle(lambda: app.syllabus(q.get("code", [""])[0], q.get("section", [""])[0]))
            if u.path == "/api/conditions":
                return self._handle(app.conditions)
            if u.path == "/api/me":
                return self._handle(lambda: app.me(self._token()))
            if u.path == "/api/status":
                return self._handle(lambda: {"rag": app.use_rag, "term": CURRENT_TERM, "model": app.settings.model})
            if u.path.startswith("/api/"):
                return self._json(404, {"error": "없는 주소예요."})
            return super().do_GET()

        def do_POST(self):
            path = urlparse(self.path).path
            routes = {
                "/api/login": lambda b: app.login(b.get("student_id"), b.get("password")),
                "/api/import": lambda b: app.import_portal(b),
                "/api/logout": lambda b: app.logout(self._token()),
                "/api/chat": lambda b: app.chat(b.get("question", ""), b.get("conversation_id", ""), self._token(), self._ip()),
                "/api/reset": lambda b: app.reset(b.get("conversation_id", "")),
            }
            if path not in routes:
                return self._json(404, {"error": "없는 주소예요."})
            self._handle(lambda: routes[path](self._body()))

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--no-rag", action="store_true")
    ap.add_argument("--model", default=None, help=".env 의 CHATKHU_MODEL 대신 쓸 모델(예: gpt-5.6-luna)")
    ap.add_argument("--session-min", type=float, default=SESSION_SEC / 60, help="로그인 유지 시간(분)")
    args = ap.parse_args()
    app = App(use_rag=not args.no_rag, session_sec=int(args.session_min * 60), model=args.model)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(app))
    print(f"경희 Campus AI - http://{args.host}:{args.port}  (RAG {'켜짐' if app.use_rag else '꺼짐'}, "
          f"로그인 {args.session_min:g}분, 하루 한도 전체 {DAILY_LIMIT or '없음'} / IP당 {IP_DAILY_LIMIT or '없음'})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
