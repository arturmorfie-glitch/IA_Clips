import csv
import io
import math
from statistics import median

MAX_CSV_BYTES = 1_000_000
MAX_CSV_ROWS = 500
MIN_LEARNING_CLIPS = 6
MIN_LEARNING_VIEWS_PER_GROUP = 300
MIN_LEARNING_DIFFERENCE_PCT = 5.0
MAX_LEARNING_ADJUSTMENT = 3.0
REQUIRED_CSV_COLUMNS = {
    "project", "clip_file", "clip_id", "platform", "measured_on", "views",
}
OPTIONAL_CSV_COLUMNS = {
    "likes", "comments", "shares", "saves", "average_watch_seconds",
}
SIGNAL_LABELS = {
    "hook": "gancho",
    "curiosity": "curiosidad",
    "emotional": "carga emocional",
    "retention": "retención",
    "story": "narrativa",
    "conflict": "conflicto",
    "pattern": "ruptura de patrón",
    "action": "acción",
    "authority": "autoridad",
    "educational": "valor educativo",
}


class PerformanceCsvError(ValueError):
    pass


def parse_performance_csv(content):
    if len(content) > MAX_CSV_BYTES:
        raise PerformanceCsvError("El CSV supera el límite de 1 MB.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PerformanceCsvError("El CSV debe estar codificado en UTF-8.") from exc

    header = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = ";" if header.count(";") > header.count(",") else ","
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter)
    headers = reader.fieldnames or []
    if len(headers) != len(set(headers)):
        raise PerformanceCsvError("El CSV contiene columnas duplicadas.")
    missing = REQUIRED_CSV_COLUMNS - set(headers)
    if missing:
        raise PerformanceCsvError(
            "Faltan columnas requeridas: " + ", ".join(sorted(missing)) + "."
        )
    unexpected = set(headers) - REQUIRED_CSV_COLUMNS - OPTIONAL_CSV_COLUMNS
    if unexpected:
        raise PerformanceCsvError(
            "Columnas no reconocidas: " + ", ".join(sorted(unexpected)) + "."
        )

    entries = []
    seen = set()
    for line_number, raw in enumerate(reader, start=2):
        if raw is None:
            continue
        if None in raw:
            raise PerformanceCsvError(f"La fila {line_number} tiene más valores que columnas.")
        if all(not (value or "").strip() for value in raw.values()):
            continue
        if len(entries) >= MAX_CSV_ROWS:
            raise PerformanceCsvError(f"El CSV supera el límite de {MAX_CSV_ROWS} filas.")

        entry = {
            key: (value or "").strip()
            for key, value in raw.items()
            if key is not None
        }
        if all(not entry.get(field) for field in (
                "platform", "measured_on", "views", "likes", "comments",
                "shares", "saves", "average_watch_seconds")):
            continue
        for field in ("project", "clip_file", "clip_id", "platform", "measured_on"):
            if not entry.get(field):
                raise PerformanceCsvError(
                    f"La fila {line_number} requiere el campo «{field}»."
                )
        key = (entry["project"], entry["clip_file"], entry["clip_id"], entry["platform"])
        if key in seen:
            raise PerformanceCsvError(
                f"La fila {line_number} repite el mismo clip y plataforma."
            )
        seen.add(key)

        for field in ("views", "likes", "comments", "shares", "saves"):
            value = entry.get(field, "")
            if not value and field != "views":
                entry[field] = 0
                continue
            try:
                number = int(value)
            except ValueError as exc:
                raise PerformanceCsvError(
                    f"La fila {line_number}: «{field}» debe ser un entero."
                ) from exc
            if number < 0:
                raise PerformanceCsvError(
                    f"La fila {line_number}: «{field}» no puede ser negativo."
                )
            entry[field] = number

        average_watch = entry.get("average_watch_seconds", "")
        if average_watch:
            try:
                entry["average_watch_seconds"] = float(average_watch)
            except ValueError as exc:
                raise PerformanceCsvError(
                    f"La fila {line_number}: «average_watch_seconds» debe ser numérico."
                ) from exc
            if not math.isfinite(entry["average_watch_seconds"]) or entry["average_watch_seconds"] < 0:
                raise PerformanceCsvError(
                    f"La fila {line_number}: «average_watch_seconds» debe ser finito y no negativo."
                )
        else:
            entry["average_watch_seconds"] = None
        entry["_line_number"] = line_number
        entries.append(entry)

    if not entries:
        raise PerformanceCsvError("El CSV no contiene filas con métricas.")
    return entries


def _signal_comparisons(records):
    per_clip = {}
    for record in records:
        views = record["views"]
        duration = record.get("duration_seconds") or 0
        average_watch = record.get("average_watch_seconds")
        if views <= 0 or duration <= 0 or average_watch is None:
            continue
        key = (record["project"], record["clip_file"])
        aggregate = per_clip.setdefault(key, {
            "retention_weighted": 0.0,
            "views": 0,
            "signals": record.get("signals") or {},
        })
        aggregate["retention_weighted"] += average_watch / duration * 100 * views
        aggregate["views"] += views

    comparisons = []
    for signal, label in SIGNAL_LABELS.items():
        samples = [
            (float(item["signals"][signal]),
             item["retention_weighted"] / item["views"],
             item["views"])
            for item in per_clip.values()
            if signal in item["signals"]
            and type(item["signals"][signal]) in (int, float)
            and math.isfinite(item["signals"][signal])
        ]
        if len(samples) < MIN_LEARNING_CLIPS:
            continue
        midpoint = median(sample[0] for sample in samples)
        higher = [sample for sample in samples if sample[0] > midpoint]
        lower = [sample for sample in samples if sample[0] <= midpoint]
        if len(higher) < 3 or len(lower) < 3:
            continue

        def weighted_retention(group):
            views = sum(sample[2] for sample in group)
            return sum(sample[1] * sample[2] for sample in group) / views

        higher_retention = weighted_retention(higher)
        lower_retention = weighted_retention(lower)
        difference = higher_retention - lower_retention
        comparisons.append({
            "signal": signal,
            "label": label,
            "difference_pct": difference,
            "median_score": float(midpoint),
            "higher_retention_pct": round(higher_retention, 1),
            "lower_retention_pct": round(lower_retention, 1),
            "higher_sample": len(higher),
            "lower_sample": len(lower),
            "higher_views": sum(sample[2] for sample in higher),
            "lower_views": sum(sample[2] for sample in lower),
        })

    comparisons.sort(key=lambda item: abs(item["difference_pct"]), reverse=True)
    return comparisons


def performance_insights(records):
    return [
        {
            "signal": item["signal"],
            "label": item["label"],
            "difference_pct": round(item["difference_pct"], 1),
            "higher_retention_pct": item["higher_retention_pct"],
            "lower_retention_pct": item["lower_retention_pct"],
            "higher_sample": item["higher_sample"],
            "lower_sample": item["lower_sample"],
        }
        for item in _signal_comparisons(records)[:3]
    ]


def performance_learning_prior(records):
    prior = {}
    for comparison in _signal_comparisons(records):
        difference = comparison["difference_pct"]
        if (
            comparison["higher_views"] < MIN_LEARNING_VIEWS_PER_GROUP
            or comparison["lower_views"] < MIN_LEARNING_VIEWS_PER_GROUP
            or abs(difference) < MIN_LEARNING_DIFFERENCE_PCT
        ):
            continue
        prior[comparison["signal"]] = {
            "median_score": comparison["median_score"],
            "direction": 1 if difference > 0 else -1,
            "strength": min(abs(difference) / 10, 1.0),
        }
    return prior


def performance_summary(records):
    total_views = sum(record["views"] for record in records)
    total_interactions = sum(
        record["likes"] + record["comments"] + record["shares"] + record["saves"]
        for record in records
    )
    retention_records = [
        record for record in records
        if record["views"] > 0
        and record.get("average_watch_seconds") is not None
        and (record.get("duration_seconds") or 0) > 0
    ]
    retention_views = sum(record["views"] for record in retention_records)
    average_retention = (
        sum(
            record["average_watch_seconds"] / record["duration_seconds"]
            * 100 * record["views"]
            for record in retention_records
        ) / retention_views
        if retention_views else None
    )
    unique_clips = {(record["project"], record["clip_file"]) for record in records}
    insights = performance_insights(records)
    learning_prior = performance_learning_prior(records)
    if learning_prior:
        learning_labels = ", ".join(SIGNAL_LABELS[key] for key in learning_prior)
        insight_note = (
            f"Aprendizaje activo en {learning_labels}. Solo cambia suavemente el orden "
            f"de candidatos con un ajuste máximo de ±{MAX_LEARNING_ADJUSTMENT:g} puntos, "
            "después de superar los filtros de contexto, duración y calidad; "
            "las asociaciones no prueban causalidad."
        )
    elif insights:
        insight_note = (
            "Patrones exploratorios, no causales. La prioridad adaptativa requiere al menos "
            f"{MIN_LEARNING_CLIPS} clips, {MIN_LEARNING_VIEWS_PER_GROUP} reproducciones por grupo "
            f"y una diferencia de retención de {MIN_LEARNING_DIFFERENCE_PCT:g} puntos."
        )
    else:
        insight_note = (
            "Aún no hay suficientes clips con retención y puntuaciones de análisis. Para activar "
            f"la prioridad adaptativa se requieren al menos {MIN_LEARNING_CLIPS} clips, "
            f"{MIN_LEARNING_VIEWS_PER_GROUP} reproducciones por grupo y una diferencia de retención "
            f"de {MIN_LEARNING_DIFFERENCE_PCT:g} puntos."
        )
    return {
        "tracked_clips": len(unique_clips),
        "observations": len(records),
        "platforms": len({record["platform"] for record in records}),
        "views": total_views,
        "engagement_pct": round(total_interactions / total_views * 100, 1) if total_views else None,
        "average_retention_pct": round(average_retention, 1) if average_retention is not None else None,
        "insights": insights,
        "learning_active": bool(learning_prior),
        "learning_signals": list(learning_prior),
        "insight_note": insight_note,
    }


def editorial_learning_prior(reviews):
    """Use reviewed candidates, not platform views, as a weak preference signal."""
    if len(reviews) < 3:
        return {}
    labels = []
    for analysis, decisions in reviews:
        by_id = {item["candidate_id"]: item["approved"] for item in decisions["feedback"]}
        labels.extend(
            (candidate, by_id[candidate["candidate_id"]])
            for candidate in analysis["candidates"] if candidate["candidate_id"] in by_id
        )
    prior = {}
    for signal in SIGNAL_LABELS:
        samples = [(candidate[signal], accepted) for candidate, accepted in labels
                   if type(candidate.get(signal)) in (float, int) and math.isfinite(candidate[signal])]
        if len(samples) < 12:
            continue
        midpoint = median(value for value, _ in samples)
        high = [accepted for value, accepted in samples if value > midpoint]
        low = [accepted for value, accepted in samples if value <= midpoint]
        if min(len(high), len(low)) < 4:
            continue
        effect = sum(high) / len(high) - sum(low) / len(low)
        if abs(effect) >= 0.25:
            prior[signal] = {"median_score": midpoint, "direction": 1 if effect > 0 else -1,
                             "strength": min(abs(effect), 1) / len(SIGNAL_LABELS)}
    return prior
