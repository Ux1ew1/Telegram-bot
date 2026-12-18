import json
import queue
import secrets
import threading
import time

from .analysis import describe
from .chart import png
from .exchange import Fault, http, pack, now_ms
from .strategy import local

KEYBOARD = {"keyboard": [[{"text": s} for s in row] for row in [
    ["/status", "/chart", "/scan"], ["/history", "/why", "/risk"],
    ["/run", "/pause", "/close"]]], "resize_keyboard": True}
HELP = """Pulse · Bybit M15
/status — состояние и баланс
/scan — все пары после закрытия свечи
/chart — график позиции или первой пары
/chart ETHUSDT — выбрать инструмент
/history — последние закрытия
/why — объяснение последнего входа
/risk — риск и дневные лимиты
/run — запросить запуск новых входов
/pause — остановить новые входы
/close — запросить закрытие позиции и паузу
/help — показать команды"""


def direction(side):
    return "ЛОНГ" if side == "Buy" else "ШОРТ"


def telegram(token, method, fields, photo=None):
    if photo is None:
        data, content = pack(fields), "application/json"
    else:
        boundary = secrets.token_hex(18)
        parts = []
        for k, v in fields.items():
            value = json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else str(v)
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{value}\r\n'.encode())
        parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="pulse.png"\r\nContent-Type: image/png\r\n\r\n'.encode(),
                  photo, f'\r\n--{boundary}--\r\n'.encode()]
        data, content = b"".join(parts), "multipart/form-data; boundary=" + boundary
    response = http(f"https://api.telegram.org/bot{token}/{method}", data,
                    {"Content-Type": content}, timeout=18)
    if not response["ok"]:
        raise Fault("Telegram отклонил запрос")
    return response["result"]


def status(s):
    w, t, lim, hist = s["wallet"], s["current"], s["limits"], s["history"]
    lines = [f'Pulse   /   {s["mode"].upper()}   /   {"АКТИВЕН" if s["running"] else "ПАУЗА"}', s["note"]]
    if w and lim:
        lines += [f'Баланс {w["balance"]:,.2f} · капитал {w["equity"]:,.2f} USDT',
                  f'Сегодня {lim["realized"]:+.3f} USDT · входы {lim["count"]}/{lim["max"]}']
    if t:
        lines.append(f'{t["symbol"]} · {direction(t["side"])} · {t["state"]}')
        lines.append(f'Вход {t.get("entry","…")} · SL {t["stop"]} · TP {t["take"]}')
        lines.append(f'Открытый P&L {t.get("unreal",0):+.3f} USDT')
    if hist:
        win = sum(t["pnl"] > 0 for t in hist) / len(hist)
        lines.append(f'Последние {len(hist)} · прибыльных {win:.0%} · {sum(t["pnl"] for t in hist):+.3f} USDT')
    if s.get("decision"):
        lines.append(s["decision"])
    if s["at"]:
        lines.append(local(s["at"]).strftime("Данные на %d.%m %H:%M:%S МСК"))
    return "\n".join(lines)


class Chat:
    def __init__(self, cfg, snapshot, enabled, commands):
        self.cfg, self.snapshot, self.enabled, self.commands = cfg, snapshot, enabled, commands
        self.outbox = queue.Queue()
        self.connected = 0
        self.challenge = None
        self.started = now_ms() // 1000

    def notify(self, text, trade=None, scan=None):
        self.outbox.put((text, trade, scan))

    def handle(self, msg):
        if (msg.get("from", {}).get("id") != self.cfg.owner or
                msg.get("chat", {}).get("type") != "private" or
                msg["chat"]["id"] != self.cfg.owner):
            return
        parts = msg.get("text", "").strip().split()
        if not parts:
            return
        cmd, arg = parts[0].split("@")[0].lower(), " ".join(parts[1:])
        if cmd in ("/run", "/close", "/confirm") and (
                msg.get("date", 0) < self.started or abs(time.time() - msg.get("date", 0)) > 60):
            self.notify("Устаревшая команда. Отправьте её заново.")
            return
        s = self.snapshot()
        t = s["current"]
        hist = s["history"]
        if cmd in {"/start", "/status"}:
            self.notify(status(s) + ("\n\n" + HELP if cmd == "/start" else ""))
        elif cmd == "/pause":
            self.challenge = None
            self.enabled.clear()
            self.notify("Новые входы остановлены. Текущая позиция и заявки под наблюдением.")
        elif cmd in {"/run", "/close"}:
            if cmd == "/close" and (not t or t["state"] != "open"):
                self.notify("Нет подтверждённой открытой позиции.")
                return
            if cmd == "/run" and (s["current"] or not s["at"] or now_ms() - s["at"] > 45000):
                self.notify("Запуск недоступен. Проверьте /status и дождитесь сверки счёта без позиции.")
                return
            code = secrets.token_hex(3)
            self.challenge = (code, time.monotonic() + 60, cmd, t["id"] if t else None)
            action = "Разрешить автоматические входы" if cmd == "/run" else f'Закрыть {t["symbol"]} по рынку и поставить на паузу'
            mode = "LIVE · РЕАЛЬНЫЕ ДЕНЬГИ" if self.cfg.mode == "live" else "DEMO"
            self.notify(f"{mode} · {action}?\nДля подтверждения за 60 с отправьте\n/confirm {code}")
        elif cmd == "/confirm":
            challenge, self.challenge = self.challenge, None
            if not challenge or arg != challenge[0] or time.monotonic() > challenge[1]:
                self.notify("Код недействителен. Повторите команду.")
                return
            if challenge[2] == "/run":
                if t or not s["at"] or now_ms() - s["at"] > 45000:
                    self.notify("Состояние счёта изменилось. Проверьте /status.")
                    return
                self.enabled.set()
                self.notify(f"{self.cfg.mode.upper()} · новые входы разрешены.")
            elif t and t["id"] == challenge[3] and t["state"] == "open":
                self.enabled.clear()
                self.commands.put(("close", t["id"], now_ms()))
                self.notify("Запрошен выход. Дождитесь сообщения о закрытии.")
            else:
                self.notify("Позиция уже изменилась.")
        elif cmd == "/risk":
            lim = s["limits"]
            if not lim:
                self.notify("Жду данные счёта")
                return
            self.notify(f'База дня {lim["capital"]:.2f} USDT · риск {lim["risk"]:.2f}%\n'
                        f'Дневной лимит {lim["limit"]:.2f} USDT · осталось {lim["left"]:.2f}\n'
                        f'Входы {lim["count"]}/{lim["max"]} · 1 позиция · 1×\n'
                        'Стоп по волатильности, цель 2R, выход через 4 ч или в 23:45 МСК. '
                        'Лимиты расчётные, возможны проскальзывание и комиссии.')
        elif cmd == "/scan":
            self.notify("\n".join(f'{r["symbol"]} · {r["price"]:.7g} · {r["vol"]:.2f}× · {r["reason"]}'
                                   for r in s["scans"]) or "Жду закрытые свечи")
        elif cmd == "/history":
            self.notify("\n".join(f'{local(r["closed"]):%d.%m %H:%M}  {r["symbol"]} '
                                   f'{direction(r["side"])}  {r["pnl"]:+.3f} USDT'
                                   for r in hist[:12]) or "Закрытых сделок пока нет")
        elif cmd == "/why":
            last = t or (hist[0] if hist else None)
            self.notify((last["symbol"] + " · " + last["why"] +
                         ("\n\nИИ · " + last["ai"] if last.get("ai") else "")) if last else "Сделок пока нет")
        elif cmd == "/chart":
            if t and not arg and t.get("entry"):
                self.notify("Свечи на момент решения · " + t["why"], None, (t["signal"], t))
            else:
                scan = next((r for r in s["scans"] if not arg or r["symbol"] == arg.upper()), None)
                if scan:
                    self.notify(scan["reason"] + " · последняя закрытая свеча", None, (scan, None))
                else:
                    self.notify("График недоступен. Список инструментов в /scan")
        else:
            self.notify(HELP)

    def poll(self):
        offset = 0
        while True:
            try:
                updates = telegram(self.cfg.token, "getUpdates", dict(offset=offset, timeout=8,
                                   allowed_updates=["message"]))
                self.connected = time.monotonic()
                for u in updates:
                    offset = u["update_id"] + 1
                    self.handle(u.get("message", {}))
            except Exception as ex:
                self.enabled.clear()
                self.challenge = None
                print("Telegram · приём недоступен, пауза", type(ex).__name__, flush=True)
                time.sleep(5)

    def ai_job(self, trade, image):
        try:
            answer = describe(self.cfg, trade, image)
        except Exception:
            self.notify("Разбор Polza.AI недоступен. Условия сигнала сохранены в /why.")
            return
        self.commands.put(("ai", trade["id"], answer))

    def send(self):
        while True:
            text, trade, chart = self.outbox.get()
            image = None
            if trade:
                chart = (trade["signal"], trade)
                text += (f' · {direction(trade["side"])}\nВход {trade["entry"]} · объём {trade["filled"]}'
                         f'\nSL {trade["stop"]} · TP {trade["take"]}\n' + trade["why"])
            if chart:
                try:
                    image = png(*chart)
                    if trade and self.cfg.ai:
                        threading.Thread(target=self.ai_job, args=(trade, image), daemon=True).start()
                except Exception:
                    text += "\nНе удалось построить график. Проверьте шрифты."
            try:
                values = dict(chat_id=self.cfg.owner, reply_markup=KEYBOARD)
                if image:
                    telegram(self.cfg.token, "sendPhoto", dict(values, caption=text[:1000]), image)
                else:
                    telegram(self.cfg.token, "sendMessage", dict(values, text=text[:4000]), None)
            except Exception as ex:
                self.enabled.clear()
                self.challenge = None
                print("Telegram · ошибка доставки, пауза", type(ex).__name__, flush=True)
