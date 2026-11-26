<h1 align="center">doudou-doc-skill</h1>

<p align="center">
  <a href="README.md">English</a> | <b>简体中文</b>
</p>

<p align="center">
  基于 <a href="https://github.com/undsky/undsky-docker-anydoc">undsky-docker-anydoc</a>（@firecrawl/anydoc + PaddleOCR 3.7）的文档转 Markdown 与离线 OCR 技能。<br>
  支持 <b>Word (<code>doc</code>/<code>docx</code>/<code>odt</code>/<code>rtf</code>)</b>、<b>PPT (<code>ppt</code>/<code>pptx</code>/<code>odp</code>)</b>、<b>表格 (<code>xlsx</code>/<code>ods</code>/<code>csv</code>)</b>、<b><code>PDF</code></b>、<b><code>EPUB</code></b> 与 <b>图片 (<code>jpg</code>/<code>png</code>/<code>webp</code>/<code>tiff</code> 等)</b>，自动分流与扫描件 OCR 回退，支持<b>本地文件、目录批量、远程 URL 与容器 <code>/data</code> 路径</b>。
</p>

<p align="center">
  <img src="./assets/cover.png" alt="doudou-doc-skill Banner" width="100%" />
</p>

---

## 📑 目录导航

- [📖 技能使用指南](#-技能使用指南)
  - [一、安装](#一安装)
  - [二、启动后端服务](#二启动后端服务)
  - [三、使用](#三使用)
- [⚙️ 接口配置](#️-接口配置)
- [💬 交流与支持](#-交流与支持)
- [📄 许可证](#-许可证)

---

## 📖 技能使用指南

本技能库作为 **AI Agent 的文档转 Markdown 与离线文字识别助手**（原生支持 Antigravity、Claude Code、OpenCode 等平台），零外部 Python 依赖，直接对接独立部署的 `undsky-docker-anydoc` HTTP API。

---

### 一、安装

在任何目标工程根目录下，通过命令行一键安装：

```bash
npx skills add undsky/doudou-doc-skill --yes
```

---

### 二、启动后端服务

本技能基于独立的 `undsky-docker-anydoc` Docker 服务运行（默认监听 `http://localhost:6091`，内置 `@firecrawl/anydoc` 与 52 语种离线 PaddleOCR 3.7 模型，完全不依赖 n8n）。

启动服务后可通过以下命令探活验证：

```bash
python3 scripts/anydoc.py --health
```

---

### 三、使用

直接用自然语言告诉 AI 需要转换的文档、扫描件或图片路径即可：

```text
帮我把这份产品需求文档转成 Markdown 格式：./resources/data/prd.docx
```

或者批量将目录中的所有合同、报表与扫描件提取为 Markdown：

```text
将这个目录下的所有文档和扫描件批量转换为 Markdown：./resources/data/contracts/
```

或者对发票、截图进行极速离线 OCR 文字识别：

```text
用极速模式识别这张发票图片里的文字：./resources/data/invoice.png
```

或者解析远程在线文档并提取正文：

```text
读取这个在线技术白皮书并提取 Markdown 正文：https://example.com/whitepaper.pdf
```

---

## ⚙️ 接口配置

如使用本机默认端口（`http://localhost:6091`）且未开启服务端鉴权，**无需任何配置即可开箱即用**。

如需连接远程地址或启用鉴权，将 `.env.example` 复制为 `.env` 放到技能目录或项目根目录下：

```ini
# undsky-docker-anydoc 服务地址（默认 http://localhost:6091）
ANYDOC_API_URL=http://localhost:6091

# 可选鉴权密钥（仅在服务端设置了 API_KEY 时填写；留空表示免鉴权）
ANYDOC_API_KEY=
```

---

## 💬 交流与支持

|                    公众号                    |              QQ群（1095058701）               |
| :------------------------------------------: | :-------------------------------------------: |
| ![公众号](https://cdn.undsky.com/img/gh.jpg) | ![QQ群](https://cdn.undsky.com/img/qqqun.jpg) |

---

## 📄 许可证

本项目采用 [CC BY-NC 4.0](LICENSE) 许可证。

- 个人使用、学习、研究与非商业项目可以直接使用。
- 公开发布衍生作品时，请注明来源。
- 商业用途需要单独授权，请联系作者。
