"""Bybit V5 REST. Signed calls never follow redirects and never retry POSTs."""
import hashlib
import hmac
import json
import time
from decimal import Decimal as D
from urllib import request, error, parse

from .strategy import candles, analyze

MAIN = "https://api.bybit.com"
DEMO = "https://api-demo.bybit.com"


class Fault(Exception):
    """Sanitized, suitable for operator messages."""


class Rejected(Fault):
    """Definitive rejection. A timeout or duplicate ID is never classified here."""


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def http(url, data=None, headers=None, timeout=7):
    try:
        req = request.Request(url, data=data, headers=headers or {})
        with request.build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            return json.load(response)
    except error.HTTPError as ex:
        raise Fault(f"HTTP {ex.code}") from None
    except (OSError, ValueError):
        raise Fault("Сбой сети или формата ответа") from None


def pack(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def now_ms():
    return time.time_ns() // 1_000_000


class Bybit:
    def __init__(self, cfg):
        self.cfg = cfg
        self.host = {"demo": DEMO, "live": MAIN}[cfg.mode]

    def api(self, path, *, post=False, public=False, **params):
        query = pack(params).decode() if post else parse.urlencode(params)
        headers = {"Content-Type": "application/json"}
        if not public:
            stamp = str(now_ms())
            raw = (stamp + self.cfg.key + "5000" + query).encode()
            sig = hmac.new(self.cfg.secret.encode(), raw, hashlib.sha256).hexdigest()
            headers.update({"X-BAPI-API-KEY": self.cfg.key, "X-BAPI-TIMESTAMP": stamp,
                            "X-BAPI-RECV-WINDOW": "5000", "X-BAPI-SIGN": sig})
        url = (MAIN if public else self.host) + "/v5/" + path
        obj = http(url if post else url + "?" + query, query.encode() if post else None, headers)
        if obj["retCode"] != 0:
            # retMsg can contain the signed string. Do not log it.
            code = int(obj["retCode"])
            rejected = {10001, 10002, 10003, 10004, 10005, 10007, 10010, 10029,
                        110006, 110007, 110009, 110012, 110020, 110021, 110090, 110094}
            kind = Rejected if path == "order/create" and code in rejected else Fault
            raise kind(f"Bybit {path}, код {code}")
        if abs(int(obj["time"]) - now_ms()) > 4500:
            raise Fault("Проверьте синхронизацию часов и задержку Bybit")
        return obj["result"]

    def scan(self, symbol, ts):
        rows = self.api("market/kline", public=True, category="linear",
                        symbol=symbol, interval="15", limit=122)["list"]
        return analyze(symbol, candles(rows, ts))

    def market(self, symbol):
        def read(path):
            result = self.api("market/" + path, public=True, category="linear", symbol=symbol)
            return next(x for x in result["list"] if x["symbol"] == symbol)
        return read("instruments-info"), read("tickers")

    def wallet(self):
        accounts = self.api("account/wallet-balance", accountType="UNIFIED", coin="USDT")["list"]
        coin = next((c for c in accounts[0]["coin"] if c["coin"] == "USDT"), None)
        if not coin:
            return dict(balance=0., equity=0., available=0.)
        balance, equity = D(coin["walletBalance"]), D(coin["equity"])
        # Account-wide available balance may be USD and include other collateral.
        # Only size from USDT with a reserve for locked margin.
        reserved = sum(D(coin.get(k) or 0) for k in ("locked", "totalPositionIM", "totalOrderIM", "borrowAmount", "bonus"))
        available = max(D(0), min(balance, equity) - reserved)
        return dict(balance=float(balance), equity=float(equity), available=float(available))

    def positions(self, symbol=None):
        data = {"symbol": symbol} if symbol else {"settleCoin": "USDT"}
        result = self.api("position/list", category="linear", limit=200, **data)
        if result.get("nextPageCursor") and len(result["list"]) >= 200:
            raise Fault("Слишком много позиций. Используйте отдельный счёт")
        return result["list"]

    def preflight(self, symbol):
        if any(D(row["size"]) for row in self.positions()):
            raise Fault("Уже есть позиция USDT. Проверьте отдельный счёт")
        orders = self.api("order/realtime", category="linear", settleCoin="USDT", openOnly=0)
        if orders["list"]:
            raise Fault("Обнаружены чужие ордера USDT. Проверьте счёт")
        rows = self.positions(symbol)
        if len(rows) != 1 or rows[0]["positionIdx"] != 0 or D(rows[0]["size"]):
            raise Fault(f"{symbol} требует одностороннего режима без позиции")
        if D(rows[0].get("leverage") or 0) != 1:
            if self.cfg.mode != "demo":
                raise Fault(f"Установите плечо 1× для {symbol} на Bybit")
            self.api("position/set-leverage", post=True, category="linear", symbol=symbol,
                     buyLeverage="1", sellLeverage="1")
            rows = self.positions(symbol)
            if (len(rows) != 1 or rows[0]["positionIdx"] or D(rows[0]["size"])
                    or D(rows[0].get("leverage") or 0) != 1):
                raise Fault("Не подтверждено плечо 1×")

    def enter(self, trade):
        return self.api("order/create", post=True, category="linear", positionIdx=0,
                        symbol=trade["symbol"], side=trade["side"], orderLinkId=trade["id"],
                        orderType="Limit", price=trade["limit"], qty=trade["qty"],
                        timeInForce="IOC", stopLoss=trade["stop"], takeProfit=trade["take"],
                        tpslMode="Full", slOrderType="Market", tpOrderType="Market",
                        tpTriggerBy="LastPrice", slTriggerBy="LastPrice")

    def reduce(self, trade):
        return self.api("order/create", post=True, category="linear", positionIdx=0,
                        symbol=trade["symbol"], side="Sell" if trade["side"] == "Buy" else "Buy",
                        orderLinkId=trade["exit_id"], orderType="Market", qty=trade["filled"],
                        reduceOnly=True)

    def order(self, symbol, link):
        for route in ("order/realtime", "order/history"):
            rows = self.api(route, category="linear", symbol=symbol, orderLinkId=link)["list"]
            for row in rows:
                if row["orderLinkId"] == link and row["symbol"] == symbol:
                    return row
        return None

    def closed(self, trade):
        rows = self.api("position/closed-pnl", category="linear", symbol=trade["symbol"],
                        startTime=trade["created"], limit=100)["list"]
        return [r for r in rows if r["symbol"] == trade["symbol"] and
                int(r["updatedTime"]) >= trade["created"] and D(r["closedSize"]) > 0]
