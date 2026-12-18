"""Render the actual decision-time candles both for Telegram and for vision."""
import io
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from .strategy import local

BG, PAPER, GRID = "#0c111a", "#121b28", "#253243"
INK, MUTED, GREEN, RED, BLUE = "#f4f8ff", "#9aaabd", "#43dbb6", "#ff788b", "#99afff"


@lru_cache
def font(size, bold=False):
    for name in (("segoeuib.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf") if bold else
                 ("segoeui.ttf", "DejaVuSans.ttf", "Arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    raise RuntimeError("Установите DejaVu Sans")


def png(scan, trade=None):
    im = Image.new("RGB", (1200, 780), BG)
    d = ImageDraw.Draw(im)

    def label(x, y, value, color=INK, size=21, bold=False, align="lm"):
        d.text((x, y), str(value), fill=color, font=font(size, bold), anchor=align)

    bars = scan["bars"][-48:]
    levels = [(scan["hi"], "MAX 20", BLUE), (scan["lo"], "MIN 20", BLUE)]
    if trade:
        levels = [(float(trade["take"]), "TP", GREEN), (float(trade["entry"]), "ВХОД", INK),
                  (float(trade["stop"]), "SL", RED)]
    top = max(max(b[2] for b in bars), *(r[0] for r in levels))
    bottom = min(min(b[3] for b in bars), *(r[0] for r in levels))
    scale = 358 / max(top-bottom, top * .00001)
    y = lambda p: 526 - (p - bottom) * scale
    label(38, 48, scan["symbol"], INK, 36, True)
    label(295, 50, "15 мин   /   Bybit   /   USDT", MUTED, 23)
    label(1160, 48, local(scan["at"]).strftime("%d.%m.%Y    %H:%M МСК"), MUTED, 22, align="rm")
    side = trade["side"] if trade else scan["side"]
    subtitle = ("ЛОНГ" if side == "Buy" else "ШОРТ") if side else scan["reason"]
    label(40, 100, subtitle, GREEN if side == "Buy" else RED if side else MUTED, 24, True)
    label(1160, 100, f'Объём {scan["vol"]:.2f}×    /    EMA50 {scan["ema"]:.7g}', INK, 22, align="rm")
    d.rounded_rectangle((24, 137, 1176, 711), 16, fill=PAPER)
    for i in range(6):
        yy = 168 + i * 358 / 5
        d.line((40, yy, 1010, yy), fill=GRID)
        label(1156, yy, f"{top-i*(top-bottom)/5:.7g}", MUTED, 18, align="rm")
    max_vol = max(b[5] for b in bars) or 1
    for i, (t, o, h, l, c, v) in enumerate(bars):
        x = 56 + 20 * i
        color = GREEN if c >= o else RED
        if i % 8 == 0:
            label(x, 684, local(t).strftime("%H:%M"), MUTED, 18, align="mm")
            d.line((x, 149, x, 660), fill=GRID)
        d.line((x, y(h), x, y(l)), fill=color, width=2)
        d.rectangle((x-6, min(y(o), y(c)), x+6, max(y(o), y(c))+1), fill=color)
        d.rectangle((x-6, 653-84*v/max_vol, x+6, 653), fill=color)
    for value, name, color in levels:
        yy = y(value)
        for x in range(45, 1008, 14):
            d.line((x, yy, x+7, yy), fill=color, width=2)
        label(46, yy-14, name, color, 17, True)
    for i, (value, name, color) in enumerate(levels):
        label(38+i*388, 745, f"{name}   {value:.8g}", color, 23, True)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()
