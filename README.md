# ViralClip Studio

ViralClip convierte vídeos largos en clips verticales listos para TikTok, Reels y Shorts.

## Iniciar la interfaz en Windows

En PowerShell o CMD, desde la carpeta del proyecto:

```powershell
.\run_ui.bat
```

Para abrir ViralClip con doble clic y sin dejar una ventana de terminal, ejecuta una vez `create_desktop_shortcut.ps1`. Se creará **ViralClip Studio** en el Escritorio. El acceso directo inicia el servidor en CPU-only, espera a que responda y abre el navegador; si ya está activo, abre la instancia existente. Los mensajes de inicio quedan en `Logs/viralclip-launcher.log`.

El modo predeterminado es CPU-only por los bloqueos de GPU registrados en este equipo. Para ejecutarlo explícitamente:

```powershell
.\run_ui.bat --cpu-only
```

En Git Bash, usa el lanzador Bash (no el `.bat`):

```bash
./run_ui.sh
```

Para usar CPU-only en Git Bash:

```bash
./run_ui.sh --cpu-only
```

El modo GPU automático es opcional; úsalo solo después de comprobar la estabilidad del controlador:

```powershell
.\run_ui.bat --auto-gpu
```

```bash
./run_ui.sh --auto-gpu
```

El modelo de transcripción predeterminado es `large-v3-turbo`, una opción más rápida para este equipo. La primera ejecución puede descargar el modelo. Para priorizar la máxima precisión de transcripción, conserva el modelo anterior:

```bash
VF_WHISPER_MODEL=large-v3 ./run_ui.sh --cpu-only
```

Las transcripciones de hasta 24.000 caracteres generan su resumen global en una petición y luego seleccionan clips por ventanas para conservar contexto y calidad; los vídeos más largos resumen primero por fragmentos. El selector usa la cantidad elegida como objetivo y, si hacen falta más opciones, permite candidatos de reserva con puntuación menor, sin relajar los requisitos de duración ni de contexto autónomo. Si no hay suficiente voz reconocible para alcanzar el objetivo, el historial lo indica en vez de fabricar clips.

La frase de contexto del clip se conserva en sus metadatos y se muestra en la Biblioteca, pero ya no se añade como texto incrustado al vídeo. Esta mejora aplica a clips nuevos; los MP4 existentes no se modifican.

El render por CPU usa un preset H.264 más rápido con el mismo CRF de calidad, a cambio de archivos potencialmente más grandes.

El reencuadre vertical conserva un 25 % más de anchura de origen que el recorte 9:16 base. El seguimiento suaviza 0,9 segundos de movimiento, ignora oscilaciones pequeñas y limita los paneos a 0,22 anchos de recorte por segundo. Cuando el encuadre amplio deja bandas, se rellenan con una versión oscurecida y desenfocada del vídeo mediante filtros de FFmpeg, sin añadir otro paso de IA ni redimensionar frames en Python.

Los clips nuevos se guardan en `Exports/<vídeo>/Clip_01/`, `Clip_02/`, etc.; los archivos creados por versiones anteriores siguen visibles en la biblioteca. El historial ahora muestra el tiempo total y los tiempos medidos de transcripción, análisis, render y metadatos.

El modo CPU-only aplica al proceso iniciado por el lanzador; no cambia permanentemente Windows ni el entorno virtual. El modo GPU automático también respeta los límites preventivos de telemetría, pero esos límites no pueden detectar todos los fallos del controlador. Cuando Uvicorn indique que el servidor está listo, abre `http://127.0.0.1:8000`.

Si el puerto 8000 ya está ocupado, el lanzador no inicia una segunda API. Abre la dirección anterior si ya corresponde a ViralClip; de lo contrario, detén el proceso que ocupa el puerto antes de intentarlo de nuevo.

La interfaz permite:

- cargar o arrastrar vídeos
- iniciar trabajos desde el navegador
- seguir el estado de la cola
- explorar clips y miniaturas
- abrir o descargar los MP4 exportados
- eliminar clips individuales de la Biblioteca (se conserva el vídeo original y el resto de clips)
- consultar el estado de NVIDIA/CUDA y Ollama

## Requisitos

- Windows
- FFmpeg en `PATH`
- Python 3.12 con el entorno `venv`
- NVIDIA CUDA opcional; Whisper y NVENC tienen alternativas compatibles
- Ollama con los modelos configurados en `app/config.py`

## Servicios locales

```bat
run_ui.bat
```

Versión antigua de API sin interfaz:

```bat
run_api.bat
```
