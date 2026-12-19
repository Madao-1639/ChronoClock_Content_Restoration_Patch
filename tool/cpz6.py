"""CMVS CPZ6 归档读写（《克洛的时钟》用的就是 CPZ6）。

只实现本项目需要的最小面：读索引、列成员、解密成员、按校验和验证。
写入不做（本项目的交付靠 `data/` 覆盖槽位，不重打包 CPZ6）。

来源：cmvs-rs `crates/cmvs-core/src/format/cpz/{cpz6.rs,crypto.rs}`，字段与
常数逐一对照移植；头部 XOR 掩码与 xmoezzz/CMVS-Engine 一致。

头部（64 B，小端）：
    +0   char[4] "CPZ6"
    +4   u32     目录数        ^ 0xFE3A53DA
    +8   u32     目录索引字节  ^ 0x37F298E8
    +12  u32     文件索引字节  ^ 0x7A6F3A2D
    +16  u32[4]  索引校验（本项目不验）
    +32  u32[4]  派生密钥输入（逐字 ^ 0x43DE7C1A / 0xCC65F416 / 0xD016A93D / 0x97A3BA9B）
    +48  u32     主密钥        ^ 0xAE7D39B7
    +52  u32     加密模式      ^ 0xFB73A956（1 = 加密）
    +56  u32     种子          ^ 0x37ACF832，再 ror5、*0x7DA8F173、+0x13712765
    +60  u32     头部 CRC（本项目不验）

索引区在 +64，长度 = 目录索引 + 文件索引；数据区紧随其后，成员的 `offset`
是相对数据区起点的偏移。

记录（长度字段在 +0，含自身）：
    目录  16 B 定长 + 名字：+4 文件数，+8 文件索引偏移，+12 目录密钥
    文件  24 B 定长 + 名字：+4/+8 相对偏移(低/高)，+12 长度，
                            +16 加密后校验和，+20 文件密钥
"""
from __future__ import annotations

import struct

HEADER_SIZE = 64
MAGIC = b"CPZ6"
MASK = (1 << 32) - 1

TABLE_BYTES = bytes([
    0x89, 0xf0, 0x90, 0xcd, 0x82, 0xb7, 0x82, 0xe9, 0x88, 0xab, 0x82, 0xa2, 0x8e, 0x71, 0x82, 0xcd,
    0x83, 0x8a, 0x83, 0x52, 0x82, 0xaa, 0x82, 0xa8, 0x8e, 0x64, 0x92, 0x75, 0x82, 0xab, 0x82, 0xb5,
    0x82, 0xbf, 0x82, 0xe1, 0x82, 0xa2, 0x82, 0xdc, 0x82, 0xb7, 0x81, 0x42, 0x8e, 0xf4, 0x82, 0xed,
    0x82, 0xea, 0x82, 0xbf, 0x82, 0xe1, 0x82, 0xa2, 0x82, 0xdc, 0x82, 0xb7, 0x82, 0xe6, 0x81, 0x60,
    0x81, 0x41, 0x82, 0xc6, 0x82, 0xa2, 0x82, 0xa4, 0x82, 0xa9, 0x82, 0xe0, 0x82, 0xa4, 0x8e, 0xf4,
    0x82, 0xc1, 0x82, 0xbf, 0x82, 0xe1, 0x82, 0xa2, 0x82, 0xdc, 0x82, 0xb5, 0x82, 0xbd, 0x81, 0xf4,
])

MD5_K = [
    0xd76aa478, 0xe8c7b756, 0x242070db, 0xc1bdceee, 0xf57c0faf, 0x4787c62a, 0xa8304613, 0xfd469501,
    0x698098d8, 0x8b44f7af, 0xffff5bb1, 0x895cd7be, 0x6b901122, 0xfd987193, 0xa679438e, 0x49b40821,
    0xf61e2562, 0xc040b340, 0x265e5a51, 0xe9b6c7aa, 0xd62f105d, 0x02441453, 0xd8a1e681, 0xe7d3fbc8,
    0x21e1cde6, 0xc33707d6, 0xf4d50d87, 0x455a14ed, 0xa9e3e905, 0xfcefa3f8, 0x676f02d9, 0x8d2a4c8a,
    0xfffa3942, 0x8771f681, 0x6d9d6122, 0xfde5380c, 0xa4beea44, 0x4bdecfa9, 0xf6bb4b60, 0xbebfbc70,
    0x289b7ec6, 0xeaa127fa, 0xd4ef3085, 0x04881d05, 0xd9d4d039, 0xe6db99e5, 0x1fa27cf8, 0xc4ac5665,
    0xf4292244, 0x432aff97, 0xab9423a7, 0xfc93a039, 0x655b59c3, 0x8f0ccc92, 0xffeff47d, 0x85845dd1,
    0x6fa87e4f, 0xfe2ce6e0, 0xa3014314, 0x4e0811a1, 0xf7537e82, 0xbd3af235, 0x2ad7d2bb, 0xeb86d391,
]


def word(buf: bytes, off: int = 0) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def rotl(v: int, n: int) -> int:
    v &= MASK
    return ((v << n) | (v >> (32 - n))) & MASK


def rotr(v: int, n: int) -> int:
    v &= MASK
    return ((v >> n) | (v << (32 - n))) & MASK


def _compress(initial, block):
    a, b, c, d = initial
    for i in range(64):
        if i < 16:
            f, g, s = (d ^ (b & (c ^ d))), i, [7, 12, 17, 22][i % 4]
        elif i < 32:
            f, g, s = (c ^ (d & (b ^ c))), (5 * i + 1) % 16, [5, 9, 14, 20][i % 4]
        elif i < 48:
            f, g, s = (b ^ c ^ d), (3 * i + 5) % 16, [4, 11, 16, 23][i % 4]
        else:
            f, g, s = (c ^ (b | ((~d) & MASK))), (7 * i) % 16, [6, 10, 15, 21][i % 4]
        nxt = (a + f + MD5_K[i] + block[g]) & MASK
        nxt = (rotl(nxt, s) + b) & MASK
        a, d, c, b = d, c, b, nxt
    return [(initial[0] + a) & MASK, (initial[1] + b) & MASK,
            (initial[2] + c) & MASK, (initial[3] + d) & MASK]


def _custom_digest(input_words, initial):
    block = [0] * 16
    block[:4] = input_words
    block[4] = 0x80
    block[14] = 128
    return _compress(initial, block)


def keys_from_header(header: bytes):
    masks = [0x43DE7C1A, 0xCC65F416, 0xD016A93D, 0x97A3BA9B]
    inp = [(word(header, 32 + 4 * i) ^ masks[i]) & MASK for i in range(4)]
    state = _custom_digest(inp, [0xC74A2B01, 0xE7C8AB8F, 0xD8BEDC4E, 0x7302A4C5])
    digest = [state[3], state[1], state[2], state[0]]
    # 对应 cmvs-rs `Keys::from_header` 里的两次 swap
    digest[0], digest[2] = digest[2], digest[0]
    digest[2], digest[3] = digest[3], digest[2]
    digest[0] ^= 0x45A76C2F
    digest[1] = (digest[1] - 0x5BA17FCB) & MASK
    digest[2] ^= 0x79ABE8AD
    digest[3] = (digest[3] - 0x1C08561B) & MASK
    key = (word(header, 48) ^ 0xAE7D39B7) & MASK
    seed = rotr((word(header, 56) ^ 0x37ACF832) & MASK, 5)
    seed = (seed * 0x7DA8F173 + 0x13712765) & MASK
    return key, seed, digest


def _table(key: int, seed: int):
    table = list(range(256))
    k = key
    for _ in range(256):
        table[(k >> 16) & 0xFF], table[k & 0xFF] = table[k & 0xFF], table[(k >> 16) & 0xFF]
        table[(k >> 8) & 0xFF], table[(k >> 24) & 0xFF] = table[(k >> 24) & 0xFF], table[(k >> 8) & 0xFF]
        k = (rotr(k, 2) * 0x1A74F195 + seed) & MASK
    return table


def _substitute(buf, key, seed, xor):
    table = _table(key, seed)
    for i, b in enumerate(buf):
        buf[i] = table[(b ^ xor) & 0xFF]


def outer_index(buf, key: int):
    """CPZ6 的尾部按 `i % 4` 取移位（CPZ7 是倒计数，见 cpz7.py）。"""
    k = key ^ 0x3795B39A
    table = [(word(TABLE_BYTES, 4 * i) - k) & MASK for i in range(24)]
    shift = (((k ^ (k >> 8) ^ (k >> 16) ^ (k >> 24) ^ 0xFFFFFFFB) & 15) + 7) & 31
    flag = 5
    n_full = len(buf) // 4 * 4
    for off in range(0, n_full, 4):
        value = word(buf, off)
        value = ((value ^ table[flag]) + 0x784C5062) & MASK
        value = rotr(value, shift)
        value = (value + 0x01010101) & MASK
        struct.pack_into("<I", buf, off, value)
        flag = (flag + 1) % 24
    for i in range(n_full, len(buf)):
        buf[i] = ((buf[i] ^ ((table[flag] >> (4 * (i % 4))) & 0xFF)) - 0x7D) & 0xFF
        flag = (flag + 1) % 24


def _directory_key(key, digest):
    return [
        digest[0] ^ ((key + 0x76A3BF29) & MASK),
        key ^ digest[1],
        digest[2] ^ ((key + 0x10000000) & MASK),
        key ^ digest[3],
    ]


def _file_key(directory, digest):
    return [
        directory ^ digest[0],
        ((directory + 0x11003322) & MASK) ^ digest[1],
        directory ^ digest[2],
        ((directory + 0x34216785) & MASK) ^ digest[3],
    ]


def directory_index(buf, key, digest):
    _substitute(buf, key, digest[1], 0x3A)
    dk = _directory_key(key, digest)
    seed = 0x76548AEF
    flag = 0
    n_full = len(buf) // 4 * 4
    for off in range(0, n_full, 4):
        value = ((word(buf, off) ^ dk[flag]) - 0x4A91C262) & MASK
        value = rotl(value, 3)
        value = (value - seed) & MASK
        struct.pack_into("<I", buf, off, value)
        seed = (seed + 0x10FB562A) & MASK
        flag = (flag + 1) & 3
    for i in range(n_full, len(buf)):
        buf[i] = ((buf[i] ^ ((dk[flag] >> 6) & 0xFF)) + 0x37) & 0xFF
        flag = (flag + 1) & 3


def file_index(buf, directory, key, digest):
    _substitute(buf, key, digest[2], 0x7E)
    fk = _file_key(directory, digest)
    seed = 0x2A65CB4F
    flag = 0
    n_full = len(buf) // 4 * 4
    for off in range(0, n_full, 4):
        value = ((word(buf, off) ^ fk[flag]) - seed) & MASK
        value = rotl(value, 2)
        value = (value + 0x37A19E8B) & MASK
        struct.pack_into("<I", buf, off, value)
        seed = (seed - 0x0139FA9B) & MASK
        flag = (flag + 1) & 3
    for i in range(n_full, len(buf)):
        buf[i] = ((buf[i] ^ ((fk[flag] >> 4) & 0xFF)) + 3) & 0xFF
        flag = (flag + 1) & 3


def data_checksum(buf: bytes) -> int:
    total = 0x5A902B7C
    n = len(buf) // 4 * 4
    for off in range(0, n, 4):
        total = (total + word(buf, off)) & MASK
    for i in range(n, len(buf)):
        total = (total + buf[i]) & MASK
    return total


class ResourceCipher:
    """CPZ6/7 共用的成员解密（CPZ5 只是尾部 xor 与初始 flag 不同）。"""

    def __init__(self, key: int, seed: int, digest):
        self.table = _table(digest[3], key)
        self.digest = digest
        shift_byte = (digest[1] >> 2) & 0xFF
        key_bytes = bytes(shift_byte ^ self.table[b] for b in TABLE_BYTES)
        self.base_words = [word(key_bytes, 4 * i) for i in range(16)]

    def decrypt(self, buf: bytearray, seed: int) -> int:
        """原地解密，返回对**密文**算出的 `data_checksum`。"""
        decrypt = [(w ^ seed) & MASK for w in self.base_words]
        shr = [decrypt[(i + 10) & 15] >> 1 for i in range(16)]
        digest = self.digest
        key = 0x2748C39E
        total = 0x5A902B7C
        n = len(buf) // 4 * 4
        for off in range(0, n, 4):
            raw = word(buf, off)
            total = (total + raw) & MASK
            value = (shr[(off // 4) & 15] ^ decrypt[(key >> 6) & 15] ^ raw) & MASK
            value = ((value - seed) & MASK) ^ digest[key & 3]
            struct.pack_into("<I", buf, off, value)
            key = (key + seed + value) & MASK
        for i in range(n, len(buf)):
            total = (total + buf[i]) & MASK
            buf[i] = self.table[(buf[i] ^ 0xAE) & 0xFF]
        return total


def parse_layout(header: bytes, file_bytes: int):
    if header[:4] != MAGIC:
        raise ValueError("not CPZ6: %r" % header[:4])
    directory_count = word(header, 4) ^ 0xFE3A53DA
    directory_index_bytes = word(header, 8) ^ 0x37F298E8
    file_index_bytes = word(header, 12) ^ 0x7A6F3A2D
    mode = word(header, 52) ^ 0xFB73A956
    data_offset = HEADER_SIZE + directory_index_bytes + file_index_bytes
    if data_offset > file_bytes:
        raise ValueError("CPZ6 索引超出文件长度")
    return directory_count, directory_index_bytes, file_index_bytes, mode, data_offset


def _record(buf, off, minimum):
    length = word(buf, off)
    if length < minimum or off + length > len(buf):
        raise ValueError("CPZ6 记录长度非法：+%#x -> %d" % (off, length))
    return buf[off:off + length]


def _name(raw: bytes) -> str:
    end = raw.find(b"\0")
    if end < 0:
        raise ValueError("CPZ6 文件名没有终止符")
    return raw[:end].decode("shift_jis", "replace")


class Archive:
    def __init__(self, path: str):
        self.path = path
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            self.file_bytes = fh.tell()
            fh.seek(0)
            header = fh.read(HEADER_SIZE)
            (self.directory_count, dir_bytes, file_bytes_index,
             self.encryption_mode, self.data_offset) = parse_layout(header, self.file_bytes)
            fh.seek(HEADER_SIZE)
            blob = bytearray(fh.read(self.data_offset - HEADER_SIZE))
        self.key, self.seed, self.digest = keys_from_header(header)
        self.cipher = ResourceCipher(self.key, self.seed, self.digest)
        outer_index(blob, self.key)
        dirs = bytearray(blob[:dir_bytes])
        files = bytearray(blob[dir_bytes:])
        directory_index(dirs, self.key, self.digest)
        self.directories = []
        off = 0
        for _ in range(self.directory_count):
            rec = _record(dirs, off, 17)
            self.directories.append((_name(rec[16:]), word(rec, 4), word(rec, 8), word(rec, 12)))
            off += len(rec)
        if off != len(dirs):
            raise ValueError("CPZ6 目录数与索引长度不符")
        self.entries = []
        for i, (dname, count, foff, dkey) in enumerate(self.directories):
            end = self.directories[i + 1][2] if i + 1 < len(self.directories) else len(files)
            block = bytearray(files[foff:end])
            file_index(block, dkey, self.key, self.digest)
            off = 0
            for _ in range(count):
                rec = _record(block, off, 25)
                name = _name(rec[24:])
                rel = word(rec, 4) | (word(rec, 8) << 32)
                size = word(rec, 12)
                absolute = self.data_offset + rel
                if absolute + size > self.file_bytes:
                    raise ValueError("CPZ6 成员 %s 超出文件长度" % name)
                self.entries.append({
                    "dir": dname, "name": name, "size": size, "offset": absolute,
                    "checksum": word(rec, 16), "dirkey": dkey, "filekey": word(rec, 20),
                })
                off += len(rec)
            if off != len(block):
                raise ValueError("CPZ6 目录 %s 的文件数与索引长度不符" % dname)

    def find(self, name: str):
        low = name.lower()
        for i, e in enumerate(self.entries):
            if e["name"].lower() == low:
                return i
        return None

    def read(self, index: int) -> bytes:
        e = self.entries[index]
        with open(self.path, "rb") as fh:
            fh.seek(e["offset"])
            raw = bytearray(fh.read(e["size"]))
        seed = self.seed
        mixed = self.key ^ ((e["dirkey"] + e["filekey"]) & MASK)
        seed = seed ^ ((mixed + self.directory_count + 0xA3D61785) & MASK)
        got = self.cipher.decrypt(raw, seed)
        if got != e["checksum"]:
            raise ValueError("CPZ6 成员 %s 校验和不符：%#x != %#x"
                             % (e["name"], got, e["checksum"]))
        return bytes(raw)


def main() -> int:
    import argparse
    import os

    ap = argparse.ArgumentParser(description="列出/解出 CPZ6 归档成员")
    ap.add_argument("archive")
    ap.add_argument("--grep", default=None)
    ap.add_argument("--extract", default=None, help="解到该目录")
    args = ap.parse_args()

    arc = Archive(args.archive)
    hits = [(i, e) for i, e in enumerate(arc.entries)
            if args.grep is None or args.grep.lower() in e["name"].lower()]
    print("%s: %d 个成员，匹配 %d，数据区 %#x"
          % (args.archive, len(arc.entries), len(hits), arc.data_offset))
    if args.extract:
        os.makedirs(args.extract, exist_ok=True)
    for i, e in hits:
        print("  %-32s %9d  %s" % (e["name"], e["size"], e["dir"]))
        if args.extract:
            data = arc.read(i)
            with open(os.path.join(args.extract, e["name"]), "wb") as fh:
                fh.write(data)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
