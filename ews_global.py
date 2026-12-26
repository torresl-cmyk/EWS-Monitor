"""EWS Global. Un episodio consolidado por Telegram. Las pruebas no escriben estado."""

import concurrent.futures
import csv
import datetime as dt
import json
from pathlib import Path
import time
import urllib.parse
from zoneinfo import ZoneInfo

import ews_alert as bot
from global_sources import Reading, sources

ARG = ZoneInfo("America/Argentina/Buenos_Aires")


def local(ts):
    return dt.datetime.fromtimestamp(ts, ARG).strftime("%d/%m %H:%M")


def collect(now):
    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        jobs = [(sector, name, pool.submit(fn, now)) for sector, name, fn in sources()]
        for sector, name, job in jobs:
            try:
                row = job.result()
            except Exception as exc:
                reason = type(exc).__name__ + " " + str(getattr(exc, "code", ""))
                print(f"::warning::{sector} {name} sin datos ({reason})")
                row = Reading(sector, name, 0, "sin datos")
            rows.append(row)
            print(f"{sector} {name}: {row.detail}")
    return rows


def severity(events):
    sectors = len({r.sector for r in events})
    return 5 if sectors >= 3 else 4 if sectors == 2 else 3 if sectors else 1


def key(r):
    return r.sector + " " + r.label


def message(rows, events, now, start):
    level = severity(events)
    lines = [
        f"{'🟠' if level==3 else '🔴'} EWS GLOBAL · NIVEL {level}/5",
        local(now) + " ARG",
        f"Primera detección {local(start)} ARG · {(now-start)//60} min",
        f"Lecturas disponibles {sum(bool(r.level) for r in rows)}/{len(rows)}",
        "Señales por umbral. Causa sin confirmar.",
    ]
    links = []
    for sector in ("Internet", "Electricidad", "Aviación", "Nube"):
        group = [r for r in rows if r.sector == sector]
        if not group:
            continue
        lines.append("\n" + sector.upper())
        for row in group:
            if row in events or row.level in (0, 2):
                lines.append(
                    ("⚪", "🟢", "🟡", "🔴")[row.level]
                    + " "
                    + row.label
                    + " · "
                    + row.detail
                )
        normal = [r.label for r in group if r.level == 1]
        if normal:
            lines.append("Sin umbral de aviso · " + ", ".join(normal))
        for r in events:
            if r.sector == sector:
                links.extend(r.links)
    if any(r.sector == "Electricidad" for r in events):
        lines.append("Una baja de demanda por sí sola no confirma un apagón.")
    lines.append("\nVERIFICAR · enlaces de consulta")
    lines.extend(list(dict.fromkeys(links))[:10])
    terms = {
        "Internet": "internet outage Europe",
        "Nube": "cloud service outage",
        "Aviación": "flight disruptions",
        "Electricidad": "electricity grid disruption",
    }
    q = " OR ".join(dict.fromkeys(terms[r.sector] for r in events))
    lines += [
        "https://www.reuters.com/world/ · https://apnews.com/",
        "https://news.google.com/search?q=" + urllib.parse.quote("(" + q + ") when:1h"),
        "Consulta prevista cada 15 min",
    ]
    return "\n".join(lines)[:3950]


def analyze(rows, state, now, heartbeat, send):
    # Mantener abierta una anomalía sin datos, pero no usarla para escalar.
    issues = state.setdefault("failures", {})
    missing = {key(r) for r in rows if r.level == 0}
    for r in rows:
        k = key(r)
        if r.level:
            issues.pop(k, None)
        else:
            issues[k] = issues.get(k, 0) + 1
    events = [
        r
        for r in rows
        if r.level >= 3
        and (
            not r.guid
            or r.guid != state.get("last_rss_guid")
            or key(r) in state.get("active", [])
        )
    ]
    current = {key(r) for r in events}
    old = set(state.get("active", []))
    kept = old & missing
    delivered = []
    errors = []

    def emit(kind, text):
        try:
            if send(text):
                delivered.append(kind)
                return True
        except Exception:
            pass
        errors.append(kind)
        return False

    level = severity(events)
    new_jet = any(r.guid and r.guid != state.get("last_rss_guid") for r in events)
    if events and (
        current - old
        or new_jet
        or level > state.get("level", 1)
        or (level >= 4 and now - state.get("sent", 0) >= 3600)
    ):
        start = state.get("started", now) if old & (current | kept) else now
        if emit("alerta", message(rows, events, now, start)):
            state.update(
                active=sorted(current | kept), started=start, sent=now, level=level
            )
            for r in events:
                if r.guid:
                    state["last_rss_guid"] = r.guid
    elif old and not (current | kept):
        if emit(
            "cierre",
            "✅ EWS GLOBAL · Fin del aviso\n"
            + ", ".join(sorted(old))
            + f"\nSin umbral activo tras {(now-state['started'])//60} min. "
            + f"Lecturas sin datos: {len(missing)}.",
        ):
            state.update(active=[], level=1)
    elif old:
        state.update(active=sorted(current | kept), level=level)
    down = {k for k, v in issues.items() if v >= 3}
    reported = set(state.get("reported", []))
    if down - reported:
        if emit(
            "técnico",
            "⚪ EWS GLOBAL · Sin datos en tres o más controles consecutivos\n"
            + ", ".join(sorted(down))
            + "\nCobertura parcial. Revisar GitHub Actions.",
        ):
            state["reported"] = sorted(down)
    elif reported and not down:
        if emit(
            "recuperación",
            "✅ EWS GLOBAL · Fuentes recuperadas\n" + ", ".join(sorted(reported)),
        ):
            state["reported"] = []
    else:
        state["reported"] = sorted(reported & down)
    weekly = [t for t in state.get("alerts_7d", []) if t >= now - 604800]
    if "alerta" in delivered:
        weekly.append(now)
    state["alerts_7d"] = weekly
    if heartbeat:
        emit(
            "latido",
            f"💓 EWS GLOBAL · {local(now)} ARG\nLecturas {len(rows)-len(missing)}/{len(rows)}"
            + f" · cada 15 min\nAvisos de anomalía en 7 días: {len(weekly)}"
            + "\nSin datos: "
            + (", ".join(sorted(missing)) or "ninguna fuente"),
        )
    return delivered, errors


def main():
    now = int(time.time())
    path = Path(bot.STATE_FILE)
    state = json.loads(path.read_text()) if path.exists() else {}
    here = dt.datetime.fromtimestamp(now, ARG)
    weekly = (
        here.weekday() == 5
        and here.hour >= 15
        and state.get("heartbeat_date") != str(here.date())
    )
    heartbeat = bot.HEARTBEAT or weekly
    # Un disparador externo puede coincidir con el cron. No gastar dos consultas.
    if not bot.DRY_RUN and not heartbeat and now - state.get("last_poll", 0) < 600:
        print("Consulta reciente, se omite disparador duplicado")
        return 0
    rows = collect(now)
    valid = sum(bool(r.level) for r in rows)
    print(f"Lecturas válidas: {valid}/{len(rows)}")
    delivered, errors = analyze(rows, state, now, heartbeat, bot.send_telegram)
    if not bot.DRY_RUN:
        if weekly and "latido" in delivered:
            state["heartbeat_date"] = str(here.date())
        state["last_poll"] = now
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2))
        tmp.replace(path)
        with open(bot.LOG_FILE, "a", newline="", encoding="utf8") as out:
            writer = csv.writer(out)
            if not out.tell():
                writer.writerow(
                    [
                        "timestamp_utc",
                        "mode",
                        "level",
                        "airborne",
                        "expected",
                        "alerted",
                        "detail",
                    ]
                )
            stamp = bot.now_iso()
            for r in rows:
                writer.writerow([stamp, key(r), r.level, "", "", False, r.detail])
            writer.writerow(
                [
                    stamp,
                    "global",
                    severity([r for r in rows if r.level >= 3]) if valid else 0,
                    "",
                    "",
                    bool(delivered),
                    f"{valid}/{len(rows)}; {delivered}; errores={errors}",
                ]
            )
    if errors:
        print("::error::Telegram no confirmó: " + ", ".join(errors))
    return int(bool(errors) or valid == 0)


if __name__ == "__main__":
    raise SystemExit(main())
