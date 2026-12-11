import hashlib
import json
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

from .engine import normalized

TERMINAL = {"stop", "info", "link", "submit"}
ANSWER = {"text", "name", "email", "integer", "url"}
TYPES = TERMINAL | ANSWER | {"choice"}
TOPIC_ID = re.compile(r"[a-z][a-z0-9_]{1,40}")
STEP_ID = re.compile(r"[A-Za-z0-9_]{1,40}")
HISTORY_LIMIT = 50


class ScenarioError(Exception):
    def __init__(self, errors, status=400):
        super().__init__("; ".join(errors))
        self.errors = errors
        self.status = status


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def digest(topic, flow):
    blob = json.dumps([topic, flow], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def split_dest(dest, topic_id):
    if ":" in dest:
        other, step = dest.split(":", 1)
        return other, step
    return topic_id, dest


def validate(topic_id, topic, flow, sections, flows):
    errors, warnings = [], []
    if not TOPIC_ID.fullmatch(topic_id or ""):
        errors.append("Идентификатор темы: латинские буквы, цифры и «_», начинается с буквы.")
    if topic.get("section") not in sections:
        errors.append("Выберите раздел темы.")
    if not str(topic.get("title", "")).strip():
        errors.append("У темы нет названия.")
    phrases = topic.get("paraphrases")
    if not isinstance(phrases, list) or not any(isinstance(p, str) and p.strip() for p in phrases):
        errors.append("Добавьте хотя бы одну фразу, по которой бот узнаёт тему.")
    nodes = flow.get("nodes")
    if not isinstance(nodes, dict) or not nodes:
        errors.append("В теме нет ни одного шага.")
        return errors, warnings
    entry = flow.get("entry")
    if entry not in nodes:
        errors.append("Не выбран первый шаг темы.")

    def name(step_id):
        text = str(nodes.get(step_id, {}).get("text", "")).strip()
        return f"«{step_id}»" if not text else f"«{text[:30]}» ({step_id})"

    def target_ok(dest, where):
        if not isinstance(dest, str) or not dest:
            errors.append(f"{where}: не указан переход.")
            return None
        other, step = split_dest(dest, topic_id)
        known = nodes if other == topic_id else flows.get(other, {}).get("nodes")
        if known is None or step not in known:
            errors.append(f"{where}: переход «{dest}» ведёт в несуществующий шаг.")
            return None
        return (other, step)

    edges = {}
    for step_id, node in nodes.items():
        label = name(step_id)
        if not STEP_ID.fullmatch(step_id):
            errors.append(f"Шаг «{step_id}»: идентификатор из латиницы, цифр и «_».")
        if not isinstance(node, dict) or node.get("type") not in TYPES:
            errors.append(f"Шаг {label}: неизвестный тип.")
            continue
        if not str(node.get("text", "")).strip():
            errors.append(f"Шаг {label}: пустой текст.")
        kind = node["type"]
        out = []
        if kind == "choice":
            options = node.get("options")
            if not isinstance(options, list) or not options:
                errors.append(f"Шаг {label}: нет вариантов ответа.")
                options = []
            seen = set()
            for option in options:
                title = str(option.get("label", "")).strip()
                if not title:
                    errors.append(f"Шаг {label}: у варианта ответа нет текста кнопки.")
                    continue
                if normalized(title) in seen:
                    errors.append(f"Шаг {label}: две кнопки «{title}».")
                seen.add(normalized(title))
                dest = target_ok(option.get("next"), f"Шаг {label}, кнопка «{title}»")
                if dest:
                    out.append(dest)
                    if option.get("select"):
                        other, step = dest
                        target = (nodes if other == topic_id else flows[other]["nodes"])[step]
                        labels = [o.get("label") for o in target.get("options", [])]
                        if target.get("type") != "choice" or option["select"] not in labels:
                            errors.append(f"Шаг {label}, кнопка «{title}»: автоответ «{option['select']}» не найден в шаге назначения.")
        elif kind in ANSWER:
            dest = target_ok(node.get("next"), f"Шаг {label}")
            if dest:
                out.append(dest)
            if kind == "name" and not (isinstance(node.get("parts"), list) and node["parts"]):
                errors.append(f"Шаг {label}: у шага с именем нет частей (parts).")
            rule = node.get("stop_if")
            if rule is not None:
                if not isinstance(rule.get("below"), int):
                    errors.append(f"Шаг {label}: порог «меньше» должен быть числом.")
                dest = target_ok(rule.get("next"), f"Шаг {label}, ограничение")
                if dest:
                    out.append(dest)
        field = node.get("field")
        if field is not None and not (str(field.get("card", "")).strip() and str(field.get("name", "")).strip()):
            errors.append(f"Шаг {label}: у поля заявки нет названия.")
        edges[(topic_id, step_id)] = out

    if entry in nodes:
        reach, todo = set(), [(topic_id, entry)]
        while todo:
            current = todo.pop()
            if current in reach:
                continue
            reach.add(current)
            todo.extend(o for o in edges.get(current, []) if o[0] == topic_id)
        for step_id in nodes:
            if (topic_id, step_id) not in reach:
                warnings.append(f"Шаг {name(step_id)} недостижим: на него никто не ссылается.")

    ends = {(topic_id, s) for s, n in nodes.items() if isinstance(n, dict) and n.get("type") in TERMINAL}
    good, grew = set(ends), True
    while grew:
        grew = False
        for src, outs in edges.items():
            if src not in good and any(o in good or o[0] != topic_id for o in outs):
                good.add(src)
                grew = True
    for step_id in nodes:
        key = (topic_id, step_id)
        if key in edges and key not in good:
            errors.append(f"Шаг {name(step_id)}: из него нельзя дойти до конца диалога.")
    return errors, warnings


class Scenarios:
    def __init__(self, root, history_dir):
        self.root = Path(root)
        self.history_dir = Path(history_dir)
        self.lock = threading.RLock()

    def read(self, rel):
        return json.loads((self.root / rel).read_text(encoding="utf-8"))

    def intents(self):
        return self.read("intents.yaml")

    def sections(self):
        return self.read("scenarios/sections.json")

    def flows(self, intents=None):
        return {i["id"]: self.read(i["flow"]) for i in (intents or self.intents())
                if (self.root / i["flow"]).exists()}

    def listing(self):
        intents = self.intents()
        flows = self.flows(intents)
        return {"sections": self.sections(), "topics": [
            {"id": i["id"], "title": i["title"], "section": i["section"], "number": i.get("number"),
             "steps": len(flows.get(i["id"], {}).get("nodes", {})),
             "version": digest(i, flows.get(i["id"]))} for i in intents]}

    def get(self, topic_id):
        intents = self.intents()
        topic = next((i for i in intents if i["id"] == topic_id), None)
        if topic is None:
            raise ScenarioError(["Такой темы нет."], 404)
        flow = self.read(topic["flow"])
        return {"topic": topic, "flow": flow, "version": digest(topic, flow),
                "others": {k: {"title": next(i["title"] for i in intents if i["id"] == k),
                               "steps": {s: str(n.get("text", ""))[:60] for s, n in f.get("nodes", {}).items()}}
                           for k, f in self.flows(intents).items() if k != topic_id}}

    def check(self, topic_id, topic, flow):
        intents = [i for i in self.intents() if i["id"] != topic_id]
        flows = self.flows(intents)
        return validate(topic_id, topic, flow, self.sections(), flows)

    def put_state(self, intents, topic_id, topic, flow):
        rel = topic["flow"]
        replaced = False
        for index, item in enumerate(intents):
            if item["id"] == topic_id:
                intents[index], replaced = topic, True
        if not replaced:
            intents.append(topic)
        before_flow = self.read(rel) if (self.root / rel).exists() else None
        try:
            dump(self.root / rel, flow)
            dump(self.root / "intents.yaml", intents)
        except OSError as exc:
            if before_flow is None:
                (self.root / rel).unlink(missing_ok=True)
            else:
                dump(self.root / rel, before_flow)
            raise ScenarioError([f"Не удалось записать файлы: {exc}"], 500)

    def remember(self, topic_id, action, topic, flow):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        folder = self.history_dir / f"{stamp}__{topic_id}__{action}"
        folder.mkdir(parents=True, exist_ok=True)
        dump(folder / "state.json", {"id": topic_id, "action": action, "topic": topic, "flow": flow,
                                     "time": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        for old in sorted(self.history_dir.iterdir())[:-HISTORY_LIMIT]:
            shutil.rmtree(old, ignore_errors=True)

    def save(self, topic_id, topic, flow, version):
        with self.lock:
            current = self.get(topic_id)
            if version != current["version"]:
                raise ScenarioError(["Тему уже изменили. Обновите страницу, чтобы не затереть чужие правки."], 409)
            topic = {**topic, "id": topic_id, "flow": current["topic"]["flow"]}
            flow = {**flow, "id": topic_id}
            errors, warnings = self.check(topic_id, topic, flow)
            if errors:
                raise ScenarioError(errors, 422)
            self.remember(topic_id, "save", current["topic"], current["flow"])
            self.put_state(self.intents(), topic_id, topic, flow)
            return {"version": digest(topic, flow), "warnings": warnings}

    def create(self, topic_id, title, section):
        with self.lock:
            intents = self.intents()
            if any(i["id"] == topic_id for i in intents):
                raise ScenarioError(["Тема с таким идентификатором уже есть."], 409)
            rel = f"scenarios/{topic_id}.json"
            numbers = [i.get("number", "") for i in intents if i.get("section") == section]
            topic = {"id": topic_id, "section": section, "title": title, "number": "",
                     "priority": "normal", "url": None, "answer": title,
                     "paraphrases": [title], "flow": rel}
            flow = {"id": topic_id, "number": "", "title": title, "entry": "start", "nodes": {
                "start": {"type": "stop", "text": "Текст ответа. Замените его своим."}}}
            errors, _ = validate(topic_id, topic, flow, self.sections(), self.flows(intents))
            if errors or (self.root / rel).exists():
                raise ScenarioError(errors or ["Файл темы уже существует."], 422)
            self.remember(topic_id, "create", None, None)
            self.put_state(intents, topic_id, topic, flow)
            return {"version": digest(topic, flow)}

    def delete(self, topic_id):
        with self.lock:
            current = self.get(topic_id)
            self.remember(topic_id, "delete", current["topic"], current["flow"])
            intents = [i for i in self.intents() if i["id"] != topic_id]
            dump(self.root / "intents.yaml", intents)
            (self.root / current["topic"]["flow"]).unlink(missing_ok=True)

    def history(self):
        entries = []
        if self.history_dir.exists():
            for folder in sorted(self.history_dir.iterdir(), reverse=True):
                state = folder / "state.json"
                if state.exists():
                    data = json.loads(state.read_text(encoding="utf-8"))
                    if data["topic"] is not None:
                        entries.append({"stamp": folder.name, "id": data["id"], "action": data["action"],
                                        "time": data["time"], "title": data["topic"]["title"]})
        return entries

    def restore(self, stamp):
        folder = self.history_dir / stamp
        if not re.fullmatch(r"[0-9TZ]+__[a-z0-9_]+__[a-z]+", stamp) or not (folder / "state.json").exists():
            raise ScenarioError(["Такой копии нет."], 404)
        data = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        if data["topic"] is None:
            raise ScenarioError(["Эту запись нельзя восстановить."], 400)
        with self.lock:
            topic_id = data["id"]
            intents = self.intents()
            current = next((i for i in intents if i["id"] == topic_id), None)
            if current is not None:
                self.remember(topic_id, "restore", current, self.read(current["flow"]))
            else:
                self.remember(topic_id, "restore", None, None)
            self.put_state(intents, topic_id, data["topic"], data["flow"])
            return topic_id
