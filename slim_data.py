from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pandas as pd

LLM_FILENAME = "llm_requests_var_prompt_all_sentence.csv"
DF_SENT_FILENAME = "df_sent_kasan_masked.csv"
NOTE_FILENAME = "shirobon_ika_r06_note_notification_items.csv"
HIERARCHY_FILENAME = "shirobon_ika_r06_structured_processed_with_hierarchy.csv"


def normalize_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() == "nan" else text


def normalize_columns(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    for column in columns:
        df[column] = df[column].map(normalize_text)
    return df


def replace_csv(path: Path, df: pd.DataFrame) -> None:
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    df.to_csv(tmp_path, index=False)
    tmp_path.replace(path)


def format_bytes(size: int) -> str:
    units = ["B", "KiB", "MiB", "GiB"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def slim_data(data_dir: Path) -> None:
    llm_path = data_dir / LLM_FILENAME
    df_sent_path = data_dir / DF_SENT_FILENAME
    note_path = data_dir / NOTE_FILENAME
    hierarchy_path = data_dir / HIERARCHY_FILENAME

    for path in [llm_path, df_sent_path, note_path, hierarchy_path]:
        if not path.exists():
            raise FileNotFoundError(f"Required CSV not found: {path}")

    before_sizes = {
        path.name: path.stat().st_size
        for path in [llm_path, df_sent_path, note_path, hierarchy_path]
    }

    llm_df = pd.read_csv(llm_path, usecols=["sentence", "llm_json", "llm_error"], dtype=str).fillna("")
    llm_df = normalize_columns(llm_df, ["sentence", "llm_json", "llm_error"])
    llm_df = llm_df[(llm_df["sentence"] != "") & (llm_df["llm_json"] != "")]

    sent_df = pd.read_csv(
        df_sent_path,
        usecols=["title", "text_clean", "sentence_kasan_masked"],
        dtype=str,
    ).fillna("")
    sent_df = normalize_columns(sent_df, ["title", "text_clean", "sentence_kasan_masked"])
    sent_df = sent_df[(sent_df["title"] != "") & (sent_df["sentence_kasan_masked"] != "")]
    sent_df = sent_df[sent_df["sentence_kasan_masked"].isin(set(llm_df["sentence"]))]
    sent_df = sent_df.drop_duplicates(subset=["title", "sentence_kasan_masked"], keep="first")

    used_sentences = set(sent_df["sentence_kasan_masked"])
    used_titles = set(sent_df["title"])

    llm_df = llm_df[llm_df["sentence"].isin(used_sentences)]

    note_df = pd.read_csv(
        note_path,
        usecols=["url", "source_path", "title", "label", "text"],
        dtype=str,
    ).fillna("")
    note_df = normalize_columns(note_df, ["url", "source_path", "title", "label", "text"])
    note_df["label"] = note_df["label"].str.lower()
    note_df = note_df[
        (note_df["title"] != "")
        & (note_df["text"] != "")
        & (note_df["label"].isin(["note", "notification"]))
        & (note_df["title"].isin(used_titles))
    ]
    note_df = note_df.drop_duplicates(subset=["title", "label", "text"], keep="first")

    hierarchy_columns = [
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
    ]
    hierarchy_df = pd.read_csv(hierarchy_path, usecols=hierarchy_columns, dtype=str).fillna("")
    hierarchy_df = normalize_columns(hierarchy_df, hierarchy_columns)
    hierarchy_df = hierarchy_df[(hierarchy_df["title"] != "") & (hierarchy_df["title"].isin(used_titles))]
    hierarchy_df = hierarchy_df.drop_duplicates(subset=["title"], keep="first")

    replace_csv(llm_path, llm_df)
    replace_csv(df_sent_path, sent_df)
    replace_csv(note_path, note_df)
    replace_csv(hierarchy_path, hierarchy_df)

    after_paths = [llm_path, df_sent_path, note_path, hierarchy_path]
    after_sizes = {path.name: path.stat().st_size for path in after_paths}
    row_counts = {
        llm_path.name: len(llm_df),
        df_sent_path.name: len(sent_df),
        note_path.name: len(note_df),
        hierarchy_path.name: len(hierarchy_df),
    }

    for name in [LLM_FILENAME, DF_SENT_FILENAME, NOTE_FILENAME, HIERARCHY_FILENAME]:
        before_size = before_sizes[name]
        after_size = after_sizes[name]
        saved_size = before_size - after_size
        print(
            f"{name}: {row_counts[name]:,} rows, "
            f"{format_bytes(before_size)} -> {format_bytes(after_size)} "
            f"(saved {format_bytes(saved_size)})"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Reduce viewer/data CSVs to the subset used by the app.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(__file__).resolve().parent / "data",
        help="Directory containing the viewer CSV files.",
    )
    args = parser.parse_args()
    slim_data(args.data_dir.resolve())


if __name__ == "__main__":
    main()
