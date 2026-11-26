#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档转 Markdown 与离线 OCR 识别，基于 undsky-docker-anydoc 独立服务。

支持 undsky-docker-anydoc 全部原生接口：
1. 智能解析（POST /api/v1/parse，默认）：按文件魔数与扩展名自动分流——
   Office / CSV / EPUB / RTF / 文本 PDF 优先走 anydoc（纯 Rust，~50ms），
   图片直接走 PaddleOCR 3.x，扫描件 PDF / 空提取 / U+FFFD 乱码 PDF 自动回退 PaddleOCR。
2. 纯文档转 Markdown（POST /api/v1/document）：anydoc 转换，支持结构化文档块（toDocument）
   导出与可选 OCR 回退（--fallback-ocr）。
3. 纯图片 / PDF 文字识别（POST /api/v1/ocr）：PaddleOCR 3.x 离线识别（52 种语言），
   支持极速模式、预处理开关、置信度过滤、坐标框与多页结果。
4. 服务探活与元信息查询（GET /health、GET /formats、GET /languages）。

特性：
- 零外部依赖：纯 Python 3 标准库（urllib, json, argparse 等），开箱即用。
- 流式上传：multipart 上传按块流式读取文件，大文件不占用双倍内存。
- 多输入形态：本地文件上传、目录批量（支持递归）、远程 HTTP(S) URL、容器挂载路径（/data/...）。
- 输出分离：正文走 stdout（或 -o 落盘），统计与诊断走 stderr。
- 跨平台支持：自动将 Windows 控制台 stdout/stderr 切为 UTF-8，避免中文乱码。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import socket
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Iterator

# Windows 控制台默认 GBK，中文提示和 Markdown 正文容易乱码。
# 强制将标准流转为 UTF-8，errors="replace" 避免个别特殊字符中断输出。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

# 环境变量键名
ENV_URL_KEY = "ANYDOC_API_URL"
ENV_KEY_KEY = "ANYDOC_API_KEY"

FALLBACK_BASE = "http://localhost:6091"

ENDPOINT_HEALTH = "/health"
ENDPOINT_FORMATS = "/formats"
ENDPOINT_LANGUAGES = "/languages"
ENDPOINT_PARSE = "/api/v1/parse"
ENDPOINT_DOCUMENT = "/api/v1/document"
ENDPOINT_OCR = "/api/v1/ocr"

API_ENDPOINTS = {
    "parse": ENDPOINT_PARSE,
    "document": ENDPOINT_DOCUMENT,
    "ocr": ENDPOINT_OCR,
}

# 技能目录（scripts/ 的上一级）
SKILL_DIR = Path(__file__).resolve().parent.parent

DEFAULT_TIMEOUT = 600
UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MiB

# 与 undsky-docker-anydoc 后端一致的格式白名单
FORMATS = (
    "doc", "docx", "odt", "pdf", "ppt", "pptx",
    "rtf", "epub", "xlsx", "ods", "odp", "csv",
)
ALIASES = (
    "xls", "xlsm", "xlsb", "docm", "dotx",
    "pps", "ppsx", "pptm", "pot",
)
IMAGE_FORMATS = (
    "jpg", "jpeg", "png", "bmp", "gif", "tif", "tiff", "webp",
)

DOC_SUFFIXES = {"." + e for e in (*FORMATS, *ALIASES)}
OCR_SUFFIXES = {"." + e for e in (*IMAGE_FORMATS, "pdf")}
ALL_SUFFIXES = DOC_SUFFIXES | OCR_SUFFIXES

# 无二进制文件签名、仅靠扩展名识别的格式（URL 不带扩展名时建议显式传 --format）
NO_SIGNATURE = {"csv"}

# 遇到这些 stage 说明文档没有可用文字层，应改用智能解析或 PaddleOCR
OCR_STAGES = {"needs_ocr", "unsupported", "garbled"}


def find_env_file() -> Path:
    """查找 .env 配置文件：优先技能目录（scripts/ 的上一级），其次依次向上查找最多 3 级。"""
    candidate = SKILL_DIR / ".env"
    if candidate.is_file():
        return candidate
    current = SKILL_DIR
    for _ in range(3):
        current = current.parent
        parent_candidate = current / ".env"
        if parent_candidate.is_file():
            return parent_candidate
    return candidate


ENV_FILE = find_env_file()


def _parse_env_file(path: Path) -> dict[str, str]:
    """从 .env 文件解析键值对。"""
    res: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except (OSError, UnicodeError):
        return res
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, val = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        val = val.split(" #", 1)[0].strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        if val:
            res[key.upper()] = val
            res[key.lower()] = val
    return res


def normalize_key(raw: Any) -> str:
    """规整鉴权密钥：去掉首尾空白及多余的 Bearer 前缀。"""
    val = str(raw or "").strip()
    if val.lower().startswith("bearer "):
        val = val[7:].strip()
    return val


def resolve_config() -> tuple[str, str, str | None, str]:
    """按 环境变量 -> .env -> 内置默认值 的顺序读取配置。

    返回 (base_url, url_origin, api_key, key_origin)。
    """
    env_file = find_env_file()
    env_map = _parse_env_file(env_file) if env_file.is_file() else {}

    v = os.environ.get(ENV_URL_KEY) or os.environ.get(ENV_URL_KEY.lower())
    if v and v.strip():
        base_url, url_origin = v.strip(), f"${ENV_URL_KEY}"
    elif env_map.get(ENV_URL_KEY):
        base_url, url_origin = env_map[ENV_URL_KEY], str(env_file)
    elif env_map.get(ENV_URL_KEY.lower()):
        base_url, url_origin = env_map[ENV_URL_KEY.lower()], str(env_file)
    else:
        base_url, url_origin = FALLBACK_BASE, "内置默认值"

    v = os.environ.get(ENV_KEY_KEY) or os.environ.get(ENV_KEY_KEY.lower())
    if normalize_key(v):
        key, key_origin = normalize_key(v), f"${ENV_KEY_KEY}"
    elif normalize_key(env_map.get(ENV_KEY_KEY)):
        key, key_origin = normalize_key(env_map[ENV_KEY_KEY]), f"{env_file} 的 {ENV_KEY_KEY}"
    elif normalize_key(env_map.get(ENV_KEY_KEY.lower())):
        key, key_origin = normalize_key(env_map[ENV_KEY_KEY.lower()]), f"{env_file} 的 {ENV_KEY_KEY.lower()}"
    else:
        key, key_origin = None, ""

    return base_url, url_origin, key, key_origin


def warn(msg: str) -> None:
    print("⚠️  " + msg, file=sys.stderr)


def die(msg: str, code: int = 1) -> None:
    print("✗ " + msg, file=sys.stderr)
    sys.exit(code)


def is_url(source: str) -> bool:
    low = str(source).lower()
    return low.startswith("http://") or low.startswith("https://")


def is_container_path(source: str, force_local_path: bool = False) -> bool:
    """判断输入是否为容器内挂载路径（如 /data/...）。"""
    if is_url(source):
        return False
    if force_local_path:
        return True
    return not Path(source).is_file() and str(source).startswith("/data/")


def _serialize_form_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def build_multipart_stream(
    file_path: Path,
    fields: dict[str, Any],
    file_field_name: str = "file",
) -> tuple[Iterator[bytes], str, int]:
    """构造流式 multipart/form-data 生成器及精确 Content-Length，避免大文件整块读入内存。"""
    boundary = "----anydoc" + uuid.uuid4().hex
    crlf = b"\r\n"
    prefix_parts: list[bytes] = []

    for name, value in fields.items():
        if value is None or value == "":
            continue
        str_val = _serialize_form_value(value)
        prefix_parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{str_val}\r\n"
            ).encode("utf-8")
        )

    safe_name = file_path.name.replace('"', "_").replace("\r", "").replace("\n", "")
    mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    prefix_parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field_name}"; filename="{safe_name}"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8")
    )

    prefix = b"".join(prefix_parts)
    suffix = crlf + f"--{boundary}--".encode("utf-8") + crlf
    file_size = file_path.stat().st_size
    total_len = len(prefix) + file_size + len(suffix)

    def _stream() -> Iterator[bytes]:
        yield prefix
        with file_path.open("rb") as fh:
            while True:
                chunk = fh.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                yield chunk
        yield suffix

    return _stream(), f"multipart/form-data; boundary={boundary}", total_len


def build_auth_headers(api_key: str | None) -> dict[str, str]:
    """构造可选鉴权请求头（Authorization: Bearer <API_KEY>）。"""
    val = normalize_key(api_key)
    if not val:
        return {}
    return {"Authorization": f"Bearer {val}"}


def _handle_http_error(
    status: int,
    raw_body: bytes,
    api_key: str | None,
    key_origin: str,
) -> None:
    try:
        err = json.loads(raw_body.decode("utf-8"))
    except Exception:
        die(f"API 请求失败（HTTP {status}）：{raw_body[:500].decode('utf-8', 'replace')}")

    if not isinstance(err, dict):
        die(f"API 请求失败（HTTP {status}）：{err}")

    msg = f"API 返回错误（HTTP {status}）— {err.get('error', '未知错误')}"
    if err.get("stage"):
        msg += f"\n阶段：{err['stage']}"
    if err.get("detail"):
        msg += f"\n详情：{err['detail']}"
    if err.get("hint"):
        msg += f"\n提示：{err['hint']}"
    if err.get("stage") == "auth" or status in (401, 403):
        where = key_origin or "未配置"
        masked = (api_key[:4] + "***" + api_key[-4:]) if api_key and len(api_key) > 8 else (api_key or "空")
        msg += (
            f"\n本次鉴权密钥：{masked}（来源：{where}）"
            f"\n可通过 --api-key <key> 传入，或在 {find_env_file()} 中配置 {ENV_KEY_KEY}"
        )
    die(msg)


def call_get(
    base_url: str,
    endpoint: str,
    *,
    api_key: str | None = None,
    timeout: int = 30,
    url_origin: str = "",
) -> tuple[int, bytes, dict[str, str]]:
    """发起 HTTP GET 请求（/health、/formats、/languages）。"""
    full_url = base_url.rstrip("/") + endpoint
    headers = {"Accept": "application/json"}
    headers.update(build_auth_headers(api_key))
    req = urllib.request.Request(full_url, method="GET", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers or {})
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)) or "timed out" in str(e.reason).lower():
            die(f"GET {full_url} 请求超过 {timeout} 秒超时。")
        die(
            f"连不上 Anydoc 服务 ({full_url})：{e.reason}\n"
            f"（当前服务地址来自 {url_origin}）\n"
            f"请确认 undsky-docker-anydoc 容器已启动，或通过 --base / {ENV_URL_KEY} 指定正确地址。"
        )
    except (TimeoutError, socket.timeout):
        die(f"GET {full_url} 请求超过 {timeout} 秒超时。")
    return 0, b"", {}  # unreachable


def call_api(
    base_url: str,
    endpoint: str,
    source: str,
    fields: dict[str, Any],
    *,
    api_key: str | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    force_local_path: bool = False,
    url_origin: str = "",
) -> tuple[int, bytes, dict[str, str]]:
    """发起文档 / 图片处理 POST 请求，自动区分远程 URL、容器路径与本地文件流式上传。"""
    full_url = base_url.rstrip("/") + endpoint
    headers: dict[str, str] = {"Accept": "*/*"}
    headers.update(build_auth_headers(api_key))

    remote_url = is_url(source)
    container_path = is_container_path(source, force_local_path=force_local_path)

    body: Any
    if remote_url or container_path:
        req_data = {k: v for k, v in fields.items() if v is not None and v != ""}
        if remote_url:
            req_data["url"] = source
        else:
            req_data["source"] = source
        body = json.dumps(req_data, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
        headers["Content-Length"] = str(len(body))
    else:
        p = Path(source)
        if not p.is_file():
            die(f"找不到本地文件：{source}")
        size = p.stat().st_size
        if size == 0:
            die(f"文件是空的（0 字节）：{source}")
        body, ctype, content_len = build_multipart_stream(p, fields, file_field_name="file")
        headers["Content-Type"] = ctype
        headers["Content-Length"] = str(content_len)

    req = urllib.request.Request(full_url, data=body, method="POST", headers=headers)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers or {})
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)) or "timed out" in str(e.reason).lower():
            die(
                f"请求等待超过 {timeout} 秒超时。\n"
                "若处理多页扫描件 PDF 或超大文件，可用 --timeout 加大等待时间，或将文件放入容器 /data 目录后使用容器路径。"
            )
        die(
            f"连不上 Anydoc 服务 ({full_url})：{e.reason}\n"
            f"（当前服务地址来自 {url_origin}）\n"
            f"请确认 undsky-docker-anydoc 服务已启动，或通过 --base / {ENV_URL_KEY} 指定地址。"
        )
    except (TimeoutError, socket.timeout):
        die(
            f"请求等待超过 {timeout} 秒超时。\n"
            "若处理多页扫描件 PDF 或超大文件，可用 --timeout 加大等待时间，或将文件放入容器 /data 目录后使用容器路径。"
        )
    return 0, b"", {}  # unreachable


def write_out(path_str: str, content: str) -> None:
    """安全保存文本到文件，自动创建父级目录。"""
    p = Path(path_str)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def emit_output(content: str, output_path: str | None, label: str = "结果") -> None:
    if output_path:
        write_out(output_path, content)
        print(f"✓ {label}已写入 {output_path}（{len(content)} 字符）", file=sys.stderr)
    else:
        print(content)


def allowed_suffixes_for_mode(api: str, engine: str = "auto") -> set[str]:
    """根据接口与引擎决定目录扫描包含的文件扩展名集合。"""
    if api == "ocr" or (api == "parse" and engine == "paddleocr"):
        return set(OCR_SUFFIXES)
    if api == "document" or (api == "parse" and engine == "anydoc"):
        return set(DOC_SUFFIXES)
    return set(ALL_SUFFIXES)


def scan_dir(
    d: Path,
    recursive: bool = False,
    *,
    api: str = "parse",
    engine: str = "auto",
) -> list[Path]:
    """扫描目录下的可处理文件，按路径排序。"""
    suffixes = allowed_suffixes_for_mode(api, engine)
    it = d.rglob("*") if recursive else d.glob("*")
    found = [p for p in it if p.is_file() and p.suffix.lower() in suffixes]
    return sorted(found, key=lambda p: str(p).lower())


def expand_sources(
    raw_sources: list[str],
    recursive: bool = False,
    *,
    api: str = "parse",
    engine: str = "auto",
    force_local_path: bool = False,
) -> list[str]:
    """把命令行给的 source 展开成待处理列表。

    URL 与容器 /data/... 路径原样保留；本地目录扫描出可处理文件；单文件直接保留。
    """
    out: list[str] = []
    for s in raw_sources:
        if is_url(s) or is_container_path(s, force_local_path=force_local_path):
            out.append(s)
            continue
        p = Path(s)
        if p.is_dir():
            hits = scan_dir(p, recursive=recursive, api=api, engine=engine)
            if not hits:
                suffixes = sorted(allowed_suffixes_for_mode(api, engine))
                warn(f"目录里没有可处理的文件：{s}（认这些扩展名：{' '.join(suffixes)}）")
            out.extend(str(h) for h in hits)
        else:
            out.append(s)
    return out


def precheck_format(source: str, fmt: str) -> None:
    """发请求前的本地校验与提醒。"""
    if fmt and fmt not in FORMATS and fmt not in ALIASES:
        die(
            f"format 不在白名单内：{fmt}\n"
            f"可选 {' / '.join(FORMATS)}（{' / '.join(ALIASES[:3])} 等别名也支持）。\n"
            "留空让 anydoc 按文件内容自动判定通常更准确。"
        )

    # CSV 没有文件签名，扩展名是唯一线索。URL 地址里不带扩展名时提醒补 --format。
    if is_url(source) and not fmt:
        base = source.split("?")[0].split("#")[0].split("/")[-1]
        ext = base.rsplit(".", 1)[-1].lower() if "." in base else ""
        if ext not in FORMATS and ext not in ALIASES and ext not in IMAGE_FORMATS:
            warn(
                f"URL 地址里看不出扩展名（{source[:60]}...），"
                f"若是 {' / '.join(sorted(NO_SIGNATURE))} 请显式传 --format，否则可能回 415"
            )


def build_request_fields(args: argparse.Namespace) -> dict[str, Any]:
    """按目标接口（parse / document / ocr）构造请求参数字典。"""
    fields: dict[str, Any] = {}
    structured = bool(args.structured or args.include_assets_base64)

    if args.api == "parse":
        fields["engine"] = args.engine
        if args.format:
            fields["format"] = args.format
        if args.max_chars:
            fields["max_chars"] = args.max_chars
        if args.no_content:
            fields["include_content"] = False
        if args.no_detect_garbled:
            fields["detect_garbled"] = False
        if structured:
            fields["structured"] = True
        if args.include_assets_base64:
            fields["include_assets_base64"] = True
        if args.lang:
            fields["lang"] = args.lang
        if args.fast is not None:
            fields["fast"] = args.fast
        if args.doc_orientation is not None:
            fields["use_doc_orientation_classify"] = args.doc_orientation
        if args.doc_unwarping is not None:
            fields["use_doc_unwarping"] = args.doc_unwarping
        if args.textline_orientation is not None:
            fields["use_textline_orientation"] = args.textline_orientation
        if args.min_score is not None:
            fields["min_score"] = args.min_score
        if args.include_polys:
            fields["include_polys"] = True
        if args.save_output:
            fields["save_output"] = True
        return fields

    if args.api == "document":
        if args.format:
            fields["format"] = args.format
        if args.max_chars:
            fields["max_chars"] = args.max_chars
        if args.no_content:
            fields["include_content"] = False
        if args.no_detect_garbled:
            fields["detect_garbled"] = False
        if structured:
            fields["structured"] = True
        if args.include_assets_base64:
            fields["include_assets_base64"] = True
        if args.fallback_ocr:
            fields["fallback_ocr"] = True
            if args.lang:
                fields["lang"] = args.lang
            if args.fast is not None:
                fields["fast"] = args.fast
            if args.doc_orientation is not None:
                fields["use_doc_orientation_classify"] = args.doc_orientation
            if args.doc_unwarping is not None:
                fields["use_doc_unwarping"] = args.doc_unwarping
            if args.textline_orientation is not None:
                fields["use_textline_orientation"] = args.textline_orientation
            if args.min_score is not None:
                fields["min_score"] = args.min_score
            if args.include_polys:
                fields["include_polys"] = True
        if args.save_output:
            fields["save_output"] = True
        return fields

    # args.api == "ocr"
    # 始终向后端要 JSON 以便拿到完整统计元信息，再在本地按 --output-format / --json 输出
    fields["output_format"] = "json"
    if args.lang:
        fields["lang"] = args.lang
    if args.fast is not None:
        fields["fast"] = args.fast
    if args.doc_orientation is not None:
        fields["use_doc_orientation_classify"] = args.doc_orientation
    if args.doc_unwarping is not None:
        fields["use_doc_unwarping"] = args.doc_unwarping
    if args.textline_orientation is not None:
        fields["use_textline_orientation"] = args.textline_orientation
    if args.min_score is not None:
        fields["min_score"] = args.min_score
    if args.include_polys:
        fields["include_polys"] = True
    if args.no_pages:
        fields["include_pages"] = False
    if args.try_anydoc_for_pdf:
        fields["try_anydoc_for_pdf"] = True
    if args.save_output:
        fields["save_output"] = True
    return fields


def convert_one(
    source: str,
    args: argparse.Namespace,
    base_url: str,
    api_key: str | None,
    url_origin: str,
    key_origin: str,
) -> dict[str, Any]:
    """处理单个文档或图片，返回服务端解析出的 dict（失败时带 ok=False）。"""
    if args.api in ("parse", "document"):
        precheck_format(source, args.format)

    if not is_url(source) and not is_container_path(source, force_local_path=args.local_path):
        p = Path(source)
        if not p.is_file():
            return {
                "ok": False,
                "stage": "validate",
                "_source": source,
                "error": f"找不到本地文件：{source}",
            }
        if p.stat().st_size == 0:
            return {
                "ok": False,
                "stage": "validate",
                "_source": source,
                "error": f"文件是空的（0 字节）：{source}",
            }

    endpoint = API_ENDPOINTS[args.api]
    fields = build_request_fields(args)

    status, raw_body, _ = call_api(
        base_url=base_url,
        endpoint=endpoint,
        source=source,
        fields=fields,
        api_key=api_key,
        timeout=args.timeout,
        force_local_path=args.local_path,
        url_origin=url_origin,
    )

    try:
        data = json.loads(raw_body.decode("utf-8"))
    except Exception:
        body_txt = raw_body[:500].decode("utf-8", "replace")
        return {
            "ok": False,
            "stage": "client",
            "_source": source,
            "error": f"解析服务端响应 JSON 失败（HTTP {status}）",
            "detail": body_txt,
        }

    if not isinstance(data, dict):
        return {
            "ok": False,
            "stage": "client",
            "_source": source,
            "error": f"服务端返回非预期 JSON 结构（HTTP {status}）",
            "detail": str(data)[:500],
        }

    data["_source"] = source
    data["_http"] = status

    if status != 200 or data.get("ok") is False:
        data["ok"] = False
        if data.get("stage") == "auth" or status in (401, 403):
            where = key_origin or "未配置"
            masked = (api_key[:4] + "***" + api_key[-4:]) if api_key and len(api_key) > 8 else (api_key or "空")
            data["_auth_note"] = (
                f"本次鉴权密钥：{masked}（来源：{where}）\n"
                f"可通过 --api-key <key> 传入，或在 {find_env_file()} 中配置 {ENV_KEY_KEY}"
            )
        return data

    return data


def report(data: dict[str, Any], label: str) -> None:
    """把统计与诊断打到 stderr。正文不走这里。"""
    if data.get("ok") is False:
        stage = data.get("stage", "?")
        print(f"✗ {label} — [{stage}] {data.get('error', '未知错误')}", file=sys.stderr)
        for field in ("detail", "hint"):
            if data.get(field):
                print(f"  {field}: {str(data[field])[:400]}", file=sys.stderr)
        if data.get("_auth_note"):
            print("  " + data["_auth_note"].replace("\n", "\n  "), file=sys.stderr)
        if stage in OCR_STAGES:
            print("  → 文档缺少可用文字层，建议使用默认 --api parse（自动回退 PaddleOCR）、--api ocr 或 --fallback-ocr", file=sys.stderr)
        return

    method = data.get("method", "anydoc")
    chars = data.get("chars", "?")
    bits: list[str] = [f"引擎 {method}"]

    if data.get("fallback_used"):
        reason = data.get("fallback_reason") or "auto"
        bits.append(f"自动回退 OCR({reason})")

    bits.append(f"{chars} 字符")

    if method == "paddleocr":
        if data.get("pages") is not None:
            bits.append(f"{data['pages']} 页")
        if data.get("boxes") is not None:
            bits.append(f"{data['boxes']} 框")
        avg = data.get("avg_score")
        if isinstance(avg, (int, float)):
            bits.append(f"置信度 {avg:.3f}")
        if data.get("language"):
            bits.append(f"语言 {data['language']}")
    else:
        if data.get("bytes") is not None:
            bits.append(f"{data['bytes']} 字节")
        sdoc = data.get("structured_document")
        if isinstance(sdoc, dict) and sdoc.get("block_count") is not None:
            bits.append(f"{sdoc['block_count']} 块")

    elapsed = data.get("elapsed_seconds")
    if isinstance(elapsed, (int, float)):
        bits.append(f"{elapsed:.3f}s")

    if data.get("truncated"):
        bits.append(f"已按 max_chars 截断（chars={chars} 为全文长度）")
    if data.get("empty"):
        bits.append("产物为空")

    print(f"✓ {label} — " + " | ".join(bits), file=sys.stderr)

    saved = data.get("markdown_path") or data.get("output_path")
    if saved:
        print(f"  容器内已落盘：{saved}", file=sys.stderr)
    if data.get("hint"):
        print(f"  提示：{data['hint']}", file=sys.stderr)


def out_name(source: str, ext: str = "md") -> str:
    """由 source 推出产物文件名（不含目录）。"""
    if is_url(source):
        base = source.split("?")[0].split("#")[0].split("/")[-1] or "document"
    else:
        base = Path(source).name
    stem = base.rsplit(".", 1)[0] if "." in base else base
    safe = "".join(c for c in stem if c.isalnum() or c in "-_.()[]") or "document"
    clean_ext = ext.lstrip(".") or "md"
    return f"{safe[:80]}.{clean_ext}"


def _extract_body(data: dict[str, Any], args: argparse.Namespace) -> str | None:
    """从成功响应中提取要输出/写入的正文内容。"""
    if args.json or args.output_format == "json":
        clean = {k: v for k, v in data.items() if not k.startswith("_")}
        return json.dumps(clean, ensure_ascii=False, indent=2)

    if args.no_content and args.api != "ocr":
        return None

    if args.output_format == "txt":
        body = data.get("text")
        if body is None:
            body = data.get("markdown")
    else:
        body = data.get("markdown")
        if body is None:
            body = data.get("text")

    if body is None:
        return None

    # /api/v1/ocr 本身不接受 max_chars，若用户显式传了 --max-chars 在客户端兜底截断
    if args.api == "ocr" and args.max_chars and len(body) > args.max_chars:
        body = body[:args.max_chars]

    return body


def _output_ext(args: argparse.Namespace) -> str:
    if args.json or args.output_format == "json":
        return "json"
    if args.output_format == "txt":
        return "txt"
    return "md"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="文档转 Markdown 与离线 OCR 识别（基于 undsky-docker-anydoc）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"""示例用法：
  # 1. 智能解析任意文档/扫描件/图片（默认 /api/v1/parse，自动分流与 OCR 回退）
  anydoc.py report.pdf
  anydoc.py report.docx -o resources/doc/report.md

  # 2. 整个目录批量转（同时支持文档与图片，加 -r 递归子目录）
  anydoc.py ./合同/ -r -o resources/doc/

  # 3. 远程 URL 或容器挂载路径 /data/...
  anydoc.py https://example.com/paper.pdf -o resources/doc/paper.md
  anydoc.py /data/big_manual.pdf -o resources/doc/big_manual.md

  # 4. 纯 anydoc 转换并输出结构化文档块（blocks / assets）
  anydoc.py report.docx --api document --structured --json

  # 5. 图片或扫描件极速 OCR（关闭预处理，提速 2 倍以上）
  anydoc.py invoice.png --api ocr --fast --lang ch --output-format txt

  # 6. 大文件封顶 5 万字，或仅探字数不要正文
  anydoc.py big.csv --max-chars 50000 -o resources/doc/big.md
  anydoc.py huge.pdf --no-content

  # 7. 服务探活与支持的格式 / 离线语言查询
  anydoc.py --health
  anydoc.py --formats
  anydoc.py --languages

配置（.env 或环境变量）：
  {ENV_URL_KEY}={FALLBACK_BASE}   # undsky-docker-anydoc 服务地址
  {ENV_KEY_KEY}=                          # 可选鉴权密钥（服务端未设置 API_KEY 时留空）
""",
    )
    parser.add_argument(
        "source",
        nargs="*",
        help="本地文件、目录、远程 HTTP(S) URL 或容器 /data/... 路径，可给多个（探活查询时可省略）",
    )

    # 接口模式与探活
    parser.add_argument(
        "--api",
        choices=["parse", "document", "ocr"],
        default="parse",
        help="调用的接口：parse (/api/v1/parse，默认智能分流+OCR回退) / document (/api/v1/document) / ocr (/api/v1/ocr)",
    )
    parser.add_argument(
        "--engine",
        choices=["auto", "anydoc", "paddleocr"],
        default="auto",
        help="仅 --api parse 有效：auto（默认自动分流+回退）/ anydoc / paddleocr",
    )
    parser.add_argument("--health", action="store_true", help="检查服务健康状态与缓存信息（GET /health）")
    parser.add_argument("--formats", action="store_true", help="查看支持的文档与图片格式清单（GET /formats）")
    parser.add_argument("--languages", action="store_true", help="查看 52 种内置离线 OCR 语言（GET /languages）")

    # anydoc 文档参数
    parser.add_argument(
        "--format", "-f", default="",
        help=f"显式指定 anydoc 输入格式，留空按文件内容自动判定（推荐）。可选 {' / '.join(FORMATS)}",
    )
    parser.add_argument(
        "--max-chars", "-m", dest="max_chars", type=int, default=0,
        help="输出字符截断上限，0 = 不截断（默认）",
    )
    parser.add_argument(
        "--no-content", action="store_true",
        help="不要正文，只输出统计与元信息（大文档省上下文）",
    )
    parser.add_argument(
        "--structured", action="store_true",
        help="走 anydoc 时附带结构化文档块 structured_document（配合 --json 查看完整 blocks/assets）",
    )
    parser.add_argument(
        "--include-assets-base64", action="store_true",
        help="在 structured_document.assets 中附带嵌入资源 Base64 数据（自动开启 --structured）",
    )
    parser.add_argument(
        "--no-detect-garbled", action="store_true",
        help="关闭 anydoc 输出的 U+FFFD 乱码自动检测",
    )
    parser.add_argument(
        "--fallback-ocr", action="store_true",
        help="仅 --api document 有效：遇到扫描件/空提取/乱码时自动回退 PaddleOCR",
    )

    # PaddleOCR 参数
    parser.add_argument(
        "--lang", "-l", default="",
        help="PaddleOCR 语言（默认服务端 ch；支持 zh/en/japan/chinese_cht 等 52 种离线语言）",
    )
    parser.add_argument(
        "--fast", dest="fast", action="store_true", default=None,
        help="OCR 极速模式：关闭方向分类与去扭曲三项预处理，截图/正扫件提速 2 倍以上",
    )
    parser.add_argument(
        "--no-fast", dest="fast", action="store_false",
        help="强制关闭极速模式（覆盖服务端 OCR_DEFAULT_FAST=true）",
    )
    parser.add_argument(
        "--doc-orientation", dest="doc_orientation", action="store_true", default=None,
        help="开启整页 90/180/270° 旋转纠正（use_doc_orientation_classify=true）",
    )
    parser.add_argument(
        "--no-doc-orientation", dest="doc_orientation", action="store_false",
        help="关闭整页旋转纠正",
    )
    parser.add_argument(
        "--doc-unwarping", dest="doc_unwarping", action="store_true", default=None,
        help="开启拍歪/弯曲纸张去扭曲 UVDoc（use_doc_unwarping=true）",
    )
    parser.add_argument(
        "--no-doc-unwarping", dest="doc_unwarping", action="store_false",
        help="关闭纸张去扭曲",
    )
    parser.add_argument(
        "--textline-orientation", dest="textline_orientation", action="store_true", default=None,
        help="开启单行倒置纠正（use_textline_orientation=true）",
    )
    parser.add_argument(
        "--no-textline-orientation", dest="textline_orientation", action="store_false",
        help="关闭单行倒置纠正",
    )
    parser.add_argument(
        "--min-score", type=float, default=None,
        help="PaddleOCR 置信度过滤阈值（0.0-1.0）",
    )
    parser.add_argument(
        "--include-polys", action="store_true",
        help="在 OCR 结果中附带文本框多边形坐标 poly",
    )
    parser.add_argument(
        "--no-pages", action="store_true",
        help="仅 --api ocr 有效：不在 JSON 中返回逐页明细 page_results",
    )
    parser.add_argument(
        "--try-anydoc-for-pdf", action="store_true",
        help="仅 --api ocr 有效：对 PDF 先尝试 anydoc 文本提取，失败再走 OCR",
    )

    # 输出、批量与连接配置
    parser.add_argument(
        "--output-format",
        choices=["markdown", "txt", "json"],
        default="markdown",
        help="客户端输出格式：markdown（默认 .md）/ txt（纯文本 .txt）/ json（完整响应 JSON）",
    )
    parser.add_argument(
        "-o", "--output",
        help="产物保存路径。多个输入或目录输入时当作目录处理（结尾加 /）",
    )
    parser.add_argument("-r", "--recursive", action="store_true", help="目录输入时递归子目录")
    parser.add_argument("--json", action="store_true", help="打印服务端原始完整响应 JSON")
    parser.add_argument(
        "--save-output", action="store_true",
        help="同时让服务端将产物持久落盘到容器 /data 目录",
    )
    parser.add_argument(
        "--local-path", action="store_true",
        help="强制将输入作为容器内本地路径（如 /data/report.pdf）发送，跳过本机上传",
    )
    parser.add_argument(
        "--api-key", "--key", "-k", dest="api_key", default=None,
        help=f"可选鉴权密钥（Authorization: Bearer）；亦可配置在 .env 的 {ENV_KEY_KEY}",
    )
    parser.add_argument(
        "--base", default=None,
        help=f"Anydoc 服务根地址（默认取 {ENV_URL_KEY} 或 {FALLBACK_BASE}）",
    )
    parser.add_argument(
        "--timeout", type=int, default=DEFAULT_TIMEOUT,
        help=f"客户端超时秒数，默认 {DEFAULT_TIMEOUT}",
    )
    return parser


def _run_info_query(
    args: argparse.Namespace,
    base_url: str,
    api_key: str | None,
    origin_desc: str,
    key_origin: str,
) -> None:
    if args.health:
        endpoint, label = ENDPOINT_HEALTH, "健康状态"
    elif args.formats:
        endpoint, label = ENDPOINT_FORMATS, "支持格式"
    else:
        endpoint, label = ENDPOINT_LANGUAGES, "离线语言"

    status, raw_body, _ = call_get(
        base_url,
        endpoint,
        api_key=api_key,
        timeout=min(args.timeout, 30),
        url_origin=origin_desc,
    )
    if status != 200:
        _handle_http_error(status, raw_body, api_key, key_origin)
    try:
        data = json.loads(raw_body.decode("utf-8"))
    except Exception as e:
        die(f"解析服务端响应 JSON 失败：{e}")

    if args.health:
        anydoc_ver = (data.get("anydoc") or {}).get("version", "?")
        ocr_info = data.get("paddleocr") or {}
        ocr_ver = ocr_info.get("paddleocr", "?")
        lang_cnt = ocr_info.get("offline_langs_count", "?")
        cache = data.get("cache") or {}
        cached_count = len(cache.get("cached_ocr_instances") or [])
        max_slots = cache.get("max_slots", "?")
        print(
            f"✓ [服务健康] anydoc {anydoc_ver} | PaddleOCR {ocr_ver} | "
            f"默认语言 {ocr_info.get('default_lang', '?')}（{lang_cnt} 种离线语言）| "
            f"缓存槽位 {cached_count}/{max_slots}",
            file=sys.stderr,
        )
    elif args.formats:
        print(
            f"✓ [支持格式] 文档 {len(data.get('anydoc_formats') or [])} 种"
            f"（别名 {len(data.get('anydoc_aliases') or [])} 种）| "
            f"OCR {len(data.get('ocr_formats') or [])} 种",
            file=sys.stderr,
        )
    else:
        print(
            f"✓ [离线语言] 默认 {data.get('default_lang', '?')} | "
            f"共 {data.get('offline_count', '?')} 种离线语言 | "
            f"推荐 {','.join(data.get('recommended') or [])}",
            file=sys.stderr,
        )

    emit_output(json.dumps(data, ensure_ascii=False, indent=2), args.output, label=label)


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.max_chars < 0 or args.max_chars > 20_000_000:
        die(f"max_chars 必须是 0-20000000 的整数，收到：{args.max_chars}（0 表示不截断）")

    if args.min_score is not None and (args.min_score < 0.0 or args.min_score > 1.0):
        die(f"min_score 必须是 0.0-1.0 之间的数值，收到：{args.min_score}")

    args.format = args.format.strip().lower().lstrip(".")

    default_base, url_origin, default_key, key_origin = resolve_config()
    base_url = args.base.strip() if args.base else default_base
    origin_desc = "--base 参数" if args.base else url_origin

    if args.api_key:
        api_key = normalize_key(args.api_key)
        key_origin = "--api-key 参数"
    else:
        api_key = default_key

    # 1. 元信息与健康检查
    if args.health or args.formats or args.languages:
        _run_info_query(args, base_url, api_key, origin_desc, key_origin)
        return

    if not args.source:
        parser.error("请提供本地文件路径、目录、远程 URL 或容器 /data 路径（或使用 --health / --formats / --languages）")

    sources = expand_sources(
        args.source,
        recursive=args.recursive,
        api=args.api,
        engine=args.engine,
        force_local_path=args.local_path,
    )
    if not sources:
        die("没有待处理的文件。检查路径是否存在，或目录里是否有支持的格式。")

    multi = len(sources) > 1
    out_is_dir = bool(args.output) and (
        args.output.endswith(("/", "\\")) or Path(args.output).is_dir()
    )

    if multi and args.output and not out_is_dir:
        die(
            f"有 {len(sources)} 个待处理文件，但 -o 看起来是单个文件（{args.output}）。\n"
            "批量处理请把 -o 指向目录（结尾加 / ，或先把目录建出来），产物按原文件名命名。"
        )

    ext = _output_ext(args)
    failures = 0
    for i, src in enumerate(sources, 1):
        label = f"[{i}/{len(sources)}] {src}" if multi else src
        data = convert_one(src, args, base_url, api_key, origin_desc, key_origin)
        report(data, label)

        if data.get("ok") is False:
            failures += 1
            continue

        body = _extract_body(data, args)
        if body is None:
            continue

        if args.output:
            target = str(Path(args.output) / out_name(src, ext=ext)) if out_is_dir else args.output
            write_out(target, body)
            print(f"  已保存至：{target}", file=sys.stderr)
        else:
            if multi:
                print(f"\n<!-- ===== {src} ===== -->")
            print(body)

    if failures:
        print(f"\n共 {len(sources)} 个，失败 {failures} 个。", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
