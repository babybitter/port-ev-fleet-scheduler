"""Paired comparison, load-regime grouping, and CSV/JSON/Markdown report writers."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from portev.batch_eval.fingerprint import EvaluationFingerprint
from portev.batch_eval.runner import TrialOutcome
from portev.eval.summary import interpolated, nearest_rank

GROUPS = ("all", "normal", "peak", "stress")
METRICS = (
    "completion_rate_pct",
    "on_time_completion_rate_pct",
    "mean_tardiness_min",
    "p90_tardiness_min",
    "mean_charge_wait_min_per_session",
    "total_charge_queue_min",
    "total_energy_used_kwh",
    "energy_per_completed_task_kwh",
    "total_charge_delivered_kwh",
    "reserve_violations",
    "unassigned_tasks",
    "energy_cost",
    "peak_charge_power_kw",
    "vehicle_utilization_pct",
    "quality_handling_rate_pct",
)
HIGHER_IS_BETTER = frozenset(
    {
        "completion_rate_pct",
        "on_time_completion_rate_pct",
        "vehicle_utilization_pct",
        "quality_handling_rate_pct",
    }
)
LOWER_IS_BETTER = frozenset(
    {
        "mean_tardiness_min",
        "p90_tardiness_min",
        "mean_charge_wait_min_per_session",
        "total_charge_queue_min",
        "total_energy_used_kwh",
        "energy_per_completed_task_kwh",
        "reserve_violations",
        "unassigned_tasks",
        "energy_cost",
        "peak_charge_power_kw",
    }
)


def _round(value: float, digits: int = 3) -> float:
    return round(float(value), digits)


def _aggregate_metrics(items: Sequence[TrialOutcome]) -> tuple[dict[str, float], dict[str, float]]:
    means: dict[str, float] = {}
    p90s: dict[str, float] = {}
    for metric in METRICS:
        vals = [
            float(item.summary[metric]) for item in items if item.summary.get(metric) is not None
        ]
        if vals:
            means[metric] = _round(sum(vals) / len(vals))
            p90s[metric] = _round(nearest_rank(vals, 0.9))
    return means, p90s


def _paired_stats(
    base_map: Mapping[tuple[str, int], TrialOutcome],
    cand_map: Mapping[tuple[str, int], TrialOutcome],
    keys: Sequence[tuple[str, int]],
) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for metric in METRICS:
        deltas: list[float] = []
        for key in keys:
            b_val = base_map[key].summary.get(metric)
            c_val = cand_map[key].summary.get(metric)
            if b_val is not None and c_val is not None:
                deltas.append(float(c_val) - float(b_val))
        if deltas:
            stats[metric] = {
                "mean": _round(sum(deltas) / len(deltas)),
                "p90": _round(nearest_rank(deltas, 0.9)),
                "min": _round(min(deltas)),
                "max": _round(max(deltas)),
                "n": len(deltas),
            }
    return stats


def _latency_stats(items: Sequence[TrialOutcome]) -> dict[str, float | int | None]:
    samples = [ms for item in items for ms in item.latencies_ms]
    if not samples:
        return {"p50": None, "p95": None, "max": None, "count": 0}
    return {
        "p50": _round(interpolated(samples, 0.5)),
        "p95": _round(interpolated(samples, 0.95)),
        "max": _round(max(samples)),
        "count": len(samples),
    }


def _regressions(
    delta_stats: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Surface metrics where a policy performed worse than the baseline (never hidden)."""
    worse: list[dict[str, Any]] = []
    for metric, entry in delta_stats.items():
        mean = float(entry["mean"])
        if (metric in HIGHER_IS_BETTER and mean < 0.0) or (
            metric in LOWER_IS_BETTER and mean > 0.0
        ):
            worse.append({"metric": metric, "mean_delta": mean})
    return worse


def build_report(
    outcomes: Sequence[TrialOutcome],
    *,
    suite: str,
    fingerprint: EvaluationFingerprint,
    policies: Sequence[str],
    baseline: str | None = None,
    robustness: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble group metrics, paired deltas vs baseline, latency, and fingerprints."""
    ordered_policies = list(dict.fromkeys(policies))
    by_policy: dict[str, list[TrialOutcome]] = defaultdict(list)
    for item in outcomes:
        by_policy[item.policy_id].append(item)

    groups_out: dict[str, Any] = {}
    for group in GROUPS:
        subset = [item for item in outcomes if group == "all" or item.load_regime == group]
        scenario_count = len({item.scenario_id for item in subset})
        policy_metrics: dict[str, dict[str, float]] = {}
        policy_p90: dict[str, dict[str, float]] = {}
        for pol in ordered_policies:
            pol_items = [item for item in subset if item.policy_id == pol]
            if pol_items:
                means, p90s = _aggregate_metrics(pol_items)
                policy_metrics[pol] = means
                policy_p90[pol] = p90s
        groups_out[group] = {
            "scenarios": scenario_count,
            "metrics": policy_metrics,
            "p90": policy_p90,
        }

    baseline_name = (
        baseline
        if baseline is not None and baseline in by_policy
        else (ordered_policies[0] if ordered_policies else None)
    )
    paired_delta: dict[str, Any] = {}
    if baseline_name is not None:
        base_map = {(item.scenario_id, item.seed): item for item in by_policy[baseline_name]}
        for pol in ordered_policies:
            if pol == baseline_name or pol not in by_policy:
                continue
            cand_map = {(item.scenario_id, item.seed): item for item in by_policy[pol]}
            common = sorted(set(base_map) & set(cand_map))
            overall = _paired_stats(base_map, cand_map, common)
            by_group: dict[str, Any] = {}
            unfavorable: dict[str, list[dict[str, Any]]] = {}
            all_bad = _regressions(overall)
            if all_bad:
                unfavorable["all"] = all_bad
            for regime in ("normal", "peak", "stress"):
                regime_keys = [k for k in common if base_map[k].load_regime == regime]
                if regime_keys:
                    r_stats = _paired_stats(base_map, cand_map, regime_keys)
                    by_group[regime] = r_stats
                    r_bad = _regressions(r_stats)
                    if r_bad:
                        unfavorable[regime] = r_bad
            paired_delta[f"{pol}-vs-{baseline_name}"] = {
                **overall,
                "by_group": by_group,
                "unfavorable": unfavorable,
            }

    latency_ms = {
        pol: _latency_stats(by_policy[pol]) for pol in ordered_policies if pol in by_policy
    }
    return {
        "report_version": "1.0",
        "suite": suite,
        "fingerprint": fingerprint.to_dict(),
        "policies": ordered_policies,
        "baseline": baseline_name,
        "groups": groups_out,
        "paired_delta": paired_delta,
        "latency_ms": latency_ms,
        "robustness": dict(robustness) if robustness is not None else {},
    }


def write_reports(
    out_dir: Path,
    report: Mapping[str, Any],
    outcomes: Sequence[TrialOutcome],
) -> dict[str, Path]:
    """Write ``report.json``, ``report.csv``, ``trials.csv``, and ``report.md``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "report.json"
    summary_csv = out_dir / "report.csv"
    trials_csv = out_dir / "trials.csv"
    md_path = out_dir / "report.md"

    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    _write_summary_csv(summary_csv, report)
    _write_trials_csv(trials_csv, outcomes)
    _write_markdown(md_path, report)
    return {
        "json": json_path,
        "csv": summary_csv,
        "trials_csv": trials_csv,
        "markdown": md_path,
    }


def _write_summary_csv(path: Path, report: Mapping[str, Any]) -> None:
    fieldnames = ["section", "group", "policy_or_pair", "metric", "mean", "p90", "min", "max", "n"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for group, body in report["groups"].items():
            for pol, metric_map in body["metrics"].items():
                p90_map = body.get("p90", {}).get(pol, {})
                for metric, mean in metric_map.items():
                    writer.writerow(
                        {
                            "section": "group_metric",
                            "group": group,
                            "policy_or_pair": pol,
                            "metric": metric,
                            "mean": mean,
                            "p90": p90_map.get(metric, ""),
                            "min": "",
                            "max": "",
                            "n": body["scenarios"],
                        }
                    )
        for pair, payload in report["paired_delta"].items():
            for metric in METRICS:
                entry = payload.get(metric)
                if entry is not None:
                    writer.writerow(
                        {
                            "section": "paired_delta",
                            "group": "all",
                            "policy_or_pair": pair,
                            "metric": metric,
                            "mean": entry["mean"],
                            "p90": entry["p90"],
                            "min": entry["min"],
                            "max": entry["max"],
                            "n": entry["n"],
                        }
                    )
            for regime, r_map in payload.get("by_group", {}).items():
                for metric, entry in r_map.items():
                    writer.writerow(
                        {
                            "section": "paired_delta",
                            "group": regime,
                            "policy_or_pair": pair,
                            "metric": metric,
                            "mean": entry["mean"],
                            "p90": entry["p90"],
                            "min": entry["min"],
                            "max": entry["max"],
                            "n": entry["n"],
                        }
                    )


def _write_trials_csv(path: Path, outcomes: Sequence[TrialOutcome]) -> None:
    fieldnames = [
        "scenario_id",
        "load_regime",
        "policy_id",
        "seed",
        "task_count",
        "completed_tasks",
        "on_time_tasks",
        *METRICS,
        "replan_p50_ms",
        "replan_p95_ms",
        "replan_max_ms",
        "wall_ms",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for item in outcomes:
            s = item.summary
            lat = s.get("replan_latency_ms") or {}
            row = {
                "scenario_id": item.scenario_id,
                "load_regime": item.load_regime,
                "policy_id": item.policy_id,
                "seed": item.seed,
                "task_count": s.get("task_count", ""),
                "completed_tasks": s.get("completed_tasks", ""),
                "on_time_tasks": s.get("on_time_tasks", ""),
                **{metric: s.get(metric, "") for metric in METRICS},
                "replan_p50_ms": lat.get("p50", ""),
                "replan_p95_ms": lat.get("p95", ""),
                "replan_max_ms": lat.get("max", ""),
                "wall_ms": _round(item.wall_ms),
            }
            writer.writerow(row)


def _write_markdown(path: Path, report: Mapping[str, Any]) -> None:
    fp = report["fingerprint"]
    lines = [
        f"# Batch Evaluation Report: {report['suite']}",
        "",
        f"- **Report Version**: `{report['report_version']}`",
        f"- **Baseline**: `{report.get('baseline')}`",
        f"- **Policies**: {', '.join(f'`{p}`' for p in report['policies'])}",
        f"- **Code Fingerprint**: `{fp['code']}`",
        f"- **Input Fingerprint**: `{fp['inputs']}`",
        f"- **Dependencies**: `{fp['deps']}`",
        "",
        "## Group Metrics",
        "",
    ]
    for group in GROUPS:
        body = report["groups"][group]
        if not body["metrics"]:
            continue
        lines.extend(
            [
                f"### Group `{group}` ({body['scenarios']} scenarios)",
                "",
                "| Policy | On-Time (%) | Mean Tardiness (min) | P90 Tardiness (min) | "
                "Energy/Task (kWh) | Reserve Violations | Unassigned |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for pol, m in body["metrics"].items():
            lines.append(
                f"| `{pol}` | {m.get('on_time_completion_rate_pct', 0.0):.2f} | "
                f"{m.get('mean_tardiness_min', 0.0):.3f} | "
                f"{m.get('p90_tardiness_min', 0.0):.3f} | "
                f"{m.get('energy_per_completed_task_kwh', 0.0):.3f} | "
                f"{m.get('reserve_violations', 0)} | {m.get('unassigned_tasks', 0)} |"
            )
        lines.append("")

    if report["paired_delta"]:
        lines.extend(["## Paired Comparisons", ""])
        for pair, payload in report["paired_delta"].items():
            lines.extend(
                [
                    f"### `{pair}`",
                    "",
                    "| Group | On-Time Δ (pct) | Mean Tardiness Δ (min) | "
                    "P90 Tardiness Δ (min) | Energy/Task Δ (kWh) |",
                    "| --- | ---: | ---: | ---: | ---: |",
                ]
            )
            groups_rows = [("all", payload), *list(payload.get("by_group", {}).items())]
            for gname, gstats in groups_rows:
                ot = gstats.get("on_time_completion_rate_pct", {}).get("mean", 0.0)
                mt = gstats.get("mean_tardiness_min", {}).get("mean", 0.0)
                p90 = gstats.get("p90_tardiness_min", {}).get("mean", 0.0)
                en = gstats.get("energy_per_completed_task_kwh", {}).get("mean", 0.0)
                lines.append(f"| `{gname}` | {ot:+.3f} | {mt:+.3f} | {p90:+.3f} | {en:+.3f} |")
            if payload.get("unfavorable"):
                lines.append("")
                lines.append(f"- Unfavorable deltas preserved verbatim: `{payload['unfavorable']}`")
            lines.append("")

    lines.extend(
        [
            "## Replan Latency (ms)",
            "",
            "| Policy | P50 (ms) | P95 (ms) | Max (ms) | Decisions |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for pol, lat in report["latency_ms"].items():
        lines.append(f"| `{pol}` | {lat['p50']} | {lat['p95']} | {lat['max']} | {lat['count']} |")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
