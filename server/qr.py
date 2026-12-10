"""
A small QR code encoder (byte mode, error correction level M), so `lemon pair`
can show its link in the terminal without any package. Follows ISO/IEC 18004;
the structure mirrors Project Nayuki's reference encoder (MIT).

  matrix(text)   -> list of rows of booleans (True = dark)
  terminal(text) -> the code drawn with half blocks, two rows per line
"""

# Per version 1..40 (index 0 unused), for level M
ECC_CODEWORDS_PER_BLOCK = (
    None, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22, 24, 24, 28, 28, 26, 26, 26,
    26, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28,
)
ERROR_CORRECTION_BLOCKS = (
    None, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9, 9, 10, 10, 11, 13, 14, 16,
    17, 17, 18, 20, 21, 23, 25, 26, 28, 29, 31, 33, 35, 37, 38, 40, 43, 45, 47, 49,
)
ECC_FORMAT_BITS_M = 0
MIN_VERSION = 1
MAX_VERSION = 40
BYTE_MODE = 0x4
PAD_BYTES = (0xEC, 0x11)
GF_POLY = 0x11D
FORMAT_POLY = 0x537
FORMAT_MASK = 0x5412
VERSION_POLY = 0x1F25
QUIET_ZONE = 2

# Penalty weights from the standard, for choosing the mask
PENALTY_RUN = 3
PENALTY_BOX = 3
PENALTY_FINDER = 40
PENALTY_BALANCE = 10

MASKS = (
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: x * y % 2 + x * y % 3 == 0,
    lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
)


def _raw_data_modules(version):
    result = (16 * version + 128) * version + 64
    if version >= 2:
        aligns = version // 7 + 2
        result -= (25 * aligns - 10) * aligns - 55
        if version >= 7:
            result -= 36
    return result


def _data_codewords(version):
    return _raw_data_modules(version) // 8 - ECC_CODEWORDS_PER_BLOCK[version] * ERROR_CORRECTION_BLOCKS[version]


def _gf_multiply(x, y):
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * GF_POLY)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree):
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(degree):
            result[j] = _gf_multiply(result[j], root)
            if j + 1 < degree:
                result[j] ^= result[j + 1]
        root = _gf_multiply(root, 0x02)
    return result


def _rs_remainder(data, divisor):
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_multiply(coef, factor)
    return result


def _encode_data(data):
    """Pick the smallest version and return (version, codewords with EC, interleaved)."""
    for version in range(MIN_VERSION, MAX_VERSION + 1):
        count_bits = 8 if version <= 9 else 16
        capacity_bits = _data_codewords(version) * 8
        if 4 + count_bits + len(data) * 8 <= capacity_bits:
            break
    else:
        raise ValueError('text too long for a QR code')
    bits = [(BYTE_MODE >> i) & 1 for i in reversed(range(4))]
    bits += [(len(data) >> i) & 1 for i in reversed(range(count_bits))]
    for byte in data:
        bits += [(byte >> i) & 1 for i in reversed(range(8))]
    bits += [0] * min(4, capacity_bits - len(bits))
    bits += [0] * (-len(bits) % 8)
    codewords = [int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    pad = 0
    while len(codewords) < capacity_bits // 8:
        codewords.append(PAD_BYTES[pad % 2])
        pad += 1

    blocks_count = ERROR_CORRECTION_BLOCKS[version]
    ecc_len = ECC_CODEWORDS_PER_BLOCK[version]
    raw_codewords = _raw_data_modules(version) // 8
    short_blocks = blocks_count - raw_codewords % blocks_count
    short_len = raw_codewords // blocks_count
    divisor = _rs_divisor(ecc_len)
    blocks = []
    k = 0
    for i in range(blocks_count):
        size = short_len - ecc_len + (0 if i < short_blocks else 1)
        chunk = codewords[k:k + size]
        k += size
        ecc = _rs_remainder(chunk, divisor)
        if i < short_blocks:
            # Placeholder so every block lines up for interleaving; skipped below
            chunk = chunk + [None]
        blocks.append(chunk + ecc)
    result = []
    for i in range(len(blocks[0])):
        for block in blocks:
            if block[i] is not None:
                result.append(block[i])
    return version, result


class _Grid:
    def __init__(self, version):
        self.version = version
        self.size = version * 4 + 17
        self.dark = [[False] * self.size for _ in range(self.size)]
        self.is_function = [[False] * self.size for _ in range(self.size)]

    def set_function(self, x, y, is_dark):
        self.dark[y][x] = is_dark
        self.is_function[y][x] = True

    def draw_finder(self, cx, cy):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < self.size and 0 <= y < self.size:
                    distance = max(abs(dx), abs(dy))
                    self.set_function(x, y, distance not in (2, 4))

    def draw_alignment(self, cx, cy):
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                self.set_function(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)

    def alignment_positions(self):
        if self.version == 1:
            return []
        count = self.version // 7 + 2
        step = (self.version * 8 + count * 3 + 5) // (count * 4 - 4) * 2
        return [6] + [self.size - 7 - i * step for i in reversed(range(count - 1))]

    def draw_function_patterns(self):
        for i in range(self.size):
            self.set_function(6, i, i % 2 == 0)
            self.set_function(i, 6, i % 2 == 0)
        self.draw_finder(3, 3)
        self.draw_finder(self.size - 4, 3)
        self.draw_finder(3, self.size - 4)
        positions = self.alignment_positions()
        last = len(positions) - 1
        for i, x in enumerate(positions):
            for j, y in enumerate(positions):
                if (i, j) not in ((0, 0), (0, last), (last, 0)):
                    self.draw_alignment(x, y)
        # Reserve the format areas now; real bits come after the mask is known
        self.draw_format(0)
        self.draw_version()

    def draw_format(self, mask):
        data = ECC_FORMAT_BITS_M << 3 | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * FORMAT_POLY)
        bits = (data << 10 | rem) ^ FORMAT_MASK
        bit = lambda i: (bits >> i) & 1 == 1  # noqa: E731
        for i in range(6):
            self.set_function(8, i, bit(i))
        self.set_function(8, 7, bit(6))
        self.set_function(8, 8, bit(7))
        self.set_function(7, 8, bit(8))
        for i in range(9, 15):
            self.set_function(14 - i, 8, bit(i))
        for i in range(8):
            self.set_function(self.size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set_function(8, self.size - 15 + i, bit(i))
        self.set_function(8, self.size - 8, True)

    def draw_version(self):
        if self.version < 7:
            return
        rem = self.version
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * VERSION_POLY)
        bits = self.version << 12 | rem
        for i in range(18):
            is_dark = (bits >> i) & 1 == 1
            a = self.size - 11 + i % 3
            b = i // 3
            self.set_function(a, b, is_dark)
            self.set_function(b, a, is_dark)

    def draw_codewords(self, data):
        i = 0
        right = self.size - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(self.size):
                for j in range(2):
                    x = right - j
                    is_upward = ((right + 1) & 2) == 0
                    y = self.size - 1 - vert if is_upward else vert
                    if not self.is_function[y][x] and i < len(data) * 8:
                        self.dark[y][x] = (data[i >> 3] >> (7 - (i & 7))) & 1 == 1
                        i += 1
            right -= 2

    def apply_mask(self, mask):
        test = MASKS[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.is_function[y][x] and test(x, y):
                    self.dark[y][x] = not self.dark[y][x]

    def penalty(self):
        size = self.size
        score = 0
        lines = self.dark + [list(col) for col in zip(*self.dark)]
        for line in lines:
            run = 1
            for a, b in zip(line, line[1:]):
                if a == b:
                    run += 1
                else:
                    if run >= 5:
                        score += PENALTY_RUN + run - 5
                    run = 1
            if run >= 5:
                score += PENALTY_RUN + run - 5
            # Finder-like 1:1:3:1:1 runs with four light modules on either side
            text = ''.join('1' if d else '0' for d in line)
            score += PENALTY_FINDER * (text.count('10111010000') + text.count('00001011101'))
        for y in range(size - 1):
            for x in range(size - 1):
                c = self.dark[y][x]
                if c == self.dark[y][x + 1] == self.dark[y + 1][x] == self.dark[y + 1][x + 1]:
                    score += PENALTY_BOX
        dark = sum(sum(row) for row in self.dark)
        total = size * size
        score += PENALTY_BALANCE * ((abs(dark * 20 - total * 10) + total - 1) // total - 1)
        return score


def matrix(text):
    """The QR code for text (UTF-8) as rows of booleans, True for dark."""
    version, data = _encode_data(text.encode('utf-8'))
    best = None
    for mask in range(len(MASKS)):
        grid = _Grid(version)
        grid.draw_function_patterns()
        grid.draw_codewords(data)
        grid.apply_mask(mask)
        grid.draw_format(mask)
        score = grid.penalty()
        if best is None or score < best[0]:
            best = (score, grid)
    return best[1].dark


def terminal(text):
    """
    The code as text: each character is two modules (upper half block, its
    foreground the top module, its background the bottom one), in explicit
    black and white so it scans on dark and light terminal themes alike.
    """
    rows = matrix(text)
    size = len(rows)
    light = [False] * (size + 2 * QUIET_ZONE)
    padded = [light] * QUIET_ZONE + [[False] * QUIET_ZONE + row + [False] * QUIET_ZONE for row in rows] + [light] * QUIET_ZONE
    if len(padded) % 2:
        padded.append(light)
    lines = []
    for top, bottom in zip(padded[::2], padded[1::2]):
        cells = []
        for t, b in zip(top, bottom):
            fg = '30' if t else '97'
            bg = '40' if b else '107'
            cells.append(f'\x1b[{fg};{bg}m▀')
        lines.append(''.join(cells) + '\x1b[0m')
    return '\n'.join(lines)


def svg(text, module_px=8):
    """
    The code as a picture: for showing in a window on the Mac's own screen,
    where a terminal's font and line spacing can leave stripes in the text form.
    """
    rows = matrix(text)
    size = len(rows) + 2 * QUIET_ZONE
    cells = ''.join(
        f'M{x + QUIET_ZONE},{y + QUIET_ZONE}h1v1h-1z'
        for y, row in enumerate(rows) for x, dark in enumerate(row) if dark
    )
    side = size * module_px
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{side}" height="{side}" shape-rendering="crispEdges">'
        f'<rect width="{size}" height="{size}" fill="#fff"/><path d="{cells}" fill="#000"/></svg>'
    )
