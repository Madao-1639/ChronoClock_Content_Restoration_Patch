# resource —— 构建用的本地产物（除 `trans/` 外不入库）

构建不读取任何外部补丁/下载：原生文件备份在仓库根 `backup/`，其余输入都在这里。
`resource/` 下的内容全部由 `.gitignore` 忽略（仅 `README.md` 与 `trans/` 入库）。

| 目录 / 文件 | 内容 | 来源（一次性预处理，产物归档于此） | 入库 |
|---|---|---|---|
| `jp_scripts/*.ps3` | **85 份**日文原档脚本（PS2A） | 从原版 `script.cpz` 解出 | 否 |
| `trans/<脚本>.ps3.txt` | 译文表（按脚本切分：`偏移\|日文\|中文`），84 份 | 一次性对齐脚本（`tmp/preprocess/split_translation.py`） | **是** |
| `trans/_substitutions.txt` | GBK 无法表示字符的替换表（人工维护） | — | **是** |
| `trans/_conflicts.txt` / `_unmatched.txt` / `_normalized.txt` | 切分/对齐审计记录（unmatched 0 行；normalized 2 行；conflicts 为同一偏移多译的取舍记录） | — | **是** |
| `trans/_overlong.txt` | 超长且无可改引用的行（仅出现这种情况时生成，当前不存在） | `build_scripts.py --report` | **是** |
| `ui_pb3/*.pb3` | 93 张中文界面图（PB3B 全字面，已修通道/alpha/上下翻转） | 一次性预处理（`tmp/preprocess/build_ui.py`） | 否 |
| `r18_missing/*` | 326 个 Steam 版缺失的 JP 素材（323 个 `h_*.pb3` + 3 张 `h_mak02_04a.{bmp,jpg,png}`） | 与 Steam 归档差集（`tmp/preprocess/inventory_cpz.py` / `diff_manifest.py`） | 否 |
| `font_src/SourceHanSansCN-{Medium,Bold}.otf` | 思源黑体 CN 源（SIL OFL） | 拷贝 | 否 |
| `manifest/diff_orig_vs_steam.txt` | 完整日文原版 vs Steam 的逐成员差额（event 326、script 1、chip 94 sizeDiff、update.cpz 8） | 索引清点 | 否 |
| `manifest/dead_references.txt` | 90 个脚本引用但两边都没有的文件名（死引用核对） | 引用扫描 | 否 |

- **一次性预处理脚本不入库**，保留在 `tmp/preprocess/`（`split_translation.py`、`build_ui.py`、`inventory_cpz.py`、`diff_manifest.py`）；构建链只读本目录与 `backup/`。
- `resource/trans/` 是唯一需要版本控制的人工/语料成果：有了它 + `resource/jp_scripts/` 就能重出全部中文脚本。
