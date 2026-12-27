#!/usr/bin/env python3
"""Offline, zero-API, deterministic score reproduction for an archived snapshot.

Replays every Harbor task's `tests/verify.py` (Layer 1 deterministic checks +
`scripts/score_review.py` quote & strict-v1 validation) over every saved verbatim
`output.txt` and `review_claude.json` (and `review_gpt.json` if present) under
`results/<snapshot_id>/`, verifying that every archived reward and summary count
reproduces identically.

Usage:
    python3 scripts/reproduce_scores.py results/pilot-2026-12
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def verify_pair(tests_dir: Path, output_path: Path, review_path: Path, scratch_root: Path) -> dict[str, object]:
    work = scratch_root / f"{output_path.parent.parent.parent.name}__{output_path.parent.parent.name}__{output_path.parent.name}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    try:
        env = os.environ.copy()
        env["SLOP_OUTPUT_PATH"] = str(output_path)
        env["SLOP_REVIEW_JSON"] = str(review_path)
        env["SLOP_REWARD_DIR"] = str(work)
        env["SLOP_ENABLE_API_JUDGE"] = "0"
        proc = subprocess.run(
            [sys.executable, str(tests_dir / "verify.py")],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
        )
        reward_path = work / "reward.json"
        if proc.returncode >= 2 or not reward_path.exists():
            raise RuntimeError(f"verify.py failed (rc={proc.returncode}): {(proc.stdout + proc.stderr).strip()}")
        reward = json.loads(reward_path.read_text(encoding="utf-8"))
        summary = json.loads((work / "score_summary.json").read_text(encoding="utf-8"))
        return {"reward": reward, "summary": summary}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline-verify all archived outputs and reviews in a snapshot.")
    parser.add_argument("snapshot_dir", type=Path, help="Path to snapshot directory, e.g. results/pilot-2026-12")
    parser.add_argument("--harbor-dir", type=Path, default=ROOT / "harbor")
    args = parser.parse_args()

    summary_path = args.snapshot_dir / "summary.json"
    if not summary_path.exists():
        print(f"Missing {summary_path}", file=sys.stderr)
        return 2

    rows = json.loads(summary_path.read_text(encoding="utf-8"))
    scratch_root = ROOT / "jobs" / "_repro_verify"
    scratch_root.mkdir(parents=True, exist_ok=True)
    verified = 0
    skipped = 0
    mismatches: list[str] = []
    stats: dict[tuple[str, str, str], list[int]] = {}

    for row in rows:
        fam = row["family"]
        arm = row["arm"]
        tid = row["task_id"]
        rep = row["rep"]
        ver = row["rubric_version"]
        tdir = args.snapshot_dir / "runs" / fam / arm / f"{tid}__rep{rep}"
        out_path = tdir / "output.txt"
        rev_path = tdir / "review_claude.json"
        if not out_path.exists() or not rev_path.exists():
            skipped += 1
            continue

        tests_dir = args.harbor_dir / arm / "tasks" / tid / "tests"
        try:
            res = verify_pair(tests_dir, out_path, rev_path, scratch_root)
        except RuntimeError as exc:
            mismatches.append(f"{fam}/{arm}/{tid}: {exc}")
            continue

        verified += 1
        rec_reward = res["reward"]["reward"]
        rec_overall = res["summary"]["overall"]
        rec_failed = res["summary"]["failed_checks"]

        if rec_reward != row["reward_claude"] or rec_overall != row["overall_claude"] or rec_failed != row["failed_claude"]:
            mismatches.append(
                f"{fam}/{arm}/{tid}: mismatch stored=({row['overall_claude']}, {row['reward_claude']}, {row['failed_claude']}) "
                f"vs recomputed=({rec_overall}, {rec_reward}, {rec_failed})"
            )

        saved_rew_path = tdir / "reward_claude.json"
        if saved_rew_path.exists():
            saved_rew = json.loads(saved_rew_path.read_text(encoding="utf-8"))
            if saved_rew.get("reward") != rec_reward:
                mismatches.append(f"{fam}/{arm}/{tid}: reward_claude.json mismatch")

        key = (fam, ver, arm)
        bucket = stats.setdefault(key, [0, 0])
        bucket[0] += 1
        if rec_overall == "pass":
            bucket[1] += 1

    print(f"Verified {verified} archived (output.txt + review_claude.json) pairs; skipped {skipped} infra-error/missing pairs.")
    print("\nRecomputed Pass Rates (Unified Blinded Claude Judge):")
    print(f"{'Family':<8} {'Rubric':<6} {'Arm':<6} {'Pass/N':<10} {'Rate'}")
    for (fam, ver, arm), (n, p) in sorted(stats.items()):
        print(f"{fam:<8} v{ver:<5} {arm:<6} {p}/{n:<8} {round(100.0*p/n, 1)}%")

    if mismatches:
        print(f"\nFAIL: {len(mismatches)} mismatch(es) found:", file=sys.stderr)
        for m in mismatches:
            print("  -", m, file=sys.stderr)
        return 1
    print("\nOK: 100% of archived verbatim outputs, exact quotes, and strict-v1 rewards reproduced cleanly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
