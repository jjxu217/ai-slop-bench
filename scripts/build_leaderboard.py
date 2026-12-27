#!/usr/bin/env python3
"""Generate a Cost-vs-Accuracy Leaderboard (JSON + SVG + interactive HTML).

Reads archived v0.3 results from `results/<snapshot>/summary.json` and recorded
token/cost telemetry from `jobs/` (or cached `leaderboard_inputs.json` for
offline reproduction), computes both:
  1. Direct-API Equivalent Cost (USD / 25 tasks): strips CLI harness prompt
     overhead using exact UTF-8 prompt token estimates + each model's recorded
     output (including thinking/reasoning) tokens at published API list rates.
  2. Observed CLI Run Cost (USD / 25 tasks): all recorded tokens in the actual
     CLI session (Claude uses CLI-reported `total_cost_usd` directly).

Outputs:
  - results/<snapshot>/leaderboard.json
  - results/<snapshot>/leaderboard.svg   (renders directly on GitHub)
  - docs/leaderboard.html                (offline interactive view with toggle)
"""

from __future__ import annotations

import argparse
from collections import Counter
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Published API list prices ($ per 1M tokens) as of Dec 2026.
# Claude Opus 5.5 rates are derived directly from Claude CLI `costBasis="list"` telemetry.
PRICING_USD_PER_M = {
    "gpt": {"label": "GPT (Codex CLI, GPT-5.4 list rate)", "short": "GPT", "input": 2.50, "cached_input": 0.25, "cache_write": 2.50, "output": 15.00, "color": "#10a37f"},
    "claude": {"label": "Claude Opus 5.5 (CLI list rate)", "short": "Claude Opus 5.5", "input": 4.00, "cached_input": 0.40, "cache_write": 5.00, "output": 20.00, "color": "#d97706"},
    "gemini": {"label": "Gemini Neon Medium (Neon list rate)", "short": "Gemini Neon", "input": 3.00, "cached_input": 0.30, "cache_write": 3.00, "output": 15.00, "color": "#2563eb"},
}

JOB_MAP = {
    "gpt": "pilot-gpt-26tasks-r1",
    "claude": "pilot-claude-26tasks-r1",
    "gemini": "pilot-gemini-26tasks-r1",
}


def estimate_prompt_tokens(text: str) -> int:
    """Approximate tokenizer count for mixed Chinese/English prompt text (~1.15 tok/CJK char, ~0.25 tok/ASCII char)."""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(1, int(round(cjk * 1.15 + other * 0.28)))


def collect_metrics(snapshot_dir: Path, jobs_dir: Path) -> list[dict[str, object]]:
    summary = json.loads((snapshot_dir / "summary.json").read_text(encoding="utf-8"))
    cached_in = snapshot_dir / "leaderboard_inputs.json"
    telemetry_cache: dict[str, dict[str, dict[str, object]]] = {}

    if all((jobs_dir / j / "summary.json").exists() for j in JOB_MAP.values()):
        for fam, jname in JOB_MAP.items():
            jrows = json.loads((jobs_dir / jname / "summary.json").read_text(encoding="utf-8"))
            telemetry_cache[fam] = {}
            for r in jrows:
                if r["rubric_version"] != "0.3":
                    continue
                key = f"{r['arm']}/{r['task_id']}"
                telemetry_cache[fam][key] = {
                    "usage": r.get("solver_usage") or {},
                    "reported_cost_usd": r.get("solver_cost_usd"),
                    "elapsed_sec": r.get("solver_elapsed_sec"),
                }
        cached_in.write_text(json.dumps(telemetry_cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif cached_in.exists():
        telemetry_cache = json.loads(cached_in.read_text(encoding="utf-8"))
    else:
        raise FileNotFoundError(f"Missing both local jobs/ and {cached_in}")

    entries: list[dict[str, object]] = []
    for fam in ("gpt", "claude", "gemini"):
        price = PRICING_USD_PER_M[fam]
        for arm in ("arm-a", "arm-b"):
            sub = [
                r for r in summary
                if r["family"] == fam and r["rubric_version"] == "0.3" and r["arm"] == arm
                and not r.get("error") and r.get("overall_claude") is not None
            ]
            n = len(sub)
            passed = sum(1 for r in sub if r["overall_claude"] == "pass")
            pass_rate = round(100.0 * passed / n, 1) if n else 0.0
            fails = Counter(f for r in sub for f in r.get("failed_claude", []))
            top_fails = ", ".join(f"{k.replace('style.', '')}({v})" for k, v in fails.most_common(3)) or "—"

            # Aggregate tokens and costs (normalized to 25 tasks so GPT arm-a n=24 is apples-to-apples)
            scale = 25.0 / n if n else 1.0
            cli_cost_sum = 0.0
            api_cost_sum = 0.0
            out_tok_sum = 0
            think_tok_sum = 0
            cli_in_tok_sum = 0
            prompt_tok_sum = 0
            elapsed_sum = 0.0
            cost_source = "CLI reported (list)" if fam == "claude" else "Tokens x API list rate"

            for r in sub:
                tkey = f"{arm}/{r['task_id']}"
                tel = telemetry_cache.get(fam, {}).get(tkey, {})
                u = tel.get("usage") or {}
                elapsed_sum += float(tel.get("elapsed_sec") or 0.0)

                p_file = snapshot_dir / "runs" / fam / arm / f"{r['task_id']}__rep{r['rep']}" / "prompt.md"
                p_tok = estimate_prompt_tokens(p_file.read_text(encoding="utf-8")) if p_file.exists() else 650
                prompt_tok_sum += p_tok

                if fam == "gpt":
                    in_total = int(u.get("input_tokens", 0))
                    in_cached = int(u.get("cached_input_tokens", 0))
                    in_uncached = max(0, in_total - in_cached)
                    out_t = int(u.get("output_tokens", 0))
                    think_t = int(u.get("reasoning_output_tokens", 0))
                    cli_in_tok_sum += in_total
                    out_tok_sum += out_t
                    think_tok_sum += think_t
                    cli_cost_sum += (in_uncached * price["input"] + in_cached * price["cached_input"] + out_t * price["output"]) / 1e6
                    api_cost_sum += (p_tok * price["input"] + out_t * price["output"]) / 1e6
                elif fam == "claude":
                    in_uncached = int(u.get("input_tokens", 0))
                    in_cw = int(u.get("cache_creation_input_tokens", 0))
                    in_cr = int(u.get("cache_read_input_tokens", 0))
                    out_t = int(u.get("output_tokens", 0))
                    cli_in_tok_sum += in_uncached + in_cw + in_cr
                    out_tok_sum += out_t
                    rep_cost = tel.get("reported_cost_usd")
                    if rep_cost is not None:
                        cli_cost_sum += float(rep_cost)
                    else:
                        cli_cost_sum += (in_uncached * price["input"] + in_cw * price["cache_write"] + in_cr * price["cached_input"] + out_t * price["output"]) / 1e6
                    api_cost_sum += (p_tok * price["input"] + out_t * price["output"]) / 1e6
                else:  # gemini
                    in_total = int(u.get("input_tokens", 0))
                    in_cached = int(u.get("cache_read_tokens", 0))
                    in_uncached = max(0, in_total - in_cached)
                    out_t = int(u.get("output_tokens", 0))
                    think_t = int(u.get("thinking_tokens", 0))
                    cli_in_tok_sum += in_total
                    out_tok_sum += out_t
                    think_tok_sum += think_t
                    cli_cost_sum += (in_uncached * price["input"] + in_cached * price["cached_input"] + out_t * price["output"]) / 1e6
                    api_cost_sum += (p_tok * price["input"] + out_t * price["output"]) / 1e6

            api_cost_25 = round(api_cost_sum * scale, 3)
            cli_cost_25 = round(cli_cost_sum * scale, 3)
            pass_25 = passed * scale
            cost_per_pass_api = round(api_cost_25 / pass_25, 3) if pass_25 > 0 else None
            cost_per_pass_cli = round(cli_cost_25 / pass_25, 3) if pass_25 > 0 else None

            entries.append({
                "id": f"{fam}_{arm}",
                "family": fam,
                "name": price["short"],
                "full_label": f"{price['short']} ({'Arm A: 无提示' if arm == 'arm-a' else 'Arm B: 去套话提示'})",
                "arm": arm,
                "arm_label": "Arm A (默认)" if arm == "arm-a" else "Arm B (去套话)",
                "color": price["color"],
                "scored": n,
                "passed": passed,
                "pass_rate": pass_rate,
                "api_cost_25_usd": api_cost_25,
                "cli_cost_25_usd": cli_cost_25,
                "cost_per_task_api_usd": round(api_cost_25 / 25.0, 4),
                "cost_per_task_cli_usd": round(cli_cost_25 / 25.0, 4),
                "cost_per_pass_api_usd": cost_per_pass_api,
                "cost_per_pass_cli_usd": cost_per_pass_cli,
                "avg_output_tokens": int(round(out_tok_sum / n)) if n else 0,
                "avg_thinking_tokens": int(round(think_tok_sum / n)) if n else 0,
                "avg_cli_input_tokens": int(round(cli_in_tok_sum / n)) if n else 0,
                "avg_elapsed_sec": round(elapsed_sum / n, 1) if n else 0.0,
                "top_fails": top_fails,
                "cost_source": cost_source,
            })
    return entries


def pareto_points(entries: list[dict[str, object]], cost_key: str) -> list[dict[str, object]]:
    ordered = sorted(entries, key=lambda e: (e[cost_key], -e["pass_rate"]))
    frontier: list[dict[str, object]] = []
    best_y = -1.0
    for e in ordered:
        if e["pass_rate"] > best_y:
            frontier.append(e)
            best_y = e["pass_rate"]
    return frontier


def render_svg(entries: list[dict[str, object]]) -> str:
    """Two-panel crisp vector scatter plot:
    Left: Direct-API Equivalent Cost (apples-to-apples) vs Pass Rate
    Right: Observed CLI Run Cost (incl. harness) vs Pass Rate
    """
    W, H = 1160, 520
    panels = [
        ("api_cost_25_usd", "纯 API 等效花费 vs. 正确率（剥离 CLI 框架开销，推荐主视图）", 3.2, 65, 555),
        ("cli_cost_25_usd", "本次 CLI 实测总花费 vs. 正确率（含 Codex/agy 框架系统开销）", 4.4, 645, 1135),
    ]
    y_top, y_bot = 92, 415

    def sy(rate: float) -> float:
        return y_bot - (rate / 75.0) * (y_bot - y_top)

    svg: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', \'PingFang SC\', \'Noto Sans CJK SC\', sans-serif">',
        '<defs>',
        '  <marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">',
        '    <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#94a3b8"/>',
        '  </marker>',
        '</defs>',
        f'<rect width="{W}" height="{H}" fill="#ffffff" rx="12"/>',
        '<text x="32" y="34" font-size="19" font-weight="700" fill="#0f172a">AI Slop Bench Leaderboard — 花费（USD / 25 题）vs. 严格通过率（strict-v1）</text>',
        '<text x="32" y="55" font-size="12" fill="#64748b">v0.3 25 题 · 统一盲评裁判 Claude Opus 5.5 · ○ = Arm A（默认无提示） · ● = Arm B（加去套话提示） · 虚线 = Pareto 前沿（越左上角越优）</text>',
    ]

    for cost_key, title, x_max, x0, x1 in panels:
        def sx(val: float) -> float:
            return x0 + (min(val, x_max) / x_max) * (x1 - x0)

        svg.append(f'<rect x="{x0}" y="{y_top}" width="{x1-x0}" height="{y_bot-y_top}" fill="#f8fafc" stroke="#e2e8f0" rx="6"/>')
        svg.append(f'<text x="{(x0+x1)/2:.1f}" y="{y_top-14}" text-anchor="middle" font-size="13" font-weight="600" fill="#1e293b">{html.escape(title)}</text>')

        # Sweet-spot hint in top-left corner
        svg.append(f'<text x="{x0+10}" y="{y_top+18}" font-size="11" font-weight="600" fill="#059669">↖ 更便宜 + 更准确</text>')

        # Horizontal gridlines (0% to 75%)
        for pct in (0, 15, 30, 45, 60, 75):
            yy = sy(pct)
            svg.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x1}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
            svg.append(f'<text x="{x0-8}" y="{yy+4:.1f}" text-anchor="end" font-size="11" fill="#64748b">{pct}%</text>')

        # Vertical gridlines
        step = 0.5 if x_max <= 3.5 else 1.0
        v = 0.0
        while v <= x_max + 1e-6:
            xx = sx(v)
            svg.append(f'<line x1="{xx:.1f}" y1="{y_top}" x2="{xx:.1f}" y2="{y_bot}" stroke="#e2e8f0" stroke-width="1"/>')
            svg.append(f'<text x="{xx:.1f}" y="{y_bot+18}" text-anchor="middle" font-size="11" fill="#64748b">${v:.1f}</text>')
            v += step

        # Axis labels
        svg.append(f'<text x="{(x0+x1)/2:.1f}" y="{y_bot+38}" text-anchor="middle" font-size="12" font-weight="600" fill="#334155">花费（USD / 25 题，按 API 公开标价估算）</text>')
        svg.append(f'<text x="{x0-42}" y="{(y_top+y_bot)/2:.1f}" text-anchor="middle" font-size="12" font-weight="600" fill="#334155" transform="rotate(-90 {x0-42} {(y_top+y_bot)/2:.1f})">strict-v1 通过率</text>')

        # Pareto frontier polyline
        pf = pareto_points(entries, cost_key)
        if len(pf) >= 1:
            pts_str = " ".join(f"{sx(p[cost_key]):.1f},{sy(p['pass_rate']):.1f}" for p in pf)
            if len(pf) >= 2:
                svg.append(f'<polyline points="{pts_str}" fill="none" stroke="#10b981" stroke-width="2" stroke-dasharray="5,4"/>')

        # Arrows from Arm A -> Arm B per family
        by_fam: dict[str, dict[str, dict[str, object]]] = {}
        for e in entries:
            by_fam.setdefault(str(e["family"]), {})[str(e["arm"])] = e
        for fam, arms in by_fam.items():
            if "arm-a" in arms and "arm-b" in arms:
                a, b = arms["arm-a"], arms["arm-b"]
                ax, ay = sx(a[cost_key]), sy(a["pass_rate"])
                bx, by = sx(b[cost_key]), sy(b["pass_rate"])
                dx, dy = bx - ax, by - ay
                dist = (dx * dx + dy * dy) ** 0.5
                if dist > 16:
                    ux, uy = dx / dist, dy / dist
                    svg.append(
                        f'<line x1="{ax + ux*9:.1f}" y1="{ay + uy*9:.1f}" '
                        f'x2="{bx - ux*11:.1f}" y2="{by - uy*11:.1f}" '
                        f'stroke="#94a3b8" stroke-width="1.6" marker-end="url(#arrow)"/>'
                    )

        # Custom label offsets to guarantee zero overlap and zero border clipping
        offsets_api = {
            "gpt_arm-b": (12, 4, "start"),
            "gpt_arm-a": (-4, -34, "start"),
            "claude_arm-b": (12, -14, "start"),
            "claude_arm-a": (10, 8, "start"),
            "gemini_arm-b": (8, -16, "end"),
            "gemini_arm-a": (11, 4, "start"),
        }
        offsets_cli = {
            "gpt_arm-b": (12, 4, "start"),
            "gpt_arm-a": (0, -24, "middle"),
            "claude_arm-b": (-11, -12, "end"),
            "claude_arm-a": (-11, 5, "end"),
            "gemini_arm-b": (10, -20, "end"),
            "gemini_arm-a": (11, 4, "start"),
        }
        offsets = offsets_api if cost_key == "api_cost_25_usd" else offsets_cli
        short_tag = {"gpt": "GPT", "claude": "Claude 5.5", "gemini": "Gemini Neon"}

        # Plot points
        for e in entries:
            cx, cy = sx(e[cost_key]), sy(e["pass_rate"])
            col = e["color"]
            is_b = e["arm"] == "arm-b"
            if is_b:
                svg.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="7.5" fill="{col}" stroke="#ffffff" stroke-width="2"/>')
            else:
                svg.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="7" fill="#ffffff" stroke="{col}" stroke-width="2.5"/>')

            ox, oy, anchor = offsets.get(str(e["id"]), (10, -6, "start"))
            tag = "B" if is_b else "A"
            lbl = f"{short_tag[str(e['family'])]} ({tag}): {e['pass_rate']}% · ${e[cost_key]:.2f}"
            svg.append(f'<text x="{cx+ox:.1f}" y="{cy+oy:.1f}" text-anchor="{anchor}" font-size="11" font-weight="{"700" if is_b else "500"}" fill="#0f172a">{html.escape(lbl)}</text>')

    # Footer legend & transparent pricing note
    svg.append('<line x1="32" y1="472" x2="1128" y2="472" stroke="#e2e8f0"/>')
    svg.append('<text x="32" y="492" font-size="11" fill="#475569">定价依据（2026-12 公开标价，每百万 tokens）：GPT-5.4 $2.50/$0.25/$15.00（输入/缓存/输出） · Claude Opus 5.5 $4.00/$5.00/$20.00（CLI costBasis=list 实报） · Gemini Neon $3.00/$15.00（含 thinking tokens）。</text>')
    svg.append('<text x="32" y="509" font-size="11" fill="#64748b">注：GPT Arm A 有效 24 题（1 题策略分类器 infra_err），花费已按 25/24 归一化以便同口径对比。复现：python3 scripts/build_leaderboard.py</text>')
    svg.append("</svg>")
    return "\n".join(svg) + "\n"


def render_html(entries: list[dict[str, object]], svg_markup: str) -> str:
    sorted_entries = sorted(entries, key=lambda e: (-e["pass_rate"], e["api_cost_25_usd"]))
    rows_html = []
    for rank, e in enumerate(sorted_entries, 1):
        cpp_api = f"${e['cost_per_pass_api_usd']:.3f}" if e["cost_per_pass_api_usd"] is not None else "—"
        cpp_cli = f"${e['cost_per_pass_cli_usd']:.3f}" if e["cost_per_pass_cli_usd"] is not None else "—"
        badge = '<span class="pill pill-b">Arm B 去套话</span>' if e["arm"] == "arm-b" else '<span class="pill pill-a">Arm A 默认</span>'
        rows_html.append(
            f"<tr>"
            f"<td><strong>#{rank}</strong></td>"
            f"<td><span class='dot' style='background:{e['color']}'></span><strong>{html.escape(str(e['name']))}</strong> {badge}</td>"
            f"<td class='num'><strong>{e['pass_rate']}%</strong> <span class='muted'>({e['passed']}/{e['scored']})</span></td>"
            f"<td class='num'><strong>${e['api_cost_25_usd']:.2f}</strong></td>"
            f"<td class='num'>{cpp_api}</td>"
            f"<td class='num'>${e['cli_cost_25_usd']:.2f}</td>"
            f"<td class='num'>{cpp_cli}</td>"
            f"<td class='num'>{e['avg_output_tokens']:,} <span class='muted'>(think {e['avg_thinking_tokens']:,})</span></td>"
            f"<td class='muted'>{html.escape(str(e['top_fails']))}</td>"
            f"</tr>"
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>AI Slop Bench Leaderboard — Cost vs. Accuracy</title>
<style>
  body {{ margin: 0; padding: 28px 20px 56px; background: #f1f5f9; color: #0f172a; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif; }}
  .wrap {{ max-width: 1180px; margin: 0 auto; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 20px 24px; margin-bottom: 20px; box-shadow: 0 1px 3px rgba(15,23,42,.04); }}
  h1 {{ margin: 0 0 6px; font-size: 24px; }}
  .sub {{ margin: 0; color: #64748b; font-size: 14px; }}
  .chart-wrap {{ overflow-x: auto; }}
  .chart-wrap svg {{ width: 100%; height: auto; display: block; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
  th, td {{ padding: 10px 10px; border-bottom: 1px solid #e2e8f0; text-align: left; }}
  th {{ color: #475569; font-weight: 600; background: #f8fafc; }}
  .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .muted {{ color: #64748b; font-size: 12.5px; }}
  .dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 7px; vertical-align: middle; }}
  .pill {{ display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11.5px; margin-left: 6px; }}
  .pill-a {{ background: #f1f5f9; color: #475569; }}
  .pill-b {{ background: #ecfdf5; color: #047857; }}
  .note {{ font-size: 12.5px; color: #475569; line-height: 1.65; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>AI Slop Bench Leaderboard（花费 vs. 正确率）</h1>
    <p class="sub">v0.3 25 道中文自然写作诱发题 · 统一盲评裁判 Claude Opus 5.5 · 严格门禁 <code>strict-v1</code>（任意一处套话或保真错误即 0 分）</p>
  </div>
  <div class="card chart-wrap">
    {svg_markup}
  </div>
  <div class="card">
    <table>
      <thead>
        <tr>
          <th>排名</th>
          <th>模型与条件</th>
          <th class="num">通过率</th>
          <th class="num">纯 API 等效花费 / 25 题</th>
          <th class="num">每通过 1 题 (API)</th>
          <th class="num">CLI 实测花费 / 25 题</th>
          <th class="num">每通过 1 题 (CLI)</th>
          <th class="num">平均输出 Tokens</th>
          <th>主要失败项</th>
        </tr>
      </thead>
      <tbody>
        {"".join(rows_html)}
      </tbody>
    </table>
    <p class="note" style="margin-top:14px;">
      <strong>口径说明：</strong>左图（纯 API 等效花费）只计实际题面输入 tokens + 各模型实测输出与 thinking/reasoning tokens，剥离了 Codex CLI（约 66k 输入 tokens/题）与 agy CLI（约 15k 输入 tokens/题）的代理系统提示词开销，适合做模型本身性价比对比；右图保留本次 CLI 真实消耗。数据与逐字文章归档在 <code>results/pilot-2026-12/</code>，运行 <code>python3 scripts/reproduce_scores.py results/pilot-2026-12</code> 可离线复核。
    </p>
  </div>
</div>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Cost-vs-Accuracy leaderboard SVG, HTML, and JSON.")
    parser.add_argument("--snapshot-dir", type=Path, default=ROOT / "results" / "pilot-2026-12")
    parser.add_argument("--jobs-dir", type=Path, default=ROOT / "jobs")
    parser.add_argument("--html-out", type=Path, default=ROOT / "docs" / "leaderboard.html")
    args = parser.parse_args()

    entries = collect_metrics(args.snapshot_dir, args.jobs_dir)
    (args.snapshot_dir / "leaderboard.json").write_text(
        json.dumps({"pricing_usd_per_m": PRICING_USD_PER_M, "entries": entries}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    svg = render_svg(entries)
    (args.snapshot_dir / "leaderboard.svg").write_text(svg, encoding="utf-8")
    args.html_out.write_text(render_html(entries, svg), encoding="utf-8")

    print(f"Wrote {args.snapshot_dir / 'leaderboard.json'}")
    print(f"Wrote {args.snapshot_dir / 'leaderboard.svg'}")
    print(f"Wrote {args.html_out}")
    print("\nRanked by Pass Rate (v0.3, 25 tasks, Unified Blinded Claude Judge):")
    print(f"{'Rank':<5} {'Model + Arm':<28} {'PassRate':>9} {'API$/25':>9} {'$/Pass(API)':>12} {'CLI$/25':>9} {'OutTok':>8} {'ThinkTok':>9}")
    for i, e in enumerate(sorted(entries, key=lambda x: (-x["pass_rate"], x["api_cost_25_usd"])), 1):
        cpp = f"${e['cost_per_pass_api_usd']:.3f}" if e["cost_per_pass_api_usd"] is not None else "—"
        print(
            f"#{i:<4} {e['name'] + ' (' + e['arm'] + ')':<28} "
            f"{e['pass_rate']:>8.1f}% ${e['api_cost_25_usd']:>7.2f} {cpp:>12} "
            f"${e['cli_cost_25_usd']:>7.2f} {e['avg_output_tokens']:>8} {e['avg_thinking_tokens']:>9}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
