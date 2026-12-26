"""Monitores independientes del RSS. --dry-run no escribe ni envía mensajes."""
import concurrent.futures
import datetime as dt
import email.utils
import html
import json
import math
from pathlib import Path
import re
import statistics
import time
import urllib.request

import ews_alert as ews

COUNTRIES = "AR BR CL UY US DE TW".split()
FLIGHTS = {"AEP": "SABE", "EZE": "SAEZ", "Mundo": ""}
FA = "https://www.flightaware.com/live/cancelled/today"
IODA = "https://api.ioda.inetintel.cc.gatech.edu/v2/signals/raw/country/"
POWER = "https://cortesdeluz.com.ar/"
UA = "EWS-Monitor/1.0 (+https://github.com/torresl-cmyk/EWS-Monitor)"


def fresh(ts, now, max_age):
    if not -300 <= now - ts <= max_age:
        raise ValueError("dato fuera de ventana")


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=15) as response:
        date = email.utils.parsedate_to_datetime(response.headers["Date"])
        fresh(date.timestamp() - int(response.headers.get("Age", 0)), time.time(), 1800)
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("respuesta excesiva")
        return data.decode("utf-8")


def power(data, now):
    fetched = dt.datetime.fromisoformat(data["fetched_at"])
    if not fetched.tzinfo:
        raise ValueError("hora de captura sin zona")
    fresh(fetched.timestamp(), now, 900)
    if data.get("source_ts"):
        source = dt.datetime.strptime(data["source_ts"], "%Y-%m-%d %H:%M ART")
        fresh(source.replace(tzinfo=dt.timezone(dt.timedelta(hours=-3))).timestamp(), now, 1800)
    a, b = (data["totales"][name] for name in ("edenor", "edesur"))
    if not all(type(n) is int and n >= 0 for n in (a, b)):
        raise ValueError("totales inválidos")
    return a + b, f"{a+b} usuarios sin luz (Edenor {a}, Edesur {b})"


def electricity(now):
    for host in ("live", "api"):
        try:
            return power(json.loads(get(f"https://{host}.cortesdeluz.com.ar/current.json")), now)
        except Exception:
            if host == "api":
                raise


def internet(data, cc, now):
    series = next(s for group in data["data"] for s in group
                  if s["datasource"] == "ping-slash24" and s["entityCode"] == cc)
    step = series["step"]
    if not 0 < step <= 900:
        raise ValueError("intervalo inesperado")
    points = [(series["from"] + i * step, value) for i, value in enumerate(series["values"])
              if type(value) in (float, int) and math.isfinite(value) and value >= 0]
    recent = points[-3:]
    if len(recent) < 3 or recent[-1][0] - recent[0][0] != 2 * step:
        raise ValueError("faltan muestras consecutivas")
    fresh(recent[-1][0], now, 3600)
    history = [v for ts, v in points if now - 7*86400 <= ts < now - 7200]
    if len(history) * step < 86400 or statistics.median(history) <= 0:
        raise ValueError("referencia insuficiente")
    base = statistics.median(history)
    drop = 100 * (1 - statistics.median(v for _, v in recent) / base)
    return drop, f"Variación de redes que responden a IODA: {-drop:+.1f}% vs mediana semanal"


def connectivity(cc, now):
    query = f"?from={now-7*86400}&until={now}&datasource=ping-slash24"
    return internet(json.loads(get(IODA + cc + query)), cc, now)


def cancellations(page, airport, airports=FLIGHTS):
    query = re.search(r'var cancelledQuery\s*=\s*(\{[^;]+\})\s*;', page)
    if not query:
        raise ValueError("falta identificación del panel")
    params = json.loads(query[1])
    if params.get("airportFilter") != airports[airport] or params.get("timePeriod") != "today":
        raise ValueError("aeropuerto o fecha incorrecta")
    suffix = r" at [^:<]+" if airports[airport] else ""
    match = re.search(r"<h3>Total cancellations today" + suffix +
                      r":\s*([0-9][0-9,]*)\s*</h3>", html.unescape(page), re.I)
    if not match:
        raise ValueError("faltan cancelaciones")
    n = int(match[1].replace(",", ""))
    return n, f"{n} cancelaciones acumuladas hoy según FlightAware"


def sources(now):
    yield "Luz AMBA", 150000, POWER, lambda: electricity(now)
    for cc in COUNTRIES:
        yield "Internet " + cc, 25, "https://ioda.inetintel.cc.gatech.edu/country/" + cc, (
            lambda cc=cc: connectivity(cc, now))
    for code in FLIGHTS:
        url = FA + ("/" + code if code != "Mundo" else "")
        yield "Vuelos " + code, 5000 if code == "Mundo" else 20, url, (
            lambda url=url, code=code: cancellations(get(url), code))


def transition(active, key, value, threshold, detail, url, send):
    if value < threshold * 0.8:
        active.pop(key, None)
    if key in active or value < threshold:
        return False
    message = f"EWS · {key}\n{detail}\nUmbral alcanzado. Verificá la fuente antes de actuar.\n{url}"
    if not send(message):
        raise RuntimeError("Telegram no confirmó el envío")
    active[key] = ews.now_iso()
    return True


def run():
    path = Path(ews.STATE_FILE)
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    active = state.setdefault("signals_active", {})
    previous = active.copy()
    valid = 0
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [(key, limit, url, pool.submit(fetch)) for key, limit, url, fetch in sources(int(time.time()))]
        for key, limit, url, job in jobs:
            try:
                value, detail = job.result()
            except Exception as exc:
                detail = "SIN DATOS: " + type(exc).__name__
                print(f"::warning::{key} {detail}")
                failures.append(key)
                value = None
            notified = False
            if value is not None:
                valid += 1
                try:
                    notified = transition(active, key, value, limit, detail, url, ews.send_telegram)
                except Exception as exc:
                    print(f"::error::{key} envío fallido ({type(exc).__name__})")
                    failures.append("Telegram")
                    detail += " (envío fallido)"
            print(f"{key}: {detail}")
            if not ews.DRY_RUN:
                ews.log_row([ews.now_iso(), key, "", "", "", notified, detail])
    if not ews.DRY_RUN and previous != active:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    print(f"Lecturas válidas: {valid}/{len(jobs)}")
    return int(not valid or "Telegram" in failures or "Luz AMBA" in failures
               or "Internet AR" in failures or {"Vuelos AEP", "Vuelos EZE"} <= set(failures))


if __name__ == "__main__":
    raise SystemExit(run())
