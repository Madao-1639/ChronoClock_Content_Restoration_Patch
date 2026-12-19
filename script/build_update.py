"""组装 `patch/data/update/`：中文脚本（85 份）＋ 预归档素材（`resource/`）。

交付槽 `data\\update\\` 被 `data/pack/start.ps3` 注册成脚本 slot 0 与图片 slot 0，
这里放的都是**松散文件**，同名覆盖原生归档（原生 `data/pack/*.cpz` 一个字节都不动）：
  - 85 份脚本：`patch/scripts/*.ps3`（`script/build_scripts.py` 产物；未译的 3 份回退 `resource/jp_scripts`）
  - 93 张中文界面图 PB3B：`resource/ui_pb3/*.pb3`
  - 326 个 Steam 版缺失素材：`resource/r18_missing/*`（323 个 `h_*.pb3` + 3 张小图）

这些素材已是**一次性预处理产物**（见 `resource/README.md`），构建不再读取任何外部补丁/归档。

用法：
    python script/build_update.py [--out patch/data/update]
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "patch", "data", "update"))
    ap.add_argument("--scripts", default=os.path.join(ROOT, "patch", "scripts"))
    ap.add_argument("--jp", default=os.path.join(ROOT, "resource", "jp_scripts"))
    ap.add_argument("--ui", default=os.path.join(ROOT, "resource", "ui_pb3"))
    ap.add_argument("--r18", default=os.path.join(ROOT, "resource", "r18_missing"))
    args = ap.parse_args()
    out = args.out
    os.makedirs(out, exist_ok=True)

    for path, what in ((args.scripts, "patch/scripts（先跑 script/build_scripts.py）"),
                       (args.jp, "resource/jp_scripts"),
                       (args.ui, "resource/ui_pb3"),
                       (args.r18, "resource/r18_missing")):
        if not os.path.isdir(path):
            raise SystemExit("缺少目录 %s（%s）" % (path, what))

    scripts = chinese = 0
    for name in sorted(os.listdir(args.jp)):
        if not name.endswith(".ps3"):
            continue
        cn = os.path.join(args.scripts, name)
        src = cn if os.path.isfile(cn) else os.path.join(args.jp, name)
        if os.path.isfile(cn):
            chinese += 1
        shutil.copyfile(src, os.path.join(out, name))
        scripts += 1
    if scripts != 85:
        raise SystemExit("脚本 %d 份（期望 85）" % scripts)

    ui = [n for n in sorted(os.listdir(args.ui)) if n.endswith(".pb3")]
    r18 = sorted(os.listdir(args.r18))
    for n in ui:
        shutil.copyfile(os.path.join(args.ui, n), os.path.join(out, n))
    for n in r18:
        shutil.copyfile(os.path.join(args.r18, n), os.path.join(out, n))

    total = sum(os.path.getsize(os.path.join(out, n)) for n in os.listdir(out))
    print("写入 %s：中文脚本 %d/%d 份；界面图 %d 张；R18 素材 %d 个；合计 %.1f MB"
          % (os.path.relpath(out, ROOT), chinese, scripts, len(ui), len(r18), total / 1048576.0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
