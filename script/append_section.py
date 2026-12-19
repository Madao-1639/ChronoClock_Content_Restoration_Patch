"""算出「在 PE 末尾追加一节」时新节将占用的 RVA 与文件偏移。

用途只有一处：`exe/build.sh` 需要这个 RVA 来给 `ld` 指定 `--image-base`，
让载荷的 `.text` 恰好落在新节的起始地址（载荷是位置相关的，代码里对 IAT
槽位的绝对引用在链接期就要定死）。

真正的追加动作在 `script/build_exe.py` 的 `append_section()` 里——那里同时要
改 `AddressOfEntryPoint`、`SizeOfImage`、`SizeOfCode` 并处理证书目录，比这里
单纯挪一节复杂，所以不在这里重复一份实现。

用法：
    python script/append_section.py --input <原生 cmvs32.exe> --probe
    -> "probe 0x1fd000 10016"

为什么 exe 可以「位置相关」：`cmvs32.exe` 没有 `.reloc`、`DllCharacteristics`
不含 `DYNAMIC_BASE`（= `0x8100`）、固定 `ImageBase 0x400000`，所以链接期算好的
绝对地址在运行期无需重定位。
"""
from __future__ import annotations

import argparse
import struct
import sys

PE32_MAGIC = 0x10B


def align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def describe(image: bytes) -> tuple[int, int]:
    """返回 (新节 RVA, 新节文件偏移)。"""
    if image[:2] != b"MZ":
        raise ValueError("不是 PE 文件")
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    if image[pe:pe + 4] != b"PE\0\0":
        raise ValueError("PE 签名不符")
    nsections = struct.unpack_from("<H", image, pe + 6)[0]
    opt_size = struct.unpack_from("<H", image, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from("<H", image, opt)[0]
    if magic not in (PE32_MAGIC, 0x20B):
        raise ValueError("不是 PE32 / PE32+")
    section_align, file_align = struct.unpack_from("<II", image, opt + 32)
    size_of_headers = struct.unpack_from("<I", image, opt + 60)[0]

    table = opt + opt_size
    if table + nsections * 40 + 40 > size_of_headers:
        raise ValueError("节表空间不足，无法再加一节")

    last = table + (nsections - 1) * 40
    last_vsize, last_vaddr, last_rawsize = struct.unpack_from("<III", image, last + 8)
    span = last_vaddr + max(last_vsize, last_rawsize)
    new_vaddr = align_up(span, section_align)
    new_rawoff = align_up(len(image), file_align)
    return new_vaddr, new_rawoff


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", required=True, help="原生 cmvs32.exe")
    parser.add_argument("--probe", action="store_true",
                        help="打印新节的 (RVA, 文件偏移)，不写文件")
    args = parser.parse_args()

    with open(args.input, "rb") as stream:
        image = stream.read()
    vaddr, rawoff = describe(image)
    if args.probe:
        print("probe %d %d" % (vaddr, rawoff))
        return 0
    print("新节 RVA 0x%X（VM 上 0x%X），文件偏移 0x%X" % (vaddr, 0x400000 + vaddr, rawoff))
    print("追加动作请用 script/build_exe.py。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
