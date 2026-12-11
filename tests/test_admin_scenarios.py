import copy
import shutil
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import ROOT, Settings
from app.main import create_app
from app.scenarios import Scenarios

KEY = {"X-Admin-Key": "secret"}
SID = "admin-test-session"


class ScenarioAdminTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(ROOT / "scenarios", self.root / "scenarios")
        shutil.copy(ROOT / "intents.yaml", self.root / "intents.yaml")
        settings = Settings(root=self.root, db_path=self.root / "data" / "t.sqlite3", admin_key="secret")
        self.root_static = self.root / "static"
        shutil.copytree(ROOT / "static", self.root_static)
        self.client = TestClient(create_app(settings))

    def get(self, topic="donate"):
        return self.client.get(f"/api/admin/scenarios/{topic}", headers=KEY).json()

    def put(self, data, topic="donate"):
        body = {"topic": data["topic"], "flow": data["flow"], "version": data["version"]}
        return self.client.put(f"/api/admin/scenarios/{topic}", headers=KEY, json=body)

    def chat(self, **fields):
        return self.client.post("/api/chat", json={"session_id": SID, **fields}).json()

    def test_requires_key(self):
        self.assertEqual(self.client.get("/api/admin/scenarios").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/scenarios", headers=KEY).status_code, 200)

    def test_all_shipped_scenarios_are_valid(self):
        store = Scenarios(self.root, self.root / "h")
        for item in store.listing()["topics"]:
            data = store.get(item["id"])
            errors, _ = store.check(item["id"], data["topic"], data["flow"])
            self.assertEqual(errors, [], item["id"])

    def test_unchanged_save_keeps_files_identical_in_content(self):
        before = (self.root / "scenarios" / "donate.json").read_text(encoding="utf-8")
        data = self.get()
        self.assertEqual(self.put(data).status_code, 200)
        import json
        self.assertEqual(json.loads(before), json.loads((self.root / "scenarios" / "donate.json").read_text(encoding="utf-8")))

    def test_edit_applies_without_restart(self):
        data = self.get()
        data["flow"]["nodes"]["kind"]["text"] = "Новый вопрос про пожертвование?"
        self.assertEqual(self.put(data).status_code, 200)
        view = self.chat(intent_id="donate")
        self.assertEqual(view["reply"], "Новый вопрос про пожертвование?")

    def test_broken_link_is_rejected_and_nothing_changes(self):
        data = self.get()
        before = (self.root / "scenarios" / "donate.json").read_text(encoding="utf-8")
        data["flow"]["nodes"]["kind"]["options"][0]["next"] = "nowhere"
        response = self.put(data)
        self.assertEqual(response.status_code, 422)
        self.assertIn("nowhere", response.json()["errors"][0])
        self.assertEqual(before, (self.root / "scenarios" / "donate.json").read_text(encoding="utf-8"))

    def test_dead_end_is_rejected(self):
        data = self.get()
        nodes = data["flow"]["nodes"]
        nodes["loop_a"] = {"type": "text", "text": "a", "next": "loop_b"}
        nodes["loop_b"] = {"type": "text", "text": "b", "next": "loop_a"}
        nodes["kind"]["options"][0]["next"] = "loop_a"
        self.assertEqual(self.put(data).status_code, 422)

    def test_stale_version_conflicts(self):
        data = self.get()
        stale = copy.deepcopy(data)
        data["flow"]["nodes"]["kind"]["text"] = "Первая правка"
        self.assertEqual(self.put(data).status_code, 200)
        stale["flow"]["nodes"]["kind"]["text"] = "Вторая правка"
        self.assertEqual(self.put(stale).status_code, 409)

    def test_active_dialogue_is_reset_after_edit(self):
        self.chat(intent_id="donate")
        data = self.get()
        data["flow"]["nodes"]["kind"]["text"] = "Другой текст"
        self.put(data)
        view = self.chat(action="resume")
        self.assertIsNone(view["intent"])
        self.assertIn("Сценарий обновили", view["error"])
        self.assertIsNone(self.chat(action="resume")["error"])

    def test_create_delete_and_restore(self):
        created = self.client.post("/api/admin/scenarios", headers=KEY,
                                   json={"id": "new_topic", "title": "Новая тема", "section": "1"})
        self.assertEqual(created.status_code, 200)
        self.assertEqual(self.get("new_topic")["flow"]["entry"], "start")
        self.assertEqual(self.client.delete("/api/admin/scenarios/donate", headers=KEY).status_code, 200)
        self.assertEqual(self.client.get("/api/admin/scenarios/donate", headers=KEY).status_code, 404)
        history = self.client.get("/api/admin/scenario-history", headers=KEY).json()
        stamp = next(h["stamp"] for h in history if h["action"] == "delete")
        self.assertEqual(self.client.post(f"/api/admin/scenario-history/{stamp}/restore", headers=KEY).status_code, 200)
        self.assertEqual(self.get("donate")["topic"]["id"], "donate")

    def test_writes_blocked_with_default_key_from_outside(self):
        settings = Settings(root=self.root, db_path=self.root / "data" / "d.sqlite3", trust_proxy=True)
        client = TestClient(create_app(settings))
        response = client.post("/api/admin/scenarios", headers={"X-Admin-Key": "dev"},
                               json={"id": "abc", "title": "t", "section": "1"})
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
