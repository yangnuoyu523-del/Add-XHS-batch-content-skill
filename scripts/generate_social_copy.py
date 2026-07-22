#!/usr/bin/env python3
"""Generate Xiaohongshu copy from a CSV by rendering a Markdown prompt template."""

from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib import error, request
import json


DEFAULT_CSV = "examples/sample_creators.csv"
DEFAULT_PROMPT_TEMPLATE = "prompts/xiaohongshu_prompt.md"
DEFAULT_MODEL = "kimi-k2-thinking-251104"
DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_INCLUDE_STATUSES = ("", "品牌未给稿件")
OUTPUT_COLUMN = "小红书文案"
PLACEHOLDER_PATTERN = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


@dataclass
class CreatorRow:
    raw: dict[str, str]

    def get(self, key: str) -> str:
        return (self.raw.get(key) or "").strip()

    @property
    def nickname(self) -> str:
        return self.get("达人昵称")

    @property
    def status(self) -> str:
        return self.get("稿件状态")

    @property
    def has_creator_data(self) -> bool:
        return bool(self.get("达人昵称") or self.get("账号ID"))

    @property
    def style(self) -> str:
        parts = [
            self.get("主页内容风格\n视频/图文"),
            self.get("类型"),
            self.get("总类"),
            self.get("备注"),
        ]
        return "；".join(part for part in parts if part)

    def template_values(self) -> dict[str, str]:
        return {
            "序号": self.get("序号"),
            "达人昵称": self.get("达人昵称"),
            "账号ID": self.get("账号ID"),
            "小红书链接": self.get("小红书链接"),
            "粉丝量": self.get("粉丝量"),
            "赞藏量": self.get("赞藏量"),
            "主页内容风格": self.get("主页内容风格\n视频/图文"),
            "内容形式": self.get("主页内容风格\n视频/图文"),
            "档期": self.get("档期"),
            "类型": self.get("类型"),
            "总类": self.get("总类"),
            "备注": self.get("备注"),
            "稿件状态": self.get("稿件状态"),
            "发布链接": self.get("发布链接"),
            "达人风格": self.style,
        }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="批量生成小红书文案并写回 CSV。")
    parser.add_argument("--csv", default=DEFAULT_CSV, help=f"CSV 路径，默认：{DEFAULT_CSV}")
    parser.add_argument(
        "--prompt-template",
        default=DEFAULT_PROMPT_TEMPLATE,
        help=f"Markdown prompt 模板路径，默认：{DEFAULT_PROMPT_TEMPLATE}",
    )
    parser.add_argument(
        "--output",
        default="",
        help="输出 CSV 路径。留空则直接回写原 CSV，并自动生成 .bak 备份。",
    )
    parser.add_argument("--model", default="", help="模型名或 endpoint id。留空时优先读取 ARK_MODEL，其次回退到默认模型。")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="API Base URL")
    parser.add_argument(
        "--include-statuses",
        default=",".join(DEFAULT_INCLUDE_STATUSES),
        help="仅处理这些稿件状态，多个值用英文逗号分隔。",
    )
    parser.add_argument("--limit", type=int, default=0, help="最多处理多少条记录，0 表示不限。")
    parser.add_argument("--sleep-seconds", type=float, default=0.8, help="请求间隔秒数。")
    parser.add_argument("--timeout", type=int, default=180, help="单次请求超时时间（秒）。")
    parser.add_argument("--dry-run", action="store_true", help="只打印首条渲染后的 prompt，不调用模型。")
    return parser.parse_args()


def load_dotenv(dotenv_path: Path) -> None:
    if not dotenv_path.exists():
        return
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))


def resolve_path(root: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (root / path).resolve()


def read_csv(csv_path: Path) -> tuple[list[dict[str, str]], list[str]]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = list(reader)
        headers = list(reader.fieldnames or [])
    return rows, headers


def load_prompt_template(path: Path) -> str:
    template = path.read_text(encoding="utf-8").strip()
    if not template:
        raise ValueError("Prompt 模板为空。")
    return template


def normalize_status_filter(value: str) -> set[str]:
    items = [item.strip() for item in value.split(",")]
    return {item for item in items if item or item == ""}


def render_prompt(template: str, creator: CreatorRow) -> str:
    values = creator.template_values()

    def replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        if key not in values:
            raise ValueError(f"Prompt 模板里存在未知占位符：{{{{{key}}}}}")
        return values[key]

    rendered = PLACEHOLDER_PATTERN.sub(replace, template)
    leftovers = PLACEHOLDER_PATTERN.findall(rendered)
    if leftovers:
        raise ValueError(f"Prompt 模板里还有未替换的占位符：{', '.join(leftovers)}")
    return rendered


def extract_response_text(payload: dict[str, Any]) -> str:
    output_text = payload.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    chunks: list[str] = []
    for item in payload.get("output", []) or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []) or []:
            if not isinstance(content, dict):
                continue
            text = content.get("text")
            if isinstance(text, str) and text.strip():
                chunks.append(text.strip())
                continue
            alt = content.get("output_text")
            if isinstance(alt, str) and alt.strip():
                chunks.append(alt.strip())
    if chunks:
        return "\n".join(chunks).strip()
    raise ValueError("未能从模型响应中提取文本内容。")


def call_ark(*, api_key: str, base_url: str, model: str, prompt: str, timeout: int) -> str:
    payload = {
        "model": model,
        "stream": False,
        "input": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": prompt,
                    }
                ],
            }
        ],
    }
    req = request.Request(
        f"{base_url.rstrip('/')}/responses",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"API 请求失败：HTTP {exc.code} - {details}") from exc
    except error.URLError as exc:
        raise RuntimeError(f"API 请求失败：{exc}") from exc

    return extract_response_text(json.loads(body))


def ensure_output_headers(headers: list[str]) -> list[str]:
    if OUTPUT_COLUMN not in headers:
        headers = list(headers) + [OUTPUT_COLUMN]
    return headers


def backup_if_needed(source: Path, destination: Path) -> None:
    if source != destination:
        return
    backup_path = source.with_suffix(source.suffix + ".bak")
    shutil.copy2(source, backup_path)


def write_csv(path: Path, headers: list[str], rows: list[dict[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    args = parse_args()
    root = Path(__file__).resolve().parent.parent
    csv_path = resolve_path(root, args.csv)
    prompt_template_path = resolve_path(root, args.prompt_template)
    output_path = resolve_path(root, args.output) if args.output else csv_path

    load_dotenv(Path.cwd() / ".env")
    load_dotenv(root / ".env")
    api_key = os.environ.get("ARK_API_KEY", "").strip()
    model_name = args.model.strip() or os.environ.get("ARK_MODEL", "").strip() or DEFAULT_MODEL
    if not args.dry_run and not api_key:
        print("缺少 ARK_API_KEY。请在环境变量或 .env 文件中设置。", file=sys.stderr)
        return 1

    try:
        rows, headers = read_csv(csv_path)
        prompt_template = load_prompt_template(prompt_template_path)
    except (OSError, ValueError) as exc:
        print(f"初始化失败：{exc}", file=sys.stderr)
        return 1

    include_statuses = normalize_status_filter(args.include_statuses)
    selected_indexes = [
        index
        for index, row in enumerate(rows)
        if CreatorRow(row).status in include_statuses
        and CreatorRow(row).has_creator_data
    ]
    if args.limit > 0:
        selected_indexes = selected_indexes[: args.limit]

    if not selected_indexes:
        print("没有命中任何需要处理的记录。", file=sys.stderr)
        return 1

    first_creator = CreatorRow(rows[selected_indexes[0]])
    try:
        first_prompt = render_prompt(prompt_template, first_creator)
    except ValueError as exc:
        print(f"Prompt 模板错误：{exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"命中 {len(selected_indexes)} 条记录。")
        print("以下是首条记录渲染后的 prompt：")
        print(first_prompt)
        return 0

    headers = ensure_output_headers(headers)
    output_rows = [dict(row) for row in rows]

    for offset, row_index in enumerate(selected_indexes, start=1):
        creator = CreatorRow(rows[row_index])
        try:
            prompt = render_prompt(prompt_template, creator)
            copy_text = call_ark(
                api_key=api_key,
                base_url=args.base_url,
                model=model_name,
                prompt=prompt,
                timeout=args.timeout,
            )
            output_rows[row_index][OUTPUT_COLUMN] = copy_text
            status = "SUCCESS"
        except Exception as exc:  # noqa: BLE001
            output_rows[row_index][OUTPUT_COLUMN] = ""
            status = f"FAILED: {exc}"
        print(f"[{offset}/{len(selected_indexes)}] {creator.nickname or '未命名达人'} -> {status}")
        if offset != len(selected_indexes):
            time.sleep(max(args.sleep_seconds, 0))

    backup_if_needed(csv_path, output_path)
    write_csv(output_path, headers, output_rows)
    print(f"已写入：{output_path}")
    if output_path == csv_path:
        print(f"备份文件：{csv_path.with_suffix(csv_path.suffix + '.bak')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
