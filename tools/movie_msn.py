"""Mission-movie subtitles drawn the way the original draws them (used by build_movies.py, style "msn").

The Japanese is burned into the picture, so for each cue a mask of its glyphs and dark outline is made from the
movie itself (the pixels that stay bright across the line's frames while the picture moves) and filled in from the
surrounding picture. The English is then drawn with the game's own font, white with a thin dark outline.

Cues whose box is above the bottom band are narration on a black screen: the box is painted black and the English
drawn in the cue file's "color", fading with the Japanese. Where the cue runs into a shot, the glyphs are erased
while they are still visible over the picture, and frames without them are left alone.
"""
import struct
import subprocess

from PIL import Image, ImageChops, ImageFilter, ImageStat

import font as game_font
import gxt
from build_text import game_file

W, H = 720, 408
FPS = 30
PAD = 4                       # frames edited before and after a cue
CX = 358                      # horizontal centre of the subtitles
CY = 357                      # vertical centre of the bottom subtitles (one line, or two)
LINE = 18                     # line pitch of the bottom subtitles
NARRATION_Y = 197             # centre of the first narration line
NARRATION_LINE = 22
BLACK = 30                    # brightest a "black" screen gets


class Lettering:
    """English lines rendered from the game font's atlas, as alpha images."""

    def __init__(self):
        self.font = game_font.Font(game_file('nativeVITA/font/FOT-NewRodinPro-DB.fnt').read_bytes())
        tex = game_file(game_font.TEXTURE).read_bytes()
        g = gxt.parse(tex)
        self.atlas = gxt.decode(tex, g['texs'][0], g).getchannel('A')

    def line(self, text):
        glyphs, x = [], 0.0
        for c in text:
            i = self.font.index[ord(c)]
            w, h, xo, yo, adv = struct.unpack_from('<5f', self.font.data, game_font.REC + i * 48 + 28)
            if c != ' ':
                gx, gy, gw, gh = game_font._cell(self.font.data, i)
                glyphs.append((self.atlas.crop((gx, gy, gx + gw, gy + gh)), x + xo))
            x += game_font.SPACE_ADVANCE if c == ' ' else adv
        s = 4                 # compose large, then reduce: keeps the letter spacing even
        big = Image.new('L', ((int(x) + 8) * s, 30 * s))
        for im, gx in glyphs:       # the game places every glyph by its top edge: all baselines line up
            im = im.resize((im.width * s, im.height * s), Image.BICUBIC)
            big.paste(255, (round((gx + 4) * s), 4 * s), im)
        out = big.resize((int(x) + 8, 30), Image.LANCZOS)
        return out.point(lambda v: max(0, min(255, round((v - 128) * 1.3 + 128))))

    def block(self, text, pitch, color=(255, 255, 255)):
        """RGBA image of the lines, centred, with a thin dark outline. Row 4 of line i is pitch*i + 6."""
        rows = [self.line(l) for l in text.split('\n')]
        width = max(r.width for r in rows) + 4
        a = Image.new('L', (width, pitch * (len(rows) - 1) + rows[0].height + 4))
        for i, r in enumerate(rows):
            a.paste(r, ((width - r.width) // 2, 2 + i * pitch), r)
        edge = a.point(lambda v: min(255, v * 2)).filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(0.5))
        out = Image.new('RGBA', a.size)
        out.paste((12, 10, 14, 255), (0, 0), edge.point(lambda v: min(255, int(v * 1.2))))
        fill = Image.new('RGBA', a.size, (*color, 0))
        fill.putalpha(a)
        out.alpha_composite(fill)
        return out


def _lum(img):
    r, g, b = img.split()
    return ImageChops.darker(ImageChops.darker(r, g), b)


def template(samples, box):
    """Full-frame mask of the Japanese glyphs and outline, from frames spread over the line."""
    bx0, by0, bx1, by1 = box
    two = by1 - by0 > 22
    x0, y0, x1, y1 = region = (138, 339 if two else 347, 578, 376 if two else 367)
    lums = [_lum(f.crop(region)) for f in samples]
    low = Image.frombytes('L', lums[0].size, bytes(sorted(v)[1] for v in zip(*(l.tobytes() for l in lums))))
    hist, count, top = low.histogram(), 0, 255
    while count < 40:
        count += hist[top]
        top -= 1
    dark = lums[len(lums) // 2].point(lambda v: 255 if v < top * 0.55 else 0).filter(ImageFilter.MaxFilter(5))
    # two thresholds: the strict one finds the line's extent, the loose one catches faint strokes (commas) inside it
    core = ImageChops.darker(low.point(lambda v: 255 if v > top * 0.62 else 0), dark)
    faint = ImageChops.darker(low.point(lambda v: 255 if v > top * 0.36 else 0), dark)
    cw, ch = core.size
    groups = []
    for x in range(cw):
        if core.crop((x, 0, x + 1, ch)).getbbox():
            if groups and x - groups[-1][1] <= 22:
                groups[-1][1] = x
            else:
                groups.append([x, x])
    mask = Image.new('L', (W, H))
    if not groups:
        return mask
    # the line: every group reaching into the box mirrored around the centre, or the group nearest the centre
    half = max(CX - bx0, bx1 - CX) + 6
    near = [g for g in groups if g[1] + x0 >= CX - half and g[0] + x0 <= CX + half]
    near = near or [min(groups, key=lambda g: max(g[0] + x0 - CX, CX - g[1] - x0, 0))]
    a, b = max(0, near[0][0] - 3), min(cw, near[-1][1] + 4)
    mask.paste(faint.crop((a, 0, b, ch)), (x0 + a, y0))
    return mask.filter(ImageFilter.MaxFilter(5))


def inpaint(frame, mask):
    """The frame with the masked pixels filled inwards from their surroundings."""
    bounds = mask.getbbox()
    if not bounds:
        return frame
    img = frame.copy()
    px, mp = img.load(), mask.load()
    hole = [(x, y) for y in range(bounds[1], bounds[3]) for x in range(bounds[0], bounds[2]) if mp[x, y]]
    around = ((-1, 0, 2), (1, 0, 2), (0, -1, 2), (0, 1, 2), (-1, -1, 1), (1, 1, 1), (-1, 1, 1), (1, -1, 1))

    def mix(x, y, skip):
        r = g = b = w = 0
        for dx, dy, k in around:
            q = (x + dx, y + dy)
            if q not in skip:
                c = px[q]
                r, g, b, w = r + c[0] * k, g + c[1] * k, b + c[2] * k, w + k
        return (r // w, g // w, b // w) if w else None

    todo = set(hole)
    while todo:
        ring = {p: c for p in todo if (c := mix(*p, todo))}
        for p, c in ring.items():
            px[p] = c
        todo -= ring.keys()
    for _ in range(6):
        for p in hole:
            px[p] = mix(*p, ())
    return img


def _bright(img):
    r, g, b = img.split()
    return ImageChops.lighter(ImageChops.lighter(r, g), b)


def _black_screen(frame, area):
    return _bright(frame.crop((0, area[1] - 60, W, area[1] - 20))).getextrema()[1] <= BLACK


class Narration:
    """One narration cue: where its Japanese is, and how strongly a frame shows it."""

    def __init__(self, samples, area):
        self.area = area
        clean = [_bright(f.crop(area)) for f in samples if _black_screen(f, area)]
        if not clean:
            raise ValueError('a narration cue needs frames on a black screen')
        union = clean[0]
        for c in clean[1:]:
            union = ImageChops.lighter(union, c)
        self.peak = max(1, union.getextrema()[1])
        self.core = union.point(lambda v: 255 if v > self.peak * 0.4 else 0)
        self.ring = ImageChops.subtract(self.core.filter(ImageFilter.MaxFilter(9)),
                                        self.core.filter(ImageFilter.MaxFilter(5)))
        self.contrast = max(1, self._contrast(union))
        self.mask = Image.new('L', (W, H))
        self.mask.paste(self.core.filter(ImageFilter.MaxFilter(5)), area[:2])

    def _contrast(self, lum):
        return ImageStat.Stat(lum, self.core).mean[0] - ImageStat.Stat(lum, self.ring).mean[0]

    def apply(self, frame):
        """(frame without the Japanese, opacity of the English); opacity 0 means: leave the frame alone."""
        lum = _bright(frame.crop(self.area))
        if _black_screen(frame, self.area):
            frame.paste((0, 0, 0), self.area)
            return frame, min(1.0, lum.getextrema()[1] / self.peak)
        level = min(1.0, self._contrast(lum) / self.contrast)
        if level < 0.12:
            return frame, 0
        return inpaint(frame, self.mask), level


def read_frames(ffmpeg, src):
    p = subprocess.Popen([ffmpeg, '-loglevel', 'error', '-i', str(src), '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                         stdout=subprocess.PIPE)
    while len(data := p.stdout.read(W * H * 3)) == W * H * 3:
        yield Image.frombytes('RGB', (W, H), data)
    if p.wait():
        raise RuntimeError(f'ffmpeg could not decode {src}')


def build(src, dst, spec, ffmpeg, encode, preview=None):
    lettering = Lettering()
    color = tuple(spec.get('color', (255, 255, 255)))
    cues = sorted(spec['cues'], key=lambda c: c['start'])
    spans = [(round(c['start'] * FPS), round(c['end'] * FPS)) for c in cues]

    # first pass: only the frames the masks are made from
    wanted = [[a + int((b - a - 1) * (0.2 + 0.1 * i)) for i in range(7)] for a, b in spans]
    need = {k for w in wanted for k in w}
    kept = {k: f for k, f in enumerate(read_frames(ffmpeg, src)) if k in need}

    plan = {}
    for i, (cue, (a, b)) in enumerate(zip(cues, spans)):
        samples = [kept[k] for k in wanted[i] if k in kept]
        box = cue['box']
        if box[1] < 300:        # narration
            area = (box[0], box[1] - 4, box[2], box[3] + 8)
            text = lettering.block(cue['en'], NARRATION_LINE, color)
            top = NARRATION_Y - 16
            job = (Narration(samples, area), text, top)
        else:
            text = lettering.block(cue['en'], LINE, color)
            ink = text.getbbox()
            job = (template(samples, box), text, CY - (ink[1] + ink[3]) // 2)
        if preview:
            text.save(preview / f'{dst.parent.name}_{i:03d}.png')
        first = max(0, a - PAD, spans[i - 1][1] if i else 0)
        last = min(b + PAD, spans[i + 1][0] if i + 1 < len(spans) else b + PAD)
        for k in range(first, last):
            plan[k] = job

    args = [ffmpeg, '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}',
            '-r', str(FPS), '-i', '-', '-i', str(src), '-map', '0:v', '-map', '1:a?', *encode, str(dst)]
    out = subprocess.Popen(args, stdin=subprocess.PIPE)
    for k, frame in enumerate(read_frames(ffmpeg, src)):
        if k in plan:
            erase, text, top = plan[k]
            level = 1.0
            if isinstance(erase, Narration):
                frame, level = erase.apply(frame)
                if 0 < level < 1:
                    text = text.copy()
                    text.putalpha(text.getchannel('A').point(lambda v: int(v * level)))
            else:
                frame = inpaint(frame, erase)
            if level:
                frame = frame.convert('RGBA')
                frame.alpha_composite(text, (CX - text.width // 2, top))
                frame = frame.convert('RGB')
        out.stdin.write(frame.tobytes())
    out.stdin.close()
    if out.wait():
        raise RuntimeError(f'ffmpeg could not write {dst}')
