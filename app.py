from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pandas as pd
from flask import Flask, abort, render_template, request

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
DEFAULT_LLM_PATH = DATA_DIR / "llm_requests_var_prompt_all_sentence.csv"
DEFAULT_DF_SENT_PATH = DATA_DIR / "df_sent_kasan_masked.csv"
DEFAULT_NOTE_NOTIFICATION_PATH = DATA_DIR / "shirobon_ika_r06_note_notification_items.csv"
DEFAULT_HIERARCHY_PATH = DATA_DIR / "shirobon_ika_r06_structured_processed_with_hierarchy.csv"
SHIROBON_BASE_URL = "https://shirobon.net/medicalfee/latest/"
ELLIPSIS_TOKEN_RE = re.compile(r"(?:\.\.\.|…|⋯)+")
WHITESPACE_RE = re.compile(r"\s+")
LABEL_NUMBER_RE = re.compile(r"第\s*([0-9]+)")
CODE_TOKEN_RE = re.compile(r"[A-Z]+|\d+")
ELLIPSIS_WILDCARD_MAX = 240
UNCATEGORIZED_LABEL = "未分類"

app = Flask(__name__)


def _csv_paths() -> tuple[Path, Path, Path, Path]:
    llm_path = Path(os.getenv("LLM_CSV_PATH", str(DEFAULT_LLM_PATH)))
    df_sent_path = Path(os.getenv("DF_SENT_PATH", str(DEFAULT_DF_SENT_PATH)))
    note_notification_path = Path(
        os.getenv("NOTE_NOTIFICATION_CSV_PATH", str(DEFAULT_NOTE_NOTIFICATION_PATH))
    )
    hierarchy_path = Path(os.getenv("HIERARCHY_CSV_PATH", str(DEFAULT_HIERARCHY_PATH)))
    return llm_path, df_sent_path, note_notification_path, hierarchy_path


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() == "nan" else text


def _resolve_source_href(url: str, source_path: str) -> str:
    normalized_url = _normalize_text(url)
    normalized_path = _normalize_text(source_path).lstrip("/")

    if normalized_url.startswith(("http://", "https://")):
        return normalized_url
    if normalized_path:
        return f"{SHIROBON_BASE_URL}{normalized_path}"
    if not normalized_url:
        return ""
    if normalized_url.startswith("/"):
        return f"https://shirobon.net{normalized_url}"
    return f"{SHIROBON_BASE_URL}{normalized_url}"


def _format_source_label(source_path: str, href: str) -> str:
    path_text = _normalize_text(source_path).strip("/")
    if not path_text:
        parsed_path = urlparse(href).path.strip("/")
        if parsed_path.startswith("medicalfee/latest/"):
            parsed_path = parsed_path.removeprefix("medicalfee/latest/")
        path_text = parsed_path

    if not path_text:
        return "白本の原文ページ"

    parts = path_text.split("/")
    if len(parts) > 4:
        parts = parts[:2] + ["..."] + parts[-2:]
    if parts and parts[-1].endswith(".html"):
        parts[-1] = parts[-1][:-5]

    return f"白本原文: {' / '.join(parts)}"


def _sanitize_condition(cond: Any) -> dict[str, str]:
    if not isinstance(cond, dict):
        return {
            "id": "",
            "type": "",
            "text": _normalize_text(cond),
            "note": "",
            "source_span": "",
        }
    return {
        "id": _normalize_text(cond.get("id", "")),
        "type": _normalize_text(cond.get("type", "")),
        "text": _normalize_text(cond.get("text", "")),
        "note": _normalize_text(cond.get("note", "")),
        "source_span": _normalize_text(cond.get("source_span", "")),
    }


def _sanitize_derived(item: Any) -> dict[str, str]:
    if not isinstance(item, dict):
        return {
            "id": "",
            "label": "",
            "logic": _normalize_text(item),
        }
    return {
        "id": _normalize_text(item.get("id", "")),
        "label": _normalize_text(item.get("label", "")),
        "logic": _normalize_text(item.get("logic", "")),
    }


def _sanitize_formulas(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {
            "scope": "",
            "eligibility": "",
            "frequency_limit": "",
        }
    return {
        "scope": _normalize_text(value.get("scope", "")),
        "eligibility": _normalize_text(value.get("eligibility", "")),
        "frequency_limit": _normalize_text(value.get("frequency_limit", "")),
    }


def _build_payload(raw_json: str, raw_error: str) -> dict[str, Any]:
    json_text = _normalize_text(raw_json)
    err_text = _normalize_text(raw_error)

    payload: dict[str, Any] = {
        "status": "empty_json",
        "error": err_text,
        "content": "(llm_json is empty)",
        "conditions": [],
        "derived": [],
        "formulas": {
            "scope": "",
            "eligibility": "",
            "frequency_limit": "",
        },
    }

    if not json_text:
        return payload

    try:
        parsed = json.loads(json_text)
    except json.JSONDecodeError:
        payload["status"] = "invalid_json"
        payload["content"] = json_text
        return payload

    payload["status"] = "ok"
    payload["content"] = json.dumps(parsed, ensure_ascii=False, indent=2)

    if isinstance(parsed, dict):
        raw_conditions = parsed.get("conditions", [])
        raw_derived = parsed.get("derived", [])
        raw_formulas = parsed.get("formulas", {})

        if isinstance(raw_conditions, list):
            payload["conditions"] = [_sanitize_condition(c) for c in raw_conditions]
        if isinstance(raw_derived, list):
            payload["derived"] = [_sanitize_derived(d) for d in raw_derived]
        payload["formulas"] = _sanitize_formulas(raw_formulas)

    return payload


def _make_sentence_id(title: str, sentence: str, used: dict[str, tuple[str, str]]) -> str:
    base = hashlib.sha1(f"{title}\n{sentence}".encode("utf-8")).hexdigest()[:16]
    sid = base
    i = 1
    while sid in used and used[sid] != (title, sentence):
        sid = f"{base}-{i}"
        i += 1
    used[sid] = (title, sentence)
    return sid


def _find_all_exact_spans(sentence: str, fragment: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start_at = 0
    while True:
        start = sentence.find(fragment, start_at)
        if start < 0:
            break
        end = start + len(fragment)
        spans.append((start, end))
        start_at = start + 1
    return spans


def _escape_with_flexible_spaces(text: str) -> str:
    parts = [p for p in WHITESPACE_RE.split(text) if p]
    if not parts:
        return ""
    return r"\s*".join(re.escape(part) for part in parts)


def _build_ellipsis_pattern(source_span: str) -> str:
    pattern_parts: list[str] = []
    cursor = 0
    for match in ELLIPSIS_TOKEN_RE.finditer(source_span):
        fixed_part = source_span[cursor:match.start()]
        escaped = _escape_with_flexible_spaces(fixed_part)
        if escaped:
            pattern_parts.append(escaped)
        pattern_parts.append(rf".{{0,{ELLIPSIS_WILDCARD_MAX}}}?")
        cursor = match.end()

    tail = source_span[cursor:]
    escaped_tail = _escape_with_flexible_spaces(tail)
    if escaped_tail:
        pattern_parts.append(escaped_tail)

    pattern = "".join(pattern_parts)
    wildcard_only = rf".{{0,{ELLIPSIS_WILDCARD_MAX}}}?"
    if not pattern or pattern == wildcard_only:
        return ""
    return pattern


def _find_source_spans(sentence: str, source_span: str) -> list[tuple[int, int]]:
    sentence = _normalize_text(sentence)
    source_span = _normalize_text(source_span)
    if not sentence or not source_span:
        return []

    exact_spans = _find_all_exact_spans(sentence, source_span)
    if exact_spans:
        return exact_spans

    if not ELLIPSIS_TOKEN_RE.search(source_span):
        return []

    pattern_text = _build_ellipsis_pattern(source_span)
    if not pattern_text:
        return []

    try:
        pattern = re.compile(pattern_text, flags=re.DOTALL)
    except re.error:
        return []

    spans: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for match in pattern.finditer(sentence):
        start, end = match.start(), match.end()
        if start >= end:
            continue
        span = (start, end)
        if span in seen:
            continue
        seen.add(span)
        spans.append(span)
    return spans


def _build_sentence_segments(sentence: str, payloads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sentence = _normalize_text(sentence)
    if not sentence:
        return [{"is_hit": False, "text": ""}]

    primary_conditions: list[dict[str, str]] = []
    for payload in payloads:
        conditions = payload.get("conditions", [])
        if conditions:
            primary_conditions = conditions
            break

    if not primary_conditions:
        return [{"is_hit": False, "text": sentence}]

    span_map: dict[tuple[int, int], list[dict[str, str]]] = {}
    for cond in primary_conditions:
        source_span = _normalize_text(cond.get("source_span", ""))
        if not source_span:
            continue
        for start, end in _find_source_spans(sentence, source_span):
            span_map.setdefault((start, end), []).append(cond)

    if not span_map:
        return [{"is_hit": False, "text": sentence}]

    interval_entries = [(start, end, conds) for (start, end), conds in span_map.items()]
    boundaries: set[int] = {0, len(sentence)}
    for start, end, _conds in interval_entries:
        boundaries.add(start)
        boundaries.add(end)

    ordered_boundaries = sorted(boundaries)

    def _condition_key(cond: dict[str, str]) -> tuple[str, str, str, str, str]:
        return (
            _normalize_text(cond.get("id", "")),
            _normalize_text(cond.get("type", "")),
            _normalize_text(cond.get("text", "")),
            _normalize_text(cond.get("note", "")),
            _normalize_text(cond.get("source_span", "")),
        )

    segments: list[dict[str, Any]] = []
    for idx in range(len(ordered_boundaries) - 1):
        start = ordered_boundaries[idx]
        end = ordered_boundaries[idx + 1]
        if start >= end:
            continue

        active_conditions: list[dict[str, str]] = []
        seen_condition_keys: set[tuple[str, str, str, str, str]] = set()

        for span_start, span_end, conds in interval_entries:
            if span_start < end and span_end > start:
                for cond in conds:
                    key = _condition_key(cond)
                    if key in seen_condition_keys:
                        continue
                    seen_condition_keys.add(key)
                    active_conditions.append(cond)

        text_part = sentence[start:end]
        if not active_conditions:
            segments.append({"is_hit": False, "text": text_part})
            continue

        tooltip_lines = []
        for cond in active_conditions:
            cond_id = cond.get("id", "") or "(no-id)"
            cond_type = cond.get("type", "") or "unknown"
            text = cond.get("text", "")
            note = cond.get("note", "")
            line = f"{cond_id} [{cond_type}] {text}"
            if note:
                line += f" | note: {note}"
            tooltip_lines.append(line)

        segments.append(
            {
                "is_hit": True,
                "text": text_part,
                "tooltip": "\n".join(tooltip_lines),
                "conditions": active_conditions,
            }
        )

    return segments


def _display_hierarchy_label(value: str) -> str:
    text = _normalize_text(value)
    return text or UNCATEGORIZED_LABEL


def _label_sort_key(label: str, fallback_text: str = "") -> tuple[int, int, str]:
    normalized = unicodedata.normalize("NFKC", _normalize_text(label or fallback_text))
    if not normalized:
        return (1, 10**9, "")

    match = LABEL_NUMBER_RE.search(normalized)
    if match:
        return (0, int(match.group(1)), normalized)
    return (1, 10**9, normalized)


def _code_sort_key(code: str, fallback_text: str = "") -> tuple[Any, ...]:
    normalized = unicodedata.normalize("NFKC", _normalize_text(code or fallback_text)).upper()
    if not normalized:
        return (1, ())

    parts: list[tuple[int, Any]] = []
    for token in CODE_TOKEN_RE.findall(normalized):
        if token.isdigit():
            parts.append((0, int(token)))
        else:
            parts.append((1, token))
    if not parts:
        parts.append((1, normalized))
    return (0, tuple(parts), normalized)


def _build_title_catalog(
    hierarchy_path: Path,
    title_counts: dict[str, int],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    hierarchy_df = pd.read_csv(
        hierarchy_path,
        usecols=[
            "chapter_label",
            "chapter_title",
            "part_label",
            "part_title",
            "section_label",
            "section_title",
            "item_code",
            "item_title",
            "title",
            "title_code",
        ],
        dtype=str,
    )
    hierarchy_df = hierarchy_df.fillna("")
    for col in [
        "chapter_label",
        "chapter_title",
        "part_label",
        "part_title",
        "section_label",
        "section_title",
        "item_code",
        "item_title",
        "title",
        "title_code",
    ]:
        hierarchy_df[col] = hierarchy_df[col].map(_normalize_text)
    hierarchy_df = hierarchy_df[hierarchy_df["title"] != ""]
    hierarchy_df = hierarchy_df.drop_duplicates(subset=["title"], keep="first")

    available_titles = set(title_counts.keys())
    seen_titles: set[str] = set()
    title_catalog: list[dict[str, Any]] = []
    title_hierarchy_map: dict[str, dict[str, Any]] = {}

    for row in hierarchy_df.itertuples(index=False):
        title = row.title
        if title not in available_titles or title in seen_titles:
            continue

        chapter_title = _normalize_text(row.chapter_title)
        part_title = _normalize_text(row.part_title)
        section_title = _normalize_text(row.section_title)
        chapter_label = _normalize_text(row.chapter_label) or chapter_title
        part_label = _normalize_text(row.part_label) or part_title
        section_label = _normalize_text(row.section_label) or section_title
        item_code = _normalize_text(row.item_code)
        title_code = _normalize_text(row.title_code)
        item_title = _normalize_text(row.item_title) or title
        breadcrumb_labels = [
            label for label in [chapter_title, part_title, section_title] if label
        ]

        title_catalog.append(
            {
                "title": title,
                "count": title_counts[title],
                "chapter_title": _display_hierarchy_label(chapter_title),
                "part_title": _display_hierarchy_label(part_title),
                "section_title": _display_hierarchy_label(section_title),
                "item_title": item_title,
                "sort_key": (
                    _label_sort_key(chapter_label, chapter_title),
                    _label_sort_key(part_label, part_title),
                    _label_sort_key(section_label, section_title),
                    _code_sort_key(item_code, item_title),
                    _code_sort_key(title_code, title),
                    unicodedata.normalize("NFKC", title),
                ),
                "search_text": "\n".join(
                    filter(
                        None,
                        [title, chapter_title, part_title, section_title, item_title],
                    )
                ).lower(),
            }
        )
        title_hierarchy_map[title] = {
            "breadcrumb_labels": breadcrumb_labels,
            "item_title": item_title,
        }
        seen_titles.add(title)

    uncategorized_titles = sorted(available_titles - seen_titles)
    for title in uncategorized_titles:
        title_catalog.append(
            {
                "title": title,
                "count": title_counts[title],
                "chapter_title": UNCATEGORIZED_LABEL,
                "part_title": UNCATEGORIZED_LABEL,
                "section_title": UNCATEGORIZED_LABEL,
                "item_title": title,
                "sort_key": (
                    (1, 10**9, UNCATEGORIZED_LABEL),
                    (1, 10**9, UNCATEGORIZED_LABEL),
                    (1, 10**9, UNCATEGORIZED_LABEL),
                    _code_sort_key("", title),
                    _code_sort_key("", title),
                    unicodedata.normalize("NFKC", title),
                ),
                "search_text": title.lower(),
            }
        )
        title_hierarchy_map[title] = {
            "breadcrumb_labels": [],
            "item_title": title,
        }

    title_catalog.sort(key=lambda row: row["sort_key"])
    return title_catalog, title_hierarchy_map


def _group_title_rows(title_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chapters: list[dict[str, Any]] = []
    current_chapter = None
    current_part = None
    current_section = None
    chapter_node: dict[str, Any] | None = None
    part_node: dict[str, Any] | None = None
    section_node: dict[str, Any] | None = None

    for row in title_rows:
        chapter_name = row["chapter_title"]
        part_name = row["part_title"]
        section_name = row["section_title"]
        sentence_count = row["count"]

        if chapter_name != current_chapter:
            chapter_node = {
                "name": chapter_name,
                "title_total": 0,
                "sentence_total": 0,
                "parts": [],
            }
            chapters.append(chapter_node)
            current_chapter = chapter_name
            current_part = None
            current_section = None

        if part_name != current_part:
            part_node = {
                "name": part_name,
                "title_total": 0,
                "sentence_total": 0,
                "sections": [],
            }
            chapter_node["parts"].append(part_node)
            current_part = part_name
            current_section = None

        if section_name != current_section:
            section_node = {
                "name": section_name,
                "title_total": 0,
                "sentence_total": 0,
                "title_rows": [],
            }
            part_node["sections"].append(section_node)
            current_section = section_name

        section_node["title_rows"].append(row)
        section_node["title_total"] += 1
        section_node["sentence_total"] += sentence_count
        part_node["title_total"] += 1
        part_node["sentence_total"] += sentence_count
        chapter_node["title_total"] += 1
        chapter_node["sentence_total"] += sentence_count

    return chapters


@lru_cache(maxsize=1)
def load_data() -> dict[str, Any]:
    llm_path, df_sent_path, note_notification_path, hierarchy_path = _csv_paths()

    if not llm_path.exists():
        raise FileNotFoundError(f"LLM CSV not found: {llm_path}")
    if not df_sent_path.exists():
        raise FileNotFoundError(f"df_sent CSV not found: {df_sent_path}")
    if not note_notification_path.exists():
        raise FileNotFoundError(f"note/notification CSV not found: {note_notification_path}")
    if not hierarchy_path.exists():
        raise FileNotFoundError(f"hierarchy CSV not found: {hierarchy_path}")

    llm_df = pd.read_csv(llm_path, usecols=["sentence", "llm_json", "llm_error"], dtype=str)
    llm_df = llm_df.fillna("")
    llm_df["sentence"] = llm_df["sentence"].map(_normalize_text)
    llm_df["llm_json"] = llm_df["llm_json"].map(_normalize_text)
    llm_df = llm_df[(llm_df["sentence"] != "") & (llm_df["llm_json"] != "")]

    llm_map: dict[str, list[dict[str, Any]]] = {}
    for row in llm_df.itertuples(index=False):
        sentence = _normalize_text(row.sentence)
        payload = _build_payload(row.llm_json, row.llm_error)
        llm_map.setdefault(sentence, []).append(payload)

    note_notification_df = pd.read_csv(
        note_notification_path,
        usecols=["url", "source_path", "title", "label", "text"],
        dtype=str,
    )
    note_notification_df = note_notification_df.fillna("")
    note_notification_df["url"] = note_notification_df["url"].map(_normalize_text)
    note_notification_df["source_path"] = note_notification_df["source_path"].map(_normalize_text)
    note_notification_df["title"] = note_notification_df["title"].map(_normalize_text)
    note_notification_df["label"] = note_notification_df["label"].map(
        lambda value: _normalize_text(value).lower()
    )
    note_notification_df["text"] = note_notification_df["text"].map(_normalize_text)
    note_notification_df = note_notification_df[
        (note_notification_df["title"] != "")
        & (note_notification_df["text"] != "")
        & (note_notification_df["label"].isin(["note", "notification"]))
    ]

    title_original_texts: dict[str, dict[str, list[str]]] = {}
    title_source_links: dict[str, dict[str, str]] = {}
    seen_title_original_texts: dict[str, dict[str, set[str]]] = {}

    for row in note_notification_df.itertuples(index=False):
        url = row.url
        source_path = row.source_path
        title = row.title
        label = row.label
        text = row.text

        if title not in title_source_links:
            href = _resolve_source_href(url, source_path)
            if href:
                title_source_links[title] = {
                    "href": href,
                    "label": _format_source_label(source_path, href),
                }

        label_map = title_original_texts.setdefault(title, {"note": [], "notification": []})
        seen_map = seen_title_original_texts.setdefault(
            title,
            {"note": set(), "notification": set()},
        )

        if text in seen_map[label]:
            continue
        seen_map[label].add(text)
        label_map[label].append(text)

    sent_df = pd.read_csv(
        df_sent_path,
        usecols=["title", "text_clean", "sentence_kasan_masked"],
        dtype=str,
    )
    sent_df = sent_df.fillna("")
    sent_df["title"] = sent_df["title"].map(_normalize_text)
    sent_df["original_sentence"] = sent_df["text_clean"].map(_normalize_text)
    sent_df["llm_sentence"] = sent_df["sentence_kasan_masked"].map(_normalize_text)
    sent_df = sent_df[(sent_df["title"] != "") & (sent_df["llm_sentence"] != "")]
    sent_df["source_order"] = sent_df.index
    sent_df = sent_df[sent_df["llm_sentence"].isin(set(llm_map.keys()))]
    sent_df = sent_df[["title", "original_sentence", "llm_sentence", "source_order"]].drop_duplicates(
        subset=["title", "llm_sentence"], keep="first"
    )
    sent_df = sent_df.sort_values(["title", "source_order"], kind="stable")

    used_ids: dict[str, tuple[str, str]] = {}
    sentence_details: dict[str, dict[str, Any]] = {}
    title_to_sentence_items: dict[str, list[dict[str, Any]]] = {}
    all_sentence_items: list[dict[str, Any]] = []

    for row in sent_df.itertuples(index=False):
        title = row.title
        original_sentence = row.original_sentence
        sentence = row.llm_sentence
        sentence_id = _make_sentence_id(title, sentence, used_ids)
        payloads = llm_map.get(sentence, [])

        detail = {
            "sentence_id": sentence_id,
            "title": title,
            "original_sentence": original_sentence,
            "sentence": sentence,
            "payloads": payloads,
        }
        sentence_details[sentence_id] = detail

        sentence_item = {
            "sentence_id": sentence_id,
            "title": title,
            "original_sentence": original_sentence,
            "sentence": sentence,
            "result_count": len(payloads),
            "has_result": len(payloads) > 0,
            "results": payloads,
            "sentence_segments": _build_sentence_segments(sentence, payloads),
        }

        title_to_sentence_items.setdefault(title, []).append(sentence_item)
        all_sentence_items.append(sentence_item)

    title_counts = {title: len(items) for title, items in title_to_sentence_items.items()}
    title_catalog, title_hierarchy_map = _build_title_catalog(hierarchy_path, title_counts)
    titles = [row["title"] for row in title_catalog]
    total_sentences = sum(title_counts.values())

    return {
        "llm_path": llm_path,
        "df_sent_path": df_sent_path,
        "note_notification_path": note_notification_path,
        "hierarchy_path": hierarchy_path,
        "llm_map": llm_map,
        "sentence_details": sentence_details,
        "title_to_sentence_items": title_to_sentence_items,
        "all_sentence_items": all_sentence_items,
        "title_counts": title_counts,
        "title_catalog": title_catalog,
        "title_hierarchy_map": title_hierarchy_map,
        "title_original_texts": title_original_texts,
        "title_source_links": title_source_links,
        "total_sentences": total_sentences,
        "titles": titles,
    }


@app.route("/")
def index() -> str:
    data = load_data()
    query = _normalize_text(request.args.get("q", ""))
    normalized_query = query.lower()

    title_rows = data["title_catalog"]
    if normalized_query:
        title_rows = [row for row in title_rows if normalized_query in row["search_text"]]
    title_groups = _group_title_rows(title_rows)
    visible_sentence_total = sum(row["count"] for row in title_rows)

    return render_template(
        "index.html",
        query=query,
        title_groups=title_groups,
        total_titles=len(data["titles"]),
        visible_titles=len(title_rows),
        total_sentences=data["total_sentences"],
        visible_sentences=visible_sentence_total,
    )


@app.route("/title/<path:title_name>")
def title_page(title_name: str) -> str:
    data = load_data()

    if title_name not in data["title_to_sentence_items"]:
        abort(404)

    items = data["title_to_sentence_items"][title_name]
    original_texts = data["title_original_texts"].get(
        title_name, {"note": [], "notification": []}
    )
    source_link = data["title_source_links"].get(title_name)
    title_hierarchy = data["title_hierarchy_map"].get(title_name)

    return render_template(
        "title.html",
        title_name=title_name,
        sentence_count=len(items),
        items=items,
        title_hierarchy=title_hierarchy,
        title_notes=original_texts["note"],
        title_notifications=original_texts["notification"],
        title_source_link=source_link,
    )


@app.route("/sentences")
def all_sentences_page() -> str:
    data = load_data()
    query = _normalize_text(request.args.get("q", ""))

    items = data["all_sentence_items"]
    if query:
        items = [
            item
            for item in items
            if query in item["title"]
            or query in item["sentence"]
            or query in item["original_sentence"]
        ]

    return render_template(
        "all_sentences.html",
        query=query,
        items=items,
        total_sentences=len(data["all_sentence_items"]),
        visible_sentences=len(items),
    )


@app.route("/sentence/<sentence_id>")
def sentence_page(sentence_id: str) -> str:
    data = load_data()
    detail = data["sentence_details"].get(sentence_id)
    if detail is None:
        abort(404)

    segments = _build_sentence_segments(detail["sentence"], detail["payloads"])

    return render_template(
        "sentence.html",
        title_name=detail["title"],
        sentence_id=detail["sentence_id"],
        original_sentence=detail["original_sentence"],
        sentence_text=detail["sentence"],
        sentence_segments=segments,
        payloads=detail["payloads"],
        payload_count=len(detail["payloads"]),
    )


def run_check() -> None:
    data = load_data()
    print(f"LLM CSV: {data['llm_path']}")
    print(f"DF CSV : {data['df_sent_path']}")
    print(f"NOTE CSV: {data['note_notification_path']}")
    print(f"HIER CSV: {data['hierarchy_path']}")
    print(f"titles : {len(data['titles']):,}")
    print(f"sentences(mapped): {data['total_sentences']:,}")
    print(f"sentences(with llm payload): {len(data['llm_map']):,}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Title-based LLM JSON viewer")
    parser.add_argument("--check", action="store_true", help="Only validate/load CSVs and print summary")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    if args.check:
        run_check()
    else:
        app.run(host=args.host, port=args.port, debug=False)
