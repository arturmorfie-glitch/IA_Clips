import ctypes
import json
import msvcrt
import os
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
APP_DIR = ROOT / "app"
PYTHON = Path(os.environ.get("VF_PYTHON", ROOT / "venv" / "Scripts" / "python.exe")).resolve()
DATA_ROOT = Path(os.environ.get("VF_ROOT", ROOT)).resolve()
URL = "http://127.0.0.1:8000"
STARTUP_TIMEOUT_SECONDS = 60


def show_error(message):
    if "--console" in sys.argv:
        print(message, file=sys.stderr)
    else:
        ctypes.windll.user32.MessageBoxW(None, message, "ViralClip Studio", 0x10)


def open_ready_studio():
    if "--console" in sys.argv:
        print(f"ViralClip listo en {URL} | datos: {DATA_ROOT}")
    webbrowser.open(URL)


def get_running_status():
    try:
        with urlopen(f"{URL}/api/health", timeout=2) as response:
            status = json.load(response)
    except (OSError, URLError, TimeoutError, json.JSONDecodeError):
        return None

    workspace = status.get("workspace")
    if not workspace:
        return None
    try:
        if status.get("service") == "viralclip" and Path(workspace).resolve() == DATA_ROOT:
            return status
    except OSError:
        return None
    return None


def port_is_open():
    with socket.socket() as connection:
        connection.settimeout(1)
        return connection.connect_ex(("127.0.0.1", 8000)) == 0


def acquire_startup_lock():
    lock_path = DATA_ROOT / "Logs" / "launcher.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_file = lock_path.open("a+b")
    lock_file.seek(0, os.SEEK_END)
    if lock_file.tell() == 0:
        lock_file.write(b"\0")
        lock_file.flush()

    for _ in range(30):
        try:
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
            return lock_file
        except OSError:
            time.sleep(1)

    lock_file.close()
    raise TimeoutError("ViralClip ya se está iniciando. Espera unos segundos e inténtalo otra vez.")


def read_log_tail(log_path):
    try:
        return log_path.read_text(encoding="utf-8", errors="replace")[-3500:]
    except OSError:
        return ""


def stop_process(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def open_app():
    if not PYTHON.is_file() or not (APP_DIR / "api.py").is_file():
        show_error(
            "No encuentro la aplicación o su entorno virtual.\n\n"
            f"Comprueba que exista:\n{PYTHON}\n\n"
            "Si moviste la carpeta del proyecto, vuelve a crear el acceso directo."
        )
        return 1

    try:
        lock_file = acquire_startup_lock()
    except (OSError, TimeoutError) as exc:
        show_error(str(exc))
        return 1

    try:
        if get_running_status():
            open_ready_studio()
            return 0

        if port_is_open():
            show_error(
                "El puerto 8000 está ocupado por otro servicio.\n\n"
                "No se detuvo ningún proceso. Cierra el servicio que lo usa "
                "y vuelve a abrir ViralClip."
            )
            return 1

        log_path = DATA_ROOT / "Logs" / "viralclip-launcher.log"
        environment = os.environ.copy()
        environment.setdefault("VF_CPU_ONLY", "1")
        environment.setdefault("VF_WHISPER_GPU", "1")
        environment.setdefault("VF_OLLAMA_GPU", "1")
        environment.setdefault("VF_NVENC_GPU", "1")
        environment["PYTHONUNBUFFERED"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"

        try:
            log_file = log_path.open("ab")
            process = subprocess.Popen(
                [
                    str(PYTHON),
                    "-m",
                    "uvicorn",
                    "api:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "8000",
                ],
                cwd=str(APP_DIR),
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            show_error(f"No se pudo iniciar ViralClip.\n\n{exc}")
            return 1
        finally:
            if "log_file" in locals():
                log_file.close()

        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            if process.poll() is not None:
                details = read_log_tail(log_path)
                show_error(
                    "ViralClip no pudo iniciar. No se dejó un servidor en segundo plano.\n\n"
                    f"Registro: {log_path}\n\n{details}"
                )
                return 1

            if get_running_status():
                open_ready_studio()
                return 0

            time.sleep(0.5)

        stop_process(process)
        details = read_log_tail(log_path)
        show_error(
            f"ViralClip no respondió en {STARTUP_TIMEOUT_SECONDS} segundos. "
            "Se detuvo el proceso iniciado por este acceso directo.\n\n"
            f"Registro: {log_path}\n\n{details}"
        )
        return 1
    finally:
        lock_file.seek(0)
        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        lock_file.close()


if __name__ == "__main__":
    sys.exit(open_app())
