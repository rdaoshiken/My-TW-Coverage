"""Publish the canonical theme pages from the complete 2026-07-26 audit.

The input is the user-reviewed ``theme_audit_final_data.json`` artifact. This
script validates that exact artifact, writes a normalized machine-readable
snapshot with an explicit disposition for every audited row/candidate, and
reconciles every published theme page to the canonical set.

Usage:
  python3 scripts/apply_theme_audit_snapshot.py /tmp/theme_audit_final_data.json
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
THEMES_DIR = ROOT / "themes"
SNAPSHOT_PATH = ROOT / "data" / "theme_audit_snapshot_2026-07-26.json"
BUILD_THEMES_PATH = ROOT / "scripts" / "build_themes.py"

EXPECTED_SOURCE_SHA256 = (
    "79021dcf6ce15916a9a0c43e38f2c56ea280ab6ed9931e562df6f64b9b7a915c"
)
KEEP_LABELS = {"高度相關", "相關", "間接／邊緣"}
PUBLISH_CONFIDENCE = {"高", "中高"}
LEGACY_REPLACED_THEMES = {"軍工"}
RETIRED_THEMES = {"玻璃基板", "軍工"}
EXPECTED_LABEL_COUNTS = {
    "高度相關": 58,
    "相關": 441,
    "間接／邊緣": 76,
    "無關／疑似誤植": 16,
    "證據不足": 254,
}
EXPECTED_CONFIDENCE_COUNTS = {"高": 37, "中高": 23, "中": 20, "低": 3}

ROLE_ORDER = (
    ("upstream", "上游"),
    ("midstream", "中游"),
    ("downstream", "下游"),
    ("related", "相關公司"),
)
ROLE_BY_HEADER = {header: role for role, header in ROLE_ORDER}
MEMBER_PATTERN = re.compile(r"^- \*\*(\d{4,6}) (.+?)\*\*(?: \((.+?)\))?\s*$")


def _load_build_themes():
    spec = importlib.util.spec_from_file_location("build_themes", BUILD_THEMES_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _source_sha256(source_path: Path) -> str:
    return hashlib.sha256(source_path.read_bytes()).hexdigest()


def _canonical_reason_for_existing(row: dict, action: str) -> str:
    if action == "keep":
        return f"保留稽核分級「{row['label']}」"
    if action == "replace_legacy_theme":
        return "泛軍工題材退場；不延續至精確國防自主題材"
    return f"移除稽核分級「{row['label']}」"


def _repo_relative_report_path(report_path: str) -> str:
    """Normalize an audited report path without persisting machine-local roots."""
    marker = "Pilot_Reports/"
    marker_index = report_path.find(marker)
    if marker_index < 0:
        raise ValueError(
            "coverage_report_path must identify a Pilot_Reports file: "
            f"{report_path!r}"
        )
    return report_path[marker_index:]


def _normalize_audit(source: dict, source_sha256: str) -> dict:
    source_rows = source["full_rows"]
    source_candidates = source["suggestion_members"]

    if len(source_rows) != 845:
        raise ValueError(f"expected 845 audited rows, got {len(source_rows)}")
    if len({(row["theme"], row["ticker"]) for row in source_rows}) != 845:
        raise ValueError("audited (theme, ticker) keys are not unique")
    if Counter(row["label"] for row in source_rows) != EXPECTED_LABEL_COUNTS:
        raise ValueError("audit label counts differ from the approved plan")
    if len(source_candidates) != 83:
        raise ValueError(f"expected 83 candidates, got {len(source_candidates)}")
    if (
        Counter(row["candidate_confidence"] for row in source_candidates)
        != EXPECTED_CONFIDENCE_COUNTS
    ):
        raise ValueError("candidate confidence counts differ from the approved plan")

    existing_memberships = []
    for source_row in source_rows:
        row = dict(source_row)
        row["coverage_report_path"] = _repo_relative_report_path(
            row["coverage_report_path"]
        )
        if row["label"] not in KEEP_LABELS:
            action = "remove_label"
        elif row["theme"] in LEGACY_REPLACED_THEMES:
            action = "replace_legacy_theme"
        else:
            action = "keep"
        row["canonical_action"] = action
        row["canonical_reason"] = _canonical_reason_for_existing(row, action)
        existing_memberships.append(row)

    candidate_memberships = []
    for source_row in source_candidates:
        row = dict(source_row)
        if row["candidate_confidence"] in PUBLISH_CONFIDENCE:
            action = "publish"
            reason = f"候選信心「{row['candidate_confidence']}」達發布門檻"
        else:
            action = "defer"
            reason = f"候選信心「{row['candidate_confidence']}」未達發布門檻"
        row["canonical_action"] = action
        row["canonical_reason"] = reason
        row["review_date"] = source["metadata"]["review_date"]
        candidate_memberships.append(row)

    existing_action_counts = Counter(
        row["canonical_action"] for row in existing_memberships
    )
    candidate_action_counts = Counter(
        row["canonical_action"] for row in candidate_memberships
    )
    if existing_action_counts != {
        "keep": 569,
        "remove_label": 270,
        "replace_legacy_theme": 6,
    }:
        raise ValueError(f"unexpected existing disposition counts: {existing_action_counts}")
    if candidate_action_counts != {"publish": 60, "defer": 23}:
        raise ValueError(f"unexpected candidate disposition counts: {candidate_action_counts}")

    canonical_themes = {
        row["theme"] for row in existing_memberships if row["canonical_action"] == "keep"
    } | {
        row["theme"]
        for row in candidate_memberships
        if row["canonical_action"] == "publish"
    }
    if len(canonical_themes) != 41:
        raise ValueError(f"expected 41 canonical themes, got {len(canonical_themes)}")

    return {
        "schema_version": 1,
        "metadata": {
            "audit_review_date": source["metadata"]["review_date"],
            "knowledge_as_of": source["metadata"]["knowledge_as_of"],
            "source_sha256": source_sha256,
            "source_metadata": source["metadata"],
            "source_membership_count": len(existing_memberships),
            "canonical_existing_membership_count": existing_action_counts["keep"],
            "source_candidate_count": len(candidate_memberships),
            "published_candidate_count": candidate_action_counts["publish"],
            "canonical_membership_count": (
                existing_action_counts["keep"] + candidate_action_counts["publish"]
            ),
            "canonical_theme_count": len(canonical_themes),
            "candidate_role_policy": (
                "related（audit 未提供 supply-chain role，避免臆測上中下游）"
            ),
        },
        "existing_memberships": existing_memberships,
        "candidate_memberships": candidate_memberships,
        "suggested_themes": source["suggestions"],
        "drift_rows": source["drift_rows"],
        "system_findings": source["system_findings"],
    }


def _page_members(page_path: Path) -> dict[str, dict[str, str]]:
    if not page_path.exists():
        return {}
    members: dict[str, dict[str, str]] = {}
    current_role = None
    for line in page_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            header = line[3:].split(" (", 1)[0].strip()
            current_role = ROLE_BY_HEADER.get(header)
            continue
        match = MEMBER_PATTERN.match(line)
        if not match:
            continue
        if current_role is None:
            raise ValueError(f"{page_path}: member line outside a recognized role section")
        ticker, company, _ = match.groups()
        if ticker in members:
            raise ValueError(f"{page_path}: duplicate ticker {ticker}")
        members[ticker] = {"company": company, "role": current_role}
    return members


def _exclusion_line(tickers: set[str]) -> str:
    if not tickers:
        return "**人工排除:** （無）"
    return "**人工排除:** " + " ".join(f"[[{ticker}]]" for ticker in sorted(tickers))


def _render_static_page(
    theme: str,
    description: str,
    rows: list[dict[str, str]],
    *,
    related_line: str | None = None,
    exclusion_line: str | None = None,
) -> str:
    by_role: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        by_role[row["role"]].append(row)

    lines = [
        f"# {theme}",
        "",
        f"> {description}" if description else ">",
        "",
        f"**涵蓋公司數:** {len(rows)}",
        "",
    ]
    if related_line:
        lines.extend([related_line, ""])
    if exclusion_line:
        lines.extend([exclusion_line, ""])
    lines.extend(["---", ""])

    for role, header in ROLE_ORDER:
        role_rows = sorted(by_role.get(role, []), key=lambda item: item["ticker"])
        if not role_rows:
            continue
        lines.extend([f"## {header} ({len(role_rows)})", ""])
        for row in role_rows:
            annotation = row.get("annotation")
            suffix = f" ({annotation})" if annotation else ""
            lines.append(f"- **{row['ticker']} {row['company']}**{suffix}")
        lines.append("")
    return "\n".join(lines)


def _write_snapshot(snapshot: dict) -> None:
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _reconcile_pages(snapshot: dict) -> None:
    build_themes = _load_build_themes()
    derived_by_theme = build_themes.scan_wikilinks()

    existing_by_theme: dict[str, list[dict]] = defaultdict(list)
    for row in snapshot["existing_memberships"]:
        existing_by_theme[row["theme"]].append(row)

    candidates_by_theme: dict[str, list[dict]] = defaultdict(list)
    for row in snapshot["candidate_memberships"]:
        candidates_by_theme[row["theme"]].append(row)

    suggestion_by_theme = {
        suggestion["theme"]: suggestion for suggestion in snapshot["suggested_themes"]
    }

    canonical_themes: set[str] = set()
    for theme, audit_rows in sorted(existing_by_theme.items()):
        canonical_rows = [
            row for row in audit_rows if row["canonical_action"] == "keep"
        ]
        if not canonical_rows:
            continue
        canonical_themes.add(theme)
        safe_name = build_themes.safe_theme_filename(theme)
        page_path = THEMES_DIR / f"{safe_name}.md"
        canonical_by_ticker = {row["ticker"]: row for row in canonical_rows}
        related_line = build_themes.extract_related_line(str(page_path))

        if theme in build_themes.THEME_DEFINITIONS:
            current_members = _page_members(page_path)
            derived_by_ticker = {
                row["ticker"]: row for row in derived_by_theme.get(theme, [])
            }
            excluded_tickers = (
                set(current_members) - set(canonical_by_ticker)
            ) | (
                set(derived_by_ticker) - set(canonical_by_ticker)
            ) | {
                row["ticker"]
                for row in audit_rows
                if row["canonical_action"] != "keep"
            }
            exclusion_line = _exclusion_line(excluded_tickers)
            manual_by_role: dict[str, list[tuple[str, str]]] = defaultdict(list)
            for ticker, row in sorted(canonical_by_ticker.items()):
                derived = derived_by_ticker.get(ticker)
                if derived is not None and derived["role"] == row["db_role"]:
                    continue
                manual_by_role[row["db_role"]].append(
                    (ticker, f"- **{ticker} {row['company_name']}** (人工)")
                )
            page = build_themes.build_theme_page(
                theme,
                build_themes.THEME_DEFINITIONS[theme],
                derived_by_theme,
                existing_related_line=related_line,
                manual_by_role=dict(manual_by_role),
                exclude_line=exclusion_line,
            )
            if page is None:
                raise ValueError(f"{theme}: canonical page unexpectedly empty")
        else:
            if page_path.exists():
                description_line = page_path.read_text(encoding="utf-8").splitlines()[2]
                if description_line.startswith(">"):
                    description = description_line[1:].lstrip()
                    if description == ">":
                        description = ""
                else:
                    description = description_line
            else:
                description = "2026-07-26 完整題材稽核保留集合"
            page = _render_static_page(
                theme,
                description,
                [
                    {
                        "ticker": row["ticker"],
                        "company": row["company_name"],
                        "role": row["db_role"],
                        "annotation": "稽核保留",
                    }
                    for row in canonical_rows
                ],
                related_line=related_line,
            )
        page_path.write_text(page, encoding="utf-8")

    for theme, candidate_rows in sorted(candidates_by_theme.items()):
        published_rows = [
            row for row in candidate_rows if row["canonical_action"] == "publish"
        ]
        if not published_rows:
            continue
        canonical_themes.add(theme)
        suggestion = suggestion_by_theme[theme]
        page_path = THEMES_DIR / f"{build_themes.safe_theme_filename(theme)}.md"
        page = _render_static_page(
            theme,
            suggestion["why_now"],
            [
                {
                    "ticker": row["ticker"],
                    "company": row["company"],
                    "role": "related",
                    "annotation": f"稽核候選：{row['candidate_confidence']}",
                }
                for row in published_rows
            ],
        )
        page_path.write_text(page, encoding="utf-8")

    for retired_theme in RETIRED_THEMES:
        retired_path = THEMES_DIR / f"{build_themes.safe_theme_filename(retired_theme)}.md"
        if retired_path.exists():
            retired_path.unlink()

    published_pages = {
        path.stem for path in THEMES_DIR.glob("*.md") if path.name != "README.md"
    }
    expected_pages = {
        build_themes.safe_theme_filename(theme) for theme in canonical_themes
    }
    if published_pages != expected_pages:
        extras = sorted(published_pages - expected_pages)
        missing = sorted(expected_pages - published_pages)
        raise ValueError(f"theme page drift remains: extras={extras}, missing={missing}")

    page_counts = build_themes.collect_theme_page_counts()
    index = build_themes.build_index(page_counts)
    (THEMES_DIR / "README.md").write_text(index, encoding="utf-8")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(
            "usage: python3 scripts/apply_theme_audit_snapshot.py "
            "/path/to/theme_audit_final_data.json"
        )
    source_path = Path(sys.argv[1]).resolve()
    source_sha256 = _source_sha256(source_path)
    if source_sha256 != EXPECTED_SOURCE_SHA256:
        raise ValueError(
            f"unexpected audit source SHA-256: {source_sha256}; "
            f"expected {EXPECTED_SOURCE_SHA256}"
        )

    source = json.loads(source_path.read_text(encoding="utf-8"))
    snapshot = _normalize_audit(source, source_sha256)
    _write_snapshot(snapshot)
    _reconcile_pages(snapshot)
    print(
        "Published canonical theme data: "
        f"{snapshot['metadata']['canonical_theme_count']} themes, "
        f"{snapshot['metadata']['canonical_membership_count']} memberships"
    )


if __name__ == "__main__":
    main()
