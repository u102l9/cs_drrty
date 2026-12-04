#!/system/bin/sh
# ==============================================================
# 快对AI · 纯 sh 读取 g（不用 Frida / 不用 python / 不用编译）
#
# 原理：g 指针是 0xb400... 这类 >2^63 的堆地址，dd/lseek 的
#       off_t 是有符号 64 位，根本 seek 不过去（之前读空的原因）。
#       本脚本内嵌一个 380 字节的 arm64 静态 ELF，直接调内核
#       process_vm_readv 按无符号虚拟地址读 10 字节，无溢出。
#       ELF 由脚本自身释放，不依赖任何外部工具链。
#
# 用法：先打开快对AI → 进 AI 对话页 → 随便问一句，然后：
#          su -c sh get_g.sh
#       输出 [G] hex=<20位hex>，拿去 PC：
#          python3 verify_sign.py <20位hex>
# ==============================================================

PKG=com.kuaiduizuoye.scan

dump_antispam() {
    echo "---- [兜底] 导出 signA/signB，PC 端可离线解密出 g ----"
    for f in /data/data/$PKG/shared_prefs/*.xml /data/user/0/$PKG/shared_prefs/*.xml; do
        [ -f "$f" ] || continue
        hit=$(grep -iE 'antispam|signA|signB|pluto' "$f" 2>/dev/null)
        [ -n "$hit" ] && { echo "[FILE] $f"; echo "$hit"; }
    done
    echo "---- [兜底] logcat ----"
    logcat -d -v brief 2>/dev/null | tail -3000 \
      | grep -iE 'nativeGetSign|nativeSetToken|nativeInitBaseUtil|signA|signB|antispam|paramString' \
      | tail -30
    echo "---- 把以上输出贴给 PC 端，或存 /sdcard/kd_keys.txt ----"
}

B64='f0VMRgIBAQAAAAAAAAAAAAIAtwABAAAAeABAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAAAAEAAOAABAAAAAAAAAAEAAAAFAAAAAAAAAAAAAAAAAEAAAAAAAAAAQAAAAAAAfAEAAAAAAAB8AQAAAAAAAAAQAAAAAAAA8wtA+fQPQPngA0D5HwwA8coAAFSIFYDSAQAA1PUDAKoZ//8QHgAAFBUAgNL2AxOq1xZAONcAADT3wgBRWAGA0rV+GJu1AheL+v//F5cCQDn/wgBxoQAAVJcGQDn/4gFxQQAAVJQKAJEZAIDS9gMUqtcWQDhXAQA0/+YAcWgAAFT3wgBRAwAAFPcCGzL3XgFROe980zkDF6r2//8X/wMB0f8HAPn/CwD56SMAkekTAPlKAYDS6hcA+fkbAPnqHwD54AMVquGDAJEiAIDS48MAkSQAgNIFAIDSyCGA0gEAANTgAwD5IACA0uEDAJFCAoDSCAiA0gEAANQAAIDSqAuA0gEAANQ='
OCT='\177\105\114\106\002\001\001\000\000\000\000\000\000\000\000\000\002\000\267\000\001\000\000\000\170\000\100\000\000\000\000\000\100\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000\000\100\000\070\000\001\000\000\000\000\000\000\000\001\000\000\000\005\000\000\000\000\000\000\000\000\000\000\000\000\000\100\000\000\000\000\000\000\000\100\000\000\000\000\000\174\001\000\000\000\000\000\000\174\001\000\000\000\000\000\000\000\020\000\000\000\000\000\000\363\013\100\371\364\017\100\371\340\003\100\371\037\014\000\361\312\000\000\124\210\025\200\322\001\000\000\324\365\003\000\252\031\377\377\020\036\000\000\024\025\000\200\322\366\003\023\252\327\026\100\070\327\000\000\064\367\302\000\121\130\001\200\322\265\176\030\233\265\002\027\213\372\377\377\027\227\002\100\071\377\302\000\161\241\000\000\124\227\006\100\071\377\342\001\161\101\000\000\124\224\012\000\221\031\000\200\322\366\003\024\252\327\026\100\070\127\001\000\064\377\346\000\161\150\000\000\124\367\302\000\121\003\000\000\024\367\002\033\062\367\136\001\121\071\357\174\323\071\003\027\252\366\377\377\027\377\003\001\321\377\007\000\371\377\013\000\371\351\043\000\221\351\023\000\371\112\001\200\322\352\027\000\371\371\033\000\371\352\037\000\371\340\003\025\252\341\203\000\221\042\000\200\322\343\303\000\221\044\000\200\322\005\000\200\322\310\041\200\322\001\000\000\324\340\003\000\371\040\000\200\322\341\003\000\221\102\002\200\322\010\010\200\322\001\000\000\324\000\000\200\322\250\013\200\322\001\000\000\324'
ELF_SIZE=380

pid=$(pidof $PKG)
[ -n "$pid" ] || { echo "[!] 没找到进程，先打开 App 并进一次 AI 对话页"; exit 1; }

mapline=$(grep -m1 'libbaseutil.so' /proc/$pid/maps)
[ -n "$mapline" ] || { echo "[!] so 未加载，先进 AI 对话页问一句"; exit 1; }
base16=$(echo "$mapline" | cut -d- -f1)
base=$((16#$base16))
addr=$((base + 0xa238))          # .bss 里存 g 指针的位置（低地址，dd 能读）

raw=$(dd if=/proc/$pid/mem bs=8 skip=$((addr / 8)) count=1 2>/dev/null \
      | od -An -tx1 | tr -d ' \n')
[ ${#raw} -eq 16 ] || { echo "[!] 读 0xa238 指针失败 (raw=$raw)"; exit 2; }
p_le=$(echo "$raw" | fold -w2 | tac | tr -d '\n')   # 小端反转
PTR="0x$p_le"
if [ "$p_le" = "0000000000000000" ]; then
    echo "[!] g 指针为空，antispam 未初始化：进 AI 对话页问一句再跑"; exit 2
fi
echo "[+] pid=$pid base=0x$base16 g_ptr=$PTR"

# ---- 释放内嵌 ELF ----
OUT=""
for d in /data/adb /data/local/tmp /data/data/com.termux/files/usr/tmp /sdcard; do
    [ -d "$d" ] || continue
    f="$d/.kd_memread"
    if printf '%s' "$B64" | base64 -d > "$f" 2>/dev/null; then :
    elif printf '%s' "$B64" | busybox base64 -d > "$f" 2>/dev/null; then :
    else
        printf "$OCT" > "$f" 2>/dev/null
    fi
    sz=$(wc -c < "$f" 2>/dev/null)
    if [ "$sz" = "$ELF_SIZE" ]; then
        chmod 755 "$f" 2>/dev/null
        if "$f" >/dev/null 2>&1; then OUT="$f"; break; fi   # 自检（无参数=读自身）
    fi
    rm -f "$f"
done

if [ -z "$OUT" ]; then
    echo "[!] 内嵌 ELF 无法执行（目录 noexec 或 base64 缺失），转兜底方案："
    dump_antispam
    exit 3
fi

# ---- 调 ELF 读 10 字节：输出 8字节ret + 10字节g ----
out_hex=$("$OUT" "$pid" "$PTR" | od -An -tx1 | tr -d ' \n')
rm -f "$OUT"
if [ ${#out_hex} -ne 36 ]; then
    echo "[!] ELF 输出异常 (len=${#out_hex})，转兜底方案："; dump_antispam; exit 3
fi
ret_hex=${out_hex%????????????????????}      # 前16位 = 8字节 ret
ghex=${out_hex#????????????????}             # 后20位 = 10字节 g
ret_le=$(echo "$ret_hex" | fold -w2 | tac | tr -d '\n')
ret=$((16#$ret_le))
if [ "$ret" -ne 10 ]; then
    echo "[!] process_vm_readv 返回 $ret（可能 App 已重启，ptr 失效）"
    echo "[i] 重开 App 问一句再跑；或转兜底方案："; dump_antispam; exit 3
fi

# 校验 10 字节必须是可打印 ASCII
ok=1; i=0
while [ $ok -eq 1 ] && [ $i -lt 20 ]; do
    b=$(echo "$ghex" | cut -c$((i+1))-$((i+2)))
    v=$((16#$b))
    [ "$v" -ge 32 ] && [ "$v" -le 126 ] || ok=0
    i=$((i+2))
done
[ $ok -eq 1 ] || { echo "[!] 非 ASCII (ghex=$ghex)，转兜底方案："; dump_antispam; exit 3; }

echo "[G] hex=$ghex"
echo "[+] PC 校验: python3 verify_sign.py $ghex"
echo '[+] 或写进 runtime.json: {"g_hex":"'$ghex'"}'
exit 0
