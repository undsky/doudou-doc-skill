# doudou-doc-skill

文档转 Markdown 技能（Office / 电子书 / PDF → Markdown）。

## 功能特性

- **格式覆盖**：文字处理（`doc` `docx` `odt` `rtf`）、演示（`ppt` `pptx` `odp`）、
  表格（`xlsx` `ods` `csv`）、`pdf`、`epub`。`xls` `docm` `ppsx` 这类别名自动归一。
- **三种输入**：本地文件、远程 URL、目录批量（可递归）。一次可混着给多个输入。
- **零外部依赖**：纯 Python 3 标准库，无需 `pip install` 任何第三方包。
- **跨平台与编码防护**：针对 Windows 控制台默认 GBK 进行了标准流 UTF-8 重置，杜绝中文乱码。
- **输出分离**：正文走 stdout（或 `-o` 落盘），统计与诊断走 stderr，可直接管道取用。
- **快**：小文件约 51ms，1.8M / 5 万行 CSV 约 292ms。

## 不做 OCR

按有没有文字层分工：正常导出的 docx / pptx / xlsx / pdf / epub 走这里；
**扫描件、拍照文档、纯图片 PDF、图片本身走 PaddleOCR**。

后者在这里会以 `stage: unsupported` 或 `stage: garbled` 退出，脚本会直接提示改走 PaddleOCR。
另外转换成功也可能是空产物（残缺文档转不出内容照样成功退出），所以要看 `empty` 字段。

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

# 6. 只要字数统计，不要正文
python scripts/anydoc.py huge.pdf --no-content
```

## 配置说明

配置写在**技能目录下的 `.env`**（就是本文件旁边那个），或系统环境变量里。
`.env` 不进版本库，新克隆的仓库里没有，照 `.env.example` 新建：

```ini
DOUDOU_API_URL=http://localhost:5678
DOUDOU_API_KEY=<uuid>
```

优先级：命令行 `--base` / `--key` > 环境变量 > `.env`。
查找逻辑：默认查找技能目录（`scripts/` 的上一级），如果没有，依次向上查找（最多向上找 3 级，支持 `.agents` 或工作区根目录的配置）。

```bash
# 命令行直接传，不写 .env
python scripts/anydoc.py report.docx --key <uuid> -o report.md
```

### 用户标识

`DOUDOU_API_KEY` 是调用方的用户标识（uuid），从 https://ai.undsky.com/ai/agent
登录后点头像 → 个人信息获取。**它是必填的**，不带或填错都会被拒（`stage: auth`）。

值填纯 uuid，脚本会自动剥掉 `Bearer ` 前缀。被拒时报错里会带上本次用的标识（已打码）
和它的来源，便于判断是取错了值还是这个 uuid 无权限。

### 服务地址

默认 `http://localhost:5678`（公网/线上地址可配置为 `https://n8n.undsky.com`，参见 `.env.example`），一般不用改。换地址用 `--base` 或 `.env` 的 `DOUDOU_API_URL`。

## 使用限制

**上传上限 50MB**（n8n 入口 `N8N_PAYLOAD_SIZE_MAX` / nginx `client_max_body_size`），超过改用 URL 形态。超限时不会立刻报错而是干等到超时，
所以传大文件前先自己看一眼大小。

`chars` 是全文长度，不是返回内容的长度 —— `--max-chars` 截断时两者不一致。

## 测试

```bash
python scripts/test_anydoc.py -v
```

29 项单元测试，覆盖用户标识规整（`Bearer` 前缀剥离）、`.env` 解析与多级查找、format 白名单、
URL 识别、目录扫描与输入展开、产物命名、本地文件校验与容错。不联网，本地直接跑。
