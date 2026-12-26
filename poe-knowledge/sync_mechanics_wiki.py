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
STARTER_TOPICS = {
    "mechanics": ("Damage", "Armour", "Skill gem"),
    "crafting": ("Chaos Orb", "Essence"),
}


def select_starter_topics(section, game_topics):
    if section not in STARTER_TOPICS:
        raise ValueError(f"Unsupported starter section: {section}")
    wanted = STARTER_TOPICS[section]
    wanted_set = set(wanted)
    selected = {}
    found = set()
    for category, titles in game_topics.items():
        matched = []
        for title in titles:
            if title in wanted_set and title not in found:
                matched.append(title)
                found.add(title)
        if matched:
            selected[category] = matched
    missing = [topic for topic in wanted if topic not in found]
    if missing:
        raise ValueError(f"Unregistered starter topics for {section}: {', '.join(missing)}")
    return selected


def _is_valid_local_article(root, entry):
    if not isinstance(entry, dict) or entry.get("stale"):
        return False
    relative = entry.get("path")
    expected_hash = entry.get("sha256")
    if not isinstance(relative, str) or not relative.strip():
        return False
    if not isinstance(expected_hash, str) or not expected_hash.strip():
        return False
    path = root / relative
    try:
        resolved_root = root.resolve()
        resolved_path = path.resolve()
        if not resolved_path.is_relative_to(resolved_root) or not resolved_path.is_file():
            return False
        content = resolved_path.read_bytes()
    except OSError:
        return False
    if not content.strip():
        return False
    return sha256(content).hexdigest() == expected_hash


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


def download_game(game, topics, root, *, starter=False):
    host = HOSTS[game]
    expected_title = "Path of Exile Wiki" if game == "poe1" else "Path of Exile 2 Wiki"
    index = root / game / "wiki-index.json"
    previous = json.loads(index.read_text(encoding="utf-8")) if index.is_file() else {}
    if not isinstance(previous, dict):
        raise ValueError(f"Invalid wiki index format for {game}")
    previous_list = previous.get("articles", [])
    if not isinstance(previous_list, list):
        raise ValueError(f"Invalid articles list in wiki index for {game}")
    previous_articles = {
        row["topic"]: row for row in previous_list
        if isinstance(row, dict) and isinstance(row.get("topic"), str)
    }
    previous_unavailable_list = previous.get("unavailable", [])
    if not isinstance(previous_unavailable_list, list):
        previous_unavailable_list = []
    previous_unavailable_topics = {
        row["topic"] for row in previous_unavailable_list
        if isinstance(row, dict) and isinstance(row.get("topic"), str)
    }

    if starter:
        fetch_topics = {}
        for category, titles in topics.items():
            needed = [
                topic for topic in titles
                if topic in previous_unavailable_topics
                or not _is_valid_local_article(root, previous_articles.get(topic))
            ]
            if needed:
                fetch_topics[category] = needed
        if not fetch_topics:
            total = sum(len(titles) for titles in topics.values())
            print(f"{game} starter: all {total} topics valid locally, skipped network", flush=True)
            return {
                **previous,
                "game": previous.get("game", game),
                "site": previous.get("site", expected_title),
                "articles": list(previous_list),
                "unavailable": list(previous_unavailable_list),
            }
    else:
        fetch_topics = topics

    wiki = session_for_wiki()
    info = api(wiki, host, action="query", meta="siteinfo", siprop="general|rightsinfo")["query"]
    if info["general"]["sitename"] != expected_title:
        raise ValueError(f"Unexpected wiki identity for {game}")
    license_url = info["rightsinfo"]["url"]
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    run_articles = []
    fetched_articles = {}
    run_unavailable = []
    pending = {}

    def retain(topic, category, reason):
        failure = {"topic": topic, "category": category, "reason": reason}
        run_unavailable.append(failure)
        old = previous_articles.get(topic)
        if old is None:
            return
        old_path = old.get("path")
        old_hash = old.get("sha256")
        if not isinstance(old_path, str) or not isinstance(old_hash, str):
            return
        try:
            content = (root / old_path).read_bytes()
        except OSError:
            return
        if sha256(content).hexdigest() == old_hash:
            retained = {
                **old, "category": category, "stale": True,
                "retrieved": old.get("retrieved", previous.get("retrieved")),
            }
            if starter:
                fetched_articles[topic] = retained
            else:
                run_articles.append(retained)
            failure["retained"] = True

    for category, titles in fetch_topics.items():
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
                    content = (header + raw + patch_note + article + "\n").encode("utf-8")
                    article_format = "wikitext"
                    if content != existing:
                        pending[path] = (content, existing)
            except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
                retain(topic, category, str(error))
                continue
            article_row = {
                "id": slug, "category": category, "topic": topic, "title": title, "path": relative,
                "source": source, "history": history, "revision": revision_id, "format": article_format,
                "revision_timestamp": revision["timestamp"], "sha256": sha256(content).hexdigest(),
                "retrieved": today,
            }
            if starter:
                fetched_articles[topic] = article_row
            else:
                run_articles.append(article_row)
        available_count = len(fetched_articles) if starter else len(run_articles)
        print(f"{game} {category}: {available_count} available so far", flush=True)

    if starter:
        attempted_topics = {topic for titles in fetch_topics.values() for topic in titles}
        requested_topics = {topic for titles in topics.values() for topic in titles}
        merged_articles = []
        seen_topics = set()
        for row in previous_list:
            topic = row.get("topic") if isinstance(row, dict) else None
            if topic in attempted_topics:
                if topic in fetched_articles:
                    merged_articles.append(fetched_articles[topic])
                    seen_topics.add(topic)
            else:
                merged_articles.append(row)
                if topic is not None:
                    seen_topics.add(topic)
        for topic, row in fetched_articles.items():
            if topic not in seen_topics:
                merged_articles.append(row)
                seen_topics.add(topic)
        merged_unavailable = [
            row for row in previous_unavailable_list
            if not (isinstance(row, dict) and row.get("topic") in requested_topics)
        ] + run_unavailable
        result = {
            **previous,
            "game": game,
            "site": expected_title,
            "license": license_url,
            "retrieved": previous.get("retrieved"),
            "attempted": today,
            "patch": previous.get("patch"),
            "articles": merged_articles,
            "unavailable": merged_unavailable,
        }
        if not merged_unavailable and result["retrieved"] is None:
            result["retrieved"] = today
        if run_unavailable:
            total_starter = len(requested_topics)
            ok_count = total_starter - len(run_unavailable)
            details = ", ".join(
                f"{row['topic']} ({row['reason']}{', retained old' if row.get('retained') else ''})"
                for row in run_unavailable
            )
            print(
                f"{game} starter partial failure ({ok_count}/{total_starter} ready, "
                f"{len(run_unavailable)} failed): {details}",
                flush=True,
            )
    else:
        result = {
            "game": game,
            "site": expected_title,
            "license": license_url,
            "retrieved": previous.get("retrieved"),
            "attempted": today,
            "patch": None,
            "articles": run_articles,
            "unavailable": run_unavailable,
        }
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", nargs="?", choices=HOSTS)
    parser.add_argument("--section", choices=("mechanics", "crafting"), default="mechanics")
    parser.add_argument(
        "--starter",
        action="store_true",
        help="Download only missing or invalid starter topics while preserving existing index entries.",
    )
    args = parser.parse_args(argv)
    root = KNOWLEDGE / args.section
    topics = json.loads((root / "wiki-topics.json").read_text(encoding="utf-8"))
    games = [args.game] if args.game else list(HOSTS)

    def sync(game):
        try:
            if args.starter:
                game_topics = select_starter_topics(args.section, topics[game])
                requested = {topic for titles in game_topics.values() for topic in titles}
                result = download_game(game, game_topics, root, starter=True)
                return any(
                    isinstance(row, dict) and row.get("topic") in requested
                    for row in result.get("unavailable", [])
                )
            return bool(download_game(game, topics[game], root)["unavailable"])
        except (OSError, requests.RequestException, ValueError, KeyError) as error:
            label = f"{game} starter" if args.starter else game
            print(f"{label} refresh failed, previous index retained: {error}", flush=True)
            return True

    with ThreadPoolExecutor(max_workers=len(games)) as pool:
        results = list(pool.map(sync, games))
    if args.starter and any(results):
        failed_games = [game for game, failed in zip(games, results) if failed]
        print(f"starter sync partial failure: {', '.join(failed_games)}", flush=True)
    return int(any(results))


if __name__ == "__main__":
    raise SystemExit(main())
