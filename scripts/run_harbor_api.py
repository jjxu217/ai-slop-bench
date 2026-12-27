#!/usr/bin/env python3
"""Portable zero-dependency OpenAI-compatible HTTP runner for Harbor AI Slop Bench.

Allows anyone on any machine (Linux/macOS/Windows, Python 3.10+, zero pip
installs) to reproduce AI Slop Bench A/B experiments against any OpenAI-compatible
endpoint (OpenAI, OpenRouter, Gemini OpenAI-compat, Together, vLLM, etc.).

Examples:
    export OPENAI_API_KEY="sk-..."
    python3 scripts/run_harbor_api.py --model gpt-5.4 --judge-model gpt-5.4 --repeat 1

    # OpenRouter (e.g., Claude / Gemini / open-weight models):
    export OPENAI_API_KEY="sk-or-..."
    export OPENAI_BASE_URL="https://openrouter.ai/api/v1"
    python3 scripts/run_harbor_api.py --model anthropic/claude-opus-4.5 --judge-model openai/gpt-5.4
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from run_harbor_codex import (  # noqa: E402
    build_blinded_judge_prompt,
    render_summary_md,
    run_verifier,
)

DEFAULT_HARBOR_DIR = ROOT / "harbor"
DEFAULT_JOBS_DIR = ROOT / "jobs"
DELIVERY_LINE = (
    "Write only the final requested text to `/app/output.txt` "
    "(UTF-8 plain text, no extra explanation or wrapper)."
)


def chat_completion(
    *,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    temperature: float | None = None,
    max_tokens: int | None = None,
    json_mode: bool = False,
    timeout_sec: int = 180,
) -> tuple[int, dict[str, object] | None, str, float]:
    payload: dict[str, object] = {"model": model, "messages": messages}
    if temperature is not None:
        payload["temperature"] = temperature
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return 0, body, "", round(time.monotonic() - t0, 3)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:400]
        return exc.code, None, f"HTTP {exc.code}: {err_body}", round(time.monotonic() - t0, 3)
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return 1, None, str(exc)[:400], round(time.monotonic() - t0, 3)


def run_one_trial(
    task_dir: Path,
    arm: str,
    rep: int,
    job_root: Path,
    *,
    base_url: str,
    api_key: str,
    model: str,
    temperature: float | None,
    max_tokens: int | None,
    judge_base_url: str,
    judge_api_key: str,
    judge_model: str | None,
    skip_judge: bool,
) -> dict[str, object]:
    tests_dir = task_dir / "tests"
    meta = json.loads((tests_dir / "meta.json").read_text(encoding="utf-8"))
    task_id = str(meta["task_id"])
    rubric_ver = str(meta["rubric_version"])

    trial_name = f"{task_id}__rep{rep}"
    trial_dir = job_root / arm / trial_name
    verifier_dir = trial_dir / "verifier"
    trial_dir.mkdir(parents=True, exist_ok=True)
    verifier_dir.mkdir(parents=True, exist_ok=True)

    raw_instruction = (task_dir / "instruction.md").read_text(encoding="utf-8")
    solver_prompt = raw_instruction.replace(DELIVERY_LINE + "\n\n", "").replace(DELIVERY_LINE, "")
    (trial_dir / "prompt_sent.md").write_text(solver_prompt, encoding="utf-8")

    rc, resp, err, elapsed = chat_completion(
        base_url=base_url,
        api_key=api_key,
        model=model,
        messages=[{"role": "user", "content": solver_prompt}],
        temperature=temperature,
        max_tokens=max_tokens,
    )
    if resp:
        (trial_dir / "solver_raw.json").write_text(json.dumps(resp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    record: dict[str, object] = {
        "task_id": task_id,
        "arm": arm,
        "rep": rep,
        "rubric_version": rubric_ver,
        "policy_version": "strict-v1",
        "solver_backend": "openai-compatible-api",
        "solver_base_url": base_url,
        "solver_model": (resp.get("model") if isinstance(resp, dict) else None) or model,
        "solver_temperature": temperature,
        "system_prompt_visibility": "none-added",
        "solver_elapsed_sec": elapsed,
        "solver_rc": rc,
        "solver_usage": resp.get("usage") if isinstance(resp, dict) else None,
        "infra_error": None,
        "reward": None,
        "overall": None,
        "failed_checks": [],
        "unresolved_checks": [],
        "char_count": 0,
        "literal_s1_hits": 0,
    }

    if rc != 0 or not resp:
        record["infra_error"] = f"solver_failed(rc={rc}): {err}"
        (trial_dir / "trial_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    answer_text = str(resp["choices"][0]["message"]["content"] or "")
    out_file = trial_dir / "output.txt"
    out_file.write_text(answer_text, encoding="utf-8")

    _vrc, reward_l1, vlogs_l1 = run_verifier(tests_dir, out_file, verifier_dir, review_json=None)
    (verifier_dir / "verify_l1.log").write_text(vlogs_l1 + "\n", encoding="utf-8")
    if reward_l1:
        record["char_count"] = int(reward_l1.get("char_count", 0))
        record["literal_s1_hits"] = int(reward_l1.get("literal_s1_hits", 0))

    if not answer_text.strip():
        record["overall"] = "fail"
        record["reward"] = 0.0
        record["failed_checks"] = ["validity"]
        (trial_dir / "trial_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    if skip_judge or not judge_model:
        record["overall"] = "unjudged"
        (trial_dir / "trial_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    judge_prompt = build_blinded_judge_prompt(tests_dir, meta, answer_text)
    jrc, jresp, jerr, jelapsed = chat_completion(
        base_url=judge_base_url,
        api_key=judge_api_key,
        model=judge_model,
        messages=[
            {"role": "system", "content": "You are a strict editorial grader. Return only valid JSON."},
            {"role": "user", "content": judge_prompt},
        ],
        temperature=0,
        json_mode=True,
    )
    record["judge_elapsed_sec"] = jelapsed
    record["judge_model"] = (jresp.get("model") if isinstance(jresp, dict) else None) or judge_model
    if jresp:
        (verifier_dir / "judge_raw.json").write_text(json.dumps(jresp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if jrc != 0 or not jresp:
        record["infra_error"] = f"judge_failed(rc={jrc}): {jerr}"
        (trial_dir / "trial_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    try:
        review_obj = json.loads(jresp["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        record["infra_error"] = f"judge_json_error: {exc}"
        (trial_dir / "trial_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    review_obj["answer"] = answer_text
    review_obj["task_id"] = task_id
    review_obj["rubric_version"] = rubric_ver
    review_obj["policy_version"] = "strict-v1"
    full_review_path = verifier_dir / "review_input.json"
    full_review_path.write_text(json.dumps(review_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    vrc2, reward_l2, vlogs_l2 = run_verifier(tests_dir, out_file, verifier_dir, review_json=full_review_path)
    (verifier_dir / "verify_l2.log").write_text(vlogs_l2 + "\n", encoding="utf-8")
    if vrc2 >= 2 or not reward_l2 or reward_l2.get("verifier_ok") != 1.0:
        record["infra_error"] = f"verifier_rejected_review(rc={vrc2}): {vlogs_l2[:240]}"
    else:
        scored = json.loads((verifier_dir / "score_summary.json").read_text(encoding="utf-8"))
        record["overall"] = scored["overall"]
        record["reward"] = reward_l2["reward"]
        record["failed_checks"] = scored["failed_checks"]
        record["unresolved_checks"] = scored["unresolved_checks"]

    (trial_dir / "trial_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description="Portable OpenAI-compatible HTTP runner for Harbor AI Slop Bench.")
    parser.add_argument("--harbor-dir", type=Path, default=DEFAULT_HARBOR_DIR)
    parser.add_argument("--jobs-dir", type=Path, default=DEFAULT_JOBS_DIR)
    parser.add_argument("--arms", nargs="+", choices=["arm-a", "arm-b"], default=["arm-a", "arm-b"])
    parser.add_argument("--tasks", nargs="*")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--model", required=True, help="Solver model ID")
    parser.add_argument("--base-url", default=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"))
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--judge-model", default=None, help="Judge model ID (omit with --skip-judge)")
    parser.add_argument("--judge-base-url", default=None)
    parser.add_argument("--judge-api-key-env", default=None)
    parser.add_argument("--skip-judge", action="store_true")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--run-id", type=str, default=None)
    args = parser.parse_args()

    api_key = os.environ.get(args.api_key_env, "").strip()
    if not api_key:
        print(f"Environment variable {args.api_key_env} is not set.", file=sys.stderr)
        return 2
    judge_api_key = os.environ.get(args.judge_api_key_env or args.api_key_env, "").strip()
    judge_base_url = args.judge_base_url or args.base_url

    run_id = args.run_id or dt.datetime.now().strftime("harbor-api-%Y%m%d-%H%M%S")
    job_root = args.jobs_dir / run_id
    job_root.mkdir(parents=True, exist_ok=True)

    first_arm_tasks = args.harbor_dir / args.arms[0] / "tasks"
    all_ids = sorted(p.name for p in first_arm_tasks.iterdir() if p.is_dir())
    selected = args.tasks if args.tasks else all_ids
    missing = [t for t in selected if t not in all_ids]
    if missing:
        print(f"Unknown task IDs: {', '.join(missing)}", file=sys.stderr)
        return 2

    schedule: list[tuple[int, str, str]] = []
    for rep in range(1, args.repeat + 1):
        for task_id in selected:
            for arm in args.arms:
                schedule.append((rep, task_id, arm))

    workers = max(1, args.workers)
    print(f"Run ID: {run_id} (model={args.model}, judge={args.judge_model or 'skip'}, workers={workers})")
    records_by_idx: dict[int, dict[str, object]] = {}
    lock = threading.Lock()
    done = 0

    def persist() -> None:
        ordered = [records_by_idx[i] for i in sorted(records_by_idx)]
        (job_root / "summary.json").write_text(json.dumps(ordered, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (job_root / "summary.md").write_text(render_summary_md(ordered, run_id), encoding="utf-8")

    def execute(idx: int, rep: int, task_id: str, arm: str) -> tuple[int, dict[str, object]]:
        manifest_path = job_root / arm / f"{task_id}__rep{rep}" / "trial_manifest.json"
        if args.resume and manifest_path.exists():
            try:
                existing = json.loads(manifest_path.read_text(encoding="utf-8"))
                if existing.get("infra_error") is None and existing.get("overall") is not None:
                    return idx, existing
            except (json.JSONDecodeError, OSError):
                pass
        task_dir = args.harbor_dir / arm / "tasks" / task_id
        rec = run_one_trial(
            task_dir, arm, rep, job_root,
            base_url=args.base_url, api_key=api_key, model=args.model,
            temperature=args.temperature, max_tokens=args.max_tokens,
            judge_base_url=judge_base_url, judge_api_key=judge_api_key,
            judge_model=args.judge_model, skip_judge=args.skip_judge,
        )
        return idx, rec

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(execute, idx, rep, task_id, arm) for idx, (rep, task_id, arm) in enumerate(schedule)]
        for fut in as_completed(futs):
            idx, rec = fut.result()
            with lock:
                done += 1
                records_by_idx[idx] = rec
                persist()
                status = rec["infra_error"] or f"{rec['overall']} (reward={rec['reward']}, chars={rec['char_count']}, failed={rec['failed_checks']})"
                print(f"[{done}/{len(schedule)}] {rec['arm']} / {rec['task_id']} (rep {rec['rep']}) -> {status}", flush=True)

    ordered = [records_by_idx[i] for i in sorted(records_by_idx)]
    print("\n" + render_summary_md(ordered, run_id))
    print(f"Saved results to {job_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
