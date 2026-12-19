// section.c —— 追加到 cmvs32.exe 上的 .ccpt 节
//
// 中文需要的 36 处字节补丁（charset / 双字节判定 / 标点禁则 / 默认字体串）
// 由 script/build_exe.py 在构建时静态写进 exe，所以这个节不参与编码逻辑。
// 标题栏不需要补丁：本作的标题串是 `start.ps3` 里的一条普通文本，随脚本一起翻。
//
// 这里只剩一件运行期必须做的事：注册随包字体。
//
// 为什么必须是运行期：exe 的 GDI32 导入只有 20 个函数，没有 AddFontResource*，
// 引擎自己也从不扫描字体文件——它只枚举 GDI 当前可见的字体。要让 font/ 下的字体
// 进入「本进程可见」的字体表，只有 AddFontResourceEx(FR_PRIVATE) 这一条路。
// 私有注册不写系统字体目录，卸载即消失。
//
// 时机：本函数占据 PE AddressOfEntryPoint，早于 CRT 与引擎任何初始化，
// 所以在引擎建立字体表之前字体一定已就绪。执行完转交原生入口。

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef void* HANDLE;

#define FR_PRIVATE 0x10

// ── exe 的 IAT 槽位（VA；exe 固定基址 0x400000，无重定位、无 ASLR） ──
// 取法：pefile 的 DIRECTORY_ENTRY_IMPORT.address，或 IDA 里 `call ds:Xxx`。
// 本作 KERNEL32 没有导入 FindNextFileA，所以它跟 AddFontResourceExA 一样走
// GetProcAddress 现取（见 register_fonts）。
#define IAT_CloseHandle        0x0054728Cu
#define IAT_CreateFileA        0x00547220u
#define IAT_FindClose          0x00547294u
#define IAT_FindFirstFileA     0x00547290u
#define IAT_GetModuleFileNameA 0x0054720Cu
#define IAT_GetProcAddress     0x005471F0u
#define IAT_LoadLibraryA       0x00547144u
#define IAT_WriteFile          0x00547098u
#define IAT_GetModuleHandleA   0x0054716Cu

// 原生入口 RVA（构建时由 exe/build.sh 从文件头读出并 -D 传入）。
// 不能跳过它：它负责 CRT 初始化，跳过即为 0xc0000142。
#ifndef ORIG_ENTRY_RVA
#error "ORIG_ENTRY_RVA 未定义：构建时需传入原生 exe 的入口 RVA"
#endif

typedef struct {
    u32 attr;
    u32 time[6];
    u32 size_high;
    u32 size_low;
    u32 reserved[2];
    char name[260];
    char alt[14];
} FIND_DATA_A;                       /* 与 Win32 WIN32_FIND_DATAA 同布局（320 字节） */

typedef int(__stdcall* FN_AddFontResourceExA)(const char*, u32, void*);
typedef int(__stdcall* FN_CloseHandle)(HANDLE);
typedef HANDLE(__stdcall* FN_CreateFileA)(const char*, u32, u32, void*, u32, u32, HANDLE);
typedef u32(__stdcall* FN_GetModuleFileNameA)(void*, char*, u32);
typedef void*(__stdcall* FN_GetProcAddress)(void*, const char*);
typedef void*(__stdcall* FN_LoadLibraryA)(const char*);
typedef int(__stdcall* FN_WriteFile)(HANDLE, const void*, u32, u32*, void*);
typedef void*(__stdcall* FN_FindFirstFileA)(const char*, FIND_DATA_A*);
typedef int(__stdcall* FN_FindNextFileA)(void*, FIND_DATA_A*);
typedef int(__stdcall* FN_FindClose)(void*);

#define AP(slot) (*(void**)(slot))

static char g_dir[480];

// ───────────────────────── 日志（仅调试构建） ─────────────────────────
//
// 发布版不含这段代码 —— `#ifdef` 之外没有任何日志调用残留，产物里连字符串都没有。
// 需要证据时：`bash exe/build.sh <exe> --debug`，日志写到 <游戏目录>/chronoclock_cn.log。

#ifdef CNPATCH_DEBUG

static char g_line[512];
static int g_at;

static void reset_line(const char* tag)
{
    g_at = 0;
    while (*tag && g_at < 480) g_line[g_at++] = *tag++;
    g_line[g_at++] = '\t';
}

static void put(const char* text)
{
    while (*text && g_at < 500) g_line[g_at++] = *text++;
}

static void put_dec(int value)
{
    char digits[12];
    int n = 0, i;
    if (value < 0) { if (g_at < 500) g_line[g_at++] = '-'; value = -value; }
    if (value == 0) digits[n++] = '0';
    while (value > 0) { digits[n++] = (char)('0' + value % 10); value /= 10; }
    for (i = n - 1; i >= 0; --i) if (g_at < 500) g_line[g_at++] = digits[i];
}

/* 追加一行。FILE_APPEND_DATA 让内核定位到末尾，不需要 SetFilePointer。 */
static void flush_line(void)
{
    static const char kSuffix[] = "\\chronoclock_cn.log";
    static char path[512];
    FN_CreateFileA create = (FN_CreateFileA)AP(IAT_CreateFileA);
    FN_WriteFile write = (FN_WriteFile)AP(IAT_WriteFile);
    FN_CloseHandle close = (FN_CloseHandle)AP(IAT_CloseHandle);
    HANDLE file;
    u32 written;
    int n = 0, i;

    if (!create || !write || !close || !g_dir[0]) return;
    while (g_dir[n] && n < 440) { path[n] = g_dir[n]; ++n; }
    for (i = 0; kSuffix[i] && n < 500; ++i) path[n++] = kSuffix[i];
    path[n] = 0;

    /* FILE_APPEND_DATA | FILE_SHARE_READ|WRITE / OPEN_ALWAYS / FILE_ATTRIBUTE_NORMAL */
    file = create(path, 0x0004u, 3, 0, 4, 0x80, 0);
    if (file == (HANDLE)-1) return;
    g_line[g_at++] = '\r';
    g_line[g_at++] = '\n';
    write(file, g_line, (u32)g_at, &written, 0);
    close(file);
}

#else   /* 发布版：没有日志代码，也没有 g_line/g_at，产物不引用文件 API */

#define reset_line(tag)     ((void)0)
#define put(text)           ((void)0)
#define put_dec(value)      ((void)0)
#define flush_line()        ((void)0)

#endif

// ───────────────────────── 字体注册 ─────────────────────────

/* 只认 .ttf（大小写不敏感）。不收 .otf：OTF/CFF 轮廓在 EnumFontFamiliesExA
   回调里 fonttype=2(DEVICE)，而游戏的字体列表只收 fonttype=4(TRUETYPE)
   （见 doc/restoration.md §4）。注册成功却不出现只会误导用户。 */
static int is_font_file(const char* name)
{
    char tail[3];
    u32 n = 0;
    int i;
    while (name[n] && n < 260) ++n;
    if (n < 5 || name[n - 4] != '.') return 0;
    for (i = 0; i < 3; ++i) {
        char c = name[n - 3 + i];
        if (c >= 'A' && c <= 'Z') c = (char)(c + 32);
        tail[i] = c;
    }
    return tail[0] == 't' && tail[1] == 't' && tail[2] == 'f';
}

/* 拼 "<exe目录>\font\<name>"；name 可为 NULL（只到目录）。 */
static void build_path(char* out, int size, const char* name)
{
    static const char sub[] = "\\font";
    int n = 0, k;

    while (g_dir[n] && n < size - 300) { out[n] = g_dir[n]; ++n; }
    for (k = 0; sub[k] && n < size - 280; ++k) out[n++] = sub[k];
    if (name) {
        out[n++] = (char)92;
        k = 0;
        while (name[k] && n < size - 2) out[n++] = name[k++];
    }
    out[n] = 0;
}

static void register_fonts(void)
{
    static FIND_DATA_A data;
    static char pattern[512];
    static char path[512];
    FN_AddFontResourceExA add = 0;
    FN_GetModuleFileNameA module_name;
    FN_FindFirstFileA find_first;
    FN_FindNextFileA find_next;
    FN_FindClose find_close;
    FN_LoadLibraryA load;
    FN_GetProcAddress getproc;
    void* gdi32;
    void* kernel32;
    void* handle;
    int count = 0, failed = 0;
    char* tail;
    char* scan;

    module_name = (FN_GetModuleFileNameA)AP(IAT_GetModuleFileNameA);
    find_first = (FN_FindFirstFileA)AP(IAT_FindFirstFileA);
    find_close = (FN_FindClose)AP(IAT_FindClose);
    load = (FN_LoadLibraryA)AP(IAT_LoadLibraryA);
    getproc = (FN_GetProcAddress)AP(IAT_GetProcAddress);
    if (!module_name || !find_first || !find_close || !load || !getproc) return;

    /* FindNextFileA 没静态导入，从 kernel32 现取 */
    kernel32 = load("kernel32.dll");
    find_next = kernel32 ? (FN_FindNextFileA)getproc(kernel32, "FindNextFileA") : 0;

    /* exe 目录：功能完整路径截到最后一级分隔符 */
    if (!module_name(0, g_dir, (u32)sizeof(g_dir))) { g_dir[0] = 0; return; }
    tail = g_dir;
    for (scan = g_dir; *scan; ++scan) if (*scan == 92) tail = scan;
    *tail = 0;

    /* gdi32 已由静态导入加载：LoadLibraryA 只取模块句柄，不会重复映射 */
    gdi32 = load("gdi32.dll");
    if (gdi32) add = (FN_AddFontResourceExA)getproc(gdi32, "AddFontResourceExA");

    reset_line("init");
    put("dir=");
    put(g_dir);
    put(" gdi32=");
    put(add ? "ok" : "FAILED");
    flush_line();
    if (!add) return;

    build_path(pattern, (int)sizeof(pattern), "*.ttf");
    handle = find_first(pattern, &data);
    if (handle == (void*)-1 || !handle) {
        reset_line("font-dir");
        put("no font/ or no ttf: ");
        put(pattern);
        flush_line();
        return;
    }
    do {
        if (!is_font_file(data.name)) continue;
        build_path(path, (int)sizeof(path), data.name);
        if (add(path, FR_PRIVATE, 0)) {
            ++count;
            reset_line("font-file");
            put(path);
            flush_line();
        } else {
            ++failed;
            reset_line("font-file");
            put(path);
            put(" -> FAILED");
            flush_line();
        }
    } while (find_next(handle, &data));
    find_close(handle);

    reset_line("font-dir");
    put("registered ");
    put_dec(count);
    put(" failed ");
    put_dec(failed);
    flush_line();

    /* 发布版里这两个计数只供上面的日志分支使用，显式吞掉 -Wunused-but-set */
    (void)count;
    (void)failed;
}


// ───────────────────────── 入口 ─────────────────────────
//
// 放在文件最前面：它必须落在 .text 的起点（= 新节起点 = AddressOfEntryPoint），
// exe/build.sh 里有硬校验，位置不对会直接构建失败。

void entry(void)
{
    typedef void (*FN_ENTRY)(void);
    /* 原生入口负责 CRT 初始化并以 ExitProcess 收尾，不返回；
       用普通调用而不是内联汇编跳转，避免对入口时寄存器状态的任何假设。 */
    FN_ENTRY orig = (FN_ENTRY)(0x00400000u + ORIG_ENTRY_RVA);

    register_fonts();
    orig();
}
