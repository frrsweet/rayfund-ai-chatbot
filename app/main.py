import hmac
import json
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict, deque

from fastapi import FastAPI, Header, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import DEFAULT_ADMIN_KEY, Settings
from .engine import Catalog, Engine
from .scenarios import ScenarioError, Scenarios
from .service import Service
from .store import Journal, Requests

MAX_BODY = 65536
RATE_WINDOW = 60
GLOBAL_KEY = "*"
RECAPTCHA_VERIFY_URL = "https://www.google.com/recaptcha/api/siteverify"


class RateLimiter:
    """Sliding-window limiter. Used both per-client (by IP/proxy key) and,
    with a single fixed key, as a server-wide cap on total requests."""

    def __init__(self, limit, window=RATE_WINDOW):
        self.limit = limit
        self.window = window
        self.hits = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key):
        now = time.monotonic()
        with self.lock:
            if len(self.hits) > 10000:
                self.hits = defaultdict(deque, {k: v for k, v in self.hits.items()
                                                if v and now - v[-1] < self.window})
            window = self.hits[key]
            while window and now - window[0] > self.window:
                window.popleft()
            if len(window) >= self.limit:
                return False
            window.append(now)
            return True


class CaptchaGate:
    """Tracks consecutive requests per client within a window. Once a client
    crosses `threshold` requests without a break, further requests must carry
    a verified captcha token. A successful verification resets the counter
    and grants a cooldown period before counting starts again."""

    def __init__(self, threshold, window, cooldown):
        self.threshold = threshold
        self.window = window
        self.cooldown = cooldown
        self.hits = defaultdict(deque)
        self.verified_until = {}
        self.lock = threading.Lock()

    def _in_cooldown(self, key, now):
        return self.verified_until.get(key, 0.0) > now

    def needs_challenge(self, key):
        now = time.monotonic()
        with self.lock:
            if self._in_cooldown(key, now):
                return False
            window = self.hits[key]
            while window and now - window[0] > self.window:
                window.popleft()
            return len(window) >= self.threshold

    def record(self, key):
        now = time.monotonic()
        with self.lock:
            if self._in_cooldown(key, now):
                return
            if len(self.hits) > 10000:
                self.hits = defaultdict(deque, {k: v for k, v in self.hits.items()
                                                if v and now - v[-1] < self.window})
            self.hits[key].append(now)

    def mark_verified(self, key):
        now = time.monotonic()
        with self.lock:
            self.hits[key].clear()
            if len(self.verified_until) > 10000:
                self.verified_until = {k: v for k, v in self.verified_until.items() if v > now}
            self.verified_until[key] = now + self.cooldown


def verify_recaptcha(secret, token, remote_ip=None, timeout=5):
    if not token or not isinstance(token, str):
        return False
    data = {"secret": secret, "response": token}
    if remote_ip:
        data["remoteip"] = remote_ip
    payload = urllib.parse.urlencode(data).encode("ascii")
    try:
        with urllib.request.urlopen(RECAPTCHA_VERIFY_URL, data=payload, timeout=timeout) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return False
    return bool(result.get("success"))


def error(status, text, **extra):
    return JSONResponse({"error": text, **extra}, status_code=status)


def create_app(settings=None):
    cfg = settings or Settings.from_env()
    static = cfg.root / "static"
    requests = Requests(cfg.db_path)
    journal = Journal(cfg.db_path)
    catalog = Catalog(cfg.root)
    service = Service(Engine(catalog, requests.save), journal)
    store = Scenarios(cfg.root, cfg.db_path.parent / "scenario_history")
    limiter = RateLimiter(cfg.rate_limit)
    global_limiter = RateLimiter(cfg.global_rate_limit)
    captcha_gate = CaptchaGate(cfg.captcha_threshold, cfg.captcha_window, cfg.captcha_cooldown)
    app = FastAPI(title="rayfund-bot", docs_url=None, redoc_url=None, openapi_url=None)

    def client_key(request):
        if cfg.trust_proxy:
            forwarded = request.headers.get("x-forwarded-for", "")
            if forwarded:
                return forwarded.split(",")[-1].strip()
        return request.client.host if request.client else "unknown"

    def admin_ok(key):
        return bool(key) and hmac.compare_digest(key.encode(), cfg.admin_key.encode())

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health():
        return {"ok": True, "scenarios": len(catalog.intents)}

    @app.get("/api/config")
    def public_config():
        # Безопасно отдавать клиенту: site key reCAPTCHA предназначен для фронтенда.
        return {"captcha_site_key": cfg.recaptcha_site_key if cfg.recaptcha_secret_key else ""}

    @app.post("/api/chat")
    async def chat(request: Request):
        if not global_limiter.allow(GLOBAL_KEY):
            return error(503, "Сервис сейчас перегружен запросами. Попробуйте через минуту.")
        key = client_key(request)
        if not limiter.allow(key):
            return error(429, "Слишком много запросов. Подождите минуту и повторите.")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return error(415, "Требуется application/json.")
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_BODY:
            return error(413, "Допустимый размер запроса — до 64 КБ.")
        raw = await request.body()
        if not 0 < len(raw) <= MAX_BODY:
            return error(413, "Допустимый размер запроса — до 64 КБ.")
        try:
            msg = json.loads(raw.decode("utf-8"))
        except ValueError:
            return error(400, "Тело запроса должно быть корректным JSON.")
        if cfg.recaptcha_secret_key and captcha_gate.needs_challenge(key):
            token = msg.get("captcha_token") if isinstance(msg, dict) else None
            remote_ip = key if cfg.trust_proxy else None
            ok = await run_in_threadpool(verify_recaptcha, cfg.recaptcha_secret_key, token, remote_ip)
            if not ok:
                return error(429, "Подтвердите, что вы не робот, чтобы продолжить.",
                             captcha_required=True, site_key=cfg.recaptcha_site_key)
            captcha_gate.mark_verified(key)
        captcha_gate.record(key)
        try:
            view = await run_in_threadpool(service.chat, msg)
        except (ValueError, RecursionError) as exc:
            return error(400, str(exc))
        except sqlite3.Error:
            return error(503, "Не удалось сохранить заявку. Проверьте доступ к базе и повторите ответ.")
        return JSONResponse(view)

    @app.get("/api/admin/messages")
    def admin_messages(limit: int = 200, x_admin_key: str | None = Header(default=None)):
        if not admin_ok(x_admin_key):
            return error(401, "Неверный ключ доступа.")
        return journal.recent(max(1, min(limit, 1000)))

    @app.get("/api/admin/applications")
    def admin_applications(x_admin_key: str | None = Header(default=None)):
        if not admin_ok(x_admin_key):
            return error(401, "Неверный ключ доступа.")
        return list(reversed(list(requests.entries())))

    def guard(request, key, write=False):
        if not admin_ok(key):
            return error(401, "Неверный ключ доступа.")
        if write and cfg.admin_key == DEFAULT_ADMIN_KEY:
            local = request.client.host if request.client else ""
            if cfg.trust_proxy or local not in {"127.0.0.1", "::1", "testclient"}:
                return error(403, "Запись отключена: задайте свой ADMIN_KEY вместо стандартного.")
        return None

    def scenario_call(action, topics=()):
        try:
            result = action()
        except ScenarioError as exc:
            return error(exc.status, exc.errors[0], errors=exc.errors)
        if topics:
            service.apply_change(topics(result) if callable(topics) else topics)
        return JSONResponse(result)

    @app.get("/api/admin/scenarios")
    def scenarios_list(request: Request, x_admin_key: str | None = Header(default=None)):
        return guard(request, x_admin_key) or scenario_call(store.listing)

    @app.get("/api/admin/scenario-history")
    def scenarios_history(request: Request, x_admin_key: str | None = Header(default=None)):
        return guard(request, x_admin_key) or JSONResponse(store.history())

    @app.post("/api/admin/scenario-history/{stamp}/restore")
    def scenarios_restore(stamp: str, request: Request, x_admin_key: str | None = Header(default=None)):
        denied = guard(request, x_admin_key, True)
        if denied:
            return denied
        def action():
            return {"id": store.restore(stamp)}
        return scenario_call(action, lambda r: [r["id"]])

    @app.get("/api/admin/scenarios/{topic_id}")
    def scenarios_get(topic_id: str, request: Request, x_admin_key: str | None = Header(default=None)):
        return guard(request, x_admin_key) or scenario_call(lambda: store.get(topic_id))

    @app.put("/api/admin/scenarios/{topic_id}")
    async def scenarios_put(topic_id: str, request: Request, x_admin_key: str | None = Header(default=None)):
        denied = guard(request, x_admin_key, True)
        if denied:
            return denied
        try:
            body = await request.json()
            topic, flow, version = body["topic"], body["flow"], body["version"]
            assert isinstance(topic, dict) and isinstance(flow, dict)
        except (ValueError, KeyError, AssertionError):
            return error(400, "Ожидаются поля topic, flow и version.")
        return scenario_call(lambda: store.save(topic_id, topic, flow, version), [topic_id])

    @app.post("/api/admin/scenarios")
    async def scenarios_create(request: Request, x_admin_key: str | None = Header(default=None)):
        denied = guard(request, x_admin_key, True)
        if denied:
            return denied
        try:
            body = await request.json()
            topic_id, title, section = str(body["id"]), str(body["title"]).strip(), str(body["section"])
        except (ValueError, KeyError):
            return error(400, "Ожидаются поля id, title и section.")
        return scenario_call(lambda: {**store.create(topic_id, title, section), "id": topic_id}, [topic_id])

    @app.delete("/api/admin/scenarios/{topic_id}")
    def scenarios_delete(topic_id: str, request: Request, x_admin_key: str | None = Header(default=None)):
        denied = guard(request, x_admin_key, True)
        if denied:
            return denied
        def action():
            store.delete(topic_id)
            return {"deleted": topic_id}
        return scenario_call(action, [topic_id])

    @app.get("/admin/scenarios")
    def scenarios_page():
        return FileResponse(static / "scenarios.html")

    @app.get("/")
    def index():
        response = FileResponse(static / "index.html")
        if cfg.embed_origins:
            response.headers["Content-Security-Policy"] = "frame-ancestors 'self' " + " ".join(cfg.embed_origins)
        return response

    @app.get("/demo")
    def demo():
        return FileResponse(static / "demo_site.html")

    @app.get("/admin")
    def admin_page():
        return FileResponse(static / "admin.html")

    app.mount("/static", StaticFiles(directory=static), name="static")
    return app
