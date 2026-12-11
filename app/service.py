import copy
import sqlite3
import threading
import time

from .engine import Dialogue

SESSION_TTL = 7200
MASKED = "[ответ в форме]"


class Service:
    def __init__(self, engine, journal=None):
        self.engine = engine
        self.journal = journal
        self.sessions = {}
        self.lock = threading.Lock()
        self.notices = {}

    def apply_change(self, topic_ids):
        topic_ids = set(topic_ids)
        with self.lock:
            self.engine.catalog.reload()
            for sid, (_, state) in self.sessions.items():
                touched = {state.topic} | {item[1] for item in state.history}
                if touched & topic_ids:
                    state.reset("")
                    state.history.clear()
                    state.revision += 1
                    self.notices[sid] = "Сценарий обновили. Выберите тему ещё раз."

    def chat(self, msg):
        if not isinstance(msg, dict):
            raise ValueError("Ожидается JSON-объект.")
        sid = msg.get("session_id")
        if not isinstance(sid, str) or not 8 <= len(sid) <= 128:
            raise ValueError("Длина session_id должна быть от 8 до 128 символов.")
        commands = set(msg) & {"action", "intent_id", "choice", "text", "name"}
        if len(commands) != 1:
            raise ValueError("Передайте один ответ или одну команду.")
        for k in ("text", "action", "intent_id", "choice"):
            if k in msg and not isinstance(msg[k], str):
                raise ValueError(f"Поле {k} должно содержать строку.")
        if "name" in msg and (not isinstance(msg["name"], dict) or
                              not all(isinstance(v, str) for v in msg["name"].values())):
            raise ValueError("Имя и фамилия передаются строками.")
        with self.lock:
            now = time.monotonic()
            self.sessions = {k: v for k, v in self.sessions.items() if now - v[0] < SESSION_TTL}
            old = self.sessions.get(sid)
            if sid in self.notices:
                notice = self.notices.pop(sid)
                state = copy.deepcopy(old[1]) if old else Dialogue()
                view = self.engine.render(state, notice)
                self.sessions[sid] = now, state
                self.record(sid, msg, "menu", view)
                return view
            state = copy.deepcopy(old[1]) if old else Dialogue()
            prior = self.engine.current(state)["type"] if state.topic else "menu"
            if not old and msg.get("revision", 0) != 0:
                view = self.engine.render(state, "Срок сессии истёк. Выберите тему ещё раз.")
            else:
                view = self.engine.respond(state, msg)
            self.sessions[sid] = now, state
        self.record(sid, msg, prior, view)
        return view

    def user_text(self, msg, prior):
        if "intent_id" in msg:
            item = self.engine.catalog.intents.get(msg["intent_id"])
            return item["title"] if item else "[неизвестная тема]"
        if "choice" in msg:
            return msg["choice"][:200]
        if "action" in msg:
            return "[" + msg["action"][:40] + "]"
        if "name" in msg:
            return "[имя]"
        text = msg.get("text", "")
        return text[:500] if prior in {"menu", "choice"} else MASKED

    def record(self, sid, msg, prior, view):
        if self.journal is None or msg.get("action") == "resume":
            return
        status = "error" if view["error"] else view["status"]
        entries = [
            {"role": "user", "text": self.user_text(msg, prior)},
            {"role": "bot", "text": view["reply"], "intent": view["intent"],
             "score": view["score"], "status": status},
        ]
        try:
            self.journal.log(sid, entries)
        except sqlite3.Error:
            pass
