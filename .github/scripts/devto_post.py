#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dev.to 自動發文 — 防重複且嚴格遵守每篇至少間隔 72 小時。"""
import datetime as _dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request

import download_links as DL
from social_post_common import (
    HTTPStatusError,
    RequestError,
    play_store_url,
    request_json,
    validate_url,
)

HERE = os.path.dirname(os.path.abspath(__file__))
UA = "Mozilla/5.0 (Lumi Apps poster)"
MIN_PUBLISH_INTERVAL = _dt.timedelta(hours=72)
PAGE_SIZE = 100


def published_articles(key):
    articles = []
    for page in range(1, 21):
        query = urllib.parse.urlencode({
            "per_page": PAGE_SIZE,
            "page": page,
        })
        req = urllib.request.Request(
            f"https://dev.to/api/articles/me/published?{query}",
            headers={"api-key": key, "User-Agent": UA},
        )
        data = request_json(
            req,
            label=f"Dev.to authenticated articles read (page {page})",
            timeout=25,
            attempts=3,
        )
        if not isinstance(data, list):
            raise RequestError("Dev.to articles read returned a non-list response")
        if not all(isinstance(article, dict) for article in data):
            raise RequestError("Dev.to articles read returned a malformed article")
        articles.extend(data)
        if len(data) < PAGE_SIZE:
            return articles
    raise RequestError("Dev.to article pagination exceeded 20 full pages")


def existing_titles(key):
    return {
        article.get("title", "").strip()
        for article in published_articles(key)
    }


def _published_at(article):
    value = article.get("published_timestamp") or article.get("published_at")
    if not value:
        raise RequestError(
            f"Dev.to article has no publication timestamp: "
            f"{article.get('title', '<untitled>')}"
        )
    if value.endswith("Z"):
        value = f"{value[:-1]}+00:00"
    try:
        timestamp = _dt.datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise RequestError(
            f"Dev.to returned an invalid publication timestamp: {value!r}"
        ) from error
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=_dt.timezone.utc)
    return timestamp.astimezone(_dt.timezone.utc)


def pool_titles_of(article):
    """The current title plus any retired titles: a rewritten article that already went out under its old
    title must still count as published, or it would be posted a second time."""
    legacy = article.get("legacy_titles", [])
    titles = [article.get("title", "")] + (list(legacy) if isinstance(legacy, (list, tuple)) else [])
    return {title.strip() for title in titles if title.strip()}


def next_unpublished(pool, published):
    done = {
        article.get("title", "").strip()
        for article in published
    }
    return next(
        (article for article in pool if not (pool_titles_of(article) & done)),
        None,
    )


def article_urls(article):
    return list(dict.fromkeys(
        match.rstrip(".,;:")
        for match in re.findall(r"https?://[^\s)\]>]+", article.get("body", ""))
    ))


def article_link_problems(article):
    """Why `article` may not go out: it has to carry the direct download link of every app it links to (the
    App Store link, plus the Google Play link for an app that is live on Android), and at least one app link."""
    body = article.get("body", "")
    ids = sorted(DL.store_ids_in(body))
    if not ids:
        return ["no App Store download link in the article"]
    problems = []
    for app_id in ids:
        try:
            play = play_store_url(app_id, "dv")
        except ValueError as error:   # the Android snapshot is unreadable: the Play link cannot be decided
            return [f"the Google Play link cannot be decided ({error})"]
        if play and not DL.has_play_link(body, play):
            problems.append(f"app {app_id} is live on Google Play but the article has no Google Play link")
    return problems


def next_publishable(pool, published):
    done = {
        article.get("title", "").strip()
        for article in published
    }
    for article in pool:
        if pool_titles_of(article) & done:
            continue
        problems = article_link_problems(article)
        if problems:
            print(
                f"Dev.to: skipping article without its download link: "
                f"{article['title']} ({'; '.join(problems)})",
                file=sys.stderr,
            )
            continue
        dead = [url for url in article_urls(article) if not validate_url(url)]
        if dead:
            print(
                f"Dev.to: skipping article with unavailable URL: "
                f"{article['title']} ({', '.join(dead)})",
                file=sys.stderr,
            )
            continue
        return article
    return None


def latest_pool_publication(pool, published):
    pool_titles = set().union(*(pool_titles_of(article) for article in pool)) if pool else set()
    matches = [
        article
        for article in published
        if article.get("title", "").strip() in pool_titles
    ]
    return max((_published_at(article) for article in matches), default=None)


def publication_due(pool, published, now=None):
    latest = latest_pool_publication(pool, published)
    if latest is None:
        return True
    now = (
        _dt.datetime.now(_dt.timezone.utc)
        if now is None
        else now
    )
    if now.tzinfo is None:
        now = now.replace(tzinfo=_dt.timezone.utc)
    else:
        now = now.astimezone(_dt.timezone.utc)
    return now - latest >= MIN_PUBLISH_INTERVAL


def _publish(key, article):
    problems = article_link_problems(article)
    if problems:   # the last guard: an article without its download link is never sent
        DL.refuse(f"Dev.to publish ({article.get('title', '')[:60]})", problems)
        raise ValueError("; ".join(problems))
    payload = {
        "article": {
            "title": article["title"],
            "published": True,
            "body_markdown": article["body"],
            "tags": article.get("tags", [])[:4],
        }
    }
    req = urllib.request.Request(
        "https://dev.to/api/articles",
        data=json.dumps(payload).encode(),
        headers={
            "api-key": key,
            "Content-Type": "application/json",
            "User-Agent": UA,
        },
    )
    return request_json(
        req,
        label="Dev.to publish",
        timeout=40,
        attempts=3,
    )


def main():
    key = os.environ.get("DEVTO_API_KEY", "").strip()
    if not key:
        print(
            "::error title=Dev.to authorization unavailable::"
            "DEVTO_API_KEY is missing; queue preserved and this run is deferred.",
            file=sys.stderr,
        )
        return 1
    try:
        with open(
            os.path.join(HERE, "devto_articles.json"), encoding="utf-8"
        ) as pool_file:
            pool = json.load(pool_file)
        published = published_articles(key)
        print(f"Dev.to authenticated history: {len(published)} articles")
        if not next_unpublished(pool, published):
            print("all pool articles already published — nothing to do.")
            return 0
        latest = latest_pool_publication(pool, published)
        now = _dt.datetime.now(_dt.timezone.utc)
        if latest is not None and now - latest < MIN_PUBLISH_INTERVAL:
            remaining = MIN_PUBLISH_INTERVAL - (
                now - latest
            )
            hours = max(0.0, remaining.total_seconds() / 3600)
            print(
                f"72-hour gate active ({hours:.1f}h remaining) — nothing to do."
            )
            return 0
        nxt = next_publishable(pool, published)
        if not nxt:
            print("no unpublished article currently has fully live URLs.")
            return 0
        result = _publish(key, nxt)
        url = result.get("url") if isinstance(result, dict) else None
        if not url:
            raise RequestError("Dev.to publish returned no article URL")
        print("published ok:", url)
        return 0
    except HTTPStatusError as error:
        if error.status == 401 and (
            error.label == "Dev.to publish"
            or error.label.startswith("Dev.to authenticated articles read")
        ):
            print(
                "::error title=Dev.to authorization unavailable::"
                "API key rejected (HTTP 401); queue preserved and future "
                "scheduled runs will retry.",
                file=sys.stderr,
            )
            return 1
        if error.status == 403 and error.label == "Dev.to publish":
            print(
                "::error title=Dev.to publish blocked::"
                "Dev.to API returned HTTP 403 (account-age anti-spam); "
                "this run did not publish anything.",
                file=sys.stderr,
            )
            return 1
        print(f"Dev.to post failed: {error}", file=sys.stderr)
        return 1
    except (RequestError, ValueError, KeyError, json.JSONDecodeError) as error:
        print(f"Dev.to post failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
