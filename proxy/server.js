const http = require("http");
const https = require("https");
const fs = require("fs");
const path = require("path");

const LISTEN_PORT = 4010;
const TARGET_HOST = process.env.TARGET_HOST || "127.0.0.1";
const TARGET_PORT = parseInt(process.env.TARGET_PORT || "3000");
const TARGET_BASE = "/v1";
const CAPTURES_DIR = path.join(__dirname, "..", "data", "captures");

// Ensure captures dir exists
fs.mkdirSync(CAPTURES_DIR, { recursive: true });

let requestCounter = 0;

function timestamp() {
  return new Date().toISOString().replace(/[:.]/g, "-");
}

function logCapture(id, data) {
  const filename = path.join(CAPTURES_DIR, `${id}.json`);
  fs.writeFileSync(filename, JSON.stringify(data, null, 2));
  console.log(`  [SAVED] ${filename}`);
}

function analyzeThinking(responseBody) {
  const analysis = {
    has_thinking: false,
    thinking_length: 0,
    thinking_preview: "",
    has_content: false,
    content_length: 0,
    model: "",
    usage: null,
  };

  try {
    const parsed = JSON.parse(responseBody);
    analysis.model = parsed.model || "";
    analysis.usage = parsed.usage || null;

    // OpenAI-compatible format
    if (parsed.choices && parsed.choices[0]) {
      const msg = parsed.choices[0].message;
      if (msg) {
        // Check for reasoning_content (common in OpenAI-compatible thinking APIs)
        if (msg.reasoning_content !== undefined && msg.reasoning_content !== null) {
          analysis.has_thinking = true;
          analysis.thinking_length = (msg.reasoning_content || "").length;
          analysis.thinking_preview = (msg.reasoning_content || "").slice(0, 200);
        }
        // Check for thinking field
        if (msg.thinking !== undefined && msg.thinking !== null) {
          analysis.has_thinking = true;
          analysis.thinking_length = (msg.thinking || "").length;
          analysis.thinking_preview = (msg.thinking || "").slice(0, 200);
        }
        // Check content for <think> tags
        const content = msg.content || "";
        analysis.has_content = content.length > 0;
        analysis.content_length = content.length;
        const thinkMatch = content.match(/<think>([\s\S]*?)<\/think>/);
        if (thinkMatch) {
          analysis.has_thinking = true;
          analysis.thinking_length = thinkMatch[1].length;
          analysis.thinking_preview = thinkMatch[1].slice(0, 200);
        }
      }
    }

    // Anthropic format
    if (parsed.content && Array.isArray(parsed.content)) {
      for (const block of parsed.content) {
        if (block.type === "thinking") {
          analysis.has_thinking = true;
          analysis.thinking_length = (block.thinking || "").length;
          analysis.thinking_preview = (block.thinking || "").slice(0, 200);
        }
        if (block.type === "text") {
          analysis.has_content = true;
          analysis.content_length += (block.text || "").length;
        }
      }
    }
  } catch {
    // Not JSON or streaming response
  }

  return analysis;
}

function handleStreamingResponse(id, reqSummary, proxyRes, clientRes) {
  let fullBody = "";
  let chunks = [];

  proxyRes.on("data", (chunk) => {
    fullBody += chunk.toString();
    chunks.push(chunk.toString());
    clientRes.write(chunk);
  });

  proxyRes.on("end", () => {
    clientRes.end();

    // Parse SSE stream for thinking analysis
    const analysis = {
      has_thinking: false,
      thinking_chunks: [],
      content_chunks: [],
      total_thinking_length: 0,
      total_content_length: 0,
      model: "",
    };

    const lines = fullBody.split("\n");
    for (const line of lines) {
      if (!line.startsWith("data: ") || line === "data: [DONE]") continue;
      try {
        const data = JSON.parse(line.slice(6));
        analysis.model = data.model || analysis.model;

        // OpenAI format
        if (data.choices && data.choices[0]) {
          const delta = data.choices[0].delta || {};
          if (delta.reasoning_content) {
            analysis.has_thinking = true;
            analysis.thinking_chunks.push(delta.reasoning_content);
            analysis.total_thinking_length += delta.reasoning_content.length;
          }
          if (delta.content) {
            analysis.content_chunks.push(delta.content);
            analysis.total_content_length += delta.content.length;
          }
        }

        // Anthropic streaming format
        if (data.type === "content_block_delta") {
          const delta = data.delta || {};
          if (delta.type === "thinking_delta" && delta.thinking) {
            analysis.has_thinking = true;
            analysis.thinking_chunks.push(delta.thinking);
            analysis.total_thinking_length += delta.thinking.length;
          }
          if (delta.type === "text_delta" && delta.text) {
            analysis.content_chunks.push(delta.text);
            analysis.total_content_length += delta.text.length;
          }
        }
        if (data.type === "message_start" && data.message) {
          analysis.model = data.message.model || analysis.model;
        }
      } catch {}
    }

    const capture = {
      id,
      timestamp: new Date().toISOString(),
      request: reqSummary,
      response: {
        status: proxyRes.statusCode,
        headers: proxyRes.headers,
        streaming: true,
        analysis,
        thinking_text: analysis.thinking_chunks.join(""),
        content_text: analysis.content_chunks.join(""),
        raw_length: fullBody.length,
      },
    };

    logCapture(id, capture);

    const thinkIcon = analysis.has_thinking ? "YES" : "NO";
    const thinkLen = analysis.total_thinking_length;
    const contentLen = analysis.total_content_length;
    console.log(
      `  [STREAM] thinking=${thinkIcon}(${thinkLen} chars) content=${contentLen} chars model=${analysis.model}`
    );
  });
}

const server = http.createServer((clientReq, clientRes) => {
  requestCounter++;
  const reqId = `${timestamp()}_${String(requestCounter).padStart(4, "0")}`;
  const method = clientReq.method;
  const url = clientReq.url;

  console.log(`\n[${reqId}] ${method} ${url}`);

  let reqBody = "";
  clientReq.on("data", (chunk) => {
    reqBody += chunk.toString();
  });

  clientReq.on("end", () => {
    // Parse request for logging
    let reqParsed = null;
    let reqSummary = {
      method,
      url,
      headers: { ...clientReq.headers },
      body_length: reqBody.length,
    };

    try {
      reqParsed = JSON.parse(reqBody);
      reqSummary.model = reqParsed.model;
      reqSummary.stream = reqParsed.stream;
      reqSummary.message_count = reqParsed.messages ? reqParsed.messages.length : 0;
      reqSummary.temperature = reqParsed.temperature;
      reqSummary.max_tokens = reqParsed.max_tokens;

      // Summarize messages (don't log full content for privacy, but log thinking presence)
      if (reqParsed.messages) {
        reqSummary.messages = reqParsed.messages.map((m, i) => ({
          index: i,
          role: m.role,
          content_length: typeof m.content === "string" ? m.content.length : JSON.stringify(m.content).length,
          content_preview: typeof m.content === "string" ? m.content.slice(0, 100) : "[structured]",
          has_reasoning: m.reasoning_content !== undefined,
          reasoning_length: m.reasoning_content ? m.reasoning_content.length : 0,
        }));
      }

      // Full request body for later analysis
      reqSummary.full_body = reqParsed;
    } catch {
      reqSummary.raw_body = reqBody.slice(0, 1000);
    }

    console.log(
      `  model=${reqSummary.model || "?"} messages=${reqSummary.message_count || "?"} stream=${reqSummary.stream}`
    );

    // Forward to target - detect if the URL already starts with /v1
    const targetPath = url.startsWith("/v1") ? url : TARGET_BASE + url;
    const options = {
      hostname: TARGET_HOST,
      port: TARGET_PORT,
      path: targetPath,
      method: method,
      headers: {
        ...clientReq.headers,
        host: `${TARGET_HOST}:${TARGET_PORT}`,
      },
    };

    const proxyReq = http.request(options, (proxyRes) => {
      console.log(`  [RESP] status=${proxyRes.statusCode}`);

      // Check if streaming
      const isStreaming =
        proxyRes.headers["content-type"]?.includes("text/event-stream") ||
        reqParsed?.stream === true;

      if (isStreaming) {
        clientRes.writeHead(proxyRes.statusCode, proxyRes.headers);
        handleStreamingResponse(reqId, reqSummary, proxyRes, clientRes);
      } else {
        // Non-streaming: collect full response
        let resBody = "";
        proxyRes.on("data", (chunk) => {
          resBody += chunk.toString();
        });

        proxyRes.on("end", () => {
          clientRes.writeHead(proxyRes.statusCode, proxyRes.headers);
          clientRes.end(resBody);

          const analysis = analyzeThinking(resBody);
          const capture = {
            id: reqId,
            timestamp: new Date().toISOString(),
            request: reqSummary,
            response: {
              status: proxyRes.statusCode,
              headers: proxyRes.headers,
              streaming: false,
              analysis,
              body: (() => {
                try {
                  return JSON.parse(resBody);
                } catch {
                  return resBody.slice(0, 2000);
                }
              })(),
            },
          };

          logCapture(reqId, capture);

          const thinkIcon = analysis.has_thinking ? "YES" : "NO";
          console.log(
            `  [DONE] thinking=${thinkIcon}(${analysis.thinking_length} chars) content=${analysis.content_length} chars model=${analysis.model}`
          );
        });
      }
    });

    proxyReq.on("error", (err) => {
      console.error(`  [ERROR] ${err.message}`);
      clientRes.writeHead(502);
      clientRes.end(JSON.stringify({ error: err.message }));
    });

    if (reqBody) {
      proxyReq.write(reqBody);
    }
    proxyReq.end();
  });
});

server.listen(LISTEN_PORT, "0.0.0.0", () => {
  console.log(`\n========================================`);
  console.log(`  Distillation Intercept Proxy`);
  console.log(`  Listening on: http://0.0.0.0:${LISTEN_PORT}`);
  console.log(`  Forwarding to: http://${TARGET_HOST}:${TARGET_PORT}${TARGET_BASE}`);
  console.log(`  Captures dir: ${CAPTURES_DIR}`);
  console.log(`========================================\n`);
});
