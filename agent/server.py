"""사내 헬프데스크 웹 서버. 화면(web/index.html)과 JSON API를 제공한다.

실행: .venv\\Scripts\\python.exe agent/server.py   →  http://localhost:8600
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import anthropic

import core
import tools

PORT = 8600
WEB = Path(__file__).resolve().parent / "web"
PAGES = {"/": "index.html", "/dashboard": "dashboard.html"}
histories = {}  # 사용자별 대화 기록 (메모리, 서버 재시작 시 초기화)
locks = {u: threading.Lock() for u in core.PEOPLE}


def chat(user, text):
    key = core.api_key()
    if not key:
        return {"answer": "API 키가 없어요. 프로젝트 폴더의 secrets.toml에 ANTHROPIC_API_KEY를 넣어 주세요.", "tools": []}
    with locks[user]:  # 같은 사용자의 메시지는 차례로 처리
        history = histories.setdefault(user, [])
        history.append({"role": "user", "content": text})
        try:
            start = time.monotonic()
            answer, used, (tok_in, tok_out) = core.agent_turn(
                anthropic.Anthropic(api_key=key), user, core.PEOPLE[user], history)
            tools.log_chat(user, time.monotonic() - start, tok_in, tok_out, [n for n, _, _ in used])
        except anthropic.AuthenticationError:
            answer, used = "API 키가 올바르지 않아요.", []
        except anthropic.RateLimitError:
            answer, used = "요청이 많아요. 잠시 후 다시 시도해 주세요.", []
        except anthropic.APIStatusError as e:
            answer, used = f"API 오류가 났어요 ({e.status_code}).", []
        except anthropic.APIConnectionError:
            answer, used = "API 서버에 연결하지 못했어요.", []
    return {"answer": answer, "tools": [{"name": n, "input": i, "output": o} for n, i, o in used]}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _user(self, value):
        return value if value in core.PEOPLE else None

    def do_GET(self):
        url = urlparse(self.path)
        if url.path in PAGES:
            return self._send(200, (WEB / PAGES[url.path]).read_bytes(), "text/html; charset=utf-8")
        if url.path == "/api/users":
            return self._send(200, [{"name": n, "dept": d, "role": None} for n, d in core.PEOPLE.items()]
                              + [{"name": n, "dept": d, "role": r} for n, (d, r) in core.APPROVERS.items()])
        if url.path == "/api/metrics":
            return self._send(200, tools.metrics())
        if url.path == "/api/inbox":
            name = parse_qs(url.query).get("user", [""])[0]
            if name not in core.APPROVERS:
                return self._send(403, {"error": "결재 담당자가 아닙니다."})
            dept, role = core.APPROVERS[name]
            return self._send(200, tools.inbox(role, dept))
        if url.path == "/api/notices":
            user = self._user(parse_qs(url.query).get("user", [""])[0])
            return self._send(200, tools.unseen_decisions(user) if user else [])
        if url.path == "/api/requests":
            user = self._user(parse_qs(url.query).get("user", [""])[0])
            if not user:
                return self._send(400, {"error": "unknown user"})
            return self._send(200, tools.list_requests(sender=user, limit=20))
        self._send(404, {"error": "not found"})

    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": "bad json"})
        # shortcut: 로그인 없이 화면에서 고른 이름을 그대로 믿는다. 실제 도입 때는 사내 SSO로 본인 확인을 붙인다.
        if self.path == "/api/decide":
            name = body.get("user")
            if name not in core.APPROVERS:
                return self._send(403, {"error": "결재 담당자가 아닙니다."})
            dept, role = core.APPROVERS[name]
            return self._send(200, tools.decide(name, role, dept, str(body.get("id", "")), body.get("approve") is True,
                                                body.get("amount"), str(body.get("reason") or "")))
        user = self._user(body.get("user"))
        if not user:
            return self._send(400, {"error": "unknown user"})
        if self.path == "/api/seen":
            tools.mark_seen(user, [n for n in body.get("ns", []) if isinstance(n, int)])
            return self._send(200, {"ok": True})
        if self.path == "/api/chat":
            text = str(body.get("text", "")).strip()[:2000]
            if not text:
                return self._send(400, {"error": "empty message"})
            return self._send(200, chat(user, text))
        if self.path == "/api/reset":
            histories.pop(user, None)
            return self._send(200, {"ok": True})
        self._send(404, {"error": "not found"})

    def log_message(self, fmt, *args):  # 요청마다 찍히는 기본 로그는 끈다
        pass


if __name__ == "__main__":
    print(f"사내 헬프데스크: http://localhost:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
