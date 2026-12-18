"""Approximate replay on public Bybit candles. This module cannot send orders."""
import argparse
import time
from decimal import Decimal as D

from pulse.config import Config
from pulse.exchange import Fault, MAIN, http, now_ms
from pulse.strategy import BAR, after_session, analyze, candles, day, local, plan, rank
from urllib.parse import urlencode


def market(path, symbol, **values):
    params = urlencode(dict(category="linear", symbol=symbol, **values))
    data = http(MAIN+"/v5/market/"+path+"?"+params, timeout=15)
    if data["retCode"] != 0:
        raise Fault("Bybit отказал в доступе к истории, код " + str(data["retCode"]))
    return data["result"]["list"]


def load(symbol, end, size):
    info = market("instruments-info", symbol)[0]
    values = {}
    cursor = end-1
    while len(values) < size:
        batch = market("kline", symbol, interval="15", end=cursor, limit=min(size-len(values), 1000))
        if not batch:
            break
        for row in batch:
            values[int(row[0])] = row
        before = min(values)-1
        if before >= cursor:
            break
        cursor = before
        time.sleep(.15)
    if len(values) < size:
        raise ValueError(f"{symbol} · не хватает свечей")
    rows = [values[t] for t in sorted(values)]
    candles(rows, end)  # validates the entire sequence
    return info, [[int(r[0]), *map(float, r[1:6])] for r in rows]


def simulate(cfg, data):
    """Select with bars strictly before i. Use bar i open as first available price."""
    equity = peak = cfg.capital
    drawdown = D(0)
    date, active, trades = "", None, []
    template = data[cfg.pairs[0]][1]
    if any([b[0] for b in rows] != [b[0] for b in template] for _, rows in data.values()):
        raise ValueError("Пары не синхронизированы")
    for i in range(120, len(template)):
        ts = template[i][0]
        if day(ts) != date:
            date, start, count = day(ts), equity, 0
        base = min(cfg.capital, start)
        left = base*cfg.loss - max(D(0), start-equity)
        if not active and not after_session(ts) and count < cfg.trades and left > 0 and equity > 0:
            winners = rank([analyze(sym, data[sym][1][i-120:i]) for sym in cfg.pairs])
            if not winners:
                continue
            s = winners[0]
            sym = s["symbol"]
            info, rows = data[sym]
            ref = D(str(rows[i][1]))
            book = dict(bid1Price=ref*D(".9998"), ask1Price=ref*D("1.0002"))
            try:
                size = plan(s, info, book, cfg, min(base,equity), left)
            except ValueError:
                continue
            sign = 1 if s["side"] == "Buy" else -1
            entry = book["ask1Price"] if sign == 1 else book["bid1Price"]
            stop, take, qty = map(D, (size["stop"], size["take"], size["qty"]))
            active, count = (sym, ts), count + 1
        if not active:
            continue
        sym, entered = active
        o,h,l,c = map(lambda v:D(str(v)), data[sym][1][i][1:5])
        # Stop wins ambiguous intrabar ordering. Model gaps through stops.
        if (l <= stop if sign == 1 else h >= stop):
            out = min(o,stop) if sign == 1 else max(o,stop)
            why = "SL"
        elif (h >= take if sign == 1 else l <= take):
            out, why = take, "TP"
        elif (ts + BAR-entered >= 16*BAR or after_session(ts+BAR) or
              i == len(template)-1):
            out, why = c, "time"
        else:
            continue
        out *= 1-sign*D(".0005")
        pnl = qty*(sign*(out-entry) - cfg.fee*(entry+out))
        equity += pnl
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak-equity)/peak)
        trades.append(dict(symbol=sym, ts=entered, pnl=pnl, reason=why, sign=sign))
        active = None
    return trades, equity, drawdown


def main():
    parser = argparse.ArgumentParser(description="Симуляция M15 на закрытых свечах Bybit")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--capital", type=D, default=D("1000"))
    args = parser.parse_args()
    if not (1 <= args.days <= 180 and args.capital.is_finite() and 1 <= args.capital <= 10000000):
        parser.error("Допустимо от 1 до 180 дней и от 1 до 10 000 000 USDT")
    cfg = Config(capital=args.capital)
    end = now_ms()//BAR*BAR
    data = {sym:load(sym, end, 120+96*args.days) for sym in cfg.pairs}
    trades, equity, dd = simulate(cfg, data)
    print(f"{local(end-96*args.days*BAR):%d.%m.%Y %H:%M} — {local(end):%d.%m.%Y %H:%M} МСК")
    for t in trades:
        print(f'{local(t["ts"]):%d.%m %H:%M} {t["symbol"]} {"LONG" if t["sign"]>0 else "SHORT"} '
              f'{t["reason"]} {t["pnl"]:+.3f} USDT')
    print(f"Сделок {len(trades)}, прибыльных {sum(t['pnl']>0 for t in trades)}")
    print(f"Итог {equity:.2f} USDT, P&L {equity-cfg.capital:+.2f}, просадка по закрытиям {dd:.2%}")
    print("Оценка на свечах. Комиссии и проскальзывание смоделированы. Фандинг не учтён.")


if __name__ == "__main__":
    try:
        main()
    except (Fault, ValueError, IndexError) as ex:
        raise SystemExit(f"Не удалось проверить историю. {ex}")
