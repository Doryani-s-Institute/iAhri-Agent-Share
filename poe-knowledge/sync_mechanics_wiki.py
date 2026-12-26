"""Download selected MediaWiki article revisions and index their local text."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from sync_storage import write_atomically


KNOWLEDGE = Path(__file__).resolve().parent
HOSTS = {"poe1": "www.poewiki.net", "poe2": "www.poe2wiki.net"}


def api(session, host, **params):
    response = session.get(
        f"https://{host}/w/api.php",
        params={"format": "json", "formatversion": 2, "maxlag": 5, **params},
        timeout=(10, 45),
    )
    response.raise_for_status()
    result = response.json()
    if "error" in result:
        raise ValueError(result["error"])
    return result


def session_for_wiki():
    session = requests.Session()
    session.headers["User-Agent"] = "PoE-Local-Mechanics-Reference/1.0 (MediaWiki API)"
    session.mount("https://", HTTPAdapter(max_retries=Retry(
        total=2, backoff_factor=1, status_forcelist=(500, 502, 503, 504),
    )))
    return session


def download_game(game, topics, root):
    host = HOSTS[game]
    wiki = session_for_wiki()
    info = api(wiki, host, action="query", meta="siteinfo", siprop="general|rightsinfo")["query"]
    expected_title = "Path of Exile Wiki" if game == "poe1" else "Path of Exile 2 Wiki"
    if info["general"]["sitename"] != expected_title:
        raise ValueError(f"Unexpected wiki identity for {game}")
    license_url = info["rightsinfo"]["url"]
    index = root / game / "wiki-index.json"
    previous = json.loads(index.read_text(encoding="utf-8")) if index.is_file() else {}
    previous_articles = {row["topic"]: row for row in previous.get("articles", [])}
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    result = {
        "game": game,
        "site": expected_title,
        "license": license_url,
        "retrieved": previous.get("retrieved"),
        "attempted": today,
        "patch": None,
        "articles": [],
        "unavailable": [],
    }
    pending = {}

    def retain(topic, category, reason):
        failure = {"topic": topic, "category": category, "reason": reason}
        result["unavailable"].append(failure)
        old = previous_articles.get(topic)
        if old is None:
            return
        try:
            content = (root / old["path"]).read_bytes()
        except OSError:
            return
        if sha256(content).hexdigest() == old["sha256"]:
            result["articles"].append({
                **old, "category": category, "stale": True,
                "retrieved": old.get("retrieved", previous.get("retrieved")),
            })
            failure["retained"] = True

    for category, titles in topics.items():
        try:
            query = api(wiki, host, action="query", prop="revisions", rvprop="ids|timestamp|content",
                        rvslots="main", redirects=1, titles="|".join(titles))
            if "continue" in query:
                raise ValueError(f"Unexpected pagination for {game}/{category}")
            query = query["query"]
            pages = {page["title"]: page for page in query["pages"]}
            normalized = {row["from"]: row["to"] for row in query.get("normalized", [])}
            redirects = {row["from"]: row["to"] for row in query.get("redirects", [])}
        except (requests.RequestException, ValueError, KeyError, TypeError) as error:
            for topic in titles:
                retain(topic, category, str(error))
            continue
        for topic in titles:
            requested = normalized.get(topic, topic)
            page = pages.get(redirects.get(requested, requested), {})
            if not page.get("revisions"):
                retain(topic, category, "missing revision")
                continue
            slug = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")
            relative = f"{game}/wiki/{slug}.txt"
            path = root / relative
            try:
                revision = page["revisions"][0]
                revision_id = revision["revid"]
                title = page["title"]
                source = f"https://{host}/w/index.php?{urlencode({'title': title, 'oldid': revision_id})}"
                history = f"https://{host}/w/index.php?{urlencode({'title': title, 'action': 'history'})}"
                header = (
                    f"# {title}\n\nGame: {game}\nSource: {source}\nContributors: {history}\n"
                    f"Revision timestamp (UTC): {revision['timestamp']}\nLicense: {license_url}\n"
                )
                rendered = "Modified: HTML converted to article text. Check the revision for markup and references.\n"
                raw = "Format: MediaWiki wikitext with templates unexpanded.\n"
                patch_note = "Game patch: unspecified by the archive. Check the article and patch notes before use.\n\n"
                existing = path.read_bytes() if path.is_file() else None
                old = previous_articles.get(topic, {})
                if (existing is not None and sha256(existing).hexdigest() == old.get("sha256")
                        and existing.decode("utf-8").replace("\r\n", "\n").startswith(header + rendered)):
                    content = existing
                    article_format = "plain-text"
                else:
                    article = revision["slots"]["main"]["content"].strip()
                    if len(article) < 80:
                        raise ValueError("article text is empty or too short")
                    content = (header + raw + patch_note + article + "\n").encode()
                    article_format = "wikitext"
                    if content != existing:
                        pending[path] = (content, existing)
            except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
                retain(topic, category, str(error))
                continue
            result["articles"].append({
                "id": slug, "category": category, "topic": topic, "title": title, "path": relative,
                "source": source, "history": history, "revision": revision_id, "format": article_format,
                "revision_timestamp": revision["timestamp"], "sha256": sha256(content).hexdigest(),
                "retrieved": today,
            })
        print(f"{game} {category}: {len(result['articles'])} available so far", flush=True)
    if not result["unavailable"]:
        result["retrieved"] = today
    content = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    written = []
    try:
        for path, (article, _) in pending.items():
            write_atomically(path, article)
            written.append(path)
        write_atomically(index, content)
    except OSError:
        for path in reversed(written):
            _, original = pending[path]
            if original is None:
                path.unlink()
            else:
                write_atomically(path, original)
        raise
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", nargs="?", choices=HOSTS)
    parser.add_argument("--section", choices=("mechanics", "crafting"), default="mechanics")
    args = parser.parse_args()
    root = KNOWLEDGE / args.section
    topics = json.loads((root / "wiki-topics.json").read_text(encoding="utf-8"))
    games = [args.game] if args.game else list(HOSTS)

    def sync(game):
        try:
            return bool(download_game(game, topics[game], root)["unavailable"])
        except (OSError, requests.RequestException, ValueError, KeyError) as error:
            print(f"{game} refresh failed, previous index retained: {error}", flush=True)
            return True

    with ThreadPoolExecutor(max_workers=len(games)) as pool:
        results = list(pool.map(sync, games))
    return int(any(results))


if __name__ == "__main__":
    raise SystemExit(main())
