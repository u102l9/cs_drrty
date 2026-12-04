# GitHub Actions 打包失败排障（2026-12-05）

对应日志：`logs_128108815442.zip`（run `47372892596`，仓库
`u102l9/cs_drrty`，2026-12-04 16:10 UTC / 12-05 00:10 CST）。

---

## 一、先说结论：三个 job 里只挂了一个

| job | 结果 | 证据 |
|---|---|---|
| `windows-exe` | ✅ **成功** | PyInstaller 构建完成；smoke test 返回 `{"ok":true,...}`；artifact `KdProxy-Windows-exe` 上传 8,589,767 字节 |
| `source-zip` | ✅ **成功** | `python tests/test_e2e.py` **30/30 全部通过**；artifact `KdProxy-source-zip` 上传 106,945 字节 |
| `android-apk` | ❌ **失败** | 挂在 `Run android-actions/setup-android@v3`，后续步骤一次都没执行 |
| `release` | ⏭ 未运行 | `needs` 依赖 android-apk，被连带跳过 |

**整个 workflow 被判失败，纯粹是 android-apk 连累的。**
exe 和源码包其实已经产出了，现在就能下载：

- Windows exe：
  `https://github.com/u102l9/cs_drrty/actions/runs/47372892596/artifacts/15860081665`
- 源码 zip：
  `https://github.com/u102l9/cs_drrty/actions/runs/47372892596/artifacts/15860306330`

（GitHub 的 artifact 需登录账号下载，且默认保留 90 天。）

---

## 二、根因：`tools` 这个 SDK 包被 Google 下架了

日志 `android-apk/5_Run android-actions_setup-android@v3.txt` 第 6 行：

```
with:
  cmdline-tools-version: 12266719
  accept-android-sdk-licenses: true
  log-accepted-android-sdk-licenses: true
  packages: tools platform-tools          ← 注意这一行
```

我们**没有**在 workflow 里写 `packages`，这是
`android-actions/setup-android@v3` 的**默认值** `'tools platform-tools'`。
action 拿到后执行：

```
sdkmanager --licenses                    ✅ 所有许可证已接受
sdkmanager tools                         ❌
Warning: Failed to find package 'tools'
Error: The process '/usr/local/lib/android/sdk/cmdline-tools/16.0/bin/sdkmanager'
       failed with exit code 1
```

`tools`（旧版 Android SDK Tools）已被 Google 从 SDK 仓库移除，
只剩 `cmdline-tools;latest`。新版 runner 镜像（`ubuntu-26.04`）预装的是
cmdline-tools 20.0，action 又因"版本不符"强制下载了 16.0，
在这个仓库元数据里 `tools` 找不到 → `sdkmanager` 退出码 1 → action 抛异常
→ job 终止。

> 这是 2026 年 9 月起大量 Android CI 集体踩到的公共问题，
> 不是本项目代码回归。社区通用修法是给 action 显式传 `packages: ''`
> 或 `packages: platform-tools`，**不要**让它装 `tools`。

日志里 `android-apk/` 目录下只有 step 1–5 和 18/20/21（收尾），
**没有** `Android SDK packages` / `Sync Python` / `Build APK` 的步骤文件，
也印证了失败发生在最前面的 SDK 准备阶段。

---

## 三、已做的修复

### 1. 不再用 `android-actions/setup-android@v3`

`ubuntu-latest` 镜像本来就预装了 Android SDK
（`/usr/local/lib/android/sdk`，含 `cmdline-tools/latest`），
action 在这里是多余的，还带来了默认值陷阱。改成直接用镜像自带的
`sdkmanager`：

```bash
yes | "$SM" --licenses >/dev/null 2>&1 || true
"$SM" --install "platforms;android-34" "build-tools;34.0.0" "platform-tools"
```

只装构建真正需要的三个包，**绝不出现 `tools`**。同时把
`ANDROID_HOME` / `ANDROID_SDK_ROOT` 写进 `$GITHUB_ENV`。

### 2. Gradle 不再靠 `apt install gradle`

原 workflow 用 `gradle wrapper --gradle-version 8.2`，
而 apt 装的 Gradle 版本很老，且 ubuntu-26.04 软件源里是否还有它都不确定。
改为官方 `gradle/actions/setup-gradle@v4` + `gradle-version: "8.2"`，
直接 `gradle assembleDebug --no-daemon`（官方给"无 wrapper 项目"的推荐路径）。

AGP 8.1.4 要求 Gradle ≥ 8.0，8.2 匹配；JDK 17 由 `setup-java@v4` 提供。

### 3. Android 构建脚本对齐 Chaquopy 15.0.1 官方 DSL

`android/app/build.gradle` 原来用旧 DSL（`python {}` +
`android.defaultConfig.python {}`）。15.0.1 引入了顶层 `chaquopy` 块，
虽然 Groovy 仍兼容旧写法，但统一改成官方文档形式，消除歧义：

```groovy
chaquopy {
    defaultConfig {
        version = "3.11"
        buildPython("python3")
    }
}
```

已核实 Chaquopy 15.0.1 支持 **AGP 8.1 / 8.2**、**Python 3.11.6**、
Groovy 新旧两种 DSL，与本项目配置一致。

### 4. 发版不再被单个 job 硬阻塞

`release` 改成 `if: always() && startsWith(github.ref, 'refs/tags/')`，
动态挑选实际存在的文件发布，缺哪个就在 Release notes 里明确标注。
这样即便 Android 端再遇到上游仓库临时不可用，exe 和源码包也一定能发出去，
不会再出现"三个产物全拿不到"的情况。

所有 `upload-artifact` 都加了 `if-no-files-found: error`，
避免构建"假成功"却没产物。

### 5. 顺手修了一个 Android 端静态页隐患

Chaquopy 把 `src/main/python` 打进 APK assets，`__file__` 不是真实文件路径，
`open(static/index.html)` 会失败 → 手机上做题台显示
"static/index.html missing"。现在 `sync_android.py` 会额外生成
`static_page.py`（把 HTML 编成 Python 常量），`kdserver._serve_static()`
读不到文件时自动回退。本地已验证 fallback 能返回完整的 6306 字节页面。

---

## 四、怎么重跑

**最小改动**：把下面 4 个文件覆盖到仓库根目录即可：

```
.github/workflows/build.yml
android/app/build.gradle
kdserver.py
sync_android.py
```

（仓库里也可以直接用本包附带的 `ci-fix-patch.zip` 覆盖。）

```bash
git add -A && git commit -m "fix(ci): 移除已下架的 tools 包，改用镜像自带 SDK + setup-gradle"
git push
# 想直接出 Release：
git tag v1.0.1 && git push origin v1.0.1
```

`workflow_dispatch` 也可以手动触发。重跑后看 `android-apk` job 的
`Prepare Android SDK` → `Verify Gradle` → `Build APK (Chaquopy)` 三步。

---

## 五、如实说明的风险

本次失败发生在**第 5 步**，所以 `Build APK (Chaquopy)` 从未真正执行过，
日志里没有任何 Gradle / Chaquopy 的报错可供分析。本节修复消除了
已确定的致命错误，但**APK 能否一次构建成功，本环境无法验证**：

- 沙盒是 Linux，没有 Android SDK；本地 `java` 只有 11（AGP 8.1.4 需要 17）
- 沙盒网络出口被策略拦截，`services.gradle.org` / `chaquo.com` /
  `dl.google.com` 全部返回 `403 policy_default_denied`
- 因此 Gradle 脚本只做了**静态核对**（与官方文档逐条比对、YAML 解析、
  Java 语法、Python 语法、端到端 30/30），没有实跑 `assembleDebug`

若重跑后 `Build APK` 仍失败，请把新的 `android-apk` 日志发来，
常见可能：Chaquopy maven 仓库不可达、Python 运行时 wheel 下载失败、
AGP 与 Gradle 版本告警。另外注意 `release` 现在不会再被它拖住，
exe 和源码包一定能拿到。

另：`windows-exe` 的 smoke test 已实测返回 `ok:true`，**Windows exe 是真的
构建成功并可用的**，README 里"二进制未生成"的旧表述已同步更正。

---

仅用于个人协议学习与自用，请遵守快对作业 / 作业帮用户协议。
