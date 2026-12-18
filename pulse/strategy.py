"""All times in milliseconds. Use only consecutive, fully closed 15m candles."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
from statistics import fmean
from math import isfinite

BAR = 900_000
MSK = timezone(timedelta(hours=3))


def local(ts):
    return datetime.fromtimestamp(ts / 1000, MSK)


def day(ts):
    return local(ts).date().isoformat()


def after_session(ts):
    return (local(ts).hour, local(ts).minute) >= (23, 45)


def candles(rows, now):
    bars = []
    end = now // BAR * BAR
    for r in sorted(rows, key=lambda x: int(x[0])):
        t = int(r[0])
        if t >= end:
            continue
        o, h, l, c, v = map(float, r[1:6])
        if (t % BAR or not all(map(isfinite, (o, h, l, c, v))) or
                not 0 < l <= min(o, c) <= max(o, c) <= h or v < 0 or
                (bars and bars[-1][0] != t - BAR)):
            raise ValueError("Некорректные свечи или разрыв данных")
        bars.append([t, o, h, l, c, v])
    if len(bars) < 100 or bars[-1][0] + BAR != end:
        raise ValueError("Недостаточно свежих закрытых свечей")
    return bars[-120:]


def analyze(symbol, bars):
    prev = bars[-21:-1]
    t, _, _, _, price, volume = bars[-1]
    high, low = max(b[2] for b in prev), min(b[3] for b in prev)
    mean = fmean(b[5] for b in prev)
    ratio = volume / mean if mean else 0
    ema = bars[0][4]
    for b in bars[1:]:
        ema += (b[4] - ema) * 2 / 51
    atr = fmean(max(b[2], a[4]) - min(b[3], a[4])
                for a, b in zip(bars[-15:-1], bars[-14:]))
    direction = "Buy" if price > high else "Sell" if price < low else ""
    trend = (direction == "Buy" and price > ema) or (direction == "Sell" and price < ema)
    reason = ("Внутри диапазона" if not direction else "Против тренда" if not trend
              else "Слабый объём" if ratio < 1.5 else "Высокая волатильность"
              if 1.5 * atr > price * .025 else "Пробой вверх" if direction == "Buy"
              else "Пробой вниз")
    side = direction if trend and ratio >= 1.5 and 1.5 * atr <= price * .025 else ""
    return dict(symbol=symbol, at=t + BAR, price=price, hi=high, lo=low, ema=ema,
                vol=ratio, atr=atr, side=side, reason=reason, bars=bars)


def rank(scans):
    return sorted((s for s in scans if s["side"]), key=lambda s: (-s["vol"], s["symbol"]))


def explain(s, scans):
    up = s["side"] == "Buy"
    rivals = [f'{r["symbol"]} {r["vol"]:.2f}×' for r in rank(scans)[1:]]
    choice = ("Самый высокий относительный объём среди сигналов. Другие сигналы — "
              + ", ".join(rivals)) if rivals else f"Единственный сигнал из {len(scans)} пар"
    level = s["hi"] if up else s["lo"]
    return (f'{choice}. Свеча закрылась на {s["price"]:.9g}, '
            f'{"выше максимума" if up else "ниже минимума"} 20 свечей ({level:.9g}) '
            f'и EMA50 ({s["ema"]:.8g}). Объём {s["vol"]:.2f}× к среднему за 20 свечей.')


def snap(value, step, up=False):
    return (value / step).to_integral_value(rounding=ROUND_CEILING if up else ROUND_FLOOR) * step


def plan(s, instrument, ticker, cfg, capital, remaining):
    """Bound adverse entry price with a marketable IOC limit. Never round size up."""
    if not s["side"] or instrument["status"] != "Trading" or instrument["contractType"] != "LinearPerpetual":
        raise ValueError("Нет сигнала или недоступен бессрочный контракт")
    tick = D(instrument["priceFilter"]["tickSize"])
    lot = instrument["lotSizeFilter"]
    buy = s["side"] == "Buy"
    close = D(str(s["price"]))
    sign = 1 if buy else -1
    limit = snap(close * (1 + sign * D(".001")), tick, not buy)
    bid, ask = D(ticker["bid1Price"]), D(ticker["ask1Price"])
    if (not 0 < bid <= ask or ask - bid > close * D(".001") or
            (buy and (ask > limit or bid <= D(str(s["hi"])))) or
            (not buy and (bid < limit or ask >= D(str(s["lo"]))))):
        raise ValueError("Спред, откат за уровень или цена ушла больше чем на 0,1%")
    dist = max(D(str(s["atr"])) * D("1.5"), close * D(".004"))
    stop = snap(close - sign * dist, tick, not buy)
    gap = abs(limit - stop)
    take = snap(limit + sign * 2 * gap, tick, buy)
    if min(take, stop) <= 0 or gap > close * D(".03"):
        raise ValueError("Некорректные уровни защиты")
    # Estimate entry and exit fees and another 0.1% for stop slippage.
    per_unit = gap + cfg.fee * (limit + stop) + stop * D(".001")
    budget = min(capital * cfg.risk, remaining)
    notional_price = max(limit, ask)
    qty = snap(min(budget / per_unit, capital / 4 / notional_price,
                   D(lot["maxOrderQty"])), D(lot["qtyStep"]))
    if qty <= 0 or qty < D(lot["minOrderQty"]) or qty * limit < D(lot["minNotionalValue"]):
        raise ValueError("Объём меньше минимума Bybit в пределах риска")
    return dict(limit=format(limit, "f"), stop=format(stop, "f"), take=format(take, "f"),
                qty=format(qty, "f"), risk=float(qty * per_unit))
