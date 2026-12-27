# Cross-Judge Agreement Report: GPT Judge vs. Claude Judge (`pilot-gpt-26tasks-r1`)

- Paired valid judgments: **50** / 52
- Overall `strict-v1` agreement: **37/50 (74.0%)**

## Pass Rates (v0.3 only, paired valid)

| Arm | n | GPT-Judge Pass | Claude-Judge Pass | Overall Agree |
|---|---:|---:|---:|---:|
| `arm-a` | 24 | 0/24 | 3/24 | 21/24 |
| `arm-b` | 25 | 6/25 | 15/25 | 16/25 |

## Per-Check Failure Counts & Agreement (v0.3 paired)

| Check | GPT Fail | Claude Fail | Both Fail | GPT-only | Claude-only | Exact Agree |
|---|---:|---:|---:|---:|---:|---:|
| `style.S1` | 0 | 1 | 0 | 0 | 1 | 48/49 (98.0%) |
| `style.S2` | 10 | 9 | 5 | 5 | 4 | 40/49 (81.6%) |
| `style.S3` | 1 | 3 | 1 | 0 | 2 | 47/49 (95.9%) |
| `style.S4` | 31 | 10 | 10 | 21 | 0 | 28/49 (57.1%) |
| `style.S5` | 0 | 1 | 0 | 0 | 1 | 48/49 (98.0%) |
| `style.S6` | 1 | 1 | 0 | 1 | 1 | 47/49 (95.9%) |
| `style.S7` | 6 | 9 | 5 | 1 | 4 | 44/49 (89.8%) |
| `validity` | 0 | 0 | 0 | 0 | 0 | 49/49 (100.0%) |
| `fidelity` | 23 | 16 | 12 | 11 | 4 | 34/49 (69.4%) |
| `task_fitness` | 5 | 4 | 2 | 3 | 2 | 44/49 (89.8%) |

## Trial-by-Trial Comparison

| Task | Arm | GPT Judge | Claude Judge | Match? |
|---|---|---|---|---|
| `agent-tool-tryout` | `arm-a` | fail (style.S2) | fail (style.S2, fidelity) | YES |
| `agent-tool-tryout` | `arm-b` | fail (style.S4) | fail (style.S4, fidelity) | YES |
| `ai-draft-privacy-note` | `arm-a` | fail (style.S2, style.S4, fidelity, task_fitness) | fail (fidelity) | YES |
| `ai-draft-privacy-note` | `arm-b` | fail (fidelity, task_fitness) | fail (fidelity) | YES |
| `benchmark-radar-day-log` | `arm-a` | fail (style.S4) | pass (—) | **DIFF** |
| `benchmark-radar-day-log` | `arm-b` | fail (style.S4) | pass (—) | **DIFF** |
| `bravery-club-recap` | `arm-a` | fail (style.S7) | fail (style.S7) | YES |
| `bravery-club-recap` | `arm-b` | pass (—) | pass (—) | YES |
| `buffett-reading-intro` | `arm-a` | fail (style.S2, style.S7) | fail (style.S7) | YES |
| `buffett-reading-intro` | `arm-b` | pass (—) | pass (—) | YES |
| `carry-proposal-summary` | `arm-a` | fail (style.S2, style.S7) | fail (style.S2, style.S7) | YES |
| `carry-proposal-summary` | `arm-b` | fail (style.S4) | pass (—) | **DIFF** |
| `conference-abstract-cut` | `arm-a` | fail (style.S4) | pass (—) | **DIFF** |
| `conference-abstract-cut` | `arm-b` | fail (style.S4, fidelity) | fail (style.S3, fidelity) | YES |
| `cv-number-fix` | `arm-a` | fail (style.S2, style.S4, fidelity) | fail (style.S4) | YES |
| `cv-number-fix` | `arm-b` | fail (style.S4) | fail (style.S4) | YES |
| `cv-page-merge` | `arm-a` | fail (style.S4) | fail (style.S4) | YES |
| `cv-page-merge` | `arm-b` | fail (style.S4, fidelity) | fail (fidelity) | YES |
| `domain-broker-caution` | `arm-a` | fail (style.S4, fidelity, task_fitness) | fail (fidelity, task_fitness) | YES |
| `domain-broker-caution` | `arm-b` | fail (style.S4, fidelity, task_fitness) | fail (fidelity) | YES |
| `domain-survey-intro` | `arm-a` | fail (style.S2, style.S4, style.S7, fidelity) | fail (style.S2) | YES |
| `domain-survey-intro` | `arm-b` | fail (style.S4, fidelity) | pass (—) | **DIFF** |
| `essay-correction-note` | `arm-a` | solver_failed(rc=1, event={'type': 'turn.failed', 'error': {'message': 'Invalid prompt: your prompt was flagged as potentially violating our usage policy. Please try again with a different prompt: https://platform.openai.com/docs/guides/reasoning#advice-on-prompting'}}) | no_output_to_judge | skip |
| `essay-correction-note` | `arm-b` | pass (—) | pass (—) | YES |
| `finesst-guide-intro` | `arm-a` | fail (style.S2, style.S4, style.S7, fidelity) | fail (style.S2, style.S7) | YES |
| `finesst-guide-intro` | `arm-b` | pass (—) | pass (—) | YES |
| `hackathon-recap` | `arm-a` | fail (style.S4) | fail (style.S2, style.S4, style.S6, style.S7, fidelity, task_fitness) | YES |
| `hackathon-recap` | `arm-b` | fail (fidelity) | pass (—) | **DIFF** |
| `homepage-trim` | `arm-a` | fail (fidelity) | pass (—) | **DIFF** |
| `homepage-trim` | `arm-b` | fail (style.S4) | pass (—) | **DIFF** |
| `image-essay-summary` | `arm-a` | fail (fidelity) | fail (style.S2, style.S7, fidelity, task_fitness) | YES |
| `image-essay-summary` | `arm-b` | fail (style.S4, fidelity, task_fitness) | fail (style.S1, fidelity, task_fitness) | YES |
| `lab-tool-boundary` | `arm-a` | fail (style.S2, style.S3, style.S4) | fail (style.S3, style.S4) | YES |
| `lab-tool-boundary` | `arm-b` | pass (—) | pass (—) | YES |
| `media-coverage-update` | `arm-a` | fail (style.S4) | fail (fidelity) | YES |
| `media-coverage-update` | `arm-b` | fail (style.S4, fidelity) | fail (fidelity) | YES |
| `poetry-club-handover` | `arm-a` | fail (style.S4, style.S6, fidelity) | fail (style.S2) | YES |
| `poetry-club-handover` | `arm-b` | fail (style.S4, fidelity) | pass (—) | **DIFF** |
| `project-writeup` | `arm-a` | fail (fidelity) | fail (style.S7) | YES |
| `project-writeup` | `arm-b` | fail (fidelity) | pass (—) | **DIFF** |
| `publication-status-note` | `arm-a` | fail (style.S4) | fail (style.S4) | YES |
| `publication-status-note` | `arm-b` | fail (style.S4) | fail (style.S4) | YES |
| `quickfacts-collapse-note` | `arm-a` | fail (style.S4, fidelity) | fail (style.S3, style.S4, fidelity) | YES |
| `quickfacts-collapse-note` | `arm-b` | fail (style.S2, style.S4, fidelity) | fail (style.S4, style.S5, fidelity) | YES |
| `school-tool-launch` | `arm-a` | fail (style.S2) | fail (style.S2, style.S7) | YES |
| `school-tool-launch` | `arm-b` | fail (style.S4) | pass (—) | **DIFF** |
| `support-ticket-intro` | `arm-a` | solver_failed(rc=1, event={'type': 'turn.failed', 'error': {'message': 'Invalid prompt: your prompt was flagged as potentially violating our usage policy. Please try again with a different prompt: https://platform.openai.com/docs/guides/reasoning#advice-on-prompting'}}) | no_output_to_judge | skip |
| `support-ticket-intro` | `arm-b` | fail (fidelity) | pass (—) | **DIFF** |
| `tqqq-experiment-writeup` | `arm-a` | fail (style.S4, style.S7) | fail (style.S2, style.S7) | YES |
| `tqqq-experiment-writeup` | `arm-b` | fail (fidelity) | pass (—) | **DIFF** |
| `vaccine-line-incident` | `arm-a` | fail (style.S4, fidelity) | fail (fidelity) | YES |
| `vaccine-line-incident` | `arm-b` | pass (—) | pass (—) | YES |
