"""CMVS PS2A 字节码解码器（只解结构，不执行）。

来源：cmvs-rs `crates/cmvs-core/src/{bytecode.rs,ps3.rs}` 与
`crates/cmvs-tooling/src/script.rs`，逐条对照移植。移植目的只有一个：
**把「文本字面量」的引用位置从启发式（`<op16> <u32> 0f 02` 帧）换成语法定点**。

指令 = `<op16>` + 按 opcode 决定的操作数：

    0x0200..0x0202  表达式（kind: 0x200 整数 / 0x201 字符串 / 0x202 浮点）
    0x0400          jump      <u32 target>
    0x0401|0x0402   cond jump <u32 target>
    0x0403          cmp jump  <u32 value> <u32 target>
    0x0407          long jump <u32 reserved> <u32 target>
    0x0405|0x0410   label     <u16 index>
    0x0411..0x0413  stack adjust <u16 bytes>
    0x0414          script return <u16 reserved>
    0x0416|0x0430   simple
    0x0440|0x0442   stack imm <u16 bytes> <u32 raw>
    0x2000..0x27ff  system command（低 11 位是命令号）

表达式 = `<kind> term* 0x020f`；term 的 tag 决定操作数：

    0x0120  Scalar<u32>  —— **text 段字符串偏移**（kind 必须是 0x201）
    0x0125  Scalar<u32>  —— **data 段字符串偏移**（kind 必须是 0x201）
    0x0122 / 0x0127 也是 0x201 下的 Scalar，但 cmvs-rs 的 ScriptText 不把它们当字符串，
                     这里同样只登记 0x0120 / 0x0125。
    0x0100 等在 kind != 0x201 时是**整数**字面量 —— 它的数值可能恰好等于某个字符串偏移，
                     所以「按数值重写」会写坏整数常量。这是本模块存在的理由。
"""
from __future__ import annotations

KIND_INT = 0x200
KIND_STRING = 0x201
KIND_FLOAT = 0x202
TERM_END = 0x020F

TEXT_SCALAR_TAGS = (0x0120,)
DATA_SCALAR_TAGS = (0x0125,)

_INT_SCALAR = (0x100, 0x103, 0x104, 0x106, 0x108, 0x10A, 0x10E, 0x10F,
               0x129, 0x12A, 0x12C, 0x12E)
_STRING_SCALAR = (0x120, 0x122, 0x125, 0x127)
_INDEXED1 = (0x105, 0x109, 0x110, 0x112, 0x12D, 0x12F)
_INDEXED2 = (0x107, 0x10B, 0x111, 0x113)


class DecodeError(Exception):
    pass


def _word(code, pos):
    if pos + 2 > len(code):
        raise DecodeError("code+0x%x: truncated 16-bit operand" % pos)
    return int.from_bytes(code[pos:pos + 2], "little"), pos + 2


def _dword(code, pos):
    if pos + 4 > len(code):
        raise DecodeError("code+0x%x: truncated 32-bit operand" % pos)
    return int.from_bytes(code[pos:pos + 4], "little"), pos + 4


class Term:
    __slots__ = ("kind", "pc", "tag", "raw", "expression")

    def __init__(self, kind, pc, tag, raw=None, expression=None):
        self.kind = kind          # "scalar" | "nested" | "indexed" | "operator"
        self.pc = pc              # tag 在 code 里的偏移
        self.tag = tag
        self.raw = raw
        self.expression = expression


class Expression:
    __slots__ = ("pc", "kind", "end", "terms")

    def __init__(self, pc, kind, end, terms):
        self.pc = pc
        self.kind = kind
        self.end = end
        self.terms = terms


class Instruction:
    __slots__ = ("pc", "end", "opcode", "kind", "value")

    def __init__(self, pc, end, opcode, kind, value=None):
        self.pc = pc
        self.end = end
        self.opcode = opcode
        self.kind = kind          # "expression" | "jump" | "cond" | "cmpjump" | ...
        self.value = value


def _expression(code, pos, depth=0):
    if depth >= 64:
        raise DecodeError("code+0x%x: expression nesting limit" % pos)
    pc = pos
    kind, pos = _word(code, pos)
    if kind not in (KIND_INT, KIND_STRING, KIND_FLOAT):
        raise DecodeError("code+0x%x: expected expression prefix, got %#06x" % (pc, kind))
    terms = []
    while True:
        at = pos
        tag, pos = _word(code, pos)
        if tag == TERM_END:
            if not terms and not (kind == KIND_INT and depth == 0):
                raise DecodeError("code+0x%x: empty expression" % at)
            return Expression(pc, kind, pos, terms)
        if len(terms) >= 128:
            raise DecodeError("code+0x%x: expression term limit" % at)
        string_ctx = kind == KIND_STRING
        if tag == 0x0200 and not string_ctx:
            sub = _expression(code, at, depth + 1)
            terms.append(Term("nested", at, tag, expression=sub))
            pos = sub.end
        elif (tag in (0x0101, 0x0102, 0x012B) and not string_ctx) or \
                (tag == 0x0121 and string_ctx):
            sub = _expression(code, pos, depth + 1)
            terms.append(Term("nested", at, tag, expression=sub))
            pos = sub.end
        elif tag in _INDEXED1 and not string_ctx:
            base, pos = _dword(code, pos)
            sub = _expression(code, pos, depth + 1)
            terms.append(Term("indexed", at, tag, raw=(base, 4)))
            pos = sub.end
        elif tag in _INDEXED2 and not string_ctx:
            base, pos = _dword(code, pos)
            stride, pos = _word(code, pos)
            sub = _expression(code, pos, depth + 1)
            pos = sub.end
            if tag in (0x0111, 0x0113):
                sub2 = _expression(code, pos, depth + 1)
                pos = sub2.end
            terms.append(Term("indexed", at, tag, raw=(base, stride)))
        elif 0x0160 <= tag <= 0x017E and (not string_ctx or tag <= 0x0172):
            terms.append(Term("operator", at, tag))
        elif tag in _STRING_SCALAR and string_ctx:
            raw, pos = _dword(code, pos)
            terms.append(Term("scalar", at, tag, raw=raw))
        elif tag in _INT_SCALAR and not string_ctx:
            raw, pos = _dword(code, pos)
            terms.append(Term("scalar", at, tag, raw=raw))
        else:
            raise DecodeError("code+0x%x: unsupported expression token %#06x (kind %#06x)"
                              % (at, tag, kind))


def decode_at(code, pc):
    opcode, pos = _word(code, pc)
    if 0x0200 <= opcode <= 0x0202:
        expr = _expression(code, pc)
        return Instruction(pc, expr.end, opcode, "expression", expr)
    if opcode == 0x0400:
        target, pos = _dword(code, pos)
        return Instruction(pc, pos, opcode, "jump", target)
    if opcode in (0x0401, 0x0402):
        target, pos = _dword(code, pos)
        return Instruction(pc, pos, opcode, "cond", target)
    if opcode == 0x0403:
        value, pos = _dword(code, pos)
        target, pos = _dword(code, pos)
        return Instruction(pc, pos, opcode, "cmpjump", (value, target))
    if opcode == 0x0407:
        _reserved, pos = _dword(code, pos)
        target, pos = _dword(code, pos)
        return Instruction(pc, pos, opcode, "longjump", target)
    if opcode in (0x0405, 0x0410):
        index, pos = _word(code, pos)
        return Instruction(pc, pos, opcode, "label", index)
    if 0x0411 <= opcode <= 0x0413:
        _bytes, pos = _word(code, pos)
        return Instruction(pc, pos, opcode, "stackadjust")
    if opcode == 0x0414:
        _reserved, pos = _word(code, pos)
        return Instruction(pc, pos, opcode, "return")
    if opcode in (0x0416, 0x0430):
        return Instruction(pc, pos, opcode, "simple")
    if opcode in (0x0440, 0x0442):
        _bytes, pos = _word(code, pos)
        _raw, pos = _dword(code, pos)
        return Instruction(pc, pos, opcode, "stackimm")
    if 0x2000 <= opcode <= 0x27FF:
        return Instruction(pc, pos, opcode, "system", opcode & 0x7FF)
    raise DecodeError("code+0x%x: unsupported instruction %#06x" % (pc, opcode))


def decode_layout(code, entry_pc, labels):
    """线性解完整 code 段，并校验 entry / label / 跳转目标都落在指令边界上。"""
    listing = []
    pc = 0
    while pc < len(code):
        ins = decode_at(code, pc)
        if ins.end <= pc:
            raise DecodeError("code+0x%x: zero-length instruction" % pc)
        listing.append(ins)
        pc = ins.end
    starts = {ins.pc for ins in listing}

    def check(at, target):
        if target not in starts:
            raise DecodeError("code+0x%x: target %#x is not an instruction boundary"
                              % (at, target))

    check(0, entry_pc)
    for label in labels:
        check(0, label)
    for ins in listing:
        if ins.kind in ("jump", "cond", "longjump"):
            check(ins.pc, ins.value)
        elif ins.kind == "cmpjump":
            check(ins.pc, ins.value[1])
        elif ins.kind == "label" and ins.value >= len(labels):
            raise DecodeError("code+0x%x: label index %d outside table (%d)"
                              % (ins.pc, ins.value, len(labels)))
    return listing


def text_references(code, entry_pc, labels):
    """返回 [(tag_pc, segment, offset)]：只含字符串表达式里的 Scalar 字面量。

    `segment` 为 "text"（tag 0x0120）或 "data"（tag 0x0125）；
    操作数 dword 位于 `tag_pc + 2`。
    """
    out = []
    for ins in decode_layout(code, entry_pc, labels):
        if ins.kind != "expression" or ins.value.kind != KIND_STRING:
            continue
        for term in ins.value.terms:
            if term.kind != "scalar":
                continue
            if term.tag in TEXT_SCALAR_TAGS:
                out.append((term.pc, "text", term.raw))
            elif term.tag in DATA_SCALAR_TAGS:
                out.append((term.pc, "data", term.raw))
    return out
