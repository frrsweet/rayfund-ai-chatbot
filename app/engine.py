"""Stateful dialogue over the editable intents index and scenario graphs."""
import copy
import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4


def normalized(text):
    return " ".join(re.findall(r"[\w]+", text.casefold().replace("ё", "е")))


class Catalog:
    def __init__(self, root: Path):
        self.root = root
        self.reload()

    def reload(self):
        def load(path):
            return json.loads((self.root / path).read_text(encoding="utf-8"))
        sections = load("scenarios/sections.json")
        intents = {i["id"]: i for i in load("intents.yaml")}
        flows = {key: load(i["flow"]) for key, i in intents.items()}
        phrases = {key: [normalized(x) for x in i["paraphrases"]] for key, i in intents.items()}
        self.sections, self.intents, self.flows, self.phrases = sections, intents, flows, phrases

    def match(self, query, section):
        query = normalized(query[:240])
        if not query:
            return []
        words = set(query.split())
        def similarity(phrase):
            other = set(phrase.split())
            overlap = len(words & other)
            return max(SequenceMatcher(None, query, phrase).ratio(),
                       2 * overlap / (len(words) + len(other)))
        ranks = [(max(similarity(p) for p in phrases), key)
                 for key, phrases in self.phrases.items()
                 if not section or self.intents[key]["section"] == section]
        return sorted(ranks, reverse=True)


@dataclass
class Dialogue:
    section: str = ""
    topic: str = ""
    step: str = ""
    data: dict = field(default_factory=dict)
    revision: int = 0
    ticket: str = ""
    draft_id: str = field(default_factory=lambda: uuid4().hex)
    history: list = field(default_factory=list)

    def reset(self, section=""):
        self.section, self.topic, self.step = section, "", ""
        self.data.clear()
        self.ticket = ""
        self.draft_id = uuid4().hex

    def snapshot(self):
        return (self.section, self.topic, self.step, copy.deepcopy(self.data), self.ticket, self.draft_id)

    def restore(self, snapshot):
        self.section, self.topic, self.step, self.data, self.ticket, self.draft_id = snapshot


def button(title, **command):
    return {"title": title, **command}


class Engine:
    HISTORY_LIMIT = 50

    def __init__(self, catalog, submit):
        self.catalog = catalog
        self.submit = submit

    def current(self, s):
        return self.catalog.flows[s.topic]["nodes"][s.step]

    def remember(self, s):
        """Save a snapshot right before a mutating step, so `back` can undo it."""
        s.history.append(s.snapshot())
        if len(s.history) > self.HISTORY_LIMIT:
            s.history.pop(0)

    def render(self, s, error=None):
        c = self.catalog
        result = {"intent": s.topic or None, "section": c.sections.get(s.section),
                  "title": c.intents[s.topic]["title"] if s.topic else None,
                  "revision": s.revision, "step": s.step or None, "score": None,
                  "url": None, "escalate": False, "suggestions": [], "actions": [],
                  "status": "question", "error": error}
        if not s.topic:
            result.update(status="menu", input="menu")
            if not s.section:
                result.update(reply="Чем вам помочь?", options=[
                    button(label, action="section:" + key) for key, label in c.sections.items()])
            else:
                result.update(reply="Какую помощь вы хотите оказать?" if s.section == "2" else "По какому вопросу вы обращаетесь?", options=[
                    button(i["title"], intent_id=i["id"]) for i in c.intents.values() if i["section"] == s.section])
        else:
            node = self.current(s)
            kind = node["type"]
            result.update(input=kind, reply=node["text"], options=[])
            link = re.search(r"https?://[^\s<>()]+", node["text"])
            if link:
                result["url"] = link.group().rstrip(".,!?;:")
            if kind == "choice":
                result["options"] = [button(o["label"], choice=o["label"]) for o in node["options"]]
            elif kind in {"info", "link", "stop", "submit"}:
                result["status"] = "saved" if kind == "submit" else kind
                if s.ticket:
                    result["request_id"] = s.ticket
                    result["reply"] += f" Номер заявки — {s.ticket}."
            if node.get("optional"):
                result["options"].append(button("Пропустить", action="skip"))
            result["actions"].append(button("К темам раздела", action="topics"))
        if s.section:
            result["actions"].append(button("В главное меню", action="home"))
        if s.history:
            result["actions"].insert(0, button("Назад", action="back"))
        return result

    def record(self, s, node, value):
        spec = node.get("field")
        if not spec:
            return
        group = s.data.setdefault(spec["card"], {})
        if node["type"] == "name":
            group.update(zip(node["parts"], value))
        else:
            group[spec["name"]] = value

    def enter(self, s, dest, select=None):
        if ":" in dest:
            s.topic, dest = dest.split(":", 1)
            s.section = self.catalog.intents[s.topic]["section"]
        s.step = dest
        node = self.current(s)
        if select is not None:
            option = next(o for o in node["options"] if o["label"] == select)
            self.choose(s, node, option)
        elif node["type"] == "submit":
            s.ticket = self.submit(s.draft_id, s.topic, s.data)
            s.data.clear()
        elif node["type"] in {"stop", "info", "link"}:
            s.data.clear()

    def choose(self, s, node, option):
        self.record(s, node, option.get("value", option["label"]))
        self.enter(s, option["next"], option.get("select"))

    def start(self, s, key):
        s.reset(self.catalog.intents[key]["section"])
        s.topic = key
        self.enter(s, self.catalog.flows[key]["entry"])

    def menu_text(self, s, text):
        if normalized(text) in {"привет", "здравствуйте", "добрый день", "начать", "старт"}:
            return self.render(s)
        for key, title in self.catalog.sections.items():
            if normalized(text) == normalized(title):
                self.remember(s)
                s.reset(key)
                return self.render(s)
        ranks = self.catalog.match(text, s.section)
        if ranks and ranks[0][0] >= .76 and (len(ranks) == 1 or ranks[0][0] - ranks[1][0] > .06):
            score, key = ranks[0]
            self.remember(s)
            self.start(s, key)
            view = self.render(s)
            view["score"] = round(score, 3)
            return view
        view = self.render(s)
        matches = [button(self.catalog.intents[k]["title"], intent_id=k) for v,k in ranks[:3] if v >= .45]
        if matches:
            view.update(status="suggest", reply="Уточните, пожалуйста, тему обращения.",
                        suggestions=matches, options=matches)
            view["actions"].insert(0, button("Все темы", action="topics"))
        else:
            view.update(status="fallback", error="Не удалось определить тему. Выберите подходящий вариант.")
        return view

    def respond(self, s, msg):
        action = msg.get("action")
        if action == "resume":
            return self.render(s)
        if "revision" in msg and msg["revision"] != s.revision:
            return self.render(s, "Диалог уже изменился. Ниже его текущий шаг.")
        s.revision += 1
        if action == "back":
            if not s.history:
                return self.render(s, "Это начало разговора — отступать некуда.")
            s.restore(s.history.pop())
            return self.render(s)
        if action in {"home", "topics"}:
            self.remember(s)
            s.reset(s.section if action == "topics" else "")
            return self.render(s)
        if action and action.startswith("section:") and action[8:] in self.catalog.sections:
            self.remember(s)
            s.reset(action[8:])
            return self.render(s)
        if "intent_id" in msg:
            key = msg["intent_id"]
            if key not in self.catalog.intents:
                return self.render(s, "Такой темы нет. Выберите тему из списка.")
            self.remember(s)
            self.start(s, key)
            return self.render(s)
        text = msg.get("text", "").strip()
        if not s.topic:
            return self.menu_text(s, text) if text else self.render(s)
        node = self.current(s)
        kind = node["type"]
        if kind in {"stop", "submit", "link", "info"}:
            return self.render(s)
        if action == "skip" and node.get("optional"):
            self.remember(s)
            self.enter(s, node["next"])
        elif kind == "choice":
            selection = msg.get("choice", text)
            opt = next((o for o in node["options"] if
                        normalized(o["label"]) == normalized(selection)), None)
            if opt is None:
                return self.render(s, "Выберите один из предложенных ответов.")
            self.remember(s)
            self.choose(s, node, opt)
        else:
            try:
                value = validated(kind, text, msg.get("name"))
            except ValueError as exc:
                return self.render(s, str(exc))
            self.remember(s)
            rule = node.get("stop_if")
            if rule and value < rule["below"]:
                self.enter(s, rule["next"])
            else:
                self.record(s, node, value)
                self.enter(s, node["next"])
        return self.render(s)


def validated(kind, text, name):
    if kind == "name":
        if name is None:
            parts = text.split("|", 1) if "|" in text else text.split(maxsplit=1)
        else:
            parts = [name.get("surname", ""), name.get("first_name", "")]
        if len(parts) != 2 or not all(p.strip() for p in parts):
            raise ValueError("Укажите фамилию и имя в отдельных полях.")
        return [p.strip() for p in parts]
    if not text:
        raise ValueError("Введите ответ, чтобы продолжить.")
    if kind == "integer":
        if not re.fullmatch(r"[0-9]{1,3}", text):
            raise ValueError("Укажите возраст целым числом в годах, например 18.")
        return int(text)
    if kind == "email":
        local, _, domain = text.rpartition("@")
        labels = domain.split(".")
        valid_domain = len(labels) >= 2 and all(
            1 <= len(label) <= 63 and label[0].isalnum() and label[-1].isalnum()
            and label.replace("-", "").isalnum() for label in labels)
        if (not re.fullmatch(r"[\w!#$%&'*+/=?^`{|}~.-]+", local)
                or local.startswith(".") or local.endswith(".") or ".." in local
                or len(local) > 64 or len(text) > 254 or not valid_domain):
            raise ValueError("Проверьте адрес почты, например name@example.org.")
    if kind == "url":
        try:
            url = urlsplit(text)
            valid = url.scheme in {"http", "https"} and url.hostname and not re.search(r"\s", text)
            _ = url.port  # Reject malformed ports.
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("Укажите ссылку с https:// или http:// либо пропустите вопрос.")
    return text
