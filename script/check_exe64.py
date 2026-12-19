"""x64 产物的离线闸（与 check_exe.py 同判据，PE32+ 版）。

用法：
    python script/check_exe64.py --original <原生 cmvs64.exe> --patched patch/cmvs64.exe \\
        --info tmp/build/exe_payload64.bin.info
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import build_exe64 as B


def pe_info(image):
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    machine, nsec = struct.unpack_from("<HH", image, pe + 4)
    optsize = struct.unpack_from("<H", image, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", image, opt)[0]
    image_base = struct.unpack_from("<Q", image, opt + 24)[0]
    entry = struct.unpack_from("<I", image, opt + 16)[0]
    checksum = struct.unpack_from("<I", image, opt + 64)[0]
    dllchar = struct.unpack_from("<H", image, opt + 70)[0]
    salign, falign = struct.unpack_from("<II", image, opt + 32)
    size_image = struct.unpack_from("<I", image, opt + 56)[0]
    table = opt + optsize
    secs = []
    for i in range(nsec):
        off = table + i * 40
        name = image[off:off + 8].rstrip(b"\0").decode("latin1")
        vs, va, rs, ra = struct.unpack_from("<4I", image, off + 8)
        ch = struct.unpack_from("<I", image, off + 36)[0]
        secs.append(dict(name=name, vsize=vs, vaddr=va, rawsize=rs, rawoff=ra, chars=ch))
    return dict(pe=pe, opt=opt, optsize=optsize, machine=machine, nsec=nsec, magic=magic,
                image_base=image_base, entry=entry, checksum=checksum, dllchar=dllchar,
                salign=salign, falign=falign, size_image=size_image, sections=secs)


def import_map(image):
    info = pe_info(image)
    rva, _ = struct.unpack_from("<II", image, info["opt"] + 112 + 8)
    if not rva:
        return set()
    def off_of(r):
        for s in info["sections"]:
            if s["vaddr"] <= r < s["vaddr"] + max(s["vsize"], s["rawsize"]):
                return s["rawoff"] + (r - s["vaddr"])
        raise ValueError(r)
    def cstr(r):
        o = off_of(r); e = image.index(b"\0", o); return image[o:e].decode("latin1")
    out = set()
    o = off_of(rva)
    while True:
        ilt, ts, fc, nm, iat = struct.unpack_from("<5I", image, o)
        if not nm:
            break
        dll = cstr(nm).lower()
        cur = off_of(ilt or iat)
        while True:
            v = struct.unpack_from("<Q", image, cur)[0]
            if not v:
                break
            out.add((dll, cstr(v & 0x7FFFFFFF) if not v & 0x8000000000000000 else "ord%d" % (v & 0xFFFF)))
            cur += 8
        o += 20
    return out


def checksum(image):
    clone = bytearray(image)
    opt = pe_info(image)["opt"]
    struct.pack_into("<I", clone, opt + 64, 0)
    total = 0
    n = len(clone)
    for i in range(0, n - n % 2, 2):
        total += struct.unpack_from("<H", clone, i)[0]
        total = (total & 0xFFFF) + (total >> 16)
    if n % 2:
        total += clone[-1]
        total = (total & 0xFFFF) + (total >> 16)
    total = (total & 0xFFFF) + (total >> 16)
    return (total + n) & 0xFFFFFFFF


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--original", required=True)
    ap.add_argument("--patched", required=True)
    ap.add_argument("--info", default=None)
    args = ap.parse_args()
    original = open(args.original, "rb").read()
    patched = open(args.patched, "rb").read()
    problems = []
    src, dst = pe_info(original), pe_info(patched)
    if dst["magic"] != 0x20B or dst["machine"] != 0x8664:
        problems.append("产物不是 PE32+/AMD64（magic=%#x machine=%#x）" % (dst["magic"], dst["machine"]))
    if dst["image_base"] != 0x140000000:
        problems.append("ImageBase 不是 0x140000000：%#x" % dst["image_base"])
    if dst["dllchar"] & 0x40:
        problems.append("产物带 DYNAMIC_BASE")
    if dst["nsec"] != src["nsec"] + 1:
        problems.append("节数 %d 期望 %d" % (dst["nsec"], src["nsec"] + 1))
    last = dst["sections"][-1]
    if last["name"] != ".ccpt":
        problems.append("最后一节 %r" % last["name"])
    if not last["chars"] & 0x80000000 or not last["chars"] & 0x20000000:
        problems.append(".ccpt 不可写或不可执行")
    if not (last["vaddr"] <= dst["entry"] < last["vaddr"] + last["vsize"]):
        problems.append("入口 0x%X 不在 .ccpt" % dst["entry"])
    if import_map(original) != import_map(patched):
        problems.append("导入表变了")
    patches = B.build_patch_list(original)
    B.verify(original, patches)
    for va, old, new, note in patches:
        off = B.rva_to_offset(patched, va - 0x140000000)
        if patched[off:off + len(new)] != new:
            problems.append("0x%X 产物字节不符（%s）" % (va, note))
    # 越界改写检查
    allowed = set()
    for va, old, new, note in patches:
        off = B.rva_to_offset(original, va - 0x140000000)
        allowed.update(range(off, off + len(new)))
    tail = last["rawoff"]
    headers_end = src["sections"][0]["rawoff"]
    extra = [i for i in range(headers_end, tail)
             if original[i] != patched[i] and i not in allowed]
    if extra:
        problems.append("补丁点外有 %d 字节差异（首个 0x%X）" % (len(extra), extra[0]))
    if dst["checksum"] != checksum(patched):
        problems.append("CheckSum 不符")
    if args.info and os.path.isfile(args.info):
        info = json.load(open(args.info, encoding="utf-8"))
        if info.get("bss_size"):
            end = info["bss_start"] + info["bss_size"]
            sec_end = 0x140000000 + last["vaddr"] + last["vsize"]
            if end > sec_end:
                problems.append(".bss 末 0x%X 超出 .ccpt 末 0x%X" % (end, sec_end))
            else:
                print(".bss 0x%X..0x%X 被 .ccpt 覆盖" % (info["bss_start"], end))
    print("原生 %d 字节 / 产物 %d 字节；补丁点 %d 处；新节 @0x%X，入口 0x%X"
          % (len(original), len(patched), len(patches), last["vaddr"], dst["entry"]))
    print("产物 sha256 %s" % hashlib.sha256(patched).hexdigest())
    if problems:
        print("失败 %d 项：" % len(problems))
        for p in problems:
            print("  -", p)
        return 1
    print("全部判据通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
