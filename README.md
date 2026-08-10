# AI PRD/BRD Analyzer

A document intelligence pipeline for Arabic requirements documents. It reads
PDF and DOCX files page by page with a vision-language model, reconstructs the
text, tables and workflow diagrams they contain, and exposes the result through
a Streamlit interface for summarising, questioning and comparing documents.

The user interface and the model prompts are written in Arabic, because the
tool targets Arabic Business Requirements Documents. Everything else — code,
tests and documentation — is in English.

## Overview

```mermaid
flowchart TB
    START([Start]) --> IMG[Render document pages to images]

    IMG --> TXT[Extract text and tables]
    IMG --> FLW[Extract workflow diagrams]

    TXT --> ORG[Normalise and unify content]
    FLW --> ORG

    ORG --> REQ{User request}

    REQ --> SUM[Executive summary]
    REQ --> BOT[Interactive document chat]
    REQ --> DIF[Difference report between two versions]

    SUM --> END([End])
    BOT --> END
    DIF --> END

    classDef terminal fill:#e6f2e0,stroke:#4e9a3f,stroke-width:2px,color:#2f5c22
    classDef process fill:#e6e4dc,stroke:#8c8579,stroke-width:1.5px,color:#3d3a33
    classDef extract fill:#cfe3f7,stroke:#2e7ebb,stroke-width:2px,color:#1f5c99
    classDef decision fill:#fdecd6,stroke:#e08b2a,stroke-width:2px,color:#b5651d

    class START,END terminal
    class IMG,ORG process
    class TXT,FLW,SUM,BOT,DIF extract
    class REQ decision

    %% Mid grey reads against both the light and the dark GitHub theme;
    %% a near-black stroke disappears entirely on the dark one.
    linkStyle default stroke:#8A8A8A,stroke-width:2px
```

## Features

- **Page-accurate extraction.** Each page is rendered to an image and read by a
  vision-language model, so scanned pages, embedded pictures and complex table
  layouts are handled the same way as native text.
- **Diagram reading with majority voting.** Workflow diagrams are re-read
  several times and the nodes and edges are decided by vote, which suppresses
  one-off misreadings.
- **Verbatim correction.** Extracted words are checked against the PDF's own
  text layer, so the model cannot silently paraphrase the source.
- **Table repair.** Transposed field/value cards, cards whose field names were
  dropped, and cards split across a page boundary are detected and restored.
- **Workflow validation.** Extracted diagrams are scored on connectivity,
  start-to-end reachability and absence of closed cycles.
- **Document comparison.** Two documents can be diffed into an inventory of
  added, removed, renumbered and modified workflow steps.
- **Content-addressed caching.** Results are cached against the file contents,
  the prompts, the model settings and the source code, so nothing is re-billed
  unless something that affects the output actually changed.

## Requirements

- Python 3.12+
- An [OpenRouter](https://openrouter.ai) API key
- [LibreOffice](https://www.libreoffice.org/download/) — only for DOCX input.
  PDF input needs nothing extra. Set `SOFFICE_PATH` if it is installed
  somewhere the app cannot find on its own.

## Installation

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

pip install -r requirements.txt
```

## Configuration

Copy `.env.example` to `.env` and set your key:

```bash
cp .env.example .env
```

| Variable | Default | Purpose |
|----------|---------|---------|
| `OPENROUTER_API_KEY` | — | **Required.** OpenRouter API key. |
| `MODEL_NAME` | `qwen/qwen3-vl-235b-a22b-instruct` | Vision-language model. |
| `DPI` | `200` | Page render resolution. Higher is sharper and slower. |
| `MAX_WORKERS` | `5` | Pages extracted in parallel. |
| `API_MAX_CONCURRENCY` | `5` | Ceiling on simultaneous API requests. |
| `DIAGRAM_REFINE_RUNS` | `5` | Re-reads per diagram for the majority vote. |
| `TEMPERATURE` | `0` | Sampling temperature for page reads. |
| `DIAGRAM_TEMPERATURE` | `0` | Sampling temperature for diagram re-reads. |
| `REQUEST_TIMEOUT_SECONDS` | `120` | Per-request timeout. |
| `MAX_RETRIES` | `3` | Retries on transient API failures. |
| `JSON_RETRIES` | `2` | Retries when the model returns unparseable JSON. |
| `EMPTY_PAGE_RETRIES` | `2` | Sequential retries for pages that came back empty. |
| `MAX_CHAT_HISTORY_MESSAGES` | `12` | Chat turns kept in context. |
| `WORKSPACE_RETENTION_DAYS` | `30` | Age at which rendered pages, crops and uploads are swept at startup. `0` disables the sweep. |
| `SOFFICE_PATH` | — | Explicit path to the LibreOffice `soffice` binary. Only needed when it is not on `PATH` or in a standard install location. |

## Usage

```bash
streamlit run app.py
```

On Windows, `run.bat` starts the app on port 8503 against the project's virtual
environment, checking first that the environment and `.env` exist.

Upload a PDF or DOCX in the sidebar and choose a mode:

- **Analyse a document** — extract, then summarise or ask questions about it.
- **Compare two documents** — extract both and produce a difference report.

## Testing

```bash
pytest
```

## How it works

```
PDF / DOCX
    │
    ├─ DOCX ──> LibreOffice (headless) ──> PDF
    │
    ├─ render pages to PNG at DPI, extract the native text layer,
    │  and pull out embedded diagram pictures
    │
    ├─ read pages in parallel with the vision-language model
    │     └─ retry failed pages, then pages that came back empty
    │        but whose image still shows ink
    │
    ├─ re-read diagrams several times and resolve by majority vote
    │
    ├─ document-level repair
    │     ├─ correct wording against the native text layer
    │     ├─ drop headers/footers repeated across pages
    │     ├─ un-transpose field/value tables
    │     ├─ restore cards whose field names were dropped
    │     └─ merge cards split across a page boundary
    │
    ├─ validate workflow topology and score each diagram
    │
    └─ cache the result, unless the extraction was incomplete
```

An incomplete extraction is deliberately never cached, so the affected pages
are retried on the next run instead of being frozen in a bad state.

## Project structure

| Path | Responsibility |
|------|----------------|
| `app.py` | Streamlit interface: upload, analyse, chat, summarise, compare. |
| `config.py` | Settings and environment loading. |
| `document_processing_pipeline.py` | Orchestrates extraction and document-level repair. |
| `services/qwen_vl_service.py` | API transport: requests, retries, JSON recovery. |
| `services/document_page_renderer.py` | PDF/DOCX to page images, text and diagram pictures. |
| `services/document_ai_services.py` | Summarising, chat and comparison. |
| `services/document_diff.py` | Workflow step inventory between two documents. |
| `services/diagram_region.py` | Locates the diagram region and prepares crops. |
| `validators/workflow_topology_validator.py` | Workflow topology checks and scoring. |
| `storage/unified_document_store.py` | Builds the model context from a document. |
| `storage/document_cache.py` | Content-addressed extraction cache. |
| `models/document_entities.py` | Dataclasses for the document model. |
| `utils/` | JSON recovery, Arabic normalisation, logging. |
| `prompts/` | Prompt templates sent to the model. |

## Notes

- `output/`, `temp/`, `uploads/` and `cache/` hold processed document data and
  are excluded from version control.
- On startup the app sweeps `output/`, `temp/` and `uploads/` of anything older
  than `WORKSPACE_RETENTION_DAYS`. `cache/` is never swept: it is small, and
  discarding it means paying for extraction again.
- DOCX conversion shells out to headless LibreOffice, each run using a private
  user profile so concurrent conversions do not fight over a shared lock.
  `packages.txt` installs it on hosts that read that file, such as Streamlit
  Community Cloud.
