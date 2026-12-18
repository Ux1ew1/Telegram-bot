import base64

from .exchange import http, pack


def describe(cfg, trade, image):
    # Explicit allow-list. The journal, Telegram IDs, order size and balance stay local.
    facts = {k: trade[k] for k in ("symbol", "side", "entry", "stop", "take", "why")}
    facts.update({k: trade["signal"][k] for k in ("price", "ema", "hi", "lo", "atr", "vol")})
    data = "data:image/png;base64," + base64.b64encode(image).decode()
    prompt = ("По-русски кратко объясни уже совершённую сделку на M15. "
              "Используй только факты алгоритма и изображение. "
              "Скажи, почему выбрана эта монета, чем подтверждён пробой и где риск ложного входа. "
              "Цена entry — фактическое исполнение. Не придумывай новости, показатели и прогнозы. "
              "До 550 знаков, без разметки и советов. Данные: " + pack(facts).decode())
    payload = {"model": cfg.model, "max_tokens": 400, "messages": [
        {"role": "user", "content": [{"type": "text", "text": prompt},
                                     {"type": "image_url", "image_url": {"url": data}}]}]}
    result = http("https://polza.ai/api/v1/chat/completions", pack(payload),
                  {"Authorization": "Bearer " + cfg.ai, "Content-Type": "application/json"}, timeout=30)
    text = result["choices"][0]["message"]["content"].strip()
    if not text:
        raise ValueError("Пустой ответ модели")
    return text[:950]
