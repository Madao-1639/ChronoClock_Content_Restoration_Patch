# 踩坑与复核结论

按「症状 → 根因 → 现在的做法」记。每条都是实际踩过的，不是预演。

## 1. 日文必须用 `cp932` 解/编，不能用 `shift_jis`

**症状**：`trans.txt` 有 52362 行，第一次切分只匹配到 52271 行，剩下 91 行报「正文不在任何脚本里」，内容像 `「んぅう～？」`。

**根因**：strict `shift_jis` 把 `0x8160` 解成 U+301C（WAVE DASH），而译表里写的是 U+FF5E（FULLWIDTH TILDE）。`bytes.decode("shift_jis") != "～"`，于是所有含波浪线的行都静默对不上；兜底搜索又会因为 `encode("shift_jis")` 直接抛 `UnicodeEncodeError`（`～` 编不回去）而漏掉。

**现在的做法**：所有日文侧解码/编码一律 `cp932`（Windows 的 SJIS 实现，`0x8160 → U+FF5E`）。改完只剩 1 行未匹配。

## 2. CPZ6 不是 CPZ7

**症状**：`Keys::from_header` 之后索引解出来是随机数，第一条目录记录的长度字段是 `0x6F1657AA`。

**根因**（两处都要改，缺一不可）：

- `Keys::from_header` 在 `digest()` 之后还有 `swap(0,2)`、`swap(2,3)` 两次下标交换才做异或/减法。只按 `from_header_v7` 的写法（自定义 digest 初值 + 另一组输出常数）会漏掉这两次交换。
- 外层索引的**尾部**：CPZ6 用 `i % 4` 取移位，CPZ7 用倒计数 `length - i`（x86 的 `>>` 会按 32 取模）。

**现在的做法**：`tool/cpz6.py` 独立实现，常数逐条对照 cmvs-rs 源码，并用 85 个成员的 `data_checksum` 做端到端验证。

## 3. 「文件长度不变」不能拿压缩原档当判据

**症状**：`build_scripts.py` 第一次跑报 `autodemo.ps3：编码后长度 240326 != 原文 52925`。

**根因**：原档是 LZSS 压缩的，我们按 `compressed_size = 0` 输出（引擎会跳过解码），文件必然变大。用「文件长度相等」当回读判据是错的。

**现在的做法**：判据改成「**解码后载荷长度相等** + `text_size` 相等 + 每条译文都在它原来的偏移上」。文件变大是预期行为，写进 `doc/engine-mechanics.md` §2。

## 4. `text` 段致密 ⇒ 不能「挤」，只能「挪」

**症状**：4410 行译文比原文长，第一版实现直接报「需要压到原长度」，看起来只能让译者逐行砍字。

**根因**：字符串之间没有填充可借——85 份脚本**全部**满足 `Σ(len+1) == text_size`。第一版据此得出「译文长度必须 ≤ 原文」的结论，这是**错的**：长度的天花板不是结构性的，只是「就地写入」这一条实现路线的天花板。

**现在的做法**：找到「取文本字面量」指令 `20 01 <u32 text 偏移>`，把新串追加到 text 段末尾并改写该指令的操作数（等长替换）。4410 行全部可挪、零截断。旧串原地保留，作为「万一还有别的引用形态」的降级兜底。判据见 `doc/restoration.md` §5.1。

**教训**：结论要写清「在什么前提下成立」。把「我的实现不支持」写成「结构上不支持」，会直接固化成一条错误的硬约束，再传给翻译流程。

## 4b. 三次才对的「文本引用」模型

**第一版**：只认 `20 01 <u32>` 一种字节形状，并用「大偏移命中的前 2 字节只有它（1453/1478）」当完备性依据。
→ 结论只对多数脚本成立，不是结构保证。

**第二版**：发现 `sndd04` 里还有 `00 01 <u32> 0f 02`，就把它当成「第二种取文本形态」加进重写集合，并把闸门写成「旧偏移不得再出现在任何 `0f 02` 帧里」。
→ **这是错的**，而且闸门自证：它只查我自己认的 op，查不出第三种。实测它顺手改坏了 82 份脚本里 **164 字节整数常量**——`00 01` 在整数表达式里是整数字面量，数值恰好等于某个文本偏移而已。

**第三版**：读 cmvs-rs 的字节码文法（`cmvs-core/src/bytecode.rs` + `cmvs-tooling/src/script.rs`），移植成 `tool/bytecode.py`，把「引用位置」变成语法事实：
`kind = 0x0201` 的表达式里、`tag = 0x0120` 那 4 字节；`0x0100` 是整数、`0x04xx` 是跳转，都不许碰。
`decode_layout` 顺带校验 entry / label / 跳转目标都落在指令边界——85/85 脚本解通，这是文法移植正确的证据。
闸门随之改成结构判据：**除引用操作数外 `code` 一个字节都不许变**。上面那 164 字节就是被这条挡下来的。

**教训**：

1. 能写成不变式（invariant）的检查，别写成比例。
2. 同理，能写成**文法**的定位，别写成**形状匹配**——形状是语法的影子，影子会重合。
3. 先把「我不知道语义」讲清楚，再去猜；这次的正确模型本来就在手边（同引擎的参考实现），值得先翻它一遍。

## 5. GBK 表示不了的字符必须显式列表

**症状**：`cn.encode("gbk")` 抛 `UnicodeEncodeError: '\u266a'`。

**根因**：♪（U+266A，308 处）与 䇲（U+41F2，2 处）不在 GBK 里。引擎只走 GBK + `GetGlyphOutlineA`，这类码位**永远画不出来**，等到实机发现就是豆腐块。

**现在的做法**：`resource/trans/_substitutions.txt`（`U+XXXX|替换为|原因`，数据驱动，改它不用改代码），构建期替换并打印条数。䇲 顺带改成「荚」（原译文「竹䇲鱼」是「竹荚鱼」的错字）。

## 6. 默认字体串是 `ＭＳ ゴシック`，不是 `ＭＳ 明朝`

**症状**：按 `ＭＳ 明朝` 搜 `.rdata`，0 命中，一度以为默认字体来自配置、exe 里没有可改的串。

**根因**：字符串是 `82 6C 82 72 20 83 53 83 56 83 62 83 4E` = `ＭＳ ゴシック`。凭印象搜字体名会直接落空。

**现在的做法**：`script/scan_patches.py` 里把字体串写成 `"ＭＳ ゴシック".encode("cp932")`，由程序编码，不手打字节。

## 7. 复核一份原素材补丁时发现的一处错打（反面教材）

原素材包对双字节判定打了 8 处前导字节，其中 `0x406C65` 是把 `cmp cl,0x81` 的立即数改成了 `0xFE`，而同一块的 `0x406C68`（`cmp cl,0x9F`）没动。结果是那个函数（`0x406C50`，路径切分辅助，8 个调用点全是找 `.` / `\`）的有效前导范围变成 `0xE0–0xFF`，与其它 8 处（`0x81–0xFE`）不一致。因为只用于 ASCII 路径，暂无可见后果。

**教训**：批量盲打「把所有 `0x9F` 换成 `0xFE`」这种操作必须逐点复核上下文。我们的做法是让扫描器按**完整机器码形状**配对（`cmp X,81 / jb / cmp X,9F / jbe` 与 `lea t,[X+20] / cmp t,1C`），只对配对成功的立即数字节下手，并要求条数等于基准。

## 8. 追加节必须可写，且要覆盖 `.bss`

**症状**（本项目沿用的旧账）：载荷只覆盖 `.text/.rdata` 时，第一次写 static 缓冲就是 `0xC0000005`；漏掉 `.bss` 的地址范围则变量落到映像外。

**根因**：`gcc -O2` 把未初始化 static 数组放进 `.bss`（NOBITS，文件里没有内容，但**地址范围必须被新节覆盖**），而节的 `Characteristics` 少了 `MEM_WRITE` 就是只读页。

**现在的做法**：`script/payload_build.py` 把 `.bss` 纳入 RVA 排布并填零；`build_exe.py` 给新节 `CODE|EXEC|READ|WRITE`；`check_exe.py` 把「`.bss` 末址 ≤ 节末址」「节可写」列成硬判据。

## 9. BMP 要看「数据行序」而不是头里的符号

**症状**：原素材的 `Project/*.pb3.bmp` 共 93 张，90 张 `biHeight < 0`（声明 top-down），3 张 `biHeight > 0`（声明 bottom-up）：`dialog_chip`、`iconconfig`、`music_auto_chip`。

**第一版判断**（错的）：以为「两组必然有一组上下颠倒」，把 3 张判成翻的。

**实测**：把 `dialog_chip.pb3.bmp` 的像素按文件顺序当 top-down 摊开，文字是正的（「是否保存？」「是否读取？」…）；按 BMP 头声明当 bottom-up 摊开，文字是倒的。**即像素数据一律是 top-down，那 3 张只是头里的 `biHeight` 符号写错了。**

**为什么对游戏没影响**：补丁的 DLL 是「跳过 54 字节头，剩下直接交给引擎」，`biHeight` 根本不参与；只有**按 BMP 规范打开的工具**（Pillow、看图软件、缩略图）才会把它显示成倒的。

**教训**：判定素材方向要用「内容看起来对不对」这一手实测，而不是拿元数据推因果；元数据可能和历史遗留的写法不一致。本项目自己出图时按引擎消费的顺序写，头字段只求自洽。

## 10. 本机 `mamba run` 在 Git Bash 下不可用

**症状**：`mamba run -n EDA python …` 报 `libmamba Error opening for writing "D:\miniforge3\condabin\mamba.bat": Permission denied`，并把命令交给 cmd 之后被 `%` 等字符打断。

**现在的做法**：本机直接用环境解释器绝对路径 `D:/miniforge3/envs/EDA/python.exe`（同一环境，等价）；文档里对外仍写 `mamba run -n EDA python`。

## 11. 引擎改用 GBK 后，**没翻译**的日文串也必须转成 GBK

**症状**：主菜单放着不动进入自动演示（`cdemo.ps3`），台词和窗口标题全是「偟偰偺…」式乱码；
而点击 START 后的正文（`snky01.ps3`）一切正常。标题栏 `- プロローグ -` 显示成 `- 傆亅僩僈僌 -`。

**根因**：译表 `trans.txt` 只覆盖 52381 条串；`cdemo.ps3` 有 212 条、`snhprev.ps3` 606 条、
`hscene`/`intcode`/`op` 全脚本没被译表覆盖。`build_scripts.py` 只改译表行——剩下的**原样是 SJIS 字节**。
引擎已经被我们改成 GBK（charset 0x86 + 双字节判定），于是 SJIS 字节被两两配成别的汉字：
`82 B5`（し）→ GBK `偟`。原素材的运行时 DLL 是「查不到就留 SJIS」+ 引擎 SJIS → 日文正常显示；
我们静态写死，就必须把没译的串也转成 GBK（日文本身没问题，编码必须是 GBK）。

**处置**：`build_scripts.py` 在写回译文后再扫一遍：对未写过的串 `cp932` 解出 → 代入
`_substitutions.txt`（`U+30FB` ・→·、`U+266A` ♪→～）→ GBK 编回；等长就地、变长重定位。
实测 827 条全部转成功、引用抽查 121587 条全是 GBK。字体子集同步重建（4027 → 5128 字）。

**同时修掉的**：标题栏分隔符是 `.rdata` 里的 SJIS 全角空格 `81 40`（`lstrcatA` 两处），
GBK 下解成「号」（`ChronoClock[ver.1.01e]号 - 序章１ -`）。改成 `A1 A1`（GBK 全角空格）即可。

**教训**：

1. 「译表覆盖全部串」不能假设——要单独核对：`非 ASCII 串数 vs 译表行数`（`cdemo` 217 vs 5 一眼可见）。
2. 排查时最初用「cp932 解出含假名」当「还是 SJIS」的判据，把 relocated 行留下的旧 JP 串也算进来了
   （4912 条假阳性）—— 判据要针对**被引用的当前串**（走 `bytecode.text_references`）而不是整段 text。
3. 字体子集依赖「全部 GBK 文本」——转码后必须重建字体，否则新出现的假名/汉字是空白。

## 12. 现场补译的一贯做法：先搬原译（多数票），再只翻缺的

`cdemo.ps3` 的 212 条未译串里 **179 条能在全语料里按「同一句日文」直接找到原译**
（同文同译）；名录/名牌等 33 条里绝大多数是专名映射（`み　う→美　羽`、`　満　→　满　`、
`Ｄ・Ｄ→Ｄ·Ｄ`、`ク　ロ→柯罗`），真缺的只有 `- オートデモ -` 1 条。
按「同句找原译 → 名牌取多数票 → 缺的才新译（subagent 复核）」走，称呼/标点天然与全作一致，
也避免同一句日文出现两种译法。


## 13. 注音 `{base/読み}` 要补回；**译者括注一个都不能删**

**背景**：JP 语料 68 行 / 99 处 `{base/読み}`，派生译表只留了 18 行，50 行被译者抹平
（`snky01 52CE`：`クロの{時計/クロック}` → 「柯罗的怀表」）。引擎本来开着 ruby
（每份脚本 14 处 `0x114` 等），所以不是引擎不支持，是文本里没写。

**现在的做法**（用户定的口径）：88 行全部补回 `resource/trans/*.ps3.txt`——`読み` 用日文原文**不翻译**；
旁点（`・`）**拆一字一点**（`{AB/・・}` → `{A/·}{B/·}`），因为 ruby 是小字居中画在 base 上方，
`{AB/··}` 的两个点会居在 AB 中间、与字不对齐；非旁点保持单组 `{中文base/原読み}`。

**踩坑（用户反驳 AI）**：第一版让 subagent 顺手把译者在中文里加的括注
（`（车站/终点）`、`（注：出自日本传说八艘飞）`、`（糯米团子胜于赏花：…）`、`（小满的未来）`、
`（天使/小满）` 等）当成「ruby 翻译的重复」删了，被用户否决：
**「禁止删除括注！这是给读者补充知识的」**。定稿改为**只加不删**：ruby 与括注并存
（`向着{车站/ゴール}（车站/终点）一点点地缓慢前进。`）。ruby 换回日文原文后，
括注正好替读不懂假名的读者给中文释义，更不能删。

**保留的小改字**（为让 base 落在中文上）：`snkr05 4563` 柯罗→`{翻译/クロ}`、
`snmc01 52D0` 拐→`{诱/·}{拐/·}`（JP 两个旁点 token）、`snmc03 6161` 补「的{类型/たち}」、
`snky21 44F1` `♪`→`～`（GBK 无 `♪`，`_substitutions.txt` 规定）。

**实机验证**：临时把 `snky01.ps3` `0x8F3` 改成 `那一天，在学校里最接近{天空/クロック}的地方。`
→ 序章第一句的「天空」上方显示小字 `クロック`（居中），测完还原。

## 14. 另一份旧版素材包能不能补缺口？

**结论：不能补 R18 素材/64 位/UI 串，但提供了中文界面图的源 BMP。**
它与主素材包同源：`trans.txt` 完全相同（52361 行）、运行时组件字节相同（官方 exe + 壳 +
hook `CreateFontA/W`、`CreateFileW/ReadFile`、`MessageBoxW`、`SetWindowTextA` 的 DLL，
读 `Project\trans.txt` 与 `Project\*.bmp`）。因为日文原版游戏自带 R18 素材，这个素材包
**不带任何 data/pack**；当时以为缺的 `bg401a1..j1`、`sf01.cmv`、`mv03.cmv`、`snow10.pb3`
后来对完整日文原版核对：原版也没有（死引用，见 `doc/restoration.md` §7.2）。
其 exe 是 32 位（0x14c），不是 64 位解；trans.txt 不含 exe 里 75 条有效 SJIS UI 串，
DLL 里也没有译文表。

**能用的是 `Project/*.pb3.bmp`**：中文界面图（93 张裸 BGRA BMP）。但**旧版的 Project 是旧版**：
缺 `music_auto_chip.pb3.bmp`，`dialog_chip` 是 1280×720（Steam 本体同名 pb3 是 1024×720）、
`iconconfig` 也不同；所以取**适配 Steam 版的 `Project/`**（尺寸与本体逐一相符）。编码成 PB3B
（`tool/pb3.py`）落 `data/update/`，经 `start.ps3` 的图片 slot 0 覆盖 `chip.cpz` 同名原图；
实机 SYSTEM 画面中文确认。

**踩的小坑**：`Project/*.bmp` 用 PIL 读出转 RGBA 直接喂 `pb3.encode` 前，必须先拿本体 `chip.cpz`
同名 pb3 的 `width/height/bpp` 对一遍（16 张原图是 24bpp，BMP 全是 32bpp；`dialog_chip` 两版
宽度差 256 像素，对不上就是版本拿错）。`tool/pb3.py` 的 `decode` 对原 `chip.cpz` 压缩图会解出
噪声（旧 LZSS 距离公式错）；修好后能干净解出原图。

## 15. 界面图编码：通道序 = B,G,R,A、alpha 不能丢；一份 `dialog_chip` 源图本身是坏图

**通道**：PB3B 的四个平面按文件序就是 **B, G, R, A**（与 BMP 32bpp 像素字节同序）。
`tool/pb3.py` 的 `encode/decode` 参数名叫 `rgba` 但它直接按平面序存取。第一版 `build_ui.py`
走 `PIL.Image.open().convert("RGBA")` 转手：① PIL 把 32bpp BMP 当 RGB、**丢第 4 字节 alpha**；
② 再按 RGBA 喂 encode → R/B 互换。实机现象：设置页整屏金色变蓝、调节条/按钮黑底、
游戏上方快捷条白底+白色方块。改成直接解析 BMP 原始字节（`height<0` 顶向下，否则逐行翻转，
保持 BGRA 原序）后，`config02` 与本体 pb3 解码逐通道对上（B↔B mean diff 11 / G 14.9 / R 10.6），
实机设置页色彩/透明恢复正常。**32bpp 的原图必须保留 BMP 第 4 字节**（它就是要的 alpha 平面，
如 config02 与解码原图 alpha 分布几乎一致）；24bpp 的原图（16 张）仍编成 24bpp。

**外部素材的运行时加载方式**：运行时组件 hook 文件读取，把 `Project\<name>.pb3.bmp` 读进来，
跳过 54 字节 BMP 头，把裸像素交给引擎——**不做通道转换、也不翻转**，所以 BMP 必须本身就是
引擎要的「B,G,R,A + 顶向下」格式（另一份旧版的 `dialog_chip` 是 1280×720、内容与 Steam
1024×720 同坐标）。

**exit 的坑（源素材自身的 bug）**：适配 Steam 版的那份 `Project/dialog_chip.pb3.bmp` 是**坏图**：
文字整层左右镜像（「要退出游戏吗？」显示成镜像字），布局（左侧是/否按钮、右侧 14 条选项）却正常；
另一份旧版素材的 `Project/dialog_chip.pb3.bmp` 文字正常（1280 宽，多出右侧空白）。
Steam 原版 `dialog_chip.pb3` 是 1024×720 与 1280 图同坐标，所以 `build_ui.py --dialog-bmp <日文原版那份>`
按左侧裁到 1024 宽即可用（与原图 alpha IoU 0.86、RGB 平均差 8.7，说明对齐）。其余 92 张仍取 Steam
版 `Project/`（日文原版那份缺 `music_auto_chip` 且 `iconconfig` 是旧版）。

**`tool/pb3.py` 的 LZSS 解码 bug**：初版 `_lzss_decode` 的引用距离写成 `length - offset`，而引擎
（cmvs-rs `pb3.rs::lzss_prefix`）是环形缓冲 `((2014 + length) - offset) & 2047`（0 当 2048）。
用旧版解本体压缩图全是噪声（当初以为原 pb3 解不了）；修好后能干净解出本体 `chip.cpz` 的
`config02`/`dialog_chip`/`message_log1` 等原图（也用于核对通道序与 alpha）。

## 16. 字体选择对话框：标题乱码/日文选项/字体列表只剩等宽字体、思源黑体不出现

症状（用户反馈）：设置页点「字体选择」→ 小窗口标题 `僼僅儞僩偺慖戰`（SJIS 被当 GBK），
选项是日文（決定/取り消し），列表只有 Consolas/新宋体 等等宽字体十来个，自带思源黑体不在。

定位：
- 对话框是 exe 自己的 RT_DIALOG（资源 136，标题串在 `.rdata 0x54A444`），
  `enum` 回调 `0x47B390` 里 `test al,1; je skip` 把 `lfPitchAndFamily & 1`（FIXED_PITCH）
  以外的字体全部丢掉 → 只剩等宽字体；思源黑体是 VARIABLE_PITCH(0x22) 被滤。
- 引擎 `EnumFontFamiliesExA` 用 `lfCharSet = 0`（ANSI_CHARSET）；用 ctypes 复现：
  charset 0 枚举 308 项、和截图列表逐项吻合。我们的子集字体 `OS/2.ulCodePageRange1`
  只有 0x70000（874/932/936），GDI 不在 charset 0 里列它；补上 Latin1 位 `|= 1` 后
  charset 0 枚举 310 项并出现 `思源黑体`（`EnumFontFamiliesExA` 实测）。
- 对话框里的 決定(&Y)/取り消し(&N)/各种说明文字是 RT_DIALOG 模板里的 **UTF-16 日文**；
  模板字符串必须**等长替换**（改短会让后续字段错位）→ 不足补 U+3000 空格。
- 另发现 `.rdata 0x547xxx-0x54Axxx` 一带有 75 条有效 SJIS UI 串（`ゲームを終了させますか？`、
  `セーブの確認`、`フォントの選択`、`上記のデータに上書きしますか？`…）是 MessageBox/窗口标题的
  文案，GBK 下全是乱码。

处置（已进 `build_exe.py`）：`0x47B3F4` 4 字节 NOP 去过滤；`0x54A444` SJIS→GBK「选择字体」；
`DIALOG_STRINGS` 33 处 UTF-16 等长替换（132–138 对话框）；`STRING_GBK` 42 条原位覆写；
`build_font.py` 补 `ulCodePageRange1 |= 0x00000001`；32 位补丁点合计 118 处、64 位 132 处。

后续：`.rdata` 的 75 条有效串里 42 条玩家可见文案已原位覆写为 GBK（见 §18 / `doc/restoration.md` §3.4），余 30 条在有意识保留之列（见 `doc/restoration.md` §10）；对话框 139（启动设置）、147（调试）保持日文。

## 17. 源 BMP 的 height 符号不能信：一律按顶向下读（iconconfig / music_auto_chip 曾上下颠倒）

现象：BGM 起播时弹出的曲名图上下倒置（用户反馈）；顺带查出 `iconconfig` 也是倒的。
原因：93 张 `Project/*.pb3.bmp` 里 90 张 `height<0`（顶向下）、3 张 `height>0`
（dialog/iconconfig/music_auto_chip）。`build_ui.read_bmp` 一开始按标准 BMP 对 `height>0`
做行翻转 —— 但用修好的 `pb3.decode` 和本体 `chip.cpz` 原图比对（alpha+灰度小图相关性）发现：
这 3 张的像素其实是**顶向下存放**（按标准翻转后反而 vflip 匹配 0.995/0.809/0.981），
是原素材写 BMP 时 height 写错的产物。现 `read_bmp` 一律不翻转（按存放顺序读）。
校验：`iconconfig`/`music_auto_chip` 现在与本体原图 normal 相关 0.995 / 0.809；实机 BGM 弹出方向正常。

## 18. 对话框资源替换：必须整串匹配（尾部 NUL 对齐）；139/147 不必译

**整串匹配**：`DIALOG_STRINGS` 最初用 `rsrc.find(utf16(old))` 全局替换，结果 `設定音量`
命中了长句 `設定音量が[100%]の場合は機能停止となります。` 的前缀、`基準値`/`文字単位`/
`減衰値` 也命中了 138 里的公式行——把长句改坏了（补丁点 39 里混进 6 个越界命中）。
现改为要求 **UTF-16 对齐 + 尾部 NUL**（完整串）才替换，33 处；并在 `verify`/`check_exe`
之外又核了一遍对话框 token 表。教训：资源里的「字符串替换」永远要做边界校验。

**139/147 不做**：139=启动时的分辨率/渲染设置（`GC_AspectRatioFilter` 那套配置入口，Steam
直启看不到）、147=文本调试（由 `%s_%d.dvg` 调试路径打开）。玩家可见的提示框不是它们：
in-game 确认框走 `dialog_chip.pb3` 图 + 引擎自绘文字；Windows 弹窗走 `MessageBoxA` +
`.rdata` 的 SJIS 串（那 75 条才是主角）。所以 139/147 留日文即可；`Dialog` 这个占位标题
也只改 134 那处，139 保持原样。

**与同类静态改写方案的关系**：同类实现也把引擎内嵌 SJIS 字面量在 `.rdata` 原位覆写为 GBK，
并明确「全角转换表 & `.rsrc` UTF-16 不动」（UTF-16 不走 ACP、不会乱码）。我们的补充：
（1）额外把 `.rsrc` RT_DIALOG 132–138 的 UTF-16 日文等长替换（用户实机点开字体选择对话框
看到日文选项才做，等长 + 尾部 NUL 校验）；（2）`.rdata` 75 条里 42 条玩家可见文案已覆写，
余 30 条有意识保留（假名表/彩蛋/调试/环境报告等，见 `doc/restoration.md` §10）。

## 19. 原生 x64 补丁：数据表可复用，代码点要按 x64 指令形态重扫

- `.rdata` 42 条 SJIS、`.rsrc` 33 处对话框 UTF-16、`ＭＳ ゴシック` 4 处、字体标题串：x64
  镜像里全都在（地址不同），`STRING_GBK`/`DIALOG_STRINGS` 原表 + 同一扫描规则直接命中（42/33，0 例外）。
- x64 代码形态差异（靠 objdump + 字节模式扫）：
  - double-byte：`80 f9 9f` / `41 80 f8 9f` 8 处 + 配对 `3c 1c` / `80 f9 1c`；
  - 标点禁则：x64 编译成 `mov r14d/r15d/r12d/eax, 0x8141/...`（30 处，9+7+7+7）而不是
    32 位那种 `mov; cmp` 连在一起；**只按字节盲扫会误中大量 `b8..bf` 随机字节**（第一次
    扫到 132 处里报 6 个错位），改为用 objdump 把 30 个 `mov` 地址核死成 `PROHIBIT_SITES`
    表（`script/build_exe64.py`）并逐点验字节。
  - CreateFontA charset：x64 第 9 参走栈 `[rsp+0x40]`（`c7 44 24 40 00 00 00 00` 共 6 处，
    其中 4 处后面窗口 80 字节内有指向 CreateFontA IAT 的 `ff 15`；另 2 处同字节形态但不调
    CreateFontA，必须按调用目标筛）。
  - 字体对话框回调：`0x14008AE42 movzx eax,[rcx+0x1b]; test al,1; je` → 改 4 字节 NOP。
  - 标题分隔符：`.rdata` 里 `81 40` 出现 5 次，只有 `0x1400D8E20` 被两处 `lea rdx,[rip+…]`
    引用（对应 32 位 `lstrcatA` 的两处），按 xref 定死。
- 链接：`exe/build64.sh` 里第一版漏改了一个 `$work/exe_section.o`（指向旧 32 位 object），
  entry 偏移算成 0xb0（实际 0xf0）→ 两处 nm 检查不一致才暴露；入口地址/入口点校验
  （`payload+0x%x`、`AddressOfEntryPoint`）必须保留。`payload_build.py` 不需改（节表偏移同）；
  `append_section.py` 的 probe 已支持 PE32+。
- `.ccpt` x64 载荷 10016 B（`.text` 928 / `.rdata` 192 / `.bss` 1824），IAT VA 用
  0x1400D4148/0x1400D41xx（GetModuleFileNameA/FindFirstFileA/FindClose/LoadLibraryA/GetProcAddress…）。
