# XHS Batch Content Skill

一个可直接上传 GitHub 的 Codex Skill：从达人 CSV 批量生成小红书素人分享文案，并基于文案批量生成 3:4 图文封面。

## 能做什么

- 读取达人表格里的账号风格、粉丝量、备注、稿件状态等字段
- 调用大模型生成每个达人的小红书文案
- 把文案写回 CSV 的 `小红书文案` 列
- 再读取 `小红书文案`，批量生成 3:4 小红书封面图
- 输出图片和生成清单，方便人工复核

## 目录结构

```text
xhs-batch-content-skill/
  SKILL.md
  README.md
  .env.example
  .gitignore
  requirements.txt
  scripts/
    generate_social_copy.py
    batch_generate_images.py
  prompts/
    xiaohongshu_prompt.md
    image_prompt_template.md
  examples/
    sample_creators.csv
  docs/
    workflow.md
  output/
```

## 安装

```bash
git clone <your-repo-url>
cd xhs-batch-content-skill
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

把 `.env` 里的 `ARK_API_KEY` 改成你自己的 key。

## 配置

`.env.example` 示例：

```bash
ARK_API_KEY=replace_with_your_key
ARK_BASE_URL=https://ark.cn-beijing.volces.com/api/v3
ARK_MODEL=kimi-k2-thinking-251104
ARK_IMAGE_MODEL=doubao-seedream-4-5-251128
ARK_IMAGE_SIZE=1728x2304
ARK_IMAGE_QUALITY=medium
ARK_IMAGE_RESPONSE_FORMAT=url
```

注意：不要把真实 `.env` 上传 GitHub。

## 生成小红书文案

先 dry run 看首条 prompt：

```bash
python3 scripts/generate_social_copy.py --dry-run --limit 1
```

用示例表跑 2 条：

```bash
python3 scripts/generate_social_copy.py \
  --csv examples/sample_creators.csv \
  --output output/sample_with_copy.csv \
  --limit 2
```

跑真实表格：

```bash
python3 scripts/generate_social_copy.py \
  --csv /path/to/your.csv \
  --output output/with_copy.csv
```

如果不传 `--output`，脚本会直接写回原 CSV，并自动生成 `.bak` 备份。

## 生成图文封面

确认 CSV 中已有 `小红书文案` 列后运行。可以先用示例表做 dry run：

```bash
python3 scripts/batch_generate_images.py \
  --input examples/sample_with_copy.csv \
  --dry-run --limit 1
```

正式生成：

```bash
python3 scripts/batch_generate_images.py \
  --input output/with_copy.csv \
  --limit 5
```

输出：

```text
output/images/
output/generated_images.csv
```

默认标题由图片模型直接生成在画面里。如果你更在意标题文字完全准确，可以使用后期叠字模式：

```bash
python3 scripts/batch_generate_images.py \
  --input output/with_copy.csv \
  --title-mode overlay
```

## CSV 字段要求

文案生成推荐字段：

```text
序号, 达人昵称, 账号ID, 小红书链接, 粉丝量, 赞藏量,
主页内容风格\n视频/图文, 档期, 类型, 总类, 备注,
稿件状态, 发布链接
```

图片生成需要字段：

```text
小红书文案
```

文案格式应为：

```text
标题：...

正文：...

话题：#标签1 #标签2 #标签3
```

## 常用参数

```bash
--limit 40
```

只处理前 40 条，适合先预览。

```bash
--include-statuses "品牌未给稿件,"
```

只处理特定稿件状态。默认处理空状态和 `品牌未给稿件`。

```bash
--model deepseek-v3-1
```

覆盖 `.env` 里的文本模型。

```bash
--dry-run
```

只渲染 prompt，不调用 API。

## 安全提醒

- 不要提交 `.env`
- 不要提交真实达人表、客户 brief、生成产物
- 上传 GitHub 前可以运行：

```bash
git status
git diff --cached
```

确认没有 key、真实客户资料或大文件混进去。
