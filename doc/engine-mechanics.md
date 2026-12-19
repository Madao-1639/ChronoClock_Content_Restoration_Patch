# 引擎机制

纯引擎/系统事实：容器布局、字节码文法、文件槽位、编码通路、GDI 字体行为、ruby、PB3B。
本项目的补丁方案与内容还原见 `doc/restoration.md`；踩坑见 `doc/lessons-learned.md`。
文中 exe 地址均为**虚拟地址**（VA；32 位 ImageBase `0x400000`，64 位 `0x140000000`）。

## 1. CPZ6 容器（`data/pack/*.cpz`）

实现对照 cmvs-rs `crates/cmvs-core/src/format/cpz/{cpz6.rs,crypto.rs}`。

```
+0    char[4] "CPZ6"
+4    u32  目录数        ^ 0xFE3A53DA
+8    u32  目录索引字节  ^ 0x37F298E8
+12   u32  文件索引字节  ^ 0x7A6F3A2D
+16   u32[4] 索引校验（引擎的 PACK_HEADER_CHECK 会验）
+32   u32[4] 派生密钥输入（逐个 ^ 0x43DE7C1A / 0xCC65F416 / 0xD016A93D / 0x97A3BA9B）
+48   u32  主密钥        ^ 0xAE7D39B7
+52   u32  加密模式      ^ 0xFB73A956（1 = 成员加密）
+56   u32  种子          ^ 0x37ACF832，再 ror5、*0x7DA8F173、+0x13712765
+60   u32  头部 CRC
+64  目录索引（每条 16 B 定长 + 名字：+4 文件数、+8 文件索引偏移、+12 目录密钥）
    文件索引（每条 24 B 定长 + 名字：+4/+8 相对偏移低/高、+12 长度、+16 密文校验和、+20 文件密钥）
    成员区（`offset` 相对成员区起点）
```

索引区的三段变换（外层 → 目录 → 文件）与成员解密细节见 `tool/cpz6.py`。两个易踩点：
- **CPZ6 外层索引尾部按 `i % 4` 取移位**，CPZ7 是倒计数（`length - i`）。
- `Keys::from_header` 在 `digest()` 之后还有两次下标交换（`swap(0,2)`、`swap(2,3)`）才做异或/减法。

## 2. PS2A 脚本容器（`.ps3`）与字节码文法

```
+0   char[4] "PS2A"
+4   u32[11] 头部：48, version, key, label_count, code_size,
             unknown_size, text_size, entry_pc, compressed_size, decoded_size, reserved
+48  载荷：字节变换 →（compressed_size != 0 时）LZSS
```

- 字节变换：`plain = ror8(((enc - 124) & 0xFF) ^ xor, shift)`，`shift = (key >> 20) % 5 + 1`，`xor = ((key >> 3) + (key >> 24)) & 0xFF`。
- **`compressed_size = 0` 时引擎完全跳过 LZSS**。载荷布局 `labels(label_count*4) | code | unknown | text`；`text` 是致密的 `串\0串\0…`。

字节码文法（移植自 cmvs-rs `bytecode.rs` + `cmvs-tooling/src/script.rs`，实现见 `tool/bytecode.py`）：

```
指令 = <op16> [操作数]
  0x0200 整数表达式 / 0x0201 **字符串**表达式 / 0x0202 浮点表达式
  0x0400 jump <u32>，0x0401/0x0402 cond <u32>，0x0403 cmp <u32><u32>，0x0407 long <u32><u32>
  0x0405/0x0410 label <u16>，0x0411..0x0413 stack <u16>，0x0414 return <u16>
  0x0416/0x0430 simple，0x0440/0x0442 stackimm <u16><u32>，0x2000..0x27FF system <cmd>

表达式 = <kind> term* 0x020f
  term tag 0x0120 → Scalar<u32> = **text 段字符串偏移**（仅 kind = 0x0201）
  term tag 0x0125 → Scalar<u32> = **data 段字符串偏移**（仅 kind = 0x0201）
  term tag 0x0100 等 → Scalar<u32> = **整数字面量**（仅 kind ≠ 0x0201）
  0x0160..0x017e → 运算符；0x0121 / 0x0101 / 0x0102 / 0x012b / 0x0200 → 嵌套表达式
  0x0105|0x0109|0x0110|0x0112|0x012d|0x012f → 下标（base + stride 4）
  0x0107|0x010b|0x0111|0x0113 → 下标（base + u16 stride，1–2 个下标）
```

文本偏移出现在 `tag=0x0120` 之后的 4 字节（`code[tag_pc+2 .. tag_pc+6]`）。同形状陷阱：
`20 01 <u32> 0f 02` 是字符串字面量、`00 01 <u32> 0f 02` 是整数字面量（值可能恰等于某文本偏移）、
`01 04 <u32> 00 02` 是跳转——只能按文法区分，不能按字节形状。`decode_layout` 会校验 `entry_pc`、
`labels`、全部跳转目标落在指令边界；本作 85/85 份脚本解通。

## 3. 文件槽位：由 `start.ps3` 自己挂载

exe 里**没有任何路径字符串**（`data\`、`.cpz`、`.ps3` 全零命中）；启动路径由 `cmvs.cfg` 的
`[CMVS_SYSTEM_MAIN] SCRIPT_INIT_PATH=data\pack\` 给出，于是加载 `data/pack/start.ps3`。
Steam 版 `start.ps3`（1296 B，LZSS，1296→5336）的 text 段就是挂载表：

| 偏移 | 内容 | 系统命令（opcode） |
|---|---|---|
| `0x1` | `data\music\` | `0x2013` 音乐，slot 0 |
| `0xD` | `data\video\` | `0x2015` 影片根目录 |
| `0x19` | `save\` | `0x2016` 存档根（名字都相对它） |
| `0x1F` | `data\pack\script.cpz` | **`0x2010` 脚本，slot 0** |
| `0x34` | `data\pack\se.cpz` | `0x2012` 音效，slot 0 |
| `0x45` / `0x5A` | `data\pack\voice2.cpz` / `voice.cpz` | `0x2014` 语音，slot 0 / slot 1 |
| `0x6E` / `0x81` / `0x92` | `data\pack\chip.cpz` / `bg.cpz` / `event.cpz` | `0x2011` 图片，slot 1 / 2 / 3 |
| `0xA6` / `0xBA` / `0xCB` | `data\pack\stand.cpz` / `up.cpz` / `balloon.cpz` | `0x2011` 图片，slot 4 / 5 / 6 |
| `0xE1` | `data\pack\ps.cpz` | `0x2019`，slot 0 |
| `0xF2` | `data\pack\video.cpz` | `0x201A` 场景影片，slot 0 |
| `0x106`–`0x15B` | `data\icon\01..06.cur` | `0x98` ×6 光标注册 |
| `0x16C` | `ChronoClock[ver.1.01e]` | 窗口标题 |
| `0x183` | `chronoclock.ico` | `0x8F` 图标 |
| `0x193` / `0x19F` / `0x1AB` | `intproc.ps3` / `intcode.ps3` / `main.ps3` | `0x2081`×2（公共脚本 slot 0/1）、`0x2080`（主脚本） |

槽位语义（cmvs-rs `bootstrap.rs` + `resources.rs`，与原 exe 反汇编一致）：
- `0x2010/0x2011/0x2012/0x2013/0x2014/0x2019/0x201A` 都是 `push 路径串 → 0x0430 → push 槽号 →
  0x0430 → system 0x20NN`；`paths[(command, slot)] = path` 直接覆盖。
- **查找顺序**：`RegisteredResources::read` 从 slot 0 起逐个试，**首个命中即胜**；路径以 `\` 结尾按目录读，否则按 CPZ 归档读。
- 原版空闲槽位：图片 slot 0/7/8/9、脚本 slot 1–4。`0x0430` = 把结果寄存器压栈。
- JP 1.05 的 `start.ps3` 是另一套布局（`data\code\`、`data\wave\`、`data\image\chip\` 等，Steam 数据目录里没有这些目录）。

## 4. 编码通路与上屏

### 4.1 字形通路
- 建字体只有 `CreateFontA`（4 处参数块，32 位 charset 槽位 `0x44F3CD/0x44F45D/0x44F52A/0x44F56A`，形态 `6A 00 90 90 90`；64 位为 4 处 `mov dword [rsp+0x40], 0`）。英文版把 `push 80h` 换成了 `push 0`。
- 字形来自 `GetGlyphOutlineA`（32 位 IAT `0x54705C`）：引擎把字节拼成 16 位码交给 GDI，**转码由 `LOGFONT.charset` 决定**（`0x80`=SJIS / `0x86`=GB2312）。
- `EnumFontFamiliesExA`（32 位 IAT `0x547070`）用于字体列表。

### 4.2 双字节判定与标点禁则
- 双字节判定内联 8 份：`cmp r8,0x81 / jb / cmp r8,0x9F / jbe` 与 `lea t,[r8+0x20] / cmp t,0x1C`
  两种编码混排；上界比较 `0x9F + 0x1E = 0xFE`。判定结果决定一个字按一字节还是两字节计宽，
  上界漏掉时 `0xE0–0xFE` 会被当单字节（一个字按半格算、正文框缩窄一半）。x64 同样 8 对
  （`cmp cl/r8b,0x9F` 与 `cmp al/cl,0x1C`）。
- 标点禁则：引擎用 16 位码比较 4 个 SJIS 标点常量 `0x8141/0x8142/0x8176/0x8178`
  （`、。「」』` 类禁则字符）；32 位代码是 `mov r32,imm32` 后 `cmp r16` 共 16 处，x64 为
  `mov r32,imm32` 30 处（9+7+7+7）。

### 4.3 对话框、消息框与标题栏文本
- `.rsrc` 里有 9 个 `RT_DIALOG`（资源 ID 132–139、147，语言 1041），模板文字是 **UTF-16 日文**；
  其中 136 是字体选择对话框、137/138 是滑条设置、139 是启动设置、147 是文本调试。
- `MessageBoxA` / `SetWindowTextA` / `SetDlgItemTextA` 是 ANSI API：字节按系统 ACP（中文 Windows = GBK）
  转 Unicode。引擎 `.rdata` 内嵌的 SJIS 字面量（75 条有效串：确认/告警文案、错误提示、假名排序表、
  彩蛋、调试串、环境报告模板等）在 GBK 下显示为乱码。
- 字体选择对话框：标题串由 `lstrcpyA` 取 `.rdata` 的 SJIS `フォントの選択`（32 位 VA `0x54A444`）；
  列表用 `EnumFontFamiliesExA` 且 `lfCharSet = 0`（ANSI_CHARSET）；32 位回调 `0x47B390`
  （x64 `0x14008ADD0`）里 `test al,1` 只收 `lfPitchAndFamily & 1`（FIXED_PITCH）的字体。
- 标题栏：引擎把 `start.ps3` 的标题串 + `.rdata` 的分隔符（SJIS 全角空格 `81 40`，32 位 `0x54A3A8`，
  x64 `0x1400D8E20`）+ 场景名经 `lstrcatA` 拼接；GBK 下 `81 40` 会解成「号」。

### 4.4 GDI 字体约束
1. **TrueType(glyf) 轮廓**：OTF/CFF 的 `fonttype=2` 不进游戏的字体列表（列表只收 `fonttype=4`）；
2. **GBK 中文族名**：双字节模式下 ASCII 族名会被两两配对；
3. **配置显示名 = `CreateFontA` 用名**：不一致就是整屏豆腐块；
4. **垂直度量 = 1em 行框**：思源原版 1.448em 会让引擎算错行数，人名行被拆到正文上。
5. `OS/2.ulCodePageRange1` 的 Latin1（1252）位决定字体是否出现在 `lfCharSet = 0` 的枚举结果里。

## 5. 注音（ruby）通路
每份脚本 14 处系统指令 `0x114`（ruby on）、`0x115`（ruby 字号）、`0x116`（间距）、`0x117`
（每行都留 ruby 高度）；`{base/読み}` 是 fmt 段普通字面量。布局语义见 cmvs-rs
`message/output.rs::ruby_layout`：ruby 以小字号**居中画在 base 上方**；旁点 `・` 是比例用中点。
`{八/はっ}{艘/そう}{跳/と}` 这类逐字注音是多组。

## 6. PB3B 图片容器（`.pb3`，type 1）
- 头部 8..52 自加密：`plain[8+i] = (enc[8+i] ^ raw[len-3+i%2]) - raw[len-47+i]`；+24 分块边长（16）、
  +28 codec（1）、+30/32/34 宽/高/位深（24/32）、+44 flags 区偏移、+48 data 区偏移。
- 两区都先放「每通道 u32 长度」表再按通道连续存放；**通道平面序是 B,G,R,A**（与 32bpp BMP 像素字节同序）。
  flags 区每通道块：分块标记字节、常量块值、LZSS 位流；data 区每通道块：字面像素。
  字面像素按**分块优先序**（先块后行）消费。
- 位流 LZSS：输出第 i 字节写环形缓冲槽 `(2014+i)&2047`，引用对 `(offset, len≤34)` 距离
  `((2014+length)-offset)&2047`（0 当 2048）。引擎不校验 checksum，也不要求 LZSS 回头引（可全走字面）。
