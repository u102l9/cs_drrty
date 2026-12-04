# 快对 AI 接口逆向结论（含第二次登录抓包修正）

只覆盖 AI 对话与登录链路。所有结论均有真实抓包样本验证。

---

## 一、sign 算法（已闭环）

Java 层 `com.zuoyebang.baseutil.a.e()` 拼串 + Base64，
native `libbaseutil.so` 的 `nativeGetSign @ 0x33dc` 做最终哈希：

```
参数 = 业务参数 + 公共参数 + _t_ + kakorrhaphiophobia   （排除 sign 自身）
raw  = "".join(sorted("k=v" 整串))             # Java Collections.sort 自然序
b64  = Base64_NO_WRAP(raw.encode("utf-8"))
sign = md5( "8&%d*[" + M + "]@" + b64 )        # 小写 32 位 hex
M    = md5(g)                                  # g = 设备持久化 10 个 ASCII
```

- `g = ZNCGmFaRcg`（hex `5a4e43476d4661526367`），
  `M = b40e9c9bb93ed859393b6096ab2edf19`。
- `g` 由 `nativeSetToken` 从持久化的 `KEY_ANTISPAM_SIGN_A/B` 解密得到，
  存在 `libbaseutil.so` 的 `.bss + 0xa238`；同一安装内稳定，重启只换 malloc 地址。
- `tools/get_g.sh` 用纯 sh + 内嵌 380 字节 arm64 ELF 调 `process_vm_readv` 读取，
  不需要 Frida / python / 编译器（root 即可）。

### 验证

用两份 HAR 的全部 form 请求做复算：

| 来源 | 命中 |
|---|---|
| 21:53 抓包 | 56/57 |
| 22:52 重新登录后抓包 | 25/25 |
| **合计** | **81/82** |

唯一例外 `/abengine/api/client`（AB 实验配置接口，参数集不同），与 AI 链路无关。
`tests/fixtures.json` 已内嵌全部样本，`python tests/test_e2e.py` 可离线复现。

> **重新登录后 M 不变** —— sign 算法不需要重取 g。

---

## 二、纠正一个旧结论：kakorrhaphiophobia

之前根据 21:51（13177041）与 21:59（13678750）差值 ≈ 8 分 22 秒，
推断它是 `SystemClock.elapsedRealtime()` 实时值。

**第二次抓包推翻了这点**：22:51 一整轮会话里所有请求的
`kakorrhaphiophobia` 都固定为 `16765599`，并不随请求时间递增。

正确理解：它在 **App 进程启动时取一次并缓存**，整个进程生命周期内不变
（重开 App 才会换）。服务端只把它当普通参数纳入签名，不校验是否等于真实开机时长
—— 25/25 复算命中就是证据。

→ 反代里**直接写死抓包里的值**最稳，不需要按时间推算。

---

## 三、登录链路（本次新增，已完整还原）

### 3.1 请求构造

`POST /session/submit/loginv2`，业务参数：

```
phone, password, idfa, yongsterStatus=0, canDegradeAntispam=1 + 公共参数 + sign
```

**phone**：纯数字走 `Lul/b.c()` 的「仅自定义 Base64」分支，不加密：

```
phone_enc = CustomB64("19273285613") = "MwcguWMgGzhjMwM="
```

**password**：`Lul/b.e()` → `RC4(key=cuid完整值, 明文)` → 自定义 Base64：

```
password_enc = CustomB64(RC4("80467AD9D3BD8ADC9E489E6361CFC1C4|0",
                             "liang123456")) = "mIn-9SwYz4KWoq0="
```

**自定义 Base64 字母表**（`classes6.dex / Lyr/b$b`）：

```
BvDzrt4PE3ykMuGFa92whK1-l5CS0bR8nmH_ciZIedLsUTOfqVgWAXjNJ76QopxY
```

urlsafe 字符集、`=` padding、NO_WRAP。注意它不是标准 Base64，
用标准表解会得到乱码。

**sign**：与 AI 接口完全同一套，实测
`3be5003c8168130dd575c0e6d5e613a7` 逐字节命中。

### 3.2 响应解密

```
{"errNo":0,"errstr":"success","data":{"data":"<Base64 密文>"}}
```

调用栈：

```
android.util.Base64.decode
 → ul.d.b(SourceFile:43) → ul.d.j(SourceFile:63)
 → com.baidu.homework.base.NetConfig.decrypt
 → ResponseHelper.processSuccessResponse
```

`ul/d.j()` 是 `Base64.decode(s, 2) → RC4.decrypt → String`（可选 gunzip）。
RC4 key 来自 `ul/d.u()`：

```
key = com.zuoyebang.baseutil.a.b(String(BaseApplication.l()))
    → NativeHelper.nativeGetKey(String)            # libbaseutil.so @ 0x3528
```

`BaseApplication.l()` 返回 APK `versionCode`（1750，fallback 1745）。
反汇编 `0x3528` 可见它由 `g`、输入串、几个常量做 3 次 MD5-hex 再做确定性字节置换，
**不含 rand()**（`0x7dd0` 是 `__strlen_chk` 不是 rand），
因此 key 由持久化设备参数派生，跨登录稳定。

明文固定 76 字节：

```
{"kduss":"<64 字符 KDUSS>"}
```

于是可以从本次抓包直接推出 **76 字节 RC4 keystream**：

```
ks = ct XOR {"kduss":"WumwZQ2NZz2RdRrwXsLrojLVvTe7CGB-N9BoBqNn_0HW2_8qFwf5rUEznQtyVguW"}
```

配置里存为 `rc4_keystream_hex`。因为 key 稳定、明文长度固定，
**任意一次新登录的响应都能用这段 keystream 直接 XOR 解出新的 KDUSS**，
不需要逆出 `nativeGetKey` 本身。

更保险的做法：用 HookNext hook `nativeGetKey` 把返回值填进 `rc4_key`，
程序会优先用真 key 做 RC4（`kdcore.decrypt_login_blob` 已支持两条路）。

### 3.3 验证

- `phone` / `password` / `sign` 三项与抓包逐字节一致 ✓
- keystream 解出真实 KDUSS ✓
- 用假 KDUSS 重新加密再解密，能正确抠出 ✓
- `/v1/login` 端到端 mock 通过 ✓

---

## 四、登录态与公共参数（第二次抓包）

重新登录后**没变**的（设备级）：
`cuid`、`did`、`adid`、`token = 1_XPXQH3c5HRPtFHkSwi3sCCURmT25QfxM`。

**变了**的：

- `KDUSS`：`WuiwYQmPZj-...` → `WumwZQ2NZz2RdRrwXsLrojLVvTe7CGB-N9BoBqNn_0HW2_8qFwf5rUEznQtyVguW`
- `identityIdV2`：`2` → `0`（注意：和登录态绑定，改错会被风控）
- `kakorrhaphiophobia`：`13177041` → `16765599`（进程缓存值）
- `dp-ticket`：一轮会话里出现 7 个不同值，疑似每次请求动态生成

`dp-ticket` 目前按抓包快照填入；服务端疑似不严格校验。
若某天开始校验，重新抓包后 `POST /v1/runtime` 热更新即可。

---

## 五、AI 对话接口时序

```
session/submit/loginv2   (可选，刷新 KDUSS)
 → kdchat/api/create      → sessionId
 → kdchat/api/ask         → SSE 流式
     (首页普通问答：from=home, agentId="")
     (深度思考：thinkEnabled=1)
     (Agent：kdchat/agent/ask, from=agent, agentId=100055)
 → kdchat/api/suggest     (追问建议)
```

**响应是 SSE，不是 JSON**：

```
event: response
id: 1
{...questionId, answerId, execStrategyId, isLogin, aiGenTag...}

event: msg
id: 2
{"source":"kw","data":{"contentType":26,
 "content":"{\"text\":\"\",\"reasoningContent\":\"用户\"}","seq":1}}

event: msg ...
event: close
data: 
```

- `contentType=26` 表示文本；`content` 是 **JSON 字符串**，需二次解析。
- 深度思考时先推 `reasoningContent` 分片（`text` 为空），再推正文 `text`。
- 首个 `response` 事件带元数据；`close` 结束。
- SSE 以空行分隔事件，逐行重组时**不能给每个 `event:`/`data:` 补空行**，
  否则 `event` 与 `data` 会被拆成两个事件（本项目直接按字节 chunked 转发）。

`thinkEnabled=1` 的抓包里 `execStrategyId=2463`，
`isLogin=1`，`aiGenTag.contentProducer` 为合规打标。

---

## 六、HookNext 日志里那些「没用」的东西

- `AES/CBC/PKCS5Padding` key=`30212102dicudiab` → 百度 DeviceId 的 CUID 信息加密
- `DES/CBC` key=`msyx6nw$` → 设备 ID 落盘加密
- `RC4("vVkiD!@9vaXB0INQ")` → 设备指纹上报，与登录/签名无关
- 309 个 MD5 组里以 `https://...` 为输入的 → Hybrid WebView 缓存 key
- `kdchat_arm64_v8a`（17.6 MB 热更包）→ H5 资源，不是签名库

签名主体在 `libbaseutil.so`（35 KB，自带 MD5 实现，不走 Java `MessageDigest`），
所以 HookNext 的 Java 层 MD5 hook 一个都没命中。

---

## 七、仍然存在的边界

- 登录响应解密依赖「明文 76 字节 / KDUSS 64 字符」这一格式；
  服务端改结构时需重新推导 keystream 或填 `rc4_key`。
- 换设备 / 重装 App 后 `g` 与 keystream 都会变，需重取。
- 多轮 `context` 已按 2026-12-05 三份抓包还原（`content` 单条 +
  倒序 `context` + 复用 `sessionId`）；详见 `REVERSE.md` 第五节。
  唯一残留：`time` 用近似时间戳，非客户端真实发出时刻。
- 登录接口可能触发风控/验证码；自动化登录不保证 100% 成功，
  因此项目同时内置了可直接使用的登录态快照。

仅用于协议学习，请遵守快对作业 / 作业帮用户协议。
