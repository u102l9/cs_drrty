# 快对 AI 接口逆向结论（2026-12-04）

数据源：
- `ProxyPin12-4_21_53_29.har.txt`（首次登录会话）
- `ProxyPin12-4_22_52_32.har.txt`（重新登录 + 深度思考，93 条）
- `HookNext_record_1796395933394.txt`（2845 组 / 5675 次，含登录全程与流式回调）
- APK 的 `classes*.dex` 与 `lib/arm64-v8a/libbaseutil.so`

---

## 一、签名（已闭环，跨登录会话验证）

```
参数 = 业务参数 + 公共参数 + _t_ + kakorrhaphiophobia   （排除 sign 自身）
按 "key=value" 整串做 Java String 自然序排序（区分大小写）
拼接（无分隔符）→ UTF-8 → Base64.NO_WRAP  → b64
M    = md5(g)                       g 为设备级 10 字节 ASCII
sign = md5( "8&%d*[" + M + "]@" + b64 )
```

- 拼串 / Base64 在 Java 层：`com.zuoyebang.baseutil.a.e()` →
  `NetConfig.getSignFromBaseUtil` → `Net.appendSign`
- 最后的 MD5 在 `libbaseutil.so` 的 `nativeGetSign @ 0x33dc`，
  `.rodata 0x1d30` 是 MD5 初始常量 `67452301 efcdab89 98badcfe 10325476`，
  所以 HookNext 的 Java `MessageDigest` 记录里一条都命中不到
- `0x64fc` 把硬编码 salt `8&%d*` 写入 `.bss`，`0x6244` 按 `%s[%s]@%s` 拼串

### 设备密钥

`g = ZNCGmFaRcg`（hex `5a4e43476d4661526367`），
`M = b40e9c9bb93ed859393b6096ab2edf19`。

`g` 由 `nativeSetToken` 从 `KEY_ANTISPAM_SIGN_A/B` 解密得到，
指针存在 `libbaseutil.so` 的 `.bss + 0xa238`。同一安装内恒定，
**重新登录、重启 App 都不变**（本次两份抓包交叉验证）。

> Android 12+ 堆地址形如 `0xb4000072f2a2e540` > 2^63，
> `dd`/`lseek` 的 `off_t` 是有符号 64 位，seek 不过去。
> `tools/get_g.sh` 内嵌一个 380 字节 arm64 静态 ELF，
> 用 `process_vm_readv` 按无符号虚拟地址读 10 字节，
> 纯 sh、root、零依赖（不用 Frida / python / 编译器）。

### 验证结果

| 抓包 | kdchat 请求数 | 命中 |
|---|---|---|
| 21:53 首次会话 | 11 | 11/11 |
| 22:52 重新登录 + 深度思考 | 4 | 4/4 |

（22:52 那份共 25 个 form 请求带 sign，25/25 全中；
`verify_sign.py` 只统计 `/kdchat/` 路径，因为 `/abengine/api/client`
等接口使用另一套签名规则。）

---

## 二、`kakorrhaphiophobia`

不是固定盐，也不是每请求实时值：

- 21:51:55 → `13177041`
- 21:59:59 → `13678750`（差 501709 ms ≈ 8 分 22 秒）
- 22:51:xx → `16765599`（差 3086849 ms ≈ 51.4 分钟）

即 `SystemClock.elapsedRealtime()`，但 **App 每次启动取一次并缓存**：
22:52 那份 25 个请求全部是同一个 `16765599`。
由于 sign 已覆盖该字段，服务端只要求「请求里的值 == 参与签名的值」，
锁定抓包原值最稳，无需按开机时间推算。

---

## 三、账号密码登录（已闭环）

### 3.1 请求

`POST /session/submit/loginv2`，关键字段：

```
&phone=MwcguWMgGzhjMwM%3D&password=mIn-9SwYz4KWoq0%3D
&idfa=&yongsterStatus=0&canDegradeAntispam=1
+ 全套公共参数 + sign
```

调用链（`PasswordLoginActivity.s2()` → `Lul/b` → `SessionLoginV2$Input.buildInput`）：

```
phone    = Lul/b.f(raw)  →  去掉空格 → 若是纯数字 → Lyr/b$b.e() 编码
password = Lul/b.e(raw)  →  RC4(key = BaseApplication.g() = cuid) → Lyr/b$b.e() 编码
```

- `Lyr/b$b` 的 Base64 字母表是自定义的（`classes6.dex` `<clinit>`）：
  ```
  BvDzrt4PE3ykMuGFa92whK1-l5CS0bR8nmH_ciZIedLsUTOfqVgWAXjNJ76QopxY
  ```
  （标准字母表是 `ABCDEFGHIJKLMNOPQRSTUVWXYZ...0123456789+/`；这里 62/63 位是 `-_`，且顺序被打乱）
- `RC4` 实现是 `com.baidu.android.common.security.RC4`（标准 RC4）
- **key = `cuid` = `80467AD9D3BD8ADC9E489E6361CFC1C4|0`**

用你给的账号验证：

```
RC4(cuid, "liang123456") → 自定义Base64 → mIn-9SwYz4KWoq0=   ✓ 与抓包逐字节一致
"19273285613"          → 自定义Base64 → MwcguWMgGzhjMwM=   ✓
```

手机号是**明文编码**（不是 RC4），这一点容易踩坑。

### 3.2 响应与 `nativeGetKey`

```json
{"errNo":0,"errstr":"success",
 "data":{"data":"XC9llfMmp474BuFoDo0IgstKa4o2hdr2uws04TKoXukUccsZN2Z0FWjKwhYBlhvbKvDc..."}}
```

HookNext 组 582 给出解码堆栈：

```
android.util.Base64.decode
ul.d.b(SourceFile:43) → ul.d.j(SourceFile:63) → ul.d.g → ul.d.f
com.kuaiduizuoye.scan.base.d.decrypt
com.baidu.homework.base.NetConfig.decrypt
ResponseHelper.processSuccessResponse
```

`Lul/d.j()`：标准 Base64 → `RC4.decrypt` → （可选 gunzip）→ 字符串。
`Lul/d.u()` 生成密钥：

```java
String key = BaseUtil.b( String.valueOf(BaseApplication.l()) );  // l() = versionCode, 实测 1750
// 日志："getRc4Key, isInitSuccess=%b, rc4Key=%s"
```

`BaseUtil.b` → `NativeHelper.nativeGetKey`。

`libbaseutil.so` 的 `RegisterNatives` 表（由 `.rela.dyn` 的
R_AARCH64_RELATIVE 还原）：

| 方法 | 签名 | 地址 |
|---|---|---|
| `nativeInitBaseUtil` | `(Context,String)String` | `0x2f04` |
| `nativeSetToken` | `(Context,String,String,String)Z` | `0x3134` |
| `nativeGetSign` | `(String)String` | `0x33dc` |
| **`nativeGetKey`** | `(String)String` | **`0x3528`** |
| `nativeGetRandom` | `()String` | `0x396c` |

`0x3528` 的输入依赖 `.bss 0xa230`（初始化标志）与 `0xa238`（g 指针），
先生成 `[%s]@` 包裹的 g 串，再与 `@#AIjd83#@6B`、以及
`0x3a68` 返回的 **APK 签名校验结果** 一起经 `0x7594`（自实现 MD5 变换）
生成三段 20 字节，最后按下标打乱拼成 key。
签名校验值不在静态文件里（离线枚举 21 万候选 + 3168 种变换组合均未命中），
且 `strcmp` 分支依赖运行时状态 → **key 本身纯离线推不出来**。

但这不代表登录做不成，见下节。

### 3.3 已知明文攻击：不需要 key 也能闭环

RC4 是**流密码**：`ct = pt XOR keystream`，keystream 只由 key 决定，
与明文无关。而这里两样我们都已经有了：

- 密文 `ct`：登录响应 `data.data`，Base64 解出正好 **76 字节**
- 明文 `pt`：HookNext 的解码结果格式固定为
  `{"kduss":"<64 字符 KDUSS>"}`（10 + 64 + 2 = 76 字节），
  KDUSS 的值又能从**同一份抓包里后续请求的 Cookie** 直接读到

于是：

```
keystream = ct[0:76] XOR  b'{"kduss":"' + KDUSS(64B) + b'"}'
```

用 22:52 抓包实测：

```
ct = 5c2f6595f326a78ef806e1680e8d0882...
ks = 270d0ef18655d4acc224b61d63fa52d3...
ct XOR ks = {"kduss":"WumwZQ2NZz2RdRrwXsLrojLVvTe7CGB-N9BoBqNn_0HW2_8qFwf5rUEznQtyVguW"}
```

逐字节吻合，`tests/test_e2e.py` 还用一段假 KDUSS 重新加密再解密，
验证这段 keystream 对**任意新 KDUSS** 都能抠出来。

关键在于 **key 跨登录稳定**：`nativeGetKey` 的输入只有
`versionCode(1750)` + 设备 `g` + APK 签名校验结果，全是设备级常量，
**没有 nonce / 时间戳**。两份相隔一小时、且中间重新登录过的抓包
用同一套 `md5_key` 复算 sign 全部命中（11/11 与 4/4），也侧面印证
设备私钥没变。因此同一段 76 字节 keystream 可以长期复用，
每次 `/session/submit/loginv2` 的新响应直接 XOR 就能拿到新 KDUSS。

**这才是「账号密码登录自动刷新登录态」能闭环的原因**：
绕过了 `nativeGetKey` 的离线复现，而不是把它逆出来了。

兜底路径：若服务端某天改了响应结构（密文 > 76 字节、明文不再是
`{"kduss":...}`），`kdcore.decrypt_login_blob` 会优先读 `rc4_key`
（在手机上 Hook 一次 `nativeGetKey` 的返回值填入），没有才用 keystream，
超长时会明确报错而不是悄悄解错。`tools/refresh_from_har.py` 可在一键
刷新登录态时自动重新推导 keystream。

### 3.4 登录专属票据

登录请求的 header 与聊天请求有两点不同，混用容易被风控拒绝：

| | 聊天 `/kdchat/*` | 登录 `/session/submit/loginv2` |
|---|---|---|
| Cookie | `cuid=...; KDUSS=...` | **只有 `cuid=...`**（此时还没登录） |
| `dp-ticket` | 抓包快照 A | **另一张票据 B**（1565 字符，值不同） |

本项目用 `config.json` 的 `login_dp_ticket` 单独保存 B，
`request_headers(for_login=True)` 自动切换。抓包里 `dp-ticket`
每次请求都不同，服务端是否强校验时效无法离线确认；
若哪天开始校验，重抓一次包跑 `tools/refresh_from_har.py` 即可。

**结论**：登录请求构造、响应解密、KDUSS 自动刷新已全部打通，
`POST /v1/login`、`account.auto_login`、`account.relogin_interval`
（定时保鲜）三条入口都可用；同时仍保留 22:52 的完整登录态作兜底，
开箱即用。

---

## 四、上游 SSE 的真实格式（本轮最重要的修正）

**它不是标准 SSE。** 抓包原文（`ProxyPin12-4_22_52_32.har.txt` 的
`/kdchat/api/ask` 响应，长度 15388）：

```
event: response\n
id: 1\n
{"sessionId":145411436205,"questionId":...,"contentType":26,...}\n
event: msg\n
id: 2\n
{"source":"kw","data":{"contentType":26,"content":"{\"text\":\"\",\"reasoningContent\":\"\\n\"}","seq":1}}\n
event: msg\n
id: 3\n
{"source":"kw","data":{"contentType":26,"content":"{\"text\":\"\",\"reasoningContent\":\"用户\",\"reasoningCostTime\":135}","seq":2}}\n
event: close\n
id: N\n
\n
```

特征：
- **没有 `data: ` 前缀**，第三行是裸 JSON
- **事件之间没有空行**，靠下一行 `event:` 分隔
- App 里由 `CoreHttpStreamRequestAction` 在 native 层解析，
  再 `javascript:notifyStreamResult({requestId,data:{id,eventType,data}})` 推给 WebView

所以「原样透传字节流给浏览器 EventSource」是收不到任何事件的
（上一版 mock 用了标准 SSE，掩盖了这个 bug）。
本版用 `LineProtocolParser` 做增量行解析，再转成：
- `/api/ask` → 标准 `event: X\ndata: {...}\n\n`（做题台用）
- `/v1/chat/completions` → OpenAI `chat.completion.chunk`

`kdcore.iter_sse` 同时兼容两种格式：标准 SSE 靠空行结束事件，
真实协议靠下一条 `event:` 或 EOF 结束。`tests/fixtures_real_sse.txt`
存的是 22:52 抓包的**原始 15388 字节响应**，回归测试解出
129 个事件（1 `response` + 127 `msg` + 1 `close`）、裸 JSON 全部
可解析、思维链 76 字与答案 125 字分离，防止再退回「只认标准 SSE」
导致直连上游一个事件都收不到。

### 深度思考字段

`thinkEnabled=1` 时 `contentType=26`，`data.content` 解出来是：

| 字段 | 含义 |
|---|---|
| `text` | 最终答案增量 |
| `reasoningContent` | 思维链增量 |
| `reasoningCostTime` | 思考耗时（ms） |
| `seq` | 递增序号 |

普通模式 `contentType=2`，只有 `text`。
`event: response` 里 `isLogin=1` 表明登录态生效，
`aiGenTag.contentProducer` 是合规打标。

### 首页 vs Agent

| | `/kdchat/api/ask` | `/kdchat/agent/ask` |
|---|---|---|
| `from` | `home` | `agent` |
| `agentId` | 空 | `100055` |
| `scene` | 空 | `100055` |
| 抓包 | 22:52 深度思考 | 21:53 |

`runtime.json` 的 `mode` 可切换。

---

## 五、登录态快照（已写入 runtime.json）

| 项 | 值 |
|---|---|
| `cuid` | `80467AD9D3BD8ADC9E489E6361CFC1C4\|0` |
| `did` / `adid` | `051da…` / `40250e…` |
| `token` | `1_XPXQH3c5…` |
| `kduss` | `WumwZQ2NZz2RdRrwXsLrojLVvTe7CGB-N9BoBqNn_0HW2_8qFwf5rUEznQtyVguW` |
| `dp-ticket` | 22:52 `/kdchat/api/ask` 抓包原值（1565 字符） |
| `User-Agent` | 497 字符原值，模板化 `scancode_cuid/` 与 `scancode_token/` 便于热更新 |

`identityIdV2` 是 `0`（不是旧项目里的 `2`），`referer` 换成了
`ai-home-page-3ec477b0-hycache.html`。这些细节都按新抓包对齐。

---

## 六、仍未解决 / 风险

1. `nativeGetKey` 的**完整离线复现**仍未做（需 APK 签名运行时值或 Unicorn
   全模拟）。但 3.3 的已知明文攻击已让它在功能上不再是阻塞项；
   真要逆出来也属于纯研究，不影响自动登录。
2. `dp-ticket` 的生成算法与有效期未知；目前聊天/登录各沿用一张抓包快照，
   服务端若开始强校验时效，需更频繁重抓（`tools/refresh_from_har.py`）。
3. keystream 只有 76 字节，绑定「明文恰为 `{"kduss":"<64字符>"}`」这一格式；
   响应结构一变就得填 `rc4_key` 或重新推导。
4. 登录接口可能触发风控 / 验证码 / 短信校验，自动化登录不保证 100% 成功；
   失败时程序保留现有 KDUSS 并继续服务，不会把登录态弄丢。
5. `context` 多轮格式（抓包里恒为 `[]`），本项目暂只取最后一条 user 消息，
   可通过 `session_id` 复用会话但不会拼接历史。
6. 上游协议与登录态随时可能变更；所有 sign / 加密结论均基于
   2026-12-04 两份抓包验证。

仅用于个人协议学习与自用，请遵守快对作业 / 作业帮用户协议。
