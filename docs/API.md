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

```json
{"object":"list","data":[
  {"id":"kuaidui","object":"model","owned_by":"kuaidui","think":false,"mode":"home"},
  {"id":"kuaidui-think","think":true,"mode":"home"},
  {"id":"kuaidui-agent","think":true,"mode":"agent"}
]}
```

可用 model：`kuaidui` / `kd-fast` / `kuaidui-think` / `kd-think` /
`deepseek-r1` / `kuaidui-agent` / `kd-agent`。

---

## POST /v1/session

新建会话。请求体可为空。

```json
{"sessionId":"145411436205","object":"session"}
```

把 `sessionId` 传给 `/v1/chat/completions` 可复用同一会话；
不传时每次自动新建。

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
| `messages` | 取全部 user 消息按顺序拼成问题（也支持 `prompt` 字符串） |
| `stream` | `true` 返回 SSE chunk；`false` 返回完整 JSON |
| `session_id` | 可选，复用会话 |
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

> 注意：上游快对的 `context` 固定 `[]`，多轮历史不会自动拼接；
> 需要连续对话时请复用 `session_id`，或由调用方自行把历史拼进 `content`。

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
