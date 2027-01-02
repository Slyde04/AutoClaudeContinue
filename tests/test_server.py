from __future__ import annotations

import http.client
import json
import tempfile
import threading
import time
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from autoclaude_continue import __version__, server
from autoclaude_continue.config import Config, ConfigStore
from autoclaude_continue.server import ApiHandler


class StubHub:
    def __init__(self) -> None:
        self.config = Config()
        self.logs: list[str] = []
        self.fail_subscribe = False
        self.unsubscribed = 0

    def snapshot(self) -> dict:
        return {
            "version": __version__,
            "config": asdict(self.config),
            "state": {"state": "idle"},
            "activity": [],
            "chats": [],
            "chat_app": "",
            "chat_app_label": "",
        }

    def log(self, message: str, level: str = "info") -> None:
        self.logs.append(message)

    def config_changed(self, config=None) -> None:
        if config is not None:
            self.config = config

    def subscribe(self):
        if self.fail_subscribe:
            raise RuntimeError("Too many event-stream clients")
        import queue as _queue

        client: _queue.Queue = _queue.Queue()
        client.put_nowait({"type": "hello", "snapshot": self.snapshot()})
        client.put_nowait(None)
        return client

    def unsubscribe(self, client) -> None:
        self.unsubscribed += 1


class StubAutomator:
    def __init__(self) -> None:
        self.commands: list[str] = []
        self.actions: list[tuple[str, dict]] = []

    def submit(self, command: str, **kwargs) -> None:
        self.commands.append(command)
        self.actions.append((command, kwargs))


class StubBackend:
    def __init__(self) -> None:
        self.hub = StubHub()
        self.automator = StubAutomator()
        self.stopped = False

    def update_config(self, changes: dict) -> Config:
        current = asdict(self.hub.config)
        current.update({key: value for key, value in changes.items() if key in current})
        self.hub.config = Config(**current).validated()
        return self.hub.config

    def set_automation_paused(self, paused: bool) -> Config:
        config = self.update_config({"automation_paused": bool(paused)})
        self.hub.log(
            "Automation paused (kill switch)."
            if config.automation_paused
            else "Automation resumed."
        )
        return config

    def check_status(self) -> None:
        self.automator.submit("check_status")

    def task_action(self, action: str, task_id: str | None = None) -> str:
        mapping = {
            "pause": "pause_task",
            "takeover": "takeover",
            "cancel": "cancel_task",
            "mark_complete": "mark_complete",
            "resume_reviewed": "resume_reviewed",
        }
        command = mapping.get(str(action or "").strip().lower())
        if command is None:
            raise ValueError("Unknown task action")
        clean_id = str(task_id or "").strip() or None
        self.automator.submit(command, **({"task_id": clean_id} if clean_id else {}))
        return command

    def verify_chat(self) -> None:
        self.automator.submit("verify_chat")

    def confirm_identity(self) -> None:
        self.automator.submit("confirm_identity")

    def check_for_update(self) -> dict:
        return {
            "status": "available",
            "current_version": __version__,
            "latest_version": "9.9.9",
            "available": True,
            "downloaded": False,
            "error": "",
        }

    def download_update(self) -> dict:
        self.download_calls = getattr(self, "download_calls", 0) + 1
        return {
            "status": "ready",
            "current_version": __version__,
            "latest_version": "9.9.9",
            "available": True,
            "downloaded": True,
            "error": "",
        }

    def send_now(self, message: str | None = None) -> Config:
        if self.hub.config.automation_paused:
            raise ValueError("Automation is paused. Resume automation before sending.")
        if message:
            self.hub.config = self.update_config({"message": message})
        self.automator.submit("check_now")
        return self.hub.config

    def stop(self) -> None:
        self.stopped = True


class ServerTests(unittest.TestCase):
    def start(self, token: str = "") -> None:
        from http.server import ThreadingHTTPServer

        backend = StubBackend()
        handler = type(
            "TestApiHandler",
            (ApiHandler,),
            {"backend": backend, "token": token, "ui_dir": None},
        )
        self.backend = backend
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        if getattr(self, "server", None) is not None:
            self.server.shutdown()
            self.server.server_close()

    def request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        token: str | None = None,
        headers: dict | None = None,
        return_headers: bool = False,
    ):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        request_headers = dict(headers or {})
        payload = None
        if token is not None:
            request_headers["X-ACC-Token"] = token
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        connection.request(method, path, body=payload, headers=request_headers)
        response = connection.getresponse()
        raw = response.read().decode("utf-8")
        response_headers = {key.lower(): value for key, value in response.getheaders()}
        connection.close()
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = raw
        if return_headers:
            return response.status, parsed, response_headers
        return response.status, parsed

    def test_health_and_bootstrap_are_available_without_a_token_in_preview_mode(self):
        self.start()
        status, payload = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["version"], __version__)

        status, snapshot = self.request("GET", "/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertEqual(snapshot["config"]["poll_seconds"], 900)
        self.assertEqual(snapshot["state"]["state"], "idle")

    def test_a_token_is_required_when_configured(self):
        self.start(token="secret")
        status, payload = self.request("GET", "/api/bootstrap")
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "unauthorized")

        status, _ = self.request("GET", "/api/bootstrap", token="wrong")
        self.assertEqual(status, 401)

        status, snapshot = self.request("GET", "/api/bootstrap", token="secret")
        self.assertEqual(status, 200)
        self.assertIn("config", snapshot)

        # Query-string tokens are rejected: header-only auth in Stage A.
        status, _ = self.request("GET", "/api/health?token=secret")
        self.assertEqual(status, 401)
        status, _ = self.request(
            "POST", "/api/check-status", {}, token=None, headers={"X-ACC-Token": "secret"}
        )
        self.assertEqual(status, 200)

    def test_config_updates_are_saved_and_returned(self):
        self.start()
        status, payload = self.request(
            "POST",
            "/api/config",
            {
                "theme": "light",
                "poll_seconds": 1800,
                "claude_dev_mode": False,
                "font_family": "opendyslexic",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["config"]["theme"], "light")
        self.assertEqual(payload["config"]["poll_seconds"], 1800)
        self.assertEqual(payload["config"]["font_family"], "opendyslexic")
        self.assertFalse(payload["config"]["claude_dev_mode"])
        self.assertEqual(self.backend.hub.config.theme, "light")
        self.assertEqual(self.backend.hub.config.font_family, "opendyslexic")

    def test_detection_and_send_commands_reach_the_backend(self):
        self.start()
        status, payload = self.request("POST", "/api/detection", {"enabled": False})
        self.assertEqual(status, 200)
        self.assertFalse(payload["config"]["detection_enabled"])
        self.assertIn("Detection paused.", self.backend.hub.logs)

        status, _ = self.request("POST", "/api/chats/refresh", {})
        self.assertEqual(status, 200)
        self.assertEqual(self.backend.automator.commands, ["refresh_chats"])

        status, payload = self.request(
            "POST",
            "/api/send",
            {"message": "still there?"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["config"]["message"], "still there?")
        self.assertIn("check_now", self.backend.automator.commands)

    def test_shutdown_asks_the_backend_to_stop(self):
        self.start()
        status, payload = self.request("POST", "/api/shutdown", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        deadline = time.monotonic() + 2
        while not self.backend.stopped and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(self.backend.stopped)

    def test_open_url_rejects_non_http_targets(self):
        self.start()
        status, payload = self.request(
            "POST",
            "/api/open-url",
            {"url": "file:///C:/Windows/System32/calc.exe"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "invalid url")

    def test_automation_kill_switch_blocks_send_until_resumed(self):
        self.start()
        status, payload = self.request("POST", "/api/automation", {"paused": True})
        self.assertEqual(status, 200)
        self.assertTrue(payload["config"]["automation_paused"])
        self.assertIn("Automation paused (kill switch).", self.backend.hub.logs)
        status, _ = self.request("POST", "/api/automation", {"paused": "yes"})
        self.assertEqual(status, 400)

        status, payload = self.request("POST", "/api/send", {"message": "hello"})
        self.assertEqual(status, 400)
        self.assertIn("paused", payload["error"].lower())
        self.assertNotIn("check_now", self.backend.automator.commands)

        status, payload = self.request("POST", "/api/automation", {"paused": False})
        self.assertEqual(status, 200)
        self.assertFalse(payload["config"]["automation_paused"])
        self.assertIn("Automation resumed.", self.backend.hub.logs)
        status, _ = self.request("POST", "/api/send", {"message": "hello"})
        self.assertEqual(status, 200)

    def test_stage_a_actions_reach_the_automator_as_separate_commands(self):
        self.start()
        status, _ = self.request("POST", "/api/check-status", {})
        self.assertEqual(status, 200)
        status, _ = self.request("POST", "/api/chats/verify", {})
        self.assertEqual(status, 200)
        status, _ = self.request("POST", "/api/identity/confirm", {})
        self.assertEqual(status, 200)
        status, payload = self.request(
            "POST", "/api/tasks/action", {"action": "takeover", "task_id": "abc"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["command"], "takeover")
        actions = dict(self.backend.automator.actions)
        self.assertIn("check_status", actions)
        self.assertNotIn("check_now", actions)
        self.assertIn("verify_chat", actions)
        self.assertIn("confirm_identity", actions)
        self.assertEqual(actions["takeover"], {"task_id": "abc"})
        for action, command in (
            ("pause", "pause_task"),
            ("cancel", "cancel_task"),
            ("mark_complete", "mark_complete"),
            ("resume_reviewed", "resume_reviewed"),
        ):
            status, _ = self.request("POST", "/api/tasks/action", {"action": action})
            self.assertEqual(status, 200)
            self.assertIn(command, self.backend.automator.commands)
        status, _ = self.request("POST", "/api/tasks/action", {"action": "launch"})
        self.assertEqual(status, 400)

    def test_update_routes_check_and_download_without_sending(self):
        self.start()
        status, payload = self.request("POST", "/api/update/check", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["update"]["latest_version"], "9.9.9")
        self.assertTrue(payload["update"]["available"])

        status, payload = self.request("POST", "/api/update/download", {})
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["update"]["downloaded"])
        self.assertEqual(self.backend.download_calls, 1)
        self.assertEqual(self.backend.automator.commands, [])

        self.backend.download_update = lambda: {
            "status": "available",
            "latest_version": "9.9.9",
            "available": True,
            "downloaded": False,
            "error": "The update download failed verification.",
        }
        status, payload = self.request("POST", "/api/update/download", {})
        self.assertEqual(status, 200)
        self.assertFalse(payload["ok"])
        self.assertIn("verification", payload["update"]["error"])
        self.assertEqual(self.backend.automator.commands, [])

    def test_update_routes_require_the_api_token(self):
        self.start(token="secret")
        status, _ = self.request("POST", "/api/update/check", {})
        self.assertEqual(status, 401)
        status, _ = self.request("POST", "/api/update/download", {})
        self.assertEqual(status, 401)
        status, _ = self.request(
            "POST", "/api/update/check", {}, headers={"X-ACC-Token": "secret"}
        )
        self.assertEqual(status, 200)

    def test_strict_origin_and_host_policy(self):
        self.start(token="secret")
        headers = {"Origin": "https://evil.example"}
        status, _ = self.request(
            "GET", "/api/health", token="secret", headers=headers
        )
        self.assertEqual(status, 403)
        status, _ = self.request(
            "POST", "/api/check-status", {}, token="secret", headers=headers
        )
        self.assertEqual(status, 403)
        status, _ = self.request("OPTIONS", "/api/health", headers=headers)
        self.assertEqual(status, 403)
        status, _ = self.request(
            "GET", "/api/health", token="secret", headers={"Host": "evil.example"}
        )
        self.assertEqual(status, 403)

        tauri = {"Origin": "http://tauri.localhost"}
        status, snapshot, response_headers = self.request(
            "GET",
            "/api/bootstrap",
            token="secret",
            headers=tauri,
            return_headers=True,
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            response_headers.get("access-control-allow-origin"),
            "http://tauri.localhost",
        )
        self.assertNotEqual(
            response_headers.get("access-control-allow-origin"), "*"
        )
        self.assertNotIn(
            "access-control-allow-private-network", response_headers
        )
        self.assertEqual(
            response_headers.get("vary"), "Origin"
        )

        preview = {"Origin": f"http://127.0.0.1:{self.port}"}
        status, _, response_headers = self.request(
            "OPTIONS",
            "/api/config",
            headers=preview,
            return_headers=True,
        )
        self.assertEqual(status, 204)
        self.assertEqual(
            response_headers.get("access-control-allow-origin"),
            f"http://127.0.0.1:{self.port}",
        )
        self.assertIn("X-ACC-Token", response_headers.get("access-control-allow-headers", ""))
        self.assertNotIn("access-control-allow-private-network", response_headers)

    def test_event_stream_unavailable_returns_503_and_cleans_up(self):
        self.start()
        self.backend.hub.fail_subscribe = True
        status, payload = self.request("GET", "/api/events")
        self.assertEqual(status, 503)
        self.assertIn("unavailable", payload["error"])

        self.backend.hub.fail_subscribe = False
        status, _ = self.request("GET", "/api/events")
        self.assertEqual(status, 200)
        self.assertEqual(self.backend.hub.unsubscribed, 1)


class EventHubTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.store = ConfigStore(root / "config.json")
        self.hub = server.EventHub(self.store)

    def test_subscribe_is_bounded_and_closed_with_a_sentinel(self):
        clients = [self.hub.subscribe() for _ in range(server.MAX_SSE_CLIENTS)]
        self.assertEqual(clients[0].get_nowait()["type"], "hello")
        with self.assertRaises(RuntimeError):
            self.hub.subscribe()
        self.hub.close()
        self.assertIsNone(clients[0].get_nowait())
        with self.assertRaises(RuntimeError):
            self.hub.subscribe()

    def test_replaceable_state_events_are_coalesced_and_queue_stays_bounded(self):
        client = self.hub.subscribe()
        client.get_nowait()  # hello snapshot
        for index in range(server.SSE_QUEUE_SIZE + 25):
            self.hub.publish(
                {"type": "state", "state": "idle", "title": f"state {index}"}
            )
        self.assertEqual(client.qsize(), 1)
        event = client.get_nowait()
        self.assertEqual(event["title"], f"state {server.SSE_QUEUE_SIZE + 24}")

        for index in range(server.SSE_QUEUE_SIZE + 50):
            self.hub.publish({"type": "log", "message": f"log {index}"})
        self.assertLessEqual(client.qsize(), server.SSE_QUEUE_SIZE)

    def test_snapshot_has_stage_a_fields(self):
        snapshot = self.hub.snapshot()
        self.assertIn("run_state", snapshot)
        self.assertIn("attachment_metadata", snapshot)
        self.assertIn("provider_capabilities", snapshot)
        self.assertIn("update", snapshot)
        self.assertFalse(snapshot["update"]["available"])

    def test_auto_update_check_publishes_update_state(self):
        import hashlib
        import queue as _queue
        from autoclaude_continue.server import Backend
        from autoclaude_continue.updater import UpdateChecker

        root = Path(self.temp.name)
        store = ConfigStore(root / "config.json")
        store.update(detection_enabled=False, automation_paused=True)
        content = b"installer-bytes"
        payload = {
            "tag_name": "v9.9.9",
            "name": "AutoClaudeContinue 9.9.9",
            "draft": False,
            "prerelease": False,
            "html_url": "https://github.com/Slyde04/AutoClaudeContinue/releases/tag/v9.9.9",
            "body": "Test release",
            "assets": [
                {
                    "name": "AutoClaudeContinue_9.9.9_x64-setup.exe",
                    "browser_download_url": (
                        "https://github.com/Slyde04/AutoClaudeContinue/releases/download/"
                        "v9.9.9/AutoClaudeContinue_9.9.9_x64-setup.exe"
                    ),
                    "size": len(content),
                    "digest": "sha256:" + hashlib.sha256(content).hexdigest(),
                }
            ],
        }
        checker = UpdateChecker(
            current_version=__version__,
            data_dir=root,
            fetch_json=lambda _url: payload,
        )
        backend = Backend(
            store,
            updater=checker,
            auto_update_check=True,
            update_initial_delay=0.01,
            update_interval=60.0,
        )
        self.addCleanup(backend.stop)
        client = backend.hub.subscribe()
        backend.start()
        deadline = time.monotonic() + 3.0
        found = None
        while time.monotonic() < deadline:
            try:
                event = client.get(timeout=0.2)
            except _queue.Empty:
                continue
            if event and event.get("type") == "update":
                candidate = event.get("update", {})
                if candidate.get("status") == "available":
                    found = candidate
                    break
        self.assertIsNotNone(found, "auto update check never published a state")
        assert found is not None
        self.assertTrue(found["available"])
        self.assertEqual(found["latest_version"], "9.9.9")
        self.assertEqual(found["asset_digest"], "sha256:" + hashlib.sha256(content).hexdigest())
        self.assertTrue(backend.hub.snapshot()["update"]["available"])
        self.assertIsNone(backend.automator._pending_limit)
        backend.stop()


def _attachment_tempdir():
    # Attachment fixtures must live on a real path (no junctioned parent);
    # some CI temp directories resolve through a junction and are rejected.
    return tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent.parent)


class AttachmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = _attachment_tempdir()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.backend = server.Backend(ConfigStore(root / "config.json"))
        self.image = root / "one.png"
        from PIL import Image

        Image.new("RGB", (8, 8), "red").save(self.image)

    def test_adding_and_removing_images_updates_the_config(self):
        result = self.backend.add_attachments([str(self.image)])
        self.assertEqual(result["added"], 1)
        self.assertEqual(self.backend.store.get().attachments, (str(self.image),))

        result = self.backend.remove_attachment(str(self.image))
        self.assertEqual(result["attachments"], [])
        self.assertEqual(self.backend.store.get().attachments, ())

    def test_pasting_uses_the_saved_clipboard_image(self):
        with mock.patch.object(
            server, "save_clipboard_images", return_value=[str(self.image)]
        ):
            result = self.backend.paste_attachments()
        self.assertEqual(result["added"], 1)
        self.assertEqual(self.backend.store.get().attachments, (str(self.image),))

    def test_mixed_attachments_are_stored_with_metadata_and_capabilities(self):
        root = Path(self.temp.name)
        document = root / "notes.pdf"
        document.write_bytes(b"%PDF-1.4 minimal")
        result = self.backend.add_attachments([str(self.image), str(document)])
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["skipped"], 0)
        kinds = {item["name"]: item["kind"] for item in result["metadata"]}
        self.assertEqual(kinds, {"one.png": "image", "notes.pdf": "document"})
        supported = {item["name"]: item["supported"] for item in result["metadata"]}
        self.assertTrue(supported["one.png"])
        self.assertFalse(supported["notes.pdf"])
        self.assertIn("provider", result)
        self.assertFalse(result["provider"]["documents"])
        # Metadata never includes the full local path.
        self.assertNotIn(str(root), json.dumps(result["metadata"]))

    def test_unsafe_or_traversal_attachments_are_rejected(self):
        root = Path(self.temp.name)
        outside = root.parent / "outside-secret.txt"
        outside.write_text("secret", encoding="utf-8")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        traversal = str(root / "folder" / ".." / ".." / "outside-secret.txt")
        result = self.backend.add_attachments([traversal])
        self.assertEqual(result["added"], 0)
        self.assertGreaterEqual(result["skipped"], 1)

    def _serve(self):
        from http.server import ThreadingHTTPServer

        handler = type(
            "ThumbApiHandler",
            (ApiHandler,),
            {"backend": self.backend, "token": "", "ui_dir": None},
        )
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return port

    def _get(self, port: int, path: str):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", path)
        response = connection.getresponse()
        data = response.read()
        headers = {key.lower(): value for key, value in response.getheaders()}
        connection.close()
        return response.status, headers, data

    def test_thumbnail_only_serves_configured_safe_images(self):
        from urllib.parse import quote

        root = Path(self.temp.name)
        other = root / "other.png"
        from PIL import Image

        Image.new("RGB", (8, 8), "blue").save(other)
        document = root / "notes.pdf"
        document.write_bytes(b"%PDF-1.4 minimal")
        self.backend.add_attachments([str(self.image), str(document)])
        port = self._serve()
        encoded = quote(str(self.image), safe="")

        status, headers, data = self._get(
            port, f"/api/attachment-thumb?path={encoded}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers["content-type"], "image/png")
        self.assertIn("private", headers.get("cache-control", ""))
        self.assertTrue(data.startswith(b"\x89PNG"))

        status, _, _ = self._get(
            port, f"/api/attachment-thumb?path={quote(str(other), safe='')}"
        )
        self.assertEqual(status, 404)
        status, _, _ = self._get(
            port, f"/api/attachment-thumb?path={quote(str(document), safe='')}"
        )
        self.assertEqual(status, 404)
        status, _, _ = self._get(port, "/api/attachment-thumb")
        self.assertEqual(status, 404)

        with mock.patch.object(server, "MAX_IMAGE_THUMB_BYTES", 10):
            status, _, _ = self._get(
                port, f"/api/attachment-thumb?path={encoded}"
            )
            self.assertEqual(status, 404)


class QueueApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.backend = server.Backend(ConfigStore(self.root / "config.json"))

    def _serve(self):
        from http.server import ThreadingHTTPServer

        handler = type(
            "QueueApiHandler",
            (ApiHandler,),
            {"backend": self.backend, "token": "", "ui_dir": None},
        )
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return port

    def _request(self, port, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read().decode("utf-8")
        connection.close()
        return response.status, json.loads(raw)

    def test_snapshot_and_events_omit_prompt_body_and_attachment_paths(self):
        port = self._serve()
        client = self.backend.hub.subscribe()
        client.get_nowait()  # hello
        secret_prompt = "private prompt body that must never be broadcast"
        secret_path = str(self.root / "contract-secret.pdf")
        status, payload = self._request(
            port,
            "POST",
            "/api/queue/action",
            {
                "action": "add",
                "name": "Job A",
                "provider": "claude",
                "chat_name": "Chat A",
                "prompt": secret_prompt,
                "attachments": [secret_path],
                "enabled": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        job_id = payload["job_id"]
        self.assertTrue(job_id)
        dumped = json.dumps(payload)
        self.assertNotIn(secret_prompt, dumped)
        self.assertNotIn(secret_path, dumped)
        self.assertNotIn("prompt", payload["queue"]["jobs"][0])
        self.assertIn("prompt_hash", payload["queue"]["jobs"][0])
        snapshot_dump = json.dumps(self.backend.hub.snapshot())
        self.assertNotIn(secret_prompt, snapshot_dump)
        self.assertNotIn(secret_path, snapshot_dump)

        # The queue event carries the same prompt-free snapshot.
        event = None
        while not client.empty():
            candidate = client.get_nowait()
            if isinstance(candidate, dict) and candidate.get("type") == "queue":
                event = candidate
        self.assertIsNotNone(event)
        self.assertNotIn(secret_prompt, json.dumps(event))
        self.assertNotIn(secret_path, json.dumps(event))

        # Full job fields are available only through the explicit edit fetch.
        status, edit = self._request(
            port, "GET", f"/api/queue/job?job_id={job_id}"
        )
        self.assertEqual(status, 200)
        self.assertEqual(edit["job"]["prompt"], secret_prompt)
        self.assertEqual(edit["job"]["attachments"], [secret_path])
        meta = edit["job"]["attachment_metadata"]
        self.assertEqual(len(meta), 1)
        self.assertFalse(meta[0]["exists"])
        self.assertEqual(meta[0]["kind"], "document")
        self.assertEqual(meta[0]["name"], "contract-secret.pdf")
        status, missing = self._request(port, "GET", "/api/queue/job?job_id=nope")
        self.assertEqual(status, 400)
        self.assertIn("Unknown job", missing["error"])

    def test_queue_actions_and_validation(self):
        port = self._serve()
        status, added = self._request(
            port,
            "POST",
            "/api/queue/action",
            {
                "action": "add",
                "name": "A",
                "provider": "claude",
                "prompt": "prompt A",
                "enabled": True,
            },
        )
        self.assertEqual(status, 200)
        job_a = added["job_id"]
        status, added_b = self._request(
            port,
            "POST",
            "/api/queue/action",
            {
                "action": "add",
                "name": "B",
                "provider": "chatgpt",
                "prompt": "prompt B",
            },
        )
        self.assertEqual(status, 200)
        job_b = added_b["job_id"]
        self.assertEqual(added_b["queue"]["jobs"][1]["status"], "draft")

        status, dup = self._request(
            port, "POST", "/api/queue/action", {"action": "duplicate", "job_id": job_b}
        )
        self.assertEqual(status, 200)
        duplicate_id = dup["job_id"]
        self.assertNotEqual(duplicate_id, job_b)
        self.assertEqual(dup["queue"]["count"], 3)

        status, moved = self._request(
            port,
            "POST",
            "/api/queue/action",
            {"action": "reorder", "job_id": duplicate_id, "direction": "up"},
        )
        self.assertEqual(status, 200)
        ids = [job["id"] for job in moved["queue"]["jobs"]]
        self.assertEqual(ids[1], duplicate_id)

        # Drag-and-drop reorders by final slot index; top slot runs first.
        status, dragged = self._request(
            port,
            "POST",
            "/api/queue/action",
            {"action": "reorder", "job_id": duplicate_id, "index": 0},
        )
        self.assertEqual(status, 200)
        ids = [job["id"] for job in dragged["queue"]["jobs"]]
        self.assertEqual(ids[0], duplicate_id)
        self.assertEqual(
            [job["priority_index"] for job in dragged["queue"]["jobs"]], [0, 1, 2]
        )
        status, ignored = self._request(
            port,
            "POST",
            "/api/queue/action",
            {"action": "reorder", "job_id": duplicate_id, "index": 99},
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            [job["id"] for job in ignored["queue"]["jobs"]], ids
        )
        status, restored = self._request(
            port,
            "POST",
            "/api/queue/action",
            {"action": "reorder", "job_id": duplicate_id, "index": 1},
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            [job["id"] for job in restored["queue"]["jobs"]][1], duplicate_id
        )

        status, paused = self._request(
            port, "POST", "/api/queue/action", {"action": "pause", "job_id": job_a}
        )
        self.assertEqual(status, 200)
        status, resumed = self._request(
            port, "POST", "/api/queue/action", {"action": "resume", "job_id": job_a}
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            next(j for j in resumed["queue"]["jobs"] if j["id"] == job_a)["status"],
            "queued",
        )
        status, cancelled = self._request(
            port, "POST", "/api/queue/action", {"action": "cancel", "job_id": job_a}
        )
        self.assertEqual(status, 200)
        self.assertEqual(cancelled["queue"]["jobs"][0]["status"], "cancelled")
        status, again = self._request(
            port, "POST", "/api/queue/action", {"action": "resume", "job_id": job_a}
        )
        self.assertEqual(status, 400)
        self.assertIn("cannot be resumed", again["error"].lower())

        status, completed = self._request(
            port, "POST", "/api/queue/action", {"action": "complete", "job_id": job_b}
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            next(j for j in completed["queue"]["jobs"] if j["id"] == job_b)["status"],
            "completed",
        )
        status, deleted = self._request(
            port,
            "POST",
            "/api/queue/action",
            {"action": "delete", "job_id": duplicate_id},
        )
        self.assertEqual(status, 200)
        self.assertEqual(deleted["queue"]["count"], 2)

        status, bad = self._request(
            port,
            "POST",
            "/api/queue/action",
            {"action": "add", "name": "Bad", "provider": "claude", "prompt": ""},
        )
        self.assertEqual(status, 400)
        self.assertIn("Prompt is required", bad["error"])
        status, bad = self._request(
            port, "POST", "/api/queue/action", {"action": "launch"}
        )
        self.assertEqual(status, 400)

    def test_queue_send_now_respects_kill_switch_and_dry_run_is_preview_only(self):
        port = self._serve()
        status, added = self._request(
            port,
            "POST",
            "/api/queue/action",
            {
                "action": "add",
                "name": "A",
                "provider": "claude",
                "prompt": "secret prompt",
                "enabled": True,
            },
        )
        job_id = added["job_id"]
        while not self.backend.automator.commands.empty():
            self.backend.automator.commands.get_nowait()
        status, plan = self._request(port, "POST", "/api/queue/dry-run", {})
        self.assertEqual(status, 200)
        self.assertEqual(plan["plan"]["action"], "send")
        self.assertEqual(plan["plan"]["job_id"], job_id)
        self.assertNotIn("secret prompt", json.dumps(plan))
        self.assertTrue(self.backend.automator.commands.empty())

        status, _ = self._request(port, "POST", "/api/automation", {"paused": True})
        self.assertEqual(status, 200)
        status, blocked = self._request(
            port, "POST", "/api/queue/action", {"action": "send_now", "job_id": job_id}
        )
        self.assertEqual(status, 400)
        self.assertIn("paused", blocked["error"].lower())
        self.assertFalse(
            next(
                job
                for job in self.backend.queue_snapshot()["jobs"]
                if job["id"] == job_id
            )["manual_send_requested"]
        )

        status, _ = self._request(port, "POST", "/api/automation", {"paused": False})
        self.assertEqual(status, 200)
        status, _ = self._request(port, "POST", "/api/config", {"dry_run": True})
        self.assertEqual(status, 200)
        status, blocked = self._request(
            port, "POST", "/api/queue/action", {"action": "send_now", "job_id": job_id}
        )
        self.assertEqual(status, 400)
        self.assertIn("dry run", blocked["error"].lower())
        self.assertFalse(
            next(
                job
                for job in self.backend.queue_snapshot()["jobs"]
                if job["id"] == job_id
            )["manual_send_requested"]
        )
        while not self.backend.automator.commands.empty():
            self.backend.automator.commands.get_nowait()
        before_message = self.backend.store.get().message
        status, blocked = self._request(
            port, "POST", "/api/send", {"message": "must not be queued"}
        )
        self.assertEqual(status, 400)
        self.assertIn("dry run", blocked["error"].lower())
        self.assertEqual(self.backend.store.get().message, before_message)
        self.assertTrue(self.backend.automator.commands.empty())

    def test_queue_routes_require_api_token(self):
        port = self._serve()
        # Re-create the handler with a token via a fresh server.
        from http.server import ThreadingHTTPServer

        handler = type(
            "TokenQueueApiHandler",
            (ApiHandler,),
            {"backend": self.backend, "token": "secret", "ui_dir": None},
        )
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        status, _ = self._request(port, "GET", "/api/queue")
        self.assertEqual(status, 401)
        status, _ = self._request(port, "POST", "/api/queue/action", {"action": "x"})
        self.assertEqual(status, 401)
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", "/api/queue", headers={"X-ACC-Token": "secret"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        response.read()
        connection.close()


class PermissionApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.backend = server.Backend(ConfigStore(self.root / "config.json"))
        self.window = {
            "app": "claude",
            "title": "Project A — Claude",
            "window_handle": 100,
            "process_id": 4242,
            "process_name": "claude.exe",
            "verified": True,
        }

    def _serve(self, token: str = ""):
        from http.server import ThreadingHTTPServer

        handler = type(
            "PermissionApiHandler",
            (ApiHandler,),
            {"backend": self.backend, "token": token, "ui_dir": None},
        )
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        return port

    def _request(self, port, method, path, body=None, token=""):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {}
        payload = None
        if token:
            headers["X-ACC-Token"] = token
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read().decode("utf-8")
        connection.close()
        return response.status, json.loads(raw)

    def _confirm(self, port, project: str = "Project A", token: str = ""):
        with mock.patch.object(
            server.permission_uia,
            "verify_target_window",
            return_value=dict(self.window),
        ):
            return self._request(
                port,
                "POST",
                "/api/permission/action",
                {
                    "action": "confirm_target",
                    "app": "claude",
                    "window_handle": 100,
                    "project": project,
                },
                token=token,
            )

    def _enable(self, port, enabled: bool):
        with mock.patch.object(
            server.permission_uia, "target_still_valid", return_value=True
        ):
            return self._request(
                port,
                "POST",
                "/api/permission/action",
                {"action": "enable", "enabled": enabled},
            )

    def test_permission_snapshot_starts_off_and_never_persists_runtime_state(self):
        port = self._serve()
        status, payload = self._request(port, "GET", "/api/permission")
        self.assertEqual(status, 200)
        snapshot = payload["permission"]
        self.assertEqual(snapshot["state"], "off")
        self.assertFalse(snapshot["enabled"])
        self.assertTrue(snapshot["preview_only"])
        self.assertFalse(snapshot["target_confirmed"])
        self.assertEqual(snapshot["profiles"], [])
        self.assertEqual(snapshot["history"], [])
        self.assertEqual(
            self.backend.hub.snapshot()["permission"]["state"], "off"
        )

        status, confirmed = self._confirm(port)
        self.assertEqual(status, 200)
        perm = confirmed["permission"]
        self.assertTrue(perm["target_confirmed"])
        self.assertFalse(perm["enabled"])
        self.assertEqual(perm["state"], "off")
        self.assertEqual(perm["watched_app"], "claude")
        self.assertEqual(perm["watched_project"], "Project A")

        status, missing = self._request(
            port,
            "POST",
            "/api/permission/action",
            {"action": "confirm_target", "app": "claude", "window_handle": 100},
        )
        self.assertEqual(status, 400)

        status, enabled = self._enable(port, True)
        self.assertEqual(status, 200)
        self.assertEqual(enabled["permission"]["state"], "watching")
        self.assertTrue(enabled["permission"]["enabled"])
        self.assertTrue(enabled["permission"]["watching"])

        from autoclaude_continue.permission_assistant import (
            PermissionDialog,
            dialog_fingerprint,
        )

        dialog = PermissionDialog(
            app="claude",
            process_id=4242,
            process_name="claude.exe",
            window_handle=200,
            parent_window_handle=100,
            title="Claude",
            prompt_text="Read project files in the repository",
            buttons=["Allow once", "Deny"],
            control_ids=["AllowButton", "DenyButton"],
            project="Project A",
        )
        fingerprint = dialog_fingerprint(dialog)
        status, added = self._request(
            port,
            "POST",
            "/api/permission/action",
            {
                "action": "add_rule",
                "app": "claude",
                "project": "Project A",
                "operation_label": dialog.prompt_text,
                "button_label": "Allow once",
                "dialog_fingerprint": fingerprint,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(added["rule"]["id"])
        self.assertEqual(len(added["permission"]["profiles"]), 1)

        click_calls = []
        result = self.backend.permission.handle_dialog(
            dialog,
            recheck=lambda: dialog,
            click=lambda d, label: click_calls.append(label) or True,
        )
        self.assertEqual(result["outcome"], "would_approve")
        self.assertEqual(click_calls, [])
        history = self.backend.permission.snapshot()["history"]
        self.assertEqual(len(history), 1)
        self.assertNotIn(dialog.prompt_text, json.dumps(history))

        # Persisted store contains allowlist/history only, never runtime state.
        stored = json.loads(
            (self.root / "permission_assistant.json").read_text(encoding="utf-8")
        )
        self.assertNotIn("enabled", stored)
        self.assertNotIn("target", stored)
        self.assertNotIn("watching", json.dumps(stored))

        status, paused = self._request(
            port,
            "POST",
            "/api/permission/action",
            {"action": "emergency_pause"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(paused["permission"]["state"], "paused")
        self.assertTrue(paused["permission"]["emergency_paused"])
        self.assertFalse(paused["permission"]["enabled"])

        status, _ = self._enable(port, True)
        self.assertEqual(status, 200)
        self.assertEqual(self.backend.permission.state(), "watching")

        # Global kill switch stops approvals and forces the assistant OFF;
        # resuming automation must not silently turn it back on.
        status, _ = self._request(
            port, "POST", "/api/automation", {"paused": True}
        )
        self.assertEqual(status, 200)
        snapshot = self.backend.permission.snapshot()
        self.assertEqual(snapshot["state"], "paused")
        self.assertEqual(snapshot["paused_by"], "global_kill_switch")
        self.assertFalse(snapshot["enabled"])
        result = self.backend.permission.handle_dialog(
            dialog,
            recheck=lambda: dialog,
            click=lambda d, label: click_calls.append(label) or True,
        )
        self.assertEqual(result["outcome"], "paused")
        self.assertEqual(result["reason"], "global_kill_switch")
        status, _ = self._request(
            port, "POST", "/api/automation", {"paused": False}
        )
        self.assertEqual(status, 200)
        snapshot = self.backend.permission.snapshot()
        self.assertEqual(snapshot["state"], "off")
        self.assertFalse(snapshot["enabled"])
        self.assertEqual(click_calls, [])

    def test_permission_enable_requires_verified_target_and_rules_are_revocable(self):
        port = self._serve()
        status, refused = self._request(
            port,
            "POST",
            "/api/permission/action",
            {"action": "enable", "enabled": True},
        )
        self.assertEqual(status, 400)
        self.assertIn("Confirm the verified target", refused["error"])
        self.assertEqual(self.backend.permission.state(), "off")

        with mock.patch.object(
            server.permission_uia,
            "list_target_windows",
            return_value=[dict(self.window)],
        ):
            status, listed = self._request(
                port,
                "POST",
                "/api/permission/action",
                {"action": "targets"},
            )
        self.assertEqual(status, 200)
        self.assertEqual(len(listed["targets"]), 1)

        with mock.patch.object(
            server.permission_uia,
            "verify_target_window",
            side_effect=ValueError("The selected window belongs to chrome.exe."),
        ):
            status, bad = self._request(
                port,
                "POST",
                "/api/permission/action",
                {
                    "action": "confirm_target",
                    "app": "claude",
                    "window_handle": 100,
                    "project": "Project A",
                },
            )
        self.assertEqual(status, 400)
        self.assertIn("chrome.exe", bad["error"])

        status, _ = self._confirm(port)
        self.assertEqual(status, 200)
        with mock.patch.object(
            server.permission_uia, "target_still_valid", return_value=False
        ):
            status, stale = self._request(
                port,
                "POST",
                "/api/permission/action",
                {"action": "enable", "enabled": True},
            )
        self.assertEqual(status, 400)
        self.assertIn("Confirm the verified target", stale["error"])
        self.assertEqual(self.backend.permission.state(), "off")

        status, _ = self._enable(port, True)
        self.assertEqual(status, 200)
        status, added = self._request(
            port,
            "POST",
            "/api/permission/action",
            {
                "action": "add_rule",
                "app": "claude",
                "project": "Project A",
                "operation_label": "Read project files",
                "button_label": "Allow once",
                "dialog_fingerprint": "a" * 64,
            },
        )
        self.assertEqual(status, 200)
        rule_id = added["rule"]["id"]
        status, revoked = self._request(
            port,
            "POST",
            "/api/permission/action",
            {"action": "revoke_rule", "rule_id": rule_id},
        )
        self.assertEqual(status, 200)
        self.assertEqual(revoked["permission"]["profiles"], [])
        status, bad = self._request(
            port,
            "POST",
            "/api/permission/action",
            {"action": "revoke_rule", "rule_id": rule_id},
        )
        self.assertEqual(status, 400)
        status, bad = self._request(
            port,
            "POST",
            "/api/permission/action",
            {
                "action": "add_rule",
                "app": "browser",
                "project": "Project A",
                "operation_label": "Read project files",
                "button_label": "Allow once",
                "dialog_fingerprint": "a" * 64,
            },
        )
        self.assertEqual(status, 400)
        status, bad = self._request(
            port, "POST", "/api/permission/action", {"action": "launch"}
        )
        self.assertEqual(status, 400)

    def test_permission_routes_require_token_and_emit_events(self):
        port = self._serve(token="secret")
        status, _ = self._request(port, "GET", "/api/permission")
        self.assertEqual(status, 401)
        status, _ = self._request(
            port,
            "POST",
            "/api/permission/action",
            {"action": "targets"},
            token="wrong",
        )
        self.assertEqual(status, 401)
        status, payload = self._request(
            port, "GET", "/api/permission", token="secret"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["permission"]["state"], "off")

        client = self.backend.hub.subscribe()
        client.get_nowait()  # hello
        status, _ = self._confirm(port, token="secret")
        self.assertEqual(status, 200)
        events = []
        while not client.empty():
            candidate = client.get_nowait()
            if isinstance(candidate, dict):
                events.append(candidate)
        permission_events = [
            event for event in events if event.get("type") == "permission_assistant"
        ]
        self.assertTrue(permission_events)
        self.assertTrue(
            permission_events[-1]["permission"]["target_confirmed"]
        )
        self.assertFalse(permission_events[-1]["permission"]["enabled"])

    def test_permission_watch_loop_only_scans_when_watching_and_verified(self):
        from autoclaude_continue.permission_assistant import PermissionDialog

        port = self._serve()
        dialog = PermissionDialog(
            app="claude",
            process_id=4242,
            process_name="claude.exe",
            window_handle=200,
            parent_window_handle=100,
            title="Claude",
            prompt_text="Read project files in the repository",
            buttons=["Allow once", "Deny"],
            control_ids=["AllowButton", "DenyButton"],
            project="Project A",
        )

        # Off by default: the watcher must not scan unrelated windows.
        with mock.patch.object(
            server.permission_uia,
            "scan_dialogs",
            side_effect=AssertionError("must not scan while off"),
        ):
            self.backend._permission_poll_once()

        # Confirmed target but still disabled: still no scanning.
        status, _ = self._confirm(port)
        self.assertEqual(status, 200)
        with mock.patch.object(
            server.permission_uia,
            "scan_dialogs",
            side_effect=AssertionError("must not scan while disabled"),
        ):
            self.backend._permission_poll_once()

        # Watching with a lost target stops itself without scanning.
        status, _ = self._enable(port, True)
        self.assertEqual(status, 200)
        with mock.patch.object(
            server.permission_uia, "target_still_valid", return_value=False
        ), mock.patch.object(
            server.permission_uia,
            "scan_dialogs",
            side_effect=AssertionError("must not scan a lost target"),
        ):
            self.backend._permission_poll_once()
        lost = self.backend.permission.snapshot()
        self.assertEqual(lost["state"], "off")
        self.assertFalse(lost["enabled"])
        self.assertEqual(lost["last_decision"]["reason"], "target_window_lost")

        # Re-confirm, disable preview-only, allowlist the exact dialog, enable.
        self.backend.update_config({"permission_assistant_preview_only": False})
        status, _ = self._confirm(port)
        self.assertEqual(status, 200)
        status, _ = self._enable(port, True)
        self.assertEqual(status, 200)
        fingerprint = dialog.fingerprint
        status, added = self._request(
            port,
            "POST",
            "/api/permission/action",
            {
                "action": "add_rule",
                "app": "claude",
                "project": "Project A",
                "operation_label": dialog.prompt_text,
                "button_label": "Allow once",
                "dialog_fingerprint": fingerprint,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(added["rule"]["id"])

        clicks = []
        payload = {
            "app": dialog.app,
            "process_id": dialog.process_id,
            "process_name": dialog.process_name,
            "window_handle": dialog.window_handle,
            "parent_window_handle": dialog.parent_window_handle,
            "title": dialog.title,
            "prompt_text": dialog.prompt_text,
            "buttons": list(dialog.buttons),
            "control_ids": list(dialog.control_ids),
            "project": dialog.project,
        }
        with mock.patch.object(
            server.permission_uia, "target_still_valid", return_value=True
        ), mock.patch.object(
            server.permission_uia, "scan_dialogs", return_value=[payload]
        ), mock.patch.object(
            server.permission_uia, "recheck_dialog", return_value=payload
        ), mock.patch.object(
            server.permission_uia,
            "click_dialog_button",
            side_effect=lambda d, label: clicks.append(label) or True,
        ):
            self.backend._permission_poll_once()
            self.backend._permission_poll_once()
            self.assertEqual(clicks, ["Allow once"])
            # Once the dialog closes and reappears it is evaluated again.
            with mock.patch.object(
                server.permission_uia, "scan_dialogs", return_value=[]
            ):
                self.backend._permission_poll_once()
            self.backend._permission_poll_once()
        self.assertEqual(clicks, ["Allow once", "Allow once"])
        history = self.backend.permission.snapshot()["history"]
        self.assertEqual(
            [entry["outcome"] for entry in history],
            ["stopped", "approved", "approved"],
        )
        self.assertNotIn(dialog.prompt_text, json.dumps(history))


if __name__ == "__main__":
    unittest.main()
