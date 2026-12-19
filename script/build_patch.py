"""组装 `patch/`（可直接拷进游戏根目录的安装形态）并做清单自检。

产物布局（**每个位置都由引擎的查找路径决定**，见 doc/restoration.md §2、doc/engine-mechanics.md §3）：

    patch/
      cmvs32.exe              中文支持（118 处静态改写 + .ccpt 节：字体注册）
      cmvs64.exe              原生 x64 产物（Steam appinfo 两个 default 启动项，
                              64 位系统取 cmvs64.exe；见 doc/restoration.md §3.5）
      font/*.ttf              随包字体，运行期 AddFontResourceEx(FR_PRIVATE) 注册
      data/pack/start.ps3     改过：注册 data\\update\\ 为脚本 slot 0 与图片 slot 0
      data/update/*.ps3       85 份脚本（除 `intcode.ps3` 无文本外均已中文）
      data/update/*.pb3 等    326 个 Steam 版缺失素材（323 个 `h_*.pb3` + 3 图）
                              + 93 张中文界面图（预归档在 resource/ui_pb3/，PB3B）

前置产物：
    patch/cmvs32.exe          <- script/build_exe.py
    patch/font/*.ttf          <- script/build_font.py
    patch/data/pack/start.ps3 <- script/build_start.py
    patch/data/update/*       <- script/build_update.py

用法：
    python script/build_patch.py
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main() -> int:
    patch = os.path.join(ROOT, "patch")
    exe = os.path.join(patch, "cmvs32.exe")
    exe64 = os.path.join(patch, "cmvs64.exe")
    font_dir = os.path.join(patch, "font")
    start = os.path.join(patch, "data", "pack", "start.ps3")
    update = os.path.join(patch, "data", "update")

    for path, what in ((exe, "patch/cmvs32.exe（先跑 exe/build.sh + script/build_exe.py）"),
                       (exe64, "patch/cmvs64.exe（先跑 exe/build64.sh + script/build_exe64.py）"),
                       (font_dir, "patch/font/（先跑 script/build_font.py）"),
                       (start, "patch/data/pack/start.ps3（先跑 script/build_start.py）"),
                       (update, "patch/data/update/（先跑 script/build_update.py）")):
        if not os.path.exists(path):
            raise SystemExit("缺少 %s" % what)

    ttf = sorted(n for n in os.listdir(font_dir) if n.lower().endswith(".ttf"))
    upd = sorted(os.listdir(update))
    ps3 = [n for n in upd if n.lower().endswith(".ps3")]
    pb3 = [n for n in upd if n.lower().endswith(".pb3")]
    if len(ps3) != 85:
        raise SystemExit("patch/data/update 里脚本 %d 份，期望 85" % len(ps3))
    if len(pb3) != 416:
        raise SystemExit("patch/data/update 里 pb3 %d 个，期望 416（323 R18 素材 + 93 中文界面图）" % len(pb3))

    print("cmvs32.exe   %9d 字节  sha256 %s" % (os.path.getsize(exe), sha256(exe)[:16]))
    print("cmvs64.exe   %9d 字节  sha256 %s（原生 x64 补丁）"
          % (os.path.getsize(exe64), sha256(exe64)[:16]))
    print("font         %d 个 ttf，合计 %d 字节"
          % (len(ttf), sum(os.path.getsize(os.path.join(font_dir, n)) for n in ttf)))
    print("start.ps3    %9d 字节  sha256 %s"
          % (os.path.getsize(start), sha256(start)[:16]))
    print("data/update  %d 个文件：%d ps3 + %d pb3 + %d 其它，合计 %.1f MB"
          % (len(upd), len(ps3), len(pb3), len(upd) - len(ps3) - len(pb3),
             sum(os.path.getsize(os.path.join(update, n)) for n in upd) / 1048576.0))

    print("\n安装（把 patch/ 下所有内容复制到游戏根目录，覆盖同名文件）：")
    print("  cmvs32.exe / cmvs64.exe        -> <游戏目录>/")
    print("  font/                          -> <游戏目录>/font/")
    print("  data/pack/start.ps3            -> <游戏目录>/data/pack/start.ps3")
    print("  data/update/                   -> <游戏目录>/data/update/")
    print("卸载：Steam 验证游戏完整性 + 删除 font/ 与 data/update/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
