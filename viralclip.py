#!/usr/bin/env python3
"""Legacy CLI: long video -> short clips. Not used by ViralClip Studio.

This tool transcribes locally but sends transcript text to Anthropic for analysis.
Use the local Studio app unless you explicitly accept that external transfer.

Uso:
    python viralclip.py podcast.mp4 --allow-anthropic --out salida --max-clips 8

Requires an Anthropic API key, FFmpeg/FFprobe on PATH, and the optional Anthropic package.
"""
import argparse, hashlib, json, os, re, shutil, subprocess, sys
from pathlib import Path

import cv2
import numpy as np

LLM_MODEL = os.getenv("VIRALCLIP_LLM", "claude-sonnet-5-5")
W, H = 1080, 1920
MIN_DUR, MAX_DUR = 20, 90
PLATFORMS = {"tiktok": 15, "reels": 12, "shorts": 15}  # Mbps
FILLERS = {"eh", "ehh", "em", "emm", "mmm", "um", "uh"}
DANGER = {"error", "errores", "peligro", "peligroso", "nunca", "fracaso", "fracasa", "fracasan",
          "perder", "pierdes", "riesgo", "mentira", "cuidado", "estafa", "miedo", "problema", "quiebra"}
ACTION = {"haz", "hacer", "empieza", "empezar", "deja", "evita", "usa", "crea", "compra", "vende",
          "aprende", "prueba", "cambia", "aplica", "escribe", "invierte", "ahorra", "mide"}
PROFILES = {
    "podcast": {"desc": "conversación o entrevista con 2 o más personas", "framing": "face", "dur": (25, 90), "gap": 0.45, "zoom": 1.0,
                "hint": "Prioriza opiniones fuertes, controversias, desacuerdos, historias personales y frases memorables. Incluye la pregunta si el contexto la necesita."},
    "vlog": {"desc": "vlog o blog personal a cámara, una persona", "framing": "face", "dur": (15, 60), "gap": 0.30, "zoom": 1.3,
             "hint": "Prioriza historias personales, confesiones, emociones y consejos. Ritmo rápido, el gancho debe ir en la primera frase."},
    "tutorial": {"desc": "tutorial, curso o grabación de pantalla", "framing": "blur_fit", "dur": (20, 75), "gap": 0.5, "zoom": 0.0,
                 "hint": "Prioriza consejos accionables, atajos, errores comunes y resultados concretos. Cada clip debe enseñar algo completo por sí mismo."},
    "conferencia": {"desc": "conferencia, webinar o charla con diapositivas", "framing": "auto", "dur": (25, 90), "gap": 0.5, "zoom": 0.7,
                    "hint": "Prioriza datos sorprendentes, afirmaciones contraintuitivas y frases citables."},
    "escenario": {"desc": "escena, evento, directo, stream o vídeo sin cara dominante", "framing": "auto", "dur": (15, 60), "gap": 0.9, "zoom": 0.5,
                  "hint": "Prioriza reacciones, humor, clímax y momentos de emoción. Evita fragmentos con poca información hablada."},
}
YELLOW, GREEN, RED, BLUE = "&H0000FFFF&", "&H0000FF00&", "&H000000FF&", "&H00FF8000&"  # ASS = BGR


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def run(cmd, **kw):
    r = sh(cmd, **kw)
    if r.returncode != 0:
        raise RuntimeError(f"Falló: {' '.join(map(str, cmd[:6]))}...\n{r.stderr[-1500:]}")
    return r


# ───────────────────────── Hardware ─────────────────────────
def detect_hw():
    """Elige el mejor encoder H.264 que realmente funcione (prueba un encode mínimo)."""
    options = [("nvenc", "h264_nvenc", ["-preset", "p5"]), ("qsv", "h264_qsv", ["-preset", "medium"]),
               ("amf", "h264_amf", ["-quality", "quality"]), ("cpu", "libx264", ["-preset", "medium"])]
    enc = {"name": "cpu", "v": ["-c:v", "libx264", "-preset", "medium"]}
    for name, codec, extra in options:
        t = sh(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                "-c:v", codec, *extra, "-f", "null", "-"])
        if t.returncode == 0:
            enc = {"name": name, "v": ["-c:v", codec, *extra]}
            break
    try:
        import ctranslate2
        dev = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    except Exception:
        dev = "cpu"
    return enc, dev


# ───────────────────────── Agente 1: transcripción ─────────────────────────
def ts(t, sep=","):
    return f"{int(t//3600):02d}:{int(t%3600//60):02d}:{int(t%60):02d}{sep}{int(t%1*1000):03d}"


def transcribe(video, wd, dev):
    cache = wd / "transcript.json"
    if cache.exists():
        print("· Transcripción en caché")
        return json.loads(cache.read_text(encoding="utf-8"))
    from faster_whisper import WhisperModel
    print(f"· Transcribiendo con Whisper large-v3 ({dev})...")
    def run_whisper(device):
        model = WhisperModel("large-v3", device=device, compute_type="int8_float16" if device == "cuda" else "int8")
        gen, inf = model.transcribe(str(video), word_timestamps=True, vad_filter=True, beam_size=5)
        return list(gen), inf  # list() fuerza la ejecución aquí para capturar errores de CUDA
    try:
        segs, info = run_whisper(dev)
    except Exception as e:
        if dev != "cuda":
            raise
        print(f"  ! Falló la GPU ({str(e)[:120]}). Reintentando en CPU...")
        segs, info = run_whisper("cpu")
    out = {"language": info.language, "segments": []}
    for s in segs:
        out["segments"].append({"start": s.start, "end": s.end, "text": s.text.strip(),
                                "words": [{"w": w.word.strip(), "start": w.start, "end": w.end}
                                          for w in (s.words or [])]})
    cache.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for ext, sep in (("srt", ","), ("vtt", ".")):
        lines = ["WEBVTT\n"] if ext == "vtt" else []
        for i, s in enumerate(out["segments"], 1):
            if ext == "srt":
                lines.append(str(i))
            lines += [f"{ts(s['start'], sep)} --> {ts(s['end'], sep)}", s["text"], ""]
        (wd / f"subtitles.{ext}").write_text("\n".join(lines), encoding="utf-8")
    return out


# ───────────────────────── Agentes 2 y 3: análisis viral + ganchos ─────────────────────────
SYSTEM = """Eres analista de contenido viral para TikTok/Reels/Shorts. Recibes una transcripción con marcas [inicio-fin] en segundos.
Selecciona fragmentos AUTOCONTENIDOS de 20 a 90 s que empiecen al inicio de una frase y terminen al final de una frase, con contexto completo.
Busca: controversias, opiniones fuertes, historias personales, emociones intensas, datos sorprendentes, consejos accionables, errores comunes, casos de éxito, frases memorables, humor.
Puntúa cada uno con 5 criterios de 0 a 20: hook, emotion, retention, share, curiosity. Sé exigente: la mayoría de fragmentos deben quedar por debajo de 75 en total.
Devuelve SOLO un array JSON, sin texto extra ni markdown. Cada elemento:
{"start":float,"end":float,"hook":int,"emotion":int,"retention":int,"share":int,"curiosity":int,
"titles":{"curiosidad":str,"shock":str,"miedo":str,"oportunidad":str,"historia":str},
"hashtags":[5-8 strings],"keywords":[hasta 12 palabras clave tal como aparecen],
"reason":str,"thumbnail_time":float}
Títulos en MAYÚSCULAS, máximo 8 palabras. Si no hay nada que valga la pena, devuelve []."""


def classify(tr, wd, forced):
    """Detecta el tipo de contenido a partir de la transcripción (o usa el forzado por --type)."""
    if forced != "auto":
        return forced
    cache = wd / "profile.txt"
    if cache.exists():
        return cache.read_text().strip()
    import anthropic
    sample = " ".join(x["text"] for x in tr["segments"][:80])[:3500]
    opts = ", ".join(PROFILES)
    r = anthropic.Anthropic().messages.create(
        model=LLM_MODEL, max_tokens=10,
        messages=[{"role": "user", "content": f"Clasifica este vídeo por su transcripción. Responde SOLO una palabra de: {opts}.\n\n{sample}"}])
    kind = re.sub(r"\W", "", r.content[0].text.lower())
    kind = kind if kind in PROFILES else "podcast"
    cache.write_text(kind)
    return kind


def analyze(tr, wd, kind):
    prof = PROFILES[kind]
    cache = wd / f"candidates_{kind}.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    import anthropic
    client = anthropic.Anthropic()
    lines = [f"[{s['start']:.1f}-{s['end']:.1f}] {s['text']}" for s in tr["segments"]]
    chunks, cur, size = [], [], 0
    for ln in lines:
        cur.append(ln); size += len(ln)
        if size > 30000:
            chunks.append(cur); cur = cur[-8:]; size = sum(map(len, cur))
    if cur:
        chunks.append(cur)
    system = SYSTEM.replace("20 a 90 s", f"{prof['dur'][0]} a {prof['dur'][1]} s") + \
        f"\nTipo de contenido: {prof['desc']}. {prof['hint']}"
    found = []
    for i, ch in enumerate(chunks, 1):
        print(f"· Analizando bloque {i}/{len(chunks)} con {LLM_MODEL}...")
        r = client.messages.create(model=LLM_MODEL, max_tokens=4000, system=system,
                                   messages=[{"role": "user", "content": "\n".join(ch)}])
        txt = re.sub(r"^```(?:json)?|```$", "", r.content[0].text.strip(), flags=re.M).strip()
        try:
            found += json.loads(txt)
        except json.JSONDecodeError:
            print(f"  ! Bloque {i}: JSON inválido, se omite")
    for c in found:  # el score lo calculamos nosotros, no el modelo
        c["score"] = sum(max(0, min(20, int(c.get(k, 0)))) for k in ("hook", "emotion", "retention", "share", "curiosity"))
    found.sort(key=lambda c: -c["score"])
    kept = []
    for c in found:  # deduplicar solapes
        if all(max(0, min(c["end"], k["end"]) - max(c["start"], k["start"])) < 0.3 * min(c["end"] - c["start"], k["end"] - k["start"]) for k in kept):
            kept.append(c)
    cache.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
    return kept


def snap(c, segs, dur=(MIN_DUR, MAX_DUR)):
    """Ajusta a límites de frase. Rechaza si la frase queda cortada o la duración es mala."""
    lo, hi = dur
    i = min(range(len(segs)), key=lambda k: abs(segs[k]["start"] - c["start"]))
    j = min(range(len(segs)), key=lambda k: abs(segs[k]["end"] - c["end"]))
    while j < i:
        j += 1
    while not re.search(r"[.?!…\"»)]$", segs[j]["text"]) and j + 1 < len(segs) and segs[j + 1]["end"] - segs[i]["start"] <= hi:
        j += 1
    a, b = segs[i]["start"], segs[j]["end"]
    if not re.search(r"[.?!…\"»)]$", segs[j]["text"]) or not (lo <= b - a <= hi + 5):
        return None
    return a, b


def mean_volume(video, a, b):
    r = sh(["ffmpeg", "-ss", f"{a:.2f}", "-t", f"{b-a:.2f}", "-i", str(video), "-af", "volumedetect", "-vn", "-f", "null", "-"])
    m = re.search(r"mean_volume: (-?[\d.]+) dB", r.stderr)
    return float(m.group(1)) if m else -99.0


# ───────────────────────── Agente 5: jump cuts / silencios / muletillas ─────────────────────────
def norm(t):
    return re.sub(r"[^\w%$€]", "", t.lower())


def keep_intervals(words, a, b, max_gap=0.45):
    ws = [w for w in words if w["start"] >= a - 0.01 and w["end"] <= b + 0.01 and norm(w["w"]) not in FILLERS]
    ivs = []
    for w in ws:
        s, e = max(w["start"] - 0.08, a), min(w["end"] + 0.12, b)
        if ivs and s - ivs[-1][1] <= max_gap:
            ivs[-1][1] = max(ivs[-1][1], e)
        else:
            ivs.append([s, e])
    return ivs


def retime(ivs):
    acc, m = 0.0, []
    for s, e in ivs:
        m.append((s, e, acc)); acc += e - s
    return m, acc


def map_t(m, t):
    for s, e, off in m:
        if s <= t <= e:
            return off + t - s
    return None


# ───────────────────────── Agente 4: reencuadre 9:16 con seguimiento facial ─────────────────────────
def probe(video):
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate", "-of", "json", str(video)])
    s = json.loads(r.stdout)["streams"][0]
    n, d = s["r_frame_rate"].split("/")
    return int(s["width"]), int(s["height"]), float(n) / float(d)


def track_faces(video, a, b, step=0.25):
    cap = cv2.VideoCapture(str(video))
    sw = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
    det = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    pts, t, tried = [], a, 0
    while t < b:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, f = cap.read()
        if not ok:
            break
        tried += 1
        g = cv2.cvtColor(cv2.resize(f, None, fx=0.5, fy=0.5), cv2.COLOR_BGR2GRAY)
        faces = det.detectMultiScale(g, 1.2, 5, minSize=(40, 40))
        if len(faces):
            x, y, w, h = max(faces, key=lambda r: r[2] * r[3])
            pts.append((t, (x + w / 2) * 2 / sw))
        t += step
    cap.release()
    return pts, (len(pts) / tried if tried else 0.0)


def compose_blur_fit(f, sw, sh_, cw0, ch0):
    """Frame completo centrado sobre fondo desenfocado (ideal para pantallas, diapositivas y escenas)."""
    fh = int(sh_ * W / sw)
    if fh >= H:  # fuente ya vertical: recorte normal
        x0, y0 = int((sw - cw0) / 2), int((sh_ - ch0) / 2)
        return cv2.resize(f[y0:y0 + int(ch0), x0:x0 + int(cw0)], (W, H))
    x0, y0 = int((sw - cw0) / 2), int((sh_ - ch0) / 2)
    bg = cv2.resize(f[y0:y0 + int(ch0), x0:x0 + int(cw0)], (108, 192))
    bg = cv2.resize(cv2.GaussianBlur(bg, (9, 9), 0), (W, H))
    bg = (bg * 0.55).astype(np.uint8)
    y = (H - fh) // 2
    bg[y:y + fh] = cv2.resize(f, (W, fh), interpolation=cv2.INTER_AREA)
    return bg


def render_master(video, ivs, pts, emph, master, wav, hw, mode="face", zscale=1.0):
    sw, sh_, fps = probe(video)
    skip = 2 if fps > 35 else 1
    ofps = fps / skip
    ch0 = min(sh_, sw * 16 / 9); cw0 = ch0 * 9 / 16
    # plan de frames de salida: (tiempo origen, tiempo nuevo)
    plan, acc = [], 0.0
    for s, e in ivs:
        n = int(round((e - s) * fps))
        plan.append([(s + i / fps, acc + i / fps) for i in range(0, n, skip)])
        acc += e - s
    total = acc
    flat = [p for blk in plan for p in blk]
    src_t = np.array([p[0] for p in flat])
    if pts:
        xs = np.interp(src_t, [p[0] for p in pts], [p[1] for p in pts])
    else:
        xs = np.full(len(flat), 0.5)
    win = int(ofps * 1.5) | 1
    xs = np.convolve(np.pad(xs, (win // 2, win // 2), mode="edge"), np.ones(win) / win, "valid")[:len(flat)]

    cmd = ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", f"{ofps:.3f}", "-i", "-",
           "-i", str(wav), *hw["v"], "-b:v", "25M", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", str(master)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    cap = cv2.VideoCapture(str(video))
    idx = 0
    for (s, e), blk in zip(ivs, plan):
        cap.set(cv2.CAP_PROP_POS_MSEC, s * 1000)
        for i in range(int(round((e - s) * fps))):
            ok, f = cap.read()
            if not ok:
                break
            if i % skip:
                continue
            if idx >= len(flat):
                break
            if mode == "blur_fit":
                proc.stdin.write(compose_blur_fit(f, sw, sh_, cw0, ch0).tobytes())
                idx += 1
                continue
            nt = flat[idx][1]
            z = 1 + zscale * 0.05 * (nt / max(total, 1))           # zoom-in lento durante el clip
            for te in emph:                                          # punch zoom suave (máx +8% × zscale)
                if 0 <= nt - te < 0.5:
                    z += zscale * 0.08 * (1 - (nt - te) / 0.5)
            cw, ch = cw0 / z, ch0 / z
            cx = float(np.clip(xs[idx] * sw, cw / 2, sw - cw / 2))
            cy = float(np.clip(sh_ * 0.45, ch / 2, sh_ - ch / 2))
            x0, y0 = int(cx - cw / 2), int(cy - ch / 2)
            crop = f[y0:y0 + int(ch), x0:x0 + int(cw)]
            proc.stdin.write(cv2.resize(crop, (W, H), interpolation=cv2.INTER_LINEAR).tobytes())
            idx += 1
    cap.release()
    proc.stdin.close()
    if proc.wait() != 0:
        raise RuntimeError("Falló el encode del master")


# ───────────────────────── Agente 7: audio ─────────────────────────
def build_audio(video, ivs, wav, wd):
    parts, labels = [], ""
    for i, (s, e) in enumerate(ivs):
        d = e - s
        parts.append(f"[0:a:0]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS,"
                     f"afade=t=in:d=0.015,afade=t=out:st={max(d-0.015, 0):.3f}:d=0.015[a{i}]")
        labels += f"[a{i}]"
    parts.append(f"{labels}concat=n={len(ivs)}:v=0:a=1,highpass=f=80,adeclick,afftdn=nf=-28,"
                 f"acompressor=threshold=-21dB:ratio=3:attack=5:release=80,loudnorm=I=-14:TP=-1.5:LRA=11[out]")
    script = wd / "audio_filter.txt"
    script.write_text(";\n".join(parts))
    run(["ffmpeg", "-y", "-i", str(video), "-filter_complex_script", str(script), "-map", "[out]", "-ar", "48000", str(wav)])


# ───────────────────────── Agente 6: subtítulos estilo Hormozi ─────────────────────────
def color_of(w, kw):
    t = norm(w)
    if re.search(r"\d|%|\$|€", t) or t in {"millón", "millones", "mil", "miles"}:
        return GREEN
    if t in DANGER:
        return RED
    if t in ACTION:
        return BLUE
    if t in kw:
        return YELLOW
    return None


def ass_t(t):
    return f"{int(t//3600)}:{int(t%3600//60):02d}:{t%60:05.2f}"


def make_ass(words, kw, path):
    hdr = ("[Script Info]\nScriptType: v4.00+\nPlayResX: %d\nPlayResY: %d\n\n[V4+ Styles]\n"
           "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,"
           "StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding\n"
           "Style: Default,Arial Black,88,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,2,60,60,520,1\n\n"
           "[Events]\nFormat: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text\n") % (W, H)
    groups, g = [], []
    for w in words:
        g.append(w)
        if len(g) == 3 or re.search(r"[.,;:?!]$", w["w"]):
            groups.append(g); g = []
    if g:
        groups.append(g)
    ev = []
    for g in groups:
        for j, w in enumerate(g):
            t0 = w["t0"]
            t1 = g[j + 1]["t0"] if j + 1 < len(g) else w["t1"] + 0.05
            txt = []
            for k, x in enumerate(g):
                c = color_of(x["w"], kw)
                word = x["w"].upper().replace("{", "(").replace("}", ")")
                tag = ("{\\c%s}" % c) if c else "{\\c&H00FFFFFF&}"
                pop = "{\\fscx118\\fscy118}" if k == j else "{\\fscx100\\fscy100}"
                txt.append(tag + pop + word)
            ev.append(f"Dialogue: 0,{ass_t(t0)},{ass_t(max(t1, t0 + 0.05))},Default,,0,0,0,,{' '.join(txt)}")
    path.write_text(hdr + "\n".join(ev), encoding="utf-8")


# ───────────────────────── Agente 8: exportador ─────────────────────────
def export(master, clip_dir, hw, logo, platforms):
    outs = {}
    for plat in platforms:
        mbps = PLATFORMS[plat]
        for variant in ("sin_subs", "con_subs", "branding"):
            if variant == "branding" and not logo:
                continue
            out = clip_dir / f"{plat}_{variant}.mp4"
            cmd = ["ffmpeg", "-y", "-i", str(master.resolve())]
            if variant == "branding":
                cmd += ["-i", str(Path(logo).resolve()), "-filter_complex",
                        "[1:v]scale=220:-1[l];[0:v]ass=clip.ass[v];[v][l]overlay=W-w-40:90[o]", "-map", "[o]", "-map", "0:a"]
            elif variant == "con_subs":
                cmd += ["-vf", "ass=clip.ass"]
            cmd += [*hw["v"], "-b:v", f"{mbps}M", "-maxrate", f"{mbps}M", "-bufsize", f"{2*mbps}M", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out.resolve())]
            run(cmd, cwd=clip_dir)
            outs[f"{plat}_{variant}"] = out.name
    return outs


# ───────────────────────── Orquestación ─────────────────────────
def file_id(p):
    h = hashlib.sha1()
    with open(p, "rb") as f:
        h.update(f.read(50_000_000))
    h.update(str(os.path.getsize(p)).encode())
    return h.hexdigest()[:10]


def process(video, args, hw, dev):
    video = Path(video)
    wd = Path(args.out) / f"{video.stem}_{file_id(video)}"
    wd.mkdir(parents=True, exist_ok=True)
    tr = transcribe(video, wd, dev)
    segs = tr["segments"]
    words = [w for s in segs for w in s["words"]]
    kind = classify(tr, wd, args.type)
    prof = PROFILES[kind]
    print(f"· Tipo de contenido: {kind} ({prof['desc']})")
    cands = [c for c in analyze(tr, wd, kind) if c["score"] >= args.min_score]
    print(f"· {len(cands)} candidatos con score ≥ {args.min_score}")
    report = []
    for c in cands:
        if len(report) >= args.max_clips:
            break
        sn = snap(c, segs, prof["dur"])
        if not sn:
            print(f"  - descartado ({c['score']}): frase cortada o duración inválida"); continue
        a, b = sn
        if mean_volume(video, a, b) < -38:
            print(f"  - descartado ({c['score']}): audio deficiente"); continue
        ivs = keep_intervals(words, a, b, prof["gap"])
        m, total = retime(ivs)
        if total < prof["dur"][0] * 0.6:
            continue
        n = len(report) + 1
        cd = wd / "clips" / f"clip{n:02d}"
        cd.mkdir(parents=True, exist_ok=True)
        print(f"· Clip {n}: {a:.1f}-{b:.1f}s → {total:.0f}s tras cortes (score {c['score']})")
        kw = {norm(t) for k in c.get("keywords", []) for t in k.split()}
        nw = []
        for w in words:
            if a - 0.01 <= w["start"] and w["end"] <= b + 0.01 and norm(w["w"]) not in FILLERS:
                t0, t1 = map_t(m, w["start"]), map_t(m, w["end"])
                if t0 is not None and t1 is not None:
                    nw.append({"w": w["w"], "t0": t0, "t1": t1})
        emph, last = [], -99
        for w in nw:
            if color_of(w["w"], kw) in (YELLOW, GREEN) and w["t0"] - last >= 4 and len(emph) < 6:
                emph.append(w["t0"]); last = w["t0"]
        wav, master = cd / "audio.wav", cd / "master.mp4"
        build_audio(video, ivs, wav, cd)
        mode, pts, ratio = prof["framing"], [], 0.0
        if mode in ("face", "auto"):
            pts, ratio = track_faces(video, a, b)
            mode = ("face" if ratio >= 0.4 else "blur_fit") if mode == "auto" else ("face" if ratio >= 0.2 else "blur_fit")
        print(f"  encuadre: {mode} (caras detectadas {ratio:.0%})")
        render_master(video, ivs, pts, emph, master, wav, hw, mode, prof["zoom"])
        make_ass(nw, kw, cd / "clip.ass")
        files = export(master, cd, hw, args.logo, args.platforms)
        tt = map_t(m, c.get("thumbnail_time", a)) or 1.0
        run(["ffmpeg", "-y", "-ss", f"{tt:.2f}", "-i", str(master), "-frames:v", "1", str(cd / "thumbnail.jpg")])
        if not args.keep_master:  # ahorra disco: el master y el wav pesan mucho
            master.unlink(missing_ok=True); wav.unlink(missing_ok=True)
        report.append({"clip": n, "content_type": kind, "framing": mode, "viral_score": c["score"],
                       "subscores": {k: c[k] for k in ("hook", "emotion", "retention", "share", "curiosity")},
                       "duration_s": round(total, 1), "source_range": [round(a, 1), round(b, 1)],
                       "titles": c["titles"], "hashtags": c["hashtags"], "reason": c["reason"],
                       "files": files, "subtitles": "clip.ass", "thumbnail": "thumbnail.jpg", "dir": str(cd)})
    (wd / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    md = [f"# Clips de {video.name}\n"]
    for r in report:
        md += [f"## Clip {r['clip']} · score {r['viral_score']} · {r['duration_s']}s",
               f"- Título: {r['titles'].get('curiosidad', '')}", f"- Otros títulos: {', '.join(r['titles'].values())}",
               f"- Hashtags: {' '.join(r['hashtags'])}", f"- Por qué: {r['reason']}",
               f"- Archivos: {', '.join(r['files'].values())}\n"]
    (wd / "report.md").write_text("\n".join(md), encoding="utf-8")
    print(f"✔ {len(report)} clips en {wd}")


def main():
    ap = argparse.ArgumentParser(
        description="Legacy CLI. Sends transcript text to Anthropic; the Studio app does not use this command."
    )
    ap.add_argument("videos", nargs="+")
    ap.add_argument("--allow-anthropic", action="store_true",
                    help="confirm that transcript text may be sent to Anthropic for analysis")
    ap.add_argument("--out", default="salida")
    ap.add_argument("--max-clips", type=int, default=8)
    ap.add_argument("--min-score", type=int, default=75)
    ap.add_argument("--logo")
    ap.add_argument("--platforms", nargs="+", default=list(PLATFORMS), choices=list(PLATFORMS))
    ap.add_argument("--keep-master", action="store_true", help="conserva el master 25 Mbps y el audio limpio")
    ap.add_argument("--type", default="auto", choices=["auto", *PROFILES],
                    help="tipo de contenido; auto lo detecta por la transcripción")
    args = ap.parse_args()
    if not args.allow_anthropic:
        ap.error("Este CLI envía texto de la transcripción a Anthropic. Usa el Studio local o confirma con --allow-anthropic.")
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg no está en el PATH")
    hw, dev = detect_hw()
    print(f"Hardware → encoder: {hw['name']} | Whisper: {dev}")
    for v in args.videos:  # cola simple; transcripciones y análisis se reutilizan por caché
        process(v, args, hw, dev)


if __name__ == "__main__":
    main()
