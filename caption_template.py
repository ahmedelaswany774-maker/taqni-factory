# -*- coding: utf-8 -*-
"""Text layout for 1080x1920 vertical video (Elaswany Studios).

One rule set for every text element: caption block, keyword card, anything.
Measured in pixels, enforced by the code, not by eye:

  1. first ink pixel  >= top_min      (default 115 = 6% of 1920)
  2. last  ink pixel  <= bottom_max   (default 1845)
  3. sides            >= side_margin  (default 65 = 6% of 1080); text wraps,
                      so no glyph can cross the frame edge
  4. disclosure bar   inside 1344..1536 (70-80%), never below 1560
  5. anything that breaks a rule raises CaptionError instead of rendering

The layout engine is `fit()` (wrap + shrink until it fits, else refuse).
`draw_text()` draws with it; `render_card()` does caption + disclosure.
"""
import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H = 1080, 1920
TOP_MIN = 115
BOTTOM_MAX = 1845
SIDE_MARGIN = 65
BAR_TOP, BAR_BOT = 1344, 1536
BAR_MAX_BOT = 1560
FONT_PATH = '/usr/share/fonts/truetype/noto/NotoSansArabic-CondensedBlack.ttf'
FILL = (250, 212, 7)
WHITE = (255, 255, 255)
STROKE_W = 9
SIZE_MAX, SIZE_MIN = 104, 54
DISCLOSURE = 'محتوى مولّد بالذكاء الاصطناعي - مشاهد وصوت'


class CaptionError(ValueError):
    pass


def _font(size):
    return ImageFont.truetype(FONT_PATH, size)


def wrap(text, font, max_w):
    """Greedy word wrap; every returned line measures <= max_w."""
    words, lines, cur = text.split(), [], ''
    for w in words:
        t = (cur + ' ' + w).strip()
        if font.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _block_ink(lines, font, spacing, stroke):
    scratch = Image.new('L', (W, H), 0)
    d = ImageDraw.Draw(scratch)
    y = 600
    for ln in lines:
        d.text((W // 2, y), ln, font=font, fill=255, anchor='ma',
               stroke_width=stroke, stroke_fill=255)
        y += spacing
    a = np.array(scratch)
    rows = np.where((a > 40).sum(axis=1) > 0)[0]
    cols = np.where((a > 40).sum(axis=0) > 0)[0]
    if not len(rows):
        raise CaptionError('no ink rendered')
    return int(rows.min()) - 600, int(rows.max()) - 600, int(cols.min()), int(cols.max())


def fit(text, top=TOP_MIN, bottom_max=BOTTOM_MAX, side_margin=SIDE_MARGIN,
        size_max=SIZE_MAX, size_min=SIZE_MIN, stroke=STROKE_W):
    """Largest font size whose wrapped block fits the safe area.

    Returns (size, font, spacing, lines, y) where y is the draw y for the
    first line so that the first ink pixel lands exactly on `top`.
    Raises CaptionError when nothing fits.
    """
    max_w = W - 2 * side_margin
    for size in range(size_max, size_min - 1, -2):
        font = _font(size)
        spacing = int(round(size * 1.24))
        lines = wrap(text, font, max_w)
        if max(font.getlength(l) for l in lines) + stroke * 2 > max_w:
            continue
        rel_top, rel_bot, l, r = _block_ink(lines, font, spacing, stroke)
        y = top - rel_top
        if y + rel_bot <= bottom_max and l >= side_margin - stroke and r <= W - side_margin + stroke:
            return size, font, spacing, lines, y
    raise CaptionError('does not fit: %d chars, top=%d bottom_max=%d side=%d size %d..%d'
                       % (len(text), top, bottom_max, side_margin, size_min, size_max))


def draw_text(img, text, top=TOP_MIN, fill=FILL, stroke=STROKE_W, **kw):
    size, font, spacing, lines, y = fit(text, top=top, stroke=stroke, **kw)
    d = ImageDraw.Draw(img)
    for ln in lines:
        d.text((W // 2, y), ln, font=font, fill=fill, anchor='ma',
               stroke_width=stroke, stroke_fill=(0, 0, 0))
        y += spacing
    return {'size': size, 'lines': len(lines), 'spacing': spacing}


def draw_disclosure(img, text=DISCLOSURE, size=44, scrim=(8, 8, 12), alpha=255):
    if BAR_TOP < 1344 or BAR_BOT > BAR_MAX_BOT:
        raise CaptionError('disclosure band out of 1344..1560')
    d = ImageDraw.Draw(img)
    font = _font(size)
    lines = wrap(text, font, W - 2 * SIDE_MARGIN)
    spacing = int(round(size * 1.2))
    block_h = spacing * len(lines)
    if BAR_TOP + block_h > BAR_BOT:
        raise CaptionError('disclosure text %d px taller than its band' % block_h)
    if alpha >= 255:
        d.rectangle([0, BAR_TOP, W, BAR_BOT], fill=scrim)
    else:
        ov = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(ov).rectangle([0, BAR_TOP, W, BAR_BOT], fill=scrim + (alpha,))
        img.paste(Image.alpha_composite(img.convert('RGBA'), ov).convert('RGB'), (0, 0))
    y = BAR_TOP + (BAR_BOT - BAR_TOP - block_h) // 2
    for ln in lines:
        d.text((W // 2, y), ln, font=font, fill=(255, 255, 255), anchor='ma')
        y += spacing
    return {'bar': (BAR_TOP, BAR_BOT), 'lines': len(lines)}


def ink_box(img, fill=FILL):
    """Ink bbox for a text colour. White text needs fill=WHITE."""
    a = np.array(img.convert('RGB')).astype(int)
    m = ((np.abs(a[:, :, 0] - fill[0]) < 90) & (np.abs(a[:, :, 1] - fill[1]) < 90)
         & (np.abs(a[:, :, 2] - fill[2]) < 90))
    rows = np.where(m.sum(axis=1) > 0)[0]
    cols = np.where(m.sum(axis=0) > 0)[0]
    if not len(rows):
        raise CaptionError('no ink matched fill=%s; white text needs fill=WHITE (255,255,255)' % (fill,))
    return {'top': int(rows.min()), 'bottom': int(rows.max()),
            'left': int(cols.min()), 'right': int(cols.max())}


def check(img, top=TOP_MIN, bottom_max=BOTTOM_MAX, side_margin=SIDE_MARGIN, fill=FILL):
    """Measure the rendered ink and raise if it breaks a rule.

    Pass fill=WHITE for white text: the default measures the yellow caption
    colour and would find no ink on a white card.
    """
    b = ink_box(img, fill)
    errs = []
    if b['top'] < top:
        errs.append('top %d < %d' % (b['top'], top))
    if b['bottom'] > bottom_max:
        errs.append('bottom %d > %d' % (b['bottom'], bottom_max))
    if b['left'] < side_margin or b['right'] > W - side_margin:
        errs.append('sides %d..%d outside %d..%d' % (b['left'], b['right'], side_margin, W - side_margin))
    if errs:
        raise CaptionError('; '.join(errs))
    return b


def render_card(text, disclosure=DISCLOSURE, bg=None, top=TOP_MIN, **kw):
    img = Image.new('RGB', (W, H), (0, 0, 0)) if bg is None else bg.convert('RGB').resize((W, H))
    info = draw_text(img, text, top=top, **kw)
    info['disclosure'] = draw_disclosure(img, disclosure)
    info['ink'] = check(img)
    return img, info
