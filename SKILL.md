---
name: xhs-batch-content
description: Batch-generate Xiaohongshu-style copy and matching 3:4 cover images from a creator CSV, then write results back to CSV. Use when the user wants to produce or iterate on many 小红书/社媒素人文案、图文封面、投放达人稿件, especially from a spreadsheet with creator profile fields.
---

# XHS Batch Content Skill

This skill turns a creator spreadsheet into Xiaohongshu-style content assets:

1. Generate one 小红书文案 per creator row.
2. Write the generated copy back into the CSV column `小红书文案`.
3. Generate one 3:4 image per copy using the copy title as the main visual text.
4. Save a manifest for review and reruns.

## When To Use

Use this skill when the user asks to:

- 批量生成小红书文案
- 根据达人表格生成素人分享稿
- 把生成文案写回 CSV
- 根据小红书文案批量生成配图/封面
- 生成适合小红书图文的 3:4 图片
- 优化或复用这套达人投放自动化流程

Do not use it for live publishing. This skill prepares copy and image files only.

## Required Inputs

The main CSV should include these columns when generating copy:

- `达人昵称`
- `账号ID`
- `小红书链接`
- `粉丝量`
- `赞藏量`
- `主页内容风格\n视频/图文`
- `档期`
- `类型`
- `总类`
- `备注`
- `稿件状态`
- `发布链接`

The image generation step requires the CSV to include:

- `小红书文案`

The copy parser expects generated copy in this shape:

```text
标题：...

正文：...

话题：#标签1 #标签2 #标签3
```

## Environment

Use a local `.env` file or environment variables:

```bash
ARK_API_KEY=your_api_key_here
ARK_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
ARK_MODEL=kimi-k2-thinking-251104
ARK_IMAGE_MODEL=doubao-seedream-4-5-251128
ARK_IMAGE_SIZE=1728x2304
ARK_IMAGE_QUALITY=medium
ARK_IMAGE_RESPONSE_FORMAT=url
```

Never print, commit, or expose the real API key.

## Workflow

### 1. Inspect The CSV

Before running generation:

- Confirm the file path.
- Confirm required headers exist.
- Confirm the user wants to modify the source CSV or write a copy.
- If the CSV has existing generated rows, clarify whether to overwrite or skip. By default, do not overwrite unrelated user work.

### 2. Dry Run The Copy Prompt

Run:

```bash
python3 scripts/generate_social_copy.py --dry-run --limit 1
```

Check that the rendered prompt includes product information, creator style, and no secrets.

### 3. Generate Copy

Run:

```bash
python3 scripts/generate_social_copy.py --csv path/to/input.csv --output path/to/output.csv
```

If `--output` is omitted, the script writes back to the input CSV and creates a `.bak` backup.

Useful controls:

- `--limit 40`: generate only the first 40 matched rows.
- `--include-statuses "品牌未给稿件,"`: process only rows with selected `稿件状态`.
- `--model <model>`: override text model.

### 4. Review Before Full Batch

For large batches, generate a small preview first:

```bash
python3 scripts/generate_social_copy.py --csv path/to/input.csv --output output/preview.csv --limit 5
```

Ask the user to review tone, claims, and product accuracy before continuing.

### 5. Generate Images

After copy exists in `小红书文案`, run:

```bash
python3 scripts/batch_generate_images.py --input path/to/output.csv --limit 5
```

Then review output in:

```text
output/images/
output/generated_images.csv
```

For exact text rendering, image models may still distort Chinese text. If exact title text matters more than fully model-native typography, use overlay mode:

```bash
python3 scripts/batch_generate_images.py --input path/to/output.csv --title-mode overlay
```

## Prompt Editing Rules

- Product facts live in `prompts/xiaohongshu_prompt.md`.
- Image style rules live in `prompts/image_prompt_template.md`.
- Update prompts before changing scripts unless the data flow itself needs to change.
- Avoid absolute claims such as `最强`, `100%`, `必火`, `保证`.
- Keep the voice like a real creator sharing a useful discovery, not a brand announcement.

## Output Safety

- Do not commit real `.env`, source business CSVs, generated images, or user briefs.
- Keep examples fictional.
- Keep generated copy reviewable before publishing.
