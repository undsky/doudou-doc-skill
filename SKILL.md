---
name: doudou-doc
description: 文档转 Markdown 与离线 OCR 识别。基于独立部署的 undsky-docker-anydoc（@firecrawl/anydoc + PaddleOCR 3.7）HTTP 服务，支持 Word（doc/docx/odt/rtf）、PPT（ppt/pptx/odp）、表格（xlsx/ods/csv）、PDF、EPUB 及常见图片（jpg/png/bmp/webp/tiff 等）。默认通过智能解析接口自动分流：有文字层的文档走 anydoc（纯 Rust ~50ms）并支持结构化文档块导出；图片及扫描件/乱码 PDF 自动回退离线 PaddleOCR（内置 52 种语言）。当用户提供本地文件、目录、远程 URL 或容器 `/data/...` 路径，希望提取正文、转成 Markdown、识别扫描件/图片文字、抽取表格或批量解析文档时使用此技能。用户未指定文件或目录时，默认处理项目根目录下 `resources/data/` 里的文件。
---

# doudou-doc：文档转 Markdown 与离线 OCR

使用 `scripts/anydoc.py` 调用独立部署的 `undsky-docker-anydoc` 服务，将本地文件、整个目录、远程 URL 或容器挂载路径（`/data/...`）转换为 Markdown、纯文本或结构化 JSON。

## 核心约定

- **脚本路径**：`scripts/anydoc.py`（位于本技能目录下，零外部依赖，仅用 Python 3 标准库）。
- **执行命令**：使用 `python3 <技能目录>/scripts/anydoc.py` 执行。
- **输出分离**：**正文走 stdout**（或由 `-o` 写入文件），**统计与诊断走 stderr**，可通过管道 `|` 直接拿到干净的 Markdown 或纯文本。
- **智能分流**：默认调用 `POST /api/v1/parse`，Office / CSV / EPUB / RTF / 文本 PDF 走 **anydoc**（~50ms），图片与扫描件 / 乱码 PDF 自动走 **离线 PaddleOCR 3.7**（内置 52 种语言）。

---

## 第零步：确定要处理的文件

| 用户需求 | 处理方式 |
|---|---|
| **指定了本地文件或远程 URL** | 直接处理（本地文件采用流式上传） |
| **指定了容器 `/data/...` 路径** | 自动以容器内路径模式发送，跳过 HTTP 上传（适合超大文件） |
| **指定了目录** | 直接把目录传给脚本，按当前接口模式自动扫描支持的文件批量处理（加 `-r` 递归子目录） |
| **未指定具体文件**（如“把这些合同转一下”） | **默认扫描项目根目录下的 `resources/data/`** |

> [!NOTE]
> 项目根目录规则：从当前工作目录向上查找，遇到 `.agents` / `.claude` / `.git` 即可认作项目根目录。

脚本一次可以接多个输入，目录、文件、URL、容器 `/data/...` 路径混着给也行 —— 省去循环调用，还能一次拿到总的成败统计：

```bash
python3 scripts/anydoc.py ./合同/ report.docx invoice.png https://example.com/paper.pdf -o resources/doc/
```

---

## 第一步：参数选择

```bash
python3 scripts/anydoc.py <文件/目录/URL或/data路径...> [参数...]
```

### 接口模式与诊断

| 参数 | 说明与适用场景 |
|---|---|
| `--api parse`（默认） | 调用 `POST /api/v1/parse`：自动按文件魔数分流——文档优先走 anydoc，图片直走 PaddleOCR，扫描件/空提取/乱码 PDF 自动回退 PaddleOCR。可用 `--engine auto\|anydoc\|paddleocr` 覆盖路由 |
| `--api document` | 调用 `POST /api/v1/document`：纯 anydoc 转换；遇扫描件/图片默认报 `415`，传 `--fallback-ocr` 可按需回退 PaddleOCR |
| `--api ocr` | 调用 `POST /api/v1/ocr`：纯 PaddleOCR 3.x 离线识别（支持图片与多页 PDF；可传 `--try-anydoc-for-pdf` 先试文本提取） |
| `--health` | 调用 `GET /health`：检查 anydoc 与 PaddleOCR 版本、缓存槽位、离线语言数（无需传文件） |
| `--formats` | 调用 `GET /formats`：查看支持的文档格式、别名与 OCR 图片格式 |
| `--languages` | 调用 `GET /languages`：查看 52 种内置离线 PaddleOCR 语言清单 |

### 常用参数表

| 参数 | 常用值 | 说明与使用建议 |
|---|---|---|
| `-o` / `--output` | 路径字符串 | 产物保存路径（见下方「产物存哪里」）。**多个输入时必须指向目录**（结尾加 `/`），否则脚本会拒绝 |
| `--max-chars` / `-m` | `0`（默认） / `50000` | 截断上限，`0` 不截断。**大文件建议传**：超大 CSV/PDF 直接塞进对话容易爆上下文 |
| `--no-content` | 标志位 | 不要正文，只输出字数与统计元信息（先探大小再决定是否读全文） |
| `--format` / `-f` | 留空（默认） / `csv` / `docx` … | 显式指定 anydoc 输入格式。**留空最好**，见下方「format 别乱填」 |
| `--output-format` | `markdown`（默认） / `txt` / `json` | 客户端输出格式与批量落盘扩展名（`.md` / `.txt` / `.json`） |
| `--structured` | 标志位 | 走 anydoc 时附带结构化文档块 `structured_document`（配合 `--json` 查看 `blocks`/`assets`） |
| `--include-assets-base64` | 标志位 | 在 `structured_document.assets` 中附带嵌入资源 Base64（自动开启 `--structured`） |
| `--fallback-ocr` | 标志位 | 仅 `--api document`：遇扫描件 / 不支持格式 / 乱码时自动降级 PaddleOCR |
| `--lang` / `-l` | `ch`（默认） / `en` / `japan` / `chinese_cht` | PaddleOCR 识别语言（支持 `zh`→`ch`、`ja`→`japan` 等别名，内置 52 种离线语言） |
| `--fast` / `--no-fast` | 标志位 | `--fast` 关闭方向分类与去扭曲三项预处理，**截图/正扫件提速 2 倍以上**；`--no-fast` 强制开启完整预处理 |
| `--min-score` | `0.0`-`1.0` | PaddleOCR 置信度过滤阈值 |
| `--include-polys` | 标志位 | 在 OCR 结果中附带文本框多边形坐标 `poly`（配合 `--json` 查看） |
| `-r` / `--recursive` | 标志位 | 目录输入时递归子目录（默认只扫一层） |
| `--json` | 标志位 | 打印服务端原始完整响应 JSON |

### 进阶参数表

| 参数 | 说明与适用场景 |
|---|---|
| `--doc-orientation` / `--no-doc-orientation` | 显式开关整页 90/180/270° 旋转纠正（`use_doc_orientation_classify`） |
| `--doc-unwarping` / `--no-doc-unwarping` | 显式开关拍歪/弯曲纸张去扭曲 UVDoc（`use_doc_unwarping`） |
| `--textline-orientation` / `--no-textline-orientation` | 显式开关单行倒置纠正（`use_textline_orientation`） |
| `--no-detect-garbled` | 关闭 anydoc 的 `U+FFFD` 乱码自动检测 |
| `--no-pages` | 仅 `--api ocr`：省略逐页明细 `page_results` |
| `--try-anydoc-for-pdf` | 仅 `--api ocr`：对 PDF 先尝试 anydoc 提取文字，失败再走 OCR |
| `--local-path` | 强制将输入作为容器内 `/data/...` 路径发送，跳过本机上传 |
| `--save-output` | 同时让服务端把产物持久落盘到容器 `/data/` 目录 |
| `--base` | 覆盖服务根地址（默认 `http://localhost:6091`） |
| `--api-key` / `--key` / `-k` | 可选鉴权密钥（走 `Authorization: Bearer`；服务端未设置 `API_KEY` 时无需传） |
| `--timeout` | 客户端超时秒数（默认 `600`） |

### 支持的格式

- **文档（anydoc）**：`doc` `docx` `odt` `rtf` `ppt` `pptx` `odp` `xlsx` `ods` `csv` `pdf` `epub`（及 `xls` `xlsm` `xlsb` `docm` `dotx` `pps` `ppsx` `pptm` `pot` 等别名）
- **图片与扫描件（PaddleOCR）**：`jpg` `jpeg` `png` `bmp` `gif` `tif` `tiff` `webp` `pdf`

目录扫描会按当前模式自动筛选扩展名：`--api parse` 同时扫描文档与图片；`--api document` 只扫文档；`--api ocr` 只扫图片与 PDF。

### format 别乱填

文档格式默认按**文件内容魔数**判定，比扩展名可靠。只有两种情况需要显式传 `--format`：
1. **CSV** 没有二进制文件签名：本地 `a.csv` 能自动识别，但**走 URL 且地址里不带 `.csv`**（如 `?export=1`）时必须传 `--format csv`。
2. 扩展名与真实格式不一致的文件。

填错不会报错而可能静默产出乱码表格，拿不准就留空。

---

## 第二步：产物存哪里

| 场景 | 规则与说明 |
|---|---|
| **默认情况**（用户未明确指定输出路径） | 默认保存到项目根目录下的 `resources/doc/` 目录（如 `resources/doc/合同.md`）。执行前告知用户将写入该位置。 |
| **指定路径** | 用户明确指定了保存路径，传入 `-o out/demo.md`，脚本会自动创建父目录。 |
| **批量** | `-o` 指向**目录**（结尾加 `/`），产物按原文件名命名（`report.docx` → `report.md`，`--output-format txt` → `.txt`，`--json` → `.json`）。 |
| **仅查看 / 不存文件** | 用户明确表示「不用存」或「看看内容」，**不传 `-o`**，正文直接输出到 stdout。多个输入时以 `<!-- ===== 文件名 ===== -->` 分隔。 |

---

## 前置配置：服务地址与可选鉴权

按 **命令行参数 > 环境变量 > `.env` 文件 > 内置默认值** 取值。`.env` 查找顺序为：优先技能目录（`scripts/` 的上一级），其次依次向上查找最多 3 级父目录（如项目根目录）。

| 配置项 | `.env` / 环境变量名 | 命令行 | 默认值 / 必需性 |
|---|---|---|---|
| 服务地址 | `ANYDOC_API_URL` | `--base` | 默认 `http://localhost:6091` |
| 鉴权密钥 | `ANYDOC_API_KEY` | `--api-key` / `-k` | **可选**，仅服务端设置 `API_KEY` 时必填 |

> [!TIP]
> 单文件上传上限由 `undsky-docker-anydoc` 服务端 `MAX_UPLOAD_MB` 控制（默认 **100MB**，可配置最高 2048MB），脚本采用流式 multipart 上传不占双倍内存；超大文件还可放入容器挂载目录 `./data` 后直接传 `/data/文件名` 免上传处理。

---

## 常用命令示例

```bash
# 1. 智能解析单个文档或扫描件 PDF，正文直接查看
python3 scripts/anydoc.py resources/data/报告.pdf

# 2. 转换 Word 并存成 .md
python3 scripts/anydoc.py resources/data/报告.docx -o resources/doc/报告.md

# 3. 整个目录批量解析（Office / PDF / 图片混排均可），递归子目录
python3 scripts/anydoc.py resources/data/ -r -o resources/doc/

# 4. 远程 URL 或容器 /data 路径
python3 scripts/anydoc.py https://example.com/paper.pdf -o resources/doc/paper.md
python3 scripts/anydoc.py /data/large_manual.pdf -o resources/doc/large_manual.md

# 5. 图片或正扫件极速 OCR（提速 2 倍以上），输出纯文本
python3 scripts/anydoc.py resources/data/invoice.png --api ocr --fast -l ch --output-format txt

# 6. 纯 anydoc 导出结构化文档块（blocks / assets）
python3 scripts/anydoc.py resources/data/报告.docx --api document --structured --json -o resources/doc/报告.json

# 7. 大文件封顶 5 万字，或仅探字数不要正文
python3 scripts/anydoc.py resources/data/big.csv --max-chars 50000 -o resources/doc/big.md
python3 scripts/anydoc.py resources/data/huge.pdf --no-content

# 8. URL 不带扩展名的 CSV，显式指定 format
python3 scripts/anydoc.py "https://api.example.com/export?id=1" --format csv

# 9. 服务探活与查看支持格式 / 离线语言
python3 scripts/anydoc.py --health
python3 scripts/anydoc.py --formats
python3 scripts/anydoc.py --languages
```

---

## 耗时与排查

- **启动检查**：首次调用或怀疑服务未起时，先运行 `python3 scripts/anydoc.py --health` 确认服务在线及 anydoc / PaddleOCR 状态。
- **耗时预期**：有文字层文档走 anydoc 仅需约 50ms~300ms；图片与多页扫描件 PDF 走 CPU PaddleOCR 耗时随页数增加，截图/正扫件建议传 `--fast` 提速 2 倍以上。
- **`chars` 为全文长度**：开启 `--max-chars` 截断时，`chars` 仍表示截断前的总字符数，stderr 报告会明确提示。
- **常见报错排查**（错误响应均带 `stage`）：
  - `连不上 Anydoc 服务`：确认 `undsky-docker-anydoc` 容器已启动，检查 `.env` / 环境变量 `ANYDOC_API_URL` 或用 `--base` 指定。
  - `auth` / HTTP 401：服务端设置了 `API_KEY`，请在 `.env` 配置 `ANYDOC_API_KEY` 或通过 `--api-key` 传入。
  - `validate` / HTTP 400、413：参数非法或文件超过服务端 `MAX_UPLOAD_MB`（大文件可改用 `/data/...` 容器路径）。
  - `download`：远程 URL 容器内不可达或需要登录。
  - `needs_ocr` / `unsupported` / `garbled`：使用 `--api document` 时遇到扫描件、图片或无 ToUnicode 映射的乱码 PDF —— 改用默认 `--api parse`、`--api ocr` 或加 `--fallback-ocr` 即可自动走 PaddleOCR。
  - `encrypted` / `convert`：文档加密受密码保护或已损坏。
- **批量退出码**：批量中有任何一个失败即退出码 `1`，stderr 末尾汇总「共 N 个，失败 M 个」；已成功的产物均已落盘，无需重跑整批。
