#!/usr/bin/env python3
"""Batch-generate social post images from Xiaohongshu copy."""

from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib import error, parse, request

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parent
DEFAULT_INPUT = PROJECT_ROOT / "examples" / "sample_creators.csv"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"
DEFAULT_MANIFEST = DEFAULT_OUTPUT_DIR / "generated_images.csv"
DEFAULT_PROMPT_TEMPLATE = PROJECT_ROOT / "prompts" / "image_prompt_template.md"
DEFAULT_MODEL = "doubao-seedream-4-5-251128"
DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_SIZE = "1728x2304"
DEFAULT_QUALITY = "medium"
DEFAULT_SOURCE_COLUMN = "小红书文案"
DEFAULT_SLEEP_SECONDS = 0.2
DEFAULT_TITLE_MODE = "generated"
OUTPUT_WIDTH = 1728
OUTPUT_HEIGHT = 2304


@dataclass
class CopyRecord:
    row_number: int
    raw: dict[str, str]

    @property
    def nickname(self) -> str:
        return (self.raw.get("达人昵称") or "").strip() or "未命名达人"

    @property
    def copy_text(self) -> str:
        return (self.raw.get(DEFAULT_SOURCE_COLUMN) or "").strip()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Batch-generate images from Xiaohongshu copy.")
    parser.add_argument("--input", default=str(DEFAULT_INPUT), help="Input CSV path.")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="Directory for images and manifest.")
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST), help="Manifest CSV path.")
    parser.add_argument("--prompt-template", default=str(DEFAULT_PROMPT_TEMPLATE), help="Markdown template used to build the image prompt.")
    parser.add_argument("--source-column", default=DEFAULT_SOURCE_COLUMN, help="CSV column that contains the copy to turn into an image.")
    parser.add_argument(
        "--model",
        default=os.environ.get("ARK_IMAGE_MODEL", os.environ.get("ARK_MODEL", os.environ.get("OPENAI_IMAGE_MODEL", DEFAULT_MODEL))),
        help="Image model id.",
    )
    parser.add_argument("--base-url", default=os.environ.get("ARK_BASE_URL", os.environ.get("OPENAI_BASE_URL", DEFAULT_BASE_URL)), help="API base URL.")
    parser.add_argument("--size", default=os.environ.get("ARK_IMAGE_SIZE", os.environ.get("OPENAI_IMAGE_SIZE", DEFAULT_SIZE)), help="Image size, e.g. 1728x2304.")
    parser.add_argument("--quality", default=os.environ.get("ARK_IMAGE_QUALITY", os.environ.get("OPENAI_IMAGE_QUALITY", DEFAULT_QUALITY)), help="Image quality: low, medium, or high.")
    parser.add_argument("--sleep-seconds", type=float, default=DEFAULT_SLEEP_SECONDS, help="Pause between requests.")
    parser.add_argument("--limit", type=int, default=0, help="Limit the number of rows processed, 0 means no limit.")
    parser.add_argument("--dry-run", action="store_true", help="Render prompts only, do not call the image API.")
    parser.add_argument("--font", default=os.environ.get("PICGEN_FONT", ""), help="Optional font file for title overlay.")
    parser.add_argument(
        "--title-mode",
        choices=("generated", "overlay"),
        default=os.environ.get("PICGEN_TITLE_MODE", DEFAULT_TITLE_MODE),
        help="generated: ask the image model to render the title; overlay: add title after generation.",
    )
    return parser.parse_args()


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))


def load_env_files() -> None:
    load_env_file(ROOT / ".env")
    load_env_file(PROJECT_ROOT / ".env")


def read_rows(csv_path: Path) -> list[CopyRecord]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        rows = []
        for row_number, row in enumerate(reader, start=2):
            rows.append(CopyRecord(row_number=row_number, raw=row))
    return rows


def load_template(path: Path) -> str:
    if path.exists():
        text = path.read_text(encoding="utf-8").strip()
        if text:
            return text
    return DEFAULT_TEMPLATE_TEXT.strip()


DEFAULT_TEMPLATE_TEXT = """
你是一位资深的社媒封面视觉设计师，负责把现有文案批量转成高质量配图。

请根据我提供的现有文案，批量生成对应图片。

核心任务：
把【推文标题】作为图片里的主视觉大字，和图片同时生成。标题必须是画面的一部分，不是后期贴上去的字幕。

推文标题必须严格写成：
{{title}}

标题设计要求：
1. 标题必须超大、显眼、清晰，优先占画面 35%-55% 的视觉面积。
2. 标题必须完整显示，不能被裁切、遮挡、变形、乱码或缺字。
3. 标题必须使用清晰中文字体，类似小红书素人封面里的粗黑体、手写粗体或可爱粗体。
4. 标题可以分成 2-4 行排版，但每一行都要易读。
5. 标题可以搭配黄色荧光笔、圈画、下划线、手绘箭头、贴纸、便签、纸张纹理，但这些装饰不能压住文字。
6. 标题是唯一允许出现的可读文字。不要生成其它说明文字、按钮文字、品牌文案、logo、水印、二维码或截图里的可读小字。

画面要求：
1. 图片内容需要准确表达文案的主题、情绪和场景。
2. 每张图片保持严格 3:4 比例，整张画面本身就是 3:4 构图。
3. 画面干净、有氛围感，不要过度复杂。
4. 不要出现真人、脸部、半身人像、卡通人物或任何人物。
5. 如果需要表现产品、工具或应用，请用抽象界面、模糊占位块、图标、纸面元素、道具、桌面、手机或电脑屏幕来表达；界面只能作为辅助元素，面积不要超过画面 25%，不能贴边、不能形成大框、不能像画中画。界面里的小字必须是不可读占位符，不能比推文标题更抢眼。
6. 如果文案中有情绪关键词，请优先体现在色彩、光影、手绘标注和场景氛围中。
7. 不要在 3:4 画布里再放一个正方形图片、截图框、裁剪框、相框、白边画框或画中画。不要出现上下模糊边、左右留白边、内部裁切边界、贴边大矩形、被裁掉一半的界面框。所有视觉元素都要自然铺满整张 3:4 封面。

风格参考：
请参考我提供的素人推文图片样本，优先采用真实素人笔记的手作感封面：浅米色、浅蓝、浅绿纸张纹理背景，超大中文标题，黑体或粗体排版，黄色荧光笔高亮、圈画、下划线、手绘箭头、星星、便签元素，像真实博主自己排版，而不是品牌海报。

如果内容偏工具、AI、应用、流程、产品说明或方法论，可以采用“工具感 + 二次设计”的封面方式：以清晰大标题为主，搭配小型抽象界面卡片、图标、荧光笔、箭头和便签，真实克制，不要广告感。界面内不要出现可读小字，推文标题必须最大，不要把大面积截图框贴在画面边缘。

如果内容偏生活、情绪、日常、治愈或轻松分享，可以采用更可爱、更轻松的手作风：浅色背景、彩色大标题、白色描边或阴影、贴纸、涂鸦、小图标和手绘圈画，整体明亮、有一点童趣，但仍然清晰耐看。

正文摘要：
{{body_excerpt}}

创作者：
{{nickname}}

风格参考：
{{style_instruction}}
""".strip()


TITLE_RE = re.compile(r"^标题[:：]\s*(.+)$", re.M)
BODY_RE = re.compile(r"^正文[:：]\s*(.*?)(?:^\s*话题[:：]|\Z)", re.S | re.M)


def parse_copy(copy_text: str) -> tuple[str, str, str]:
    title_match = TITLE_RE.search(copy_text)
    body_match = BODY_RE.search(copy_text)
    title = title_match.group(1).strip() if title_match else ""
    body = body_match.group(1).strip() if body_match else ""
    hashtags = ""
    if "话题：" in copy_text:
        hashtags = copy_text.split("话题：", 1)[1].strip()
    if not title:
        first_line = copy_text.splitlines()[0].strip() if copy_text.splitlines() else ""
        title = first_line[:30]
    return title, body, hashtags


def truncate_text(text: str, limit: int = 500) -> str:
    cleaned = " ".join(text.split())
    return cleaned if len(cleaned) <= limit else cleaned[:limit].rstrip() + "..."


def render_prompt(template: str, title: str, body: str, nickname: str, style_instruction: str) -> str:
    replacements = {
        "{{title}}": title,
        "{{body_excerpt}}": truncate_text(body, 700),
        "{{nickname}}": nickname,
        "{{style_instruction}}": style_instruction,
    }
    prompt = template
    for key, value in replacements.items():
        prompt = prompt.replace(key, value)
    return prompt


def api_request_json(url: str, api_key: str, payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )
    try:
        with request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Image API failed: HTTP {exc.code} - {details}") from exc
    except error.URLError as exc:
        raise RuntimeError(f"Image API failed: {exc}") from exc


def download_bytes(url: str) -> bytes:
    req = request.Request(url, headers={"User-Agent": "codex-picsgenerate"})
    with request.urlopen(req, timeout=300) as resp:
        return resp.read()


def extract_image_bytes(payload: dict[str, Any]) -> bytes:
    def walk(node: Any) -> tuple[str, str] | None:
        if isinstance(node, dict):
            for key in ("b64_json", "base64", "url"):
                val = node.get(key)
                if isinstance(val, str) and val.strip():
                    return key, val.strip()
            for value in node.values():
                found = walk(value)
                if found:
                    return found
        elif isinstance(node, list):
            for item in node:
                found = walk(item)
                if found:
                    return found
        return None

    found = walk(payload)
    if not found:
        raise RuntimeError("Could not find image bytes in API response.")
    key, value = found
    if key in {"b64_json", "base64"}:
        return base64.b64decode(value)
    if key == "url":
        return download_bytes(value)
    raise RuntimeError("Unsupported image payload.")


def find_font_path(explicit_path: str = "") -> Path:
    if explicit_path:
        candidate = Path(explicit_path)
        if candidate.exists():
            return candidate
    candidates = [
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/System/Library/Fonts/STHeiti Light.ttc"),
        Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
        Path("/Library/Fonts/Arial Unicode.ttf"),
        Path("/System/Library/Fonts/Supplemental/Helvetica.ttc"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError("No Chinese-capable font found. Set PICGEN_FONT to a local font path.")


def infer_style(title: str, body: str, nickname: str) -> str:
    text = f"{title}\n{body}\n{nickname}".lower()
    screenshot_keywords = [
        "app", "ai", "小程序", "工具", "excel", "表格", "函数", "代码", "系统", "流程",
        "教程", "界面", "页面", "网页", "功能", "设置", "应用", "后台", "提示词", "模板",
        "报表", "数据", "分析", "prd", "需求", "产品",
    ]
    cute_keywords = [
        "治愈", "日常", "生活", "vlog", "碎碎念", "记录", "分享", "可爱", "轻松",
        "氛围", "夏天", "秋天", "冬天", "春天", "星星", "好运", "美食", "穿搭",
        "家居", "桌面", "旅行", "早餐", "下午茶",
    ]
    if any(keyword in text for keyword in screenshot_keywords):
        return "screenshot_ui"
    if any(keyword in text for keyword in cute_keywords):
        return "cute_sticker"
    return "memo_highlight"


def style_instruction(style: str) -> str:
    if style == "screenshot_ui":
        return (
            "参考你提供的样本里带有界面截图感的封面：像真实素人自己做的产品页面、应用界面或流程卡片，"
            "画面要像“截图 + 二次设计”，有清晰标题区、少量界面元素、轻微标注感，真实克制，"
            "不要广告海报感。整个画面不要出现真人、脸部、半身人像、卡通人物或任何人物。"
        )
    if style == "cute_sticker":
        return (
            "参考你提供的样本里更可爱、轻松、手作感强的封面：浅色或纹理背景，"
            "大标题醒目，搭配小贴纸、手绘涂鸦、星星、箭头、圈画、荧光笔标注，"
            "整体有一点童趣和氛围感，但仍然清晰耐看。不要出现真人、脸部、半身人像、卡通人物或任何人物。"
        )
    return (
        "参考你提供的样本里最常见的素人笔记风封面：浅米色、浅蓝或浅绿的纸张纹理背景，"
        "超大中文标题，黑体或粗体排版，黄色荧光笔高亮、圈画、下划线、手绘箭头、星星、便签元素，"
        "像真实博主自己排版，而不是品牌海报。不要出现真人、脸部、半身人像、卡通人物或任何人物。"
    )


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    for raw_line in text.splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        current = ""
        for char in raw_line:
            trial = current + char
            if draw.textbbox((0, 0), trial, font=font)[2] <= max_width:
                current = trial
            else:
                if current:
                    lines.append(current)
                current = char
        if current:
            lines.append(current)
    return lines or [text]


def draw_scribble_arrow(draw: ImageDraw.ImageDraw, start: tuple[int, int], end: tuple[int, int], color: tuple[int, int, int, int], width: int = 7) -> None:
    draw.line([start, ((start[0] + end[0]) // 2, start[1]), ((start[0] + end[0]) // 2, end[1]), end], fill=color, width=width)


def draw_star(draw: ImageDraw.ImageDraw, center: tuple[int, int], radius: int, color: tuple[int, int, int, int], width: int = 5) -> None:
    cx, cy = center
    points = [
        (cx, cy - radius),
        (cx + radius // 3, cy - radius // 3),
        (cx + radius, cy),
        (cx + radius // 3, cy + radius // 3),
        (cx, cy + radius),
        (cx - radius // 3, cy + radius // 3),
        (cx - radius, cy),
        (cx - radius // 3, cy - radius // 3),
    ]
    draw.line(points + [points[0]], fill=color, width=width, joint="curve")


def overlay_title(image: Image.Image, title: str, font_path: Path, style: str) -> Image.Image:
    canvas = image.convert("RGBA")
    draw = ImageDraw.Draw(canvas)
    font_size = 68 if style != "screenshot_ui" else 60
    font = ImageFont.truetype(str(font_path), font_size)
    max_width = canvas.width - 120
    lines = wrap_text(draw, title, font, max_width=max_width)

    # Keep the title readable without turning the image into a poster.
    while len(lines) > 4 and font_size > 30:
        font_size -= 2
        font = ImageFont.truetype(str(font_path), font_size)
        lines = wrap_text(draw, title, font, max_width=max_width)

    line_heights = []
    line_widths = []
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        line_widths.append(bbox[2] - bbox[0])
        line_heights.append(bbox[3] - bbox[1])
    block_width = max(line_widths) if line_widths else 0
    block_height = sum(line_heights) + max(0, len(lines) - 1) * max(8, font_size // 7)

    if style == "screenshot_ui":
        center_x = canvas.width // 2
        total_height = block_height + 24
        text_y = canvas.height - 112 - total_height
        palette_fill = (18, 18, 18, 255)
        for i, line in enumerate(lines):
            bbox = draw.textbbox((0, 0), line, font=font)
            line_w = bbox[2] - bbox[0]
            line_h = bbox[3] - bbox[1]
            line_x = center_x - line_w // 2
            draw.text((line_x + 3, text_y + 3), line, font=font, fill=(255, 255, 255, 225))
            draw.text((line_x, text_y), line, font=font, fill=palette_fill, stroke_width=4, stroke_fill=(255, 255, 255, 255))
            text_y += line_h + 16
        underline_y = canvas.height - 80
        draw.line((110, underline_y, canvas.width - 110, underline_y), fill=(199, 94, 72, 255), width=6)
        draw_scribble_arrow(draw, (122, underline_y + 40), (290, underline_y + 8), (199, 94, 72, 255), width=7)
        draw_star(draw, (canvas.width - 92, canvas.height - 120), 18, (255, 194, 60, 255), width=5)
    elif style == "cute_sticker":
        center_x = canvas.width // 2
        total_height = block_height + 36
        text_y = max(120, (canvas.height - total_height) // 2 - 10)
        palette = [
            (186, 108, 61, 255),
            (29, 178, 126, 255),
            (201, 97, 133, 255),
            (96, 97, 174, 255),
        ]
        for i, line in enumerate(lines):
            bbox = draw.textbbox((0, 0), line, font=font)
            line_w = bbox[2] - bbox[0]
            line_h = bbox[3] - bbox[1]
            text_x = center_x - line_w // 2
            accent = palette[i % len(palette)]
            draw.text((text_x + 2, text_y + 2), line, font=font, fill=(255, 255, 255, 220), stroke_width=7, stroke_fill=(255, 255, 255, 220))
            draw.text((text_x, text_y), line, font=font, fill=accent, stroke_width=3, stroke_fill=(255, 255, 255, 255))
            text_y += line_h + max(12, font_size // 7)
        draw_star(draw, (84, 96), 22, (255, 202, 65, 255), width=6)
        draw_star(draw, (canvas.width - 84, 92), 16, (103, 192, 230, 255), width=5)
        draw_scribble_arrow(draw, (110, canvas.height - 120), (290, canvas.height - 40), (190, 120, 75, 255), width=8)
    else:
        box_x0 = 70
        box_y0 = 120
        pad_x = 38
        pad_y = 28
        box_x1 = min(canvas.width - 70, box_x0 + block_width + pad_x * 2)
        box_y1 = box_y0 + block_height + pad_y * 2
        # soft highlight band inspired by the sample images
        highlight_y = box_y0 + (block_height // 2) - max(34, font_size // 2)
        draw.rounded_rectangle(
            (box_x0 - 12, highlight_y, box_x1 + 18, highlight_y + max(78, font_size + 22)),
            radius=40,
            fill=(255, 228, 102, 235),
        )
        text_x = box_x0 + pad_x
        text_y = box_y0 + pad_y
        for i, line in enumerate(lines):
            bbox = draw.textbbox((0, 0), line, font=font)
            line_w = bbox[2] - bbox[0]
            line_h = bbox[3] - bbox[1]
            line_x = box_x0 + max(0, (box_x1 - box_x0 - line_w) // 2)
            if i == len(lines) // 2:
                draw.rounded_rectangle(
                    (line_x - 18, text_y - 8, line_x + line_w + 18, text_y + line_h + 10),
                    radius=18,
                    fill=(255, 232, 112, 245),
                )
            draw.text((line_x + 3, text_y + 3), line, font=font, fill=(255, 255, 255, 220))
            draw.text((line_x, text_y), line, font=font, fill=(22, 22, 22, 255), stroke_width=2, stroke_fill=(255, 255, 255, 255))
            text_y += line_h + max(8, font_size // 7)
        draw.line((box_x0, box_y1 + 20, min(canvas.width - 90, box_x0 + max(260, block_width + 100)), box_y1 + 20), fill=(189, 94, 70, 255), width=7)
        draw_star(draw, (canvas.width - 96, canvas.height - 120), 18, (255, 194, 60, 255), width=5)
    return canvas.convert("RGB")


def fit_to_output_aspect(image: Image.Image) -> Image.Image:
    target_size = (OUTPUT_WIDTH, OUTPUT_HEIGHT)
    base = image.convert("RGB")
    if base.size == target_size:
        return base
    return base.resize(target_size, Image.Resampling.LANCZOS)


def save_image(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, quality=95, optimize=True)


def slugify(text: str, limit: int = 48) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", "_", text.strip(), flags=re.UNICODE)
    cleaned = cleaned.strip("_")
    if not cleaned:
        cleaned = "image"
    if len(cleaned) > limit:
        cleaned = cleaned[:limit].rstrip("_")
    return cleaned


def build_output_name(record: CopyRecord, title: str) -> str:
    slug = slugify(title)
    return f"{record.row_number:03d}_{slug}.jpg"


def main() -> int:
    load_env_files()
    args = parse_args()
    api_key = os.environ.get("ARK_API_KEY", os.environ.get("OPENAI_API_KEY", "")).strip()
    if not args.dry_run and not api_key:
        print("缺少 ARK_API_KEY。请在 picsgenerate/.env 或上一级 .env 中设置。", file=sys.stderr)
        return 1

    input_csv = Path(args.input)
    if not input_csv.is_absolute():
        input_csv = (PROJECT_ROOT / input_csv).resolve()
    output_dir = Path(args.output_dir)
    if not output_dir.is_absolute():
        output_dir = (PROJECT_ROOT / output_dir).resolve()
    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = (PROJECT_ROOT / manifest_path).resolve()
    prompt_template_path = Path(args.prompt_template)
    if not prompt_template_path.is_absolute():
        prompt_template_path = (PROJECT_ROOT / prompt_template_path).resolve()

    output_dir.mkdir(parents=True, exist_ok=True)
    images_dir = output_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    rows = read_rows(input_csv)
    template = load_template(prompt_template_path)
    font_path = find_font_path(args.font) if args.title_mode == "overlay" else None

    processed = 0
    manifest_rows: list[dict[str, str]] = []
    for record in rows:
        copy_text = record.copy_text
        if not copy_text:
            continue
        if args.limit > 0 and processed >= args.limit:
            break

        title, body, _ = parse_copy(copy_text)
        style = infer_style(title, body, record.nickname)
        prompt = render_prompt(template, title, body, record.nickname, style_instruction(style))
        image_name = build_output_name(record, title)
        image_path = images_dir / image_name
        manifest_row = {
            "row_number": str(record.row_number),
            "nickname": record.nickname,
            "title": title,
            "style": style,
            "title_mode": args.title_mode,
            "image_path": str(image_path),
            "status": "DRY_RUN" if args.dry_run else "PENDING",
            "error": "",
        }

        if args.dry_run:
            manifest_row["status"] = "DRY_RUN"
            manifest_row["error"] = prompt[:200].replace("\n", " ")
            manifest_rows.append(manifest_row)
            processed += 1
            continue

        try:
            payload = {
                "model": args.model,
                "prompt": prompt,
                "size": args.size,
                "quality": args.quality,
                "response_format": os.environ.get("ARK_IMAGE_RESPONSE_FORMAT", os.environ.get("OPENAI_IMAGE_RESPONSE_FORMAT", "url")).strip() or "url",
            }
            response = api_request_json(f"{args.base_url.rstrip('/')}/images/generations", api_key, payload)
            image_bytes = extract_image_bytes(response)
            image = Image.open(BytesIO(image_bytes))
            image = fit_to_output_aspect(image)
            if args.title_mode == "overlay":
                if font_path is None:
                    raise RuntimeError("Overlay title mode requires a valid font.")
                image = overlay_title(image, title, font_path, style)
            save_image(image, image_path)
            manifest_row["status"] = "SUCCESS"
        except Exception as exc:  # noqa: BLE001
            manifest_row["status"] = "FAILED"
            manifest_row["error"] = str(exc)
        manifest_rows.append(manifest_row)
        processed += 1
        if args.sleep_seconds > 0:
            time.sleep(args.sleep_seconds)

    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    with manifest_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["row_number", "nickname", "title", "style", "title_mode", "image_path", "status", "error"])
        writer.writeheader()
        writer.writerows(manifest_rows)

    print(f"processed={processed}")
    print(f"manifest={manifest_path}")
    print(f"images_dir={images_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
