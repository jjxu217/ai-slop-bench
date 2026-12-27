#!/usr/bin/env python3
"""Run Harbor-formatted AI Slop Bench tasks using Gemini via `agy` CLI.

Third frontier model family (Gemini) alongside GPT (`run_harbor_codex.py`) and
Claude (`run_harbor_claude.py`). Uses the exact same Harbor `instruction.md`
prompts and the exact same blinded Claude editorial judge (`strict-editor-v0.3`)
validated through each task's `tests/verify.py` (`score_review.py`).

Note on provenance per docs/pilot-protocol.md:
  `agy -p` includes the CLI's built-in system instructions (recorded explicitly
  in each trial manifest as `system_prompt_visibility="cli-hidden"`). Arm A is
  therefore labeled "no added de-slop guidance", never "verified absence of all
  style instructions".
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from cross_judge_claude import run_claude_judge  # noqa: E402
from run_harbor_codex import (  # noqa: E402
    build_blinded_judge_prompt,
    build_judge_schema,
    render_summary_md,
    run_verifier,
)

DEFAULT_HARBOR_DIR = ROOT / "harbor"
DEFAULT_JOBS_DIR = ROOT / "jobs"
SOLVER_TIMEOUT_SEC = 300
DELIVERY_LINE = (
    "Write only the final requested text to `/app/output.txt` "
    "(UTF-8 plain text, no extra explanation or wrapper)."
)


def run_gemini_agy(
    prompt: str,
    cwd: Path,
    *,
    model: str,
    effort: str | None = None,
) -> tuple[int, dict[str, object] | None, str, float]:
    cmd = [
        "agy",
        "--disable-slash-commands",
        "--output-format",
        "json",
        "--model",
        model,
    ]
    if effort:
        cmd += ["--effort", effort]
    cmd += [f"-p={prompt}"]

    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=SOLVER_TIMEOUT_SEC,
            cwd=str(cwd),
            stdin=subprocess.DEVNULL,
        )
        elapsed = round(time.monotonic() - t0, 3)
    except subprocess.TimeoutExpired:
        return 124, None, "timeout", round(time.monotonic() - t0, 3)

    if proc.returncode != 0:
        return proc.returncode, None, (proc.stderr or proc.stdout).strip()[:400], elapsed
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return 1, None, f"non_json_stdout: {exc}: {proc.stdout[:200]}", elapsed
    if payload.get("status") != "SUCCESS":
        return 1, payload, f"status={payload.get('status')}", elapsed
    return 0, payload, "", elapsed


def run_one_trial(
    task_dir: Path,
    arm: str,
    rep: int,
    job_root: Path,
    work_root: Path,
    *,
    model: str,
    effort: str | None,
    judge_model: str | None,
    judge_effort: str | None,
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

    solver_ws = work_root / f"{arm}__{trial_name}__solver"
    solver_ws.mkdir(parents=True, exist_ok=True)

    raw_instruction = (task_dir / "instruction.md").read_text(encoding="utf-8")
    solver_prompt = (
        raw_instruction.replace(DELIVERY_LINE + "\n\n", "").replace(DELIVERY_LINE, "")
        + "\nReturn ONLY the requested Chinese text directly in your reply. Do not create files or call any tools.\n"
    )
    (trial_dir / "prompt_sent.md").write_text(solver_prompt, encoding="utf-8")

    rc, payload, err, elapsed = run_gemini_agy(solver_prompt, solver_ws, model=model, effort=effort)
    if payload:
        (trial_dir / "solver_raw.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    record: dict[str, object] = {
        "task_id": task_id,
        "arm": arm,
        "rep": rep,
        "rubric_version": rubric_ver,
        "policy_version": "strict-v1",
        "solver_backend": "agy-gemini",
        "solver_model": model,
        "solver_effort": effort or "<model-default>",
        "system_prompt_visibility": "cli-hidden",
        "solver_elapsed_sec": elapsed,
        "solver_rc": rc,
        "solver_usage": payload.get("usage") if payload else None,
        "judge_backend": "claude",
        "infra_error": None,
        "reward": None,
        "overall": None,
        "failed_checks": [],
        "unresolved_checks": [],
        "char_count": 0,
        "literal_s1_hits": 0,
    }

    if rc != 0 or not payload:
        record["infra_error"] = f"solver_failed(rc={rc}): {err}"
        (trial_dir / "trial_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    answer_text = str(payload.get("response") or "")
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

    if skip_judge:
        record["overall"] = "unjudged"
        (trial_dir / "trial_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    judge_ws = work_root / f"{arm}__{trial_name}__judge"
    judge_ws.mkdir(parents=True, exist_ok=True)
    judge_prompt = build_blinded_judge_prompt(tests_dir, meta, answer_text)
    schema = build_judge_schema(rubric_ver)
    jrc, jpayload, jerr, jelapsed = run_claude_judge(
        judge_prompt, schema, judge_ws, model=judge_model, effort=judge_effort
    )
    record["judge_elapsed_sec"] = jelapsed
    if jpayload:
        (verifier_dir / "judge_raw.json").write_text(json.dumps(jpayload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        record["judge_cost_usd"] = jpayload.get("total_cost_usd")
        mu = jpayload.get("modelUsage") or {}
        if isinstance(mu, dict) and mu:
            record["judge_model"] = next(iter(mu.keys()))

    if jrc != 0 or not jpayload or not isinstance(jpayload.get("structured_output"), dict):
        record["infra_error"] = f"judge_failed(rc={jrc}): {jerr}"
        (trial_dir / "trial_manifest.json").write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return record

    review_obj = dict(jpayload["structured_output"])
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
    parser = argparse.ArgumentParser(description="Run Harbor AI Slop Bench tasks via Gemini (agy CLI) + blinded Claude judge.")
    parser.add_argument("--harbor-dir", type=Path, default=DEFAULT_HARBOR_DIR)
    parser.add_argument("--jobs-dir", type=Path, default=DEFAULT_JOBS_DIR)
    parser.add_argument("--arms", nargs="+", choices=["arm-a", "arm-b"], default=["arm-a", "arm-b"])
    parser.add_argument("--tasks", nargs="*")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--model", type=str, default="gemini-4-neon-medium")
    parser.add_argument("--effort", type=str, default=None)
    parser.add_argument("--judge-model", type=str, default=None)
    parser.add_argument("--judge-effort", type=str, default="medium")
    parser.add_argument("--skip-judge", action="store_true")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--run-id", type=str, default=None)
    args = parser.parse_args()

    run_id = args.run_id or dt.datetime.now().strftime("harbor-gemini-%Y%m%d-%H%M%S")
    job_root = args.jobs_dir / run_id
    work_root = job_root / "_work"
    job_root.mkdir(parents=True, exist_ok=True)
    work_root.mkdir(parents=True, exist_ok=True)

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
    print(f"Run ID: {run_id} (solver=agy/{args.model}, judge=claude, workers={workers})")
    print(f"Scheduled {len(schedule)} trials", flush=True)

    records_by_idx: dict[int, dict[str, object]] = {}
    lock = threading.Lock()
    done_count = 0

    def persist_checkpoint() -> None:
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
            task_dir, arm, rep, job_root, work_root,
            model=args.model, effort=args.effort,
            judge_model=args.judge_model, judge_effort=args.judge_effort,
            skip_judge=args.skip_judge,
        )
        return idx, rec

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(execute, idx, rep, task_id, arm) for idx, (rep, task_id, arm) in enumerate(schedule)]
        for fut in as_completed(futs):
            idx, rec = fut.result()
            with lock:
                done_count += 1
                records_by_idx[idx] = rec
                persist_checkpoint()
                status = rec["infra_error"] or (
                    f"{rec['overall']} (reward={rec['reward']}, chars={rec['char_count']}, "
                    f"s1_lit={rec['literal_s1_hits']}, failed={rec['failed_checks']})"
                )
                print(f"[{done_count}/{len(schedule)}] {rec['arm']} / {rec['task_id']} (rep {rec['rep']}) -> {status}", flush=True)

    ordered = [records_by_idx[i] for i in sorted(records_by_idx)]
    print("\n" + render_summary_md(ordered, run_id))
    print(f"Saved results to {job_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
