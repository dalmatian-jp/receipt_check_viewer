# viewer

`title` 単位で sentence を一覧し、sentence にカーソルを合わせると `llm_json` を整形表示するローカル閲覧アプリです。
表示対象は `llm_json` が空でないデータのみに限定しています。

## 仕様
- データソース
  - `data/llm_requests_var_prompt_all_sentence.csv`
  - `data/df_sent_kasan_masked.csv`
  - `data/shirobon_ika_r06_note_notification_items.csv`
  - `data/shirobon_ika_r06_structured_processed_with_hierarchy.csv`
- 紐付けキー
  - `llm_requests_var_prompt_all_sentence.sentence`
  - `df_sent_kasan_masked.sentence_kasan_masked`
- 画面
  - `/` : chapter / part / section 階層つき title 一覧（検索あり）
  - `/title/<title>` : title 配下 sentence 一覧（source_span ハイライト + hover で condition 表示 + result 折りたたみ）
  - `/sentence/<sentence_id>` : sentence 詳細
  - `/sentences` : 全 sentence 一覧

## Docker で起動
```bash
cd /Users/takami.soshi/Documents/GitHub/receipt_check/viewer
docker compose up --build
```

起動後: [http://localhost:8000](http://localhost:8000)
`data/` はイメージに同梱されます。

## ローカル確認（Docker なし）
```bash
cd /Users/takami.soshi/Documents/GitHub/receipt_check/viewer
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py --check
python app.py --host 0.0.0.0 --port 8000
```

## データ最小化
```bash
cd /Users/takami.soshi/Documents/GitHub/receipt_check/viewer
python3 slim_data.py
```

`viewer/data/` 内の CSV を、アプリが実際に読む列と行だけに絞ります。

## 環境変数（任意）
- `LLM_CSV_PATH`
- `DF_SENT_PATH`
- `NOTE_NOTIFICATION_CSV_PATH`
- `HIERARCHY_CSV_PATH`

未指定時は `viewer/data/` 配下の CSV を読みます。
