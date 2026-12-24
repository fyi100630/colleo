"""QR codes for the phone page (ISO/IEC 18004): text as bytes, level L,
versions 1 to 10, which is up to 271 bytes. Nothing here needs a package."""

# For level L: (error correction codewords per block, [data codewords of each block]).
BLOCKS = {
    1: (7, [19]), 2: (10, [34]), 3: (15, [55]), 4: (20, [80]), 5: (26, [108]), 6: (18, [68] * 2), 7: (20, [78] * 2),
    8: (24, [97] * 2), 9: (30, [116] * 2), 10: (18, [68] * 2 + [69] * 2),
}  # fmt: skip
ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}  # fmt: skip
MASKS = (
    lambda r, c: (r + c) % 2 == 0, lambda r, c: r % 2 == 0, lambda r, c: c % 3 == 0, lambda r, c: (r + c) % 3 == 0,
    lambda r, c: (r // 2 + c // 3) % 2 == 0, lambda r, c: r * c % 2 + r * c % 3 == 0,
    lambda r, c: (r * c % 2 + r * c % 3) % 2 == 0, lambda r, c: ((r + c) % 2 + r * c % 3) % 2 == 0,
)  # fmt: skip

EXP, LOG = [1] * 512, [0] * 256
for i in range(1, 512):
    EXP[i] = EXP[i - 1] << 1 ^ (0x11D if EXP[i - 1] & 0x80 else 0)
for i in range(255):
    LOG[EXP[i]] = i


def correction(data, n):
    """Reed-Solomon over GF(256)."""
    poly = [1]
    for i in range(n):
        more = [0] * (len(poly) + 1)
        for j, c in enumerate(poly):
            more[j] ^= c
            more[j + 1] ^= EXP[LOG[c] + i] if c else 0
        poly = more
    rest = list(data) + [0] * n
    for i in range(len(data)):
        if lead := rest[i]:
            for j, c in enumerate(poly):
                rest[i + j] ^= EXP[LOG[lead] + LOG[c]] if c else 0
    return rest[len(data) :]


def codewords(data):
    """(version, every codeword in its order)."""
    for version, block in BLOCKS.items():
        extra_words, sizes = block
        count = 8 if version < 10 else 16
        room = sum(sizes)
        if 4 + count + 8 * len(data) <= 8 * room:
            break
    else:
        raise ValueError("too long for a QR code")
    bits = f"0100{len(data):0{count}b}" + "".join(f"{b:08b}" for b in data)
    bits += "0" * min(4, 8 * room - len(bits))
    bits += "0" * (-len(bits) % 8)
    words = [int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)]
    words += [0xEC, 0x11] * room
    blocks, at = [], 0
    for size in sizes:
        blocks.append(words[at : at + size])
        at += size
    extra = [correction(b, extra_words) for b in blocks]
    out = [b[i] for i in range(max(sizes)) for b in blocks if i < len(b)]
    return version, out + [e[i] for i in range(extra_words) for e in extra]


def _bch(value, poly, shift):
    rest = value << shift
    while rest.bit_length() >= poly.bit_length():
        rest ^= poly << (rest.bit_length() - poly.bit_length())
    return value << shift | rest


def _frame(version):
    """The fixed parts: {(row, column): dark}."""
    size, fixed = 17 + 4 * version, {}

    def square(r, c, dark):
        if 0 <= r < size and 0 <= c < size:
            fixed[r, c] = dark

    for i in range(8, size - 8):
        square(6, i, i % 2 == 0)
        square(i, 6, i % 2 == 0)
    for top, left in ((0, 0), (0, size - 7), (size - 7, 0)):
        for r in range(-1, 8):
            for c in range(-1, 8):
                ring = max(abs(r - 3), abs(c - 3))
                square(top + r, left + c, ring in (0, 1, 3))
    spots = ALIGN[version]
    for row in spots:
        for col in spots:
            if (row, col) in ((6, 6), (6, spots[-1]), (spots[-1], 6)):
                continue
            for r in range(-2, 3):
                for c in range(-2, 3):
                    square(row + r, col + c, max(abs(r), abs(c)) != 1)
    if version >= 7:
        bits = _bch(version, 0x1F25, 12)
        for i in range(18):
            dark = bool(bits >> i & 1)
            square(i // 3, size - 11 + i % 3, dark)
            square(size - 11 + i % 3, i // 3, dark)
    square(size - 8, 8, True)
    return size, fixed


def _format(size, mask):
    bits = _bch(0b01 << 3 | mask, 0x537, 10) ^ 0x5412
    out = {}
    for i in range(15):
        dark = bool(bits >> i & 1)
        if i < 6:
            out[i, 8] = dark
        elif i < 8:
            out[i + 1, 8] = dark
        elif i == 8:
            out[8, 7] = dark
        else:
            out[8, 14 - i] = dark
        if i < 8:
            out[8, size - 1 - i] = dark
        else:
            out[size - 15 + i, 8] = dark
    return out


def _penalty(m):
    """How hard a code is to read: long runs, blocks, what looks like a corner, too much of one colour."""
    size, score = len(m), 0
    for lines in (m, list(zip(*m, strict=True))):
        for line in lines:
            text = "".join("1" if x else "0" for x in line)
            run = 1
            for a, b in zip(text, text[1:] + "x", strict=True):
                if a == b:
                    run += 1
                    continue
                score += run - 2 if run >= 5 else 0
                run = 1
            score += 40 * sum(text.startswith(p, i) for p in ("10111010000", "00001011101") for i in range(size - 10))
    for r in range(size - 1):
        for c in range(size - 1):
            score += 3 * (m[r][c] == m[r][c + 1] == m[r + 1][c] == m[r + 1][c + 1])
    dark = sum(map(sum, m)) * 100 / size**2
    return score + 10 * int(abs(dark - 50) // 5)


def matrix(text):
    version, words = codewords(text.encode())
    size, fixed = _frame(version)
    taken = {**fixed, **_format(size, 0)}
    bits = [w >> i & 1 for w in words for i in range(7, -1, -1)]
    free, up = [], True
    right = size - 1
    while right > 0:
        if right == 6:
            right -= 1
        for r in range(size - 1, -1, -1) if up else range(size):
            free += [(r, c) for c in (right, right - 1) if (r, c) not in taken]
        up, right = not up, right - 2
    bits += [0] * (len(free) - len(bits))
    best = None
    for n, mask in enumerate(MASKS):
        m = [[False] * size for _ in range(size)]
        for (r, c), dark in {**fixed, **_format(size, n)}.items():
            m[r][c] = dark
        for (r, c), bit in zip(free, bits, strict=True):
            m[r][c] = bool(bit) != mask(r, c)
        score = _penalty(m)
        if best is None or score < best[0]:
            best = score, m
    return best[1]


def rows(text):
    m = matrix(text)
    edge = " " * (len(m) + 2)
    return [edge, *(" " + "".join("#" if x else " " for x in line) + " " for line in m), edge]
