"""Single writer. Telegram and Polza workers communicate via queues."""
import hashlib
from decimal import Decimal as D

from .exchange import Fault, Rejected, now_ms
from .strategy import BAR, after_session, day, explain, plan, rank


class Engine:
    def __init__(self, cfg, db, exchange, notify, enabled, clock=now_ms):
        self.cfg, self.db, self.api = cfg, db, exchange
        self.notify, self.enabled, self.clock = notify, enabled, clock
        self.scans = []
        self.wallet = {}
        self.limits = {}
        self.note = "Ожидаю данные Bybit"
        self.last_ok = 0
        self.last_scan = 0
        self.last_error = ""
        self.close_id = None
        self.decision = ""
        self.trade = db.active()
        fingerprint = hashlib.sha256(cfg.key.encode()).hexdigest()
        if db.get("key") not in (None, fingerprint):
            raise Fault("Ключ сменился. Сверьте позиции и архивируйте базу перед сменой счёта")
        db.set("key", fingerprint)

    def pause(self, reason):
        self.enabled.clear()
        if reason != self.last_error:
            self.notify("Пауза. " + reason, None)
        self.last_error = reason
        self.note = reason

    def snapshot(self):
        return dict(mode=self.cfg.mode, running=self.enabled.is_set(), at=self.last_ok,
                    note=self.note, wallet=self.wallet, limits=self.limits, scans=self.scans,
                    current=self.trade, history=self.db.recent(), ai=bool(self.cfg.ai),
                    model=self.cfg.model if self.cfg.ai else "", decision=self.decision)

    def ai_result(self, key, text):
        t = self.db.find(key)
        if t:
            if self.trade and self.trade["id"] == key:
                t = self.trade
            t["ai"] = text
            self.db.save(t)
            if self.trade and self.trade["id"] == key:
                self.trade = t
            self.notify("Разбор ИИ · " + t["symbol"] + "\n" + text, None)

    def begin(self, s):
        cfg = self.cfg
        self.api.preflight(s["symbol"])
        instrument, ticker = self.api.market(s["symbol"])
        capital = min(cfg.capital, D(str(self.wallet["available"])), D(str(self.limits["capital"])))
        try:
            sizing = plan(s, instrument, ticker, cfg, capital, D(str(self.limits["left"])))
        except ValueError as ex:
            self.decision = str(ex)
            return
        created = self.clock()
        if not self.enabled.is_set() or not 0 <= created - s["at"] <= 90000 or after_session(created):
            self.decision = "Вход отменён или сигнал устарел"
            return
        key = f'p15-{s["at"]}-{s["symbol"]}'[:36]
        t = dict(id=key, state="pending", created=created, symbol=s["symbol"],
                 side=s["side"], signal=s, why=explain(s, self.scans), **sizing)
        self.trade = t
        self.db.save(t)  # Write intent BEFORE the only create call for this entry.
        if not self.enabled.is_set():
            t["state"] = "cancelled"
            self.db.save(t)
            self.trade = None
            return
        try:
            self.api.enter(t)
        except Rejected:
            t["state"] = "rejected"
            self.db.save(t)
            self.trade = None
            raise
        self.decision = f'{s["symbol"]} · заявка отправлена, жду исполнения'
        self.reconcile(self.clock())
        self.limits = self.db.limits(self.clock(), self.wallet["equity"], cfg)

    def request_exit(self, t, ts, reason):
        t.update(state="closing", exit_id="x-" + t["id"][4:], exit_reason=reason, exit_at=ts)
        self.db.save(t)
        self.api.reduce(t)
        self.notify(f'{t["symbol"]} · отправлен выход reduce-only. {reason}', None)

    def settle(self, t, ts):
        rows = self.api.closed(t)
        total = sum(D(r["closedSize"]) for r in rows)
        if total != D(t["filled"]):
            if ts - t.setdefault("flat_at", ts) > 60000:
                raise Fault("Нет точного совпадения закрытого объёма. Проверьте Bybit")
            self.note = "Сверяю закрытие с Bybit"
            return
        if any(abs(D(r["avgEntryPrice"]) - D(t["entry"])) > D(t["entry"]) * D(".00001")
               for r in rows):
            raise Fault("Цена закрытой позиции не совпала с журналом")
        pnl = float(sum(D(r["closedPnl"]) for r in rows))
        price = sum(D(r["avgExitPrice"]) * D(r["closedSize"]) for r in rows) / total
        t.update(state="closed", pnl=pnl, exit=float(price),
                 closed=max(int(r["updatedTime"]) for r in rows))
        self.db.save(t)
        self.trade = None
        self.close_id = None
        self.decision = f'{t["symbol"]} · закрыто {pnl:+.3f} USDT'
        self.notify(self.decision + f' · цена {float(price):g}', None)

    def reconcile(self, ts):
        t = self.trade
        sym = t["symbol"]
        if t["state"] == "pending":
            order = self.api.order(sym, t["id"])
            if not order or order["orderStatus"] not in (
                    "Filled", "Cancelled", "PartiallyFilledCanceled", "Rejected", "Deactivated"):
                self.note = "Жду подтверждения входа"
                if ts - t["created"] > 45000:
                    raise Fault("Статус входа неизвестен. Повтор заблокирован, проверьте Bybit")
                return
            if order["side"] != t["side"] or D(order["cumExecQty"]) > D(t["qty"]):
                raise Fault("Параметры исполнения не соответствуют заявке")
            if D(order["cumExecQty"]) == 0:
                t["state"] = "cancelled"
                self.db.save(t)
                self.trade = None
                self.decision = sym + " · IOC без исполнения"
                self.notify(self.decision, None)
                return
            if D(order["avgPrice"] or 0) <= 0:
                raise Fault("Нет цены исполнения")
            t.update(entry=order["avgPrice"], filled=order["cumExecQty"], state="open")
            self.db.save(t)
            self.decision = sym + " · вход подтверждён"
            self.notify(self.decision, t.copy())

        rows = self.api.positions(sym)
        if len(rows) != 1 or rows[0]["positionIdx"] != 0:
            raise Fault("Нельзя однозначно определить позицию. Проверьте Bybit")
        p = rows[0]
        if D(p["size"]) == 0:
            self.settle(t, ts)
            return
        t.pop("flat_at", None)
        if (p["side"] != t["side"] or D(p["size"]) != D(t["filled"]) or
                abs(D(p["avgPrice"]) - D(t["entry"])) > D(t["entry"]) * D(".00001")):
            raise Fault("Размер, цена или сторона изменились. Проверьте позицию вручную")
        t.update(mark=float(p["markPrice"]), unreal=float(p["unrealisedPnl"]))
        protected = (D(p.get("stopLoss") or 0) == D(t["stop"]) and
                     D(p.get("takeProfit") or 0) == D(t["take"]))
        t["protected"] = protected
        self.note = "Сопровождаю позицию" if protected else "Проверяю защиту"
        if t["state"] == "closing":
            self.note = "Сверяю выход"
            if ts - t["exit_at"] > 30000:
                raise Fault("Выход не подтверждён. Проверьте и закройте остаток вручную")
            return
        if not protected and ts - t["created"] < 5000 and not self.close_id:
            return  # TP/SL fields may appear slightly later than the fill.
        reason = None
        if not protected or D(p.get("leverage") or 0) != 1:
            reason = "Защита или плечо 1× не подтверждены"
            self.pause(reason)
        elif self.close_id == t["id"]:
            reason = "Команда владельца"
        elif ts - t["created"] >= 16 * BAR or after_session(ts) or day(ts) != day(t["created"]):
            reason = "Лимит времени"
        elif self.limits and self.limits["left"] <= 0:
            reason = "Дневной лимит"
            self.pause(reason)
        if reason:
            self.request_exit(t, ts, reason)

    def tick(self):
        ts = self.clock()
        # First protect an existing position, even on pause or after a restart.
        if self.trade:
            self.reconcile(ts)
        self.wallet = self.api.wallet()
        self.limits = self.db.limits(ts, self.wallet["equity"], self.cfg)
        if self.trade and self.limits["left"] <= 0:
            self.reconcile(self.clock())
        end = ts // BAR * BAR
        if self.last_scan != end and ts - end >= 2500:
            scans = [self.api.scan(p, ts) for p in self.cfg.pairs]
            if any(s["at"] != end for s in scans):
                raise Fault("Свечи закрывались в разное время")
            self.scans, self.last_scan = scans, end
            self.decision = ""
        if not self.trade:
            self.close_id = None
            self.consider(end)
        self.last_ok = self.clock()
        self.last_error = ""

    def consider(self, end):
        ts = self.clock()
        if not self.enabled.is_set():
            self.note = "Новые входы на паузе"
        elif self.limits["left"] <= 0 or self.limits["count"] >= self.cfg.trades:
            self.note = "Дневной лимит · жду новых суток по Москве"
        elif self.wallet["available"] <= 0:
            self.note = "Недостаточно USDT"
        elif after_session(ts) or self.last_scan != end or not 0 <= ts - end <= 90000:
            self.note = "Жду закрытия свечи"
        elif self.db.get("processed", 0) >= end:
            self.note = "Свеча обработана"
        else:
            self.db.set("processed", end)
            winners = rank(self.scans)
            self.note = "Нет сигнала"
            if winners:
                self.note = "Проверяю вход"
                self.begin(winners[0])
