# 补丁方案与内容还原（Restoration）

本文记录本项目对 Steam 版的补丁设计、内容还原结果与待译清单；
纯引擎/系统事实（容器、字节码文法、槽位、编码通路、GDI 字体行为、ruby、PB3B）见
`doc/engine-mechanics.md`，踩坑与返工教训见 `doc/lessons-learned.md`。

## 1. 交付目标与约束

- Steam 直接启动：时长统计与云存档按进程/相对路径，与 exe 内容无关。
- 安装 ＝ 复制文件，卸载 ＝ Steam 验证完整性。
- 原生数据（`data/pack/*.cpz`、`data/image/**`、`data/code/**`）只读；允许改动的原生产物是
  `cmvs32.exe`、`cmvs64.exe` 与 `data/pack/start.ps3`。

## 2. 交付形态：覆盖槽 `data\update\`

原版没有 update 槽位，只增文件无法覆盖。改 `data/pack/start.ps3`（`script/build_start.py`，
SHA-256 `0d783440…` 闸门）：

1. text 段末尾追加 `data\update\`（436 → 449 B）；
2. 在 `push 'intproc.ps3'` 指令前插入 10 条指令（52 字节）：

   ```
   EXPR(0x201)'data\update\' ; 0x0430 ; EXPR(0x100)0 ; 0x0430 ; system 0x2011   （图片 slot 0）
   EXPR(0x201)'data\update\' ; 0x0430 ; EXPR(0x100)0 ; 0x0430 ; system 0x2010   （脚本 slot 0，覆盖原 script.cpz）
   ```
3. 插入点之后的全部跳转/分支目标按插入字节数修正（`script/build_start.py`）。

结果：`data/update/` 的 85 份脚本（含 82 中文）与 326 个补充素材（323 个 `h_*.pb3` + 3 图）+
93 张界面图优先命中（slot 0 首个命中即胜，机制见 `engine-mechanics.md` §3）；原 `script.cpz`
未改也未再用。`resource/jp_scripts/start.ps3` 是 JP 1.05 的布局（`data\code\` 等，Steam 没有
这些目录），不能拿来用。

## 3. 中文 exe 补丁（静态改写）

**为什么改 exe 而不是 DLL 注入**：中文需要的改动都是 `.text` 里的立即数，DLL 注入也只能在运行期
改同一批字节——把闸门从构建期挪到运行期，收益为零、风险显著上升（装在错误地址上不会报错）。
本 exe 适合静态改写：固定基址（无 `.reloc`、`DllCharacteristics = 0x8100` 不含 `DYNAMIC_BASE`）、
所有改动等长、入口可以自己占。

### 3.1 32 位 `cmvs32.exe`：118 处等长改写

| 类 | 处数 | 地址（VA） | 打法 |
|---|---|---|---|
| 双字节前导 | 8 | `0x405D47 0x406C2B 0x406C6A 0x406CA7 0x406CE6 0x406D56 0x406F97 0x407767` | 立即数字节 `0x9F→0xFE` |
| 双字节上界 | 8 | `0x405D53 0x406C31 0x406C72 0x406CAF 0x406CEE 0x406D5E 0x406F9F 0x40776F` | 立即数字节 `0x1C→0x1E` |
| 标点禁则 | 16 | `0x42922D 0x429237 0x429241 0x42924B` / `0x429468 0x429476 0x429484 0x429492` / `0x450A2C 0x450A36 0x450A40 0x450A4A` / `0x450C04 0x450C12 0x450C20 0x450C2E` | `mov r32,imm32` 的 imm 低 2 字节：`8141→A1A2`、`8142→A1A3`、`8176→A1B9`、`8178→A1BB` |
| charset | 4 | `0x44F3CD 0x44F45D 0x44F52A 0x44F56A` | `6A 00 90 90 90` → `68 86 00 00 00`（`0x86` = GB2312） |
| 默认字体串 | 4 | `0x54813C 0x549CA0 0x57C0C0 0x57CAC0` | SJIS `ＭＳ ゴシック`(13 B) → GBK `思源黑体` + `\0` 填满 13 B |
| 标题栏分隔符 | 1 | `.rdata` `0x54A3A8` | `81 40`→`A1 A1`（GBK 全角空格；两处 `lstrcatA` 引用 `0x45DEC5`/`0x465E28`） |
| 字体对话框 pitch 过滤 | 1 | `0x47B3F4` | `a8 01 74 e6` → `90 90 90 90`（去掉 FIXED_PITCH 过滤） |
| 字体对话框标题 | 1 | `.rdata` `0x54A444` | SJIS `フォントの選択`(14 B) → GBK `选择字体` + `\0` 填满 |
| RT_DIALOG 资源译文 | 33 | `.rsrc`（132/133/135/136/137/138） | UTF-16 日文等长替换中文（不足补 U+3000） |
| `.rdata` SJIS→GBK | 42 | `.rdata` 边界唯一命中 | 玩家可见确认/告警文案原位覆写 GBK |

- 扫描：`script/scan_patches.py` 按机器码特征全段扫描 40 处（双字节 8 对、禁则 16、charset 4、
  默认字体串 4），不按函数遍历、不手抄地址，条数不符即拒绝构建。
- 闸门（`script/build_exe.py`）：原生 exe 整文件 SHA-256 必须为
  `8b17ea40eff4f0949ad910487cf6de3597fa8072b0302a4229c8aa48fd80b876`；118 处逐点校验期望字节；
  扫描器条数断言 8/8/16/4/4。
- 产物闸（`script/check_exe.py`）：PE32/i386/ImageBase、节数 +1 且 `.ccpt` 可写可执行、入口落在节内、
  导入表逐项不变、118 处等于目标字节、节内容无越界改写、CheckSum 一致、`.bss` 被 `.ccpt` 覆盖，
  并做 SJIS→GBK 字面量的 GBK 回读。

### 3.2 `.ccpt` 节（运行期只做字体注册）

运行期唯一必须做的事是注册随包字体：exe 的 GDI32 没有 `AddFontResource*`，引擎不扫字体目录，
所以用 `AddFontResourceExA(FR_PRIVATE)` 私有注册（不写系统字体目录，卸载即消失）。实现
（`exe/section.c`，占据 `AddressOfEntryPoint`）：

1. 从 IAT 固定槽位取 `GetModuleFileNameA`(`0x54720C`)/`FindFirstFileA`(`0x547290`)/
   `FindClose`(`0x547294`)/`LoadLibraryA`(`0x547144`)/`GetProcAddress`(`0x5471F0`)；
2. `FindNextFileA` 与 `AddFontResourceExA` 无静态导入：分别从 `kernel32.dll`/`gdi32.dll` 走
   `GetProcAddress` 现取；
3. 扫 `<exe目录>\font\*.ttf`，逐个 `AddFontResourceExA(path, FR_PRIVATE, 0)`；
4. 尾跳原生入口（`0x400000 + 0x12D2B8`），由它做 CRT 初始化。

新节三个硬性要求：**可写**（static 缓冲在 `.bss`）、**覆盖 `.bss` 地址范围**（本作 1824 B）、
`SizeOfImage` 容纳到 `.bss` 末尾。

### 3.3 字体选择对话框与标题

引擎字体选择对话框（RT_DIALOG 136）的四个问题与处置：

1. 列表极少 + 思源黑体不在：回调 `0x47B3F4` 只收 `lfPitchAndFamily & 1` 字体 → 4 字节 NOP 去过滤；
2. 思源黑体不在 ANSI 枚举里：枚举 `lfCharSet = 0` → `script/build_font.py` 给
   `OS/2.ulCodePageRange1` 补 `|= 0x00000001`（Latin1；枚举 310 项含 `思源黑体`，ctypes 实测）；
3. 标题乱码：`0x46FE92` 把 `.rdata 0x54A444` 的 SJIS `フォントの選択` 设为标题 → 同长换 GBK `选择字体`；
4. 对话框正文 UTF-16 日文（资源 132–138）：`DIALOG_STRINGS` 等长替换 33 处（匹配需 UTF-16 对齐 +
   尾部 NUL；`Dialog` 只换 134 的标题）。139（启动设置）/147（文本调试）正常游玩不可及，保持日文。

### 3.4 `.rdata` SJIS 字面量 → GBK 原位覆写

`STRING_GBK` 表（42 条）把玩家可见的确认/告警文本在 `.rdata` 原位覆写为 GBK：
`GBK+NUL` ≤ 原 `SJIS+NUL` 槽长，余下补 `00`；要求前一个字节是 NUL、后一个字节是 NUL（整串匹配，
避免 `ファイル異常` 命中 `パックファイル異常`），且 `.rdata` 内唯一命中。未动（仍 SJIS，正常游玩
路径外）：假名排序表 4、彩蛋 4、开发调试串 4、引擎名 1、系统信息/环境报告行约 15、
`ファイル異常`（无前导 NUL 边界）、`無題 - メモ帳`。

### 3.5 原生 x64 补丁（`cmvs64.exe`，132 处）

Steam 64 位系统拉起原生 `cmvs64.exe`（PE32+，ImageBase `0x140000000`，sha256 `927b0805…`）。
产出：`script/build_exe64.py` + `exe/section64.c`/`exe/build64.sh`。

- 数据/资源 81 处（同表）：`STRING_GBK` 42、`DIALOG_STRINGS` 33、字体串 4、标题 1、分隔符 1
  （`0x1400D8E20`）。
- 代码 51 处（x64 指令形态不同，逐点重扫）：
  - 双字节判定 16：`cmp cl/r8b,0x9F` 8 处→0xFE、配对 `cmp al/cl,0x1C` 8 处→0x1E；
  - 标点禁则 30：`mov r32,imm32`（`8141×9 / 8142×7 / 8176×7 / 8178×7`，`41 be/bf/bc` 与 `b8`
    两种编码）→ GBK 对应值；地址表 `script/build_exe64.py::PROHIBIT_SITES`；
  - charset 4：`mov dword [rsp+0x40], 0` → imm `0x86`（按调用目标 = CreateFontA IAT 筛）；
  - pitch 过滤 1：`0x14008AE46` `a8 01 74 df` → `90×4`。
- `.ccpt` x64 载荷（`exe/section64.c`，Win64 ABI、IAT VA `0x1400D41xx`）：`ld -m i386pep
  --disable-reloc-section`，新节 RVA `0x173000`、入口 `+0xF0`、payload 10016 B，`.bss`
  `0x140175000..0x140175720` 被覆盖。
- 校验：`script/check_exe64.py` 同判据；产物 sha256 `750b41ee…`；实机启动、Data Load 界面中文。

## 4. 随包字体

`script/build_font.py` 以 `resource/font_src/SourceHanSansCN-{Medium,Bold}.otf` 为源，按
`patch/scripts` 实际用字子集化为 TrueType（glyf），写 GBK 族名「思源黑体」，`OS/2` 补 Latin1
码页位，`usWinAscent/Descent` 与 `hhea` 归一到 1em（880/-120），`fsType=0` (OFL)，当前 4937 字。
四条硬性约束（TrueType 轮廓 / GBK 族名 / 显示名=CreateFontA 用名 / 1em 行框）见
`engine-mechanics.md` §4.4。

## 5. 文本与译文处理

### 5.1 写入策略：装得下就地写，装不下重定位

`text` 段是致密 `串\0串\0…`（85 份全部 `Σ(len+1) == text_size`），没有空隙可借：

- **装得下 → 就地写入**：译文写回原偏移，余下补 `\0`；`text_size` / `code` 不动。
- **装不下 → 重定位**：新串追加到 text 段末尾（不改已有串偏移），再把 bytecode 里
  `20 01 <旧偏移>` 操作数改成新偏移（等长替换；引用位置由 `tool/bytecode.py` 文法给出，见
  `engine-mechanics.md` §2）。旧的日文串原地保留作降级兜底（万一引用形态漏识别，解到日文原文而非空/踩内存）。

完备性闸（`script/build_scripts.py::verify`）：重新 `decode_layout`；每条译文在应在偏移
（可全角/半角归一化）；除被重定位串的引用操作数 4 字节外 `code` 逐字节不变；每个被改引用指向新偏移、
旧偏移不再被引用、旧串内容未变；引用总数不变；字符串拼接长度 ≤ `STRING_CAPACITY = 1023`
（当前最大合计远低于上限）。现状：**4455 行超长译文全部重定位、零截断**（`snky01` text
43962 → 49292 字节；`code_size` 不变）；无引用可改的行才落 `_overlong.txt`，仅此时需 `--truncate`
（当前 0 行）。

### 5.2 未译日文串也必须转成 GBK

`resource/trans/` 未覆盖的串（`hscene`/`intcode`/`op` 与少量残余短句/标点，见 §10）编码必须是 GBK：
`decode(cp932)` → 代入 `resource/trans/_substitutions.txt`（`U+30FB ・→·`、`U+266A ♪→～`、
`U+41F2→荚`）→ `encode(gbk)`；等长就地、变长同套重定位。当前实测 13 条转码、0 失败。
字体子集随 `patch/scripts` 重建（当前 4937 字），漏字会空白/豆腐；重定位遗留的旧串仍为 SJIS 是兜底。

### 5.3 注音 `{base/読み}` 还原

引擎 ruby 通路（`engine-mechanics.md` §5）开启。语料：JP 侧 68 行 / 99 处 `{base/読み}`
（`sndd02` 等 44 份脚本）；`resource/trans/*.ps3.txt` 已全部补齐（译表侧 88 行含重复引用；
如 `snky01 52CE` 的 `クロの{時計/クロック}` 对应 `{怀表/クロック}`）。规则：

1. **読み 用日文原文，不翻译**（片假名照写，`・`(U+30FB) 落 `·`(U+00B7)）；
2. **旁点拆一字一点**：`{AB/··}` → `{A/·}{B/·}`（ruby 小字居中在 base 上方，`{AB/··}` 两点会居中
   在 AB 正中、与字不对齐）；`{八/はっ}{艘/そう}{跳/と}` 这类逐字注音保持多组；
3. **译者全角括号注释一个不删**：ruby 与括注并存（例 `向着{车站/ゴール}（车站/终点）一点点地缓慢前进。`、
   `（注：出自日本传说八艘飞）`、`（糯米团子胜于赏花：…）`），括注是给读者的知识补充。

顺带改字（让 base 落在中文上）：`snkr05 4563` 柯罗→`{翻译/クロ}`、`snmc01 52D0` 拐→`{诱/·}{拐/·}`、
`snmc03 6161` 补「的{类型/たち}」、`snky21 44F1` `♪`→`～`。
实机确认：临时把 `snky01.ps3` 0x8F3 改成 `那一天，在学校里最接近{天空/クロック}的地方。`，
序章第一句「天空」上方显示小字 `クロック`（居中）；测完还原。

## 6. 标题栏

- 窗口标题前缀取 `data/pack/start.ps3` text 段 `0x16C` 的串（Steam 版英文 `ChronoClock[ver.1.01e]`），
  `script/build_start.py` 按译表 `start.ps3`（`クロノクロック` → `柯罗的怀表`）就地写为
  `柯罗的怀表[ver.1.01e]`（槽位 23 B / GBK 21 B）。
- 标题栏分隔符 `81 40` → `A1 A1`（见 §3.1）。
- 标题画面上的 logo 是图片（`chip`/`title` 图），不是文本。

## 7. R18 内容还原

### 7.1 文本范围

R18 场景是**独立剧本**：

| 脚本 | text 段 | 说明 |
|---|---|---|
| `snhdd01/02` | 39281 / 29561 | 单人线 |
| `snhkr01/02` | 36141 / 31886 | |
| `snhmk01/02` | 36802 / 31417 | |
| `snhmc01/02` | 35967 / 39086 | |
| `snhms01/02` | 38715 / 39072 | |
| `snhmu01/02` | 41700 / 39764 | |
| `snhprev` | 29531 | 预览/回想 |
| `hscene.ps3` | 2442 | **纯调度**：只含 `\wc`/`\ws` 与素材名，没有台词 |

这 13 份 `snh*` 在 `resource/trans/` 均有译文；`hscene.ps3` 无台词可翻。

### 7.2 素材范围与核对结论

对**完整日文原版**（`data/pack` 12 个归档 + `update.cpz` + 松散文件）与 Steam 版逐成员核对：

- Steam 真正缺的原版成员只有 **`event.cpz` 326 个**（323 个 `h_*.pb3` + `h_mak02_04a.{bmp,jpg,png}`）
  与 **`script.cpz` 的 `snhprev.ps3`**（已并入 `resource/jp_scripts/` 85 份）→ 326 个素材归档在
  `resource/r18_missing/`；
- `chip.cpz`：JP 原版与 Steam 成员各 213、名称一致，其中 94 个同名成员大小不同（Steam 的 UI 图为其
  自身版本；中文界面图按 Steam 尺寸另编，见 §9）；
- 原版另有 **`update.cpz`**（8 个 v1.05 覆盖成员：`dialog_chip` `ev_mis07d` `ev_mis07z2` `music_chip`
  `music_auto_chip` `intproc.ps3` `menu.ps3` `snky21.ps3`），Steam 没有该归档、**未纳入**：3 个脚本
  用主档版本且译文对齐主档（`intproc`/`menu` 字符串无差，`snky21` 仅 1 条串不同），2 张 event 图
  沿用 Steam 版。清单见 `resource/manifest/diff_orig_vs_steam.txt`；
- 脚本里出现过的 `bg401a1..j1`（10 张）、`sf01.cmv`、`mv03.cmv`、`snow10.pb3` 等 **90 个文件名在完整
  日文原版里也不存在**（所有归档与松散文件均无）——它们是脚本静态资源/开关分支里的死引用，
  **不是缺失素材**；原版自身同样没有这些文件而正常运行，不涉及引擎容错。名单见
  `resource/manifest/dead_references.txt`。

### 7.3 还原路径

一次性清点+差集（脚本在 `tmp/preprocess/`，不入库）→ 产物归档 `resource/r18_missing/` →
`script/build_update.py` 复制到 `patch/data/update/`（slot 0 优先命中；原生归档不动）。
不做整包替换（1.65 GB 重分发，且会被 Steam 完整性校验重下）。

## 8. 自动演示 `cdemo.ps3`

`cdemo.ps3`（idle 自动演示）共 217 行中文，在 `resource/trans/cdemo.ps3.txt`：179 行按同一句日文
从全语料搬用原译（多数票：`み　う→美　羽` 1067:3、`　満　→　满　` 2650:1、`Ｄ・Ｄ→Ｄ·Ｄ`）；
名牌/纯英文串（`真　琴` `美　咲` `ク　ロ` 等，原样或 `柯罗`）按专名映射；1 条新译
`0x8D3 - オートデモ -` → `- 自动演示 -`；`build_scripts` 逐字校验通过。

## 9. 界面图（PB3B）：93 张中文界面

93 张中文界面源图（裸 32 位 BGRA BMP）经一次性预处理编成 PB3B type 1，归档在 `resource/ui_pb3/`
（531 MB，全字面）。`script/build_update.py` 复制进 `patch/data/update/`，由 `start.ps3` 的图片
slot 0 同名覆盖 `chip.cpz` 原图（原归档一字不动）。引擎不校验 checksum、不要求 LZSS 回头引；
代价是体积（见 README 债务）。

预处理要点（脚本 `tmp/preprocess/build_ui.py`，不入库）：
- PB3B 平面序是 **B,G,R,A**（与 32bpp BMP 原始字节同序）→ 直接解析 BMP 原始字节，不经过 PIL
  （PIL 会丢第 4 字节 alpha 且 RGBA/BGRA 会反，`lessons-learned.md` §15）；
- BMP 的 height 正负不可信：一律按顶向下读（§17）；
- `dialog_chip` 取文字正常的版本（另一份源图文字整层镜像坏图），裁到 1024 宽（§15）；
- 2 处已烘进按钮图的文字整块换位（`config01` 全屏/窗口、`config02` 强/弱，§18）；
- 尺寸/位深与 Steam 本体 `chip.cpz` 同名 PB3B 逐一核对（16 张 24bpp 保持 24，其余 32），
  每张 `pb3.decode` 逐像素回读。
已实机确认：设置页/读档界面中文、字体显示正常。

## 10. 待译/未中文化清单（当前状态）

### 10.1 exe `.rdata` 的 SJIS UI 串：余 30 条保留 SJIS

`.rdata` 共 75 条有效 SJIS 串（另 14 条扫描噪声不计）：
- 42 条玩家可见的确认/告警文案已在 `build_exe.py::STRING_GBK` 原位覆写 GBK（`build_exe64.py` 同表复用）✅；
- 3 条字体相关（`フォントの選択`→`选择字体`、2 处 `ＭＳ ゴシック`→`思源黑体`）单独处理 ✅；
- **余下 30 条有意保留 SJIS**（正常游玩路径外）：假名排序表 4（`0x547BB8/0x547BDC/0x547C00/0x547C24`，
  数据表不能动）；彩蛋 4（`0x547600`、`0x549048`、`0x54A1E0`、`0x54A298`）；开发调试 4
  （`0x54774C テキストデバッグ`、`0x547760`、`0x547784`、`0x5477A0`）；引擎名 1（`0x547D78`）；
  系统信息/环境报告行约 15（`0x54ACFC..0x54EB48`）；`ファイル異常`（无前导 NUL 边界，未动）与
  `0x54A88C 無題 - メモ帳`。

### 10.2 RT_DIALOG 资源（UTF-16）：仅剩 139、147

- 132–138 已译 ✅（`DIALOG_STRINGS` 33 处，等长替换不足补 U+3000；`Dialog` 只换 134 的标题）；
- **139**（`設定変更を反映してゲーム起動`，约 30 条）：启动时分辨率/主显示器/插值设置，Steam 直启不可及，保持日文；
- **147**（`テキストデバッグ`，约 13 条）：文本调试对话框，正常游玩不可及，保持日文。

### 10.3 脚本残余未译串：13 条（`build_scripts.py --report` 的「未译串转码 13 条」）

可读的 7 条短句/标题：
- `hscene.ps3`：`- Ｈシーン -`
- `intproc.ps3`：`幽霊？`、`　満？`
- `omake.ps3`：`- ＥＴＣ鑑賞 -`、`- 音楽鑑賞 -`
- `op.ps3`：`- オープニング -`
- `snhdd01.ps3`：`Ｄ・Ｄの胸を支えるように手を伸ばす。`

另 6 条为纯标点/空白（`intproc.ps3` 的 `？？？`/全角空白 2 条、`snhprev.ps3` 的 `「…………」`×4），
SJIS→GBK 转码后显示一致，无需翻译。`snhprev.ps3` 616 条已补齐（14 原有 + 591 现译复用 + 3 并列取一 +
8 新译）；其余 84 份脚本除上述 7 条外均已中文（`intcode.ps3` 无可译文本）。
