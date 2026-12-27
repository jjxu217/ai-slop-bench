#!/usr/bin/env python3
"""Generate a clean, zero-overlap Cost-vs-Accuracy Leaderboard (JSON + SVGs + HTML).

Reads archived v0.3 results from `results/<snapshot>/summary.json` and recorded
token/cost telemetry from `jobs/` (or cached `leaderboard_inputs.json` for
offline reproduction), computing both:
  1. Direct-API Equivalent Cost (USD / 25 tasks): strips CLI harness prompt
     overhead using prompt token estimates + each model's recorded output
     (including thinking/reasoning) tokens at published API list rates.
  2. Observed CLI Run Cost (USD / 25 tasks): all recorded tokens in the actual
     CLI session (Claude uses CLI-reported `total_cost_usd` directly).

Outputs:
  - results/<snapshot>/leaderboard.json
  - results/<snapshot>/leaderboard.svg      (primary Direct-API Cost chart)
  - results/<snapshot>/leaderboard_cli.svg  (Observed CLI Run Cost chart)
  - docs/leaderboard.html                   (offline interactive view with both)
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
    "gpt": {
        "label": "OpenAI gpt-6.3-astra (effort=none, Codex CLI)",
        "short": "gpt-6.3-astra",
        "series": "OpenAI GPT-6.3",
        "effort": "none",
        "input": 8.00,
        "cached_input": 0.40,
        "cache_write": 8.00,
        "output": 40.00,
        "color": "#059669",
        "soft": "#ecfdf5",
    },
    "claude": {
        "label": "Anthropic claude-opus-5-5 (CLI default)",
        "short": "claude-opus-5-5",
        "series": "Anthropic Claude 5.5",
        "effort": "default",
        "input": 4.00,
        "cached_input": 0.40,
        "cache_write": 5.00,
        "output": 20.00,
        "color": "#d97706",
        "soft": "#fffbeb",
    },
    "gemini": {
        "label": "Google gemini-4-neon-medium (effort=medium)",
        "short": "gemini-4-neon-medium",
        "series": "Google Gemini 4 Neon",
        "effort": "medium",
        "input": 3.00,
        "cached_input": 0.30,
        "cache_write": 3.00,
        "output": 15.00,
        "color": "#2563eb",
        "soft": "#eff6ff",
    },
}

JOB_MAP = {
    "gpt": "pilot-gpt-26tasks-r1",
    "claude": "pilot-claude-26tasks-r1",
    "gemini": "pilot-gemini-26tasks-r1",
}


def estimate_prompt_tokens(text: str) -> int:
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
                think_override = None
                if fam == "claude":
                    raw_p = jobs_dir / jname / r["arm"] / f"{r['task_id']}__rep{r['rep']}" / "solver_raw.json"
                    if raw_p.exists():
                        raw_d = json.loads(raw_p.read_text(encoding="utf-8"))
                        mu = raw_d.get("modelUsage") or {}
                        if mu:
                            think_override = int(next(iter(mu.values())).get("thinkingTokens", 0))
                telemetry_cache[fam][key] = {
                    "usage": r.get("solver_usage") or {},
                    "reported_cost_usd": r.get("solver_cost_usd"),
                    "elapsed_sec": r.get("solver_elapsed_sec"),
                    "thinking_tokens_override": think_override,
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

            scale = 25.0 / n if n else 1.0
            cli_cost_sum = 0.0
            api_cost_sum = 0.0
            out_tok_sum = 0
            think_tok_sum = 0
            cli_in_tok_sum = 0
            elapsed_sum = 0.0

            for r in sub:
                tkey = f"{arm}/{r['task_id']}"
                tel = telemetry_cache.get(fam, {}).get(tkey, {})
                u = tel.get("usage") or {}
                elapsed_sum += float(tel.get("elapsed_sec") or 0.0)

                p_file = snapshot_dir / "runs" / fam / arm / f"{r['task_id']}__rep{r['rep']}" / "prompt.md"
                p_tok = estimate_prompt_tokens(p_file.read_text(encoding="utf-8")) if p_file.exists() else 650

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
                    think_t = int(tel.get("thinking_tokens_override") or 0)
                    cli_in_tok_sum += in_uncached + in_cw + in_cr
                    out_tok_sum += out_t
                    think_tok_sum += think_t
                    rep_cost = tel.get("reported_cost_usd")
                    if rep_cost is not None:
                        cli_cost_sum += float(rep_cost)
                    else:
                        cli_cost_sum += (in_uncached * price["input"] + in_cw * price["cache_write"] + in_cr * price["cached_input"] + out_t * price["output"]) / 1e6
                    api_cost_sum += (p_tok * price["input"] + out_t * price["output"]) / 1e6
                else:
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

            entries.append({
                "id": f"{fam}_{arm}",
                "family": fam,
                "series": price["series"],
                "name": price["short"],
                "effort": price["effort"],
                "arm": arm,
                "arm_label": "Arm A (默认)" if arm == "arm-a" else "Arm B (去套话)",
                "color": price["color"],
                "soft": price["soft"],
                "scored": n,
                "passed": passed,
                "pass_rate": pass_rate,
                "api_cost_25_usd": api_cost_25,
                "cli_cost_25_usd": cli_cost_25,
                "cost_per_task_api_usd": round(api_cost_25 / 25.0, 4),
                "cost_per_task_cli_usd": round(cli_cost_25 / 25.0, 4),
                "cost_per_pass_api_usd": round(api_cost_25 / pass_25, 3) if pass_25 > 0 else None,
                "cost_per_pass_cli_usd": round(cli_cost_25 / pass_25, 3) if pass_25 > 0 else None,
                "avg_output_tokens": int(round(out_tok_sum / n)) if n else 0,
                "avg_thinking_tokens": int(round(think_tok_sum / n)) if n else 0,
                "avg_cli_input_tokens": int(round(cli_in_tok_sum / n)) if n else 0,
                "avg_elapsed_sec": round(elapsed_sum / n, 1) if n else 0.0,
                "top_fails": top_fails,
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


def draw_callout(
    svg: list[str],
    *,
    cx: float,
    cy: float,
    bx: float,
    by: float,
    bw: float,
    bh: float,
    line1: str,
    line2: str,
    color: str,
    soft: str,
    is_b: bool,
) -> None:
    """Draw a rounded callout card with a clean leader line to (cx, cy)."""
    # Anchor leader line to the edge of the box closest to (cx, cy)
    ax = max(bx, min(cx, bx + bw))
    ay = max(by, min(cy, by + bh))
    dx, dy = cx - ax, cy - ay
    dist = (dx * dx + dy * dy) ** 0.5
    if dist > 11:
        ux, uy = dx / dist, dy / dist
        lx2, ly2 = cx - ux * 10, cy - uy * 10
        svg.append(
            f'<line x1="{ax:.1f}" y1="{ay:.1f}" x2="{lx2:.1f}" y2="{ly2:.1f}" '
            f'stroke="{color}" stroke-width="1.3" stroke-opacity="0.55"/>'
        )

    bg = soft if is_b else "#ffffff"
    stroke_w = "1.6" if is_b else "1.1"
    svg.append(
        f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
        f'rx="8" fill="{bg}" stroke="{color}" stroke-opacity="{"0.65" if is_b else "0.4"}" stroke-width="{stroke_w}"/>'
    )
    svg.append(
        f'<text x="{bx + 10:.1f}" y="{by + 17:.1f}" font-size="12" font-weight="700" fill="#0f172a">{html.escape(line1)}</text>'
    )
    svg.append(
        f'<text x="{bx + 10:.1f}" y="{by + 34:.1f}" font-size="11.5" font-weight="500" fill="#334155">{html.escape(line2)}</text>'
    )


def render_single_chart_svg(
    entries: list[dict[str, object]],
    *,
    cost_key: str,
    cpp_key: str,
    title: str,
    subtitle: str,
    x_max: float,
    x_step: float,
    callouts: dict[str, tuple[float, float, float]],
    footer_note: str,
) -> str:
    W, H = 980, 580
    x0, x1 = 84, 944
    y_top, y_bot = 112, 476
    y_max = 75.0

    def sx(val: float) -> float:
        return x0 + (min(val, x_max) / x_max) * (x1 - x0)

    def sy(rate: float) -> float:
        return y_bot - (rate / y_max) * (y_bot - y_top)

    svg: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
        'font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', \'Noto Sans CJK SC\', \'PingFang SC\', sans-serif">',
        '<defs>',
        '  <marker id="arr" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">',
        '    <path d="M 0 1.2 L 8.5 5 L 0 8.8 z" fill="#64748b"/>',
        '  </marker>',
        '</defs>',
        f'<rect width="{W}" height="{H}" fill="#ffffff" rx="14"/>',
        f'<text x="34" y="38" font-size="20" font-weight="700" fill="#0f172a">{html.escape(title)}</text>',
        f'<text x="34" y="60" font-size="12.5" fill="#64748b">{html.escape(subtitle)}</text>',
        # Clean legend strip
        '<rect x="34" y="72" width="910" height="28" rx="6" fill="#f8fafc" stroke="#e2e8f0"/>',
        '<circle cx="48" cy="86" r="4.8" fill="#ffffff" stroke="#475569" stroke-width="2"/>',
        '<text x="59" y="90" font-size="11" fill="#334155">Arm A (默认)</text>',
        '<circle cx="144" cy="86" r="5" fill="#475569"/>',
        '<text x="155" y="90" font-size="11" fill="#334155">Arm B (去套话)</text>',
        '<line x1="252" y1="86" x2="276" y2="86" stroke="#64748b" stroke-width="1.6" marker-end="url(#arr)"/>',
        '<text x="283" y="90" font-size="11" fill="#334155">A→B</text>',
        '<line x1="322" y1="86" x2="348" y2="86" stroke="#059669" stroke-width="2" stroke-dasharray="5,4"/>',
        '<text x="355" y="90" font-size="11" fill="#334155">Pareto 前沿</text>',
        '<circle cx="446" cy="86" r="4.8" fill="#059669"/><text x="456" y="90" font-size="11" font-weight="600" fill="#059669">gpt-6.3-astra (effort=none)</text>',
        '<circle cx="622" cy="86" r="4.8" fill="#d97706"/><text x="632" y="90" font-size="11" font-weight="600" fill="#d97706">claude-opus-5-5</text>',
        '<circle cx="746" cy="86" r="4.8" fill="#2563eb"/><text x="756" y="90" font-size="11" font-weight="600" fill="#2563eb">gemini-4-neon-medium</text>',
        # Plot area
        f'<rect x="{x0}" y="{y_top}" width="{x1-x0}" height="{y_bot-y_top}" fill="#f8fafc" stroke="#cbd5e1" rx="8"/>',
        f'<rect x="{x0+12}" y="{y_top+12}" width="136" height="24" rx="12" fill="#ecfdf5" stroke="#a7f3d0"/>',
        f'<text x="{x0+80}" y="{y_top+28}" text-anchor="middle" font-size="11.5" font-weight="600" fill="#047857">↖ 更便宜 + 更准确</text>',
    ]

    # Gridlines Y
    for pct in (0, 15, 30, 45, 60, 75):
        yy = sy(pct)
        svg.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x1}" y2="{yy:.1f}" stroke="#e2e8f0" stroke-width="1"/>')
        svg.append(f'<text x="{x0-10}" y="{yy+4:.1f}" text-anchor="end" font-size="12" fill="#64748b">{pct}%</text>')

    # Gridlines X
    v = 0.0
    while v <= x_max + 1e-6:
        xx = sx(v)
        svg.append(f'<line x1="{xx:.1f}" y1="{y_top}" x2="{xx:.1f}" y2="{y_bot}" stroke="#e2e8f0" stroke-width="1"/>')
        svg.append(f'<text x="{xx:.1f}" y="{y_bot+20}" text-anchor="middle" font-size="12" fill="#64748b">${v:.1f}</text>')
        v += x_step

    # Axis titles
    svg.append(f'<text x="{(x0+x1)/2:.1f}" y="{y_bot+44}" text-anchor="middle" font-size="13" font-weight="600" fill="#334155">花费（USD / 25 题，按 2026-12 公开 API 标价估算）</text>')
    svg.append(f'<text x="26" y="{(y_top+y_bot)/2:.1f}" text-anchor="middle" font-size="13" font-weight="600" fill="#334155" transform="rotate(-90 26 {(y_top+y_bot)/2:.1f})">strict-v1 通过率（%）</text>')

    # Pareto frontier
    pf = pareto_points(entries, cost_key)
    if len(pf) >= 2:
        pts_str = " ".join(f"{sx(p[cost_key]):.1f},{sy(p['pass_rate']):.1f}" for p in pf)
        svg.append(f'<polyline points="{pts_str}" fill="none" stroke="#059669" stroke-width="2.2" stroke-dasharray="6,4" opacity="0.85"/>')

    # Arrows Arm A -> Arm B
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
            if dist > 18:
                ux, uy = dx / dist, dy / dist
                svg.append(
                    f'<line x1="{ax + ux*10:.1f}" y1="{ay + uy*10:.1f}" '
                    f'x2="{bx - ux*12:.1f}" y2="{by - uy*12:.1f}" '
                    f'stroke="#64748b" stroke-width="1.8" marker-end="url(#arr)"/>'
                )

    # Callout boxes (drawn BEFORE dots so dots remain crisp on top of leader endpoints)
    for e in entries:
        cx, cy = sx(e[cost_key]), sy(e["pass_rate"])
        bx, by, bw = callouts[str(e["id"])]
        is_b = e["arm"] == "arm-b"
        tag = "Arm B · 去套话" if is_b else "Arm A · 默认"
        cpp = e[cpp_key]
        cpp_str = f" · ${cpp:.2f}/过" if cpp is not None else ""
        line1 = f"{e['name']} ({tag})"
        line2 = f"通过率 {e['pass_rate']}% ({e['passed']}/{e['scored']}) · ${e[cost_key]:.2f}{cpp_str}"
        draw_callout(
            svg,
            cx=cx, cy=cy, bx=bx, by=by, bw=bw, bh=44,
            line1=line1, line2=line2,
            color=str(e["color"]), soft=str(e["soft"]), is_b=is_b,
        )

    # Dots on top
    for e in entries:
        cx, cy = sx(e[cost_key]), sy(e["pass_rate"])
        col = str(e["color"])
        if e["arm"] == "arm-b":
            svg.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="8" fill="{col}" stroke="#ffffff" stroke-width="2.5"/>')
        else:
            svg.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="7.5" fill="#ffffff" stroke="{col}" stroke-width="3"/>')

    # Footer
    svg.append(f'<line x1="34" y1="538" x2="946" y2="538" stroke="#e2e8f0"/>')
    svg.append(f'<text x="34" y="556" font-size="11" fill="#475569">{html.escape(footer_note)}</text>')
    svg.append('<text x="34" y="572" font-size="11" fill="#64748b">标价（$/1M tokens）：gpt-6.3-astra $8/$0.40/$40 · claude-opus-5-5 $4/$5/$20（CLI 实报）· gemini-4-neon-medium $3/$15（含思考）｜scripts/build_leaderboard.py</text>')
    svg.append("</svg>")
    return "\n".join(svg) + "\n"


def render_html(entries: list[dict[str, object]], svg_api: str, svg_cli: str) -> str:
    sorted_entries = sorted(entries, key=lambda e: (-e["pass_rate"], e["api_cost_25_usd"]))
    rows_html = []
    for rank, e in enumerate(sorted_entries, 1):
        cpp_api = f"${e['cost_per_pass_api_usd']:.3f}" if e["cost_per_pass_api_usd"] is not None else "—"
        cpp_cli = f"${e['cost_per_pass_cli_usd']:.3f}" if e["cost_per_pass_cli_usd"] is not None else "—"
        badge = '<span class="pill pill-b">Arm B 去套话</span>' if e["arm"] == "arm-b" else '<span class="pill pill-a">Arm A 默认</span>'
        rows_html.append(
            f"<tr>"
            f"<td><strong>#{rank}</strong></td>"
            f"<td><span class='dot' style='background:{e['color']}'></span><strong>{html.escape(str(e['name']))}</strong> {badge}<div class='muted' style='margin-left:17px;'>{html.escape(str(e['series']))} · effort={html.escape(str(e['effort']))}</div></td>"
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
  body {{ margin: 0; padding: 28px 20px 56px; background: #f1f5f9; color: #0f172a; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans CJK SC", "PingFang SC", sans-serif; }}
  .wrap {{ max-width: 1020px; margin: 0 auto; }}
  .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 14px; padding: 20px 24px; margin-bottom: 20px; box-shadow: 0 1px 3px rgba(15,23,42,.04); }}
  h1 {{ margin: 0 0 6px; font-size: 24px; }}
  .sub {{ margin: 0; color: #64748b; font-size: 14px; }}
  .tabs {{ display: flex; gap: 10px; margin-bottom: 14px; }}
  .tab {{ padding: 8px 14px; border-radius: 8px; border: 1px solid #cbd5e1; background: #f8fafc; cursor: pointer; font-weight: 600; font-size: 13px; color: #334155; }}
  .tab.active {{ background: #0f172a; color: #fff; border-color: #0f172a; }}
  .chart-wrap svg {{ width: 100%; height: auto; display: block; }}
  .hidden {{ display: none; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13.5px; }}
  th, td {{ padding: 10px 10px; border-bottom: 1px solid #e2e8f0; text-align: left; }}
  th {{ color: #475569; font-weight: 600; background: #f8fafc; }}
  .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .muted {{ color: #64748b; font-size: 12.5px; }}
  .dot {{ display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 7px; vertical-align: middle; }}
  .pill {{ display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 11.5px; margin-left: 6px; }}
  .pill-a {{ background: #f1f5f9; color: #475569; }}
  .pill-b {{ background: #ecfdf5; color: #047857; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>AI Slop Bench Leaderboard（花费 vs. 正确率）</h1>
    <p class="sub">v0.3 25 道中文自然写作诱发题 · 统一盲评裁判 Claude Opus 5.5 · 严格门禁 <code>strict-v1</code></p>
  </div>
  <div class="card">
    <div class="tabs">
      <button class="tab active" id="btn-api" onclick="showView('api')">纯 API 等效花费（推荐主视图）</button>
      <button class="tab" id="btn-cli" onclick="showView('cli')">本次 CLI 实测总花费（含框架开销）</button>
    </div>
    <div id="view-api" class="chart-wrap">{svg_api}</div>
    <div id="view-cli" class="chart-wrap hidden">{svg_cli}</div>
  </div>
  <div class="card">
    <table>
      <thead>
        <tr>
          <th>排名</th>
          <th>模型与条件</th>
          <th class="num">通过率</th>
          <th class="num">纯 API 等效花费</th>
          <th class="num">每通过1题(API)</th>
          <th class="num">CLI 实测花费</th>
          <th class="num">每通过1题(CLI)</th>
          <th class="num">平均输出 Tokens</th>
          <th>主要失败项</th>
        </tr>
      </thead>
      <tbody>{"".join(rows_html)}</tbody>
    </table>
  </div>
</div>
<script>
function showView(v) {{
  document.getElementById('view-api').classList.toggle('hidden', v !== 'api');
  document.getElementById('view-cli').classList.toggle('hidden', v !== 'cli');
  document.getElementById('btn-api').classList.toggle('active', v === 'api');
  document.getElementById('btn-cli').classList.toggle('active', v === 'cli');
}}
</script>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Cost-vs-Accuracy leaderboard SVGs, HTML, and JSON.")
    parser.add_argument("--snapshot-dir", type=Path, default=ROOT / "results" / "pilot-2026-12")
    parser.add_argument("--jobs-dir", type=Path, default=ROOT / "jobs")
    parser.add_argument("--html-out", type=Path, default=ROOT / "docs" / "leaderboard.html")
    args = parser.parse_args()

    entries = collect_metrics(args.snapshot_dir, args.jobs_dir)
    (args.snapshot_dir / "leaderboard.json").write_text(
        json.dumps({"pricing_usd_per_m": PRICING_USD_PER_M, "entries": entries}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Carefully placed non-overlapping callout cards (bx, by, bw) inside plot [84..944, 112..476]
    # Note exact dots for API x_max=3.0:
    #   claude_arm-a ($0.69, 4%)  -> (282, 457)
    #   claude_arm-b ($0.76, 12%) -> (302, 418)
    #   gpt_arm-a    ($0.91, 12.5%) -> (345, 415)
    #   gpt_arm-b    ($0.98, 60%)   -> (365, 185)
    #   gemini_arm-a ($1.68, 4%)    -> (566, 457)
    #   gemini_arm-b ($2.68, 12%)   -> (852, 418)
    callouts_api = {
        "gpt_arm-b": (404, 162, 260),      # right of dot (365, 185)
        "claude_arm-b": (96, 250, 246),    # upper-left of dot (302, 418)
        "claude_arm-a": (96, 392, 232),    # left of dot (282, 457), ends at 328? Wait: dot is 282! Move width 176 or above-left!
        "gpt_arm-a": (396, 286, 248),      # cleanly right of vertical arrow (345->365)
        "gemini_arm-a": (510, 354, 254),   # cleanly above A->B arrow
        "gemini_arm-b": (670, 214, 260),   # cleanly above dot (852, 418)
    }
    # Fix claude_arm-a box width/position so it never overlaps dot (282, 457): place at x=316? No, x=96..268 (no, text needs ~228px)
    # Better: x=318, y=424 (right of claude_arm-a dot at 282, ends at 544 < gemini_arm-a at 566!)
    callouts_api["claude_arm-a"] = (316, 426, 228)

    svg_api = render_single_chart_svg(
        entries,
        cost_key="api_cost_25_usd",
        cpp_key="cost_per_pass_api_usd",
        title="AI Slop Bench Leaderboard — 纯 API 等效花费 vs. 严格通过率",
        subtitle="v0.3 25 道中文自然写作诱发题 · 统一盲评裁判 claude-opus-5-5 · 剥离 CLI 代理系统提示词开销，同口径比较模型本身性价比",
        x_max=3.0,
        x_step=0.5,
        callouts=callouts_api,
        footer_note="说明：实测模型为 OpenAI gpt-6.3-astra (effort=none)、Anthropic claude-opus-5-5 (default)、Google gemini-4-neon-medium (medium)；GPT Arm A 24题按25/24归一化。",
    )

    # Exact dots for CLI x_max=7.0:
    #   claude_arm-a ($1.25, 4%)    -> (238, 457)
    #   claude_arm-b ($1.31, 12%)   -> (245, 418)
    #   gemini_arm-a ($2.77, 4%)    -> (424, 457)
    #   gemini_arm-b ($3.77, 12%)   -> (547, 418)
    #   gpt_arm-a    ($5.78, 12.5%) -> (794, 415)
    #   gpt_arm-b    ($6.10, 60%)   -> (833, 185)
    callouts_cli = {
        "claude_arm-b": (96, 240, 248),    # upper-left of dot (245, 418)
        "claude_arm-a": (96, 336, 234),    # cleanly above-left of dot (238, 457)
        "gemini_arm-a": (356, 344, 252),   # cleanly above A->B arrow
        "gemini_arm-b": (416, 240, 260),   # cleanly above dot (547, 418)
        "gpt_arm-a": (682, 314, 250),      # left/above of GPT arrow? Wait: arrow is 794->833, so x=520..766 or x=682 ends at 932 (crosses arrow!). Put LEFT of arrow: x=524, y=322 -> ends at 774 (<794)!
        "gpt_arm-b": (540, 162, 264),      # cleanly LEFT of dot (833, 185), ends at 804
    }
    callouts_cli["gpt_arm-a"] = (558, 326, 240)
    callouts_cli["gemini_arm-a"] = (270, 376, 244)
    callouts_cli["claude_arm-a"] = (96, 308, 232)
    callouts_cli["claude_arm-b"] = (96, 224, 246)
    callouts_cli["gemini_arm-b"] = (390, 236, 256)

    svg_cli = render_single_chart_svg(
        entries,
        cost_key="cli_cost_25_usd",
        cpp_key="cost_per_pass_cli_usd",
        title="AI Slop Bench Leaderboard — 实测 CLI 总花费 vs. 严格通过率",
        subtitle="v0.3 25 道中文自然写作诱发题 · 含本次 Codex / Claude / agy CLI 实际记录的全部输入与输出 tokens（按公开标价估算）",
        x_max=7.0,
        x_step=1.0,
        callouts=callouts_cli,
        footer_note="说明：Codex CLI (gpt-6.3-astra) 含编码代理多轮工具循环（约 66k 输入 tokens/题），agy CLI 含约 15k 代理上下文，Claude CLI 为 --tools '' 直出。",
    )

    (args.snapshot_dir / "leaderboard.svg").write_text(svg_api, encoding="utf-8")
    (args.snapshot_dir / "leaderboard_cli.svg").write_text(svg_cli, encoding="utf-8")
    args.html_out.write_text(render_html(entries, svg_api, svg_cli), encoding="utf-8")
    print("Generated leaderboard.svg, leaderboard_cli.svg, leaderboard.json, and docs/leaderboard.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
