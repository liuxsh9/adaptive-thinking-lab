"""
Multi-turn reasoning distillation test suite.

Tests whether Claude Opus 4.6 maintains reasoning/thinking content across
multiple conversation turns, and explores workarounds for the "empty reasoning" problem.

Usage:
    python tests/test_multi_turn.py [--proxy] [--model MODEL]

    --proxy    Route through local intercept proxy (localhost:4010)
    --model    Model ID to test (default: claude-opus-4-6)
"""

import json
import time
import sys
import os
import argparse
from datetime import datetime

# Use urllib to avoid external deps
import urllib.request
import urllib.error

# ---- Configuration ----

API_URL = os.environ.get("API_URL", "http://127.0.0.1:3000/v1")
PROXY_URL = "http://host.docker.internal:4010"  # When inside Docker
HOST_PROXY_URL = "http://127.0.0.1:4010"  # When on host directly
API_KEY = os.environ.get("API_KEY", "YOUR_API_KEY_HERE")

RESULTS_DIR = os.path.join(os.path.dirname(__file__), "..", "data", "captures")
os.makedirs(RESULTS_DIR, exist_ok=True)


def call_api(messages, model="claude-opus-4-6", base_url=None, stream=False,
             temperature=0.7, max_tokens=4096, extra_params=None):
    """Call OpenAI-compatible chat completions API."""
    url = (base_url or API_URL) + "/chat/completions"

    payload = {
        "model": model,
        "messages": messages,
        "stream": stream,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if extra_params:
        payload.update(extra_params)

    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {API_KEY}",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = resp.read().decode()
            return json.loads(body)
    except urllib.error.HTTPError as e:
        error_body = e.read().decode()
        print(f"  [API ERROR] {e.code}: {error_body[:500]}")
        return {"error": e.code, "detail": error_body}
    except Exception as e:
        print(f"  [ERROR] {e}")
        return {"error": str(e)}


def extract_reasoning(response):
    """Extract reasoning/thinking content from API response."""
    result = {
        "has_reasoning": False,
        "reasoning_text": "",
        "reasoning_length": 0,
        "content_text": "",
        "content_length": 0,
        "model": response.get("model", ""),
        "usage": response.get("usage"),
    }

    if "error" in response:
        result["error"] = response["error"]
        return result

    if "choices" not in response or not response["choices"]:
        return result

    msg = response["choices"][0].get("message", {})

    # Method 1: reasoning_content field (OpenAI-compatible thinking)
    if msg.get("reasoning_content"):
        result["has_reasoning"] = True
        result["reasoning_text"] = msg["reasoning_content"]
        result["reasoning_length"] = len(msg["reasoning_content"])

    # Method 2: thinking field
    if msg.get("thinking"):
        result["has_reasoning"] = True
        result["reasoning_text"] = msg["thinking"]
        result["reasoning_length"] = len(msg["thinking"])

    # Method 3: <think> tags in content
    content = msg.get("content", "")
    result["content_text"] = content
    result["content_length"] = len(content)

    import re
    think_match = re.search(r"<think>(.*?)</think>", content, re.DOTALL)
    if think_match:
        result["has_reasoning"] = True
        result["reasoning_text"] = think_match.group(1)
        result["reasoning_length"] = len(think_match.group(1))
        # Remove think tags from content for cleaner display
        result["content_text"] = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
        result["content_length"] = len(result["content_text"])

    return result


# ---- Test Scenarios ----

MULTI_TURN_CODING_SCENARIO = [
    # Turn 1: Start a complex task
    "I need to build a rate limiter in Python using the token bucket algorithm. Let's start with the core class design. What classes and methods do we need?",
    # Turn 2: Implementation detail
    "Good. Now implement the TokenBucket class with acquire() and _refill() methods.",
    # Turn 3: Extension
    "Add a decorator version so I can use @rate_limit(tokens_per_second=10) on functions.",
    # Turn 4: Debugging
    "I'm getting a race condition when multiple threads call acquire() simultaneously. How do we fix this with proper locking?",
    # Turn 5: Integration
    "Now integrate this with an async HTTP client - make an async version that works with asyncio.",
]

MULTI_TURN_REASONING_SCENARIO = [
    # Turn 1: Complex math
    "Prove that for any prime p > 2, the sum 1 + 1/2 + 1/3 + ... + 1/(p-1) has a numerator divisible by p when written as a single fraction.",
    # Turn 2: Follow-up
    "Can you extend this to show Wolstenholme's theorem: for p >= 5, the numerator is actually divisible by p^2?",
    # Turn 3: Application
    "How does this relate to the Bernoulli numbers? Specifically, what can we say about B_{p-1} mod p?",
    # Turn 4: Computation
    "Compute the actual values for p = 7 and p = 11 to verify.",
    # Turn 5: Generalization
    "Is there an analogue of Wolstenholme's theorem for composite numbers? What about for p^2 dividing the numerator of 1 + 1/2 + ... + 1/(p^2-1)?",
]

FORCE_THINKING_SYSTEM_PROMPT = """You are a deep reasoning assistant. For EVERY response, you MUST:
1. Start with a detailed <think>...</think> block containing your step-by-step reasoning
2. Show your full chain of thought, including any uncertainty or alternatives considered
3. NEVER skip the thinking block, even for simple follow-ups
4. The thinking block should be at least 200 words

Your thinking process must be visible in every single response."""

SCENARIOS = {
    "coding": MULTI_TURN_CODING_SCENARIO,
    "reasoning": MULTI_TURN_REASONING_SCENARIO,
}


def run_multi_turn_test(scenario_name, model, base_url, num_turns=None,
                        system_prompt=None, label="default"):
    """Run a multi-turn conversation and track reasoning presence per turn."""
    scenario = SCENARIOS[scenario_name]
    if num_turns:
        scenario = scenario[:num_turns]

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    results = {
        "test_id": f"{scenario_name}_{model}_{label}_{datetime.now().strftime('%Y%m%d_%H%M%S')}",
        "scenario": scenario_name,
        "model": model,
        "label": label,
        "system_prompt": system_prompt is not None,
        "turns": [],
        "summary": {},
    }

    print(f"\n{'='*60}")
    print(f"TEST: {results['test_id']}")
    print(f"Model: {model} | Scenario: {scenario_name} | Label: {label}")
    print(f"Turns: {len(scenario)} | System prompt: {system_prompt is not None}")
    print(f"{'='*60}")

    for i, user_msg in enumerate(scenario):
        turn_num = i + 1
        print(f"\n--- Turn {turn_num}/{len(scenario)} ---")
        print(f"  User: {user_msg[:80]}...")

        messages.append({"role": "user", "content": user_msg})

        t0 = time.time()
        response = call_api(messages, model=model, base_url=base_url)
        elapsed = time.time() - t0

        analysis = extract_reasoning(response)

        # Build assistant message for next turn
        if "error" not in analysis:
            # Include reasoning_content in message history if present
            assistant_msg = {"role": "assistant", "content": analysis["content_text"]}
            if analysis["reasoning_text"]:
                assistant_msg["reasoning_content"] = analysis["reasoning_text"]
            messages.append(assistant_msg)

        turn_result = {
            "turn": turn_num,
            "user_message_preview": user_msg[:100],
            "has_reasoning": analysis["has_reasoning"],
            "reasoning_length": analysis["reasoning_length"],
            "reasoning_preview": analysis["reasoning_text"][:300] if analysis["reasoning_text"] else "",
            "content_length": analysis["content_length"],
            "content_preview": analysis["content_text"][:200] if analysis["content_text"] else "",
            "elapsed_seconds": round(elapsed, 2),
            "model_returned": analysis.get("model", ""),
            "usage": analysis.get("usage"),
            "error": analysis.get("error"),
        }

        results["turns"].append(turn_result)

        icon = "+" if analysis["has_reasoning"] else "X"
        print(f"  [{icon}] reasoning={analysis['reasoning_length']} chars | content={analysis['content_length']} chars | {elapsed:.1f}s")
        if analysis["reasoning_text"]:
            print(f"  Reasoning preview: {analysis['reasoning_text'][:120]}...")

        time.sleep(1)  # Rate limit protection

    # Summary
    total_turns = len(results["turns"])
    thinking_turns = sum(1 for t in results["turns"] if t["has_reasoning"])
    results["summary"] = {
        "total_turns": total_turns,
        "turns_with_reasoning": thinking_turns,
        "turns_without_reasoning": total_turns - thinking_turns,
        "reasoning_rate": f"{thinking_turns}/{total_turns} ({100*thinking_turns/total_turns:.0f}%)",
        "first_empty_turn": next((t["turn"] for t in results["turns"] if not t["has_reasoning"]), None),
        "total_reasoning_chars": sum(t["reasoning_length"] for t in results["turns"]),
        "total_content_chars": sum(t["content_length"] for t in results["turns"]),
    }

    print(f"\n{'='*60}")
    print(f"SUMMARY: {results['summary']['reasoning_rate']} turns had reasoning")
    if results["summary"]["first_empty_turn"]:
        print(f"  First empty reasoning at turn: {results['summary']['first_empty_turn']}")
    print(f"  Total reasoning: {results['summary']['total_reasoning_chars']} chars")
    print(f"  Total content: {results['summary']['total_content_chars']} chars")
    print(f"{'='*60}")

    # Save results
    outfile = os.path.join(RESULTS_DIR, f"test_{results['test_id']}.json")
    with open(outfile, "w") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"  Saved: {outfile}")

    return results


def run_full_test_suite(base_url, models=None):
    """Run the complete test matrix."""
    if models is None:
        models = [
            "claude-opus-4-6",
            "claude-opus-4-6-thinking",
            "claude-opus-4-6-high",
        ]

    all_results = []

    for model in models:
        # T1: Single turn baseline
        print(f"\n\n{'#'*60}")
        print(f"# TESTING MODEL: {model}")
        print(f"{'#'*60}")

        # Multi-turn default (the key test)
        r = run_multi_turn_test("coding", model, base_url, label="default")
        all_results.append(r)

        # Multi-turn with force-thinking system prompt
        r = run_multi_turn_test("coding", model, base_url,
                                system_prompt=FORCE_THINKING_SYSTEM_PROMPT,
                                label="force_thinking")
        all_results.append(r)

        # Math reasoning scenario
        r = run_multi_turn_test("reasoning", model, base_url, num_turns=3, label="math")
        all_results.append(r)

    # Write combined report
    report = {
        "timestamp": datetime.now().isoformat(),
        "total_tests": len(all_results),
        "results": all_results,
        "comparative_summary": [],
    }

    for r in all_results:
        report["comparative_summary"].append({
            "test_id": r["test_id"],
            "model": r["model"],
            "label": r["label"],
            "reasoning_rate": r["summary"]["reasoning_rate"],
            "first_empty_turn": r["summary"]["first_empty_turn"],
            "total_reasoning_chars": r["summary"]["total_reasoning_chars"],
        })

    outfile = os.path.join(RESULTS_DIR, f"full_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json")
    with open(outfile, "w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    print(f"\n\nFull report saved: {outfile}")

    # Print comparative table
    print(f"\n\n{'='*80}")
    print("COMPARATIVE RESULTS")
    print(f"{'='*80}")
    print(f"{'Model':<30} {'Label':<20} {'Reasoning Rate':<15} {'First Empty':<12} {'Total Thinking'}")
    print(f"{'-'*30} {'-'*20} {'-'*15} {'-'*12} {'-'*15}")
    for s in report["comparative_summary"]:
        print(f"{s['model']:<30} {s['label']:<20} {s['reasoning_rate']:<15} {str(s['first_empty_turn']):<12} {s['total_reasoning_chars']}")

    return report


def run_quick_test(base_url, model="claude-opus-4-6"):
    """Quick single-turn test to verify API connectivity and thinking capture."""
    print("\n=== Quick Connectivity Test ===")
    messages = [
        {"role": "user", "content": "What is 127 * 43? Show your step-by-step reasoning."}
    ]
    response = call_api(messages, model=model, base_url=base_url)
    analysis = extract_reasoning(response)

    print(f"  Model: {analysis.get('model', '?')}")
    print(f"  Has reasoning: {analysis['has_reasoning']}")
    print(f"  Reasoning length: {analysis['reasoning_length']}")
    print(f"  Content length: {analysis['content_length']}")
    if analysis["reasoning_text"]:
        print(f"  Reasoning preview: {analysis['reasoning_text'][:200]}...")
    print(f"  Content preview: {analysis['content_text'][:200]}...")
    print(f"  Usage: {analysis.get('usage')}")
    return analysis


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Multi-turn reasoning distillation test")
    parser.add_argument("--proxy", action="store_true", help="Route through intercept proxy")
    parser.add_argument("--model", default=None, help="Specific model to test")
    parser.add_argument("--quick", action="store_true", help="Quick connectivity test only")
    parser.add_argument("--scenario", default="coding", choices=["coding", "reasoning"],
                        help="Scenario to run")
    parser.add_argument("--turns", type=int, default=None, help="Number of turns")
    parser.add_argument("--docker", action="store_true", help="Use Docker host proxy URL")
    parser.add_argument("--full", action="store_true", help="Run full test suite")
    args = parser.parse_args()

    if args.proxy:
        base_url = HOST_PROXY_URL if not args.docker else PROXY_URL
        print(f"Using intercept proxy: {base_url}")
    else:
        base_url = API_URL
        print(f"Direct API: {base_url}")

    if args.quick:
        run_quick_test(base_url, model=args.model or "claude-opus-4-6")
    elif args.full:
        models = [args.model] if args.model else None
        run_full_test_suite(base_url, models=models)
    else:
        model = args.model or "claude-opus-4-6"
        run_multi_turn_test(
            args.scenario, model, base_url,
            num_turns=args.turns,
            label="manual"
        )
