<p align="center">
  <img src="assets/logo.svg" width="112" height="112" alt="Study Buddy icon">
</p>

<h1 align="center">Study Buddy</h1>

<p align="center">
  <a href="#key-features">Features</a> ·
  <a href="#installation-windows--macos">Install</a> ·
  <a href="#usage">Usage</a> ·
  <a href="#adapting-for-your-own-sources">Adapt</a> ·
  <a href="#privacy--local-data-storage">Privacy</a> ·
  <a href="#development--testing">Development</a> ·
  <a href="#license">License</a>
</p>

A 100% local, zero-hallucination **RAG MCP Server + Antigravity Plugin** for studying from official PDF textbooks, analyzing wrong exam answers, and tracking recurring weak spots.

> **Originally built for Anadolu University AÖF:**  
> Study Buddy's PDF parser, Turkish text normalization, and skill prompts are tailored out of the box for official **Anadolu University AÖF** unit PDFs (mixed 1/2-column layouts, InDesign soft-hyphen artifacts, printed vs. PDF page offsets, and `✓` definition callout boxes). Because the architecture is modular, you can easily adapt it to your own university's textbooks, exam prep materials, or language — see [Adapting for Your Own Sources](#adapting-for-your-own-sources) below.

## Key Features

- **Zero-Hallucination Retrieval:** Hybrid Dense (`fastembed` / `intfloat/multilingual-e5-large`) + SQLite `FTS5` BM25 search with Reciprocal Rank Fusion (RRF) across **all indexed units** of a course, guarded by a strict confidence gate (`FOUND` / `LOW_CONFIDENCE` / `NO_INDEXED_COURSE`).
- **AÖF-Aware PDF Ingestion:** Preserves 2-column reading order, `✓` callout boxes, heading hierarchy across page breaks, and printed book page numbers vs. 1-indexed PDF pages while skipping bibliographies and figure captions.
- **Offline Side-Pane PDF Viewer (MCP App):** Renders the exact cited textbook page via PyMuPDF with automatic yellow quote highlighting, page navigation, and zoom controls — zero Node.js required at runtime.
- **Silent Mistake & Weak-Spot Tracker:** Logs every analyzed wrong answer in SQLite and flags recurring weaknesses (default: `>= 2` mistakes on the same topic or `>= 3` in the same unit).

## Prerequisites

- [uv](https://docs.astral.sh/uv/) (Python 3.12+ is managed automatically via `.python-version`)
- [Antigravity](https://antigravity.google/) (or any MCP-compatible agent client)

## Installation (Windows & macOS)

### Antigravity (Recommended)

#### Option A — Antigravity CLI

```bash
agy plugin install https://github.com/oxitorenk/study-buddy
```

Then run a one-time dependency sync inside the installed plugin directory so the first MCP startup does not time out while downloading packages:

```bash
uv --directory ~/.gemini/config/plugins/study-buddy sync
```

#### Option B — Manual Git Clone

```bash
git clone https://github.com/oxitorenk/study-buddy ~/.gemini/config/plugins/study-buddy
cd ~/.gemini/config/plugins/study-buddy
uv sync
```

Antigravity automatically discovers any plugin under `~/.gemini/config/plugins/<name>/` containing a `plugin.json`.

### Other MCP Clients (Claude Code, Claude Desktop, Cursor, Codex)

The core MCP server (`study-buddy-mcp`) uses standard MCP stdio transport, and the skills under `skills/` follow the standard `SKILL.md` format:

```json
{
  "mcpServers": {
    "study-buddy": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/study-buddy", "study-buddy-mcp"],
      "env": {
        "STUDY_BUDDY_DATA_DIR": "/path/to/study-buddy/data"
      }
    }
  }
}
```

> **Note:** Auto-discovery via `plugin.json` and the integrated side-pane PDF viewer (`aux_pane` MCP App entrypoint) are Antigravity-specific. Other MCP clients still get all indexing, hybrid search, mistake tracking tools, and clickable `file://` PDF page links.

## Usage

Study Buddy exposes three slash-command skills:

- **`/study-buddy-index`** — Index or overwrite a single unit PDF (requires course name + unit name + 1 PDF).
  ```text
  /study-buddy-index Course: Görsel Estetik, Unit: Bölüm 1  [attach 1 PDF]
  ```
- **`/study-buddy-help`** — Analyze a single wrong-answer question screenshot strictly against your indexed textbooks, open the highlighted page in the side pane, and silently log the mistake.
  ```text
  /study-buddy-help Course: Görsel Estetik  [attach 1 single-question screenshot]
  ```
- **`/study-buddy`** — View your progress report and recurring weak spots, or ask free-form concept questions grounded in your indexed PDFs.
  ```text
  /study-buddy Show my weak topics for Görsel Estetik
  ```

## Adapting for Your Own Sources

Because Study Buddy was designed specifically around **Anadolu University AÖF** textbooks, here is where the AÖF- and Turkish-specific logic lives so you can customize it for any other curriculum, textbook publisher, or language:

1. **PDF Layout & Section Rules ([`src/study_buddy_mcp/ingestion/pdf_parser.py`](src/study_buddy_mcp/ingestion/pdf_parser.py))**
   - Margin bands (`y1 < 0.085 * H` for running headers, `y0 > 0.915 * H` for printed page numbers).
   - Section/mode regexes (`Kaynakça`, `Resim X.Y`, `öğrenme çıktıları ve bölüm özeti`, `neler öğrendik?`, `yanıt anahtarı`).
   - Replace or relax these patterns to match your own textbook layout (e.g., `References`, `Figure X.Y`, `Chapter Summary`, `Answer Key`).
2. **Language Normalization ([`src/study_buddy_mcp/ingestion/turkish_text.py`](src/study_buddy_mcp/ingestion/turkish_text.py))**
   - Handles Turkish `İ/ı/I` lowercasing, diacritic folding, and InDesign soft-hyphen cleanup.
   - For non-Turkish textbooks, the Unicode `NFC` + hyphen-rejoin + FTS5 sanitizer works out of the box, or you can swap the folding table for another language.
3. **Skill Prompts & Output Language ([`skills/`](skills/))**
   - Edit `skills/study-buddy-index/SKILL.md`, `skills/study-buddy-help/SKILL.md`, and `skills/study-buddy/SKILL.md` to change the response language (currently Turkish), answer structure, or citation style.
4. **Embedding Model & Thresholds ([`src/study_buddy_mcp/config.py`](src/study_buddy_mcp/config.py))**
   - Override defaults via environment variables in `mcp_config.json` without editing code:
     - `STUDY_BUDDY_EMBEDDING_MODEL` (default: `intfloat/multilingual-e5-large`)
     - `STUDY_BUDDY_EMBEDDING_DIM` (default: `1024`)
     - `STUDY_BUDDY_DENSE_FOUND_THRESHOLD` (default: `0.78`)
     - `STUDY_BUDDY_DENSE_LOW_THRESHOLD` (default: `0.65`)
     - `STUDY_BUDDY_REPEAT_TOPIC_THRESHOLD` (default: `2`)
     - `STUDY_BUDDY_REPEAT_UNIT_THRESHOLD` (default: `3`)

## Privacy & Local Data Storage

All indexed PDFs, embeddings, and mistake logs stay **100% local** on your machine under `${PLUGIN_DATA}` (`STUDY_BUDDY_DATA_DIR`, falling back to `./data` during local development). Updating the plugin never deletes your PDFs or SQLite database (`study_buddy.db`), and `data/` is strictly git-ignored.

## Development & Testing

### Python Environment & Test Suite

```bash
# Install runtime + dev dependencies
uv sync

# Run the full test suite (unit, integration, viewer, and E2E tests)
uv run pytest

# Run a specific test module
uv run pytest tests/test_hybrid_search.py
```

### Running the MCP Server Locally

```bash
uv run study-buddy-mcp
```

All server logs are written strictly to `stderr` so `stdio` JSON-RPC frames on `stdout` remain clean.

### Rebuilding the Side-Pane PDF Viewer UI

End users do not need Node.js because the compiled single-file bundle (`src/study_buddy_mcp/viewer/app.html`) is committed to the repository. If you modify `src/study_buddy_mcp/viewer/ui_src/viewer.ts` or `template.html`, rebuild it with:

```bash
npm --prefix src/study_buddy_mcp/viewer/ui_src install
npm --prefix src/study_buddy_mcp/viewer/ui_src run build
```

## License

[MIT](LICENSE)
