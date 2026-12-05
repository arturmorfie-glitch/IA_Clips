import os
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np
from scipy.ndimage import uniform_filter1d
from ultralytics import YOLO
from active_speaker import ActiveSpeaker
from config import EXPORT_DIMENSIONS, QUALITY_PROFILES
from hardware import (gpu_is_safe, gpu_status, nvenc_gpu_is_safe,
                      nvenc_gpu_resources_are_safe, telemetry_is_safe)

YOLO_IMAGE_SIZE = 640
YOLO_FRAME_STRIDE = 3
MAX_RENDER_FPS = 30
FRAMING_SCALE = 1.25
CAMERA_SMOOTHING_SECONDS = 0.9
CAMERA_DEAD_ZONE = 0.06
CAMERA_ALPHA = 0.06
MAX_CAMERA_PAN_CROPS_PER_SECOND = 0.22
FULL_FRAME_FALLBACK_RATIO = 0.25
SMALL_SUBJECT_WIDTH_RATIO = 0.22

def run(cmd, cwd=None):
    result = subprocess.run(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", timeout=900)
    if result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, cmd, stderr=result.stderr)

def smooth_camera(raw, cw, fps=30):
    if not raw.size:
        return raw.astype(float)
    window = max(3, int(round(fps * CAMERA_SMOOTHING_SECONDS)) | 1)
    raw = uniform_filter1d(raw.astype(float), window, mode="nearest")
    cam = np.empty_like(raw)
    c = raw[0]
    dead_zone = CAMERA_DEAD_ZONE * cw
    max_step = MAX_CAMERA_PAN_CROPS_PER_SECOND * cw / fps
    for i, x in enumerate(raw):
        d = x - c
        if abs(d) > dead_zone:
            step = (d - np.sign(d) * dead_zone) * CAMERA_ALPHA
            c += float(np.clip(step, -max_step, max_step))
        cam[i] = c
    return cam


def should_fit_full_frame(person_counts, person_width_ratios=()):
    if not person_counts:
        return True
    wide_or_uncertain_frames = sum(
        count != 1 or (
            index < len(person_width_ratios)
            and person_width_ratios[index] < SMALL_SUBJECT_WIDTH_RATIO
        )
        for index, count in enumerate(person_counts)
    )
    return wide_or_uncertain_frames / len(person_counts) >= FULL_FRAME_FALLBACK_RATIO


_models = {}

def track_x(clip, step=2, speaker=False):
    cap = cv2.VideoCapture(str(clip))
    W, H = cap.get(3), cap.get(4)
    n, fps = int(cap.get(7)), cap.get(cv2.CAP_PROP_FPS)
    cap.release()
    if W <= 0 or H <= 0 or n <= 0:
        raise RuntimeError(f"No se pudo leer el video para analizar el encuadre: {clip}")
    fps = fps if np.isfinite(fps) and fps > 0 else 30
    cw = min(int(W), int(H * 9 / 16 * FRAMING_SCALE)) // 2 * 2
    if cw < 2:
        raise RuntimeError(f"No se pudo determinar el ancho de encuadre del video: {clip}")
    pts, last = [], W / 2
    person_counts = []
    person_width_ratios = []
    shots = [0]
    speaker_choices = 0
    speaker_tracker = None
    if speaker:
        speech_audio = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", str(clip), "-vn", "-ac", "1", "-ar", "16000",
             "-f", "f32le", "-"], capture_output=True, timeout=60, check=False,
        ).stdout
        if speech_audio:
            speaker_tracker = ActiveSpeaker(np.frombuffer(speech_audio, dtype=np.float32), 16000, step / fps)
    previous_histogram = None
    identity = None

    def record_detection(result):
        nonlocal last, previous_histogram, identity, speaker_choices
        sample = cv2.resize(result.orig_img, (32, 18), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(sample, cv2.COLOR_BGR2HSV)
        histogram = cv2.calcHist([hsv], [0, 2], None, [16, 8], [0, 180, 0, 256])
        cv2.normalize(histogram, histogram, norm_type=cv2.NORM_L1)
        if previous_histogram is not None and cv2.compareHist(
            previous_histogram, histogram, cv2.HISTCMP_BHATTACHARYYA
        ) > 0.65:
            shots.append(len(pts))
            identity = None
            last = W / 2
            if speaker_tracker is not None:
                speaker_tracker.reset()
        previous_histogram = histogram
        boxes = result.boxes
        if boxes is not None and len(boxes):
            detected = boxes.xyxy.cpu().numpy()
            person_counts.append(len(detected))
            person_width_ratios.append(float(np.max(detected[:, 2] - detected[:, 0]) / W))
            largest = ((detected[:, 2] - detected[:, 0]) * (detected[:, 3] - detected[:, 1])).argmax()
            ids = boxes.id.cpu().numpy() if boxes.id is not None else None
            if ids is not None:
                matches = np.flatnonzero(ids == identity)
                largest = int(matches[0]) if matches.size else largest
                identity = ids[largest]
            if speaker_tracker is not None:
                picked = speaker_tracker.pick(result.orig_img, detected, ids, len(pts))
                if picked is not None:
                    speaker_choices += 1
                    largest = picked
                    identity = ids[picked]
            last = float((detected[largest, 0] + detected[largest, 2]) / 2)
        else:
            person_counts.append(0)
            person_width_ratios.append(0.0)
        pts.append(last)

    device = 0 if gpu_is_safe() else "cpu"
    models_dir = Path(os.environ.get("VF_YOLO_MODELS", Path(__file__).parent)).resolve()
    model_path = str(models_dir / ("yolo11n.pt" if device == "cpu" else "yolo11s.pt"))
    if model_path not in _models:
        _models[model_path] = YOLO(model_path)
    model = _models[model_path]
    last_safety_check = time.monotonic()
    if device == "cpu":
        print("GPU cerca de su limite termico/VRAM o telemetria no disponible; seguimiento YOLO en CPU.")
    try:
        detections = model.track(source=str(clip), stream=True, classes=[0], persist=True, tracker="bytetrack.yaml",
                                 vid_stride=step, imgsz=YOLO_IMAGE_SIZE, verbose=False, device=device)
        for r in detections:
            if device == 0 and time.monotonic() - last_safety_check >= 3:
                if not telemetry_is_safe(gpu_status(), check_utilization=False):
                    raise RuntimeError("YOLO detuvo CUDA por el limite de seguridad de la GPU.")
                last_safety_check = time.monotonic()
            record_detection(r)
    except Exception as exc:
        if device == "cpu":
            raise RuntimeError(f"El seguimiento de personas fallo incluso en CPU: {exc}") from exc
        print(f"Seguimiento CUDA detenido por error o limite de seguridad; reintentando en CPU: {exc}")
        pts.clear()
        person_counts.clear()
        person_width_ratios.clear()
        last = W / 2
        shots[:] = [0]
        previous_histogram = identity = None
        speaker_choices = 0
        if speaker_tracker is not None:
            speaker_tracker.reset()
        cpu_model_path = str(models_dir / "yolo11n.pt")
        if cpu_model_path not in _models:
            _models[cpu_model_path] = YOLO(cpu_model_path)
        cpu_model = _models[cpu_model_path]
        detections = cpu_model.track(source=str(clip), stream=True, classes=[0], persist=True, tracker="bytetrack.yaml",
                                     vid_stride=step, imgsz=YOLO_IMAGE_SIZE, verbose=False, device="cpu")
        for r in detections:
            record_detection(r)
    if not pts:
        return np.full(n, W / 2, dtype=float), True
    raw = np.interp(np.arange(n), np.arange(len(pts)) * step, pts)
    raw = np.clip(raw, cw / 2, W - cw / 2)
    fit_full_frame = should_fit_full_frame(person_counts, person_width_ratios)
    if speaker and speaker_choices / len(pts) >= 0.45:
        fit_full_frame = False
    if fit_full_frame:
        print("Encuadre amplio: se conserva el fotograma completo cuando no hay un sujeto unico claro.")
    boundaries = [index * step for index in shots if index * step < n] + [n]
    camera = np.concatenate([smooth_camera(raw[start:end], cw, fps)
                             for start, end in zip(boundaries, boundaries[1:])])
    return camera, fit_full_frame


AF = "highpass=f=80,afftdn=nr=12:nf=-35,acompressor=threshold=-20dB:ratio=3:attack=5:release=80,loudnorm=I=-14:TP=-1.5:LRA=11"
def composition(ass_name, orientation, fill, dimensions=None):
    width, height = dimensions or EXPORT_DIMENSIONS[orientation]
    if fill:
        return (f"[framed]scale={width}:{height}:force_original_aspect_ratio=increase:"
                f"force_divisible_by=2,crop={width}:{height},setsar=1,subtitles={ass_name}[v]")
    fit = (f"scale={width}:{height}:force_original_aspect_ratio=decrease:"
           "force_divisible_by=2:flags=lanczos,setsar=1")
    if orientation == "horizontal":
        return f"[framed]{fit},pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,subtitles={ass_name}[v]"
    return (
        "[framed]split=2[bgsrc][fgsrc];"
        f"[bgsrc]scale={width//10}:{height//10}:force_original_aspect_ratio=increase:"
        f"force_divisible_by=2,crop={width//10}:{height//10},setsar=1,boxblur=4:1,"
        f"scale={width}:{height}:flags=bilinear,setsar=1,eq=brightness=-0.18[bg];"
        f"[fgsrc]{fit}[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,setsar=1,subtitles={ass_name}[v]"
    )


def write_camera_commands(path, positions, proxy_width):
    previous = None
    with path.open("w", encoding="ascii") as commands:
        for index, center in enumerate(positions):
            left = round(float(center) / proxy_width, 5)
            if left != previous:
                # FFmpeg uses the display-normalized frame dimensions at render time.
                when = max(0, index / MAX_RENDER_FPS - 0.002)
                commands.write(f"{when:.6f} crop@camera x iw*{left}-ow/2;\n")
                previous = left


def source_dimensions(source):
    probe = cv2.VideoCapture(str(source))
    try:
        width, height = int(probe.get(3)), int(probe.get(4))
    finally:
        probe.release()
    if min(width, height) < 2:
        raise RuntimeError("No se pudo leer el vídeo para renderizarlo.")
    return width, height


def run_encoder(command, cwd, use_gpu):
    with (Path(cwd) / "ffmpeg_render.log").open("wb") as log:
        with subprocess.Popen(command, cwd=cwd, stdout=subprocess.DEVNULL, stderr=log) as process:
            deadline = time.monotonic() + 900
            while True:
                try:
                    return process.wait(timeout=3) == 0
                except subprocess.TimeoutExpired:
                    exhausted = time.monotonic() >= deadline
                    unsafe = use_gpu and not nvenc_gpu_resources_are_safe(gpu_status())
                    if exhausted or unsafe:
                        process.kill()
                        process.wait()
                        return False


def render_vertical(source, start, end, ass_name, out, cwd, quality="ultra", framing="auto",
                    orientation="vertical", output_dimensions=None):
    profile = QUALITY_PROFILES[quality]
    source = Path(source).resolve()
    cwd = Path(cwd).resolve()
    fps_filter = f"fps={MAX_RENDER_FPS},scale=w='max(2,trunc(iw*sar/2)*2)':h='max(2,trunc(ih/2)*2)',setsar=1"
    input_args = ["-ss", f"{start:.6f}", "-t", f"{end - start:.6f}", "-i", str(source)]
    graph_input = f"[0:v]{fps_filter}"
    if orientation == "vertical" and framing in {"auto", "speaker"}:
        proxy = cwd / "tracking.mp4"
        try:
            audio_args = ["-map", "0:a:0?", "-c:a", "aac", "-ar", "16000", "-ac", "1"] if framing == "speaker" else ["-an"]
            run(["ffmpeg", "-nostdin", "-y", *input_args, "-map", "0:v:0",
                 "-vf", f"{fps_filter},scale=-2:360,setsar=1", *audio_args, "-c:v", "libx264",
                 "-preset", "ultrafast", "-crf", "25", str(proxy)], cwd=cwd)
            proxy_width, proxy_height = source_dimensions(proxy)
            if proxy_width / proxy_height > 9 / 16 * FRAMING_SCALE:
                positions, fit_full_frame = track_x(proxy, step=YOLO_FRAME_STRIDE, speaker=framing == "speaker")
                if not fit_full_frame:
                    command_path = cwd / "camera.txt"
                    write_camera_commands(command_path, positions, proxy_width)
                    crop = f"trunc(min(iw,ih*9/16*{FRAMING_SCALE})/2)*2"
                    graph_input += f",sendcmd=f={command_path.name},crop@camera=w='{crop}':h=ih"
        finally:
            proxy.unlink(missing_ok=True)
    graph_input += "[framed];"
    graph = graph_input + composition(ass_name, orientation, framing == "fill", output_dimensions)
    encoders = []
    if nvenc_gpu_is_safe():
        encoders.append(["-c:v", "h264_nvenc", "-preset", profile["nvenc_preset"], "-rc", "vbr",
                         "-cq", profile["cq"], "-b:v", "20M", "-maxrate", "24M", "-bufsize", "48M"])
    encoders.append(["-c:v", "libx264", "-preset", profile["cpu_preset"], "-crf", profile["crf"]])
    for encoder in encoders:
        command = ["ffmpeg", "-nostdin", "-y", *input_args, "-filter_complex", graph,
                   "-map", "[v]", "-map", "0:a:0?", "-af", AF, *encoder, "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-ar", "48000", "-b:a", "256k",
                   "-shortest", "-movflags", "+faststart", str(Path(out).resolve())]
        if run_encoder(command, cwd, use_gpu=encoder[1] == "h264_nvenc"):
            return
    detail = (cwd / "ffmpeg_render.log").read_text(encoding="utf-8", errors="replace")[-1500:]
    raise RuntimeError(f"Falló FFmpeg: {detail}")
