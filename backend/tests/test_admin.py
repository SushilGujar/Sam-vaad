import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.services.admin import ALLOWED_CONFIG_KEYS, hydrate_env_from_store


class AdminModuleTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._db_path = Path(self._tmpdir.name) / "test_admin.db"
        self._saved_env = {}
        keys_to_track = (
            set(ALLOWED_CONFIG_KEYS)
            | {"SAMVAD_DB_PATH", "ADMIN_PASSWORD", "ADMIN_TOKEN", "ADMIN_SESSION_SECRET"}
        )
        for k in keys_to_track:
            self._saved_env[k] = os.environ.get(k)
            os.environ.pop(k, None)
        os.environ["SAMVAD_DB_PATH"] = str(self._db_path)

    def tearDown(self):
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmpdir.cleanup()

    def test_unauthenticated_blocked_and_remote_bootstrap_denied(self):
        client = TestClient(app, base_url="https://sam-vaad.online")
        st = client.get("/api/admin/status")
        self.assertEqual(st.status_code, 200)
        body = st.json()
        self.assertFalse(body["authenticated"])
        self.assertTrue(body["needs_setup"])
        self.assertFalse(body["allow_bootstrap"])

        # Cannot read/write config or test AI without auth
        self.assertEqual(client.get("/api/admin/config").status_code, 401)
        self.assertEqual(client.post("/api/admin/config", json={"values": {"GROK_MODEL": "grok-3"}}).status_code, 401)
        self.assertEqual(client.post("/api/admin/test-ai", json={"provider": "grok"}).status_code, 401)

        # Remote bootstrap is forbidden
        boot = client.post("/api/admin/bootstrap", json={"password": "strongpassword123"})
        self.assertEqual(boot.status_code, 403)

    def test_local_bootstrap_cookie_secrets_masking_and_persistence(self):
        client = TestClient(app, base_url="https://localhost:8000")

        st = client.get("/api/admin/status").json()
        self.assertTrue(st["needs_setup"])
        self.assertTrue(st["allow_bootstrap"])

        # Short password rejected
        bad = client.post("/api/admin/bootstrap", json={"password": "short"})
        self.assertEqual(bad.status_code, 400)

        # Valid bootstrap creates session cookie
        ok = client.post("/api/admin/bootstrap", json={"password": "super-secret-admin"})
        self.assertEqual(ok.status_code, 200)
        self.assertTrue(ok.json()["authenticated"])

        # Second bootstrap rejected
        again = client.post("/api/admin/bootstrap", json={"password": "another-password"})
        self.assertEqual(again.status_code, 400)

        # Save secret + non-secret config
        raw_xai_key = "xai-test-secret-value-9876"
        raw_threads_secret = "threads-secret-abcd"
        upd = client.post(
            "/api/admin/config",
            json={
                "values": {
                    "XAI_API_KEY": raw_xai_key,
                    "THREADS_APP_ID": "1234567890",
                    "THREADS_APP_SECRET": raw_threads_secret,
                    "PUBLIC_BASE_URL": "https://sam-vaad.online/",
                },
                "clear": [],
            },
        )
        self.assertEqual(upd.status_code, 200)
        snap = upd.json()

        # Plaintext secrets must NEVER appear in response JSON
        serialized = upd.text
        self.assertNotIn(raw_xai_key, serialized)
        self.assertNotIn(raw_threads_secret, serialized)

        fields = {f["key"]: f for f in snap["fields"]}
        self.assertTrue(fields["XAI_API_KEY"]["is_set"])
        self.assertEqual(fields["XAI_API_KEY"]["masked"], "••••••••9876")
        self.assertEqual(fields["XAI_API_KEY"]["source"], "admin")
        self.assertEqual(fields["THREADS_APP_ID"]["value"], "1234567890")
        self.assertEqual(fields["PUBLIC_BASE_URL"]["value"], "https://sam-vaad.online")
        self.assertEqual(snap["callbacks"]["threads"], "https://sam-vaad.online/api/oauth/threads/callback")
        self.assertTrue(snap["connectors"]["threads"]["oauth_configured"])

        # Blank secret update must preserve existing secret
        upd2 = client.post("/api/admin/config", json={"values": {"XAI_API_KEY": "", "GROK_MODEL": "grok-3-mini"}})
        self.assertEqual(upd2.status_code, 200)
        self.assertEqual(os.environ.get("XAI_API_KEY"), raw_xai_key)
        self.assertEqual(os.environ.get("GROK_MODEL"), "grok-3-mini")

        # Simulate restart by wiping env and hydrating from SQLite
        for k in ("XAI_API_KEY", "THREADS_APP_ID", "THREADS_APP_SECRET", "PUBLIC_BASE_URL", "GROK_MODEL"):
            os.environ.pop(k, None)
        loaded = hydrate_env_from_store()
        self.assertGreaterEqual(loaded, 5)
        self.assertEqual(os.environ.get("XAI_API_KEY"), raw_xai_key)
        self.assertEqual(os.environ.get("THREADS_APP_ID"), "1234567890")

        # Clearing a key removes it from env and DB
        clr = client.post("/api/admin/config", json={"values": {}, "clear": ["THREADS_APP_ID", "XAI_API_KEY"]})
        self.assertEqual(clr.status_code, 200)
        self.assertIsNone(os.environ.get("THREADS_APP_ID"))
        self.assertIsNone(os.environ.get("XAI_API_KEY"))
        self.assertFalse(clr.json()["connectors"]["threads"]["oauth_configured"])

        # Logout invalidates cookie session
        out = client.post("/api/admin/logout")
        self.assertEqual(out.status_code, 200)
        self.assertEqual(client.get("/api/admin/config").status_code, 401)

        # Login with password works
        login = client.post("/api/admin/login", json={"password": "super-secret-admin"})
        self.assertEqual(login.status_code, 200)
        self.assertEqual(client.get("/api/admin/config").status_code, 200)

    def test_env_password_and_admin_html_route(self):
        os.environ["ADMIN_PASSWORD"] = "railway-prod-secret-99"
        client = TestClient(app, base_url="https://sam-vaad.online")

        st = client.get("/api/admin/status").json()
        self.assertTrue(st["configured"])
        self.assertEqual(st["password_source"], "env")

        # Wrong password fails
        self.assertEqual(client.post("/api/admin/login", json={"password": "wrong"}).status_code, 401)

        # Bearer token auth works
        cfg = client.get("/api/admin/config", headers={"Authorization": "Bearer railway-prod-secret-99"})
        self.assertEqual(cfg.status_code, 200)
        self.assertEqual(cfg.headers.get("cache-control"), "no-store")

        # /admin serves HTML with no-store
        page = client.get("/admin")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Samvad Admin", page.text)
        self.assertEqual(page.headers.get("cache-control"), "no-store")


if __name__ == "__main__":
    unittest.main()
