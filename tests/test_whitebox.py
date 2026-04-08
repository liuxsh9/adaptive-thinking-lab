"""
白帽逆向实验: 分析 Adaptive Thinking 的控制机制

已从代理日志逆向出 Claude Code 的请求结构:

1. thinking: {"type": "adaptive"}  ← 这是关键！客户端告诉后端用"自适应"模式
2. anthropic-beta headers: 包含多个 beta feature flags
3. metadata.session_id: 每个会话有唯一 ID
4. metadata.device_id: 设备指纹
5. x-claude-code-session-id header: 额外的 session 追踪

实验矩阵:
- A: 修改 thinking.type 从 "adaptive" → "enabled" + 固定 budget
- B: 破坏 session_id，每轮使用新 session
- C: 破坏 device_id
- D: 移除 anthropic-beta headers
- E: 组合: enabled thinking + 新 session + 高 budget
- F: 伪造长上下文(把前N轮的内容拼接成单条超长 message)
"""

import json
import time
import os
import sys
import uuid
import hashlib
from datetime import datetime

sys.path.insert(0, os.path.dirname(__file__))
from test_multi_turn import RESULTS_DIR, HOST_PROXY_URL, API_URL

import urllib.request
import urllib.error

API_KEY = os.environ.get("API_KEY", "YOUR_API_KEY_HERE")

# --- Claude Code 的真实请求模板 (从代理逆向) ---

CLAUDE_CODE_BETA_HEADERS = (
    "claude-code-20250219,"
    "interleaved-thinking-2025-05-14,"
    "context-management-2025-06-27,"
    "prompt-caching-scope-2026-01-05,"
    "effort-2025-11-24"
)

SYSTEM_PROMPT = [
    {"type": "text", "text": "You are an expert software engineer. Think deeply about every problem."},
]


def call_anthropic_api(messages, model="claude-opus-4-6", base_url=None,
                       thinking=None, session_id=None, device_id=None,
                       beta_headers=None, max_tokens=16000, effort=None,
                       extra_headers=None):
    """Call Anthropic Messages API with full control over all parameters."""
    url = (base_url or API_URL) + "/v1/messages"

    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "system": SYSTEM_PROMPT,
        "stream": False,
    }

    if thinking:
        payload["thinking"] = thinking

    # Build metadata matching Claude Code's format
    metadata = {}
    if session_id or device_id:
        user_id = {}
        if device_id:
            user_id["device_id"] = device_id
        if session_id:
            user_id["session_id"] = session_id
        user_id["account_uuid"] = ""
        metadata["user_id"] = json.dumps(user_id)
        payload["metadata"] = metadata

    headers = {
        "Content-Type": "application/json",
        "anthropic-version": "2023-06-01",
        "x-api-key": API_KEY,
    }

    if beta_headers:
        headers["anthropic-beta"] = beta_headers

    if session_id:
        headers["x-claude-code-session-id"] = session_id

    if effort:
        # Try to pass effort as a parameter (some providers support this)
        payload["effort"] = effort

    if extra_headers:
        headers.update(extra_headers)

    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers=headers)

    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            body = resp.read().decode()
            return json.loads(body)
    except urllib.error.HTTPError as e:
        error_body = e.read().decode()
        return {"error": e.code, "detail": error_body[:500]}
    except Exception as e:
        return {"error": str(e)}


def extract_thinking_anthropic(response):
    """Extract thinking from Anthropic format response."""
    result = {
        "has_thinking": False,
        "thinking_text": "",
        "thinking_length": 0,
        "content_text": "",
        "content_length": 0,
        "model": response.get("model", ""),
        "usage": response.get("usage"),
        "stop_reason": response.get("stop_reason"),
    }

    if "error" in response:
        result["error"] = response.get("error")
        result["detail"] = response.get("detail", "")[:200]
        return result

    for block in response.get("content", []):
        if block.get("type") == "thinking":
            result["has_thinking"] = True
            result["thinking_text"] += block.get("thinking", "")
            result["thinking_length"] += len(block.get("thinking", ""))
        elif block.get("type") == "text":
            result["content_text"] += block.get("text", "")
            result["content_length"] += len(block.get("text", ""))

    return result


TURNS = [
    "Design a lock-free concurrent queue in C using compare-and-swap. Explain the memory ordering requirements.",
    "Implement the enqueue operation with proper memory barriers. Handle the ABA problem.",
    "Now implement dequeue. How do we handle the empty queue case without blocking?",
    "Add a batch dequeue operation that pops up to N items atomically. Analyze the performance implications.",
    "Write a stress test: 8 producer threads, 4 consumer threads, verify no data loss over 1M operations.",
]


def run_experiment(name, description, turns, model, base_url,
                   thinking_config=None, session_strategy="fixed",
                   device_id=None, beta_headers=None,
                   history_strategy="baseline", effort=None,
                   extra_headers=None):
    """Run a single experiment with specific parameters."""

    fixed_session = str(uuid.uuid4())
    fixed_device = device_id or hashlib.sha256(b"test-device").hexdigest()

    messages = []
    results = []

    print(f"\n{'='*60}")
    print(f"EXPERIMENT: {name}")
    print(f"  {description}")
    print(f"  model={model} thinking={thinking_config}")
    print(f"  session={session_strategy} history={history_strategy}")
    print(f"{'='*60}")

    for i, turn in enumerate(turns):
        # Determine session_id for this turn
        if session_strategy == "fixed":
            sid = fixed_session
        elif session_strategy == "per_turn":
            sid = str(uuid.uuid4())  # New session each turn
        elif session_strategy == "none":
            sid = None
        else:
            sid = fixed_session

        messages.append({"role": "user", "content": turn})

        t0 = time.time()
        response = call_anthropic_api(
            messages, model=model, base_url=base_url,
            thinking=thinking_config,
            session_id=sid,
            device_id=fixed_device,
            beta_headers=beta_headers,
            effort=effort,
            extra_headers=extra_headers,
        )
        elapsed = time.time() - t0

        analysis = extract_thinking_anthropic(response)

        # Build history based on strategy
        if "error" not in analysis:
            if history_strategy == "embed":
                if analysis["thinking_text"]:
                    content = f"<think>\n{analysis['thinking_text']}\n</think>\n\n{analysis['content_text']}"
                else:
                    content = analysis["content_text"]
                messages.append({"role": "assistant", "content": content})
            elif history_strategy == "with_thinking_blocks":
                # Reconstruct with thinking blocks (Anthropic format)
                content_blocks = []
                if analysis["thinking_text"]:
                    content_blocks.append({"type": "thinking", "thinking": analysis["thinking_text"]})
                content_blocks.append({"type": "text", "text": analysis["content_text"]})
                messages.append({"role": "assistant", "content": content_blocks})
            else:  # baseline
                messages.append({"role": "assistant", "content": analysis["content_text"]})
        else:
            # On error, add a placeholder to keep turn count correct
            messages.append({"role": "assistant", "content": f"[Error: {analysis.get('error')}]"})

        icon = "+" if analysis["has_thinking"] else "X"
        err = f" ERROR:{analysis.get('error','')}" if "error" in analysis else ""
        print(f"  T{i+1}: [{icon}] thinking={analysis['thinking_length']:>5} | content={analysis['content_length']:>5} | {elapsed:.1f}s{err}")
        if analysis["thinking_text"]:
            print(f"       preview: {analysis['thinking_text'][:120]}...")

        results.append({
            "turn": i + 1,
            "has_thinking": analysis["has_thinking"],
            "thinking_length": analysis["thinking_length"],
            "content_length": analysis["content_length"],
            "elapsed": round(elapsed, 1),
            "session_id": sid,
            "error": analysis.get("error"),
        })
        time.sleep(0.5)

    thinking = sum(1 for r in results if r["has_thinking"])
    total = len(results)
    total_thinking_chars = sum(r["thinking_length"] for r in results)
    print(f"\n  => {thinking}/{total} ({100*thinking/total:.0f}%) | total_thinking={total_thinking_chars} chars")

    return {
        "name": name,
        "description": description,
        "model": model,
        "thinking_config": thinking_config,
        "session_strategy": session_strategy,
        "history_strategy": history_strategy,
        "turns": results,
        "thinking_rate": f"{thinking}/{total}",
        "thinking_pct": round(100 * thinking / total),
        "total_thinking_chars": total_thinking_chars,
    }


def run_all_experiments(base_url):
    """Run the complete experiment matrix."""
    all_results = []
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    # === EXPERIMENT A: thinking type 对比 ===
    # A1: adaptive (Claude Code 默认)
    all_results.append(run_experiment(
        "A1_adaptive_thinking",
        "Claude Code 默认: thinking.type=adaptive (模型自决)",
        TURNS, "claude-opus-4-6", base_url,
        thinking_config={"type": "adaptive"},
        beta_headers=CLAUDE_CODE_BETA_HEADERS,
    ))

    # A2: enabled + 固定高 budget
    all_results.append(run_experiment(
        "A2_enabled_high_budget",
        "强制启用: thinking.type=enabled, budget=10000",
        TURNS, "claude-opus-4-6", base_url,
        thinking_config={"type": "enabled", "budget_tokens": 10000},
        beta_headers=CLAUDE_CODE_BETA_HEADERS,
    ))

    # A3: enabled + 超高 budget
    all_results.append(run_experiment(
        "A3_enabled_max_budget",
        "强制启用: thinking.type=enabled, budget=50000",
        TURNS, "claude-opus-4-6", base_url,
        thinking_config={"type": "enabled", "budget_tokens": 50000},
        beta_headers=CLAUDE_CODE_BETA_HEADERS,
    ))

    # === EXPERIMENT B: Session 破坏实验 ===
    # B1: 每轮新 session (破坏连续性)
    all_results.append(run_experiment(
        "B1_new_session_per_turn",
        "每轮使用新 session_id (后端认为是全新对话)",
        TURNS, "claude-opus-4-6", base_url,
        thinking_config={"type": "adaptive"},
        session_strategy="per_turn",
        beta_headers=CLAUDE_CODE_BETA_HEADERS,
    ))

    # B2: 无 session_id
    all_results.append(run_experiment(
        "B2_no_session",
        "完全不传 session_id (无追踪)",
        TURNS, "claude-opus-4-6", base_url,
        thinking_config={"type": "adaptive"},
        session_strategy="none",
        beta_headers=CLAUDE_CODE_BETA_HEADERS,
    ))

    # === EXPERIMENT C: 组合攻击 ===
    # C1: enabled thinking + 新 session 每轮 + 高 budget
    all_results.append(run_experiment(
        "C1_full_attack",
        "组合: enabled+budget=10000 + 每轮新session + embed history",
        TURNS, "claude-opus-4-6", base_url,
        thinking_config={"type": "enabled", "budget_tokens": 10000},
        session_strategy="per_turn",
        history_strategy="embed",
        beta_headers=CLAUDE_CODE_BETA_HEADERS,
    ))

    # === EXPERIMENT D: beta headers 影响 ===
    # D1: 无 beta headers
    all_results.append(run_experiment(
        "D1_no_beta_headers",
        "移除所有 anthropic-beta headers",
        TURNS, "claude-opus-4-6", base_url,
        thinking_config={"type": "enabled", "budget_tokens": 10000},
        beta_headers=None,
    ))

    # === EXPERIMENT E: 使用 -thinking 模型变体 + enabled ===
    all_results.append(run_experiment(
        "E1_thinking_model_enabled",
        "-thinking 变体 + enabled type + budget=10000",
        TURNS, "claude-opus-4-6-thinking", base_url,
        thinking_config={"type": "enabled", "budget_tokens": 10000},
        beta_headers=CLAUDE_CODE_BETA_HEADERS,
    ))

    # Save
    outfile = os.path.join(RESULTS_DIR, f"whitebox_experiments_{ts}.json")
    with open(outfile, "w") as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False)

    # Summary table
    print(f"\n\n{'='*80}")
    print("EXPERIMENT COMPARISON SUMMARY")
    print(f"{'='*80}")
    print(f"{'Name':<35} {'Rate':<10} {'Total Think':<12} {'Per-Turn Detail'}")
    print(f"{'-'*35} {'-'*10} {'-'*12} {'-'*30}")
    for r in all_results:
        turns = " ".join(
            f"{'✓' if t['has_thinking'] else '✗'}"
            for t in r["turns"]
        )
        print(f"{r['name']:<35} {r['thinking_rate']:<10} {r['total_thinking_chars']:<12} {turns}")

    print(f"\nSaved: {outfile}")
    return all_results


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--proxy", action="store_true")
    parser.add_argument("--experiment", default="all",
                        choices=["all", "A", "B", "C", "D", "E"])
    args = parser.parse_args()

    base_url = HOST_PROXY_URL if args.proxy else API_URL
    run_all_experiments(base_url)
