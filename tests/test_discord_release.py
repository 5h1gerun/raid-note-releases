import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("notify", ROOT / ".github/scripts/notify_discord_release.py")
notify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(notify)

REPO = "5h1gerun/raid-note-releases"
WEBHOOK = "https://discord.com/api/webhooks/123456/TEST_TOKEN"


def event(action="published"):
    return {"action": action, "release": {
        "name": "RAID NOTE 1.1.1", "tag_name": "v1.1.1", "draft": False,
        "html_url": f"https://github.com/{REPO}/releases/tag/v1.1.1",
        "body": "日本語の更新内容\n\n- 表示を改善しました。", "prerelease": False,
        "author": {"avatar_url": "https://avatars.githubusercontent.com/u/1"},
        "published_at": "2026-12-14T06:00:00Z", "updated_at": "2026-12-14T07:00:00Z",
        "assets": [{"name": name, "browser_download_url": f"https://github.com/{REPO}/releases/download/v1.1.1/{name}"}
                   for name in ("RAID-NOTE-1.1.1-Setup.exe", "RAID-NOTE-1.1.1-Portable.zip", "SHA256SUMS.txt", "extra.txt")],
    }}


class FakeResponse:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *args): pass


class NotificationTests(unittest.TestCase):
    def test_publication(self):
        self.assertTrue(notify.should_notify(event()))
        embed = notify.build_payload(event(), REPO)["embeds"][0]
        self.assertEqual(embed["title"], "🚀 公開: RAID NOTE 1.1.1")
        self.assertEqual(embed["color"], 3066993)
        self.assertEqual(embed["thumbnail"]["url"], event()["release"]["author"]["avatar_url"])
        self.assertEqual(embed["footer"]["text"], "action: published")
        self.assertEqual(len(embed["fields"][2]["value"].splitlines()), 3)
        self.assertNotIn("extra.txt", embed["fields"][2]["value"])

    def test_draft_is_never_sent(self):
        data = event(); data["release"]["draft"] = True
        self.assertFalse(notify.should_notify(data))

    def test_edited_name_and_body(self):
        for key in ("name", "body"):
            data = event("edited"); data["changes"] = {key: {"from": ""}}
            self.assertTrue(notify.should_notify(data))
            embed = notify.build_payload(data, REPO)["embeds"][0]
            self.assertTrue(embed["title"].startswith("✏️ 更新"))
            self.assertEqual(embed["color"], 15844367)

    def test_asset_only_edits_do_not_notify(self):
        data = event("edited"); data["changes"] = {"assets": {}}
        self.assertFalse(notify.should_notify(data))

    def test_early_edits_do_not_notify(self):
        data = event("edited"); data["changes"] = {"body": {"from": "before"}}
        data["release"]["updated_at"] = "2026-12-14T06:01:29Z"
        self.assertFalse(notify.should_notify(data))
        data["release"]["updated_at"] = "2026-12-14T06:01:30Z"
        self.assertTrue(notify.should_notify(data))

    def test_prerelease_and_no_duplicate_event_types(self):
        data = event(); data["release"]["prerelease"] = True
        self.assertTrue(notify.should_notify(data))
        self.assertTrue(notify.build_payload(data, REPO)["embeds"][0]["title"].startswith("🧪"))
        self.assertFalse(notify.should_notify(event("prereleased")))
        self.assertFalse(notify.should_notify(event("released")))

    def test_missing_optional_fields(self):
        data = event(); release = data["release"]
        for key in ("name", "body", "author", "assets", "published_at", "created_at"):
            release.pop(key, None)
        embed = notify.build_payload(data, REPO)["embeds"][0]
        self.assertIn("v1.1.1", embed["title"])
        self.assertNotIn("thumbnail", embed)
        self.assertEqual(len(embed["fields"]), 2)

    def test_japanese_limits_and_mentions(self):
        data = event(); data["release"]["name"] = "あ" * 1000
        data["release"]["body"] = "@everyone " + "日本語" * 5000
        payload = notify.build_payload(data, REPO)
        self.assertLessEqual(len(payload["embeds"][0]["title"]), 256)
        self.assertLessEqual(len(payload["embeds"][0]["description"]), 1000)
        self.assertEqual(payload["allowed_mentions"], {"parse": []})
        self.assertNotIn("components", payload)

    def test_markdown_headings_use_standard_body_size(self):
        data = event()
        data["release"]["body"] = "# RAID NOTE 1.1.1\n\n## 表示改善\n- アイコンを併記\n### 修正内容\n本文"
        description = notify.build_payload(data, REPO)["embeds"][0]["description"]
        self.assertEqual(description, "表示改善\n• アイコンを併記\n修正内容\n本文")
        self.assertFalse(description.startswith("#"))

    def test_long_changelog_keeps_complete_bullets_and_links_to_more(self):
        data = event()
        data["release"]["body"] = "# RAID NOTE 1.1.1\n\n## 画像付き一覧\n\n" + "\n".join(f"- 改善{i}の説明です。" for i in range(9))
        description = notify.build_payload(data, REPO)["embeds"][0]["description"]
        self.assertEqual(description.count("• "), 6)
        self.assertIn("• 改善5の説明です。\n\n[続きはリリースページへ]", description)
        self.assertNotIn("改善6", description)
        self.assertNotIn("RAID NOTE 1.1.1", description)

    def test_hashes_in_normal_text_are_preserved(self):
        data = event(); data["release"]["body"] = "Issue #123 を修正。C#も利用します。"
        self.assertEqual(notify.build_payload(data, REPO)["embeds"][0]["description"], data["release"]["body"])

    def test_asset_field_limit(self):
        data = event()
        for asset in data["release"]["assets"]:
            asset["browser_download_url"] += "x" * 800
        payload = notify.build_payload(data, REPO)
        self.assertLessEqual(len(payload["embeds"][0]["fields"][-1]["value"]), 1024)

    def test_payload_text_is_data(self):
        data = event(); data["release"]["body"] = "$(echo dangerous) ${{ secrets.DISCORD_WEBHOOK }} @everyone"
        self.assertEqual(notify.build_payload(data, REPO)["embeds"][0]["description"], data["release"]["body"])

    def test_delivery_uses_utf8_wait_and_one_post(self):
        calls = []
        def opener(request, timeout):
            calls.append(request)
            self.assertEqual(timeout, 25)
            self.assertEqual(request.method, "POST")
            self.assertIn("wait=true", request.full_url)
            self.assertIn("日本語", request.data.decode("utf-8"))
            return FakeResponse()
        notify.send_payload(WEBHOOK, notify.build_payload(event(), REPO), opener=opener)
        self.assertEqual(len(calls), 1)

    def test_rate_limit_retries(self):
        calls, waits = [], []
        def opener(request, timeout):
            calls.append(request)
            if len(calls) == 1:
                raise HTTPError(WEBHOOK, 429, "rate limit", {}, io.BytesIO(b'{"retry_after": 2}'))
            return FakeResponse()
        notify.send_payload(WEBHOOK, {}, opener=opener, sleeper=waits.append)
        self.assertEqual(len(calls), 2)
        self.assertEqual(waits, [2])

    def test_http_error_fails_without_exposing_secret(self):
        def opener(request, timeout):
            raise HTTPError(WEBHOOK, 400, "bad", {}, io.BytesIO(b""))
        with self.assertRaises(RuntimeError) as error:
            notify.send_payload(WEBHOOK, {}, opener=opener)
        self.assertIn("HTTP 400", str(error.exception))
        self.assertNotIn("TEST_TOKEN", str(error.exception))

    def test_uncertain_delivery_not_retried(self):
        calls = []
        def opener(request, timeout):
            calls.append(request)
            raise URLError(WEBHOOK)
        with self.assertRaises(RuntimeError):
            notify.send_payload(WEBHOOK, {}, opener=opener)
        self.assertEqual(len(calls), 1)

    def test_invalid_webhook_is_not_contacted(self):
        for url in ("http://discord.com/api/webhooks/1/x", "https://example.org/api/webhooks/1/x", "https://discord.com.evil.example/api/webhooks/1/x"):
            with self.assertRaises(RuntimeError):
                notify.webhook_endpoint(url)

    def test_manual_dry_run_never_posts(self):
        with tempfile.TemporaryDirectory() as temp:
            source, summary = Path(temp)/"event.json", Path(temp)/"summary.md"
            source.write_text("{}", encoding="utf-8")
            env = {"GITHUB_EVENT_PATH": str(source), "GITHUB_REPOSITORY": REPO, "GITHUB_EVENT_NAME": "workflow_dispatch",
                   "RELEASE_TAG": "v1.1.1", "DRY_RUN": "true", "DISCORD_WEBHOOK": WEBHOOK, "GITHUB_STEP_SUMMARY": str(summary)}
            with patch.dict(os.environ, env), patch.object(notify, "load_manual_release", return_value=event()["release"]), patch.object(notify, "send_payload") as send:
                notify.main(); send.assert_not_called()
            self.assertIn("送信なし", summary.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
