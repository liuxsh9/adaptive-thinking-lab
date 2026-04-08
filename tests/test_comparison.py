"""
Comprehensive comparison test: all hack strategies x all model variants.
Reduced to 3 turns for faster iteration, focused on finding the best combination.
"""

import json
import time
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
from test_multi_turn import call_api, extract_reasoning, RESULTS_DIR, HOST_PROXY_URL, API_URL

TURNS = [
    "Design a lock-free concurrent hash map in C++. What data structures and algorithms do we need? Analyze the trade-offs.",
    "Implement the insert and find operations. Handle hash collisions with open addressing and use atomic CAS operations.",
    "Add a resize mechanism. How do we safely resize while other threads are reading and writing? Implement a two-phase approach.",
    "Add iterator support that provides a consistent snapshot. How to handle concurrent modifications during iteration?",
    "Write a stress test that spawns 16 threads doing random insert/find/delete operations and verifies correctness.",
]

STRATEGIES = {
    "baseline": {
        "description": "Default: pass reasoning_content in history as-is",
        "build_history": lambda reasoning, content: (
            {"role": "assistant", "content": content, **({"reasoning_content": reasoning} if reasoning else {})}
        ),
    },
    "drop_reasoning": {
        "description": "Never include reasoning_content in history",
        "build_history": lambda reasoning, content: (
            {"role": "assistant", "content": content}
        ),
    },
    "embed_in_content": {
        "description": "Embed reasoning as <think> tags inside content",
        "build_history": lambda reasoning, content: (
            {"role": "assistant", "content": f"<think>\n{reasoning}\n</think>\n\n{content}" if reasoning else content}
        ),
    },
    "explicit_cot_request": {
        "description": "Append 'think step by step' to every user message",
        "user_suffix": "\n\n[Please reason through this step-by-step before answering.]",
        "build_history": lambda reasoning, content: (
            {"role": "assistant", "content": content, **({"reasoning_content": reasoning} if reasoning else {})}
        ),
    },
}

MODELS = [
    "claude-opus-4-6-thinking",
    "claude-opus-4-6-high",
]


def run_comparison(base_url, num_turns=5):
    results = {}
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    for model in MODELS:
        for strategy_name, strategy in STRATEGIES.items():
            key = f"{model}__{strategy_name}"
            messages = [
                {"role": "system", "content": "You are an expert systems programmer. Provide thorough, well-reasoned responses."}
            ]
            turn_results = []

            print(f"\n{'='*60}")
            print(f"{model} | {strategy_name}")
            print(f"  {strategy['description']}")
            print(f"{'='*60}")

            for i, turn in enumerate(TURNS[:num_turns]):
                user_msg = turn
                if "user_suffix" in strategy:
                    user_msg += strategy["user_suffix"]

                messages.append({"role": "user", "content": user_msg})

                t0 = time.time()
                response = call_api(messages, model=model, base_url=base_url)
                elapsed = time.time() - t0

                analysis = extract_reasoning(response)

                # Build history according to strategy
                hist_msg = strategy["build_history"](
                    analysis["reasoning_text"],
                    analysis["content_text"]
                )
                messages.append(hist_msg)

                icon = "+" if analysis["has_reasoning"] else "X"
                rlen = analysis["reasoning_length"]
                clen = analysis["content_length"]
                print(f"  T{i+1}: [{icon}] reasoning={rlen:>5} | content={clen:>5} | {elapsed:.1f}s")

                turn_results.append({
                    "turn": i + 1,
                    "has_reasoning": analysis["has_reasoning"],
                    "reasoning_length": rlen,
                    "content_length": clen,
                    "elapsed": round(elapsed, 1),
                })
                time.sleep(1)

            thinking = sum(1 for r in turn_results if r["has_reasoning"])
            total = len(turn_results)
            total_reasoning = sum(r["reasoning_length"] for r in turn_results)
            print(f"  => {thinking}/{total} ({100*thinking/total:.0f}%) | total_reasoning={total_reasoning}")

            results[key] = {
                "model": model,
                "strategy": strategy_name,
                "description": strategy["description"],
                "turns": turn_results,
                "thinking_rate": f"{thinking}/{total}",
                "thinking_pct": round(100 * thinking / total),
                "total_reasoning_chars": total_reasoning,
            }

    # Save
    outfile = os.path.join(RESULTS_DIR, f"comparison_{ts}.json")
    with open(outfile, "w") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    # Print summary table
    print(f"\n\n{'='*80}")
    print(f"{'Model':<30} {'Strategy':<25} {'Rate':<10} {'Total Reasoning'}")
    print(f"{'-'*30} {'-'*25} {'-'*10} {'-'*15}")
    for key, r in results.items():
        print(f"{r['model']:<30} {r['strategy']:<25} {r['thinking_rate']:<10} {r['total_reasoning_chars']}")
    print(f"\nSaved: {outfile}")

    return results


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--proxy", action="store_true")
    parser.add_argument("--turns", type=int, default=5)
    args = parser.parse_args()

    base_url = HOST_PROXY_URL if args.proxy else API_URL
    run_comparison(base_url, num_turns=args.turns)
