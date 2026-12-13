"""The game font (nativeVITA/font/FOT-NewRodinPro-DB.fnt): glyph metrics, and a patched copy for English.

    0x00 "FNT\\0", u32 version, u32 glyph count, u32 texture pages, f32 size (16), f32 line height (21), ...
    0x1c glyph records, 48 bytes each:
         u32 code (Unicode), u32 page, f32 u0, v0, u1, v1, f32 ?, width, height, x offset, y offset, advance

The font already has proportional ASCII. For English, the ASCII glyphs are drawn at ASCII_SCALE so more English fits
in the game's text boxes, and the space is narrowed. Tested in Vita3K: 0.85 stays legible.

The game places every glyph quad by its top edge, and the baseline is BASELINE rows below it in every cell of the
atlas. So only the width, offsets and advance are scaled in the records; the height is scaled in the texture itself,
towards the baseline (english_texture). Scaling the quad height instead lifts English above the Japanese text and
the button icons (seen on hardware).
"""
import math
import struct

from PIL import Image

import dxt
import gxt

REC = 0x1c
ASCII_SCALE = 0.85
SPACE_ADVANCE = 4.5       # original 10.0 (before scaling): far too wide next to ~8 px letters
BASELINE = 16             # rows from the top of a glyph cell to its baseline
TEXTURE = 'nativeVITA/font/vita/FOT-NewRodinPro-DB_00.tex'      # atlas page 0, holds all of ASCII
ASCII = range(0x21, 0x7f)
CONTRAST = 1.35           # resampling the rows blurs thin strokes: stretch the alpha around mid grey


class Font:
    def __init__(self, data):
        if data[:4] != b'FNT\0':
            raise ValueError('not an FNT font')
        self.data = bytearray(data)
        self.count = struct.unpack_from('<I', data, 8)[0]
        self.index = {struct.unpack_from('<I', data, REC + i * 48)[0]: i for i in range(self.count)}

    def advance(self, ch):
        i = self.index.get(ord(ch))
        return None if i is None else struct.unpack_from('<f', self.data, REC + i * 48 + 44)[0]

    def set_advance(self, ch, value):
        struct.pack_into('<f', self.data, REC + self.index[ord(ch)] * 48 + 44, value)

    def width(self, text):
        """Pixel width of one line. Characters the font lacks count as a full-width glyph."""
        return sum(self.advance(c) or 13.0 for c in text)

    def missing(self, text):
        return sorted({c for c in text if c != '\n' and ord(c) not in self.index})


def _cell(data, index):
    """(x, y, width, height) of a glyph's cell in its atlas page (1024 x 1024)."""
    o = REC + index * 48
    u0, v0 = struct.unpack_from('<2f', data, o + 8)
    w, h = struct.unpack_from('<2f', data, o + 28)
    return round(u0 * 1024), round(v0 * 1024), int(w), int(h)


def _height(h):
    """Cell height after scaling: cells that end above the baseline need more rows (empty in the atlas)."""
    return h if h >= BASELINE else math.ceil(BASELINE - (BASELINE - h) * ASCII_SCALE)


def english(data):
    f = Font(data)
    for c in ASCII:
        o = REC + f.index[c] * 48
        w, h, xo, yo, adv = struct.unpack_from('<5f', f.data, o + 28)
        v0 = struct.unpack_from('<f', f.data, o + 12)[0]
        nh = _height(h)
        struct.pack_into('<f', f.data, o + 20, v0 + nh / 1024)                                   # v1
        struct.pack_into('<5f', f.data, o + 28, w * ASCII_SCALE, nh, xo * ASCII_SCALE, yo * ASCII_SCALE,
                         adv * ASCII_SCALE)
    f.set_advance(' ', SPACE_ADVANCE)
    return f


def english_texture(data, tex):
    """Atlas page 0 with the ASCII glyphs squeezed to ASCII_SCALE of their height, towards the baseline.
    data: the original .fnt. Only the alpha of the touched DXT5 blocks is re-encoded (the colour is plain white)."""
    f = Font(data)
    g = gxt.parse(tex)
    t = g['texs'][0]
    alpha = gxt.decode(tex, t, g).getchannel('A')
    cells = []
    for c in ASCII:
        x, y, w, h = _cell(data, f.index[c])
        nh = _height(h)
        # output row -> input row: BASELINE + (row - BASELINE) / ASCII_SCALE
        new = alpha.crop((x, y, x + w, y + h)).transform(
            (w, nh), Image.AFFINE, (1, 0, 0, 0, 1 / ASCII_SCALE, BASELINE * (1 - 1 / ASCII_SCALE)), Image.BICUBIC)
        new = new.point(lambda v: max(0, min(255, round((v - 128) * CONTRAST + 128))))
        cells.append((new, (x, y, x + w, y + nh)))
    for new, box in cells:       # paste after all crops: no glyph reads another's output
        alpha.paste(new, box[:2])
    bw, bh, unit, _ = gxt.layout(t)
    raw = tex[t['off']:t['off'] + t['size']]
    lin = bytearray(gxt.unswizzle(raw, bw, bh, unit))
    px = alpha.load()
    for bx, by in sorted({(bx, by) for _, (x0, y0, x1, y1) in cells
                          for by in range(y0 // 4, (y1 + 3) // 4) for bx in range(x0 // 4, (x1 + 3) // 4)}):
        o = (by * bw + bx) * unit
        lin[o:o + 8] = dxt._alpha_block([px[bx * 4 + i % 4, by * 4 + i // 4] for i in range(16)])
    out = bytearray(tex)
    out[t['off']:t['off'] + t['size']] = gxt.swizzle(lin, bw, bh, unit, len(raw))
    return bytes(out)
