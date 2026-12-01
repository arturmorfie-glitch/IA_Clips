def ts(t):
    h, m, s = int(t // 3600), int(t % 3600 // 60), t % 60
    return f"{h}:{m:02d}:{s:05.2f}"

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,Arial,86,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,2,60,60,520,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""

def make_ass(words, t0, t1, path, group=3):
    ws = [w for w in words if w["s"] >= t0 - .05 and w["e"] <= t1 + .05]
    lines = [HEADER]
    for g in range(0, len(ws), group):
        grp = ws[g:g + group]
        for i, w in enumerate(grp):
            st = w["s"] - t0
            en = (grp[i + 1]["s"] if i + 1 < len(grp) else w["e"]) - t0
            txt = " ".join((r"{\c&H00E5FF&\fscx115\fscy115}" + x["w"].upper() + r"{\r}") if j == i else x["w"].upper()
                           for j, x in enumerate(grp))
            lines.append(f"Dialogue: 0,{ts(max(st,0))},{ts(max(en,st+.05))},Main,,0,0,0,,{txt}")
    open(path, "w", encoding="utf-8-sig").write("\n".join(lines))