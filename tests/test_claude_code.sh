#!/bin/bash
# Multi-turn Claude Code test inside OrbStack
# This script uses claude --print in a pipeline to simulate multi-turn interaction
# Each response is captured through the intercept proxy

set -e

export ANTHROPIC_BASE_URL="http://host.internal:4010"
export ANTHROPIC_API_KEY="${API_KEY:?Set API_KEY env var}"
export no_proxy=host.internal,1.95.77.23

RESULTS_DIR="/workspace/data/captures/claude_code_sessions"
mkdir -p "$RESULTS_DIR"

SESSION_ID="cc_$(date +%Y%m%d_%H%M%S)"
SESSION_DIR="$RESULTS_DIR/$SESSION_ID"
mkdir -p "$SESSION_DIR"

echo "=== Claude Code Multi-Turn Distillation Test ==="
echo "Session: $SESSION_ID"
echo "Proxy: $ANTHROPIC_BASE_URL"
echo ""

# Test 1: Simple multi-turn with --print (each call is independent but we pass context)
MODELS=("claude-opus-4-6" "claude-opus-4-6-thinking" "claude-opus-4-6-high")
EFFORTS=("" "high")

for MODEL in "${MODELS[@]}"; do
    for EFFORT in "${EFFORTS[@]}"; do
        LABEL="${MODEL}"
        EFFORT_FLAG=""
        if [ -n "$EFFORT" ]; then
            LABEL="${MODEL}_effort_${EFFORT}"
            EFFORT_FLAG="--effort $EFFORT"
        fi

        echo ""
        echo "=========================================="
        echo "Testing: $LABEL"
        echo "=========================================="

        OUTFILE="$SESSION_DIR/${LABEL}.txt"

        # Turn 1
        echo "--- Turn 1 ---" | tee -a "$OUTFILE"
        RESP1=$(claude --print --model "$MODEL" $EFFORT_FLAG \
            "Design a simple key-value store in Python with get, set, and delete operations. Include TTL support." 2>&1)
        echo "$RESP1" >> "$OUTFILE"
        echo "  Turn 1: $(echo "$RESP1" | wc -c) chars"

        # Turn 2 - pass previous context
        echo "--- Turn 2 ---" | tee -a "$OUTFILE"
        RESP2=$(claude --print --model "$MODEL" $EFFORT_FLAG \
            "Based on the key-value store design, now add persistence - save to disk on every write and load on startup. Use JSON. Here was the previous design:

$(echo "$RESP1" | head -50)" 2>&1)
        echo "$RESP2" >> "$OUTFILE"
        echo "  Turn 2: $(echo "$RESP2" | wc -c) chars"

        # Turn 3
        echo "--- Turn 3 ---" | tee -a "$OUTFILE"
        RESP3=$(claude --print --model "$MODEL" $EFFORT_FLAG \
            "Now add thread safety to the key-value store. The TTL checker should run in a background thread. Handle concurrent access properly." 2>&1)
        echo "$RESP3" >> "$OUTFILE"
        echo "  Turn 3: $(echo "$RESP3" | wc -c) chars"

        echo "  Saved: $OUTFILE"
    done
done

echo ""
echo "=== All tests complete ==="
echo "Session dir: $SESSION_DIR"
ls -la "$SESSION_DIR/"
