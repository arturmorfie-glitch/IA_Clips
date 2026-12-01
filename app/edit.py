import os, subprocess, time, cv2, numpy as np
from scipy.ndimage import uniform_filter1d
from ultralytics import YOLO
from hardware import gpu_is_safe

YOLO_IMAGE_SIZE = 640
YOLO_FRAME_STRIDE = 3
MAX_RENDER_FPS = 30
FRAMING_SCALE = 1.25
CAMERA_SMOOTHING_SECONDS = 0.9
CAMERA_DEAD_ZONE = 0.06
CAMERA_ALPHA = 0.06
MAX_CAMERA_PAN_CROPS_PER_SECOND = 0.22
OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920

def run(cmd, cwd=None):
    result = subprocess.run(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        raise subprocess.CalledProcessError(result.returncode, cmd, stderr=result.stderr)

def cut(src, s, e, dst):
    run(["ffmpeg","-y","-ss",f"{s:.2f}","-i",str(src),"-t",f"{e-s:.2f}",
         "-c:v","libx264","-preset","ultrafast","-crf","12",
         "-c:a","aac","-b:a","256k",str(dst)])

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

_models = {}

def track_x(clip, step=2):
    cap = cv2.VideoCapture(str(clip))
    W, H = cap.get(3), cap.get(4)
    n, fps = int(cap.get(7)), cap.get(cv2.CAP_PROP_FPS)
    cap.release()
    fps = fps if np.isfinite(fps) and fps > 0 else 30
    cw = min(int(W), int(H * 9 / 16 * FRAMING_SCALE)) // 2 * 2
    if cw < 2:
        raise RuntimeError(f"No se pudo determinar el ancho de encuadre del video: {clip}")
    pts, last = [], W / 2
    device = 0 if gpu_is_safe() else "cpu"
    model_path = os.path.join(os.path.dirname(__file__), "yolo11n.pt" if device == "cpu" else "yolo11s.pt")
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
                if not gpu_is_safe():
                    raise RuntimeError("YOLO detuvo CUDA por el limite de seguridad de la GPU.")
                last_safety_check = time.monotonic()
            if r.boxes is not None and len(r.boxes):
                b = r.boxes.xyxy.cpu().numpy(); k = ((b[:,2]-b[:,0]) * (b[:,3]-b[:,1])).argmax()
                last = float((b[k,0] + b[k,2]) / 2)
            pts.append(last)
    except Exception as exc:
        if device == "cpu":
            raise RuntimeError(f"El seguimiento de personas fallo incluso en CPU: {exc}") from exc
        print(f"Seguimiento CUDA detenido por error o limite de seguridad; reintentando en CPU: {exc}")
        pts.clear()
        cpu_model_path = os.path.join(os.path.dirname(__file__), "yolo11n.pt")
        if cpu_model_path not in _models:
            _models[cpu_model_path] = YOLO(cpu_model_path)
        cpu_model = _models[cpu_model_path]
        detections = cpu_model.track(source=str(clip), stream=True, classes=[0], persist=True, tracker="bytetrack.yaml",
                                     vid_stride=step, imgsz=YOLO_IMAGE_SIZE, verbose=False, device="cpu")
        for r in detections:
            if r.boxes is not None and len(r.boxes):
                b = r.boxes.xyxy.cpu().numpy(); k = ((b[:,2]-b[:,0]) * (b[:,3]-b[:,1])).argmax()
                last = float((b[k,0] + b[k,2]) / 2)
            pts.append(last)
    raw = np.interp(np.arange(n), np.arange(len(pts)) * step, pts)
    raw = np.clip(raw, cw / 2, W - cw / 2)
    return smooth_camera(raw, cw, fps)


AF = "highpass=f=80,afftdn=nr=12:nf=-35,acompressor=threshold=-20dB:ratio=3:attack=5:release=80,loudnorm=I=-14:TP=-1.5:LRA=11"
VF = (
    f"[0:v]split=2[bgsrc][fgsrc];"
    f"[bgsrc]scale=108:192:flags=area,boxblur=4:1,"
    f"scale={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:flags=bilinear,eq=brightness=-0.18[bg];"
    f"[fgsrc]scale={OUTPUT_WIDTH}:{OUTPUT_HEIGHT}:force_original_aspect_ratio=decrease:flags=lanczos[fg];"
    f"[bg][fg]overlay=(W-w)/2:(H-h)/2:shortest=1,"
    f"unsharp=5:5:0.55:5:5:0.35,subtitles={{ass}}[v]"
)

def render_vertical(clip, ass_name, out, cwd):
    xs = track_x(clip, step=YOLO_FRAME_STRIDE)
    probe = cv2.VideoCapture(str(clip))
    Wd, H, fps = int(probe.get(3)), int(probe.get(4)), probe.get(5)
    probe.release()
    if Wd <= 0 or H <= 0 or fps <= 0:
        raise RuntimeError(f"No se pudo leer el video para renderizar: {clip}")
    frame_step = max(1, int(np.ceil(fps / MAX_RENDER_FPS)))
    output_fps = fps / frame_step
    cw = min(Wd, int(H * 9 / 16 * FRAMING_SCALE)) // 2 * 2
    if cw < 2:
        raise RuntimeError("El video tiene dimensiones incompatibles con el recorte vertical.")
    logp = os.path.join(cwd, "ffmpeg_render.log")
    encoders = []
    if gpu_is_safe():
        encoders.append(["-c:v","h264_nvenc","-preset","p4","-rc","vbr","-cq","19","-b:v","16M",
                         "-maxrate","18M","-bufsize","36M"])
    else:
        print("NVENC omitido por seguridad; renderizando en CPU.")
    encoders.append(["-c:v","libx264","-preset","superfast","-crf","17"])

    last_error = None
    for encoder in encoders:
        cap = cv2.VideoCapture(str(clip))
        with open(logp, "wb") as log:
            ff = subprocess.Popen(["ffmpeg","-y","-f","rawvideo","-pix_fmt","bgr24","-s",f"{cw}x{H}","-r",str(output_fps),
                "-i","-","-i",str(clip),"-filter_complex",VF.format(ass=ass_name),"-map","[v]","-map","1:a?","-af",AF,
                *encoder,"-pix_fmt","yuv420p","-c:a","aac","-ar","48000","-b:a","256k",
                "-shortest","-movflags","+faststart",str(out)],
                stdin=subprocess.PIPE, stderr=log, cwd=cwd)
            try:
                i = 0
                gpu_limit_hit = False
                last_safety_check = time.monotonic()
                while True:
                    ok, frame = cap.read()
                    if not ok:
                        break
                    if i % frame_step == 0:
                        if encoder[1] == "h264_nvenc" and time.monotonic() - last_safety_check >= 3:
                            if not gpu_is_safe():
                                gpu_limit_hit = True
                                ff.kill()
                                break
                            last_safety_check = time.monotonic()
                        x0 = int(np.clip(xs[min(i, len(xs)-1)] - cw / 2, 0, Wd - cw))
                        ff.stdin.write(frame[:, x0:x0 + cw].tobytes())
                    i += 1
                ff.stdin.close()
                returncode = ff.wait()
            except OSError as exc:
                last_error = exc
                if ff.poll() is None:
                    ff.kill()
                ff.wait()
                returncode = ff.returncode
            finally:
                cap.release()
        if returncode == 0:
            return
        with open(logp, "r", errors="ignore") as log:
            last_error = RuntimeError(log.read()[-1500:])
        if encoder[1] == "h264_nvenc":
            print("GPU alcanzo el limite de seguridad o fallo NVENC; reintentando el render con x264 en CPU."
                  if gpu_limit_hit else "Fallo NVENC; se reintentara el render con x264 en CPU.")
            try:
                os.remove(out)
            except FileNotFoundError:
                pass
            continue
        raise RuntimeError("FFmpeg fallo:\n" + str(last_error)) from last_error
    raise RuntimeError("No fue posible renderizar el clip.") from last_error