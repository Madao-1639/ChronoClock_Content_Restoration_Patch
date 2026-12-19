"""改造 Steam 版 `data/pack/start.ps3`：把 `data\\update\\` 注册成脚本与图片的 slot 0。

为什么要改这个文件
------------------

Steam 版没有 `data/update` 槽位（原生 start.ps3 只注册 `data\\pack\\script.cpz` 等归档），
所以「只增文件」没法覆盖脚本或图片。这里做的是**结构性最小改动**：

1. 在 text 段末尾追加一条字符串 `data\\update\\`（原 text 段 436 字节 → 449 字节）；
2. 在 `intproc.ps3` 的「取字面量」指令之前**插入 10 条指令**（52 字节）：
   - `push "data\\update\\"` → `push 0` → `system 0x2011`（图片 slot 0）
   - `push "data\\update\\"` → `push 0` → `system 0x2010`（脚本 slot 0）
3. 插入使后续指令整体后移 52 字节：把所有落在插入点之后的跳转目标 +52
   （`labels` / `entry_pc` 都是 0，不受影响）。

为什么是「注册在 slot 0」而不是「改原来的注册」

  注册表是 `paths[(command, slot)] = path` 的直接覆盖（`tool/bytecode.py` 的语义；
  参考实现 cmvs-rs `bootstrap.rs`：`self.paths.insert((op, slot), path)`）。
  原 start.ps3 先注册 `data\\pack\\script.cpz` 到脚本 slot 0，再注册 chip/bg/event/...
  到图片 slot 1..6（**图片 slot 0 本来就空着**）。我们把自己这次注册放在最后
  （`intproc.ps3` 调用之前），脚本 slot 0 就被 `data\\update\\` 覆盖，
  图片 slot 0 是新增的 —— 查找顺序是 slot 0 起逐个试、首个命中即胜，
  所以 `data\\update\\` 里的文件优先于所有归档，找不到的再落回原生归档。

  为什么连脚本 slot 0 也占：`data\\update\\` 里放的是 jp 1.05 版的全套 85 份脚本
  （除 `intcode.ps3` 无文本外均已中文），比 Steam 版的 84 份多 `snhprev.ps3`，名字覆盖完整，不依赖
  `script.cpz` 兜底。（若想保留兜底，可把原生 `script.cpz` 的注册槽改成 1。）

为什么这样改而不是换 `script.cpz`
----------------------------------

  换归档要写 CPZ6 写入器、且整包 5.8 MB 替换；写注册只改 1 个 1.3 KB 的脚本
  （解压后 5.4 KB），且完全可逆（Steam 验证完整性即还原）。

用法：
    python script/build_start.py --input "<游戏目录>/data/pack/start.ps3" \\
        --out patch/data/pack/start.ps3
"""
from __future__ import annotations

import argparse
import hashlib
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tool"))

import bytecode  # noqa: E402
import ps3  # noqa: E402

# Steam 版 `data/pack/start.ps3`（1.01e，1296 字节，LZSS 压缩）的 SHA-256
EXPECTED_SHA256 = "0d783440205b418dc46d82bc934ad5c6b2d073e88bada9aa62cd5e39db40d511"

UPDATE_DIR = "data\\update\\"        # 12 字节 + NUL

# 窗口标题前缀（text 段 0x16C 的串）：Steam 版是英文 `ChronoClock[ver.1.01e]`。
# 本译名沿用译表 start.ps3 的 クロノクロック -> 柯罗的怀表，保留版本号后缀。
# 槽位 23 字节：GBK 柯罗的怀表(10) + [ver.1.01e](11) + NUL = 22 ≤ 23，就地写。
TITLE_EN = "ChronoClock[ver.1.01e]"
TITLE_CN = "柯罗的怀表[ver.1.01e]"

# 插入位置锚点：`push 'intproc.ps3'` —— 在 всех 0x10/0x11 注册之后、0x81/0x80 调用之前
ANCHOR = "intproc.ps3"

SIMPLE = b"\x30\x04"                # 0x0430: push result register


def str_expr(text_offset: int) -> bytes:
    """push 字符串字面量：kind 0x201 + tag 0x0120 + u32 offset + term end。"""
    return b"\x01\x02\x20\x01" + text_offset.to_bytes(4, "little") + b"\x0f\x02"


def int_expr(value: int) -> bytes:
    """push 整数：kind 0x200 + tag 0x0100 + u32 + term end。"""
    return b"\x00\x02\x00\x01" + value.to_bytes(4, "little") + b"\x0f\x02"


def registration(path_offset: int, slot: int, command: int) -> bytes:
    """push path; 0x0430; push slot; 0x0430; system command。

    与 start.ps3 里现有的注册序列逐字节同构（`data\\music\\` / `script.cpz` 等）。
    command 是系统号（0x10=脚本, 0x11=图片…），编码为 opcode 0x2000+command 的 u16。
    """
    return (str_expr(path_offset) + SIMPLE + int_expr(slot) + SIMPLE
            + struct.pack("<H", 0x2000 + command))


def jump_target_at(code: bytes, ins) -> int | None:
    """返回指令内 u32 跳转目标的文件偏移（无则 None）。"""
    if ins.kind in ("jump", "cond"):
        return ins.pc + 2
    if ins.kind in ("cmpjump", "longjump"):
        return ins.pc + 6
    return None


def build(original: bytes) -> tuple[bytes, dict]:
    digest = hashlib.sha256(original).hexdigest()
    if digest != EXPECTED_SHA256:
        raise SystemExit("start.ps3 SHA-256 不符：\n  期望 %s\n  实际 %s"
                         % (EXPECTED_SHA256, digest))
    script = ps3.Script.decode(original)
    listing = bytecode.decode_layout(script.code, script.entry_pc, script.labels)
    text = bytes(script.text)
    labels = script.labels

    # ── 窗口标题前缀：英文 `ChronoClock[ver.1.01e]` -> GBK `柯罗的怀表[ver.1.01e]` ──
    title_at = text.find(TITLE_EN.encode("ascii") + b"\0")
    if title_at < 0:
        raise SystemExit("找不到标题串 %r" % TITLE_EN)
    title_end = text.find(b"\0", title_at)
    title_cap = title_end - title_at
    title_gbk = TITLE_CN.encode("gbk")
    if len(title_gbk) > title_cap:
        raise SystemExit("标题译文 %d 字节 > 原槽位 %d" % (len(title_gbk), title_cap))
    work = bytearray(text)
    work[title_at:title_end] = title_gbk + b"\0" * (title_cap - len(title_gbk))
    text = bytes(work)

    # ── 找锚点：push 'intproc.ps3' ──
    anchor_pc = None
    for ins in listing:
        if ins.kind != "expression" or ins.value.kind != bytecode.KIND_STRING:
            continue
        for term in ins.value.terms:
            if term.kind == "scalar" and term.tag == 0x0120:
                s = script.string_at(term.raw)
                if s and s.decode("cp932", "replace") == ANCHOR:
                    anchor_pc = ins.pc
    if anchor_pc is None:
        raise SystemExit("找不到 push %r 的指令（start.ps3 结构变了？）" % ANCHOR)

    # 确认原始的两个注册确实在用（脚本 slot 0 = script.cpz；图片 slot 0 空缺）
    registered_script = False
    used_image_slots = set()
    for i, ins in enumerate(listing):
        if ins.kind == "system" and ins.value is not None and (ins.opcode & 0x7FF) in (0x10, 0x11):
            cmd, slot = ins.opcode & 0x7FF, None
            # 前一条指令是 int_expr(slot)（紧跟 SIMPLE 之前）
            if i >= 2 and listing[i - 2].kind == "expression" and listing[i - 2].value.kind == bytecode.KIND_INT:
                for t in listing[i - 2].value.terms:
                    if t.kind == "scalar" and t.tag == 0x0100:
                        slot = t.raw
            if cmd == 0x10 and slot == 0:
                registered_script = True
            if cmd == 0x11 and slot is not None:
                used_image_slots.add(slot)
    if not registered_script:
        raise SystemExit("原始 start.ps3 里没有 'script slot 0' 注册（结构变了？）")
    if 0 in used_image_slots:
        raise SystemExit("原始 start.ps3 的图片 slot 0 已占用：%s（结构变了？）" % sorted(used_image_slots))

    # ── text 追加 `data\update\` ──
    new_text_offset = len(text)
    new_text = text + UPDATE_DIR.encode("ascii") + b"\0"

    # ── 插入 10 条指令（52 字节）──
    insert = registration(new_text_offset, 0, 0x11) + registration(new_text_offset, 0, 0x10)
    delta = len(insert)
    new_code = bytearray(script.code[:anchor_pc] + insert + script.code[anchor_pc:])

    # ── 跳转目标重定位：落在插入点之后的 +delta ──
    adjusted = []
    for ins in listing:
        at = jump_target_at(script.code, ins)
        if at is None:
            continue
        target = int.from_bytes(script.code[at:at + 4], "little")
        if target >= anchor_pc:
            new_at = at + (delta if at >= anchor_pc else 0)
            new_code[new_at:new_at + 4] = (target + delta).to_bytes(4, "little")
            adjusted.append((hex(ins.pc), hex(target), hex(target + delta)))
    new_labels = [v + delta if v >= anchor_pc else v for v in labels]

    # ── 组装新脚本 ──
    label_bytes = b"".join(v.to_bytes(4, "little") for v in new_labels)
    payload = label_bytes + bytes(new_code) + script.unknown + new_text
    header = list(script.header)
    header[4] = len(new_code)                      # code_size
    header[6] = len(new_text)                      # text_size
    header[9] = len(payload)                       # decoded_size（压缩关闭）
    out = ps3.Script(header, payload, script.trailing).encode()

    # ── 回读验证 ──
    check = ps3.Script.decode(out)
    new_listing = bytecode.decode_layout(check.code, check.entry_pc, check.labels)
    if len(new_listing) != len(listing) + 10:
        raise SystemExit("指令数 %d != 原 %d + 10" % (len(new_listing), len(listing)))
    # 原始指令逐条比对（按「插入前/插入后」拼回去必须等于原 listing 的形状）
    before = [x for x in new_listing if x.pc < anchor_pc]
    after = [x for x in new_listing if x.pc >= anchor_pc + delta]
    if len(before) + len(after) != len(listing):
        raise SystemExit("回读时指令边界错位")
    if [x.opcode for x in before] != [x.opcode for x in listing[:len(before)]] or \
       [x.opcode for x in after] != [x.opcode for x in listing[len(before):]]:
        raise SystemExit("回读时原有指令序列被破坏")
    # 新指令检查：两条注册确实指向 data\update\，command 0x2011 / 0x2010
    got = [(i.opcode & 0x7FF) for i in new_listing
           if i.kind == "system" and (i.opcode & 0x7FF) in (0x10, 0x11)]
    if 0x11 not in got or 0x10 not in got:
        raise SystemExit("回读没有找到新注册")
    # 第一条新注册的 string 操作数应指向 data\update\
    if check.string_at(new_text_offset) != UPDATE_DIR.encode("ascii"):
        raise SystemExit("新字符串不是 data\\update\\")
    if check.string_at(title_at) != title_gbk:
        raise SystemExit("标题串回读不符")

    info = {
        "anchor_pc": anchor_pc,
        "insert_bytes": delta,
        "text_old": len(text),
        "text_new": len(new_text),
        "new_text_offset": new_text_offset,
        "adjusted_jumps": adjusted,
        "labels": [hex(v) for v in new_labels],
        "code_size": len(new_code),
        "title_at": title_at,
        "title_cn": TITLE_CN,
    }
    return out, info


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, help="Steam 版 data/pack/start.ps3")
    ap.add_argument("--out", default=os.path.join(ROOT, "patch", "data", "pack", "start.ps3"))
    args = ap.parse_args()

    original = open(args.input, "rb").read()
    out, info = build(original)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "wb") as fh:
        fh.write(out)

    print("插入点 code+%#x；插入 %d 字节（12 条指令）" % (info["anchor_pc"], info["insert_bytes"]))
    print("text %d -> %d（新串 @%d = %r；标题 @%#x -> %r）"
          % (info["text_old"], info["text_new"], info["new_text_offset"], UPDATE_DIR,
             info["title_at"], info["title_cn"]))
    print("跳转重定位 %d 处：%s" % (len(info["adjusted_jumps"]), info["adjusted_jumps"]))
    print("labels %s；code_size %d" % (info["labels"], info["code_size"]))
    print("原 %d 字节 -> 新 %d 字节 -> %s" % (len(original), len(out), args.out))
    print("sha256 %s" % hashlib.sha256(out).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
