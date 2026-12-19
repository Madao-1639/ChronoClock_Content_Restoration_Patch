"""从链接产物里抽出各节，按真实 RVA 排布成追加载荷。

为什么不能只抽 .text/.rdata：`gcc -O2` 会把未初始化的 static 数组放进 `.bss`
（本项目的 g_dir / path / pattern / data / 日志缓冲全在那里）。如果载荷只覆盖
.text 与 .rdata，这些变量的地址就落在新节之外、也落在 SizeOfImage 之外，
第一次访问就是未提交页 → 0xC0000005。

`.bss` 本身不需要搬内容（SHT_NOBITS，运行时全零），但**它占据的地址范围必须被
载荷覆盖**，否则新节的 VirtualSize 不够，Loader 不会为它提交页面。所以这里把
.bss 也纳入 RVA 排布，只是填零。

同时给每个「地址落点」做交错检查：节之间不允许重叠。
"""
import struct
import sys

# 需要按 RVA 排布的节。.bss 填零（NOBITS），其余按 raw 内容搬运。
TAKE = (".text", ".rdata", ".bss")

raw_path, out_path = sys.argv[1], sys.argv[2]
raw = open(raw_path, "rb").read()
pe = struct.unpack_from("<I", raw, 0x3C)[0]
nsec = struct.unpack_from("<H", raw, pe + 6)[0]
optsize = struct.unpack_from("<H", raw, pe + 20)[0]
table = pe + 24 + optsize

entries = []
for i in range(nsec):
    off = table + i * 40
    name = raw[off:off + 8].rstrip(b"\0").decode("latin1")
    vsize, vaddr, rsize, roff = struct.unpack_from("<IIII", raw, off + 8)
    if name not in TAKE:
        # 载荷里出现 .reloc 意味着有绝对地址重定位：我们的新节不处理重定位表，
        # 链接出来的地址会全错，所以必须硬失败。
        if name == ".reloc" and vsize:
            raise SystemExit(
                "载荷里有 .reloc（%d 字节）：新节不处理重定位表，"
                "请检查是否漏了 -fno-pic / --disable-reloc-section" % vsize)
        continue
    if name == ".bss":
        # NOBITS：文件里没有内容，运行时为零；长度取 VirtualSize
        entries.append((vaddr, vsize, name, None))
    else:
        entries.append((vaddr, vsize, name, raw[roff:roff + max(rsize, vsize)]))

entries.sort()
base_vaddr = entries[0][0]
blob = bytearray()
detail = []
for vaddr, size, name, data in entries:
    rel = vaddr - base_vaddr
    if rel < len(blob):
        raise SystemExit("节 %s 与前一节在 RVA 上重叠（+0x%x < %d）"
                         % (name, rel, len(blob)))
    blob.extend(b"\0" * (rel - len(blob)))
    if data is None:
        blob.extend(b"\0" * size)          # .bss：地址范围必须被覆盖
    else:
        blob.extend(data[:size] if len(data) >= size else data + b"\0" * (size - len(data)))
    detail.append("%s@+0x%x(%d)" % (name, rel, size))

open(out_path, "wb").write(bytes(blob))
print("payload %d bytes (%s)" % (len(blob), " ".join(detail)))
