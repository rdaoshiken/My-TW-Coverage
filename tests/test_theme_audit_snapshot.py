"""Full-set regression checks for the 2026-07-26 theme membership audit."""

from __future__ import annotations

import importlib.util
import json
import re
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = ROOT / "data" / "theme_audit_snapshot_2026-07-26.json"
THEMES_DIR = ROOT / "themes"

KEEP_LABELS = {"高度相關", "相關", "間接／邊緣"}
PUBLISH_CONFIDENCE = {"高", "中高"}
LEGACY_REPLACED_THEMES = {"軍工"}
RETIRED_THEMES = {"玻璃基板", "軍工"}

ROLE_BY_HEADER = {
    "上游": "upstream",
    "中游": "midstream",
    "下游": "downstream",
    "相關公司": "related",
    "相關": "related",
}
MEMBER_PATTERN = re.compile(r"^- \*\*(\d{4,6}) (.+?)\*\*(?: \((.+?)\))?\s*$")


_BUILD_THEMES_PATH = ROOT / "scripts" / "build_themes.py"
_spec = importlib.util.spec_from_file_location("build_themes", _BUILD_THEMES_PATH)
build_themes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_themes)  # type: ignore[union-attr]


def _load_snapshot() -> dict:
    return json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))


def _all_snapshot_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _all_snapshot_strings(key)
            yield from _all_snapshot_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _all_snapshot_strings(item)


def _parse_published_memberships() -> dict[tuple[str, str], dict[str, str]]:
    memberships: dict[tuple[str, str], dict[str, str]] = {}
    for page_path in sorted(THEMES_DIR.glob("*.md")):
        if page_path.name == "README.md":
            continue
        theme = page_path.stem.replace("_", " ")
        current_role: str | None = None
        for line in page_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                header = line[3:].split(" (", 1)[0].strip()
                current_role = ROLE_BY_HEADER.get(header)
                continue
            match = MEMBER_PATTERN.match(line)
            if not match:
                continue
            assert current_role is not None, f"{page_path}: member outside a role section"
            ticker, company, annotation = match.groups()
            key = (theme, ticker)
            assert key not in memberships, f"duplicate published membership: {key}"
            memberships[key] = {
                "company": company,
                "role": current_role,
                "annotation": annotation or "",
            }
    return memberships


def test_snapshot_covers_complete_user_provided_audit() -> None:
    snapshot = _load_snapshot()
    metadata = snapshot["metadata"]
    rows = snapshot["existing_memberships"]
    candidates = snapshot["candidate_memberships"]

    assert metadata["source_sha256"] == (
        "79021dcf6ce15916a9a0c43e38f2c56ea280ab6ed9931e562df6f64b9b7a915c"
    )
    assert metadata["source_membership_count"] == 845
    assert metadata["canonical_existing_membership_count"] == 569
    assert metadata["published_candidate_count"] == 60
    assert metadata["canonical_membership_count"] == 629
    assert metadata["canonical_theme_count"] == 41

    assert len(rows) == 845
    assert len({(row["theme"], row["ticker"]) for row in rows}) == 845
    assert Counter(row["label"] for row in rows) == {
        "高度相關": 58,
        "相關": 441,
        "間接／邊緣": 76,
        "無關／疑似誤植": 16,
        "證據不足": 254,
    }
    assert Counter(row["canonical_action"] for row in rows) == {
        "keep": 569,
        "remove_label": 270,
        "replace_legacy_theme": 6,
    }

    assert len(candidates) == 83
    assert Counter(row["candidate_confidence"] for row in candidates) == {
        "高": 37,
        "中高": 23,
        "中": 20,
        "低": 3,
    }
    assert Counter(row["canonical_action"] for row in candidates) == {
        "publish": 60,
        "defer": 23,
    }


def test_snapshot_contains_only_repo_relative_report_paths() -> None:
    snapshot = _load_snapshot()
    report_paths = [
        row["coverage_report_path"] for row in snapshot["existing_memberships"]
    ]
    assert len(report_paths) == 845
    assert all(path.startswith("Pilot_Reports/") for path in report_paths)

    forbidden_fragments = (
        "/Users/",
        "/tmp/",
        "/private/var/folders/",
        "mytw-codex-theme-membership-data-1087",
    )
    leaked_strings = [
        value
        for value in _all_snapshot_strings(snapshot)
        if any(fragment in value for fragment in forbidden_fragments)
    ]
    assert leaked_strings == []


def test_published_pages_equal_the_complete_canonical_set() -> None:
    snapshot = _load_snapshot()
    expected: dict[tuple[str, str], dict[str, str]] = {}

    for row in snapshot["existing_memberships"]:
        if row["canonical_action"] != "keep":
            continue
        expected[(row["theme"], row["ticker"])] = {
            "company": row["company_name"],
            "role": row["db_role"],
        }

    for row in snapshot["candidate_memberships"]:
        if row["canonical_action"] != "publish":
            continue
        expected[(row["theme"], row["ticker"])] = {
            "company": row["company"],
            "role": "related",
        }

    published = _parse_published_memberships()
    assert len(expected) == 629
    assert len(published) == 629
    assert set(published) == set(expected)
    assert {
        key: {"company": value["company"], "role": value["role"]}
        for key, value in published.items()
    } == expected

    page_names = {
        path.stem.replace("_", " ")
        for path in THEMES_DIR.glob("*.md")
        if path.name != "README.md"
    }
    assert len(page_names) == 41
    assert not (page_names & RETIRED_THEMES)


def test_every_source_row_has_an_explicit_canonical_disposition() -> None:
    snapshot = _load_snapshot()
    for row in snapshot["existing_memberships"]:
        if row["theme"] in LEGACY_REPLACED_THEMES and row["label"] in KEEP_LABELS:
            expected_action = "replace_legacy_theme"
        elif row["label"] in KEEP_LABELS:
            expected_action = "keep"
        else:
            expected_action = "remove_label"
        assert row["canonical_action"] == expected_action
        assert row["canonical_reason"]
        assert row["review_date"]

    for row in snapshot["candidate_memberships"]:
        expected_action = (
            "publish"
            if row["candidate_confidence"] in PUBLISH_CONFIDENCE
            else "defer"
        )
        assert row["canonical_action"] == expected_action
        assert row["canonical_reason"]
        assert row["source_url"]


def test_defined_pages_persist_canonical_set_across_regular_rebuild() -> None:
    snapshot = _load_snapshot()
    existing_rows = snapshot["existing_memberships"]
    canonical_by_theme: dict[str, dict[str, str]] = {
        theme: {
            row["ticker"]: row["db_role"]
            for row in existing_rows
            if row["theme"] == theme and row["canonical_action"] == "keep"
        }
        for theme in {row["theme"] for row in existing_rows}
    }
    derived_by_theme = build_themes.scan_wikilinks()

    for page_path in sorted(THEMES_DIR.glob("*.md")):
        if page_path.name == "README.md":
            continue
        theme = page_path.stem.replace("_", " ")
        if theme not in build_themes.THEME_DEFINITIONS:
            continue
        text = page_path.read_text(encoding="utf-8")
        exclusion_match = re.search(r"^\*\*人工排除[：:]\*\*\s*(.*)$", text, re.MULTILINE)
        assert exclusion_match is not None, f"{theme}: missing persistent exclusion line"
        excluded = set(re.findall(r"\[\[(\d{4,6})\]\]", exclusion_match.group(1)))
        manual = {
            ticker: role
            for role, rows in build_themes.extract_manual_edits(str(page_path))[0].items()
            for ticker, _ in rows
        }
        assert not (excluded & set(manual)), f"{theme}: ticker both excluded and manual"

        derived = {
            row["ticker"]: row["role"] for row in derived_by_theme.get(theme, [])
        }
        rebuilt = {
            ticker: role
            for ticker, role in derived.items()
            if ticker not in excluded and ticker not in manual
        }
        rebuilt.update(manual)
        assert rebuilt == canonical_by_theme[theme]


def test_index_lists_every_published_page_with_exact_counts() -> None:
    published = _parse_published_memberships()
    expected_counts = Counter(theme for theme, _ in published)
    index = (THEMES_DIR / "README.md").read_text(encoding="utf-8")

    indexed_counts: dict[str, int] = {}
    for theme, count in re.findall(
        r"^- \[([^\]]+)\]\([^)]+\.md\) — (\d+) 家公司$", index, re.MULTILINE
    ):
        assert theme not in indexed_counts, f"duplicate index entry: {theme}"
        indexed_counts[theme] = int(count)

    assert indexed_counts == dict(expected_counts)
