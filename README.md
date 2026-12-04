# ViralClip Studio

ViralClip convierte vídeos largos en clips verticales listos para TikTok, Reels y Shorts.

## Iniciar la interfaz en Windows

En PowerShell o CMD, desde la carpeta del proyecto:

```powershell
.\run_ui.bat
```

Si inicias desde un worktree de Git sin entorno propio, el lanzador de Windows reutiliza el entorno virtual del checkout principal. Los datos siguen en el worktree, salvo que definas `VF_ROOT`. También puedes señalar un intérprete existente con `VF_PYTHON`.

Para abrir ViralClip con doble clic y sin dejar una ventana de terminal, ejecuta una vez `create_desktop_shortcut.ps1`. Se creará **ViralClip Studio** en el Escritorio. El acceso directo permite compartir la GPU por etapas: Whisper para transcribir, hasta 22 capas de Ollama durante el análisis y NVENC durante el render. Ollama solo inicia en GPU con al menos 6,5 GB libres y mantiene una reserva runtime de 1,5 GB; YOLO y la generación de metadatos permanecen en CPU. El servidor comprueba temperatura, memoria y utilización antes de iniciar cada etapa; si no hay margen, usa CPU. Los errores HTTP de Ollama se reintentan en CPU y un fallo de NVENC vuelve a x264. Espera a que responda y abre el navegador; si ya está activo, abre la instancia existente. Los mensajes de inicio quedan en `Logs/viralclip-launcher.log`.

El acceso directo usa el modo GPU por etapas. Para mantener todo en CPU:

```powershell
.\run_ui.bat --cpu-only
```

Para usar GPU solo en Whisper:

```powershell
.\run_ui.bat --whisper-gpu
```

Para repartir GPU entre Whisper, Ollama y NVENC, sin habilitar YOLO en GPU:

```powershell
.\run_ui.bat --split-gpu
```

En Git Bash, usa el lanzador Bash (no el `.bat`):

```bash
./run_ui.sh
```

Para usar CPU-only en Git Bash:

```bash
./run_ui.sh --cpu-only
```

También puedes iniciar solo Whisper en GPU desde Git Bash:

```bash
./run_ui.sh --whisper-gpu
```

Para repartir GPU por etapas desde Git Bash:

```bash
./run_ui.sh --split-gpu
```

El modo completamente automático también activa el seguimiento YOLO en GPU y es más exigente en VRAM:

```powershell
.\run_ui.bat --auto-gpu
```

```bash
./run_ui.sh --auto-gpu
```

El modelo de transcripción predeterminado es `large-v3-turbo`, una opción más rápida para este equipo. En CPU, Whisper usa hasta 12 hilos lógicos disponibles: una prueba repetida con un clip de 33 segundos en este equipo bajó de unos 20 a 13.5 segundos con el mismo texto transcrito. La primera ejecución puede descargar el modelo. Para priorizar la máxima precisión de transcripción, conserva el modelo anterior:

```bash
VF_WHISPER_MODEL=large-v3 ./run_ui.sh --cpu-only
```

Las transcripciones de hasta 24.000 caracteres generan su resumen global en una petición y luego seleccionan clips por ventanas para conservar contexto y calidad; los vídeos más largos resumen primero por fragmentos. El selector usa la cantidad elegida como objetivo y, si hacen falta más opciones, permite candidatos de reserva con puntuación menor, sin relajar los requisitos de duración ni de contexto autónomo. Si no hay suficiente voz reconocible para alcanzar el objetivo, el historial lo indica en vez de fabricar clips.

Los resultados del análisis se almacenan en una caché local identificada por la transcripción, el modelo, las opciones y los criterios de selección. Al regenerar un vídeo sin cambiar esos datos se reutilizan los candidatos sin repetir las consultas a Ollama; si cambian, se calcula un resultado nuevo. Una ventana que falló no se considera un análisis completo y no queda almacenada.

La frase de contexto del clip se conserva en sus metadatos y se muestra en la Biblioteca, pero ya no se añade como texto incrustado al vídeo. Esta mejora aplica a clips nuevos; los MP4 existentes no se modifican.

El render H.264 por CPU usa el preset `superfast` para acortar la codificación; los archivos pueden ser más grandes que con presets más lentos.

El encuadre se adapta al contenido: si no hay exactamente una persona en al menos el 25 % de los fotogramas, o la persona ocupa menos del 22 % del ancho de la fuente en esa proporción de fotogramas, conserva la imagen completa sobre un fondo desenfocado para no cortar escenas, grupos ni actividades. Si hay un sujeto claro y cercano, usa el recorte 9:16 con un 25 % más de anchura de origen. El seguimiento suaviza 0,9 segundos de movimiento, ignora oscilaciones pequeñas y limita los paneos a 0,22 anchos de recorte por segundo.

El render final usa una compresión de mayor calidad (x264 CRF 15 en CPU o NVENC CQ 17 con un máximo de 24 Mbps) y una nitidez menos agresiva para reducir artefactos visibles. Esto puede aumentar el tamaño de los MP4; no añade inferencias ni pasos de IA. Los clips se siguen exportando a 1080×1920 y hasta 30 FPS.

Los clips aprobados se guardan en una revisión nueva bajo `Exports/<vídeo>-<ejecución>/`. Una regeneración no reemplaza archivos ni métricas de una revisión anterior. La revisión aparece en la biblioteca solo después de terminar la exportación; los informes antiguos siguen siendo legibles.

El modo CPU-only aplica al proceso iniciado por el lanzador; no cambia permanentemente Windows ni el entorno virtual. El modo GPU automático también respeta los límites preventivos de telemetría, pero esos límites no pueden detectar todos los fallos del controlador. Cuando Uvicorn indique que el servidor está listo, abre `http://127.0.0.1:8000`.

Si el puerto 8000 ya está ocupado, el lanzador no inicia una segunda API. Abre la dirección anterior si ya corresponde a ViralClip; de lo contrario, detén el proceso que ocupa el puerto antes de intentarlo de nuevo.

La interfaz permite:

- cargar o arrastrar vídeos
- buscar candidatos, ajustar los cortes y elegir qué clips exportar sin volver a analizar
- seguir el estado de la cola
- explorar clips y miniaturas
- abrir o descargar los MP4 exportados
- eliminar clips individuales de la Biblioteca (se conserva el vídeo original y el resto de clips)
- consultar el estado de NVIDIA/CUDA y Ollama
- registrar reproducciones e interacciones por clip y plataforma, e importar métricas mediante CSV

### ViralLoop: aprendizaje con resultados reales

La sección **Rendimiento** guarda las métricas en `Logs/viralclip.db`. Registra el último total acumulado de cada clip por plataforma. Si vuelves a guardar la misma combinación de clip y plataforma, sus valores se actualizan, evitando sumar snapshots repetidos.

La plantilla CSV descarga una fila identificada para cada clip disponible. Conserva las columnas `project`, `clip_file` y `clip_id`, indica la plataforma (`tiktok`, `instagram_reels`, `youtube_shorts` u `other`) y la fecha como `YYYY-MM-DD`; completa reproducciones e interacciones, y agrega `average_watch_seconds` cuando la plataforma lo proporcione. La retención se calcula comparando ese promedio con la duración del clip. Cada fecha de medición queda guardada; importar un día anterior no rebaja los totales actuales. Las comparaciones son descriptivas, no pruebas de causalidad.

El orden de candidatos se ajusta ligeramente a partir de tus decisiones editoriales cuando hay suficiente evidencia en vídeos distintos. Si hay datos de retención con fecha de publicación conocida, el aprendizaje compara mediciones de la primera semana **dentro de cada plataforma** y no usa señales contradictorias. Nunca relaja los filtros de calidad ni usa las métricas de versiones de la misma fuente al regenerarla.

### Centro de publicación

El panel **Rendimiento → Centro de publicación** permite conectar cuentas mediante OAuth, elegir un clip, revisar su título y descripción, seleccionar destinos y privacidad y autorizar cada subida explícitamente. No hay publicación automática ni programación. La aprobación fija una conexión OAuth y el hash del archivo. Volver a conectar una cuenta invalida las aprobaciones pendientes para la conexión anterior. Ante una interrupción, usa **Verificar estado**; si YouTube conserva la sesión, puedes reanudar esa misma subida. TikTok e Instagram se consultan sin volver a enviar el vídeo. Si ya no se puede consultar, confirma manualmente el resultado en la cuenta original antes de cerrar la entrega como no publicada.

Antes de conectar una cuenta, crea una aplicación en el portal de desarrolladores de cada plataforma y guarda sus credenciales en el panel. Para YouTube y TikTok registra el callback local exacto mostrado allí. Para Instagram, configura el túnel HTTPS y registra el callback público descrito abajo. No compartas los secretos de desarrollador ni tokens. ViralClip los protege localmente con Windows DPAPI y no los devuelve a la interfaz.

- **YouTube Shorts:** configura un cliente OAuth de Google con el permiso `youtube.upload`. ViralClip sube el MP4 con la privacidad que selecciones; YouTube determina si corresponde clasificarlo como Short.
- **Instagram Reels:** ViralClip usa Instagram API con **Facebook Login for Business** y carga reanudable. La cuenta profesional debe estar vinculada a una Página de Facebook y el usuario que autoriza debe tener tareas suficientes sobre esa Página. Crea una configuración de Facebook Login for Business que solicite únicamente `instagram_basic`, `instagram_content_publish` y `pages_show_list`; no agregues permisos de mensajes, comentarios ni anuncios. Guarda el Configuration ID junto al App ID y App Secret. El flujo obtiene la cuenta profesional desde la Página y publica usando su token de Página. Si cambias la configuración, desconecta y vuelve a autorizar Instagram. Standard Access sirve para cuentas que posees o gestionas; para cuentas de terceros se necesita Advanced Access y App Review.
- **TikTok:** registra la plataforma **Desktop** en Login Kit y el callback local exacto. Añade Content Posting API y solicita `video.publish`. ViralClip usa el PKCE con SHA-256 hexadecimal requerido por Login Kit Desktop. Selecciona manualmente una privacidad ofrecida por la cuenta; si el contenido promociona tu negocio o una marca, indícalo en la divulgación comercial antes de publicar. Los clientes no auditados solo pueden publicar con visibilidad `SELF_ONLY`; la auditoría de TikTok es necesaria para quitar esa restricción.

Las plataformas pueden revisar o rechazar aplicaciones y limitar permisos, formatos, cuotas o visibilidad. El botón de autorización solo funciona cuando la aplicación de desarrollador está configurada y aprobada para el flujo correspondiente. Al confirmar una publicación, el clip y sus metadatos salen de este equipo y se envían a la plataforma seleccionada.

#### Instagram: callback HTTPS aislado

El estudio local sigue en `127.0.0.1:8000`. **No apuntes el túnel a ese puerto.** La segunda aplicación solo expone el callback OAuth y el webhook de Meta, sin interfaz, biblioteca ni API de carga.

1. Inicia el túnel hacia el puerto de callbacks:

   ```powershell
   cloudflared tunnel --url http://127.0.0.1:8001
   ```

2. Define el hostname de la sesión, el mismo directorio de datos si usas `VF_ROOT` y, para webhooks, el token que tienes en Meta. Ejecuta el siguiente comando desde la raíz:

   ```powershell
   $env:VIRALCLIP_PUBLIC_BASE_URL = "https://<hostname-actual>.trycloudflare.com"
   $env:VIRALCLIP_META_WEBHOOK_VERIFY_TOKEN = "<token-generado-localmente>"
   .\venv\Scripts\python.exe -m uvicorn api:tunnel_app --app-dir app --host 127.0.0.1 --port 8001
   ```

3. Inicia también el estudio local con **el mismo** `VIRALCLIP_PUBLIC_BASE_URL`. En Meta registra `https://<hostname>/api/publishing/oauth/instagram/callback`. El webhook, si lo usas, está en `https://<hostname>/api/publishing/instagram/webhook`. Mantén el navegador de autorización en este equipo: al terminar, el callback vuelve a `http://127.0.0.1:8000`.
4. Abre el estudio por la dirección **local** para usar el Centro de publicación. Si cambia el hostname temporal, actualiza ambos procesos y el portal de Meta.

El callback consume un estado OAuth de un solo uso; el webhook verifica un token durante el alta y la firma de Meta en cada evento. No hace falta exponer el estudio con autenticación Basic.

### Sala de corte

La dirección editorial orienta el análisis: enseñanza práctica, historia, conversación o una selección variada. Cuando la transcripción permite otro corte sin romper una frase, la revisión muestra A/B con el texto exacto que se añade o retira. Ambas versiones se pueden reproducir desde el original antes de elegir; si no hay una alternativa clara, solo se muestra el corte propuesto.

En cada candidato puedes exportar **vertical (1080 × 1920), horizontal (1920 × 1080) o ambos**. Horizontal conserva todo el plano salvo si eliges **Llenar pantalla**, que recorta sin deformar. Usa **Regenerar** desde Trabajos para rehacer un clip antiguo sin sobrescribirlo.

**Guardar borrador** conserva la versión, tiempos y ajustes sin exportar. La guía 9:16 muestra un recorte centrado orientativo; la comprobación de rostros solo toma tres muestras y no simula el seguimiento dinámico. El panel Rendimiento muestra patrones de edición respaldados por varios vídeos, no reglas obligatorias ni predicciones de viralidad.

### Revisión y recuperación

1. Carga el original y elige **Buscar candidatos**. Los archivos cargados quedan en `Archive/<trabajo>/`; un proceso con una ruta local no mueve el original.
2. En **Trabajos**, abre **Revisar candidatos**. Reproduce el fragmento, ajusta sus tiempos y el encuadre, corrige texto conservando el número de palabras o deja que se generen los subtítulos al cambiar el rango.
   El encuadre **Seguir al hablante** es opcional y experimental: compara movimiento de labios con el audio y conserva el encuadre normal si la evidencia no basta.
3. Marca solo los clips que quieres exportar. Los demás quedan registrados como decisiones editoriales, sin render. Si la generación de un título o miniatura falla, se conserva el MP4.
4. Tras un cierre inesperado, el servidor vuelve a poner el trabajo en cola. Las revisiones pendientes se conservan y el render reutiliza los archivos ya finalizados de la etapa de exportación. **Reintentar** utiliza la misma ejecución; **Regenerar** abre otra.

Los MP4 de seguimiento se eliminan al terminar de usarlos, y las vistas previas generadas de más de siete días se limpian al iniciar. No se borran automáticamente los temporales de las versiones anteriores: podrían contener el único original de un trabajo fallido.

### Medir antes de cambiar modelos

Compara siempre el mismo vídeo, intervalo, perfil y modo GPU. El informe separa tiempos de transcripción, análisis, render y metadatos; **Rendimiento** muestra la aceptación editorial y la mediana hasta la primera aprobación. Usa originales variados (entrevista, monólogo, grupo, vertical y poca voz) y registra por separado caché fría y caliente. Ejecuta `python app/benchmark_render.py video.mp4 --start 10 --end 40 --framing fit` para comparar tamaños y tiempos de los perfiles sin guardar clips en la biblioteca. Para reproducir un ensayo, anota la versión de FFmpeg y los modelos; puedes fijar `VF_WHISPER_REVISION` y cambiar `VF_OLLAMA_REVISION` cuando actualices un modelo local manteniendo el mismo tag.

## Requisitos

- Windows
- FFmpeg en `PATH`
- Python 3.12 con el entorno `venv` y las dependencias de `requirements.txt` (para pruebas, `requirements-dev.txt`).
- `VF_ROOT` permite separar los datos del código; si no se fija, se usa la raíz de este checkout.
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
