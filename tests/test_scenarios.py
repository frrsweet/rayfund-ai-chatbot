import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.config import ROOT
from app.service import Service
from app.store import Requests
from app.engine import Catalog, Dialogue, Engine


class ScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = Catalog(ROOT)

    def setUp(self):
        self.saved = []
        def save(draft_id, topic, fields):
            self.saved.append((topic, copy.deepcopy(fields)))
            return str(len(self.saved))
        self.engine = Engine(self.catalog, save)

    def test_all_routes(self):
        visited, saved_topics = set(), set()
        expected = {
            "shelter_support": {"Название приюта", "Город", "Первое общение?", "Запрос"},
            "program_sterilization": {"Где находится животное", "Вид животного", "Пол животного", "Возраст", "Запрос"},
            "program_treatment": {"Где находится животное", "Вид животного", "Пол животного", "Возраст", "Проблема", "Запрос"},
            "donate_supplies": {"Что хотят передать", "Расположение", "Причина отказа от пункта сбора"},
            "become_volunteer": {"Расположение", "Возраст", "Какая помощь приюту"},
        }
        def walk(s, seen=()):
            tag = (s.topic, s.step)
            self.assertNotIn(tag, seen)
            visited.add(tag)
            node = self.engine.current(s)
            kind = node["type"]
            if kind in {"submit", "stop", "info", "link"}:
                self.assertFalse(s.data)
                return
            if kind == "choice":
                answers = [{"choice": o["label"]} for o in node["options"]]
            elif kind == "name":
                answers = [{"name": {"surname": "Де Витт", "first_name": "Анна Мария"}}]
            elif kind == "integer":
                answers = [{"text": "17"}, {"text": "18"}, {"text": "19"}]
            elif kind == "url":
                answers = [{"text": "https://example.org/work"}, {"action": "skip"}]
            else:
                answers = [{"text": "a@example.org" if kind == "email" else "Тест"}]
            for answer in answers:
                fork = copy.deepcopy(s)
                count = len(self.saved)
                view = self.engine.respond(fork, answer)
                self.assertFalse(view["error"], tag)
                if view["status"] == "saved":
                    self.assertTrue(s.step.endswith("consent"))
                    self.assertEqual(answer, {"choice": "Да"})
                    self.assertEqual(len(self.saved), count + 1)
                    topic, fields = self.saved[-1]
                    saved_topics.add(topic)
                    self.assertEqual(set(fields), {"request", "applicant"})
                    applicant = {"Фамилия": "Де Витт", "Имя": "Анна Мария", "Эл.почта": "a@example.org"}
                    if topic in {"program_sterilization", "program_treatment"}:
                        applicant["Город"] = "Тест"
                    self.assertEqual(fields["applicant"], applicant)
                    data = fields["request"]
                    if topic in {"program_sterilization", "program_treatment"}:
                        self.assertIn(data["Где находится животное"],
                                      {"на улице", "в приюте", "у меня дома", "у меня на участке"})
                    if topic == "skills":
                        self.assertIn("Тип помощи", data)
                        skill = data["Тип помощи"]
                        keys = {
                            "Помощь на мероприятиях": set(),
                            "Есть машина, могу помочь с перевозкой": {"Расположение", "Что готов перевозить", "Какая машина"},
                            "Рукоделие": {"Чем готов помочь"},
                            "Интеллектуальное волонтёрство": {"Чем готов помочь"},
                        }[skill] | {"Тип помощи"}
                        if "Примеры работ/портфолио" in data:
                            self.assertEqual(skill, "Интеллектуальное волонтёрство")
                            self.assertEqual(data["Примеры работ/портфолио"], "https://example.org/work")
                            keys.add("Примеры работ/портфолио")
                        self.assertEqual(set(data), keys)
                    else:
                        self.assertEqual(set(data), expected[topic])
                else:
                    self.assertEqual(len(self.saved), count)
                walk(fork, (*seen, tag))
        for topic in self.catalog.intents:
            s = Dialogue()
            self.engine.start(s, topic)
            walk(s)
        self.assertEqual(visited, {(k,n) for k,f in self.catalog.flows.items() for n in f["nodes"]})
        self.assertEqual(saved_topics, set(expected) | {"skills"})

    def test_first_contact_checkbox(self):
        for label, value in [("Да", False), ("Нет, первое обращение", True)]:
            s = Dialogue()
            self.engine.start(s, "shelter_support")
            for a in [self.engine.render(s)["options"][0]["title"], "Приют", "Город", label]:
                self.engine.respond(s, {"text": a})
            self.assertIs(s.data["request"]["Первое общение?"], value)

    def test_age_retry_and_stop_navigation(self):
        s = Dialogue()
        self.engine.start(s, "become_volunteer")
        self.engine.respond(s, {"text": "Москва"})
        for bad in ["минус один", "-1", "17.5"]:
            self.assertTrue(self.engine.respond(s, {"text": bad})["error"])
            self.assertEqual(s.step, "age")
        self.assertEqual(self.engine.respond(s, {"text": "17"})["status"], "stop")
        self.assertFalse(s.data)
        self.assertEqual(self.engine.respond(s, {"text": "18"})["status"], "stop")
        self.assertEqual(self.engine.respond(s, {"action": "topics"})["status"], "menu")
        self.assertEqual(s.section, "2")
        self.engine.respond(s, {"action": "home"})
        self.assertFalse(s.section)
        self.assertFalse(self.saved)

    def test_portfolio_email_name_and_consent(self):
        s = Dialogue()
        self.engine.start(s, "help_options")
        self.engine.respond(s, {"choice":"Интеллектуальное волонтёрство"})
        self.assertEqual(s.topic, "skills")
        self.engine.respond(s, {"text":"Дизайн"})
        self.assertTrue(self.engine.respond(s, {"text": "пример"})["error"])
        self.engine.respond(s, {"action":"skip"})
        self.assertTrue(self.engine.respond(s, {"text":"Анна"})["error"])
        self.engine.respond(s, {"name":{"surname":"Петрова", "first_name":"Анна"}})
        self.assertTrue(self.engine.respond(s, {"text":"не почта"})["error"])
        self.assertEqual(s.step, "expert_email")
        self.assertEqual(s.data["request"]["Чем готов помочь"], "Дизайн")
        self.engine.respond(s, {"text":"anna@example.org"})
        self.assertEqual(self.engine.respond(s, {"choice":"Нет"})["status"], "stop")
        self.assertFalse(s.data)
        self.assertFalse(self.saved)

    def test_session_isolation_resume_and_duplicate_consent(self):
        with tempfile.TemporaryDirectory() as tmp:
            requests = Requests(Path(tmp) / "test.sqlite3")
            service = Service(Engine(self.catalog, requests.save))
            def call(**fields):
                return service.chat({"session_id":"session-01", **fields})
            call(intent_id="become_volunteer")
            call(text="Москва")
            self.assertEqual(call(action="resume")["step"], "age")
            self.assertEqual(service.chat({"session_id":"session-02", "action":"resume"})["status"], "menu")
            for value in ["18", "Выгул", "Петрова Анна", "anna@example.org"]:
                view = call(text=value)
            self.assertEqual(list(requests.entries()), [])
            consent = {"choice":"Да", "revision":view["revision"]}
            self.assertEqual(call(**consent)["status"], "saved")
            self.assertTrue(call(**consent)["error"])
            call(choice="Да")
            one, = requests.entries()
            self.assertEqual(one["fields"]["request"]["Возраст"], 18)
            self.assertEqual(one["id"], 1)

    def test_storage_retry(self):
        def fail_once(draft_id, scenario, fields):
            raise sqlite3.OperationalError("test")
        service = Service(Engine(self.catalog, fail_once))
        sid = "retry-session"
        for cmd in [{"intent_id":"skills"}, {"choice":"Помощь на мероприятиях"},
                    {"text":"Петрова Анна"}, {"text":"anna@example.org"}]:
            view = service.chat({"session_id":sid, **cmd})
        cmd = {"session_id":sid, "revision":view["revision"], "choice":"Да"}
        with self.assertRaises(sqlite3.OperationalError):
            service.chat(cmd)
        service.engine.submit = self.engine.submit
        self.assertEqual(service.chat(cmd)["status"], "saved")
        self.assertEqual(len(self.saved), 1)

    def test_back_undoes_one_step(self):
        s = Dialogue()
        self.engine.start(s, "become_volunteer")
        self.assertEqual(s.step, "location")
        self.engine.respond(s, {"text": "Москва"})
        self.assertEqual(s.step, "age")
        self.assertFalse(self.engine.respond(s, {"action": "back"})["error"])
        self.assertEqual(s.step, "location")
        self.assertFalse(s.data)
        # Повторный ответ проходит как обычно — история не испортилась.
        self.engine.respond(s, {"text": "Москва"})
        self.assertEqual(s.step, "age")

    def test_back_restores_cleared_data_on_stop(self):
        s = Dialogue()
        self.engine.start(s, "become_volunteer")
        self.engine.respond(s, {"text": "Москва"})
        self.assertEqual(self.engine.respond(s, {"text": "17"})["status"], "stop")
        self.assertFalse(s.data)
        self.engine.respond(s, {"action": "back"})
        self.assertEqual(s.step, "age")
        self.assertEqual(s.data["request"]["Расположение"], "Москва")

    def test_back_undoes_topics_and_home_navigation(self):
        s = Dialogue()
        self.engine.start(s, "become_volunteer")
        self.engine.respond(s, {"action": "topics"})
        self.assertEqual(s.section, "2")
        self.assertFalse(s.topic)
        self.engine.respond(s, {"action": "home"})
        self.assertFalse(s.section)
        self.engine.respond(s, {"action": "back"})
        self.assertEqual(s.section, "2")
        self.engine.respond(s, {"action": "back"})
        self.assertEqual(s.topic, "become_volunteer")
        self.assertEqual(s.step, "location")

    def test_back_at_start_returns_error(self):
        s = Dialogue()
        view = self.engine.respond(s, {"action": "back"})
        self.assertTrue(view["error"])

    def test_back_button_shown_only_when_history_exists(self):
        s = Dialogue()
        view = self.engine.render(s)
        self.assertNotIn("back", [a.get("action") for a in view["actions"]])
        self.engine.start(s, "become_volunteer")
        self.engine.respond(s, {"text": "Москва"})
        view = self.engine.render(s)
        self.assertIn("back", [a.get("action") for a in view["actions"]])

    def test_menu_and_free_text(self):
        for phrase, key in [("как стать волонтёром", "become_volunteer"),
                            ("нашёл собаку на улице что делать", "found_animal_what_to_do")]:
            self.assertEqual(self.engine.respond(Dialogue(), {"text": phrase})["intent"], key)
        self.assertEqual(self.engine.respond(Dialogue(), {"text": "абракадабра"})["status"], "fallback")
        s = Dialogue()
        self.assertEqual(len(self.engine.respond(s, {"action":"section:1"})["options"]), 6)
        self.assertEqual(len(self.engine.respond(s, {"action":"section:2"})["options"]), 5)


if __name__ == "__main__":
    unittest.main()
