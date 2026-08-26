# doudou-doc-skill

文档转 Markdown 技能（Office / 电子书 / PDF → Markdown）。

## 功能特性

- **格式覆盖**：文字处理（`doc` `docx` `odt` `rtf`）、演示（`ppt` `pptx` `odp`）、
  表格（`xlsx` `ods` `csv`）、`pdf`、`epub`。`xls` `docm` `ppsx` 这类别名自动归一。
- **三种输入**：本地文件上传（multipart/form-data）、远程 URL、目录批量（可递归）。
  一次可混着给多个输入。
- **零外部依赖**：纯 Python 3 标准库，无需 `pip install` 任何第三方包。
- **跨平台与编码防护**：针对 Windows 控制台默认 GBK 进行了标准流 UTF-8 重置，杜绝中文乱码。
- **输出分离**：正文走 stdout（或 `-o` 落盘），统计与诊断走 stderr，可直接管道取用。
- **快**：纯 CPU 解析，不联网不加载模型。小文件约 51ms，1.8M / 5 万行 CSV 约 292ms。

## 不做 OCR

按有没有文字层分工：正常导出的 docx / pptx / xlsx / pdf / epub 走这里；
**扫描件、拍照文档、纯图片 PDF、图片本身走 PaddleOCR**（`/webhook/paddleocr`）。

后者在这里会以 `stage: unsupported`（HTTP 415）或 `stage: garbled` 退出，
脚本会直接提示改走 PaddleOCR。另外 HTTP 200 也可能是空产物 —— anydoc 对残缺文档
「尽量恢复」，转不出内容照样成功退出，所以要看 `empty` 字段。

## 目录结构

```
doudou-doc-skill/
├── .env                  # 唯一的配置文件（不进版本库，照下方「配置说明」新建）
├── .env.example          # 配置模板
├── .gitignore            # Git 忽略规则
├── README.md             # 项目说明
├── SKILL.md              # Agent 技能定义与提示词指引
└── scripts/
    ├── anydoc.py         # 核心转换脚本
    ├── doc.py            # anydoc.py 的同名入口
    └── test_anydoc.py    # 单元测试
```

## 快速使用

```bash
# 1. 转单个文档，正文直接打到屏幕
python scripts/anydoc.py report.docx

# 2. 存成 .md
python scripts/anydoc.py report.docx -o resources/doc/report.md

# 3. 整个目录批量转（-o 指向目录）
python scripts/anydoc.py ./合同/ -o resources/doc/

# 4. 远程 URL
python scripts/anydoc.py https://example.com/paper.pdf -o paper.md

# 5. 大文件封顶 5 万字，免得爆模型上下文
python scripts/anydoc.py big.csv --max-chars 50000

# 6. 只要落盘路径和字数，不要正文
python scripts/anydoc.py huge.pdf --no-content
```

## 配置说明

配置写在**技能目录下的 `.env`**（就是本文件旁边那个），或系统环境变量里。
`.env` 不进版本库，新克隆的仓库里没有，照 `.env.example` 新建：

```ini
DOUDOU_DOC_URL=http://localhost:5678
DOUDOU_DOC_KEY=<uuid>
```

优先级：命令行 `--base` / `--key` > 环境变量 > 技能目录的 `.env`。
只读这一个 `.env`，不会向上找项目根 —— 在哪个目录下跑都读同一份配置。

```bash
# 命令行直接传，不写 .env
python scripts/anydoc.py report.docx --key <uuid> -o report.md
```

### 鉴权（用户标识）

`DOUDOU_DOC_KEY` 是调用方的用户标识（uuid）。脚本把它放在 `X-Uuid` 请求头里发出去，
后端工作流拿它去问 `[Tool] 用户鉴权 (User Auth)` 子工作流，后者再查豆豆平台的
`/ai/n8n/check`。原先的 `Authorization: Bearer <token>` 契约已停用。

**这个标识当前是必填的** —— 后端鉴权子工作流里的 `[测试] 始终返回成功` 节点是关着的：

| 请求形态 | 响应 |
|---|---|
| 不带任何标识 | HTTP 400 `stage: auth`「缺少 uuid / key 参数」 |
| 带无效 uuid | HTTP 401 `stage: auth`「用户不存在，无权访问」 |
| 带有效 uuid | 过鉴权，进转换流程 |

值填纯 uuid，脚本会自动剥掉 `Bearer ` 前缀（n8n 凭据导出的值自带那个前缀）。
被拒时报错里会带上本次用的标识（已打码）和它的来源，便于判断是取错了值还是这个 uuid 无权限。

### 服务地址

`http://localhost:5678` 和 `https://n8n.undsky.com` 是**两台不同的 n8n 实例**，
不是同一台的内外网地址 —— 本地建好的 webhook 打到公网那台会回 404 not registered。
所以默认值写死 localhost，别想当然换成公网域名。

## 后端接口

对接 `POST /webhook/document-markdown`（工作流「文档转换 API (anydoc)」），
实际转换由子工作流「[Tool] 文档转 Markdown (anydoc)」完成，**它必须保持激活**。

转出的 `.md` 一律保留在容器 `/data/documents/`（宿主 `./docker/data/documents/`），
响应里的 `markdown_path` / `host_path` 指向它。临时上传的源文件会自动清理。

**上传上限当前配置 100MB**，超过改用 URL 形态。超限时后端不回 413 而是干等到超时，
日志里也不留痕，所以传大文件前先自己看一眼大小。真要抬上限得同步调大
`N8N_PAYLOAD_SIZE_MAX`（单位 MB）和 nginx 的 `client_max_body_size`。

## 测试

```bash
python scripts/test_anydoc.py -v
```

24 项单元测试，覆盖鉴权头构造、`Bearer` 前缀剥离、`.env` 解析、format 白名单
（与后端「校验参数」节点保持一致）、目录扫描与输入展开、产物命名。
不联网，不需要后端在跑。
