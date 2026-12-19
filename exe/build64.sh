#!/usr/bin/env bash
# 编译 x64 .ccpt 节的机器码载荷（不链接进 exe；由 script/build_exe64.py 追加）。
#
#   M2W64_BIN=<x64 工具链 bin 目录> bash exe/build64.sh <原生 cmvs64.exe>
#
# 产物：tmp/build/exe_payload64.bin（位置相关代码，按最终 RVA 链接，ImageBase 0x140000000）
#
# 为什么按最终 RVA 链接：cmvs32.exe 无 .reloc、无 DYNAMIC_BASE、固定 0x400000，
# 所以代码里对 IAT 槽位的绝对引用在链接期就能定死，运行期无需任何重定位。
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/.." && pwd)"
native="${1:-}"
bin="${M2W64_BIN:-}"

if [ -z "$native" ] || [ ! -f "$native" ]; then
  echo "usage: bash exe/build64.sh <native cmvs64.exe>" >&2
  exit 2
fi
if [ -z "$bin" ]; then
  for c in "$(command -v i686-w64-mingw32-gcc || true)" \
           "$(command -v x86_64-w64-mingw32-gcc || true)"; do
    [ -n "$c" ] && bin="$(dirname "$c")" && break
  done
fi
[ -n "$bin" ] || { echo "toolchain not found: set M2W64_BIN" >&2; exit 1; }

# x64 目标用 x86_64-w64-mingw32-gcc（GalRev 的 mingw/x64）。
gcc="$bin/x86_64-w64-mingw32-gcc"; [ -x "$gcc" ] || gcc="$bin/gcc"
ld="$bin/ld.exe"; [ -x "$ld" ] || ld="$bin/ld"
objcopy="$bin/objcopy.exe"; [ -x "$objcopy" ] || objcopy="$bin/objcopy"

work="$root/tmp/build"
mkdir -p "$work"

# 1) 新节的 RVA（必须与 script/build_exe.py 用同一套规则算出）
new_va=$(python "$root/script/append_section.py" --input "$native" --probe | awk '{print $2}')
echo "== new section RVA = 0x$(printf %x "$new_va")"

# 2) 原生入口 RVA：我们的入口做完事后转调它（CRT 初始化 + ExitProcess）
orig_entry=$(python - "$native" <<'PY'
import struct, sys
raw = open(sys.argv[1], "rb").read()
pe = struct.unpack_from("<I", raw, 0x3C)[0]
print("0x%x" % struct.unpack_from("<I", raw, pe + 24 + 16)[0])
PY
)
echo "== native entry RVA $orig_entry"

# 3) 编译
debug=0
for arg in "$@"; do
  case "$arg" in
    --debug) debug=1 ;;
  esac
done
flags=(-O2 -ffreestanding -nostdlib -fno-stack-protector -fno-pic
       -fno-asynchronous-unwind-tables -fno-common -Wall -Wextra
       "-DORIG_ENTRY_RVA=$orig_entry")
if [ "$debug" = "1" ]; then
  flags+=(-DCNPATCH_DEBUG)
  echo "== 调试构建：会写 <游戏目录>/chronoclock_cn.log"
fi
"$gcc" "${flags[@]}" -c "$here/section64.c" -o "$work/exe_section64.o"

# 4) 链接。ld 恒定把 .text 放在 ImageBase+0x1000、.rdata 放在 +0x2000，
#    所以取 ImageBase = 400000 + new_va - 1000，使 .text 恰好落在 new_va。
#
#    入口用**绝对地址**而不是符号名：i386pe 的 ld 会对 -e 过的符号名做下划线
#    前缀处理，`-e entry` 与 `-e _entry` 都命不中（报 cannot find entry symbol
#    并静默回落到节首，是个很贵的静默失效）。所以先从 nm 取 entry 在 .text
#    内的偏移，再算成 VA。
image_base=$((0x140000000 + new_va - 0x1000))
entry_va=$(LC_ALL=C python - "$work/exe_section64.o" "$bin/nm.exe" "$image_base" <<'PY'
import subprocess, sys
obj, nm, image_base = sys.argv[1], sys.argv[2], int(sys.argv[3])
out = subprocess.run([nm, obj], capture_output=True, text=True).stdout
# 符号名接受 entry 与 _entry 两种（i386pe 默认加下划线前缀）；
# 必须 LC_ALL=C —— 中文 locale 下 nm 输出是 GBK，匹配会全部落空。
hits = [line.split() for line in out.splitlines()
        if len(line.split()) == 3 and line.split()[2].lstrip("_") == "entry"]
if not hits:
    raise SystemExit("目标文件里没有 entry 符号")
# .text 在链接后落在 image_base + 0x1000
print("0x%x" % (image_base + 0x1000 + int(hits[0][0], 16)))
PY
)
echo "== entry VA $entry_va"
"$ld" -m i386pep --disable-reloc-section \
      --image-base "$image_base" --section-alignment 0x1000 \
      -e "$entry_va" -o "$work/exe_section64.raw" "$work/exe_section64.o"
#    `--disable-reloc-section` 是硬要求：binutils 2.4x 起 ld 默认给 PE 产物补一个
#    空的 `.reloc` 节（外加 `.idata`），而 payload_build.py 一旦看到 `.reloc` 就硬失败
#    （新节不处理重定位表）。本项目源码用 `-fno-pic` 保证无 dir32 绝对重定位，
#    所以关掉这个自动生成的节是安全的、也是唯一正确的做法。

# 5) 按真实 RVA 排布成载荷（.text @ +0，.rdata @ +0x1000）
python "$root/script/payload_build.py" "$work/exe_section64.raw" "$work/exe_payload64.bin"

#    另外把 .bss 的 [首址, 大小) 一并写出：
#    它是未初始化静态变量的家，必须被新节地址范围覆盖且页可写，否则首次写即 AV。
#    这两个值不是「顺便记录」，而是 check_exe.py 的硬判据。
LC_ALL=C python - "$work/exe_section64.raw" "$work/exe_payload64.bin" "$bin/nm.exe" <<'PY'
import json, struct, subprocess, sys
raw_path, payload_path, nm = sys.argv[1], sys.argv[2], sys.argv[3]
raw = open(raw_path, "rb").read()
payload = open(payload_path, "rb").read()
if len(payload) < 64:
    raise SystemExit("payload 过小：%d" % len(payload))
pe = struct.unpack_from("<I", raw, 0x3C)[0]
en = struct.unpack_from("<I", raw, pe + 24 + 16)[0]
optsize = struct.unpack_from("<H", raw, pe + 20)[0]
table = pe + 24 + optsize
trva = struct.unpack_from("<I", raw, table + 12)[0]
magic = struct.unpack_from("<H", raw, pe + 24)[0]
if magic == 0x20B:
    image_base = struct.unpack_from("<Q", raw, pe + 24 + 24)[0]
else:
    image_base = struct.unpack_from("<I", raw, pe + 24 + 28)[0]

symbols = subprocess.run([nm, raw_path], capture_output=True, text=True).stdout
entries = [line.split()[0] for line in symbols.splitlines()
           if len(line.split()) == 3 and line.split()[2].lstrip("_") == "entry"]
if not entries:
    raise SystemExit("链接产物里没有 entry 符号")
expected = int(entries[0], 16) - image_base
if expected != en:
    raise SystemExit("入口点 0x%x != entry 符号 0x%x" % (en, expected))

off = en - trva
if not (0 <= off < len(payload)):
    raise SystemExit("entry 偏移越界：0x%x" % off)

names = {}
for line in symbols.splitlines():
    parts = line.split()
    if len(parts) == 3 and parts[2].startswith("__bss_"):
        names[parts[2].strip("_")] = int(parts[0], 16)

info = {"entry_offset": off, "payload_size": len(payload)}
if "bss_start" in names and "bss_end" in names:
    info["bss_start"] = names["bss_start"]
    info["bss_size"] = names["bss_end"] - names["bss_start"]
    print("== .bss 0x%x .. 0x%x (%d 字节)"
          % (names["bss_start"], names["bss_end"], info["bss_size"]))
open(payload_path + ".info", "w").write(json.dumps(info))
print("== entry at payload+0x%x, payload %d bytes" % (off, len(payload)))
PY
