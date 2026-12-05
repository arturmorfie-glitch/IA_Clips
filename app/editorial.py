"""Transcript-backed edit alternatives. No inference or render is needed."""
import re

from subs import caption_words

GOALS = {
    "balanced": "Balancea gancho y claridad; elige ideas distintas, sin repetir tesis.",
    "teach": "Prioriza una enseñanza aplicable con ejemplo o paso concreto y conclusión.",
    "story": "Prioriza historias donde el planteamiento, el giro y el desenlace queden juntos.",
    "discussion": "Prioriza opiniones argumentadas; conserva matices y el porqué, sin fabricar polémica.",
    "portfolio": "Busca variedad: una idea práctica, una historia con desenlace y una opinión argumentada cuando existan. Evita repetir la misma tesis.",
}

SENTENCE_END = re.compile(r"[.!?…][»”\x22')\]]*$")


def finished(segment):
    return bool(SENTENCE_END.search(segment["text"].rstrip()))


def alternative(clip, segments):
    start, end = clip["start"], clip["end"]
    edge = next((i for i, segment in enumerate(segments)
                 if abs(segment["end"] - end) <= 0.45 and finished(segment)), None)
    if edge is not None and edge + 1 < len(segments) and segments[edge + 1]["start"] - end <= 3:
        for following in segments[edge + 1:]:
            new_end = following["end"] + 0.35
            if new_end - end > 12 or new_end - start > 85:
                break
            if finished(following) and new_end - end >= 1.5:
                return "extend_end", start, new_end, "Conserva una frase más de cierre."
    for i, segment in enumerate(segments[:-1]):
        if segment["end"] < start + 1.5 or not finished(segment):
            continue
        new_start = max(0, segments[i + 1]["start"] - 0.15)
        if new_start - start > 10:
            break
        if new_start - start >= 1.5 and 25 <= end - new_start <= 85:
            return "tighten_start", new_start, end, "Entra por la siguiente frase completa."
    return None


def review_variants(clip, segments, words):
    options = [{"id": "original", "label": "A · Corte propuesto", "start": clip["start"], "end": clip["end"]}]
    alternate = alternative(clip, segments)
    if alternate is not None:
        kind, start, end, explanation = alternate
        options.append({"id": kind, "label": "B · Más cierre" if kind == "extend_end" else "B · Entrada directa",
                        "start": start, "end": end, "explanation": explanation})
    for option in options:
        timed = caption_words(words, option["start"], option["end"])
        option["words"] = timed
        option["transcript"] = " ".join(word["w"] for word in timed)
    if len(options) == 2:
        before, after = options
        old_words, new_words = before["words"], after["words"]
        if after["id"] == "extend_end":
            changed = [word for word in new_words if word["e"] > before["end"] + 0.05]
        else:
            changed = [word for word in old_words if word["s"] < after["start"] - 0.05]
        after["evidence"] = " ".join(word["w"] for word in changed)[:300]
        if not after["evidence"]:
            options.pop()
    return options


def observed_preferences(reviews):
    counts = {key: 0 for key in ("extend_end", "tighten_start", "fit")}
    considered = 0
    for _, decisions in reviews:
        choices = [item for item in decisions["feedback"] if item.get("edit") is not None and item["approved"]]
        if not choices:
            continue
        considered += 1
        signals = set()
        for item in choices:
            edit = item["edit"]
            if edit["end_delta"] >= 1.5:
                signals.add("extend_end")
            if edit["start_delta"] >= 1.5:
                signals.add("tighten_start")
            if edit["framing"] == "fit":
                signals.add("fit")
        for signal in signals:
            counts[signal] += 1
    labels = {"extend_end": "Conservar más cierre", "tighten_start": "Entrar más directo",
              "fit": "Conservar el plano completo"}
    return [{"id": key, "label": labels[key], "sources": count, "reviewed": considered}
            for key, count in counts.items() if count >= 3 and count / considered >= 0.6]


QUALITY_FEEDBACK_LABELS = {
    "context": "Faltaba contexto",
    "hook": "El gancho llegaba tarde",
    "framing": "El encuadre no funcionaba",
    "captions": "Subtítulos o transcripción",
    "interest": "El momento no interesaba",
    "other": "Otro motivo",
}


def review_quality_summary(reviews):
    reviewed = accepted = 0
    counts = {key: 0 for key in QUALITY_FEEDBACK_LABELS}
    for _, decisions in reviews:
        for item in decisions.get("feedback", []):
            reviewed += 1
            accepted += bool(item.get("approved"))
            reason = item.get("reason_code")
            if reason in counts:
                counts[reason] += 1
    return {
        "reviewed_candidates": reviewed,
        "accepted": accepted,
        "acceptance_pct": round(accepted / reviewed * 100, 1) if reviewed else None,
        "reasons": [
            {"id": key, "label": QUALITY_FEEDBACK_LABELS[key], "count": count}
            for key, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
            if count
        ],
    }


def inspect_center_crop(source, start, end):
    """Estimate face cuts at three points in the source, not in the tracked output."""
    import cv2

    camera = cv2.VideoCapture(str(source))
    faces = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    samples = []
    try:
        for fraction, phase in ((0.05, "inicio"), (0.5, "mitad"), (0.9, "cierre")):
            second = start + (end - start) * fraction
            camera.set(cv2.CAP_PROP_POS_MSEC, second * 1000)
            ok, frame = camera.read()
            if not ok or faces.empty():
                samples.append({"phase": phase, "second": round(second, 2), "faces": None, "outside": None})
                continue
            height, width = frame.shape[:2]
            scale = min(1, 640 / max(width, height))
            scaled = cv2.resize(frame, (max(1, round(width * scale)), max(1, round(height * scale))))
            gray = cv2.cvtColor(scaled, cv2.COLOR_BGR2GRAY)
            found = faces.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(30, 30))
            crop_width = min(gray.shape[1], gray.shape[0] * 9 / 16)
            left, right = (gray.shape[1] - crop_width) / 2, (gray.shape[1] + crop_width) / 2
            outside = sum(1 for x, _, w, _ in found if left > x or x + w > right)
            samples.append({"phase": phase, "second": round(second, 2), "faces": len(found), "outside": outside})
    finally:
        camera.release()
    return {"samples": samples, "suggest_fit": any(sample["outside"] for sample in samples)}
