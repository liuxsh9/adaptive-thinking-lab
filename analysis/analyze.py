"""
Analyze all captured distillation test data and generate a summary report.
"""

import json
import os
import glob
from collections import defaultdict
from datetime import datetime

CAPTURES_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "captures")


def analyze_all_captures():
    """Analyze all JSON capture files from the intercept proxy."""
    files = sorted(glob.glob(os.path.join(CAPTURES_DIR, "*.json")))
    print(f"Found {len(files)} capture files")

    stats = defaultdict(lambda: {"total": 0, "with_thinking": 0, "thinking_chars": 0, "content_chars": 0})

    for f in files:
        if "report" in f or "comparison" in f or "test_" in f:
            continue  # Skip aggregate reports
        try:
            data = json.load(open(f))
            model = data.get("request", {}).get("model", "unknown")
            resp = data.get("response", {})

            if resp.get("streaming"):
                analysis = resp.get("analysis", {})
                has_thinking = analysis.get("has_thinking", False)
                thinking_len = analysis.get("total_thinking_length", 0)
                content_len = analysis.get("total_content_length", 0)
            else:
                analysis = resp.get("analysis", {})
                has_thinking = analysis.get("has_thinking", False)
                thinking_len = analysis.get("thinking_length", 0)
                content_len = analysis.get("content_length", 0)

            stats[model]["total"] += 1
            if has_thinking:
                stats[model]["with_thinking"] += 1
            stats[model]["thinking_chars"] += thinking_len
            stats[model]["content_chars"] += content_len
        except:
            continue

    print(f"\n{'Model':<35} {'Calls':<8} {'With Thinking':<15} {'Rate':<8} {'Avg Think':<12} {'Avg Content'}")
    print("-" * 95)
    for model, s in sorted(stats.items()):
        rate = f"{100*s['with_thinking']/s['total']:.0f}%" if s['total'] > 0 else "N/A"
        avg_think = s['thinking_chars'] // max(s['with_thinking'], 1)
        avg_content = s['content_chars'] // max(s['total'], 1)
        print(f"{model:<35} {s['total']:<8} {s['with_thinking']:<15} {rate:<8} {avg_think:<12} {avg_content}")


def analyze_test_reports():
    """Analyze test result reports."""
    reports = sorted(glob.glob(os.path.join(CAPTURES_DIR, "test_*.json")))
    if not reports:
        print("No test reports found")
        return

    print(f"\n\n{'='*80}")
    print("TEST REPORT ANALYSIS")
    print(f"{'='*80}\n")

    all_results = []
    for f in reports:
        data = json.load(open(f))
        model = data.get("model", "?")
        label = data.get("label", "?")
        summary = data.get("summary", {})

        result = {
            "file": os.path.basename(f),
            "model": model,
            "label": label,
            "rate": summary.get("reasoning_rate", "?"),
            "first_empty": summary.get("first_empty_turn"),
            "total_reasoning": summary.get("total_reasoning_chars", 0),
            "total_content": summary.get("total_content_chars", 0),
        }
        all_results.append(result)

        # Per-turn detail
        turns = data.get("turns", [])
        turn_detail = " ".join(
            f"T{t['turn']}:{'✓' if t.get('has_reasoning') else '✗'}({t.get('reasoning_length',0)})"
            for t in turns
        )
        print(f"{model:<30} [{label:<20}] {result['rate']:<10} {turn_detail}")

    return all_results


def analyze_comparison_reports():
    """Analyze comparison test reports."""
    reports = sorted(glob.glob(os.path.join(CAPTURES_DIR, "comparison_*.json")))
    if not reports:
        print("\nNo comparison reports found yet")
        return

    print(f"\n\n{'='*80}")
    print("STRATEGY COMPARISON")
    print(f"{'='*80}\n")

    for f in reports:
        data = json.load(open(f))
        print(f"Report: {os.path.basename(f)}\n")

        print(f"{'Model':<30} {'Strategy':<25} {'Rate':<10} {'Total Reasoning':<15} {'Per-Turn'}")
        print("-" * 95)

        for key, r in data.items():
            turns = r.get("turns", [])
            turn_detail = " ".join(
                f"{'✓' if t.get('has_reasoning') else '✗'}"
                for t in turns
            )
            print(f"{r['model']:<30} {r['strategy']:<25} {r.get('thinking_rate','?'):<10} {r.get('total_reasoning_chars',0):<15} {turn_detail}")


def analyze_hack_reports():
    """Analyze hack test reports."""
    reports = sorted(glob.glob(os.path.join(CAPTURES_DIR, "hacks_report_*.json")))
    if not reports:
        return

    print(f"\n\n{'='*80}")
    print("HACK STRATEGY RESULTS")
    print(f"{'='*80}\n")

    for f in reports:
        data = json.load(open(f))
        for hack_name, results in data.items():
            if hack_name == "model_variants":
                print(f"\n  Model Variants:")
                for model_name, model_results in results.items():
                    thinking = sum(1 for r in model_results if r["has_reasoning"])
                    total = len(model_results)
                    turns = " ".join(
                        f"{'✓' if r['has_reasoning'] else '✗'}({r['reasoning_length']})"
                        for r in model_results
                    )
                    print(f"    {model_name:<35} {thinking}/{total} ({100*thinking/total:.0f}%)  {turns}")
            elif isinstance(results, list):
                thinking = sum(1 for r in results if r["has_reasoning"])
                total = len(results)
                turns = " ".join(
                    f"T{r['turn']}:{'✓' if r['has_reasoning'] else '✗'}({r['reasoning_length']})"
                    for r in results
                )
                print(f"  {hack_name:<35} {thinking}/{total} ({100*thinking/total:.0f}%)  {turns}")


if __name__ == "__main__":
    analyze_all_captures()
    analyze_test_reports()
    analyze_hack_reports()
    analyze_comparison_reports()
