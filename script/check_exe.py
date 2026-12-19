"""补丁后 exe 的离线闸：结构、导入表、补丁点、无越界改动、CheckSum、.bss 覆盖。

与 `script/scan_patches.py`（对**原生** exe 扫点）互补：这里校验**产物**。

判据：
  1. PE32 / i386 / ImageBase 0x400000 / 固定基址（无 DYNAMIC_BASE）
  2. 节数比原生多 1，最后一节是 `.ccpt`，可写可执行，且 `AddressOfEntryPoint` 落在其中
  3. 导入表与原生**逐项相同**（我们不新增/删除导入）
  4. 118 处补丁点在产物里等于目标字节；原生 exe 里则等于期望字节
  5. 除补丁点与追加节之外，没有任何字节差异（无越界改写）
  6. OptionalHeader.CheckSum 与重算值一致
  7. `.bss` 的地址范围被 `.ccpt` 覆盖且节可写（否则首次写 static 即 AV）

用法：
    python script/check_exe.py --original <原生 cmvs32.exe> --patched patch/cmvs32.exe \\
        --info tmp/build/exe_payload.bin.info
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_exe  # noqa: E402
import scan_patches as scan  # noqa: E402


def pe_info(image: bytes):
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    machine, nsections = struct.unpack_from("<HH", image, pe + 4)
    optsize = struct.unpack_from("<H", image, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", image, opt)[0]
    image_base = struct.unpack_from("<I", image, opt + 28)[0]
    entry = struct.unpack_from("<I", image, opt + 16)[0]
    checksum = struct.unpack_from("<I", image, opt + 64)[0]
    dllchar = struct.unpack_from("<H", image, opt + 70)[0]
    section_align = struct.unpack_from("<I", image, opt + 32)[0]
    size_of_image = struct.unpack_from("<I", image, opt + 56)[0]
    table = opt + optsize
    sections = []
    for i in range(nsections):
        off = table + i * 40
        name = image[off:off + 8].rstrip(b"\0").decode("latin1")
        vsize, vaddr, rawsize, rawoff = struct.unpack_from("<IIII", image, off + 8)
        chars = struct.unpack_from("<I", image, off + 36)[0]
        sections.append(dict(name=name, vsize=vsize, vaddr=vaddr, rawsize=rawsize,
                             rawoff=rawoff, chars=chars))
    return dict(pe=pe, machine=machine, nsections=nsections, opt=opt, magic=magic,
                image_base=image_base, entry=entry, checksum=checksum, dllchar=dllchar,
                section_align=section_align, size_of_image=size_of_image, sections=sections)


def import_map(image: bytes):
    """{(dll 小写, 函数名)}，用来确认导入表没被动过。"""
    info = pe_info(image)
    opt = info["opt"]
    dir_rva, dir_size = struct.unpack_from("<II", image, opt + 96 + 8)
    if not dir_rva:
        return set()

    def off_of(rva):
        for sec in info["sections"]:
            if sec["vaddr"] <= rva < sec["vaddr"] + max(sec["vsize"], sec["rawsize"]):
                return sec["rawoff"] + (rva - sec["vaddr"])
        raise ValueError("RVA 0x%X 不在任何节内" % rva)

    def read_str(rva):
        off = off_of(rva)
        end = image.index(b"\0", off)
        return image[off:end].decode("latin1")

    out = set()
    off = off_of(dir_rva)
    while True:
        ilt, ts, fwd, name, iat = struct.unpack_from("<IIIII", image, off)
        if name == 0:
            break
        dll = read_str(name).lower()
        cursor = off_of(ilt or iat)
        while True:
            value = struct.unpack_from("<I", image, cursor)[0]
            if value == 0:
                break
            out.add((dll, read_str(value + 2) if not value & 0x80000000
                     else "#%d" % (value & 0xFFFF)))
            cursor += 4
        off += 20
    return out


def compute_checksum(image: bytes) -> int:
    clone = bytearray(image)
    struct.pack_into("<I", clone, pe_info(image)["opt"] + 64, 0)
    total = 0
    length = len(clone)
    for index in range(0, length - (length % 2), 2):
        total += struct.unpack_from("<H", clone, index)[0]
        total = (total & 0xFFFF) + (total >> 16)
    if length % 2:
        total += clone[length - 1]
        total = (total & 0xFFFF) + (total >> 16)
    total = (total & 0xFFFF) + (total >> 16)
    return (total + length) & 0xFFFFFFFF


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--original", required=True)
    ap.add_argument("--patched", required=True)
    ap.add_argument("--info", default=None, help="exe/build.sh 产出的 .info")
    args = ap.parse_args()

    original = open(args.original, "rb").read()
    patched = open(args.patched, "rb").read()
    problems = []

    src, dst = pe_info(original), pe_info(patched)
    if dst["magic"] != 0x10B:
        problems.append("产物不是 PE32")
    if dst["machine"] != 0x14C:
        problems.append("machine 不是 i386：0x%X" % dst["machine"])
    if dst["image_base"] != 0x400000:
        problems.append("ImageBase 不是 0x400000：0x%X" % dst["image_base"])
    if dst["dllchar"] & 0x40:
        problems.append("产物带 DYNAMIC_BASE，新节的绝对地址假设失效")

    if dst["nsections"] != src["nsections"] + 1:
        problems.append("节数 %d，期望 %d" % (dst["nsections"], src["nsections"] + 1))
    last = dst["sections"][-1]
    if last["name"] != ".ccpt":
        problems.append("最后一节叫 %r，期望 .ccpt" % last["name"])
    if not last["chars"] & 0x80000000:
        problems.append(".ccpt 不可写（static 缓冲写入会 AV）")
    if not last["chars"] & 0x20000000:
        problems.append(".ccpt 不可执行")
    if not (last["vaddr"] <= dst["entry"] < last["vaddr"] + last["vsize"]):
        problems.append("入口点 0x%X 不在 .ccpt 里" % dst["entry"])

    if import_map(original) != import_map(patched):
        problems.append("导入表与原生不一致")

    patches = build_exe.build_patch_list(original)
    build_exe.verify(original, patches)
    for address, expect, replace, note in patches:
        offset = build_exe.rva_to_offset(patched, address - 0x400000)
        actual = patched[offset:offset + len(replace)]
        if actual != replace:
            problems.append("产物 0x%06X 是 %s，期望 %s（%s）"
                            % (address, actual.hex(" "), replace.hex(" "), note))

    # GBK 字面量回读校验：.rdata SJIS->GBK 的补丁点，产物的字节必须能
    # 按 GBK 解回预期文本（而不是只做字节相等比较）
    for address, _expect, replace, note in patches:
        if not note.startswith(".rdata SJIS->GBK"):
            continue
        offset = build_exe.rva_to_offset(patched, address - 0x400000)
        raw = patched[offset:offset + len(replace)]
        text_bytes = raw.split(b"\x00", 1)[0]
        try:
            text = text_bytes.decode("gbk")
        except UnicodeDecodeError as error:
            problems.append("0x%06X GBK 回读失败（%s）" % (address, error))
            continue
        if not text:
            problems.append("0x%06X GBK 回读为空" % address)

    # 越界改动：把补丁点后的原生字节与产物逐字节比，允许的差异只有补丁点
    allowed = set()
    for address, _expect, replace, _note in patches:
        offset = build_exe.rva_to_offset(original, address - 0x400000)
        allowed.update(range(offset, offset + len(replace)))
    # 头部（CheckSum / SizeOfImage / 节表 / 入口 / 证书目录）本就该变，单独放行；
    # 这里只抓「节内容里的越界改写」。
    tail = dst["sections"][-1]["rawoff"]
    headers_end = dst["sections"][0]["rawoff"]
    extra = [i for i in range(headers_end, min(len(original), len(patched)))
             if original[i] != patched[i] and i not in allowed]
    if extra:
        problems.append("补丁点之外还有 %d 字节差异，首个 0x%X" % (len(extra), extra[0]))
    if len(patched) < tail:
        problems.append("产物长度 %d 小于新节偏移 %d" % (len(patched), tail))

    if dst["checksum"] != compute_checksum(patched):
        problems.append("CheckSum 0x%X 与重算值 0x%X 不符"
                        % (dst["checksum"], compute_checksum(patched)))

    if args.info and os.path.isfile(args.info):
        info = json.load(open(args.info, encoding="utf-8"))
        if info.get("bss_size"):
            bss_end = info["bss_start"] + info["bss_size"]
            section_end = 0x400000 + last["vaddr"] + last["vsize"]
            if bss_end > section_end:
                problems.append(".bss 末 0x%X 超出 .ccpt 末 0x%X" % (bss_end, section_end))
            else:
                print(".bss 0x%X..0x%X 被 .ccpt 覆盖" % (info["bss_start"], bss_end))

    print("原生 %d 字节 / 产物 %d 字节；补丁点 %d 处；新节 @0x%X，入口 0x%X"
          % (len(original), len(patched), len(patches), last["vaddr"], dst["entry"]))
    print("产物 sha256 %s" % hashlib.sha256(patched).hexdigest())
    if problems:
        print("失败 %d 项：" % len(problems))
        for item in problems:
            print("  - %s" % item)
        return 1
    print("全部判据通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
