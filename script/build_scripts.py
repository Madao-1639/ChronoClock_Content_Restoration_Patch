"""把 `resource/trans/<脚本>.txt` 写回日文脚本，产出中文 `.ps3`。

两条路，按行长自动选：

* **装得下 → 就地写入**：译文写回原偏移，余下补 `\\0` 到原槽位尾。text 段长度不变，
  code 里一个引用都不用改。
* **装不下 → 重定位**：译文追加到 text 段末尾，再把 code 里 `20 01 <旧偏移>`
  这条「取文本字面量」指令的操作数改成新偏移。旧的日文串**留在原地不动**：
  万一还有没识别的引用形态，它仍然解到日文，不会变成空行或野指针（可降级失败）。

所以译文长度不再受原文限制。`--truncate` 只在某行「一条 `20 01` 引用都找不到」时
才需要，并会把清单落到 `_truncated.txt`。

用法：
    python script/build_scripts.py --report            # 只统计，不产出
    python script/build_scripts.py --out patch/scripts  # 产出（重定位默认开启）
    python script/build_scripts.py --no-relocate        # 回到「只就地写入」
"""
from __future__ import annotations

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tool"))

import bytecode  # noqa: E402
import ps3  # noqa: E402

ELLIPSIS = "…".encode("gbk")          # 0xA1AD

# 引用位置**由解码器给出**，不靠字节形状猜：
#   `tool/bytecode.py` 按 cmvs-rs 的字节码文法解完整 code 段，
#   文本偏移只出现在「字符串表达式（kind 0x0201）里的 Scalar 字面量（tag 0x0120）」，
#   操作数 dword 位于 tag 之后 2 字节。
# 反例（踩过）：tag 0x0100 在整数表达式里是**整数字面量**，数值可能恰好等于某个文本偏移，
# 按数值重写会改坏整数常量。跳转 0x04xx 同理。见 doc/restoration.md §5.1（文法见 doc/engine-mechanics.md §2）。


def read_substitutions(path):
    """`U+XXXX|替换为|原因`；GBK 表示不了的码位必须在这里给出替代写法。"""
    table = {}
    if not os.path.exists(path):
        return table
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            code, text, _reason = line.split("|")
            table[chr(int(code[2:], 16))] = text
    return table


def apply_substitutions(text, table, counter):
    for ch, repl in table.items():
        if ch in text:
            counter[ch] = counter.get(ch, 0) + text.count(ch)
            text = text.replace(ch, repl)
    return text


def read_trans(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            offset, jp, cn = line.split("|")
            rows.append((int(offset, 16), jp, cn))
    return rows


def truncate_to(gbk, cap):
    """把 GBK 字节串截到 cap 以内，末尾放一个省略号（不切半个汉字）。"""
    keep = cap - len(ELLIPSIS)
    if keep < 2:
        return ELLIPSIS[:cap]
    cut = gbk[:keep]
    while cut:
        try:
            cut.decode("gbk")
            break
        except UnicodeDecodeError:
            cut = cut[:-1]
    return cut + ELLIPSIS


def references(script):
    """{text 偏移: [tag_pc...]}，只含字符串表达式里的字面量引用。"""
    table = {}
    for pc, segment, offset in bytecode.text_references(
            script.code, script.entry_pc, script.labels):
        if segment != "text":
            continue
        table.setdefault(offset, []).append(pc)
    return table


def has_reference(refs, offset):
    return offset in refs


def build_one(jp_path, rows, subs, counter, truncate=False, relocate=True):
    """返回 (中文脚本, 统计 dict)。"""
    script = ps3.load(jp_path)
    text = bytearray(script.text)
    refs = references(script)
    moves = []
    stats = {"inplace": 0, "relocated": 0, "truncated": 0, "too_long": [], "mismatch": [],
             "jp_converted": 0, "jp_unencodable": [], "jp_too_long": []}
    written = set()

    for offset, jp, cn in rows:
        cn = apply_substitutions(cn, subs, counter)
        end = text.find(b"\0", offset)
        if end < 0:
            stats["mismatch"].append((offset, jp, "<偏移处没有串终止符>"))
            continue
        slot = bytes(text[offset:end])
        actual = slot.decode("cp932", "replace")
        # 期望位置必须还是那行日文；允许全角/半角与空格漂移（归一化后相同即可）
        if actual != jp and ps3.normalize_source(actual) != ps3.normalize_source(jp):
            stats["mismatch"].append((offset, jp, actual))
            continue
        gbk = cn.encode("gbk", "strict")
        if len(gbk) <= len(slot):
            text[offset:end] = gbk + b"\0" * (len(slot) - len(gbk))
            stats["inplace"] += 1
            written.add(offset)
        elif relocate and has_reference(refs, offset):
            new_offset = len(text)
            text += gbk + b"\0"
            moves.append((offset, new_offset))
            stats["relocated"] += 1
            written.add(offset)
        elif truncate:
            gbk = truncate_to(gbk, len(slot))
            text[offset:end] = gbk + b"\0" * (len(slot) - len(gbk))
            stats["truncated"] += 1
            written.add(offset)
            stats.setdefault("truncated_rows", []).append((offset, jp, cn, len(gbk), len(slot)))
        else:
            stats["too_long"].append((offset, jp, cn, len(gbk), len(slot)))

    # ── 没有被译文覆盖的串：原字节是 SJIS，必须转成 GBK ──
    # 引擎现在整条 passage 都按 GBK（charset 0x86）取字形，SJIS 字节会被两两配成
    # 别的汉字（「- プロローグ -」→「- 傆亅僩僈僌 -」）。译表没收的串保持日文没问题，
    # 但编码必须是 GBK：cp932 解出原文再按 GBK 写回（长度一般相等；变长就重定位）。
    for off, raw in script.strings():
        if not raw or off in written:
            continue
        try:
            t = raw.decode("cp932")
        except UnicodeDecodeError:
            continue                      # 不是 SJIS（纯 ASCII 或已是 GBK），不动
        if all(ord(ch) < 0x80 for ch in t):
            continue                      # 纯 ASCII 无需转换
        t2 = apply_substitutions(t, subs, counter)
        try:
            gbk = t2.encode("gbk", "strict")
        except UnicodeEncodeError as exc:
            stats["jp_unencodable"].append((hex(off), t[:24], str(exc)))
            continue
        end = text.find(b"\0", off)
        if end < 0:
            continue
        slot = end - off
        if len(gbk) <= slot:
            text[off:end] = gbk + b"\0" * (slot - len(gbk))
            written.add(off)
            stats["jp_converted"] += 1
        elif relocate and has_reference(refs, off):
            new_offset = len(text)
            text += gbk + b"\0"
            moves.append((off, new_offset))
            written.add(off)
            stats["jp_converted"] += 1
        else:
            stats["jp_too_long"].append((hex(off), t[:24], len(gbk), slot))

    code = bytearray(script.code)
    for old, new in moves:
        for pc in refs[old]:
            code[pc + 2:pc + 6] = new.to_bytes(4, "little")

    payload = (bytes(script.payload[:script.code_start]) + bytes(code)
               + script.unknown + bytes(text))
    header = list(script.header)
    header[6] = len(text)
    header[9] = len(payload)
    assert header[9] == header[3] * 4 + header[4] + header[5] + header[6]
    stats["moves"] = moves
    stats["refs"] = refs
    stats["code"] = bytes(code)
    return ps3.Script(header, payload, script.trailing), stats


def verify(out, script_name, rows, subs, stats):
    """回读闸：结构、译文位置、以及「只改了引用操作数」这一条。"""
    jp = ps3.load(os.path.join("resource/jp_scripts", script_name))
    refs = stats["refs"]
    moves = dict(stats["moves"])

    # 1) 结构：整段仍可线性解码，entry/label/跳转目标都落在指令边界
    bytecode.decode_layout(out.code, out.entry_pc, out.labels)

    # 2) 每行译文都在它该在的偏移上
    lookup = dict(out.strings())
    for offset, _jp, cn in rows:
        cn = apply_substitutions(cn, subs, {})
        where = moves.get(offset, offset)
        got = lookup.get(where)
        if got is None:
            raise SystemExit("%s：回读偏移 %#x 不存在" % (script_name, where))
        shown = got.decode("gbk", "replace")
        if shown != cn and not (stats["truncated"] and shown.endswith("…")):
            raise SystemExit("%s：回读偏移 %#x 不符：%r" % (script_name, where, got))

    # 3) 只允许改「被重定位串的引用操作数」这 4 个字节，别的一律不许动
    allowed = set()
    for old in moves:
        for pc in refs[old]:
            allowed.update(range(pc + 2, pc + 6))
    changed = [i for i in range(len(jp.code)) if jp.code[i] != out.code[i]]
    extra = [i for i in changed if i not in allowed]
    if extra:
        raise SystemExit("%s：改了引用操作数之外的 %d 字节，首个 code+%#x"
                         % (script_name, len(extra), extra[0]))
    for old, new in moves.items():
        for pc in refs[old]:
            if int.from_bytes(out.code[pc + 2:pc + 6], "little") != new:
                raise SystemExit("%s：code+%#x 的引用没改到新偏移 %#x"
                                 % (script_name, pc, new))

    # 4) 没有引用还指着旧偏移，且新偏移确实被引用
    now = references(out)
    for old, new in moves.items():
        if old in now:
            raise SystemExit("%s：旧偏移 %#x 仍有引用" % (script_name, old))
        if new not in now:
            raise SystemExit("%s：新偏移 %#x 没有引用" % (script_name, new))
        if jp.string_at(old) != out.string_at(old):
            raise SystemExit("%s：旧串 %#x 被改动" % (script_name, old))

    # 5) 字符串拼接不得超运行时缓冲：VM 的 STRING_CAPACITY = 1023 字节
    #    （cmvs-rs `cmvs-core/src/machine.rs`）。这里取上界：把一条字符串表达式里
    #    所有字面量的长度求和；真实语义里 0x0170 那个算子是覆盖而非拼接，所以是保守估计。
    for ins in bytecode.decode_layout(out.code, out.entry_pc, out.labels):
        if ins.kind != "expression" or ins.value.kind != bytecode.KIND_STRING:
            continue
        total_len = 0
        for term in ins.value.terms:
            if term.kind == "scalar" and term.tag in bytecode.TEXT_SCALAR_TAGS:
                piece = out.string_at(term.raw)
                total_len += len(piece) if piece else 0
        if total_len > 1023:
            raise SystemExit("%s：code+%#x 字符串拼接 %d 字节，超过 VM 缓冲 1023"
                             % (script_name, ins.pc, total_len))

    # 6) 引用总数不变（我们只改操作数，不增删指令）
    if sum(len(v) for v in now.values()) != sum(len(v) for v in refs.values()):
        raise SystemExit("%s：引用条数变了" % script_name)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--jp", default="resource/jp_scripts")
    ap.add_argument("--trans", default="resource/trans")
    ap.add_argument("--out", default="patch/scripts")
    ap.add_argument("--report", action="store_true",
                    help="只统计并写 _overlong.txt / _truncated.txt，不产出文件")
    ap.add_argument("--truncate", action="store_true",
                    help="无引用可改的行截断并补「…」（会损译文质量，落 _truncated.txt）")
    ap.add_argument("--no-relocate", action="store_true",
                    help="关闭重定位，回到「只就地写入」（超长即报错）")
    args = ap.parse_args()

    subs = read_substitutions(os.path.join(args.trans, "_substitutions.txt"))
    counter = {}
    # 按日文脚本全集迭代（85 份），不是只按 trans 文件：没有译表的 3 份（hscene/intcode/op）
    # 也要过一遍，把 SJIS 日文转成 GBK（否则引擎按 GBK 显示成乱码）。
    all_scripts = sorted(n for n in os.listdir(args.jp) if n.endswith(".ps3"))
    if not all_scripts:
        raise SystemExit("%s 里没有 .ps3" % args.jp)

    os.makedirs(args.out, exist_ok=True)
    total = 0
    over, bad, cut = [], [], []
    relocated = 0
    jpconv = 0
    jpbad, jplong = [], []
    for script_name in all_scripts:
        jp_path = os.path.join(args.jp, script_name)
        trans_path = os.path.join(args.trans, script_name + ".txt")
        rows = read_trans(trans_path) if os.path.exists(trans_path) else []
        out, stats = build_one(jp_path, rows, subs, counter,
                               args.truncate, not args.no_relocate)
        over.extend((script_name,) + item for item in stats["too_long"])
        bad.extend((script_name,) + item for item in stats["mismatch"])
        cut.extend((script_name,) + item for item in stats.get("truncated_rows", []))
        total += stats["inplace"] + stats["relocated"] + stats["truncated"]
        relocated += stats["relocated"]
        jpconv += stats["jp_converted"]
        jpbad.extend((script_name,) + item for item in stats.get("jp_unencodable", []))
        jplong.extend((script_name,) + item for item in stats.get("jp_too_long", []))
        if args.report:
            continue
        verify(out, script_name, rows, subs, stats)
        with open(os.path.join(args.out, script_name), "wb") as fh:
            fh.write(out.encode())

    if counter:
        for ch, n in sorted(counter.items()):
            print("  替换 %s x%d -> %s" % (ascii(ch), n, subs[ch]))

    if over:
        path = os.path.join(args.trans, "_overlong.txt")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            for name, offset, jp, cn, need, cap in over:
                fh.write("%s|%X|%d|%d|%s|%s\n" % (name, offset, need, cap, jp, cn))
        print("超长且无引用可改 %d 行 -> %s" % (len(over), path))
    if cut:
        path = os.path.join(args.trans, "_truncated.txt")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            for name, offset, jp, cn, need, cap in cut:
                fh.write("%s|%X|%d|%d|%s|%s\n" % (name, offset, need, cap, jp, cn))
        print("截断 %d 行（质量受损，需译文压缩）-> %s" % (len(cut), path))
    if bad:
        print("错位 %d 行：" % len(bad))
        for name, offset, jp, actual in bad[:10]:
            print("  %s %#x 期望 %r 实际 %r" % (name, offset, jp, actual))

    if jpconv:
        print("未译文串 SJIS→GBK 转换 %d 条" % jpconv)
    if jpbad:
        print("无法按 GBK 编码的未译串 %d 条（仍为 SJIS，会显示乱码）：" % len(jpbad))
        for name, off, t, why in jpbad[:10]:
            print("   %s %s %s (%s)" % (name, off, ascii(t), why))
    if jplong:
        print("GBK 变长且无引用可改的未译串 %d 条：" % len(jplong))
        for item in jplong[:10]:
            print("   ", item)

    if args.report:
        print("统计：写入 %d 行（其中重定位 %d 行），超长 %d，截断 %d，错位 %d；未译串转码 %d"
              % (total, relocated, len(over), len(cut), len(bad), jpconv))
        return 1 if (over or bad or jpbad) else 0
    if over or bad or jpbad:
        raise SystemExit("有 %d 行超长 / %d 行错位 / %d 条未译串无法转 GBK，未产出"
                         % (len(over), len(bad), len(jpbad)))
    print("产出 %d 份脚本、%d 行中文（重定位 %d 行；未译串 GBK 转码 %d 条）-> %s"
          % (len(all_scripts), total, relocated, jpconv, args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
