/*
 * 备用方案：/proc/<pid>/mem 被 SELinux / ptrace_scope 拦时用这个。
 * 用 process_vm_readv 跨进程读，root 下不需要 ptrace attach，也不注入目标。
 *
 * 编译（Termux）:  pkg install clang && clang -O2 -o read_mem read_mem.c
 * 运行:            su -c ./read_mem
 * 输出 g 的 10 个 ASCII 字符 + hex。
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <sys/uio.h>
#include <unistd.h>

static int rd(pid_t pid, uintptr_t a, void *buf, size_t n) {
    struct iovec l = { buf, n }, r = { (void *)a, n };
    return process_vm_readv(pid, &l, 1, &r, 1, 0) == (ssize_t)n ? 0 : -1;
}
static uintptr_t base_of(pid_t pid) {
    char p[64], line[512]; snprintf(p, sizeof p, "/proc/%d/maps", pid);
    FILE *f = fopen(p, "r"); if (!f) return 0;
    uintptr_t b = 0;
    while (fgets(line, sizeof line, f))
        if (strstr(line, "libbaseutil.so")) {
            b = strtoull(line, NULL, 16); break;
        }
    fclose(f); return b;
}
int main(int argc, char **argv) {
    pid_t pid;
    if (argc > 1) {
        pid = atoi(argv[1]);                 /* 允许直接传 pid，绕开 pidof */
    } else {
        FILE *pp = popen("pidof com.kuaiduizuoye.scan", "r");
        char s[64] = {0};
        if (!pp || !fgets(s, sizeof s, pp)) { puts("[!] App 没在运行"); return 1; }
        if (pp) pclose(pp);
        pid = atoi(s);
    }
    if (!pid) { puts("[!] pid 无效"); return 1; }
    uintptr_t base = base_of(pid);
    if (!base) { puts("[!] libbaseutil.so 未加载，先进 AI 对话页问一句"); return 1; }

    uintptr_t gp = 0;
    if (rd(pid, base + 0xa238, &gp, 8)) { puts("[!] 读 0xa238 失败"); return 2; }
    if (gp < 0x10000) { puts("[!] g 指针为空，antispam 未初始化，先问一句再试"); return 2; }

    unsigned char g[11] = {0};
    if (rd(pid, gp, g, 10)) { puts("[!] 读 g 失败"); return 2; }
    printf("[+] pid=%d base=0x%lx g_ptr=0x%lx\n", pid, (unsigned long)base, (unsigned long)gp);
    printf("[G] g=%s\n[G] hex=", (char *)g);
    for (int i = 0; i < 10; i++) printf("%02x", g[i]);
    puts("\n[+] PC 校验: python3 verify_sign.py <上面20位hex>");
    puts("[+] 或写进 runtime.json: {\"g_hex\":\"<20位hex>\"}");
    return 0;
}
