#!/usr/bin/env python3
"""Embed the MY Relax Life long videos on the sleep, noise, focus and study pages.

Source: ``geo/data/relax_video_embeds.json`` (videos, Apps, 50-locale copy).
Managed ``relax-video`` block on

* ``<locale>/<key>.html`` of the listed Apps, as the last thing in ``<main>``
  (after the download section, so the App stays first);
* answer pages whose slug is about sleep / noise / focus / study AND whose most
  linked App Store id is one of those Apps, just before the free-tools list.

The player is youtube-nocookie, lazy, never autoplays and has a fixed 16:9 box.
Each block carries one schema.org ``VideoObject`` for the same video.  Copy
always says the video is AI-generated.

A video that YouTube's public embed endpoint reports as gone is skipped; when
the endpoint cannot be read nothing changes (``probation`` videos wait until it
answers).  All pages of one App are treated alike, so the route-99 control
comparison (internal links only) is not skewed.

Called at the end of ``app_hook_clips.build`` so every pipeline step that
re-injects the hook clip after a page rebuild re-injects this block too.
"""

from __future__ import annotations

from datetime import date
import hashlib
import html
import json
import os
from pathlib import Path
import re
from typing import Callable
import urllib.error
import urllib.request

from official_locales import OFFICIAL_LOCALES

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "data" / "relax_video_embeds.json"
SCHEMA = "lumi.relax-video-embeds/v1"
START = "<!-- relax-video:start -->"
END = "<!-- relax-video:end -->"
BLOCK_RE = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
VIDEO_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
STORE_ID_RE = re.compile(r"apps\.apple\.com/[^\"'\s<>]*?/?id(\d{9,12})")
SLEEP_RE = re.compile(
    r"sleep|noise|rain-sounds|ocean-sounds|sound-machine|fireplace|thunderstorm|meditat"
    r"|tinnitus|calm-alternative|endel-|nightstand|bedside|bedtime-app"
)
FOCUS_RE = re.compile(
    r"focus|study|pomodoro|deep-work|face-down|phone-over|distract|concentrat|procrast"
)
ANSWER_ANCHORS = (
    '<section class="wrap related-tools">',
    '<section class="wrap related-answers">',
    "</main>",
)
TOPICS = {"sleep", "focus", "focus_sound"}
COPY_FIELDS = ("sleep", "focus", "flagship", "long1", "lapland", "note")


class RelaxVideoError(ValueError):
    """The embed data cannot be published as is."""


def load_config(path: Path = CONFIG_PATH) -> dict:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if config.get("schema") != SCHEMA:
        raise RelaxVideoError(f"unexpected schema: {config.get('schema')!r}")
    videos = config["videos"]
    for name, video in videos.items():
        if not VIDEO_ID_RE.fullmatch(video["id"]):
            raise RelaxVideoError(f"{name}: invalid video id")
        if name not in COPY_FIELDS:
            raise RelaxVideoError(f"{name}: no copy field")
    used = {config["fallback"]} | {n for names in config["topics"].values() for n in names}
    if not used <= set(videos):
        raise RelaxVideoError(f"unknown videos: {sorted(used - set(videos))}")
    if set(config["topics"]) != TOPICS:
        raise RelaxVideoError(f"unexpected topics: {sorted(config['topics'])}")
    for app in config["apps"].values():
        if app["topic"] not in TOPICS:
            raise RelaxVideoError(f"unknown topic: {app['topic']!r}")
    for locale in OFFICIAL_LOCALES:
        texts = config["copy"].get(copy_locale(locale))
        if not texts or len(texts) != len(COPY_FIELDS) or not all(t.strip() for t in texts):
            raise RelaxVideoError(f"incomplete copy for {locale}")
    return config


def copy_locale(locale: str) -> str:
    return "en" if locale.startswith("en-") else locale


def probe(video_id: str) -> bool | None:
    """True = public and embeddable, False = gone or private, None = unknown."""
    url = (
        "https://www.youtube.com/oembed?format=json&url="
        f"https://www.youtube.com/watch?v={video_id}"
    )
    try:
        with urllib.request.urlopen(url, timeout=8) as response:
            return response.status == 200
    except urllib.error.HTTPError as error:
        return False if error.code in (400, 401, 403, 404) else None
    except (OSError, ValueError):
        return None


def usable_videos(config: dict, today: str,
                  probe_video: Callable[[str], bool | None] = probe) -> set[str]:
    states = {
        name: probe_video(video["id"])
        for name, video in config["videos"].items()
        if today <= video.get("until", "9999-12-31")
    }
    settled = {name for name in states if not config["videos"][name].get("probation")}
    if settled and all(states[name] is False for name in settled):
        # Every long-published video "gone" at once means this host is blocked.
        return settled
    return {
        name for name, state in states.items()
        if state or (state is None and name in settled)
    }


def choose(config: dict, topic: str, page_key: str, usable: set[str]) -> str | None:
    names = [name for name in config["topics"][topic] if name in usable]
    if not names:
        return config["fallback"] if config["fallback"] in usable else None
    # Same slug, same video in every language; stable between runs.
    digest = hashlib.sha256(page_key.encode("utf-8")).digest()
    return names[digest[0] % len(names)]


def topic_for_slug(slug: str) -> str | None:
    focus = bool(FOCUS_RE.search(slug))
    if SLEEP_RE.search(slug):
        # "Brown noise for focus": the focus heading with the no-music fireplace.
        return "focus_sound" if focus else "sleep"
    return "focus" if focus else None


def primary_app_id(source: str) -> str | None:
    counts: dict[str, int] = {}
    for app_id in STORE_ID_RE.findall(BLOCK_RE.sub("", source)):
        counts[app_id] = counts.get(app_id, 0) + 1
    return max(counts, key=lambda app_id: (counts[app_id], app_id)) if counts else None


def render_block(config: dict, locale: str, topic: str, name: str) -> str:
    e = html.escape
    video = config["videos"][name]
    texts = dict(zip(COPY_FIELDS, config["copy"][copy_locale(locale)]))
    heading = texts["focus" if topic.startswith("focus") else "sleep"]
    title, note = texts[name], texts["note"]
    embed = f"https://www.youtube-nocookie.com/embed/{video['id']}"
    data = {
        "@context": "https://schema.org",
        "@type": "VideoObject",
        "name": title,
        "description": f"{title} — {note}",
        "thumbnailUrl": [video["thumbnail"]],
        "uploadDate": video["published"],
        "duration": video["duration"],
        "embedUrl": f"https://www.youtube.com/embed/{video['id']}",
        "url": f"https://www.youtube.com/watch?v={video['id']}",
    }
    ld = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return (
        f'{START}<section class="wrap card relax-video" id="relax-video" '
        f'style="margin-top:18px" aria-label="{e(heading)}"><h2>{e(heading)}</h2>'
        f"<p>{e(title)}</p><p><small>{e(note)}</small></p>"
        '<div style="position:relative;width:100%;max-width:720px;aspect-ratio:16/9;'
        'border-radius:14px;overflow:hidden;background:#111">'
        f'<iframe src="{embed}?rel=0" title="{e(title)} (YouTube)" width="560" height="315" '
        'loading="lazy" style="position:absolute;inset:0;width:100%;height:100%;border:0" '
        'allow="encrypted-media; picture-in-picture; fullscreen" '
        'referrerpolicy="strict-origin-when-cross-origin" allowfullscreen></iframe></div>'
        f'</section><script type="application/ld+json">{ld}</script>{END}'
    )


def inject(source: str, block: str | None, anchors: tuple[str, ...]) -> str:
    cleaned = BLOCK_RE.sub("", source)
    if block is None:
        return cleaned
    for anchor in anchors:
        at = cleaned.rfind(anchor)
        if at >= 0:
            return cleaned[:at] + block + cleaned[at:]
    return cleaned


def _targets(pages: Path, config: dict):
    """Yield (path, locale, topic, page key, anchors, required App Store ids)."""
    for locale in OFFICIAL_LOCALES:
        for key, app in config["apps"].items():
            path = pages / locale / f"{key}.html"
            if path.is_file():
                yield path, locale, app["topic"], key, ("</main>",), None
    ids = frozenset(app["app_id"] for app in config["apps"].values())
    for locale, folder in (
        ("en-US", pages / "answers"),
        *((locale, pages / locale / "answers") for locale in OFFICIAL_LOCALES),
    ):
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.html")):
            topic = topic_for_slug(path.stem)
            if topic:
                yield path, locale, topic, path.stem, ANSWER_ANCHORS, ids


def build(pages: Path, *, today: str | None = None,
          probe_video: Callable[[str], bool | None] = probe) -> dict[str, int]:
    config = load_config()
    today = today or date.today().isoformat()
    usable: set[str] | None = None
    stats = {"app_pages": 0, "answer_pages": 0, "changed": 0}
    for path, locale, topic, page_key, anchors, ids in _targets(pages, config):
        source = path.read_text(encoding="utf-8")
        eligible = (
            ids is None or primary_app_id(source) in ids
        ) and 'http-equiv="refresh"' not in source
        block = None
        if eligible:
            if usable is None:
                usable = usable_videos(config, today, probe_video)
            name = choose(config, topic, page_key, usable)
            block = render_block(config, locale, topic, name) if name else None
        elif START not in source:
            continue
        updated = inject(source, block, anchors)
        if START in updated:
            stats["app_pages" if ids is None else "answer_pages"] += 1
        if updated != source:
            path.write_text(updated, encoding="utf-8")
            stats["changed"] += 1
    return stats


if __name__ == "__main__":
    print("RELAX_VIDEO " + " ".join(
        f"{k}={v}" for k, v in build(
            Path(os.environ.get("GEO_PAGES", HERE / "pages")).resolve()
        ).items()
    ))
