import json, re, requests, subprocess
from config import *
from hardware import ollama_gpu_options

def clean(meta):
    for k in ("title", "description", "thumb_text"):
        if isinstance(meta.get(k), str):
            s = re.sub(r"/no_think|/think", "", meta[k])
            s = re.sub(r"\s#\w+", "", s)          # quita hashtags metidos en el texto
            s = re.sub(r"\s*#\s*$", "", s)         # quita '#' suelto al final
            meta[k] = s.strip()
    tags = meta.get("hashtags", [])
    if isinstance(tags, str): tags = tags.split()
    out = []
    for t in tags:
        t = re.sub(r"\W+", "", str(t).lstrip("#"))
        if 2 <= len(t) <= 20 and ("#" + t) not in out:
            out.append("#" + t)
    meta["hashtags"] = out[:6]
    return meta

def metadata(transcript_text, base, seed=""):
    p = f"""Escribe JSON para un clip vertical (TikTok/Reels/Shorts) usando SOLO lo que se dice en el texto.
Idea central del clip (úsala como base del título): {seed}
Reglas:
- title: máx 70 caracteres, describe la idea central con claridad. Sin groserías.
- description: 2 frases propias (no copies frases literales) y una pregunta final que invite a comentar. Sin hashtags.
- hashtags: 6 hashtags sobre el tema general, cada uno con #. No uses nombres propios de personas.
- thumb_text: máx 4 palabras.
Si el texto es coloquial o confuso, sé sobrio y descriptivo; no inventes datos, nombres ni hechos.
Devuelve únicamente JSON con las claves title, description, hashtags, thumb_text.
Idioma: el mismo del texto.

Texto:
{transcript_text[:3000]}"""
    r = requests.post(OLLAMA_URL, json={"model": META_MODEL, "stream": False, "format": "json",
        "keep_alive": "5m", "options": {"temperature": 0.2, **ollama_gpu_options()},
        "messages": [{"role": "user", "content": p}]}, timeout=300)
    generated = json.loads(r.json()["message"]["content"])
    metadata_fields = ("title", "description", "hashtags", "thumb_text")
    return clean({**base, **{key: generated[key] for key in metadata_fields if key in generated}})

def thumbnail(video, t, out):
    subprocess.run(["ffmpeg", "-y", "-ss", str(t), "-i", str(video), "-frames:v", "1", "-q:v", "2", str(out)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)