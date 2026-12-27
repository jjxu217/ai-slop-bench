# 复现指南（Reproducibility Guide）

本仓库支持在任意机器上（只需 Python 3.10+，核心脚本零第三方依赖）按三个层次完整复现 AI Slop Bench：

1. **离线复核全部已归档文章与评分（0 API 费用，数秒完成）**
2. **用任意 OpenAI 兼容 API 从零重跑生成与盲评（支持 OpenAI、OpenRouter、Gemini 兼容接口、vLLM 等）**
3. **用标准 Harbor 1.4（Docker 容器）或本地 CLI（Codex / Claude / agy）运行**

---

## 1. 离线复核已归档 Pilot 结果（零网络、零费用）

我们在 [results/pilot-2026-12/](../results/pilot-2026-12/) 中保存了三大家族（GPT / Claude / Gemini）在全部 26 题（Arm A / Arm B）上的**逐字提示词、逐字生成全文（`output.txt`）、逐字盲评 JSON（含精确原文引文）和确定性检查结果**。

克隆仓库后直接执行：

```bash
git clone https://github.com/ktwu01/ai-slop-bench.git
cd ai-slop-bench

# 1) 重新从 examples/tasks/ 生成全部 Harbor 1.4 任务包（可验证与仓库内 harbor/ 一致）
python3 scripts/build_harbor.py

# 2) 对 results/pilot-2026-12/ 中全部归档文章与评审 JSON 重放 Harbor verify.py + score_review.py
python3 scripts/reproduce_scores.py results/pilot-2026-12
```

`reproduce_scores.py` 会逐条校验：
- 每条评审 JSON 的 `quote` 均逐字出现在对应的 `output.txt` 中；
- 所有字段符合 `rubric-v0.2` / `rubric-v0.3` 与 `strict-v1` 全有或全无门禁；
- 重算后的 `reward` 与通过率与 [results/pilot-2026-12/REPORT.md](../results/pilot-2026-12/REPORT.md) 完全一致。

---

## 2. 从零重跑：便携 HTTP API Runner（推荐外部复现）

[scripts/run_harbor_api.py](../scripts/run_harbor_api.py) 仅依赖 Python 标准库（无需 `pip install`），支持任何 OpenAI 兼容的 `/v1/chat/completions` 接口：

```bash
# 示例 A：OpenAI 官方接口
export OPENAI_API_KEY="sk-..."
python3 scripts/run_harbor_api.py \
  --model gpt-5.4 \
  --judge-model gpt-5.4 \
  --arms arm-a arm-b \
  --repeat 1 \
  --workers 4

# 示例 B：通过 OpenRouter 跑任意模型（Claude / Gemini / 开源模型），并指定独立盲评模型
export OPENAI_API_KEY="sk-or-..."
export OPENAI_BASE_URL="https://openrouter.ai/api/v1"
python3 scripts/run_harbor_api.py \
  --model anthropic/claude-opus-4.5 \
  --judge-model openai/gpt-5.4 \
  --arms arm-a arm-b \
  --repeat 1 \
  --workers 4
```

若只想先收集生成文本与 Layer 1 确定性检查（稍后统一人工或跨模型盲评），加 `--skip-judge` 即可。所有输出落在 `jobs/<run_id>/`，支持 `--resume` 断点续跑。

---

## 3. 使用标准 Harbor 1.4（Docker 容器）

仓库已包含由 [scripts/build_harbor.py](../scripts/build_harbor.py) 生成的标准 Harbor 1.4 任务目录：
- [harbor/arm-a/dataset.toml](../harbor/arm-a/dataset.toml)（无额外去套话提示）
- [harbor/arm-b/dataset.toml](../harbor/arm-b/dataset.toml)（附带对应版本的去套话段落）

安装 Harbor 并具备 Docker 权限后可直接运行：

```bash
# 安装 Harbor
curl -LsSf https://astral.sh/uv/install.sh | sh
uv tool install harbor

# 运行 Arm A / Arm B
export OPENAI_API_KEY="sk-..."
harbor run -p harbor/arm-a/tasks -a codex -m openai/gpt-5.4
harbor run -p harbor/arm-b/tasks -a codex -m openai/gpt-5.4
```

每个 Harbor 任务内的 `tests/verify.py` 默认离线运行 Layer 1 确定性检查（`hard_ok`、字数、零宽字符、S1 字面扫描），不经语义评审永不给出 `reward=1.0`。若传入 `SLOP_REVIEW_JSON` 或在联网 verifier 中传入 `OPENAI_API_KEY`，会自动完成 Layer 2 `strict-v1` 语义校验并写入 `/logs/verifier/reward.json`。

---

## 4. 使用本地 CLI 重跑 Pilot（与本次归档完全一致的脚本）

如果本机已登录对应的 CLI 工具，可直接用与 `results/pilot-2026-12` 相同的脚本重跑：

```bash
# GPT (Codex CLI)
python3 scripts/run_harbor_codex.py --arms arm-a arm-b --repeat 1 --workers 4

# Claude (Claude Code CLI)
python3 scripts/run_harbor_claude.py --arms arm-a arm-b --repeat 1 --workers 4

# Gemini (agy CLI)
python3 scripts/run_harbor_gemini.py --arms arm-a arm-b --repeat 1 --workers 4

# 用 Claude 盲评交叉复核任意已有 job 目录
python3 scripts/cross_judge_claude.py --job-dir jobs/<run_id> --workers 4
```
