"""A rewritten Dev.to article that already went out under its old title must not be posted a second time."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("POST_QA_OFFLINE", "1")

import devto_post as P  # noqa: E402

OLD = "Old title"
NEW = "New title"
POOL = [
    {"title": NEW, "legacy_titles": [OLD], "body": "x"},
    {"title": "Other", "body": "y"},
]


def test_old_title_on_dev_to_counts_as_published():
    published = [{"title": OLD}]
    assert P.next_unpublished(POOL, published)["title"] == "Other"


def test_new_title_on_dev_to_counts_as_published():
    published = [{"title": NEW}]
    assert P.next_unpublished(POOL, published)["title"] == "Other"


def test_nothing_published_picks_first():
    assert P.next_unpublished(POOL, [])["title"] == NEW


def test_latest_publication_sees_the_old_title():
    published = [{"title": OLD, "published_timestamp": "2026-11-01T00:00:00Z"}]
    assert P.latest_pool_publication(POOL, published) is not None


def test_pool_without_legacy_titles_unchanged():
    pool = [{"title": "A", "body": "x"}]
    assert P.next_unpublished(pool, [{"title": "A"}]) is None
    assert P.next_unpublished(pool, [{"title": "B"}])["title"] == "A"


def test_real_sono_note_article_is_matched_by_its_old_title():
    import json
    pool = json.load(open(Path(__file__).resolve().parent / "devto_articles.json", encoding="utf-8"))
    sono = [a for a in pool if "Sono Note" in a["body"]][0]
    assert "legacy_titles" in sono
    assert not (P.pool_titles_of(sono) - {sono["title"], *sono["legacy_titles"]})
