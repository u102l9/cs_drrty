# KdProxy HTTP API

默认 `http://127.0.0.1:8787`，监听 `0.0.0.0` 时局域网可用。
除 `/health` 与首页外，所有接口都需要 API Key。

## 鉴权

三选一：

```
Authorization: Bearer <api_key>
X-API-Key: <api_key>
?key=<api_key>
```

未通过返回 `401 {"error":{"message":"invalid api_key"}}`。
`/health` 会返回 `api_key_required`，方便局域网设备探测。

---

## GET /health

```json
{
  "ok": true,
  "service": "kuaidui-proxy",
  "logged_in": true,
  "api_key_required": true,
  "upstream": "https://www.kuaiduizuoye.com",
  "time": 1796396000
}
```

---

## GET /v1/models

**只有 3 个 ID**，全部来自 2026-12-05 三份抓包实证。快对没有多个独立
模型接口，只有「接口 + 开关 + Agent 角色」三种模式：

```json
{"object":"list","data":[
  {"id":"kuaidui","think":false,"mode":"home",
   "endpoint":"/kdchat/api/ask","think_enabled":0,
   "display_name":"快对 AI"},
  {"id":"kuaidui-think","think":true,"mode":"home",
   "endpoint":"/kdchat/api/ask","think_enabled":1,
   "display_name":"快对 AI · 深度思考"},
  {"id":"deepseek-v4-pro","think":false,"mode":"agent",
   "endpoint":"/kdchat/agent/ask","think_enabled":0,"agent_id":"100055",
   "display_name":"DeepSeek-V4-pro（免费稳定）"}
]}
```

| ID | 真实来源 |
|---|---|
| `kuaidui` | `/kdchat/api/ask`，`thinkEnabled=0` |
| `kuaidui-think` | **同一个** `/kdchat/api/ask`，只是 `thinkEnabled=1` |
| `deepseek-v4-pro` | `/kdchat/agent/ask` + `agentId=100055`；名字取自 `/kdchat/agent/init` 返回的 `agentName`，是 **Agent 角色**不是独立模型 |

抓包里 `toolType` 恒为 `normal`，`agentId` 只有 `''` 和 `100055`，
`thinkEnabled` 只有 0/1；agent 模式下 `thinkEnabled` 恒为 0
（尽管它的自我介绍写「具备深度思考能力」）。

旧版本曾列出 `kd-fast` / `kd-think` / `deepseek-r1` / `kuaidui-agent` /
`kd-agent` 共 7 个 ID，其中后 5 个是凭空硬加的，**已从列表删除**。
为不破坏老调用，它们仍作为内部兼容别名映射到上面的真实模式，
但不会出现在 `/v1/models` 里。

---

## POST /v1/session

新建会话。请求体可为空；`?agent=1` 创建 Agent 会话
（抓包里 agent 的 `/kdchat/api/create` 带 `scene=100055`，home 为 `""`，
两种会话的 sessionId 不能混用）。

```json
{"sessionId":"145411436205","object":"session","mode":"home"}
```

把 `sessionId` 作为 `session_id` 传给 `/v1/chat/completions` 可复用同一会话；
不传时服务端会按「首条 user 消息 + model + mode」缓存 sessionId，
让同一对话连续多轮自动复用（与 App 行为一致，TTL 30 分钟）。

---

## POST /v1/chat/completions（OpenAI 兼容）

```json
{
  "model": "kuaidui-think",
  "messages": [{"role":"user","content":"求解 x²-5x+6=0"}],
  "stream": true,
  "session_id": "145411436205",
  "think": true,
  "search": false
}
```

| 字段 | 说明 |
|---|---|
| `model` | 见上；决定 `thinkEnabled` 与 `from/agentId` |
| `messages` | **最后一条** user 消息作为 `content`；之前的 user 提问按真实协议放进 `context`（倒序）。也支持 `prompt` 字符串 |
| `stream` | `true` 返回 SSE chunk；`false` 返回完整 JSON |
| `session_id` | 可选，显式复用会话；不传则自动按对话缓存复用 |
| `think` / `search` | 可选，覆盖 model 默认 |

### 非流式响应

```json
{
  "id":"chatcmpl-...","object":"chat.completion","created":1796396000,
  "model":"kuaidui-think","session_id":"145411436205",
  "choices":[{"index":0,"finish_reason":"stop","message":{
      "role":"assistant","content":"解得 x=2 或 x=3",
      "reasoning_content":"先设…"
  }}],
  "usage":{"prompt_tokens":18,"completion_tokens":2,"total_tokens":20}
}
```

`reasoning_content` 是扩展字段，仅在深度思考模式下出现。

### 流式响应

标准 SSE chunk：

```
data: {"id":"chatcmpl-...","object":"chat.completion.chunk",
       "choices":[{"index":0,"delta":{"role":"assistant","content":""}}]}

data: {"...","choices":[{"delta":{"reasoning_content":"先设"}}]}
data: {"...","choices":[{"delta":{"content":"解得 "}}]}
...
data: {"...","choices":[{"index":0,"delta":{},"finish_reason":"stop"}]}
data: [DONE]
```

传输用 HTTP/1.1 chunked，结束有终止帧，curl / OpenAI SDK 都能正确读到 EOF。

### 多轮上下文（2026-12-05 修正）

早期版本误以为「上游 `context` 固定 `[]`、历史要自己拼进 `content`」，
这会导致快对 App 里出现逐轮膨胀的重复消息：

```
第1轮  你好
第2轮  你好 / 你是谁？
第3轮  你好 / 你是谁？ / 你能干什么？
```

三份抓包（00:31 / 00:37 / 00:45）确认真实协议是：

```
content = "你是谁？"                    ← 只发当前这一句
context = [{"toolType":"normal","role":"user","content":"你好",
            "time":1796402615,"intent":[],"isCard":"0"}]
sessionId = 145413918359             ← 同一会话复用
```

- `context` 是**之前所有 user 提问**的数组，**倒序**（最新在前），
  只有 `role=user`；assistant 回复由上游按 `sessionId` 自己保存
- `time` 是各条消息发出时的秒级时间戳，紧凑 JSON 序列化（无空格），
  会参与 `sign`
- 本项目已按此实现：`content` 单条 + `context` 倒序 + `sessionId` 复用
- 内置做题台 `/api/ask` 每轮只发当前句，服务端按 sid 补出历史

`tests/fixtures_multiturn.json` 是 6 轮真实抓包样本，回归测试验证
`build_context` 与抓包逐字节一致、且 6 轮 sign（含非空 context）全部复现。

---

## POST /v1/login

用账号密码重新登录，自动刷新 KDUSS 并写入 `runtime.json`。

```json
{"phone":"19273285613","password":"liang123456"}
```

不传字段时使用 `config.json` 里的 `account`。
把 `account.auto_login` 设为 `true` 可在服务启动/App 打开时自动登录。

```json
{"ok":true,"logged_in":true,"kduss_preview":"WumwZQ2NZz2RdRrw..."}
```

---

## POST /v1/runtime

热更新运行时态，不重启服务。允许字段：

```
kduss, dp_ticket, user_agent, referer, token,
kakorrhaphiophobia, api_key, api_key_enabled,
rc4_key, rc4_keystream_hex, sign, device, account
```

```json
{"api_key":"new-secret","kduss":"<新票据>"}
```

返回 `{"ok":true,"kduss_set":true,"api_key_set":true}`。
注意：改 `api_key` 后本次请求用的旧 key 立刻失效。

---

## GET /api/ask（原始 SSE 透传）

给内置做题台用，原样转发快对的 `response` / `msg` / `close` 事件。

```
GET /api/ask?key=<key>&sessionId=<sid>&q=<urlencoded>&think=1&agent=0
```

`msg` 的 `data` 结构与上游一致：

```json
{"source":"kw","data":{"contentType":26,
  "content":"{\"text\":\"\",\"reasoningContent\":\"用户\"}","seq":1}}
```

---

## 错误码

| 状态 | 含义 |
|---|---|
| 400 | 请求体为空 / 缺 messages |
| 401 | API Key 不对 |
| 404 | 路径不存在 |
| 500 | 服务端异常 |
| 502 | 上游错误（登录态过期、风控、网络） |

上游错误会以 JSON `error.upstream_error` 或 SSE `event: error` 返回。

---

## 直接用 OpenAI SDK（示例）

```python
from openai import OpenAI
client = OpenAI(
    base_url="http://192.168.1.8:8787/v1",
    api_key="kd-fe654abbe675b9a0be240bb6",
)
r = client.chat.completions.create(
    model="kuaidui-think",
    messages=[{"role": "user", "content": "求解 x²-5x+6=0"}],
)
print(r.choices[0].message.content)
```

仅用于协议学习，请遵守快对作业 / 作业帮用户协议。
