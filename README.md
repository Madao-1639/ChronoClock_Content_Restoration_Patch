# 柯罗的怀表 简中补丁 ＋ R18 内容还原

Steam 版《クロノクロック / ChronoClock》（appid 539660）的**简体中文补丁**与**成人内容还原补丁**。

- 安装 ＝ 把 `patch/` 里的内容复制进游戏根目录；
- 卸载 ＝ Steam「验证游戏完整性」；
- **构建不依赖外部补丁/下载**：译文在 `resource/trans/`，预处理素材在 `resource/`（界面图 / R18 缺失素材 / 字体源），原生文件备份在仓库根 `backup/`（不入库）。

工程约定与结论速查见 `AGENTS.md`，引擎事实见 `doc/engine-mechanics.md`，补丁设计/内容还原/验证见 `doc/restoration.md`。

## 安装

1. 关闭 Steam；
2. 按下表把 `patch/` 下的内容复制到 `<游戏目录>/`（同名覆盖；`patch/scripts/` 是构建中间输入，**不要复制**）：

   | patch/ | 落点 | 说明 |
   |---|---|---|
   | `cmvs32.exe` / `cmvs64.exe` | `<游戏目录>/` | 两份各自架构的产物：`cmvs32.exe`（PE32/i386，118 处补丁）与 `cmvs64.exe`（原生 PE32+/AMD64，132 处补丁）；Steam 64 位系统拉起 `cmvs64.exe` |
   | `font/*.ttf` | `<游戏目录>/font/` | 思源黑体 CN Medium+Bold（子集 4937 字），启动时以 `AddFontResourceEx(FR_PRIVATE)` 注册，不写系统字体目录 |
   | `data/pack/start.ps3` | `<游戏目录>/data/pack/start.ps3` | 改过：把 `data\update\` 注册成脚本 slot 0 与图片 slot 0 |
   | `data/update/*.ps3` | `<游戏目录>/data/update/` | 85 份脚本（82 份中文 + 3 份日文原样转 GBK） |
   | `data/update/*.pb3` 等 | `<游戏目录>/data/update/` | 326 个 Steam 版缺失的 JP 素材（323 个 `h_*.pb3` + 3 张 `h_mak02_04a.{bmp,jpg,png}`）+ 93 张中文界面图（PB3B） |

3. 从 Steam 正常启动游戏。

> 不改 `cmvs.cfg` / `initial.cfg`（引擎退出会写回）；`data/pack/*.cpz` 原档一个字节都不动。

## 卸载

Steam → 该游戏 → 属性 → 已安装文件 → **验证游戏完整性**（还原 `cmvs32.exe` / `cmvs64.exe` / `data/pack/start.ps3`）；
`font/` 与 `data/update/` 是新增文件，需手动删除。

## 交付形态：覆盖槽 `data\update\`（已实机验证）

Steam 版 `cmvs.cfg` 的 `SCRIPT_INIT_PATH = data\pack\` → 加载 `data/pack/start.ps3`（散文件）。
原版 `start.ps3` 的脚本/图片槽位只注册归档（`data\pack\script.cpz` 是脚本 slot 0；图片 slot 1..6 = chip/bg/event/stand/up/balloon；**脚本/图片 slot 0 空缺**；另有 music/video/save/icon/公共脚本 等注册）。我们**只改 `data/pack/start.ps3`**（结构性的最小改动，见 `doc/restoration.md` §2）：

- text 段末尾追加字符串 `data\update\`；
- 在 `push 'intproc.ps3'` 前插入 10 条指令（52 字节）：

  ```
  push "data\update\" → 0x0430 → push 0 → 0x0430 → system 0x2011   （图片 slot 0）
  push "data\update\" → 0x0430 → push 0 → 0x0430 → system 0x2010   （脚本 slot 0，覆盖原 script.cpz）
  ```
- 插入点之后的所有跳转目标 +52 字节重定位（`script/build_start.py`）。

查找规则是「slot 0 起逐个试、首个命中即胜」（cmvs-rs `resources.rs::RegisteredResources::read`：
以 `\` 结尾的路径按目录读文件，否则按底层 CPZ 归档读）。所以 `data/update/` 里的文件优先，
找不到的落回原生归档。原 `script.cpz` 未改也未再用（85 份脚本覆盖了 Steam 的 84 份名字）。

## 当前进度

| 阶段 | 状态 | 证据 |
|---|---|---|
| 工程骨架与约定 | 完成 | 本文件 + `AGENTS.md` |
| CPZ6 读取 | 完成 | `tool/cpz6.py`：`backup/script.cpz` 85 个成员全部通过成员校验和（产出一份到 `resource/jp_scripts/`） |
| PS2A 编解码 / 字节码文法 | 完成 | `tool/ps3.py`（85/85 往返一致）、`tool/bytecode.py`（85/85 `decode_layout` 通过） |
| 译文与脚本解耦 | 完成 | 译表按脚本切分后存 `resource/trans/` 82 份（一次性对齐脚本在 `tmp/preprocess/`）；0 行未匹配 |
| 中文脚本产出 | 完成 | `script/build_scripts.py`：85 份、53195 行中文；就地 48740 + 重定位 4455；未译日文串 SJIS→GBK 转码 13 条；`snhprev.ps3` 616 行补齐（14 保留 + 591 现译复用 + 3 并列取一 + 8 新译）；JP 注音 68 行/99 处（译表侧 88 行含重复引用）全部补回（`doc/restoration.md` §5.3） |
| 引擎侧中文支持 | 完成（实机已验） | `cmvs32.exe`：118 处等长改写 + `.ccpt`；原生 `cmvs64.exe`：132 处等长改写 + x64 `.ccpt`；`check_exe.py`/`check_exe64.py` 全通过 |
| 随包字体 | 完成 | 思源黑体 Medium+Bold 子集 4937 字，行框 1.000em（源在 `resource/font_src/`） |
| 交付槽 `data/update` | 完成（实机已验） | `build_start.py` 改 `data/pack/start.ps3`（注册 `data\\update\\` + 标题改 `柯罗的怀表[ver.1.01e]`）；实机：标题栏 `柯罗的怀表[ver.1.01e]　- 自动演示 -`、序章正文中文、自动演示中文 |
| 注音（ruby） | 完成（实机已验） | JP 68 行/99 处 `{base/読み}` 已全补回（読み用日文原文、旁点一字一点、括注不删）；`snky01` 0x8F3 临时改 `{天空/クロック}` 实机显示正常 |
| 界面图中文化 | 完成（实机已验） | `resource/ui_pb3/` 93 张 PB3B（531 MB 全字面；通道 B,G,R,A 原样、保留 alpha、BMP 一律顶向下、2 处烘字对调修正）→ `data/update/`；实机设置页/读档画面中文 |
| R18 内容还原 | 素材已装入，待实机走到后日谈确认 | `resource/r18_missing/` 326 个（323 个 `h_*.pb3` + 3 图）→ `data/update/` |
| 64 位原生 exe | 完成（实机已验） | `exe/build64.sh` + `script/build_exe64.py` + `script/check_exe64.py`；原生 `cmvs64.exe`（sha `927b0805…`）→ `patch/cmvs64.exe` sha `750b41ee…`；实机启动/读档界面正常 |
| 实机验收（全流程） | 部分 | 标题菜单 / 序章 / 自动演示 / 设置 / 读档界面已确认；H 场景未逐项走 |

## 已知债务

1. **`hscene` / `intcode` / `op` 三份无译文**：原文保留（已转 GBK）。`hscene` 是纯调度、`intcode` 是 H 场景控制脚本（含构图/演出表）、`op` 是片头调度——没有普通台词。剩余零散短句 13 条（见 `doc/restoration.md` §10）。
2. **exe 内嵌 SJIS UI 串**：`.rdata` 里 75 条有效串，42 条玩家可见确认/告警文案已原位覆写为 GBK，另 3 条字体相关单独处理；余 **30 条**保留 SJIS（假名排序表 4、彩蛋 4、开发调试 4、引擎名 1、系统信息/环境报告行等 15、`ファイル異常`、`無題 - メモ帳`），均在正常游玩路径外（`doc/restoration.md` §10）。
3. **`h_*` 素材实机未验证**：已装入 `data/update/`，H 场景尚未走到确认渲染（PB3B 解码/尺寸只做过离线验证）。
4. **未纳入 JP 原版 `update.cpz` 的 8 个 v1.05 覆盖成员**（`dialog_chip` `ev_mis07d` `ev_mis07z2` `music_chip` `music_auto_chip` `intproc.ps3` `menu.ps3` `snky21.ps3`）：Steam 版没有该归档；其中 3 个脚本交付的是主档版本（译文对齐主档；`intproc`/`menu` 字符串无差，`snky21` 仅 1 条串不同），2 张 event 图沿用 Steam 版。
5. **`patch/data/update` 1.07 GB**：93 张中文界面图走全字面 PB3B（531 MB），比原 `chip.cpz` 大；引擎允许不压缩，若要瘦身需实现 PB3 LZSS 回头引编码。
6. **`cdemo.ps3` 已补译**（217 行：179 行同句搬用原译 + 名牌/专名 + 1 条新译 `- 自动演示 -`）；标题画面上的「マウスをクリックして下さい」是**图片**，不在脚本里。
7. **素材缺口已核对**：`bg401a1..j1`（10 张）、`sf01.cmv`、`mv03.cmv`、`snow10.pb3` 等 90 个脚本里出现过的文件名，在**完整日文原版**（12 个归档 + `update.cpz` + 松散文件）里也全都不存在，是脚本静态开关分支里的死引用，**不是缺失素材**；Steam 对日文原版的真实差额只有 `event.cpz` 326 个成员 + `snhprev.ps3`（均已纳入），其余差异是 `update.cpz` 的 8 个覆盖成员（见第 4 条）。

## R18 内容还原方案

Steam 版缺失成人内容，缺失部分只出现在**后日谈**里。已核对完整日文原版：真实差额是 `event.cpz` 326 个成员（323 个 `h_*.pb3` + 3 张小图）+ `script.cpz` 的 `snhprev.ps3`。

做法不是整包替换（那是 1.65 GB 的重分发），而是：

1. 一次性清点并差出「日文原版有、Steam 没有」的成员（预处理脚本在 `tmp/preprocess/`，产物归档在 `resource/r18_missing/` 与 `resource/jp_scripts/`）；
2. `script/build_update.py` 把 `resource/r18_missing/` 与 `resource/ui_pb3/`（93 张中文界面图）+ 85 份脚本放进 `patch/data/update/`；
3. 由 `start.ps3` 注册的 slot 0 优先命中；原生归档不动。

## 参考

- [cmvs-rs](https://github.com/Weiss-UltimateSavior/cmvs-rs)：CPZ6/CPZ7、PB3B、脚本字节码文法的参考实现。
- [GARbro](https://github.com/morkt/GARbro)：`ArcCPZ.cs`，CPZ 的另一份独立实现。
