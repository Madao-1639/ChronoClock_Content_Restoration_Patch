# 柯罗的怀表 简中补丁 ＋ R18 内容还原（Steam 版）

## 项目目的

为 Steam 版《クロノクロック / ChronoClock》（appid 539660，CMVS 引擎，CPZ6 数据包）产出：

1. **简体中文补丁** —— 硬性要求：Steam 直接启动（时长统计/云存档正常）、安装＝复制文件、卸载＝Steam 验证完整性。
2. **R18 内容还原** —— Steam 版缺失成人内容，缺失部分只出现在后日谈里。缺失素材已核对并预处理到 `resource/r18_missing/`（326 个），原始脚本在 `resource/jp_scripts/`。

**构建输入全部在仓库内**：原生文件备份在 `backup/`（不入库），预处理产物在 `resource/`（除 `trans/` 外不入库）；构建链只读这两处 + 仓库脚本。不读取外部补丁/下载。

## 技术背景（结论速查）

引擎机制见 `doc/engine-mechanics.md`（容器/字节码/槽位/编码通路/GDI 字体/ruby/PB3B）；补丁设计、内容还原与待译清单见 `doc/restoration.md`；踩坑与复核见 `doc/lessons-learned.md`。

| 项 | 结论 |
|---|---|
| 引擎 | Steam 版给两个原生 exe：`cmvs32.exe`（PE32/i386，sha `8b17ea40…`，ImageBase `0x400000`，`SizeOfImage 0x1FD000`）与 `cmvs64.exe`（PE32+/AMD64，sha `927b0805…`，ImageBase `0x140000000`）；均无 `.reloc`、无 `DYNAMIC_BASE`、无有效签名。64 位系统拉起 `cmvs64.exe` |
| 数据容器 | **CPZ6**：64 B 头（字段全部 XOR 掩码）+ 目录索引 + 文件索引 + 成员区；成员逐个加密、带密文校验和（失败会弹窗退出）。读取见 `tool/cpz6.py`，对 `backup/script.cpz` 85 个成员 85/85 校验通过 |
| 脚本容器 | **PS2A**：`"PS2A" + 48 B 头 + 字节变换 + 可选 LZSS`；`compressed_size = 0` 时引擎完全跳过 LZSS，所以补丁脚本可以不压缩（`tool/ps3.py`，85/85 往返一致） |
| 槽位 | Steam 启动链：`cmvs.cfg` 的 `SCRIPT_INIT_PATH = data\pack\` → 加载 `data/pack/start.ps3`，由它的 text 段挂载：`data\music\`、`data\video\`、`save\`、`data\pack\{script,se,voice2,voice,chip,bg,event,stand,up,balloon,ps,video}.cpz`、`data\icon\01..06.cur`、`intproc.ps3`/`intcode.ps3`/`main.ps3`。图片 slot 0/7/8/9 空、脚本 slot 1–4 空。exe 里没有任何路径串 |
| 首次脚本位置 | `cmvs.cfg` 的 `[CMVS_SYSTEM_MAIN] SCRIPT_INIT_PATH`（`data\pack\` → `data/pack/start.ps3`）；Steam 版的路径在 `cmvs.cfg` 而不是 `initial.cfg` |
| 中文字形 | 只有 `CreateFontA`（32 位：4 处 charset 槽位 `0x44F3CD/0x44F45D/0x44F52A/0x44F56A`；64 位：4 处 `mov dword [rsp+0x40],0`）+ `GetGlyphOutlineA`。转码只看 `LOGFONT.charset`：`0x80`=SJIS / `0x86`=GB2312 |
| 生效通路 | **改 exe + 追加 `.ccpt` 节**（运行期只做字体注册）：`cmvs32.exe` 118 处等长改写、`cmvs64.exe` 132 处等长改写；另改 `data/pack/start.ps3` 挂 `data\update\` 为 slot 0。依据见 `doc/restoration.md` §2–§3（引擎机制见 `doc/engine-mechanics.md` §3–§4） |
| 补丁点（32 位） | **118 处** = 扫描 40（双字节判定 8 对 16、标点禁则 16、`CreateFontA` charset 4、默认字体串 4）+ 显式 3（标题分隔符 `0x54A3A8`、字体对话框 pitch 过滤 `0x47B3F4`、对话框标题 `0x54A444`）+ `DIALOG_STRINGS` 33 处（RT_DIALOG UTF-16 等长替换）+ `STRING_GBK` 42 条（`.rdata` SJIS→GBK 原位覆写） |
| 补丁点（64 位） | **132 处** = 数据/资源 81（同表：42 + 33 + 4 字体串 + 1 标题 + 1 分隔符）+ 代码 51（双字节 16 + 标点禁则 30（`mov r32,imm32` 形态）+ charset 4 + pitch 过滤 1） |
| 版本闸门 | 构建期比对原生 exe 整文件 SHA-256（32 位 `8b17ea40…`、64 位 `927b0805…`）＋各自全部补丁点期望字节，任一不符即拒绝产出 |
| 字体 | 随包思源黑体 CN（Medium+Bold，子集 4921 字，OFL），`AddFontResourceExA(FR_PRIVATE)` 注册。四条硬性要求（TrueType 轮廓、GBK 族名、族名＝`CreateFontA` 用名、垂直度量 1em）见 `doc/engine-mechanics.md` §4.4（实现见 `doc/restoration.md` §4）；`OS/2.ulCodePageRange1` 含 Latin1 位（否则 ANSI_CHARSET 枚举看不到） |
| 标题栏 | 标题**字符串**随 `start.ps3` 翻（`build_start.py` 把 `ChronoClock[ver.1.01e]` 就地改为 `柯罗的怀表[ver.1.01e]`）；标题拼接用的 `.rdata` 分隔符 `81 40`→`A1 A1` 仍需 exe 各 1 处补丁 |
| 界面图 | 93 张已预处理为 PB3B 归档在 `resource/ui_pb3/`（全字面 531 MB；通道 B,G,R,A 原样、保留 alpha、BMP 一律顶向下、2 处烘字对调）→ `build_update.py` 复制进 `data/update/`（图片 slot 0） |
| 注音 | 引擎有 ruby 通路：每份脚本 14 处 `0x114`（ruby on）+ `0x115/6/7`；JP 68 行/99 处 `{base/読み}`（译表侧 88 行含重复引用）已全部补回：`読み` 用日文原文不翻译、旁点 `・` 拆**一字一点** `{A/·}{B/·}`、**译者括注一个不删**（机制见 `doc/engine-mechanics.md` §5；还原规则见 `doc/restoration.md` §5.3） |
| 文本写入 | **装得下就地写、装不下重定位**：就地写＝回原偏移补 `\0`；重定位＝新串追加到 text 段末尾，改写 bytecode 里字符串表达式（`kind=0x0201`）中 `tag=0x0120` 字面量的操作数。引用位置由 `tool/bytecode.py`（移植 cmvs-rs 字节码文法）给出，不靠字节形状猜；`code_size` 不变，仅被重定位串的引用操作数 4 字节改写。旧串原地保留作降级兜底 |

## 工程约定

### 1. 文档同步要求

| 改动 | 必须更新 |
|---|---|
| 引擎行为、容器/字节码文法、槽位、编码通路、GDI 字体、ruby、PB3B | `doc/engine-mechanics.md` |
| 补丁设计、补丁点/地址、交付槽、内容还原、待译清单 | `doc/restoration.md` |
| 踩坑与返工教训（含「用户反驳 AI」的案例） | `doc/lessons-learned.md` |
| 安装/卸载、交付形态、完成进度 | `README.md` |
| 阶段目标、工程约定、环境 | `AGENTS.md` |

文档只写**当前成立的最新结论**，每条结论必须带验证依据（可复跑的命令或文件指针）。

### 2. 去隐私化

本机路径不进跟踪文件：`AGENTS.md`、`doc/`、`README.md` 与脚本示例里一律用 `<游戏目录>` / `<备份目录>` / `<工具链>` 占位符；实际取值只记在**不入库**的 `AGENTS.local.md`（`*.local.*` 已 gitignore）。

### 3. 目录与脚本组织

```
backup/     原生文件备份（cmvs32.exe / cmvs64.exe / script.cpz / start.ps3；不入库）
tool/       长期复用的库（cpz6 / ps3 / bytecode / pb3）
script/     构建脚本（build_scripts、build_font、build_exe、build_exe64、build_start、
            build_update、build_patch、check_exe、check_exe64、scan_patches、
            append_section、payload_build）
exe/        `.ccpt` 节 C 源码与构建（section.c + build.sh；section64.c + build64.sh）
doc/        知识文档
resource/   预处理产物（jp_scripts、trans、ui_pb3、r18_missing、font_src、manifest；
            除 trans/ 外不入库）
patch/      构建输出（安装按 README 的表复制；整目录不入库）
tmp/        临时文件：普通临时内容任务结束即清理；`tmp/preprocess/` 是**一次性预处理脚本**
            （保留本机、不入库，不属于构建链）
releases/   发布压缩包（不入库）
```

- 所有脚本用相对项目根的路径，从项目根执行。
- 预处理产物归档在 `resource/`，不再从头处理外部输入；对应的一次性脚本放 `tmp/preprocess/`，不入库。
- 补丁自身文件**不放进 `data/`**：只有引擎会读的（`.ps3`、`.cpz`、`.pb3`）才进 `data/`，其余（exe、`font/`）放游戏根。发布版不写日志；调试构建的 `chronoclock_cn.log` 也只落游戏根。

### 4. 脚本开发规范

- **幂等**：重复运行不得产生不同结果。
- **语料即源**：不建旁路覆盖表；要改译文就改 `resource/trans/`。
- **回读校验**：任何写操作之后必须重新解析产物并断言与预期一致（PS2A 往返、切分后的每条译文都在它原来的偏移上、exe 补丁点逐点等于目标字节、GBK 字面量回读）。
- **报错优先**：名字对不上、尺寸不符、magic 不对、译文超长，一律打印后跳过或抛异常，禁止静默写出可疑文件。
- **不可静默截断**：`build_scripts.py --truncate` 仅作「超长且无任何 `20 01` 引用」行的兜底（当前构建 0 截断、不触发），触发时会落 `resource/trans/_truncated.txt`。

### 5. 编码约定

- 中文文本一律 **GBK**：脚本 `text` 段、字体族名、写进 exe 的默认字体串、标题栏分隔符。**译表没覆盖的日文串也必须转成 GBK**（SJIS 字节在 GBK 引擎下会变成乱码）。
- **日文按 `cp932` 解/编，不要用 `shift_jis`**：strict `shift_jis` 把 `0x8160` 解成 U+301C，而译表写的是 U+FF5E「～」，会让所有含波浪线的行静默对不上（`doc/lessons-learned.md` §1）。
- GBK 表示不了的字符（如 U+266A ♪）必须在 `resource/trans/_substitutions.txt` 里给出替代写法，构建期替换并记账。
- 发布版不含日志功能：`exe/section.c` / `section64.c` 的日志代码在 `#ifdef CNPATCH_DEBUG` 内，只在 `--debug` 调试构建时生效，发布产物里连日志字符串都没有。调试构建的 `chronoclock_cn.log` 是 GBK、键值用 `\t` 分隔。发布版运行期**不要**用 `printf` 到 stdout（Steam 直启没有控制台）。
- 二进制补丁脚本一律 `128` 列内、注释写「期望字节 + 目标字节 + 为什么」。

### 6. Commit message

用 **Conventional Commits**，中文书写。scope 用小写模块名（`cpz6` / `ps3` / `font` / `patch` / `exe` / `doc`），多个用逗号分隔。

```
<type>(<scope>): <简述>

- <高层结论或取舍，一行一条>
```

- `type`：`feat` / `fix` / `refactor` / `docs` / `chore` / `test`。
- **代码标识符、路径、命令、常量一律用反引号包裹**：`tool/cpz6.py`、`0x9F→0xFE`、`--out patch/scripts`。
- `body` 只写结论与取舍，不复述 diff；判据与复验步骤由 `doc/` 承载。
- **未经明确许可不要 commit**（工作区改动默认处于未提交状态）。

### 7. 安全与备份

- **原生数据只读**：`data/pack/*.cpz`、`data/image/**`、`data/code/**`、`mog*.dll` 一律不写、不替换。
- **允许改动的原生产物**：`cmvs32.exe`、`cmvs64.exe`（在原生 exe 上追加 `.ccpt` 节 + 等长字节改写，原有节/导入表/资源原地保留）与 `data/pack/start.ps3`（追加 `data\update\` 的注册与跳转重定位）。其余原生文件一律不动。
- 恢复原生状态 ＝ Steam 验证游戏完整性（会还原两个 exe 与 `start.ps3`）；`font/` 与 `data/update/` 是新增文件需手动删除。
- 不动 `cmvs.cfg` / `initial.cfg`（引擎退出会写回，改了也会被覆盖）。
- 所有构建产物先写到项目目录（`patch/`），再按安装步骤复制进游戏目录；绝不直接在游戏目录里构建。
- 不把游戏素材/预处理产物提交进仓库：`backup/`、`resource/`（除 `trans/`）、`patch/`、`releases/`、`tmp/` 均在 `.gitignore`。发布包里的 exe 只能由 `script/build_exe.py` / `script/build_exe64.py` 从 `backup/` 里的原生副本产出。

### 8. 测试与验收

每个阶段结束前：跑该阶段校验脚本 → 人工实机确认 → 更新文档 → 清理 `tmp/`（`tmp/preprocess/` 除外）。

- **离线闸**（可自动化）：`tool/ps3.py` 往返、`tool/cpz6.py` 成员校验和、`script/build_scripts.py --report`（超长/错位计数）、`script/check_exe.py`（32 位：PE 结构 / 导入表不变 / 118 处补丁点 / 无越界改写 / CheckSum / `.bss` 被节覆盖且可写）、`script/check_exe64.py`（64 位：同判据 / 132 处）。
- **游戏内确认**（人工）：剧情对白、菜单/设置/存读档贴图、标题栏、存档退出再进、后日谈 R18 段落。

## 环境要求

- **Python**：3.12，需 `fonttools`（字体子集）。conda 环境名见 `AGENTS.local.md`。
- **C 工具链**：32 位 MinGW-w64（`i686-w64-mingw32-gcc` + `ld -m i386pe`）与 64 位（`x86_64-w64-mingw32-gcc` + `ld -m i386pep`）。
  - 32 位：`M2W64_BIN="<工具链32>/bin" bash exe/build.sh <备份目录>/cmvs32.exe [--debug]`
    → `python script/build_exe.py --input <备份目录>/cmvs32.exe --payload tmp/build/exe_payload.bin --out patch/cmvs32.exe`
    → `python script/check_exe.py --original <备份目录>/cmvs32.exe --patched patch/cmvs32.exe --info tmp/build/exe_payload.bin.info`
  - 64 位：`M2W64_BIN="<工具链64>/bin" bash exe/build64.sh <备份目录>/cmvs64.exe`
    → `python script/build_exe64.py --input <备份目录>/cmvs64.exe --payload tmp/build/exe_payload64.bin --out patch/cmvs64.exe`
    → `python script/check_exe64.py --original <备份目录>/cmvs64.exe --patched patch/cmvs64.exe --info tmp/build/exe_payload64.bin.info`
  - 补丁点核对：`python script/scan_patches.py --input <备份目录>/cmvs32.exe --check`
  - 调 binutils（`nm`/`objdump`）一律加 `LC_ALL=C`，否则中文 locale 下输出是 GBK。
- **构建输入**：`backup/`（原生 `cmvs32.exe` / `cmvs64.exe` / `script.cpz` / `start.ps3`，本机备份、不入库）+ `resource/`（预处理产物，除 `trans/` 外不入库）；`<游戏目录>` 仅用于安装与实机验收。

## 参考资料

- [cmvs-rs](https://github.com/Weiss-UltimateSavior/cmvs-rs)：CPZ6/CPZ7、PB3B 与**脚本字节码文法**的参考实现（`tool/cpz6.py` 移植其 `cpz6.rs` + `crypto.rs`；`tool/bytecode.py` 移植其 `bytecode.rs` + `cmvs-tooling/script.rs`；`STRING_CAPACITY` 取自 `machine.rs`）。
- [GARbro](https://github.com/morkt/GARbro)：`ArcFormats/Cmvs/ArcCPZ.cs` 是 CPZ5/6/7 的另一份独立实现，可用作交叉验证。
