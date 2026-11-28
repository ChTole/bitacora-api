"""
Analizador del Taller de Ensamblado. Implementa docs/metricas.md (summary_version 2).

Cada reinicio (assembly_reset) cierra un intento y abre otro. Cada intento se calcula por separado:
el resumen que envía el Taller es la fuente principal, y los eventos lo completan y lo verifican.
Sin resumen del cliente, el intento se calcula solo con los eventos. Después, los intentos se
combinan: el resultado es el del último y el esfuerzo es la suma de todos.
"""

from collections import Counter

from .base import Analyzer

FINAL_EVENTS = {"assembly_checked": "checked", "assembly_abandoned": "abandoned"}
RESET_EVENT = "assembly_reset"
END_EVENTS = {**FINAL_EVENTS, RESET_EVENT: "reset"}

DEVICES = ("desktop", "mobile", "xr")

# Campos que existen en el resumen del cliente y también se pueden calcular desde los eventos
COMPARED_COUNTS = ["joints_total", "joints_completed", "incorrect_joints", "failed_attempts",
                   "undos", "detaches", "help_requests", "controls_views"]
COMPARED_SECONDS = {"help_seconds": "help_requests", "controls_seconds": "controls_views"}

# Campos de la sesión que salen del último intento: el resultado al que se llegó
RESULT_FIELDS = ["outcome", "completed", "correct", "joints_total", "joints_completed", "incorrect_joints"]

# Campos de la sesión que suman todos los intentos: el esfuerzo
SUMMED_FIELDS = ["duration_seconds", "connections", "undos", "detaches", "failed_attempts", "help_requests",
                 "help_seconds", "controls_views", "controls_seconds"]
SUMMED_OPTIONAL = ["grabs", "rotations"]   # solo en el resumen del cliente

# Campos de cada elemento de attempts
ATTEMPT_FIELDS = ["outcome", "source", "duration_seconds", "joints_completed", "incorrect_joints",
                  "failed_attempts", "help_requests"]

# Campos que se toman del resumen del cliente
CLIENT_FIELDS = ["completed", "correct", "duration_seconds", "joints_total", "joints_completed",
                 "incorrect_joints", "failed_attempts", "undos", "detaches", "help_requests",
                 "help_seconds", "controls_views", "controls_seconds", "grabs", "rotations"]


class AssemblyWorkshopAnalyzer(Analyzer):
    version = 2

    def context(self, events):
        started = _first(events, "assembly_started")
        if started is None:
            return {}
        data = started.get("data") or {}
        return {
            "furniture_id": data.get("furniture_id"),
            "app_version": data.get("app_version"),
            "device": _device(data),
            # Compatibilidad con el filtro y la agrupación por mobile: se deriva de device
            "mobile": None if _device(data) is None else _device(data) == "mobile",
            "joints_total": data.get("joints"),
        }

    def summary(self, events, status):
        attempts = [_attempt(chunk) for chunk in _split_attempts(events)]
        if not attempts:
            attempts = [_attempt([])]
        return _combine(attempts)


def _split_attempts(events):
    """Separa los eventos en intentos: cada assembly_reset o evento final cierra uno."""
    attempts, current = [], []
    for event in events:
        kind = event.get("type")
        # Un assembly_started sin cierre anterior también abre un intento nuevo
        if kind == "assembly_started" and any(e.get("type") == "assembly_started" for e in current):
            attempts.append(current)
            current = []
        current.append(event)
        if kind in END_EVENTS:
            attempts.append(current)
            current = []
    # Lo que llega después del cierre, sin otro assembly_started (por ejemplo session_paused), no es un intento
    if any(e.get("type") == "assembly_started" for e in current) or (current and not attempts):
        attempts.append(current)
    elif current:
        attempts[-1].extend(current)
    return attempts


def _attempt(events):
    """Resumen de un intento, como en la tabla de metricas.md."""
    derived = _from_events(events)
    end = next((event for event in reversed(events) if event.get("type") in END_EVENTS), None)
    client = (end.get("data") or {}) if end else {}

    # Un assembly_reset con solo una parte del resumen no alcanza como fuente del cliente
    has_client = end is not None and (end["type"] in FINAL_EVENTS or "failed_attempts" in client)
    outcome = END_EVENTS[end["type"]] if end else "none"

    if not has_client:
        return {"source": "events", "outcome": outcome, **derived,
                "grabs": None, "rotations": None, "discrepancies": None}

    summary = {"source": "client", "outcome": outcome, **derived}
    for field in CLIENT_FIELDS:
        if field in client:
            summary[field] = client[field]
    for field in SUMMED_OPTIONAL:
        summary.setdefault(field, None)
    summary["discrepancies"] = _compare(client, derived)
    return summary


def _combine(attempts):
    """Combina los intentos: resultado del último, esfuerzo de todos."""
    last = attempts[-1]
    summary = {"source": last["source"]}
    summary.update({field: last[field] for field in RESULT_FIELDS})
    summary["time_to_first_joint_seconds"] = attempts[0]["time_to_first_joint_seconds"]

    for field in SUMMED_FIELDS:
        values = [attempt[field] for attempt in attempts if attempt[field] is not None]
        summary[field] = _round(sum(values)) if field.endswith("_seconds") and values else (
            sum(values) if values else None)
    for field in SUMMED_OPTIONAL:
        values = [attempt[field] for attempt in attempts]
        summary[field] = None if any(value is None for value in values) else sum(values)

    reasons = Counter()
    for attempt in attempts:
        reasons.update(attempt["failures_by_reason"])
    summary["failures_by_reason"] = dict(reasons)

    checked = [attempt for attempt in attempts if attempt["discrepancies"] is not None]
    discrepancies = [{**item, "attempt": number}
                     for number, attempt in enumerate(attempts, start=1)
                     for item in (attempt["discrepancies"] or [])]
    summary["consistent"] = not discrepancies if checked else None
    summary["discrepancies"] = discrepancies if checked else None

    summary["resets"] = sum(1 for attempt in attempts if attempt["outcome"] == "reset")
    summary["attempts"] = [{field: attempt[field] for field in ATTEMPT_FIELDS} for attempt in attempts]
    return summary


def _device(data):
    """desktop, mobile o xr. Los eventos anteriores al visor solo traen mobile."""
    device = data.get("device")
    if device in DEVICES:
        return device
    mobile = data.get("mobile")
    if isinstance(mobile, bool):
        return "mobile" if mobile else "desktop"
    return None


def _from_events(events):
    """Resumen calculado solo con los eventos (columna "Desde los eventos" de metricas.md)."""
    started = _first(events, "assembly_started")
    joints_total = (started.get("data") or {}).get("joints") if started else None

    current = {}            # uniones vigentes: (espiga, caja) → expected
    connections = 0
    first_joint_at = None
    undos = detaches = 0
    failures = Counter()
    help_requests = controls_views = 0
    help_seconds = controls_seconds = 0.0
    last_elapsed = None

    for event in events:
        data = event.get("data") or {}
        kind = event.get("type")

        if isinstance(data.get("elapsed_seconds"), (int, float)):
            last_elapsed = data["elapsed_seconds"]

        if kind == "joint_completed":
            connections += 1
            current[(data.get("tenon"), data.get("mortise"))] = bool(data.get("expected", True))
            if first_joint_at is None:
                first_joint_at = data.get("elapsed_seconds")
        elif kind == "joint_undone":
            current.pop((data.get("tenon"), data.get("mortise")), None)
            if data.get("mode") == "detach":
                detaches += 1
            else:
                undos += 1
        elif kind == "joint_attempt_failed":
            failures[data.get("reason") or "unknown"] += 1
        elif kind == "help_viewed":
            help_requests += 1
            help_seconds += data.get("duration_seconds") or 0
        elif kind == "controls_viewed":
            controls_views += 1
            controls_seconds += data.get("duration_seconds") or 0

    joints_completed = len(current)
    incorrect_joints = sum(1 for expected in current.values() if not expected)
    completed = joints_total is not None and joints_completed >= joints_total

    return {
        "completed": completed,
        "correct": completed and incorrect_joints == 0,
        "duration_seconds": _round(last_elapsed),
        "time_to_first_joint_seconds": _round(first_joint_at),
        "joints_total": joints_total,
        "joints_completed": joints_completed,
        "incorrect_joints": incorrect_joints,
        "connections": connections,
        "undos": undos,
        "detaches": detaches,
        "failed_attempts": sum(failures.values()),
        "failures_by_reason": dict(failures),
        "help_requests": help_requests,
        "help_seconds": _round(help_seconds),
        "controls_views": controls_views,
        "controls_seconds": _round(controls_seconds),
    }


def _compare(client, derived):
    """Diferencias entre el resumen del cliente y el cálculo desde los eventos."""
    discrepancies = []

    for field in COMPARED_COUNTS:
        if field in client and client[field] != derived[field]:
            discrepancies.append({"field": field, "client": client[field], "events": derived[field]})

    for field, count_field in COMPARED_SECONDS.items():
        if field not in client:
            continue
        # El cliente redondea la suma; los eventos traen cada duración redondeada.
        # La diferencia admitida es media décima por evento.
        tolerance = 0.05 * max(1, derived[count_field]) + 1e-9
        if abs(client[field] - derived[field]) > tolerance:
            discrepancies.append({"field": field, "client": client[field], "events": derived[field]})

    return discrepancies


def _first(events, kind):
    return next((event for event in events if event.get("type") == kind), None)


def _round(value):
    return None if value is None else round(float(value), 1)
