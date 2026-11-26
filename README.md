<h1 align="center">doudou-doc-skill</h1>

<p align="center">
  <b>English</b> | <a href="README_ZH.md">简体中文</a>
</p>

<p align="center">
  Document-to-Markdown and offline OCR skill powered by <a href="https://github.com/undsky/undsky-docker-anydoc">undsky-docker-anydoc</a> (@firecrawl/anydoc + PaddleOCR 3.7).<br>
  Supports <b>Word (<code>doc</code>/<code>docx</code>/<code>odt</code>/<code>rtf</code>)</b>, <b>PPT (<code>ppt</code>/<code>pptx</code>/<code>odp</code>)</b>, <b>Spreadsheets (<code>xlsx</code>/<code>ods</code>/<code>csv</code>)</b>, <b><code>PDF</code></b>, <b><code>EPUB</code></b>, and <b>Images (<code>jpg</code>/<code>png</code>/<code>webp</code>/<code>tiff</code>, etc.)</b> with smart routing, automatic OCR fallback for scanned PDFs, and support for <b>local files, batch directories, remote URLs, and container <code>/data</code> paths</b>.
</p>

<p align="center">
  <img src="./assets/cover.png" alt="doudou-doc-skill Banner" width="100%" />
</p>

---

## 📑 Table of Contents

- [📖 Skill User Guide](#-skill-user-guide)
  - [1. Installation](#1-installation)
  - [2. Start the Backend Service](#2-start-the-backend-service)
  - [3. Usage](#3-usage)
- [⚙️ API Configuration](#️-api-configuration)
- [💬 Community & Support](#-community--support)
- [📄 License](#-license)

---

## 📖 Skill User Guide

This skill library serves as an **AI Agent assistant for document-to-Markdown conversion and offline OCR** (natively supports Antigravity, Claude Code, OpenCode, and other platforms), with zero external Python dependencies, connecting directly to the standalone `undsky-docker-anydoc` HTTP API.

---

### 1. Installation

Install in any target project root directory with one command:

```bash
npx skills add undsky/doudou-doc-skill --yes
```

---

### 2. Start the Backend Service

This skill connects to the standalone `undsky-docker-anydoc` Docker service (default `http://localhost:6091`, bundled with `@firecrawl/anydoc` and 52-language offline PaddleOCR 3.7 models — no n8n required).

Verify the service is ready with:

```bash
python3 scripts/anydoc.py --health
```

---

### 3. Usage

Simply instruct the AI in plain language to convert documents, process directories in batch, run OCR on images/scans, or parse remote URLs:

```text
Help me convert this Product Requirement Document to Markdown format: ./resources/data/prd.docx
```

Or batch convert all contracts, reports, and scanned PDFs in a directory into Markdown:

```text
Batch convert all documents and scans in this directory to Markdown: ./resources/data/contracts/
```

Or run fast offline OCR on an invoice or screenshot:

```text
Extract the text from this invoice image in fast mode: ./resources/data/invoice.png
```

Or parse a remote online document and extract the body text:

```text
Read this online technical whitepaper and extract Markdown text: https://example.com/whitepaper.pdf
```

---

## ⚙️ API Configuration

When running locally on the default port (`http://localhost:6091`) without authentication, **it works out of the box with zero configuration**.

To connect to a remote server or pass an API key, copy `.env.example` to `.env` in the skill directory or project root:

```ini
# undsky-docker-anydoc service URL (default: http://localhost:6091)
ANYDOC_API_URL=http://localhost:6091

# Optional API key (only required when API_KEY is set on the server)
ANYDOC_API_KEY=
```

---

## 💬 Community & Support

|               Official Account               |             QQ Group (1095058701)             |
| :------------------------------------------: | :-------------------------------------------: |
| ![Official Account](https://cdn.undsky.com/img/gh.jpg) | ![QQ Group](https://cdn.undsky.com/img/qqqun.jpg) |

---

## 📄 License

This project is licensed under the [CC BY-NC 4.0](LICENSE) License.

- Free for personal use, learning, research, and non-commercial projects.
- When publishing derivative works publicly, please attribute the source.
- Commercial use requires separate authorization; please contact the author.
