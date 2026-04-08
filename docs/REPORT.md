# Claude Opus 4.6 思维链蒸馏实验报告

> 实验日期: 2026-04-08
> 环境: macOS + OrbStack Linux VM + 自建拦截代理
> API Provider: OpenAI-compatible 中转 (1.95.77.23:3000)

## 一、实验目标

验证并定量分析 Opus 4.6 在多轮交互中 reasoning content 消失的问题，并测试各种 workaround 的有效性。

## 二、实验架构

```
OrbStack Ubuntu VM (Claude Code)
        │
        ▼
  Intercept Proxy (host:4010)  ──→ 完整请求/响应 JSON 日志
        │
        ▼
  API Provider (1.95.77.23:3000)
```

- **拦截代理**: Node.js 反向代理，支持 OpenAI + Anthropic 双格式，记录完整 thinking/reasoning 数据
- **测试脚本**: Python 测试套件，系统测试不同 model 变体、不同 history 处理策略

## 三、核心发现

### 3.1 Model 变体对 Reasoning 的影响

| 模型 ID | 3 轮测试 | 5 轮测试 | 总体 Reasoning Rate |
|---------|---------|---------|-------------------|
| `claude-opus-4-6` | 0/3 (0%) | - | **0%** — 从不返回 reasoning |
| `claude-opus-4-6-thinking` | 1/3 (33%) | 3/5 (60%) | **60%** — 不稳定 |
| `claude-opus-4-6-high` | **3/3 (100%)** | 3/5 (60%) | **62%** — 短序列最佳 |
| `claude-opus-4-6-max` | 0/3 (0%) | - | **0%** — 从不返回 reasoning |

**关键发现:**
- `claude-opus-4-6` 和 `claude-opus-4-6-max` **从不返回** reasoning_content
- `claude-opus-4-6-high` 在短序列(3轮)中达到 100% reasoning rate，但在 5 轮时降至 60%
- `claude-opus-4-6-thinking` 是最常用的变体，但 reasoning 不稳定 (33%-60%)

### 3.2 History 处理策略对比

在 `claude-opus-4-6-thinking` 模型上测试 5 轮对话：

| 策略 | Reasoning Rate | 描述 |
|------|---------------|------|
| **Embed reasoning in content** | **3/5 (60%)** ★ 最佳 | 将 reasoning 以 `<think>` 标签嵌入 content 回传 |
| Baseline (默认) | 3/5 (60%) | 将 reasoning_content 字段原样保留在 history 中 |
| Per-turn injection | 2/5 (40%) | 每轮 user message 追加 "think step by step" |
| Drop reasoning | 1/5 (20%) ✗ 最差 | 从 history 中完全删除 reasoning_content |

**关键发现:**
- **丢弃 reasoning_content 是最差的策略** — 模型失去推理上下文后迅速停止推理
- **嵌入式策略 (embed) 在连续性上最优** — Turn 1-3 连续保持 reasoning
- Turn 4-5 的失败主要是因为 **响应太长导致 JSON 截断**，而非模型真正停止推理
- Per-turn 注入反而有反效果，可能是因为 prompt 格式干扰了模型的自适应判断

### 3.3 Reasoning 消失模式分析

基于所有实验数据的模式总结：

```
典型模式 (claude-opus-4-6-thinking, 5轮):
  Turn 1: ✓ (1028 chars)  — 新任务，模型认为需要深度推理
  Turn 2: ✗ (0 chars)     — 实现细节，模型判断为"简单执行"
  Turn 3: ✗ (0 chars)     — 扩展功能，仍被判断为"简单"
  Turn 4: ✓ (1296 chars)  — 调试/竞态条件，复杂度提升
  Turn 5: ✓ (1831 chars)  — 架构变更(async)，需要重新思考
```

**模式**: 模型根据任务复杂度动态决定是否推理。"实现具体代码"类的 follow-up 被判断为低复杂度，跳过推理；而"诊断问题"或"架构变更"类被判断为高复杂度，启用推理。

## 四、Reasoning 消失的三层原因

### 第一层: Adaptive Thinking (模型层)

模型内置了"自适应思考"机制，根据当前轮次的任务复杂度动态分配 thinking tokens。在多轮对话的中间轮次，如果任务被判断为"简单执行"，模型会将 thinking budget 设为 0。

**验证**: 同一模型在不同轮次的 reasoning 表现与任务复杂度强相关。

### 第二层: API Provider 层

不同 model ID 代表 API provider 的不同配置：

- `-thinking` 变体: 启用了 extended thinking，但 budget 由模型自适应决定
- `-high` 变体: 提高了 thinking budget 的下限，所以短序列表现优异
- `-max` 变体: 可能使用了不同的 routing 或配置，反而导致 reasoning 消失
- 默认变体: 完全不返回 reasoning_content

**这意味着** reasoning 可用性很大程度上取决于 API provider 的配置。

### 第三层: History 传递 (框架层)

- 丢弃 reasoning_content → 模型在后续轮次失去推理上下文 → 推理坍塌
- 保留 reasoning_content → 模型有时"认为已经推理过了" → 跳过后续推理
- 嵌入到 content → 推理变成对话的一部分 → 模型更可能延续推理模式

## 五、可行的蒸馏方案

### 推荐方案: 分层采集 + 后处理填充

#### Step 1: 数据采集

```python
# 最佳采集配置
MODEL = "claude-opus-4-6-high"  # 短序列最佳 reasoning rate
# 或
MODEL = "claude-opus-4-6-thinking"  # 长序列更稳定

# History 处理: Embed 策略
def build_history(reasoning_text, content_text):
    if reasoning_text:
        return f"<think>\n{reasoning_text}\n</think>\n\n{content_text}"
    return content_text
```

#### Step 2: 对空 reasoning 轮次的后处理

对采集到的数据中仍然为空的 reasoning 轮次，使用 **模板池填充**:

```python
THINKING_TEMPLATES = [
    "Let me think about this carefully...\n\n{content_summary}\n\nI'll implement this step by step.",
    "I need to consider the requirements here.\n\n{content_summary}\n\nHere's my approach:",
    "Breaking this down:\n\n{content_summary}\n\nLet me work through the implementation.",
    # ... 12+ 变体防止过拟合
]
```

#### Step 3: 训练策略

**TNT (Thinking/Non-Thinking) 两阶段课程:**

1. **Phase 1**: 纯 reasoning 数据 SFT — 教会模型推理格式
2. **Phase 2**: 混合 reasoning + 无 reasoning 数据 — 教会模型选择性激活 CoT

#### Step 4: 长轨迹处理

对于超过 5 轮的长轨迹:
- 将长轨迹切分为 3-5 轮的重叠片段
- 每个片段保留前一片段的最后一轮作为上下文
- 单独训练片段，而非整个长轨迹

### 不推荐的做法

| 做法 | 问题 |
|------|------|
| 使用 `claude-opus-4-6` (无 thinking 后缀) | 从不返回 reasoning |
| 丢弃 reasoning_content | 导致推理坍塌 (1/5 = 20%) |
| 每轮注入 "think step by step" | 反效果 (2/5 = 40%) |
| 直接蒸馏 10+ 轮长轨迹 | 后半段 reasoning 几乎全为空 |

## 六、实验数据清单

```
data/captures/
├── 2026-04-08T03-*.json          # 单轮快速测试 (3个)
├── 2026-04-08T04-*.json          # 多轮测试 (60+个 API 调用)
├── 2026-04-08T05-*.json          # Claude Code 会话 (3个)
├── test_coding_*.json            # 多轮测试报告 (3个)
├── hacks_report_*.json           # Hack 策略测试报告 (4个)
└── claude_code_sessions/         # Claude Code OrbStack 会话
```

## 七、工具链

1. **拦截代理** (`proxy/server.js`) — 支持 OpenAI + Anthropic 双格式的反向代理
2. **多轮测试** (`tests/test_multi_turn.py`) — 可配置的多轮对话测试框架
3. **Hack 测试** (`tests/test_hacks.py`) — 各种 reasoning 保持策略的对比测试
4. **分析脚本** (`analysis/analyze.py`) — 跨所有捕获数据的统计分析

## 八、结论

1. **Reasoning 消失是真实存在的问题**, 在我们的测试中复现率 100%
2. **最佳模型变体**: `claude-opus-4-6-high` (短序列) / `claude-opus-4-6-thinking` (长序列)
3. **最佳 history 策略**: Embed reasoning into content (将 reasoning 嵌入 content 以 `<think>` 标签)
4. **最佳总体 reasoning rate**: 60% (5轮), 100% (3轮, high 变体)
5. **长轨迹蒸馏**: 公开社区尚无成熟方案, 建议切分为短片段处理
6. **根本原因**: Adaptive Thinking 是设计特性而非 bug, 需要在数据层面进行后处理补偿

---

## 九、白帽逆向分析 (Phase 2)

### 9.1 Adaptive Thinking 的控制层分析

通过拦截代理逆向了 Claude Code 客户端的完整请求结构：

```json
// Claude Code 发送的关键控制参数
{
  "thinking": {"type": "adaptive"},           // ← 客户端指定 adaptive 模式
  "metadata": {
    "user_id": {
      "device_id": "sha256...",               // 设备指纹
      "session_id": "uuid",                   // 会话 ID
      "account_uuid": ""
    }
  }
}
// Headers:
//   x-claude-code-session-id: uuid           // 额外的 session 追踪
//   anthropic-beta: claude-code-20250219,    // beta feature flags
//     interleaved-thinking-2025-05-14,
//     context-management-2025-06-27,
//     effort-2025-11-24
```

**发现 1: `thinking.type` 是客户端控制的**

Claude Code 客户端主动发送 `"type": "adaptive"`，告诉后端使用自适应模式。这意味着 Adaptive Thinking 不完全是模型自主行为 — **客户端有权指定思考策略**。理论上可以改为 `"type": "enabled"` + 固定 `budget_tokens`。

**发现 2: 但 provider 层剥离了 thinking blocks**

这个中转 provider 在 Anthropic 格式下**完全不返回 thinking blocks**，即使传了 `thinking.type=enabled`。Provider 将 thinking 以 `reasoning_content` 字段通过 OpenAI 格式返回，且仅限 `-thinking`/`-high` 模型变体。

**结论: Adaptive 行为分三层:**
```
客户端层: thinking.type=adaptive  → 可修改，但受限于 provider
Provider层: 模型路由 + thinking剥离 → 通过模型变体名控制  
模型层:   自主决定 reasoning 深度 → temperature 是唯一真正有效的旁路
```

### 9.2 白帽实验结果

| 实验 | 策略 | Rate | 逐轮详情 |
|------|------|------|---------|
| A1 baseline | -thinking, 默认 | 1/5 (20%) | ✓ ✗ ✗ ✗ ✗ |
| A2 baseline | -high, 默认 | 3/5 (60%) | ✓ ✓ ✗ ✓ ✗ |
| **B1 session破坏** | 每轮拼成新单轮 | **0/5 (0%)** | ✗ ✗ ✗ ✗ ✗ |
| C1 强制系统提示 | 深度推理指令 | 1/5 (20%) | ✗ ✗ ✗ ✓ ✗ |
| D1 embed | embed + thinking | 0/5 (0%) | ✗ ✗ ✗ ✗ ✗ |
| D2 embed | embed + high | 2/5 (40%) | ✓ ✓ ✗ ✗ ✗ |
| **E1 temp=0** | **确定性采样** | **3/5 (60%)** | ✓ ✓ ✓ ✗ ✗ |
| **E2 temp=1.0** | **高随机性** | **5/5 (100%)** ★ | ✓ ✓ ✓ ✓ ✓ |
| F1 单轮拼接 | 5步拼成1轮 | 0/1 (0%) | ✗ |

### 9.3 关键发现

#### 发现 1: Temperature=1.0 是唯一实现 100% reasoning rate 的方法 ★★★

```
E2_temp1  claude-opus-4-6-thinking  5/5 (100%)  ✓(1394) ✓(861) ✓(214) ✓(3620) ✓(2333)
```

**temperature=1.0 使得模型在所有 5 轮中都保持了 reasoning！**

机制分析:
- Adaptive thinking 的"是否启用推理"本质上是一个概率决策
- temperature=0 时，模型倾向于确定性输出，后续轮次的"不推理"判断更加坚决
- temperature=1.0 时，概率分布更平坦，模型更容易"选择"启用推理
- 但 temperature=1.0 的 reasoning 质量可能更低（注意 T3 只有 214 chars）

**这是一个重要的蒸馏 hack: 用 temp=1.0 采集以获得更高 reasoning coverage，然后在后处理阶段过滤低质量 reasoning。**

#### 发现 2: Session 破坏无效

```
B1_fake_first_turn  0/5 (0%)  ✗ ✗ ✗ ✗ ✗
```

把多轮历史拼接成单条 user message（伪装为"新对话的第一轮"）**完全不起作用**。
原因: 模型的 reasoning 决策**不是基于 session_id**，而是基于**请求内容本身**。伪装后的消息结构被模型识别为非正常格式，反而更不愿意推理。

同样，单轮拼接 (F1) 也是 0% — 说明 reasoning 决策确实取决于消息结构，而非是否是"第一轮"。

#### 发现 3: temp=0 提供连续性最好的前 3 轮

```
E1_temp0  3/5 (60%)  ✓(1426) ✓(1827) ✓(1826) ✗(0) ✗(0)
```

temperature=0 时，前 3 轮的 reasoning 长度和质量**非常一致** (1426, 1827, 1826)。
这对于蒸馏非常有价值 — 意味着如果将长轨迹切分为 3 轮片段，temp=0 可以提供高质量的确定性 reasoning。

#### 发现 4: Embed 策略被 502 错误干扰，但趋势仍有效

D1(embed+thinking) 遭遇大量 502 错误导致数据不可靠。D2(embed+high) 在可用轮次中表现良好（T1-T2 连续 reasoning）。

### 9.4 修订的蒸馏最佳实践

基于白帽实验的新发现，更新推荐方案：

```python
# === 最佳蒸馏采集配置 ===

# 方案 A: 高 coverage (最大化 reasoning 轮次数)
MODEL = "claude-opus-4-6-thinking"
TEMPERATURE = 1.0      # ← 关键! 100% reasoning rate
HISTORY_MODE = "embed"  # 将 reasoning 嵌入 content

# 方案 B: 高 quality (最大化 reasoning 质量和一致性)
MODEL = "claude-opus-4-6-high"  
TEMPERATURE = 0        # 确定性输出
MAX_TURNS = 3          # 限制 3 轮以保持 100% reasoning
HISTORY_MODE = "embed"

# 方案 C: 综合 (推荐用于生产)
# 对每个 prompt:
#   1. 先用 temp=0 + -high 采集 3 轮 (高质量 baseline)
#   2. 再用 temp=1.0 + -thinking 采集 5 轮 (高 coverage)
#   3. 取两次采集中有 reasoning 的轮次的交集
#   4. 对仍为空的轮次使用模板填充
```

### 9.5 控制链总结

```
                    是否产生 reasoning?
                          │
                    ┌─────┴─────┐
                    │ Provider  │  ← 模型变体决定是否启用 thinking
                    │ 路由层    │     (无后缀: 不返回; -thinking: 返回; -high: 高概率返回)
                    └─────┬─────┘
                          │ thinking 已启用
                    ┌─────┴─────┐
                    │ 模型自主  │  ← Adaptive Thinking 概率决策
                    │ 判断层    │     "这个请求需要推理吗?"
                    └─────┬─────┘
                          │
              ┌───────────┼───────────┐
              │           │           │
         task复杂度   temperature   上下文结构
         (内容决定)   (采样旁路)    (history格式)
              │           │           │
         高复杂度      temp=1.0    embed模式
         → 更可能     → 概率更平坦  → 延续推理
           推理        → 100% rate    模式
```

