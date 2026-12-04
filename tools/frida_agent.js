/*
 * 快对AI sign 密钥提取 / 手机签名服务
 * 用法:
 *   frida -U -f com.kuaiduizuoye.scan -l frida_agent.js --no-pause
 * 或附加: frida -U 快对AI -l frida_agent.js
 *
 * 输出:
 *   [KEY] M = <32位hex>   ← 填到 PC 端 runtime.json 的 md5_key，即可纯PC直连
 *   [KEY] g = <10字节hex> ← 备用，PC 端 md5(g) 也等于 M
 */

var inSign = false, callNo = 0;

function install(base) {
    // nativeGetSign @ +0x33dc
    Interceptor.attach(base.add(0x33dc), {
        onEnter: function () { inSign = true; callNo = 0; },
        onLeave: function () { inSign = false; }
    });

    // md5_hex @ +0x72cc：nativeGetSign 内第一次调用返回 M=md5(g)
    Interceptor.attach(base.add(0x72cc), {
        onLeave: function (ret) {
            if (!inSign) return;
            callNo++;
            if (callNo === 1) {
                console.log('[KEY] M = ' + ret.readCString());
                var g = base.add(0xa238).readPointer();
                if (!g.isNull()) {
                    var bytes = g.readByteArray(10);
                    console.log('[KEY] g = ' + Array.from(new Uint8Array(bytes))
                        .map(function (b) { return ('0' + b.toString(16)).slice(-2); }).join(''));
                }
            }
        }
    });
    console.log('[+] libbaseutil.so @ ' + base + '  hooked');
}

function waitSo() {
    var base = Module.findBaseAddress('libbaseutil.so');
    if (base) { install(base); return; }
    setTimeout(waitSo, 200);
}
waitSo();

// ---- 备选：供 PC 端 sign_provider 调用的 RPC ----
rpc.exports = {
    sign: function (b64) {
        var R = Java.use('com.zuoyebang.baseutil.NativeHelper');
        return R.nativeGetSign(b64);
    }
};
