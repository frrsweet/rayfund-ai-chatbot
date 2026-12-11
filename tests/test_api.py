import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from fastapi.testclient import TestClient
except ImportError:
    raise unittest.SkipTest("Для API-тестов нужен httpx: pip install -r requirements-dev.txt")

from app import main
from app.config import Settings
from app.main import create_app

KEY = {"X-Admin-Key": "secret"}
SID = "api-session-01"


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.make()

    def make(self, **overrides):
        settings = Settings(db_path=Path(self.tmp.name) / "test.sqlite3", admin_key="secret", **overrides)
        self.client = TestClient(create_app(settings))

    def chat(self, **fields):
        return self.client.post("/api/chat", json={"session_id": SID, **fields})

    def test_health_and_pages(self):
        health = self.client.get("/api/health").json()
        self.assertTrue(health["ok"])
        self.assertEqual(health["scenarios"], 11)
        for path in ["/", "/demo", "/admin", "/static/widget.js", "/static/chat.js", "/static/style.css"]:
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/docs").status_code, 404)

    def test_resume_menu_and_free_text(self):
        view = self.chat(action="resume").json()
        self.assertEqual(view["status"], "menu")
        view = self.chat(text="как стать волонтёром").json()
        self.assertEqual(view["intent"], "become_volunteer")
        self.assertEqual(view["step"], "location")

    def test_bad_requests_return_error_json(self):
        post = self.client.post
        self.assertEqual(post("/api/chat", content="{", headers={"Content-Type": "application/json"}).status_code, 400)
        self.assertEqual(post("/api/chat", content="x", headers={"Content-Type": "text/plain"}).status_code, 415)
        self.assertEqual(post("/api/chat", json={"session_id": "short", "action": "resume"}).status_code, 400)
        big = post("/api/chat", content=b"{" + b" " * 70000 + b"}", headers={"Content-Type": "application/json"})
        self.assertEqual(big.status_code, 413)
        self.assertIn("error", big.json())

    def test_rate_limit(self):
        self.make(rate_limit=3)
        codes = [self.chat(action="resume").status_code for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 429])

    def test_proxy_header_is_ignored_unless_trusted(self):
        self.make(rate_limit=2)
        codes = [self.client.post("/api/chat", json={"session_id": SID, "action": "resume"},
                                  headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(3)]
        self.assertEqual(codes, [200, 200, 429])
        self.make(rate_limit=2, trust_proxy=True)
        codes = [self.client.post("/api/chat", json={"session_id": SID, "action": "resume"},
                                  headers={"X-Forwarded-For": f"10.0.0.{i}"}).status_code for i in range(3)]
        self.assertEqual(codes, [200, 200, 200])

    def test_global_rate_limit(self):
        self.make(global_rate_limit=3, rate_limit=1000)
        codes = [self.chat(action="resume").status_code for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 503])

    def test_captcha_required_after_threshold_then_verified(self):
        self.make(captcha_threshold=2, captcha_window=120, captcha_cooldown=600,
                   recaptcha_secret_key="test-secret", recaptcha_site_key="test-site-key")
        self.assertEqual(self.chat(action="resume").status_code, 200)
        self.assertEqual(self.chat(action="resume").status_code, 200)
        blocked = self.chat(action="resume")
        self.assertEqual(blocked.status_code, 429)
        self.assertTrue(blocked.json()["captcha_required"])
        self.assertEqual(blocked.json()["site_key"], "test-site-key")

        with patch.object(main, "verify_recaptcha", return_value=False):
            still_blocked = self.chat(action="resume", captcha_token="wrong")
            self.assertEqual(still_blocked.status_code, 429)

        with patch.object(main, "verify_recaptcha", return_value=True) as mocked:
            ok = self.chat(action="resume", captcha_token="right")
            self.assertEqual(ok.status_code, 200)
            mocked.assert_called_once()

        # После успешной проверки счётчик сброшен — капча не требуется снова сразу.
        self.assertEqual(self.chat(action="resume").status_code, 200)

    def test_config_exposes_site_key_only_when_configured(self):
        self.assertEqual(self.client.get("/api/config").json(), {"captcha_site_key": ""})
        self.make(recaptcha_secret_key="s", recaptcha_site_key="public-key")
        self.assertEqual(self.client.get("/api/config").json(), {"captcha_site_key": "public-key"})

    def test_admin_requires_key(self):
        for path in ["/api/admin/messages", "/api/admin/applications"]:
            self.assertEqual(self.client.get(path).status_code, 401)
            self.assertEqual(self.client.get(path, headers={"X-Admin-Key": "dev"}).status_code, 401)
            self.assertEqual(self.client.get(path, headers=KEY).status_code, 200)

    def test_full_application_flow_journal_and_privacy(self):
        self.chat(text="как стать волонтёром")
        self.chat(text="Москва, Сокол")
        self.chat(text="18")
        self.chat(text="Выгул собак")
        self.chat(name={"surname": "Петрова", "first_name": "Анна"})
        view = self.chat(text="anna@example.org").json()
        saved = self.chat(choice="Да", revision=view["revision"]).json()
        self.assertEqual(saved["status"], "saved")
        self.assertEqual(saved["request_id"], "1")

        applications = self.client.get("/api/admin/applications", headers=KEY).json()
        self.assertEqual(len(applications), 1)
        self.assertEqual(applications[0]["fields"]["applicant"]["Эл.почта"], "anna@example.org")
        self.assertEqual(applications[0]["fields"]["request"]["Возраст"], 18)

        messages = self.client.get("/api/admin/messages", headers=KEY).json()
        joined = "\n".join(m["text"] for m in messages)
        self.assertIn("как стать волонтёром", joined)
        for private in ["anna@example.org", "Петрова", "Москва", "Выгул"]:
            self.assertNotIn(private, joined)
        self.assertIn("[ответ в форме]", joined)
        self.assertIn("[имя]", joined)
        self.assertEqual(messages[0]["status"], "saved")
        self.assertNotIn("[resume]", joined)

    def test_resume_is_not_logged(self):
        self.chat(action="resume")
        self.assertEqual(self.client.get("/api/admin/messages", headers=KEY).json(), [])

    def test_embed_origins_sets_frame_ancestors(self):
        self.assertNotIn("content-security-policy", self.client.get("/").headers)
        self.make(embed_origins=("https://rayfund.ru",))
        csp = self.client.get("/").headers["content-security-policy"]
        self.assertEqual(csp, "frame-ancestors 'self' https://rayfund.ru")


if __name__ == "__main__":
    unittest.main()
