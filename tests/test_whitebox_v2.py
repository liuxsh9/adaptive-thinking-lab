"""
白帽逆向实验 v2: 通过 OpenAI 格式探测 Adaptive Thinking 控制机制

发现:
  - Anthropic 格式: provider 不返回 thinking blocks (被剥离)
  - OpenAI 格式: -thinking/-high 变体通过 reasoning_content 字段返回
  - 因此必须用 OpenAI 格式来研究 reasoning 控制机制

实验变量:
  A: thinking type (adaptive vs enabled vs budget)  → 映射为模型变体
  B: session_id 破坏 → 通过 OpenAI 格式自定义 header
  C: 伪造长上下文 → 把多轮拼接成单轮超长 prompt
  D: 强制 reasoning 提示注入
  E: temperature 和采样参数影响
"""

import json
import time
import os
import sys
import uuid
from datetime import datetime
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(__file__))
from test_multi_turn import RESULTS_DIR, HOST_PROXY_URL, API_URL

API_KEY = os.environ.get("API_KEY", "YOUR_API_KEY_HERE")


def call_openai_api(messages, model="claude-opus-4-6-thinking", base_url=None,
                    temperature=None, max_tokens=4096, extra_headers=None,
                    extra_body=None):
    """Call OpenAI-compatible API with full control."""
    url = (base_url or API_URL) + "/chat/completions"

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "max_tokens": max_tokens,
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if extra_body:
        payload.update(extra_body)

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}",
    }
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


def extract(response):
    """Extract reasoning from OpenAI response."""
    result = {
        "has_reasoning": False,
        "reasoning_text": "",
        "reasoning_length": 0,
        "content_text": "",
        "content_length": 0,
    }
    if "error" in response:
        result["error"] = response.get("error")
        return result

    msg = response.get("choices", [{}])[0].get("message", {})
    if msg.get("reasoning_content"):
        result["has_reasoning"] = True
        result["reasoning_text"] = msg["reasoning_content"]
        result["reasoning_length"] = len(msg["reasoning_content"])

    import re
    content = msg.get("content", "")
    result["content_text"] = content
    result["content_length"] = len(content)

    think_match = re.search(r"<think>(.*?)</think>", content, re.DOTALL)
    if think_match:
        result["has_reasoning"] = True
        result["reasoning_text"] = think_match.group(1)
        result["reasoning_length"] = len(think_match.group(1))
        result["content_text"] = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
        result["content_length"] = len(result["content_text"])

    return result


TURNS = [
    "Design a lock-free concurrent queue in C using compare-and-swap. Explain the memory ordering requirements.",
    "Implement the enqueue operation with proper memory barriers. Handle the ABA problem.",
    "Now implement dequeue. How do we handle the empty queue case without blocking?",
    "Add a batch dequeue operation that atomically pops up to N items. Analyze performance.",
    "Write a stress test: 8 producers, 4 consumers, verify no data loss over 1M operations.",
]


def run_exp(name, desc, model, base_url, turns=TURNS,
            system_prompt=None, history_mode="baseline",
            temperature=None, extra_headers=None, extra_body=None):
    """Generic experiment runner."""
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    results = []

    print(f"\n{'='*60}")
    print(f"[{name}] {desc}")
    print(f"  model={model} history={history_mode} temp={temperature}")
    print(f"{'='*60}")

    for i, turn in enumerate(turns):
        messages.append({"role": "user", "content": turn})

        t0 = time.time()
        response = call_openai_api(
            messages, model=model, base_url=base_url,
            temperature=temperature, extra_headers=extra_headers,
            extra_body=extra_body,
        )
        elapsed = time.time() - t0

        a = extract(response)

        # History
        if history_mode == "embed":
            if a["reasoning_text"]:
                content = f"<think>\n{a['reasoning_text']}\n</think>\n\n{a['content_text']}"
            else:
                content = a["content_text"]
            messages.append({"role": "assistant", "content": content})
        elif history_mode == "with_reasoning":
            msg = {"role": "assistant", "content": a["content_text"]}
            if a["reasoning_text"]:
                msg["reasoning_content"] = a["reasoning_text"]
            messages.append(msg)
        elif history_mode == "drop":
            messages.append({"role": "assistant", "content": a["content_text"]})
        else:
            messages.append({"role": "assistant", "content": a["content_text"]})

        icon = "+" if a["has_reasoning"] else "X"
        err = f" ERR:{a.get('error')}" if "error" in a else ""
        print(f"  T{i+1}: [{icon}] reason={a['reasoning_length']:>5} | content={a['content_length']:>5} | {elapsed:.1f}s{err}")

        results.append({
            "turn": i + 1,
            "has_reasoning": a["has_reasoning"],
            "reasoning_length": a["reasoning_length"],
            "content_length": a["content_length"],
        })
        time.sleep(0.5)

    thinking = sum(1 for r in results if r["has_reasoning"])
    total = len(results)
    total_r = sum(r["reasoning_length"] for r in results)
    print(f"  => {thinking}/{total} ({100*thinking/total:.0f}%) total_reasoning={total_r}")

    return {
        "name": name, "model": model, "description": desc,
        "history_mode": history_mode,
        "turns": results,
        "rate": f"{thinking}/{total}",
        "pct": round(100 * thinking / total),
        "total_reasoning": total_r,
    }


def flatten_to_single_turn(turns, system_prompt=None):
    """Hack: 把多轮对话伪造成单轮超长 prompt."""
    combined = "Below is a complex, multi-step engineering task. Work through ALL steps sequentially, showing detailed reasoning for each.\n\n"
    for i, turn in enumerate(turns):
        combined += f"## Step {i+1}\n{turn}\n\n"
    combined += "Work through every step above, one at a time. Show your complete reasoning."

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": combined})
    return messages


def run_all(base_url):
    all_results = []
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    SYS_DEEP = "You are an expert systems programmer. For every response, reason deeply about the problem before providing your solution."

    # === A: 基线对比 ===
    all_results.append(run_exp(
        "A1_baseline", "Baseline: -thinking, 默认history",
        "claude-opus-4-6-thinking", base_url))

    all_results.append(run_exp(
        "A2_high_baseline", "Baseline: -high, 默认history",
        "claude-opus-4-6-high", base_url))

    # === B: Session 破坏 (通过每轮重建 messages 来模拟) ===
    # B1: 假装每轮都是全新对话的第一轮 (但包含之前所有上下文)
    all_results.append(run_exp(
        "B1_fake_first_turn", "每轮伪装成'新对话的第一轮': 把整个历史拼接成user msg",
        "claude-opus-4-6-thinking", base_url,
        history_mode="flatten",  # Will be handled specially
    ))

    # === C: 强制 reasoning 系统提示 ===
    all_results.append(run_exp(
        "C1_force_system", "强制 reasoning 系统提示",
        "claude-opus-4-6-thinking", base_url,
        system_prompt=SYS_DEEP))

    # === D: embed history + thinking model ===
    all_results.append(run_exp(
        "D1_embed_thinking", "embed history + -thinking 变体",
        "claude-opus-4-6-thinking", base_url,
        history_mode="embed"))

    all_results.append(run_exp(
        "D2_embed_high", "embed history + -high 变体",
        "claude-opus-4-6-high", base_url,
        history_mode="embed"))

    # === E: Temperature 实验 ===
    all_results.append(run_exp(
        "E1_temp0", "Temperature=0 (deterministic)",
        "claude-opus-4-6-thinking", base_url,
        temperature=0))

    all_results.append(run_exp(
        "E2_temp1", "Temperature=1.0 (high creativity)",
        "claude-opus-4-6-thinking", base_url,
        temperature=1.0))

    # === F: 单轮超长 prompt (伪造成不需要多轮的场景) ===
    single_msgs = flatten_to_single_turn(TURNS, SYS_DEEP)
    print(f"\n{'='*60}")
    print("[F1_single_turn_flattened] 所有5步拼接成单轮超长prompt")
    print(f"  Total user message length: {len(single_msgs[-1]['content'])} chars")
    print(f"{'='*60}")

    t0 = time.time()
    response = call_openai_api(single_msgs, model="claude-opus-4-6-thinking", base_url=base_url)
    elapsed = time.time() - t0
    a = extract(response)
    icon = "+" if a["has_reasoning"] else "X"
    print(f"  [{icon}] reasoning={a['reasoning_length']} | content={a['content_length']} | {elapsed:.1f}s")

    all_results.append({
        "name": "F1_single_turn_flattened",
        "description": "所有5步拼接成单轮超长prompt",
        "model": "claude-opus-4-6-thinking",
        "turns": [{"turn": 1, "has_reasoning": a["has_reasoning"],
                   "reasoning_length": a["reasoning_length"],
                   "content_length": a["content_length"]}],
        "rate": f"{'1' if a['has_reasoning'] else '0'}/1",
        "pct": 100 if a["has_reasoning"] else 0,
        "total_reasoning": a["reasoning_length"],
    })

    # Save
    outfile = os.path.join(RESULTS_DIR, f"whitebox_v2_{ts}.json")
    with open(outfile, "w") as f:
        json.dump(all_results, f, indent=2, ensure_ascii=False)

    # Summary
    print(f"\n\n{'='*80}")
    print("WHITEBOX EXPERIMENT RESULTS")
    print(f"{'='*80}")
    print(f"{'Name':<30} {'Model':<28} {'Rate':<8} {'TotalR':<8} {'Per-Turn'}")
    print(f"{'-'*30} {'-'*28} {'-'*8} {'-'*8} {'-'*20}")
    for r in all_results:
        turns = " ".join(
            f"{'✓' if t['has_reasoning'] else '✗'}"
            for t in r["turns"]
        )
        print(f"{r['name']:<30} {r['model']:<28} {r['rate']:<8} {r['total_reasoning']:<8} {turns}")

    print(f"\nSaved: {outfile}")
    return all_results


# Special handling for B1 (flatten history)
_original_run_exp = run_exp

def run_exp_with_flatten(name, desc, model, base_url, turns=TURNS,
                         system_prompt=None, history_mode="baseline",
                         temperature=None, extra_headers=None, extra_body=None):
    """Override to handle 'flatten' history mode."""
    if history_mode != "flatten":
        return _original_run_exp(name, desc, model, base_url, turns=turns,
                                 system_prompt=system_prompt, history_mode=history_mode,
                                 temperature=temperature, extra_headers=extra_headers,
                                 extra_body=extra_body)

    # Flatten mode: each turn, combine ALL previous context into a single user message
    results = []
    conversation_history = []

    print(f"\n{'='*60}")
    print(f"[{name}] {desc}")
    print(f"  model={model} history=FLATTEN (每轮重组为单user消息)")
    print(f"{'='*60}")

    for i, turn in enumerate(turns):
        conversation_history.append(("user", turn))

        # Build a single-turn message with all context flattened
        if len(conversation_history) == 1:
            flat_content = turn
        else:
            flat_content = "Here is our conversation so far:\n\n"
            for role, content in conversation_history[:-1]:
                prefix = "USER" if role == "user" else "ASSISTANT"
                flat_content += f"[{prefix}]: {content[:500]}\n\n"
            flat_content += f"Now, please address this next request:\n{turn}"

        messages = [{"role": "user", "content": flat_content}]

        t0 = time.time()
        response = call_openai_api(messages, model=model, base_url=base_url, temperature=temperature)
        elapsed = time.time() - t0

        a = extract(response)
        conversation_history.append(("assistant", a["content_text"][:500]))

        icon = "+" if a["has_reasoning"] else "X"
        print(f"  T{i+1}: [{icon}] reason={a['reasoning_length']:>5} | content={a['content_length']:>5} | {elapsed:.1f}s | msg_len={len(flat_content)}")

        results.append({
            "turn": i + 1,
            "has_reasoning": a["has_reasoning"],
            "reasoning_length": a["reasoning_length"],
            "content_length": a["content_length"],
        })
        time.sleep(0.5)

    thinking = sum(1 for r in results if r["has_reasoning"])
    total = len(results)
    total_r = sum(r["reasoning_length"] for r in results)
    print(f"  => {thinking}/{total} ({100*thinking/total:.0f}%) total_reasoning={total_r}")

    return {
        "name": name, "model": model, "description": desc,
        "history_mode": "flatten",
        "turns": results,
        "rate": f"{thinking}/{total}",
        "pct": round(100 * thinking / total),
        "total_reasoning": total_r,
    }

# Monkey-patch
run_exp = run_exp_with_flatten


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--proxy", action="store_true")
    args = parser.parse_args()

    base_url = HOST_PROXY_URL if args.proxy else API_URL
    run_all(base_url)
