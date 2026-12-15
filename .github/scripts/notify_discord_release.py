"""Release embeds matching screenshot_poke. Standard library only; never log credentials."""
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, urlunsplit, parse_qsl, urlencode
from urllib.request import Request, urlopen

GITHUB_ICON = "https://github.githubassets.com/favicons/favicon.png"


def clip(text, limit):
    text = str(text or "")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def should_notify(event):
    release = event.get("release") or {}
    if release.get("draft") or not release.get("html_url"):
        return False
    action = event.get("action")
    if action == "published":
        return True
    if action != "edited":
        return False
    changes = event.get("changes") or {}
    # GitHub's change objects can contain an empty previous body/name.
    if not any(key in changes for key in ("name", "body")):
        return False
    try:
        published = datetime.fromisoformat(release["published_at"].replace("Z", "+00:00"))
        updated = datetime.fromisoformat(release["updated_at"].replace("Z", "+00:00"))
        if 0 <= (updated - published).total_seconds() < 90:
            return False
    except (KeyError, TypeError, ValueError):
        pass
    return True


def format_description(body, name, tag, url):
    lines, bullets, shortened = [], 0, False
    more = f"[続きはリリースページへ]({url})"
    limit = 1000 - len(more) - 2
    for raw in str(body or "").splitlines():
        line = raw.strip()
        if not line:
            if lines and lines[-1]:
                lines.append("")
            continue
        heading = re.match(r"^#{1,6}\s+(.+?)\s*#*\s*$", line)
        if heading:
            text = heading.group(1)
            if text in (name, tag):
                continue
            line = text  # Normal font size; keep section headings on their own line.
        if re.match(r"^[-*+]\s+", line):
            if bullets >= 6:
                shortened = True
                break
            bullets += 1
            line = "• " + re.sub(r"^[-*+]\s+", "", line)
        if len("\n".join(lines + [line])) > limit:
            shortened = True
            break
        lines.append(line)
    description = "\n".join(lines).strip()
    if shortened:
        description = (description + "\n\n" + more).lstrip()
    return description


def build_payload(event, repository):
    release = event["release"]
    action = event["action"]
    prerelease = bool(release.get("prerelease"))
    prefix, color = ("✏️ 更新", 15844367) if action == "edited" else (
        ("🧪 プレリリース", 10181046) if prerelease else ("🚀 公開", 3066993))
    name = release.get("name") or release["tag_name"]
    body = format_description(release.get("body"), name, release["tag_name"], release["html_url"])
    embed = {
        "title": clip(f"{prefix}: {name}", 256),
        "url": release["html_url"],
        "description": body or f"{repository} のリリースです",
        "color": color,
        "author": {"name": repository, "icon_url": GITHUB_ICON},
        "fields": [
            {"name": "Repository", "value": clip(repository, 1024), "inline": True},
            {"name": "Tag", "value": clip(release["tag_name"], 1024), "inline": True},
        ],
        "footer": {"text": f"action: {action}"},
        "timestamp": release.get("published_at") or release.get("created_at") or datetime.now(timezone.utc).isoformat(),
    }
    avatar = (release.get("author") or {}).get("avatar_url")
    if avatar:
        embed["thumbnail"] = {"url": avatar}
    assets = []
    for asset in (release.get("assets") or [])[:3]:
        url = asset.get("browser_download_url") or ""
        if not url.startswith("https://"):
            continue
        label = re.sub(r"([\\\[\]])", r"\\\1", clip(asset.get("name") or "Download", 120))
        link = f"[{label}]({url})"
        if len("\n".join(assets + [link])) <= 1024:
            assets.append(link)
    if assets:
        embed["fields"].append({"name": "Assets (top 3)", "value": "\n".join(assets), "inline": False})
    return {"username": "GitHub • Releases", "avatar_url": GITHUB_ICON,
            "allowed_mentions": {"parse": []}, "embeds": [embed]}


def webhook_endpoint(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in ("discord.com", "discordapp.com", "canary.discord.com", "ptb.discord.com")
            or parsed.username or parsed.password or parsed.port not in (None, 443)
            or not re.fullmatch(r"/api/(?:v\d+/)?webhooks/\d+/[A-Za-z0-9_-]+", parsed.path)):
        raise RuntimeError("DISCORD_WEBHOOKにDiscordのWebhook URLを登録してください。")
    query = dict(parse_qsl(parsed.query))
    query["wait"] = "true"
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))


def send_payload(url, payload, opener=urlopen, sleeper=time.sleep):
    endpoint = webhook_endpoint(url)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    for attempt in range(3):
        request = Request(endpoint, data=body, method="POST", headers={
            "Content-Type": "application/json; charset=utf-8", "User-Agent": "RAID-NOTE-release-notifier/1"})
        try:
            with opener(request, timeout=25) as response:
                if response.status not in (200, 204):
                    raise RuntimeError(f"Discordが通知を受理しませんでした（HTTP {response.status}）。")
            return
        except HTTPError as error:
            # Retry only an explicit rate limit. Unknown delivery results must not be reposted.
            if error.code == 429 and attempt < 2:
                try:
                    delay = float(json.loads(error.read(4096)).get("retry_after", 1))
                except (ValueError, TypeError):
                    delay = 1
                if 0 <= delay <= 60:
                    sleeper(max(delay, 1))
                    continue
            raise RuntimeError(f"Discordへの通知に失敗しました（HTTP {error.code}）。") from None
        except (URLError, TimeoutError, OSError):
            raise RuntimeError("Discordへの通信に失敗しました。重複送信を避けるため自動再送していません。") from None


def load_manual_release(repository, tag, token):
    if not tag:
        raise RuntimeError("確認するリリースのタグを指定してください。")
    url = f"https://api.github.com/repos/{repository}/releases/tags/{quote(tag, safe='')}"
    request = Request(url, headers={"Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}", "User-Agent": "RAID-NOTE-release-notifier/1"})
    try:
        with urlopen(request, timeout=25) as response:
            return json.load(response)
    except (HTTPError, URLError, TimeoutError, OSError):
        raise RuntimeError("指定した公開リリースを取得できませんでした。タグを確認してください。") from None


def main():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    repository = os.environ["GITHUB_REPOSITORY"]
    manual = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"
    dry_run = manual and os.environ.get("DRY_RUN", "true").lower() != "false"
    if manual:
        event = {"action": "published", "release": load_manual_release(repository, os.environ.get("RELEASE_TAG", ""), os.environ.get("GITHUB_TOKEN", ""))}
    if not should_notify(event):
        print("通知対象外です（下書き・本文以外の変更・公開直後90秒以内の編集など）。")
        return
    payload = build_payload(event, repository)
    if dry_run:
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as stream:
                stream.write("## Discord通知プレビュー（送信なし）\n\n```json\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n```\n")
        print("通知内容をActionsのSummaryへ出力しました。Discordには送信していません。")
        return
    webhook = os.environ.get("DISCORD_WEBHOOK", "").strip()
    if not webhook:
        raise RuntimeError("Repository Secret DISCORD_WEBHOOKに通知先Webhook URLを登録してください。")
    send_payload(webhook, payload)
    print("Discordがリリース通知を受理しました。")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Do not expose exception URLs or secrets in runner logs.
        safe = str(error) if isinstance(error, RuntimeError) else "通知処理に失敗しました。入力とワークフロー設定を確認してください。"
        print(f"::error::{safe}", file=sys.stderr)
        sys.exit(1)
