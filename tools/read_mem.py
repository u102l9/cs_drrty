#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
不用 Frida、不用编译，纯 root + Python 读出 libbaseutil.so 里的 g。

原理：Android 12+ 的 malloc 堆地址形如 0xb40000...，大于 2^63，
dd / lseek 的 off_t 是有符号 64 位，seek 不过去（所以 get_g.sh 会读到空）。
process_vm_readv 用无符号地址，内核直接按虚拟地址读，没有这个限制。

用法（Termux / 任意有 python 的 root shell）：
    su -c "python /sdcard/read_mem.py"              # 自动找 pid
    su -c "python /sdcard/read_mem.py 32740"        # 直接指定 pid

若 su -c 找不到 python，用 Termux 的全路径：
    su -c "/data/data/com.termux/files/usr/bin/python $PWD/read_mem.py"

输出 [G] hex=<20位hex> → 拿去 PC 跑：
    python3 verify_sign.py <20位hex>
"""
import sys, os, ctypes

PKG = "com.kuaiduizuoye.scan"

class IOVec(ctypes.Structure):
    _fields_ = [("iov_base", ctypes.c_void_p), ("iov_len", ctypes.c_size_t)]

def find_pid():
    best = None
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            cmd = open(f"/proc/{d}/cmdline", "rb").read().split(b"\0")[0].decode(
                "utf-8", "replace")
        except Exception:
            continue
        if cmd == PKG:
            return int(d)                 # 主进程优先
        if cmd.startswith(PKG + ":") and best is None:
            best = int(d)
    return best

def base_of(pid):
    with open(f"/proc/{pid}/maps") as f:
        for line in f:
            if "libbaseutil.so" in line:
                return int(line.split("-")[0], 16)
    return 0

def make_readv(libc, pid):
    def readv(addr, n):
        out = ctypes.create_string_buffer(n)
        li = IOVec(ctypes.cast(out, ctypes.c_void_p), n)
        ri = IOVec(ctypes.c_void_p(addr & 0xFFFFFFFFFFFFFFFF), n)
        got = libc.process_vm_readv(pid, ctypes.byref(li), 1,
                                    ctypes.byref(ri), 1, 0)
        if got != n:
            raise OSError(ctypes.get_errno(),
                          f"process_vm_readv(0x{addr:x},{n}) 返回 {got}")
        return out.raw[:n]
    return readv

def main():
    pid = int(sys.argv[1]) if len(sys.argv) > 1 else find_pid()
    if not pid:
        print("[!] 没找到 App 进程，先打开快对 AI 并进一次 AI 对话页")
        return 1
    try:
        base = base_of(pid)
    except FileNotFoundError:
        print(f"[!] pid {pid} 已退出，重新打开 App 再跑（或传当前 pid）")
        return 1
    if not base:
        print("[!] libbaseutil.so 未加载，先进 AI 对话页问一句触发签名")
        return 1

    libc = ctypes.CDLL("libc.so", use_errno=True)
    readv = make_readv(libc, pid)

    # .bss + 0xa238 存 char* 指针
    gp = int.from_bytes(readv(base + 0xa238, 8), "little")
    if gp < 0x10000:
        print("[!] g 指针为空，antispam 未初始化：进 AI 对话页问一句再试")
        return 2

    g = readv(gp, 10)
    hx = g.hex()
    if not (len(g) == 10 and all(0x20 <= b <= 0x7e for b in g)):
        print(f"[!] 读到的不是 10 个可打印字符: {hx}")
        return 2

    print(f"[+] pid={pid} base=0x{base:x} g_ptr=0x{gp:x}")
    print(f"[G] g={g.decode()}")
    print(f"[G] hex={hx}")
    print("[+] PC 校验: python3 verify_sign.py " + hx)
    print('[+] 或写进 runtime.json: {"g_hex":"' + hx + '"}')
    return 0

if __name__ == "__main__":
    sys.exit(main())
