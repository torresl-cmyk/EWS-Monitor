"""EWS Global. Un episodio consolidado por Telegram. Las pruebas no escriben estado."""

import concurrent.futures
import csv
import datetime as dt
import json
from pathlib import Path
import time
import statistics
from zoneinfo import ZoneInfo

import ews_alert as bot
from global_sources import Reading, sources, correlate_cloud

ARG = ZoneInfo("America/Argentina/Buenos_Aires")


def local(ts):
    return dt.datetime.fromtimestamp(ts, ARG).strftime("%d/%m %H:%M")


def collect(now, prior=None):
    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        jobs = [
            (sector, name, pool.submit(fn, now)) for sector, name, fn in sources(prior)
        ]
        for sector, name, job in jobs:
            try:
                row = job.result()
            except Exception as exc:
                reason = type(exc).__name__ + " " + str(getattr(exc, "code", ""))
                print(f"::warning::{sector} {name} sin datos ({reason})")
                row = Reading(sector, name, 0, "sin datos")
            rows.append(row)
            print(f"{sector} {name}: {row.detail}")
    correlate_cloud(rows)
    return rows


TITLES = ["SIN DATOS", "NORMAL", "VIGILANCIA", "ALERTA", "GRAVE", "EXTREMO"]
COLORS = ["⚪", "🟢", "🟡", "🟠", "🔴", "🟣"]
CITIES = dict(
    ATL="Atlanta",
    JFK="Nueva York (JFK)",
    ORD="Chicago",
    LHR="Londres",
    CDG="París",
    FRA="Fráncfort",
)


def severity(rows):
    sectors = {r.sector for r in rows if r.level >= 3}
    peak = max((r.level for r in rows), default=0)
    return max(peak, min(5, 2 + len(sectors))) if sectors else peak


def key(r):
    return r.sector + " " + r.label


def group(r):
    return (
        "Jets privados"
        if r.label == "Jets"
        else {
            "Nube": "Infraestructura digital (EE.UU. y Europa)",
            "Aviación": "Aviación comercial",
            "Internet": "Internet europeo",
        }.get(r.sector, r.sector)
    )


def metric(r):
    if r.sector == "Aviación" and r.label in CITIES:
        if not r.detail.startswith("salidas "):
            raise ValueError("sin tasa comparable")
        return max(float(v[:-1]) for v in r.detail.split() if v.endswith("%"))
    if r.sector in ("Internet", "Electricidad"):
        return float(r.detail.split("%")[0].split()[-1])
    if r.sector == "Nube":
        if "avisos relevantes" not in r.detail:
            return None
        return int(r.detail.split()[0])


def history(rows, now):
    # Un valor por día y hora argentina. No comparar totales diarios al cruzar medianoche.
    here = dt.datetime.fromtimestamp(now, ARG)
    last = {}
    daily = {}
    lookup = {key(r): r for r in rows if r.level and r.sector != "Aviación"}
    try:
        with open(bot.LOG_FILE, encoding="utf8", newline="") as source:
            for row in csv.reader(source):
                if len(row) != 7 or row[1] not in lookup:
                    continue
                try:
                    stamp, k, lvl, _, _, _, detail = row
                    then = dt.datetime.fromisoformat(stamp).astimezone(ARG)
                    delta = (here - then).total_seconds()
                    if not 0 < delta <= 31 * 86400:
                        continue
                    r = lookup[k]
                    val = (
                        metric(Reading(r.sector, r.label, int(lvl), detail))
                        if int(lvl)
                        else None
                    )
                    if delta <= 5400 and (
                        r.label not in CITIES or then.date() == here.date()
                    ):
                        last[k] = val
                    days = (here.date() - then.date()).days
                    if val is not None and 1 <= days <= 30 and then.hour == here.hour:
                        daily.setdefault(k, {})[days] = val
                except (ValueError, IndexError, TypeError):
                    continue
    except OSError:
        pass
    return last, daily


def trend(r, last, daily):
    k = key(r)
    try:
        val = metric(r)
    except (ValueError, IndexError):
        return ""
    if val is None:
        return ""
    suffix = ""
    prev = last.get(k)
    if prev is not None:
        d = round(val - prev, 1)

        worse = d < 0 if r.sector in ("Internet", "Electricidad") else d > 0
        suffix = (
            " →"
            if not d
            else (" ↑" if worse else " ↓")
            + f"{abs(d):g}"
            + (" pp" if r.sector in ("Internet", "Electricidad", "Aviación") else "")
        )
    values = daily.get(k, {})
    if len(values) >= 7 and r.level >= 2:
        suffix += (
            f" · mediana {len(values)} días {statistics.median(values.values()):g}"
            + ("%" if r.sector in ("Internet", "Electricidad", "Aviación") else "")
        )
    return suffix


def priority(r):
    try:
        if r.level and r.label in CITIES:
            return (r.level, metric(r))
    except (ValueError, IndexError):
        pass
    return (r.level, 0)


def report(rows, now, state, kind, weekly=None, start=None):
    level = severity(rows)
    valid = sum(bool(r.level) for r in rows)
    missing = [key(r) for r in rows if not r.level]
    pending = set(missing) & set(state.get("active", []))
    title = TITLES[level]
    if level == 1 and missing:
        title = "SIN ALERTAS OBSERVADAS"
    if pending and level < 3:
        title = "ALERTA SIN RECONFIRMAR"
    header = (
        f"{COLORS[level]} NIVEL {level}/5 · {title}"
        if level
        else "⚪ SIN DATOS · ESTADO INDETERMINADO"
    )
    if pending and level < 3:
        header = "⚪ ALERTA SIN RECONFIRMAR"
    lines = [header, f"EWS GLOBAL · {kind}", local(now) + " ARG"]
    if start is not None:
        lines.append(f"Desde {local(start)} ARG · {max(0,(now-start)//60)} min")
    if pending:
        lines.append("Pendiente de verificación · " + ", ".join(sorted(pending)))
    if level >= 3:
        lines.append("Umbral superado. Causa sin confirmar.")
    elif level == 2 and not pending:
        lines.append("Sin umbrales de alerta superados.")
    last, daily = history(rows, now)
    groups = {}
    for r in rows:
        groups.setdefault(group(r), []).append(r)
    lines.append("")
    ordered = sorted(
        groups.items(), key=lambda pair: max(map(priority, pair[1])), reverse=True
    )
    for idx, (name, items) in enumerate(ordered, 1):
        items.sort(key=priority, reverse=True)
        top = items[0].level
        prefix = f"{COLORS[top]} {idx}. {name}"
        if name == "Aviación comercial":
            rates = [metric(r) for r in items if r.level]
            if rates:
                lines.append(
                    f"{prefix} · máxima tasa de cancelaciones de hoy {max(rates):g}%"
                )
                lines.append("Alerta >25% · Grave >40% · Extremo >50%")
            else:
                lines.append(prefix + " · sin datos")
            continue
        if not top:
            lines.append(prefix + " · sin datos")
        elif top == 1:
            normal = sum(bool(r.level) for r in items)
            lines.append(
                prefix
                + (
                    " · sin eventos recientes"
                    if name == "Jets privados"
                    else f" · {normal}/{len(items)} sin alertas"
                )
            )
        else:
            lines.append(prefix)
            watch = [r for r in items if r.level >= 2]
            for r in watch[:4]:
                desc = r.label + " · " + r.detail
                lines.append(desc + trend(r, last, daily))
            if len(watch) > 4:
                lines.append(f"+ {len(watch)-4} indicadores")
    if any(" ↑" in l or " ↓" in l or " →" in l for l in lines):
        lines.append("↑ empeora · ↓ mejora · → igual al control anterior")
    lines.append("")
    if weekly is not None:
        lines.append(f"Avisos de nivel 3 o más en 7 días · {weekly}")
    lines.append(f"Cobertura · {valid}/{len(rows)} ({valid/max(len(rows),1):.0%})")
    if missing:
        lines.append(
            "Sin datos · "
            + ", ".join(missing[:4])
            + (f" y {len(missing)-4} más" if len(missing) > 4 else "")
        )
    if level >= 3:
        lines.append("Verificá alcance y evolución en las fuentes.")
        if any(r.sector == "Electricidad" and r.level >= 3 for r in rows):
            lines.append("Una baja de demanda por sí sola no confirma un apagón.")
        links = list(
            dict.fromkeys(link for r in rows if r.level >= 3 for link in r.links)
        )
        lines += links[:6] + ["https://www.reuters.com/world/ · https://apnews.com/"]
    elif pending or valid < 0.8 * len(rows) or not valid:
        lines.append("Cobertura insuficiente. Consultá las fuentes afectadas.")
    else:
        lines.append("Seguimiento habitual. Sin acción inmediata.")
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

    level = severity(rows)
    new_jet = any(r.guid and r.guid != state.get("last_rss_guid") for r in events)
    if events and (
        current - old
        or new_jet
        or level > state.get("level", 1)
        or (level >= 4 and now - state.get("sent", 0) >= 3600)
    ):
        start = state.get("started", now) if old & (current | kept) else now
        if emit("alerta", report(rows, now, state, "ALERTA", start=start)):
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
            state.update(active=[], level=level)
    elif old:
        state.update(active=sorted(current | kept), level=level)
    if not errors:
        state["level"] = level
    down = {k for k, v in issues.items() if v >= 3 and k in missing}
    reported = set(state.get("reported", []))
    major_gap = bool(down) and (
        len(down) > 0.2 * len(rows)
        or any(
            all(key(r) in down for r in rows if r.sector == sector)
            for sector in {r.sector for r in rows}
        )
    )
    if major_gap and not reported:
        if emit(
            "técnico",
            f"⚪ EWS GLOBAL · COBERTURA REDUCIDA\n{local(now)} ARG · {len(rows)-len(missing)}/{len(rows)} lecturas\nSin datos en 3 controles o más · "
            + ", ".join(sorted(down))
            + "\nEsto no confirma una interrupción del servicio.",
        ):
            state["reported"] = sorted(down)
    elif reported and not major_gap and not reported.intersection(missing):
        if emit(
            "recuperación",
            f"✅ EWS GLOBAL · Cobertura recuperada\n{local(now)} ARG · {len(rows)-len(missing)}/{len(rows)} lecturas",
        ):
            state["reported"] = []
    weekly = [t for t in state.get("alerts_7d", []) if t >= now - 604800]
    if "alerta" in delivered:
        weekly.append(now)
    state["alerts_7d"] = weekly
    if heartbeat:
        emit("latido", report(rows, now, state, "INFORME SEMANAL", len(weekly)))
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
    rows = collect(now, state.get("cloud_state"))
    valid = sum(bool(r.level) for r in rows)
    print(f"Lecturas válidas: {valid}/{len(rows)}")
    if bot.HEARTBEAT or bot.DRY_RUN:
        count = sum(t >= now - 604800 for t in state.get("alerts_7d", []))
        preview = report(rows, now, state, "PRUEBA · INFORME SEMANAL", count)
        print(preview)
        if bot.DRY_RUN:
            return int(not valid)
        if not valid or not bot.send_telegram(preview):
            return 1
        print("Telegram confirmó el informe de prueba")
        return 0
    prior = state.setdefault("cloud_state", {})
    for row in rows:
        if row.cloud_state is not None:
            prior[row.label] = row.cloud_state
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
                    severity(rows),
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
