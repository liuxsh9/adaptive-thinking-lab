"""
Targeted hacks to force reasoning in every turn.
Tests specific workarounds for the "empty reasoning" problem.
"""

import json
import time
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_multi_turn import call_api, extract_reasoning, RESULTS_DIR, HOST_PROXY_URL

from datetime import datetime


def test_hack_per_turn_injection(base_url, model="claude-opus-4-6-thinking"):
    """Hack 1: Inject 'think step by step' instruction in EVERY user message."""
    SUFFIX = "\n\n(Important: Before answering, think through this step-by-step in your internal reasoning. Show your full chain of thought.)"

    turns = [
        "Design a Python class for a thread-safe connection pool. What's the architecture?",
        "Implement the ConnectionPool class with acquire() and release() methods.",
        "Add connection health checking - pool should validate connections before returning them.",
        "Add automatic connection recycling after N uses or T seconds of lifetime.",
        "Write comprehensive unit tests for the connection pool.",
    ]

    messages = []
    results = []

    print(f"\n{'='*60}")
    print(f"HACK TEST: Per-turn reasoning injection")
    print(f"Model: {model}")
    print(f"{'='*60}")

    for i, turn in enumerate(turns):
        injected = turn + SUFFIX
        messages.append({"role": "user", "content": injected})

        t0 = time.time()
        response = call_api(messages, model=model, base_url=base_url)
        elapsed = time.time() - t0

        analysis = extract_reasoning(response)

        assistant_msg = {"role": "assistant", "content": analysis["content_text"]}
        if analysis["reasoning_text"]:
            assistant_msg["reasoning_content"] = analysis["reasoning_text"]
        messages.append(assistant_msg)

        icon = "+" if analysis["has_reasoning"] else "X"
        print(f"  Turn {i+1}: [{icon}] reasoning={analysis['reasoning_length']} | content={analysis['content_length']} | {elapsed:.1f}s")

        results.append({
            "turn": i + 1,
            "has_reasoning": analysis["has_reasoning"],
            "reasoning_length": analysis["reasoning_length"],
            "content_length": analysis["content_length"],
        })
        time.sleep(1)

    thinking_turns = sum(1 for r in results if r["has_reasoning"])
    print(f"\n  Result: {thinking_turns}/{len(results)} turns had reasoning")
    return results


def test_hack_reasoning_in_history(base_url, model="claude-opus-4-6-thinking"):
    """Hack 2: Embed reasoning into content with <think> tags when passing history back.
    If the API returns reasoning_content separately, we merge it INTO the content
    field of the assistant message for history, so subsequent turns can 'see' the thinking."""

    turns = [
        "Explain the CAP theorem with a concrete example using a distributed database.",
        "Now explain how eventual consistency works as a compromise. Give a real example.",
        "What consistency models exist between strong and eventual? Compare them.",
        "How does Google Spanner achieve external consistency? Explain TrueTime.",
        "Design a system that needs to choose between CP and AP for different operations.",
    ]

    messages = [
        {"role": "system", "content": "You are a distributed systems expert. Always reason deeply before answering."}
    ]
    results = []

    print(f"\n{'='*60}")
    print(f"HACK TEST: Embed reasoning in history (inject <think> into content)")
    print(f"Model: {model}")
    print(f"{'='*60}")

    for i, turn in enumerate(turns):
        messages.append({"role": "user", "content": turn})

        t0 = time.time()
        response = call_api(messages, model=model, base_url=base_url)
        elapsed = time.time() - t0

        analysis = extract_reasoning(response)

        # KEY HACK: If reasoning was returned separately, merge it into content
        # This way subsequent turns "see" the thinking in the conversation history
        if analysis["reasoning_text"]:
            merged_content = f"<think>\n{analysis['reasoning_text']}\n</think>\n\n{analysis['content_text']}"
        else:
            merged_content = analysis["content_text"]

        assistant_msg = {"role": "assistant", "content": merged_content}
        # Still include reasoning_content for API compatibility
        if analysis["reasoning_text"]:
            assistant_msg["reasoning_content"] = analysis["reasoning_text"]
        messages.append(assistant_msg)

        icon = "+" if analysis["has_reasoning"] else "X"
        print(f"  Turn {i+1}: [{icon}] reasoning={analysis['reasoning_length']} | content={analysis['content_length']} | {elapsed:.1f}s")

        results.append({
            "turn": i + 1,
            "has_reasoning": analysis["has_reasoning"],
            "reasoning_length": analysis["reasoning_length"],
            "content_length": analysis["content_length"],
        })
        time.sleep(1)

    thinking_turns = sum(1 for r in results if r["has_reasoning"])
    print(f"\n  Result: {thinking_turns}/{len(results)} turns had reasoning")
    return results


def test_hack_drop_reasoning_from_history(base_url, model="claude-opus-4-6-thinking"):
    """Hack 3: Intentionally DROP reasoning_content from history.
    Some users report that including reasoning_content in history causes the model
    to think it 'already reasoned' and skip subsequent reasoning."""

    turns = [
        "Explain how B-trees work and why they're used in databases.",
        "How do B+ trees differ? What are the performance implications?",
        "Explain write-ahead logging and how it interacts with B-tree operations.",
        "How does MVCC work on top of B-trees? Explain PostgreSQL's approach.",
        "Design an index structure optimized for time-series data. Compare with B-trees.",
    ]

    messages = [
        {"role": "system", "content": "You must always reason deeply. Show full chain of thought."}
    ]
    results = []

    print(f"\n{'='*60}")
    print(f"HACK TEST: Drop reasoning_content from history (fresh reasoning each turn)")
    print(f"Model: {model}")
    print(f"{'='*60}")

    for i, turn in enumerate(turns):
        messages.append({"role": "user", "content": turn})

        t0 = time.time()
        response = call_api(messages, model=model, base_url=base_url)
        elapsed = time.time() - t0

        analysis = extract_reasoning(response)

        # KEY HACK: Never include reasoning_content in history
        # Only include the final content, no reasoning trace
        assistant_msg = {"role": "assistant", "content": analysis["content_text"]}
        # DO NOT include reasoning_content
        messages.append(assistant_msg)

        icon = "+" if analysis["has_reasoning"] else "X"
        print(f"  Turn {i+1}: [{icon}] reasoning={analysis['reasoning_length']} | content={analysis['content_length']} | {elapsed:.1f}s")

        results.append({
            "turn": i + 1,
            "has_reasoning": analysis["has_reasoning"],
            "reasoning_length": analysis["reasoning_length"],
            "content_length": analysis["content_length"],
        })
        time.sleep(1)

    thinking_turns = sum(1 for r in results if r["has_reasoning"])
    print(f"\n  Result: {thinking_turns}/{len(results)} turns had reasoning")
    return results


def test_model_variants(base_url):
    """Test different model variants to compare reasoning behavior."""
    models = [
        "claude-opus-4-6",
        "claude-opus-4-6-thinking",
        "claude-opus-4-6-high",
        "claude-opus-4-6-max",
    ]

    turns = [
        "Design a lock-free queue in C. Explain the algorithm step by step.",
        "Implement the enqueue and dequeue operations with proper memory ordering.",
        "Add ABA problem prevention. Explain tagged pointers or hazard pointers approach.",
    ]

    all_results = {}

    for model in models:
        messages = []
        results = []

        print(f"\n{'='*60}")
        print(f"MODEL VARIANT TEST: {model}")
        print(f"{'='*60}")

        for i, turn in enumerate(turns):
            messages.append({"role": "user", "content": turn})

            t0 = time.time()
            response = call_api(messages, model=model, base_url=base_url)
            elapsed = time.time() - t0

            analysis = extract_reasoning(response)

            assistant_msg = {"role": "assistant", "content": analysis["content_text"]}
            if analysis["reasoning_text"]:
                assistant_msg["reasoning_content"] = analysis["reasoning_text"]
            messages.append(assistant_msg)

            icon = "+" if analysis["has_reasoning"] else "X"
            print(f"  Turn {i+1}: [{icon}] reasoning={analysis['reasoning_length']} | content={analysis['content_length']} | {elapsed:.1f}s")

            results.append({
                "turn": i + 1,
                "has_reasoning": analysis["has_reasoning"],
                "reasoning_length": analysis["reasoning_length"],
            })
            time.sleep(1)

        thinking_turns = sum(1 for r in results if r["has_reasoning"])
        print(f"  Result: {thinking_turns}/{len(results)} turns had reasoning")
        all_results[model] = results

    return all_results


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--proxy", action="store_true")
    parser.add_argument("--model", default="claude-opus-4-6-thinking")
    parser.add_argument("--hack", default="all",
                        choices=["inject", "embed", "drop", "variants", "all"])
    args = parser.parse_args()

    base_url = HOST_PROXY_URL if args.proxy else "http://1.95.77.23:3000/v1"

    all_results = {}
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    if args.hack in ("inject", "all"):
        all_results["per_turn_injection"] = test_hack_per_turn_injection(base_url, args.model)

    if args.hack in ("embed", "all"):
        all_results["embed_reasoning_in_history"] = test_hack_reasoning_in_history(base_url, args.model)

    if args.hack in ("drop", "all"):
        all_results["drop_reasoning_from_history"] = test_hack_drop_reasoning_from_history(base_url, args.model)

    if args.hack in ("variants", "all"):
        all_results["model_variants"] = test_model_variants(base_url)

    # Save combined results
    outfile = os.path.join(RESULTS_DIR, f"hacks_report_{ts}.json")
    with open(outfile, "w") as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False)
    print(f"\n\nFull hack results saved: {outfile}")

    # Print comparison table
    print(f"\n{'='*70}")
    print("HACK COMPARISON SUMMARY")
    print(f"{'='*70}")
    for hack_name, results in all_results.items():
        if hack_name == "model_variants":
            for model_name, model_results in results.items():
                thinking = sum(1 for r in model_results if r["has_reasoning"])
                total = len(model_results)
                print(f"  {model_name:<35} {thinking}/{total} ({100*thinking/total:.0f}%)")
        elif isinstance(results, list):
            thinking = sum(1 for r in results if r["has_reasoning"])
            total = len(results)
            print(f"  {hack_name:<35} {thinking}/{total} ({100*thinking/total:.0f}%)")
