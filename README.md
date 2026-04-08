# Claude Opus 4.6 思维链蒸馏实验

> 状态: **实验完成** | 详细报告: [`docs/REPORT.md`](docs/REPORT.md)

## 核心结论

| 发现 | 详情 |
|------|------|
| **Reasoning 消失已复现** | 5 轮对话中 reasoning 仅在 20-60% 的轮次出现 |
| **temperature=1.0 是银弹** | 唯一达到 **5/5 (100%)** reasoning rate 的方法 ★★★ |
| **最佳模型** | `-thinking` + temp=1.0 (全覆盖) / `-high` + temp=0 (高质量前3轮) |
| **Session 破坏无效** | 伪装新会话完全不影响 reasoning 决策 (0%) |
| **根因** | Adaptive Thinking 是概率决策，temperature 是唯一有效的旁路参数 |

## 关键发现: 控制链

```
Provider 路由层 → 模型变体决定是否启用 thinking (-thinking/-high)
     ↓
模型 Adaptive 层 → 概率决策 "需要推理吗?"
     ↓
temperature 旁路 → temp=1.0 使概率分布更平坦 → 100% 启用推理
```

## 快速开始

```bash
# 1. 启动拦截代理
cd proxy && node server.js

# 2. 运行多轮测试 (通过代理)
python3 tests/test_multi_turn.py --proxy --model claude-opus-4-6-thinking --turns 5

# 3. 运行 hack 策略对比
python3 tests/test_hacks.py --proxy --hack all

# 4. 查看分析结果
python3 analysis/analyze.py
```

## 项目结构

```
distill-plan/
├── README.md                   # 本文件
├── docs/REPORT.md              # 完整实验报告 (核心文档)
├── proxy/server.js             # 拦截代理 (OpenAI + Anthropic 双格式)
├── tests/
│   ├── test_multi_turn.py      # 多轮 reasoning 测试
│   ├── test_hacks.py           # Hack 策略对比测试
│   ├── test_comparison.py      # 全矩阵对比测试
│   ├── test_whitebox_v2.py     # 白帽逆向实验 (Phase 2)
│   └── test_claude_code.sh     # Claude Code OrbStack 测试
├── docker/                     # Docker/OrbStack 配置
├── data/captures/              # 80+ 捕获的 API 交互日志
└── analysis/analyze.py         # 数据分析脚本
```

## 环境

- **Host**: macOS Darwin 25.2.0
- **Container**: OrbStack Ubuntu VM (Claude Code 2.1.94)
- **拦截代理**: Node.js, localhost:4010
- **API Provider**: OpenAI-compatible, Anthropic 格式兼容 (通过环境变量 `API_URL` / `TARGET_HOST` 配置)
- **可用模型**: claude-opus-4-6, -thinking, -high, -max, -medium
