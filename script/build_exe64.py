"""从原生 cmvs64.exe（Steam x64）产出打过全量补丁的 native x64 exe。

与 32 位 `script/build_exe.py` 同构：构建期等长改写 + 追加 `.ccpt` 节（字体注册，
x64 版机器码见 `exe/section64.c`、`exe/build64.sh`）。

x64 版补丁点（地址不同、模式按 x64 重扫；数据表复用 build_exe 的 STRING_GBK /
DIALOG_STRINGS，并在 64 位镜像里按同一规则重新定位）：
  - 双字节判定 8 对：`cmp cl/r8b,0x9F` -> 0xFE，配对 `cmp al/cl,0x1C` -> 0x1E
  - 标点禁则 30 处：`mov r32, 0x8141/8142/8176/8178`（9+7+7+7）-> GBK A1A2/A1A3/A1B9/A1BB
  - CreateFontA charset 4 处：`mov dword [rsp+0x40], 0`（iCharSet）-> 0x86
  - 默认字体串 `ＭＳ ゴシック` 4 处 -> GBK 思源黑体
  - 标题分隔符 `81 40`（VA 0x1400D8E20）-> A1 A1
  - 字体对话框标题 `フォントの選択` -> GBK 选择字体
  - 字体对话框枚举回调 FIXED_PITCH 过滤 NOP（VA 0x14008AE46，a8 01 74 df -> 90×4）
  - `.rdata` SJIS 字面量 42 条 -> GBK（STRING_GBK）
  - `.rsrc` RT_DIALOG UTF-16 33 处 -> 中文（DIALOG_STRINGS）

用法：
    python script/build_exe64.py --input <原生 cmvs64.exe> \\
        --payload tmp/build/exe_payload64.bin --out patch/cmvs64.exe
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_exe as B32  # noqa: E402

EXPECTED_SHA256 = "927b080526f46bbc16c8dca8b1013a209a12e7a9d621780c0e72fde3d011117f"
IMAGE_BASE = 0x140000000
PE32PLUS_MAGIC = 0x20B
SJIS_FACE = "ＭＳ ゴシック".encode("cp932")
GBK_FACE = "思源黑体".encode("gbk")
PROHIBIT = {0x8141: 0xA1A2, 0x8142: 0xA1A3, 0x8176: 0xA1B9, 0x8178: 0xA1BB}
# 函数内字体对话框枚举回调的 pitch 过滤（与 32 位 0x47B3F4 对应）
# x64 标点禁则常量（`mov r32, imm32`，地址由 objdump 反汇编核出，30 处：
# 8141×9、8142×7、8176×7、8178×7；包含 41 be/bf/bc 与 b8 两种寄存器编码）
PROHIBIT_SITES = [
    (0x14002DCCD, "41be41810000", 0x8141),
    (0x14002DD54, "b842810000", 0x8142),
    (0x14002DD5E, "b876810000", 0x8176),
    (0x14002DD68, "b878810000", 0x8178),
    (0x14002DE90, "41be41810000", 0x8141),
    (0x14002E01A, "41bf41810000", 0x8141),
    (0x14002E0B5, "b842810000", 0x8142),
    (0x14002E0BF, "b876810000", 0x8176),
    (0x14002E0C9, "b878810000", 0x8178),
    (0x14002E3AB, "b842810000", 0x8142),
    (0x14002E3B5, "b876810000", 0x8176),
    (0x14002E3BF, "b878810000", 0x8178),
    (0x140058880, "41bf41810000", 0x8141),
    (0x1400588F8, "b842810000", 0x8142),
    (0x140058902, "b876810000", 0x8176),
    (0x14005890C, "b878810000", 0x8178),
    (0x140058A05, "41bf41810000", 0x8141),
    (0x140058C57, "41bc41810000", 0x8141),
    (0x140058CD6, "b842810000", 0x8142),
    (0x140058CE0, "b876810000", 0x8176),
    (0x140058CEA, "b878810000", 0x8178),
    (0x140058EAF, "b841810000", 0x8141),
    (0x140058EB9, "b842810000", 0x8142),
    (0x140058EC3, "b876810000", 0x8176),
    (0x140058ECD, "b878810000", 0x8178),
    (0x140058F7B, "41bc41810000", 0x8141),
    (0x1400591C3, "b841810000", 0x8141),
    (0x1400591CD, "b842810000", 0x8142),
    (0x1400591D7, "b876810000", 0x8176),
    (0x1400591E1, "b878810000", 0x8178),
]


PITCH_FILTER_VA = 0x14008AE46
PITCH_FILTER_OLD = bytes.fromhex("a8 01 74 df")
SEPARATOR_VA = 0x1400D8E20
SEPARATOR_OLD = bytes.fromhex("81 40")


def pe_parts(image: bytes):
    if image[:2] != b"MZ":
        raise ValueError("不是 PE")
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    if image[pe:pe + 4] != b"PE\0\0":
        raise ValueError("PE 签名不符")
    nsec = struct.unpack_from("<H", image, pe + 6)[0]
    optsize = struct.unpack_from("<H", image, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", image, opt)[0]
    table = opt + optsize
    secs = []
    for i in range(nsec):
        off = table + i * 40
        name = image[off:off + 8].rstrip(b"\0").decode("latin1")
        vs, va, rs, ra = struct.unpack_from("<4I", image, off + 8)
        secs.append(dict(name=name, vsize=vs, vaddr=va, rawsize=rs, rawoff=ra))
    return pe, opt, magic, secs


def sec_bytes(image, name):
    _, _, _, secs = pe_parts(image)
    for s in secs:
        if s["name"] == name:
            return s, image[s["rawoff"]:s["rawoff"] + s["rawsize"]]
    raise ValueError("找不到节 %s" % name)


def offset_to_rva(image, offset):
    _, _, _, secs = pe_parts(image)
    for s in secs:
        if s["rawoff"] <= offset < s["rawoff"] + s["rawsize"]:
            return s["vaddr"] + (offset - s["rawoff"])
    raise ValueError("offset 0x%X 不在节内" % offset)


def rva_to_offset(image, rva):
    _, _, _, secs = pe_parts(image)
    for s in secs:
        if s["vaddr"] <= rva < s["vaddr"] + max(s["vsize"], s["rawsize"]):
            return s["rawoff"] + (rva - s["vaddr"])
    raise ValueError("RVA 0x%X 不在节内" % rva)


def probe_section_rva(image):
    pe, opt, magic, secs = pe_parts(image)
    align = struct.unpack_from("<I", image, opt + 32)[0]
    last = secs[-1]
    span = last["vaddr"] + max(last["vsize"], last["rawsize"])
    return (span + align - 1) // align * align


def build_patch_list(original):
    patches = []

    # ---- .rdata SJIS -> GBK（42 条，复用 32 位表）----
    sec, rd = sec_bytes(original, ".rdata")
    rlo = sec["rawoff"]
    for sjis, zh in B32.STRING_GBK:
        ob = sjis.encode("cp932")
        nb = zh.encode("gbk")
        if len(nb) > len(ob):
            raise SystemExit("SJIS 译文更长：%r" % sjis)
        hits = []
        at = 0
        while True:
            pos = rd.find(ob, at)
            if pos < 0:
                break
            at = pos + 1
            if pos > 0 and rd[pos - 1] != 0:
                continue
            if pos + len(ob) >= len(rd) or rd[pos + len(ob)] != 0:
                continue
            hits.append(pos)
        if len(hits) != 1:
            raise SystemExit("SJIS 字面量 %r 在 x64 .rdata 命中 %d 处" % (sjis, len(hits)))
        old_slot = ob + b"\0"
        new_slot = nb + b"\0" * (len(old_slot) - len(nb))
        patches.append((IMAGE_BASE + offset_to_rva(original, rlo + hits[0]), old_slot, new_slot,
                        ".rdata SJIS->GBK %s -> %s" % (sjis, zh)))

    # ---- .rsrc RT_DIALOG UTF-16（33 处，复用表）----
    sec, rs = sec_bytes(original, ".rsrc")
    rlo = sec["rawoff"]
    for old, new in B32.DIALOG_STRINGS:
        if len(new) > len(old):
            raise SystemExit("对话框译文更长：%r" % old)
        new = new + "\u3000" * (len(old) - len(new))
        ob = old.encode("utf-16le")
        nb = new.encode("utf-16le")
        at = 0
        n = 0
        while True:
            pos = rs.find(ob, at)
            if pos < 0:
                break
            at = pos + len(ob)
            if pos % 2 or pos + len(ob) + 2 > len(rs):
                continue
            if rs[pos + len(ob):pos + len(ob) + 2] != b"\x00\x00":
                continue
            if old == "Dialog" and n >= 1:
                n += 1
                continue
            patches.append((IMAGE_BASE + offset_to_rva(original, rlo + pos), ob, nb,
                            "对话框文字 %s -> %s" % (old, new)))
            n += 1
        if n == 0:
            raise SystemExit("对话框原文没找到：%r" % old)

    # ---- 默认字体串 4 处 ----
    font_hits = [m.start() for m in re.finditer(re.escape(SJIS_FACE), original)]
    if len(font_hits) != 4:
        raise SystemExit("默认字体串命中 %d 处（期望 4）" % len(font_hits))
    for off in font_hits:
        new = GBK_FACE.ljust(len(SJIS_FACE), b"\0")
        patches.append((IMAGE_BASE + offset_to_rva(original, off), SJIS_FACE, new,
                        "默认字体串 ＭＳ ゴシック -> 思源黑体"))

    # ---- 字体对话框标题 ----
    title = "フォントの選択".encode("cp932")
    thits = [m.start() for m in re.finditer(re.escape(title), original)]
    if len(thits) != 1:
        raise SystemExit("フォントの選択 命中 %d 处" % len(thits))
    off = thits[0]
    if original[off + len(title):off + len(title) + 2] != b"\0\0":
        raise SystemExit("フォントの選択 尾部不是 NUL")
    patches.append((IMAGE_BASE + offset_to_rva(original, off), title,
                    "选择字体".encode("gbk") + b"\0" * (len(title) - 8),
                    "字体对话框标题 フォントの選択 -> 选择字体"))

    # ---- 标题分隔符 ----
    so = rva_to_offset(original, SEPARATOR_VA - IMAGE_BASE)
    patches.append((SEPARATOR_VA, SEPARATOR_OLD, b"\xa1\xa1",
                    "标题分隔符 0x8140 -> A1A1"))

    # ---- 字体对话框 pitch 过滤 ----
    po = rva_to_offset(original, PITCH_FILTER_VA - IMAGE_BASE)
    if original[po:po + 4] != PITCH_FILTER_OLD:
        raise SystemExit("pitch 过滤点字节不符")
    patches.append((PITCH_FILTER_VA, PITCH_FILTER_OLD, b"\x90\x90\x90\x90",
                    "字体对话框：去掉 FIXED_PITCH 过滤"))

    # ---- 双字节判定 8 对 ----
    sec, text = sec_bytes(original, ".text")
    tlo = sec["rawoff"]
    lead_count = 0
    for m in re.finditer(rb"(?:\x80\xf9|\x41\x80\xf8)\x9f", text):
        lead = m.start() + len(m.group(0)) - 1
        win = text[lead + 1:lead + 40]
        m2 = re.search(rb"(?:\x3c|\x80\xf9)\x1c", win)
        if not m2:
            raise SystemExit("x64 lead 0x9F 后找不到 0x1C 比较")
        bound = lead + 1 + m2.start() + len(m2.group(0)) - 1
        patches.append((IMAGE_BASE + offset_to_rva(original, tlo + lead), b"\x9f", b"\xfe",
                        "双字节判定前导 0x9F -> 0xFE"))
        patches.append((IMAGE_BASE + offset_to_rva(original, tlo + bound), b"\x1c", b"\x1e",
                        "双字节判定上界 0x1C -> 0x1E"))
        lead_count += 1
    if lead_count != 8:
        raise SystemExit("x64 lead 点数 %d（期望 8）" % lead_count)

    # ---- 标点禁则 30 处（固定地址表，逐点字节校验）----
    for va, hexbytes, imm in PROHIBIT_SITES:
        old = bytes.fromhex(hexbytes)
        new = old[:-4] + struct.pack("<I", PROHIBIT[imm])
        patches.append((va, old, new, "标点禁则 %04X -> %04X" % (imm, PROHIBIT[imm])))

    # ---- CreateFontA charset 4 处 ----
    iat_cf = None
    # 从导入表取 CreateFontA 的 IAT 槽（x64 import thunk 是 8 字节）
    pe, opt, magic, secs = pe_parts(original)
    ddir = opt + (112 if magic == PE32PLUS_MAGIC else 96)
    irva, _ = struct.unpack_from("<II", original, ddir + 8)
    def _r2o(rva):
        for s in secs:
            if s["vaddr"] <= rva < s["vaddr"] + max(s["vsize"], s["rawsize"]):
                return s["rawoff"] + (rva - s["vaddr"])
        raise ValueError(rva)
    io = _r2o(irva)
    while True:
        ilt, ts, fc, nm, iatrva = struct.unpack_from("<5I", original, io)
        if not nm:
            break
        t = _r2o(ilt or iatrva)
        k = 0
        while True:
            v = struct.unpack_from("<Q", original, t)[0]
            if v == 0:
                break
            if not v & 0x8000000000000000:
                nn = _r2o(v & 0x7fffffff) + 2
                fn = original[nn:original.find(b"\0", nn)].decode("latin1")
                if fn == "CreateFontA":
                    iat_cf = IMAGE_BASE + iatrva + k * 8
            t += 8
            k += 1
        io += 20
    if iat_cf is None:
        raise SystemExit("x64 导入表里找不到 CreateFontA")
    cf_count = 0
    for m in re.finditer(re.escape(bytes.fromhex("c744244000000000")), text):
        pos = m.start()
        # 后面紧跟的 call [rip+..] 必须指向 CreateFontA
        ok = False
        for cm in re.finditer(rb"\xff\x15(.{4})", text[pos:pos + 80]):
            disp = struct.unpack_from("<i", cm.group(1), 0)[0]
            tgt = IMAGE_BASE + 0x1000 + pos + cm.start() + 6 + disp
            if tgt == iat_cf:
                ok = True
        if not ok:
            continue
        va = IMAGE_BASE + offset_to_rva(original, tlo + pos + 4)
        patches.append((va, b"\x00", b"\x86", "CreateFontA charset 0 -> 0x86（GB2312）"))
        cf_count += 1
    if cf_count != 4:
        raise SystemExit("CreateFontA charset 点数 %d（期望 4）" % cf_count)

    # 重复/重叠检查
    seen = {}
    for va, old, new, note in patches:
        if len(old) != len(new):
            raise SystemExit("补丁点长度不一致 0x%X %s" % (va, note))
        o = rva_to_offset(original, va - IMAGE_BASE)
        hi = o + len(old)
        if (o, hi) in seen:
            raise SystemExit("补丁点重叠 0x%X %s / %s" % (va, note, seen[(o, hi)]))
        seen[(o, hi)] = note
    return patches


def verify(image, patches):
    problems = []
    for va, expect, replace, note in patches:
        try:
            off = rva_to_offset(image, va - IMAGE_BASE)
        except ValueError as exc:
            problems.append("0x%X %s" % (va, exc))
            continue
        actual = image[off:off + len(expect)]
        if actual != expect:
            problems.append("0x%X 期望 %s 实际 %s（%s）"
                            % (va, expect.hex(" "), actual.hex(" "), note))
    if problems:
        raise SystemExit("补丁点校验失败 %d 处：\n  %s" % (len(problems), "\n  ".join(problems[:10])))


def apply(image, patches):
    for va, _expect, replace, _note in patches:
        off = rva_to_offset(image, va - IMAGE_BASE)
        image[off:off + len(replace)] = replace


def patch_checksum(image):
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    opt = pe + 24
    struct.pack_into("<I", image, opt + 64, 0)
    total = 0
    length = len(image)
    for i in range(0, length - (length % 2), 2):
        total += struct.unpack_from("<H", image, i)[0]
        total = (total & 0xFFFF) + (total >> 16)
    if length % 2:
        total += image[length - 1]
        total = (total & 0xFFFF) + (total >> 16)
    total = (total & 0xFFFF) + (total >> 16)
    struct.pack_into("<I", image, opt + 64, (total + length) & 0xFFFFFFFF)


def append_section(image, payload, entry_offset):
    pe, opt, magic, secs = pe_parts(image)
    if magic != PE32PLUS_MAGIC:
        raise SystemExit("不是 PE32+")
    nsec = struct.unpack_from("<H", image, pe + 6)[0]
    optsize = struct.unpack_from("<H", image, pe + 20)[0]
    table = opt + optsize
    soh = struct.unpack_from("<I", image, opt + 60)[0]
    if table + nsec * 40 + 40 > soh:
        raise SystemExit("节表空间不足")
    salign, falign = struct.unpack_from("<II", image, opt + 32)
    soimage = struct.unpack_from("<I", image, opt + 56)[0]
    new_va = probe_section_rva(image)
    new_raw = (len(image) + falign - 1) // falign * falign
    new_rawsize = (len(payload) + falign - 1) // falign * falign
    image.extend(b"\0" * (new_raw - len(image)))
    image.extend(payload)
    image.extend(b"\0" * (new_rawsize - len(payload)))
    flags = 0x00000020 | 0x20000000 | 0x40000000 | 0x80000000
    struct.pack_into("<8sIIIIIIHHI", image, table + nsec * 40,
                     b".ccpt".ljust(8, b"\0"), len(payload), new_va, new_rawsize,
                     new_raw, 0, 0, 0, 0, flags)
    struct.pack_into("<H", image, pe + 6, nsec + 1)
    struct.pack_into("<I", image, opt + 56, max(soimage, ((new_va + len(payload) + salign - 1) // salign * salign)))
    struct.pack_into("<I", image, opt + 4, struct.unpack_from("<I", image, opt + 4)[0] + new_rawsize)
    struct.pack_into("<I", image, opt + 16, new_va + entry_offset)
    return new_va


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, help="原生 cmvs64.exe")
    ap.add_argument("--payload", help="x64 .ccpt 机器码（exe/build64.sh 产物）")
    ap.add_argument("--out", help="输出 exe")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    original = open(args.input, "rb").read()
    if args.probe:
        print("probe 0x%x" % probe_section_rva(original))
        return 0
    if hashlib.sha256(original).hexdigest() != EXPECTED_SHA256 and not args.force:
        print("原生 cmvs64.exe SHA-256 不符（需重新核对补丁点）", file=sys.stderr)
        return 1
    patches = build_patch_list(original)
    if args.report:
        for va, old, new, note in patches:
            print("0x%X %-28s -> %-28s %s" % (va, old.hex(" ")[:40], new.hex(" ")[:40], note))
        print("共 %d 处" % len(patches))
        return 0
    if not args.payload or not args.out:
        print("需要 --payload 与 --out", file=sys.stderr)
        return 2
    payload = open(args.payload, "rb").read()
    info_path = args.payload + ".info"
    if not os.path.isfile(info_path):
        print("缺少链接信息 %s（先跑 exe/build64.sh）" % info_path, file=sys.stderr)
        return 1
    info = json.load(open(info_path, encoding="utf-8"))
    entry_offset = info["entry_offset"]
    if info.get("bss_size"):
        bss_end = info["bss_start"] + info["bss_size"]
        if bss_end > IMAGE_BASE + probe_section_rva(original) + info["payload_size"]:
            print(".bss 超出载荷范围", file=sys.stderr)
            return 1
    verify(original, patches)
    image = bytearray(original)
    apply(image, patches)
    # 清证书目录（PE32+ data dir index 4：opt+112+4*8）
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    opt = pe + 24
    cva, csz = struct.unpack_from("<II", image, opt + 112 + 4 * 8)
    cleaned = 1 if (cva or csz) else 0
    if cleaned:
        struct.pack_into("<II", image, opt + 112 + 4 * 8, 0, 0)
    new_rva = probe_section_rva(original)
    appended = append_section(image, payload, entry_offset)
    if appended != new_rva:
        raise SystemExit("新节 RVA 不一致")
    patch_checksum(image)
    open(args.out, "wb").write(bytes(image))
    print("原生 %d 字节 -> 补丁 %d 字节" % (len(original), len(image)))
    print("补丁点 %d 处；新节 RVA 0x%X（%d 字节）；入口 +0x%X"
          % (len(patches), new_rva, len(payload), entry_offset))
    print("清证书目录 %d 项；CheckSum 已重算" % cleaned)
    print("输出 %s\nsha256 %s" % (args.out, hashlib.sha256(bytes(image)).hexdigest()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
