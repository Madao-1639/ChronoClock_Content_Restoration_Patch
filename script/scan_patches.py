"""在 `.text` 上按机器码特征扫出全部补丁点，并与期望集合交叉核对。

为什么不用「函数遍历」：这个 exe 里有 IDA 未识别为函数的代码，按函数走会整块漏。
只看字节形状，扫完再断言条数——条数不对就是 exe 换了，直接拒绝。

扫描出的四类点（结论见 `doc/engine-mechanics.md` §4.2）：

1. 双字节判定：`cmp r8,81h / jb / cmp r8,9Fh / jbe` 与 `lea t,[r8+20h] / cmp t,1Ch`
   两种编码混排，必须按**立即数字节**打，不能按指令地址。
2. 标点禁则：`mov r32,8180h..81FFh` 后面紧跟 `66 3b c?`（按 16 位比较）。
3. `CreateFontA` 的 charset：`6a 30 6a 02 ... 6a 00 90 90 90`（英文版把 `push 80h`
   换成了 `push 0` + 3 个 nop，槽位仍是 5 字节）。
4. 默认字体串：`.rdata` 里 SJIS 的 `ＭＳ ゴシック`，共 4 份。

用法：
    python script/scan_patches.py --input <原生 cmvs32.exe>          # 列表
    python script/scan_patches.py --input <原生 cmvs32.exe> --check   # 只核对条数
"""
from __future__ import annotations

import argparse
import re
import struct
import sys

IMAGE_BASE = 0x400000
TEXT_RVA = 0x1000
TEXT_RAW = 0x400
TEXT_SIZE = 0x143800

# GBK 侧的目标值（SJIS -> GBK）
PROHIBIT = {0x8141: 0xA1A2, 0x8142: 0xA1A3, 0x8176: 0xA1B9, 0x8178: 0xA1BB}

EXPECT_LEAD = 8
EXPECT_PROHIBIT = 16
EXPECT_CHARSET = 4
EXPECT_FONT = 4


def va_to_off(va: int) -> int:
    return va - IMAGE_BASE - TEXT_RVA + TEXT_RAW


def sections(image: bytes):
    """[(是否可执行, 节内文件偏移, raw 大小, VirtualAddress)]，按文件顺序。"""
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    count = struct.unpack_from("<H", image, pe + 6)[0]
    optsize = struct.unpack_from("<H", image, pe + 20)[0]
    table = pe + 24 + optsize
    out = []
    for i in range(count):
        off = table + i * 40
        vsize, vaddr, rawsize, rawoff = struct.unpack_from("<IIII", image, off + 8)
        chars = struct.unpack_from("<I", image, off + 36)[0]
        out.append((bool(chars & 0x20000000), rawoff, rawsize, vaddr))
    return out


def off_to_va(image: bytes, offset: int) -> int:
    """文件偏移 -> VA（按节表换算，不假设落在 .text）。"""
    for _exec, rawoff, rawsize, vaddr in sections(image):
        if rawoff <= offset < rawoff + rawsize:
            return IMAGE_BASE + vaddr + (offset - rawoff)
    raise ValueError("文件偏移 0x%X 不在任何节内" % offset)


def va_of(image: bytes, offset: int) -> int:
    return off_to_va(image, offset)


def scan_lead(image: bytes):
    """返回 [(0x9F 立即数文件偏移, 0x1C 立即数文件偏移)]。"""
    lo, hi = TEXT_RAW, TEXT_RAW + TEXT_SIZE
    text = image[lo:hi]
    pairs = []

    # 形状 A/B：cmp r8,81h ; jb ; cmp r8,9Fh ; jbe(short|near)
    for m in re.finditer(rb"[\x3c\x80](?:[\xf8-\xff])?\x81\x72(.)\x3c\x9f", text, re.S):
        at = lo + m.start()
        lead = at + len(m.group(0)) - 1                 # 0x9F 立即数
        pairs.append(lead)
    for m in re.finditer(rb"[\x3c\x80](?:[\xf8-\xff])?\x81\x72(.)\x80[\xf8-\xff]\x9f", text, re.S):
        at = lo + m.start()
        lead = at + len(m.group(0)) - 1
        pairs.append(lead)

    # 每个 0x9F 后面附近必有一个 `lea t,[r8+20h]` + `cmp t,1Ch`
    out = []
    for lead in sorted(set(pairs)):
        window = image[lead:lead + 24]
        # 两种编码：lea t,[r8+20h] + cmp t,1Ch ／ add r8,20h + cmp r8,1Ch
        m = (re.search(rb"\x8d[\x40-\x7f]\x20\x80[\xf8-\xff]\x1c", window)
             or re.search(rb"\x04\x20\x3c(?:[\xf8-\xff])?\x1c", window))
        if not m:
            raise SystemExit("文件 0x%06X 处的前导字节后面找不到 0x1C 上界比较" % lead)
        bound = lead + m.end() - 1                      # 0x1C 立即数
        out.append((lead, bound))
    return out


def scan_prohibit(image: bytes):
    lo, hi = TEXT_RAW, TEXT_RAW + TEXT_SIZE
    hits = []
    for code in PROHIBIT:
        pattern = b"\x66\x3b"                        # 紧跟 16 位比较
        for imm in (code,):
            raw = struct.pack("<I", imm)
            for m in re.finditer(rb"[\xb8-\xbf]" + re.escape(raw) + pattern, image[lo:hi]):
                at = lo + m.start()
                hits.append((at + 1, imm))
    return hits


def scan_charset(image: bytes):
    lo, hi = TEXT_RAW, TEXT_RAW + TEXT_SIZE
    hits = []
    for m in re.finditer(rb"\x6a\x30\x6a\x02.{0,24}?\x6a\x00\x90\x90\x90", image[lo:hi], re.S):
        hits.append(lo + m.start() + len(m.group(0)) - 5)
    return hits


def scan_font(image: bytes):
    name = "ＭＳ ゴシック".encode("cp932")   # 引擎默认字体串
    return [m.start() for m in re.finditer(re.escape(name), image)]


def describe(image: bytes):
    lead = scan_lead(image)
    prohibit = scan_prohibit(image)
    charset = scan_charset(image)
    font = scan_font(image)
    ok = True
    for name, got, want in (("双字节", len(lead), EXPECT_LEAD),
                            ("禁则", len(prohibit), EXPECT_PROHIBIT),
                            ("charset", len(charset), EXPECT_CHARSET),
                            ("默认字体串", len(font), EXPECT_FONT)):
        flag = "OK" if got == want else "MISMATCH"
        if got != want:
            ok = False
        print("%-10s 期望 %2d 实际 %2d  %s" % (name, want, got, flag))
    return ok, lead, prohibit, charset, font


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True)
    ap.add_argument("--check", action="store_true", help="只核对条数")
    args = ap.parse_args()

    with open(args.input, "rb") as fh:
        image = fh.read()
    ok, lead, prohibit, charset, font = describe(image)
    if args.check:
        return 0 if ok else 1
    for a, b in lead:
        print("lead   文件 0x%06X VA 0x%08X  %s | bound 文件 0x%06X VA 0x%08X"
              % (a, va_of(image, a), image[a - 1:a + 1].hex(), b, va_of(image, b)))
    for at, imm in prohibit:
        print("prohibit 文件 0x%06X VA 0x%08X  %04X -> %04X"
              % (at, va_of(image, at), imm, PROHIBIT[imm]))
    for at in charset:
        print("charset  文件 0x%06X VA 0x%08X" % (at, va_of(image, at)))
    for at in font:
        print("font     文件 0x%06X VA 0x%08X" % (at, va_of(image, at)))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
