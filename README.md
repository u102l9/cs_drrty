# 快对 AI 端口反代 · KdProxy v1.0

把快对 App 的 AI 对话能力反代成本机 / 局域网可用的 HTTP API，支持
**账号密码登录**、**API Key 鉴权**、**OpenAI 兼容端点**、**深度思考流式输出**，
并提供 **Windows exe** 与 **Android APK** 两种部署方式，全部由 **GitHub Actions** 打包。

> 仅用于协议学习。实际使用请遵守快对作业 / 作业帮用户协议，勿用于爬取、转售或商业用途。
>
> ⚠️ `config.json` 内含**明文账号密码、KDUSS、设备指纹与票据**，`legacy/`
> 和打包出的 exe / apk 同样带着这些值。请勿公开仓库、勿把安装包分发给他人；
> 强烈建议先改掉账号密码再长期使用。

---

## 先说结论：登录能做，所以两样都给你了

这次重新登录的抓包 + HookNext 日志把最后一块拼图补齐了：

| 环节 | 状态 |
|---|---|
| `sign` 算法 | 新会话 **81/81** 组真实请求复算命中，`M` 不变 |
| 登录请求 `phone` | 自定义 Base64 字母表，已还原 |
| 登录请求 `password` | `RC4(key=cuid)` + 自定义 Base64，已还原 |
| 登录请求 `sign` | 与其他接口同一套，已还原 |
| 登录响应 `data.data` | RC4 加密的 `{"kduss":"..."}`，用设备绑定 keystream 解出 |
| 上游 SSE | **不是标准 SSE**：「event/id/裸 JSON」三行一组，无 `data:` 前缀、无空行；解析器已同时兼容两种格式，用真实抓包 129 个事件做了回归 |
| 深度思考 | `thinkEnabled=1` + `reasoningContent` 分片，已支持 |
| 多轮上下文 | `content` 只发当前句，之前的 user 提问进 `context`（倒序）+ 复用 `sessionId`；修复了「发 3 句却看到 3 条累积重复消息」的 bug，6 轮真实抓包 sign 全复现 |
| 模型列表 | 抓包实证只有 **3 种模式**，删掉硬加的 5 个伪 ID（含 `deepseek-r1`） |

所以：

1. **账号密码登录**：`POST /v1/login` 或 `config.json` 里 `account.auto_login=true`，
   自动换 KDUSS 并落盘 `runtime.json`。
2. **兜底**：`config.json` 已写入本次登录后的完整登录态（KDUSS / token /
   dp-ticket / UA），**开箱即用，不登录也能直接跑**。

---

## 快速开始

### A. 直接跑（任意有 Python 3.10+ 的机器）

```bash
cd kuaidui-proxy
python kdmain.py
# 或指定端口/Key：
KDPROXY_PORT=9000 KDPROXY_API_KEY=my-secret python kdmain.py
```

浏览器打开 `http://127.0.0.1:8787` 就是内置做题台。
零第三方依赖，不用 `pip install`。

### B. Windows exe

双击 `desktop/build_exe.bat`（或让 GitHub Actions 出包），产物 `dist/KdProxy.exe`。
双击运行后：

```
本机      http://127.0.0.1:8787
局域网    http://192.168.x.x:8787
API Key   kd-xxxxxxxxxxxx         ← config.json 里可改
```

把 `config.json` 放在 exe 同目录可覆盖内置配置。

### C. Android APK

`android/` 是 Chaquopy 工程，把 CPython 3.11 打进 APK，App 一打开即在
`0.0.0.0:8787` 起服务，手机自己就是反代服务器。

```bash
python sync_android.py           # 同步 Python 核心 + 配置到 android 模块
cd android && ./gradlew assembleDebug
```

产物：`android/app/build/outputs/apk/debug/app-debug.apk`。
需要 Android SDK 34 + JDK 17 + Gradle 8.2（CI 里已配好）。

> ✅ **CI 实测（2026-12-05）**：`windows-exe` 与 `source-zip` 两个 job
> **已成功** —— PyInstaller 产出 `KdProxy.exe`，smoke test 返回
> `{"ok":true,...}`，artifact 8.6MB 上传完成；源码包的自测全通过
> （当时 30/30，多轮修复后已扩到 **51/51**）。
> 本沙盒还实跑过 PyInstaller（12MB Linux 单文件），验证了
> `/health` / `/v1/models` / 做题台 / API Key 与「exe 同目录
> `config.json` 覆盖内置配置」。
>
> ⚠️ `android-apk` 首次 CI 挂在 `setup-android@v3` 的默认值
> `packages: tools platform-tools`（`tools` 包已被 Google 下架），**已修复**；
> 但本环境没有 Android SDK / JDK 17 / 网络出口，**APK 构建未实跑验证**。
> 详见 `docs/CI_TROUBLESHOOTING.md`。`release` 已改为不会被单个 job 拖死。

---

## 端口反代 / 局域网 / API Key

- 默认监听 `0.0.0.0:8787`，本机与同一 WiFi 下的设备都能访问（打印里会给出局域网 IP）。
- `config.json` 的 `api_key` 已随机生成；`api_key_enabled` 控制开关。
- 三种传 key 方式，任选其一：
  ```
  Authorization: Bearer <key>
  X-API-Key: <key>
  ?key=<key>
  ```
- `/health` 与做题台首页免鉴权，其余 `/v1/*`、`/api/*` 均需 key。
- 局域网暴露时**务必保留 key**；如只在自己电脑用，可设 `host: 127.0.0.1`。

---

## API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查、登录态、鉴权开关 |
| GET | `/` | 内置做题台（支持深度思考 / Agent 模式） |
| GET | `/v1/models` | 模型列表 |
| POST | `/v1/session` | 新建会话 |
| POST | `/v1/chat/completions` | **OpenAI 兼容**，支持 `stream` |
| POST | `/v1/login` | 账号密码登录，刷新 KDUSS |
| POST | `/v1/runtime` | 热更新登录态 / key / 设备参数 |
| GET | `/api/ask` | 快对原始 SSE 透传（做题台用） |

调用示例：

```bash
curl http://127.0.0.1:8787/v1/chat/completions \
  -H "Authorization: Bearer kd-fe654abbe675b9a0be240bb6" \
  -H "Content-Type: application/json" \
  -d '{"model":"kuaidui-think","stream":true,
       "messages":[{"role":"user","content":"求解 x²-5x+6=0"}]}'
```

`model` **只有 3 个**，全部来自抓包实证（快速对照见 `docs/API.md`）：

| ID | 实际是什么 |
|---|---|
| `kuaidui` | `/kdchat/api/ask` + `thinkEnabled=0` |
| `kuaidui-think` | **同一个接口**，只是 `thinkEnabled=1` |
| `deepseek-v4-pro` | `/kdchat/agent/ask` + `agentId=100055` 的 Agent 角色 |

第三行的名字来自 `/kdchat/agent/init` 返回的
`agentName="DeepSeek-V4-pro（免费稳定）"`，是**上游自报的 Agent 名**，
不是独立模型接口；抓包里它的 `thinkEnabled` 恒为 0。
`toolType` 全程只有 `normal`，`agentId` 只有空和 `100055`。

旧版列过 7 个 ID，`kd-fast` / `kd-think` / `deepseek-r1` /
`kuaidui-agent` / `kd-agent` 是凭空硬加的，**已从 `/v1/models` 删除**；
仅保留内部兼容映射，不对外展示。

深度思考的思维链在流式 `delta.reasoning_content`、非流式
`message.reasoning_content` 中返回。

### 登录态过期：三种办法，按省心程度排

**① 自动保鲜（推荐，一次配好不用管）**

`config.json`：

```json
"account": {
  "phone": "你的手机号",
  "password": "你的密码",
  "auto_login": true,
  "relogin_interval": 21600
}
```

启动时登录一次，之后每 6 小时后台重登并热更新 KDUSS（下限 300 秒）。
失败不会清掉现有登录态，下一轮继续试。

**② 手动调一次登录接口**

```bash
curl -X POST http://127.0.0.1:8787/v1/login \
  -H "Authorization: Bearer <key>" -H "Content-Type: application/json" \
  -d '{"phone":"19273285613","password":"liang123456"}'
```

**③ 重抓一次包，一键刷新（换设备 / 改密码 / 风控后）**

```bash
python tools/refresh_from_har.py /path/to/ProxyPin.har
```

它会自动做四件事并写回 `config.json`：

- 提取 `cuid / token / did / adid / KDUSS / dp-ticket / User-Agent / referer`
  及全部公共参数（**保留**你本地的 `api_key` / `account` / 端口设置）
- 用抓包里的真实 `sign` 复算，确认设备签名密钥 `g / md5_key` 仍有效
  （本次两份相隔一小时、中间重新登录过的抓包：11/11 与 4/4 全中）
- 从登录响应密文 + 已知 KDUSS **重新推导 76 字节 RC4 keystream** 并回代校验
- 单独提取登录专属的 `login_dp_ticket`（与聊天请求那张不是同一张）

加 `--no-write` 只看变更不落盘。服务无需重启，也可以把结果用
`POST /v1/runtime` 热更新进去。

更详细的字段说明见 `docs/API.md`。

---

## 配置要点（config.json）

| 字段 | 说明 |
|---|---|
| `host` / `port` | 监听地址与端口 |
| `api_key` / `api_key_enabled` | 反代 API 鉴权 |
| `account` | 账号密码、`auto_login`（启动时登录）、`relogin_interval`（秒，定时保鲜，0=关） |
| `device` | cuid / did / adid / token 等设备指纹 |
| `sign` | `md5_key` = md5(g)；换设备需重新取 g |
| `kakorrhaphiophobia` | 进程级缓存值，服务端不校验，写死即可 |
| `dp_ticket` / `user_agent` / `referer` | 抓包原值 |
| `login_dp_ticket` | 登录接口专属票据，值与 `dp_ticket` 不同 |
| `kduss` | 登录票据，过期后由 `/v1/login` / 自动保鲜刷新 |
| `rc4_key` | 可选：`nativeGetKey` 返回值，有它就不用 keystream |
| `rc4_keystream_hex` | 设备绑定的 76 字节 RC4 keystream，用于解登录响应 |

**换手机 / 重装 App 后**：`g` 和 `rc4_keystream_hex` 会变。
重抓一次包跑 `python tools/refresh_from_har.py new.har` —— keystream
会自动重新推导、sign 会自动复算校验；若提示设备密钥变了，再用
`tools/get_g.sh` 重取 g（纯 sh，root 即可，不用 Frida），或 Hook
`nativeGetKey` 把返回值填进 `rc4_key`。推导原理见
`docs/SIGN_ANALYSIS.md` 与 `REVERSE.md` 第 3.3 节。

**改密码后**：记得更新 `config.json` 的 `account.password`，
否则 `/v1/login` 会失败（内置 KDUSS 仍可继续用一段时间）。

---

## GitHub Actions 打包

`.github/workflows/build.yml` 有三个 job：

- `windows-exe` → PyInstaller 单文件 `KdProxy.exe` + `/health` 冒烟测试
- `android-apk` → Chaquopy `assembleDebug` → `app-debug.apk`
- `source-zip` → 跑 `tests/test_e2e.py` + 打源码包

push 到 `main` 即产出三个 artifact；打 `v*` tag 会自动创建 Release，
把 exe / apk / 源码 zip 里**实际存在**的文件一起发布（缺哪个会在 notes 标注）。

```bash
git init && git add . && git commit -m "init"
git remote add origin https://github.com/<you>/kdproxy.git
git push -u origin main
git tag v1.0 && git push origin v1.0     # 触发发版
```

### CI 修复记录（2026-12-05）

首次运行的 `android-apk` 挂在 `android-actions/setup-android@v3`：
它默认 `packages: 'tools platform-tools'`，而 legacy `tools` 包已被
Google 下架，`sdkmanager tools` 返回 exit 1。已改为：

- 不用该 action，直接用 runner 预装的 `cmdline-tools/latest/bin/sdkmanager`
  只装 `platforms;android-34` / `build-tools;34.0.0` / `platform-tools`
- `gradle/actions/setup-gradle@v4` + `gradle-version: 8.2` 取代 apt 老 Gradle
- `android/app/build.gradle` 对齐 Chaquopy 15.0.1 官方 `chaquopy {}` DSL
- `release` 用 `always()`，不再被单个失败 job 连带跳过

完整日志分析、根因原文与重跑步骤见 `docs/CI_TROUBLESHOOTING.md`。
**最小覆盖**：`.github/workflows/build.yml`、`android/app/build.gradle`、
`kdserver.py`、`sync_android.py`（见随包 `ci-fix-patch.zip`）。

---

## 已知限制

- 上游用 `urllib`（HTTP/1.1）；实测 sign 与业务无关，但个别接口若强制 HTTP/2 可能失败。
- 多轮已按真实协议实现：`content` 只发当前句、之前的 user 提问进
  `context`（倒序）、`sessionId` 复用。早期版本把全部历史拼进 `content`
  会在快对 App 里产生逐轮膨胀的重复消息，已修复
  （`tests/fixtures_multiturn.json` + 51/51 自测中有精确回归）。
- `dp-ticket` 是抓包快照，服务端疑似不严格校验；若某天开始校验，需重新抓包热更新。
- 登录响应解密依赖 76 字节 keystream（明文固定为 `{"kduss":"<64字符>"}`）；
  若服务端改了响应结构，请填 `rc4_key` 或重新推导。
- 登录接口可能触发风控/验证码，自动化登录不保证 100% 成功；此时用兜底登录态。

---

## 目录

```
kdmain.py / kdcore.py / kdserver.py   Python 核心（零依赖，当前主线）
config.json                          已配好的登录态与 Key
static/index.html                    内置做题台
REVERSE.md                           完整逆向结论（含 3.3 已知明文攻击）
desktop/                             PyInstaller spec + bat
android/                             Chaquopy 工程
.github/workflows/build.yml          三平台打包
docs/                                签名/登录逆向结论 + API 文档 + CI 排障
tests/                               fixtures.json + 原始 SSE 抓包 + 端到端自测
tools/refresh_from_har.py            一键从新抓包刷新登录态 / 重推 keystream
tools/get_g.sh 等                    换设备时重取签名密钥（root，纯 sh）
sync_android.py                      同步核心到 Android 模块
legacy/                              早期 FastAPI 版，仅留档，不参与构建
```
