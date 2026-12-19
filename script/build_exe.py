"""从原生 cmvs32.exe 产出打过全量补丁的 exe。

构建期把 118 处字节补丁就地写进 exe，再追加一个只做「字体注册」的 `.ccpt` 节。

做法：
  1. 用 `script/scan_patches.py` 的扫描器**现扫**补丁点（不手抄地址），
     逐点校验期望字节，任一不符即整体中止；
  2. 就地改写（全部等长：`.text` 长度、相对地址、节表布局都不动）；
  3. 追加 `.ccpt` 节（`exe/build.sh` 产出的机器码），AddressOfEntryPoint 指向它；
  4. 清掉损坏的证书目录、重算 CheckSum。

补丁点 118 处（依据见 `doc/restoration.md` §3.1 / §3.3 / §3.4）：
  - 扫描得出 40 处（`script/scan_patches.py`）：双字节判定 8 对 16 处、标点禁则 16 处、
    `CreateFontA` charset 4 处、默认字体串 4 处；
  - 显式定位 3 处：标题栏分隔符 `0x54A3A8`、字体对话框 pitch 过滤 `0x47B3F4`、
    对话框标题 `0x54A444`；
  - 表驱动 75 处：`DIALOG_STRINGS` 33 处（RT_DIALOG UTF-16 等长替换）、
    `STRING_GBK` 42 条（.rdata SJIS 原位覆写为 GBK）。

标题字符串不需要 exe 补丁（在 `start.ps3` 里随脚本翻译）；窗口标题拼接用的分隔符仍需上表 1 处。

用法：
    python script/build_exe.py --input <原生 cmvs32.exe> --report
    python script/build_exe.py --input <原生 cmvs32.exe> --payload tmp/build/exe_payload.bin --out patch/cmvs32.exe
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import scan_patches as scan  # noqa: E402

# 原生 exe 的 SHA-256：构建闸门。Steam 一旦更新游戏这个值就变，
# 与其产出可疑文件，不如直接拒绝并提示重新适配。
EXPECTED_SHA256 = "8b17ea40eff4f0949ad910487cf6de3597fa8072b0302a4229c8aa48fd80b876"

IMAGE_BASE = 0x400000
PE32_MAGIC = 0x10B

GBK_FACE = "思源黑体".encode("gbk")
SJIS_FACE = "ＭＳ ゴシック".encode("cp932")


def build_patch_list(original: bytes):
    """扫描 + 组装补丁表。每个点都带「改什么」。"""
    pairs = scan.scan_lead(original)
    prohibit = scan.scan_prohibit(original)
    charset = scan.scan_charset(original)
    font = scan.scan_font(original)
    if (len(pairs) != scan.EXPECT_LEAD or len(prohibit) != scan.EXPECT_PROHIBIT
            or len(charset) != scan.EXPECT_CHARSET or len(font) != scan.EXPECT_FONT):
        raise SystemExit("补丁点条数与适配基准不符，先跑 script/scan_patches.py 看输出")

    patches = []
    for lead, bound in pairs:
        patches.append((scan.va_of(original, lead),
                        b"\x9f", b"\xfe", "双字节判定：前导字节 0x9F -> 0xFE"))
        patches.append((scan.va_of(original, bound),
                        b"\x1c", b"\x1e", "双字节判定：0xE0+0x1E = 0xFE 上界"))
    for at, imm in prohibit:
        patches.append((scan.va_of(original, at),
                        struct.pack("<H", imm), struct.pack("<H", scan.PROHIBIT[imm]),
                        "标点禁则 %04X -> %04X" % (imm, scan.PROHIBIT[imm])))
    for at in charset:
        patches.append((scan.va_of(original, at),
                        b"\x6a\x00\x90\x90\x90", b"\x68\x86\x00\x00\x00",
                        "CreateFontA charset 0 -> 0x86（GB2312）"))
    for at in font:
        patches.append((scan.va_of(original, at),
                        SJIS_FACE, GBK_FACE.ljust(len(SJIS_FACE), b"\x00"),
                        "默认字体串 ＭＳ ゴシック -> 思源黑体"))
    # 标题栏分隔符：引擎把 `title 前缀 + 0x54A3A8 + 场景名` 拼成窗口标题（0x45DEC5 / 0x465E28
    # 两处 `lstrcatA(buf, 0x54A3A8)`），0x54A3A8 处是 SJIS 全角空格 81 40 —— 在 GBK 下解成「号」，
    # 标题栏变成 `ChronoClock[ver.1.01e]号 - … -`。改成 GBK 全角空格 A1 A1。
    patches.append((0x54A3A8, b"\x81\x40", b"\xa1\xa1",
                    "标题分隔符 0x8140 -> A1A1（GBK 全角空格）"))
    # 字体选择对话框（§ 字体对话框）：
    # 1) 枚举回调 0x47B390 里 `mov al,[esi+0x1b]; test al,1; je skip` 只收
    #    FIXED_PITCH（lfPitchAndFamily&1）字体 ⇒ 列表只剩 Consolas/新宋体 等等宽字体，
    #    思源黑体（VARIABLE_PITCH）被过滤。把 test+je 4 字节 NOP 掉即可收全部字体。
    patches.append((0x47B3F4, b"\xa8\x01\x74\xe6", b"\x90\x90\x90\x90",
                    "字体对话框：去掉 FIXED_PITCH 过滤"))
    # 2) 标题：0x46FE92 把 .rdata 的 SJIS 串 `フォントの選択` lstrcpyA 进对话框标题缓冲，
    #    GBK 下是乱码「僼僅儞僩偺慖戰」。同长度换成 GBK「选择字体」。
    patches.append((0x54A444, "フォントの選択".encode("cp932"),
                    "选择字体".encode("gbk") + b"\x00" * 6,
                    "字体对话框标题 フォントの選択 -> 选择字体"))
    patches.extend(build_dialog_patches(original))
    patches.extend(build_string_gbk_patches(original))
    return patches


# exe 里 RT_DIALOG（资源 ID 132/133/134/135/136/137/138）的 UTF-16 文字 → 中文。
# 对话框模板里的字符串**必须等长**（改短会让后面的模板字段错位），不足的字数补全角空格。
# 只换文字，不动字体名（ＭＳ Ｐゴシック）与控件类名（Static/スタティック/msctls_trackbar32）。
DIALOG_STRINGS = [
    ("メッセージダイアログ", "消息提示对话框"),      # 132 标题
    ("はい(&Y)", "是(&Y)"),                           # 132/135
    ("いいえ(&N)", "否(&N)"),                         # 132/135
    ("ﾀﾞｲｱﾛｸﾞ", "对话框"),                           # 133 标题
    ("決定(&S)", "确定(&S)"),
    ("Dialog", "对话框"),                             # 134 标题
    ("確認(&Y)", "确认(&Y)"),                         # 134
    ("確認ダイアログ", "确认对话框"),                 # 135 标题
    ("フォントの選択", "选择字体"),                   # 136 标题
    ("決定(&Y)", "确定(&Y)"),                         # 136
    ("取り消し(&N)", "取消(&N)"),                     # 136
    ("音声再生中のＢＧＭ音量設定", "语音播放时BGM音量设定"),  # 137 标题
    ("中止(&S)", "取消(&S)"),                         # 137/138
    ("設定音量", "设定音量"),
    ("ﾌｪｰﾄﾞ時間", "淡出时间"),
    ("音声のフェードアウトも再生中として含める。", "语音淡出部分也按播放中计算。"),
    ("決定(&R)", "确定(&R)"),                         # 137/138
    ("音声終了ｳｪｲﾄ", "语音结束等待"),
    ("設定音量が[100%]の場合は機能停止となります。", "设定音量为[100%]时该功能停止。"),
    ("自動送りの設定", "自动播放设定"),               # 138 标题
    ("基準値", "基准值"),
    ("文字単位", "文字单位"),
    ("送り時間　＝　基準値＋文字単位×文字数－総減衰時間", "播放时间　＝　基准值＋文字单位×文字数－总衰减时间"),
    ("自動送りを実行", "执行自动播放"),
    ("音声と同期をとる設定", "与语音同步的设定"),
    ("減衰値", "衰减值"),
    ("（減衰値：１文字あたりの減衰基本時間）", "（衰减值：每个文字的基本衰减时间参数）"),
    ("音声待機", "语音等待"),
]


# .rdata 内嵌 SJIS 字面量（MessageBox/窗口标题的 ANSI 通路）→ GBK 原位覆写。
# GBK(含 NUL) 必须落在原 SJIS 槽内，余下字节补 0；不动代码与指针；
# 只动「玩家可见的确认/告警」文本，假名排序表/彩蛋/系统信息报告/开发调试串/引擎名保持 SJIS。
# （0x54A444 フォントの選択 与两处 ＭＳ ゴシック 已在别的补丁项里处理，不在此表。）
STRING_GBK = [
    ("パックファイルが破損しているので終了します。", "文件包已损坏，程序将退出。"),
    ("パックファイル異常", "文件包异常"),
    ("パックファイルの形式が異常です。", "文件包格式异常。"),
    ("ゲームを終了させますか？", "要退出游戏吗？"),
    ("ゲーム終了の確認", "退出游戏确认"),
    ("サウンドクラスの生成に失敗しました。", "音频类的创建失败。"),
    ("サウンドクラス初期化異常", "音频类初始化异常"),
    ("デバイスの初期化に失敗しました。", "设备初始化失败。"),
    ("内部スクリプト異常", "内部脚本异常"),
    ("再生デバイスが変更されました。", "播放设备已变更。"),
    ("サウンド警告", "声音警告"),
    ("サウンドの品質を『高音質』に設定しますか？", "要将声音品质设为『高音质』吗？"),
    ("サウンドの品質を『標準』に設定しますか？", "要将声音品质设为『标准』吗？"),
    ("サウンド品質の変更[設定は次回起動時から有効]", "声音品质变更[设定从下次启动起生效]"),
    ("ﾃﾞｰﾀ部のﾁｪｯｸ【設定の反映には再起動が必要】", "数据部检查【设定生效需重启】"),
    ("設定を変更しますか？", "要变更设定吗？"),
    ("ﾍｯﾀﾞ部のﾁｪｯｸ【設定の反映には再起動が必要】", "头部检查【设定生效需重启】"),
    ("画像の保存", "保存图像"),
    ("ロードする前の状態に戻しますか？", "要回到读取前的状态吗？"),
    ("直前のセーブ動作を無効にしますか？", "要撤销上一次存档吗？"),
    ("システム情報", "系统信息"),
    ("タイトルに戻っても宜しいですか？", "要返回标题画面吗？"),
    ("タイトルへ戻る確認", "返回标题确认"),
    ("必要なサイズのテクスチャが生成出来ません。", "无法生成所需尺寸的纹理。"),
    ("テクスチャサイズ異常", "纹理尺寸异常"),
    ("マルチテクスチャが利用できません。", "无法使用多纹理。"),
    ("テクスチャステージ異常", "纹理阶段异常"),
    ("解像度が１６ビット、又は３２ビットで起動して下さい。", "请以16位或32位色深启动。"),
    ("ファイル[%s]をオープンできませんでした。", "无法打开文件[%s]。"),
    ("テクスチャーの生成に失敗しました。", "纹理创建失败。"),
    ("テクスチャー異常", "纹理异常"),
    ("空テクスチャー生成に失敗しました。", "空纹理创建失败。"),
    ("割り込みの登録に失敗しました。", "中断注册失败。"),
    ("割り込み定義異常", "中断定义异常"),
    ("上記のデータに上書きしますか？", "要覆盖上述数据吗？"),
    ("セーブの確認", "存档确认"),
    ("上記のデータをロードしますか？", "要读取上述数据吗？"),
    ("ロードの確認", "读取确认"),
    ("自動送りの設定", "自动播放设定"),
    ("音声再生中のＢＧＭフェード設定", "语音播放中的BGM淡出设定"),
    ("サンプルダイアログ", "示例对话框"),
    ("起動時の設定", "启动时的设定"),
]


def build_string_gbk_patches(original: bytes):
    """在 .rdata 里原位把 SJIS 字面量覆写为 GBK（等长或更短，余下补 0）。"""
    pe = struct.unpack_from("<I", original, 0x3C)[0]
    nsections = struct.unpack_from("<H", original, pe + 6)[0]
    optsize = struct.unpack_from("<H", original, pe + 20)[0]
    table = pe + 24 + optsize
    lo = hi = None
    for index in range(nsections):
        off = table + index * 40
        name = original[off:off + 8].rstrip(b"\0")
        vsize, vaddr, rsize, roff = struct.unpack_from("<IIII", original, off + 8)
        if name == b".rdata":
            lo, hi = roff, roff + rsize
    if lo is None:
        raise SystemExit("找不到 .rdata 节")
    rdata = original[lo:hi]
    patches = []
    for sjis, zh in STRING_GBK:
        ob = sjis.encode("cp932")
        nb = zh.encode("gbk")
        if len(nb) > len(ob):
            raise SystemExit("GBK 译文比 SJIS 原文长：%r (%d) > %r (%d)" % (zh, len(nb), sjis, len(ob)))
        hits = []
        at = 0
        while True:
            pos = rdata.find(ob, at)
            if pos < 0:
                break
            at = pos + 1
            # 前后都要是 NUL 边界（整串；避免 ファイル異常 命中 パックファイル異常 之类）
            if pos > 0 and rdata[pos - 1] != 0:
                continue
            if pos + len(ob) >= len(rdata) or rdata[pos + len(ob)] != 0:
                continue
            hits.append(pos)
        if len(hits) != 1:
            raise SystemExit("SJIS 字面量 %r 在 .rdata 里命中 %d 处（期望 1）" % (sjis, len(hits)))
        pos = hits[0]
        old_slot = ob + b"\0"
        new_slot = nb + b"\0" * (len(old_slot) - len(nb))
        patches.append((rva_of_offset(original, lo + pos) + IMAGE_BASE, old_slot, new_slot,
                        ".rdata SJIS->GBK %s -> %s" % (sjis, zh)))
    return patches


def rva_of_offset(image: bytes, offset: int) -> int:
    """file offset -> RVA（与 rva_to_offset 反向）。"""
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    nsections = struct.unpack_from("<H", image, pe + 6)[0]
    optsize = struct.unpack_from("<H", image, pe + 20)[0]
    table = pe + 24 + optsize
    for index in range(nsections):
        off = table + index * 40
        vsize, vaddr, rsize, roff = struct.unpack_from("<IIII", image, off + 8)
        if roff <= offset < roff + rsize:
            return vaddr + (offset - roff)
    raise ValueError("offset 0x%X 不在任何节内" % offset)


def build_dialog_patches(original: bytes):
    """在 .rsrc 的 RT_DIALOG 里按 UTF-16 串替换（等长 + 逐字节校验）。

    安全约束：
      - 只在 .rsrc 节内搜索；
      - UTF-16 对齐 + 尾部 NUL 边界（完整串，不命中更长串中间）；
      - 同一原文可能出现在多个对话框（如 `中止(&S)` 在 137/138），全部替换；
        例外：`Dialog` 只替换**第一处**（134 的标题）——第二处是 139（启动设置）
        的标题，139 的正文保持日文不译，标题也不动（`.rsrc` 的 UTF-16 不走 ACP、
        不会乱码，不可及对话框不必动）。
      - 译文长度不足补 U+3000，绝不变短（模板后续字段会错位）。
    """
    pe = struct.unpack_from("<I", original, 0x3C)[0]
    nsections = struct.unpack_from("<H", original, pe + 6)[0]
    optsize = struct.unpack_from("<H", original, pe + 20)[0]
    table = pe + 24 + optsize
    lo = hi = None
    for index in range(nsections):
        off = table + index * 40
        name = original[off:off + 8].rstrip(b"\0")
        vsize, vaddr, rsize, roff = struct.unpack_from("<IIII", original, off + 8)
        if name == b".rsrc":
            lo, hi = roff, roff + rsize
    if lo is None:
        raise SystemExit("找不到 .rsrc 节")
    rsrc = original[lo:hi]
    patches = []
    seen_counts = {}
    for old, new in DIALOG_STRINGS:
        if len(new) > len(old):
            raise SystemExit("对话框译文比原文长：%r (%d) > %r (%d)" % (new, len(new), old, len(old)))
        new = new + "\u3000" * (len(old) - len(new))     # 不足补全角空格，保证等长
        ob = old.encode("utf-16-le")
        nb = new.encode("utf-16-le")
        at = 0
        n = 0
        while True:
            pos = rsrc.find(ob, at)
            if pos < 0:
                break
            at = pos + len(ob)
            # UTF-16 对齐 + 尾部 NUL 边界（完整串，不命中更长串中间）
            if pos % 2 or pos + len(ob) + 2 > len(rsrc):
                continue
            if rsrc[pos + len(ob):pos + len(ob) + 2] != b"\x00\x00":
                continue
            if old == "Dialog" and n >= 1:      # 只改 134 的标题；139 保持原样
                n += 1
                continue
            patches.append((rva_of_offset(original, lo + pos) + IMAGE_BASE, ob, nb,
                            "对话框文字 %s -> %s" % (old, new)))
            n += 1
        seen_counts[old] = n
    missing = [old for old, n in seen_counts.items() if n == 0]
    if missing:
        raise SystemExit("对话框原文没找到：%r" % missing)
    return patches


def rva_to_offset(image: bytes, rva: int) -> int:
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    nsections = struct.unpack_from("<H", image, pe + 6)[0]
    optsize = struct.unpack_from("<H", image, pe + 20)[0]
    table = pe + 24 + optsize
    for index in range(nsections):
        off = table + index * 40
        vsize, vaddr, rsize, roff = struct.unpack_from("<IIII", image, off + 8)
        span = max(vsize, rsize)
        if vaddr <= rva < vaddr + span:
            return roff + (rva - vaddr)
    raise ValueError("RVA 0x%X 不在任何节内" % rva)


def verify(image: bytes, patches) -> None:
    """逐点校验期望字节。任一不符即抛异常，不产出可疑文件。"""
    problems = []
    for address, expect, replace, note in patches:
        if len(expect) != len(replace):
            problems.append("0x%06X 长度不一致 %d vs %d（%s）"
                            % (address, len(expect), len(replace), note))
            continue
        try:
            offset = rva_to_offset(image, address - IMAGE_BASE)
        except ValueError as error:
            problems.append("0x%06X %s" % (address, error))
            continue
        actual = image[offset:offset + len(expect)]
        if actual != expect:
            problems.append("0x%06X 期望 %s 实际 %s（%s）"
                            % (address, expect.hex(" "), actual.hex(" "), note))
    if problems:
        raise SystemExit("补丁点校验失败 %d 处：\n  %s"
                         % (len(problems), "\n  ".join(problems)))


def apply(image: bytearray, patches) -> None:
    for address, _expect, replace, _note in patches:
        offset = rva_to_offset(image, address - IMAGE_BASE)
        image[offset:offset + len(replace)] = replace


def patch_checksum(image: bytearray) -> None:
    """按 PE 规范重算 OptionalHeader.CheckSum。"""
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    opt = pe + 24
    struct.pack_into("<I", image, opt + 64, 0)
    total = 0
    length = len(image)
    for index in range(0, length - (length % 2), 2):
        total += struct.unpack_from("<H", image, index)[0]
        total = (total & 0xFFFF) + (total >> 16)
    if length % 2:
        total += image[length - 1]
        total = (total & 0xFFFF) + (total >> 16)
    total = (total & 0xFFFF) + (total >> 16)
    struct.pack_into("<I", image, opt + 64, (total + length) & 0xFFFFFFFF)


def drop_certificate(image: bytearray) -> int:
    """清掉证书目录，让工具如实报 NotSigned，而不是报更吓人的 CORRUPT。"""
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    opt = pe + 24
    security = opt + 96 + 8 * 4
    va, size = struct.unpack_from("<II", image, security)
    if not va and not size:
        return 0
    struct.pack_into("<II", image, security, 0, 0)
    return 1


def probe_section_rva(image: bytes) -> int:
    """算出新节将占用的 RVA（exe/build.sh 用它决定链接基址）。"""
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    nsections = struct.unpack_from("<H", image, pe + 6)[0]
    optsize = struct.unpack_from("<H", image, pe + 20)[0]
    opt = pe + 24
    section_align = struct.unpack_from("<I", image, opt + 32)[0]
    table = opt + optsize
    last = table + (nsections - 1) * 40
    last_vsize, last_vaddr, last_rawsize = struct.unpack_from("<III", image, last + 8)
    span = last_vaddr + max(last_vsize, last_rawsize)
    return (span + section_align - 1) // section_align * section_align


def append_section(image: bytearray, payload: bytes, name: bytes = b".ccpt",
                   entry_offset: int = 0) -> int:
    """追加载荷为新节，返回新节 RVA。"""
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    if struct.unpack_from("<H", image, pe + 24)[0] != PE32_MAGIC:
        raise ValueError("只支持 PE32")
    nsections = struct.unpack_from("<H", image, pe + 6)[0]
    optsize = struct.unpack_from("<H", image, pe + 20)[0]
    opt = pe + 24
    size_of_image = struct.unpack_from("<I", image, opt + 56)[0]
    size_of_headers = struct.unpack_from("<I", image, opt + 60)[0]
    section_align, file_align = struct.unpack_from("<II", image, opt + 32)
    table = opt + optsize
    if table + nsections * 40 + 40 > size_of_headers:
        raise ValueError("节表空间不足")

    def align_up(value, alignment):
        return (value + alignment - 1) // alignment * alignment

    new_vaddr = probe_section_rva(bytes(image))
    new_rawoff = align_up(len(image), file_align)
    new_rawsize = align_up(len(payload), file_align)

    image.extend(b"\x00" * (new_rawoff - len(image)))
    image.extend(payload)
    image.extend(b"\x00" * (new_rawsize - len(payload)))

    # 节必须可写：载荷里的 static 缓冲（g_dir / path / g_line…）都是 .bss，
    # 运行时要写入。省掉 MEM_WRITE 就是「向只读页写入」→ 0xC0000005。
    flags = 0x00000020 | 0x20000000 | 0x40000000 | 0x80000000   # CODE|EXEC|READ|WRITE
    struct.pack_into("<8sIIIIIIHHI", image, table + nsections * 40,
                     name.ljust(8, b"\x00"), len(payload), new_vaddr, new_rawsize,
                     new_rawoff, 0, 0, 0, 0, flags)
    struct.pack_into("<H", image, pe + 6, nsections + 1)
    struct.pack_into("<I", image, opt + 56,
                     max(size_of_image, align_up(new_vaddr + len(payload), section_align)))
    struct.pack_into("<I", image, opt + 4,
                     struct.unpack_from("<I", image, opt + 4)[0] + new_rawsize)
    struct.pack_into("<I", image, opt + 16, new_vaddr + entry_offset)   # AddressOfEntryPoint
    return new_vaddr


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", required=True, help="原生 cmvs32.exe")
    parser.add_argument("--payload", help=".ccpt 节机器码（exe/build.sh 产物）")
    parser.add_argument("--out", help="输出 exe")
    parser.add_argument("--report", action="store_true", help="只打印补丁点")
    parser.add_argument("--probe", action="store_true", help="只打印新节 RVA")
    parser.add_argument("--force", action="store_true", help="跳过 SHA-256 闸门")
    args = parser.parse_args()

    with open(args.input, "rb") as stream:
        original = stream.read()

    if args.probe:
        print("probe 0x%x" % probe_section_rva(original))
        return 0

    digest = hashlib.sha256(original).hexdigest()
    if digest != EXPECTED_SHA256 and not args.force:
        print("原生 exe 的 SHA-256 与适配基准不符：\n  期望 %s\n  实际 %s\n"
              "游戏可能已更新，补丁点需要重新核对。确认无误可加 --force。"
              % (EXPECTED_SHA256, digest), file=sys.stderr)
        return 1

    if args.report:
        patches = build_patch_list(original)
        for address, expect, replace, note in patches:
            print("0x%06X  %-17s -> %-24s  %s"
                  % (address, expect.hex(" "), replace.hex(" "), note))
        print("共 %d 处" % len(patches))
        return 0

    if not args.payload or not args.out:
        print("需要 --payload 与 --out（或 --report / --probe）", file=sys.stderr)
        return 2

    with open(args.payload, "rb") as stream:
        payload = stream.read()
    if not payload:
        print("payload 为空", file=sys.stderr)
        return 1

    # 入口偏移与 .bss 边界只能由 exe/build.sh 产出（它从 nm 取符号）
    sidecar = args.payload + ".info"
    if not os.path.isfile(sidecar):
        print("缺少链接信息：请先跑 exe/build.sh（它会生成 %s）" % sidecar,
              file=sys.stderr)
        return 1
    with open(sidecar, encoding="utf-8") as stream:
        info = json.load(stream)
    entry_offset = info["entry_offset"]
    payload_code_size = info["payload_size"]
    new_rva = probe_section_rva(original)
    if info.get("bss_size"):
        bss_end_rel = info["bss_start"] + info["bss_size"]
        if bss_end_rel > IMAGE_BASE + new_rva + payload_code_size:
            print("payload 未覆盖 .bss：.bss 末 0x%X > 载荷末 0x%X"
                  % (bss_end_rel, IMAGE_BASE + new_rva + payload_code_size),
                  file=sys.stderr)
            return 1
    if not 0 <= entry_offset < payload_code_size:
        print("入口偏移 %d 越界（载荷 %d 字节）" % (entry_offset, payload_code_size),
              file=sys.stderr)
        return 1

    patches = build_patch_list(original)
    verify(original, patches)

    image = bytearray(original)
    apply(image, patches)
    cleaned = drop_certificate(image)
    appended = append_section(image, payload, entry_offset=entry_offset)
    if appended != new_rva:
        raise SystemExit("新节 RVA 与探测值不一致：0x%X vs 0x%X" % (appended, new_rva))
    patch_checksum(image)

    with open(args.out, "wb") as stream:
        stream.write(bytes(image))

    print("原生 %d 字节 -> 补丁 %d 字节" % (len(original), len(image)))
    print("补丁点 %d 处；新节 RVA 0x%X（%d 字节）；入口 +0x%X"
          % (len(patches), new_rva, len(payload), entry_offset))
    print("清证书目录 %d 项；CheckSum 已重算" % cleaned)
    print("输出 %s\nsha256 %s"
          % (args.out, hashlib.sha256(bytes(image)).hexdigest()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
