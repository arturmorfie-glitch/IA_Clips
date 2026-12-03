# ViralClip Studio

ViralClip convierte vídeos largos en clips verticales listos para TikTok, Reels y Shorts.

## Iniciar la interfaz en Windows

En PowerShell o CMD, desde la carpeta del proyecto:

```powershell
.\run_ui.bat
```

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
- registrar reproducciones e interacciones por clip y plataforma, e importar métricas mediante CSV

### ViralLoop: aprendizaje con resultados reales

La sección **Rendimiento** guarda las métricas en `Logs/viralclip.db`. Registra el último total acumulado de cada clip por plataforma. Si vuelves a guardar la misma combinación de clip y plataforma, sus valores se actualizan, evitando sumar snapshots repetidos.

La plantilla CSV descarga una fila identificada para cada clip disponible. Conserva las columnas `project`, `clip_file` y `clip_id`, indica la plataforma (`tiktok`, `instagram_reels`, `youtube_shorts` u `other`) y la fecha como `YYYY-MM-DD`; completa reproducciones e interacciones, y agrega `average_watch_seconds` cuando la plataforma lo proporcione. La retención se calcula comparando ese promedio con la duración del clip. Las comparaciones requieren al menos seis clips con señales y retención; son patrones descriptivos, no garantías ni pruebas de causalidad.

Cuando una señal muestra una diferencia de retención de al menos cinco puntos, con tres o más clips y 300 reproducciones por grupo, ViralLoop la usa para ajustar suavemente el orden de los candidatos futuros. El ajuste total se limita a ±3 puntos y solo afecta candidatos que ya superaron los filtros existentes de contexto, duración y calidad; no agrega clips ni relaja esos filtros. Al volver a procesar un proyecto, sus métricas anteriores se excluyen del aprendizaje de ese mismo proyecto.

### Centro de publicación

El panel **Rendimiento → Centro de publicación** permite conectar cuentas mediante OAuth, elegir un clip, revisar su título y descripción, seleccionar destinos y privacidad y autorizar cada subida explícitamente. No hay publicación automática ni programación. La cola conserva el estado local y evita iniciar dos subidas simultáneas del mismo clip al mismo destino. Si se interrumpe una subida, revisa la cuenta en la plataforma antes de volver a intentarlo para no duplicar una publicación que la plataforma quizá ya recibió.

Antes de conectar una cuenta, crea una aplicación en el portal de desarrolladores de cada plataforma y guarda sus credenciales en el panel. Para YouTube y TikTok registra el callback local exacto mostrado allí. Para Instagram, configura el túnel HTTPS y registra el callback público descrito abajo. No compartas los secretos de desarrollador ni tokens. ViralClip los protege localmente con Windows DPAPI y no los devuelve a la interfaz.

- **YouTube Shorts:** configura un cliente OAuth de Google con el permiso `youtube.upload`. ViralClip sube el MP4 con la privacidad que selecciones; YouTube determina si corresponde clasificarlo como Short.
- **Instagram Reels:** ViralClip usa Instagram API con **Facebook Login for Business** y carga reanudable. La cuenta profesional debe estar vinculada a una Página de Facebook y el usuario que autoriza debe tener tareas suficientes sobre esa Página. Crea una configuración de Facebook Login for Business que solicite únicamente `instagram_basic`, `instagram_content_publish` y `pages_show_list`; no agregues permisos de mensajes, comentarios ni anuncios. Guarda el Configuration ID junto al App ID y App Secret. El flujo obtiene la cuenta profesional desde la Página y publica usando su token de Página. Si cambias la configuración, desconecta y vuelve a autorizar Instagram. Standard Access sirve para cuentas que posees o gestionas; para cuentas de terceros se necesita Advanced Access y App Review.
- **TikTok:** registra la plataforma **Desktop** en Login Kit y el callback local exacto. Añade Content Posting API y solicita `video.publish`. ViralClip usa el PKCE con SHA-256 hexadecimal requerido por Login Kit Desktop. Selecciona manualmente una privacidad ofrecida por la cuenta; si el contenido promociona tu negocio o una marca, indícalo en la divulgación comercial antes de publicar. Los clientes no auditados solo pueden publicar con visibilidad `SELF_ONLY`; la auditoría de TikTok es necesaria para quitar esa restricción.

Las plataformas pueden revisar o rechazar aplicaciones y limitar permisos, formatos, cuotas o visibilidad. El botón de autorización solo funciona cuando la aplicación de desarrollador está configurada y aprobada para el flujo correspondiente. Al confirmar una publicación, el clip y sus metadatos salen de este equipo y se envían a la plataforma seleccionada.

#### Prueba temporal de Instagram con HTTPS

Facebook Login for Business necesita una URL pública HTTPS para el callback. Para una prueba temporal puedes usar Cloudflare Quick Tunnel; el hostname aleatorio es temporal y puede cambiar cada vez que reinicies el túnel. Mantén ViralClip actualizado y no publiques el hostname hasta que el túnel y la contraseña de acceso estén configurados.

1. En una terminal, inicia el túnel hacia el servidor local:

   ```powershell
   cloudflared tunnel --url http://127.0.0.1:8000
   ```

2. Copia el hostname `https://...trycloudflare.com` que imprime `cloudflared`. En otra terminal, define las variables antes de iniciar `run_ui.bat`:

   ```powershell
   $env:VIRALCLIP_PUBLIC_BASE_URL = "https://<hostname-actual>.trycloudflare.com"
   $env:VIRALCLIP_ACCESS_PASSWORD = "<contraseña-larga-generada-localmente>"
   $env:VIRALCLIP_META_WEBHOOK_VERIFY_TOKEN = "<token-distinto-generado-localmente>"
   .\run_ui.bat
   ```

   Genera los dos valores secretos localmente, por ejemplo con `python -c "import secrets; print(secrets.token_urlsafe(32))"`. No los pegues en chats, capturas ni repositorios. El usuario para el diálogo de autenticación Basic de ViralClip es `viralclip`; usa como contraseña el valor de `VIRALCLIP_ACCESS_PASSWORD`.

3. En Meta configura Facebook Login for Business y registra `https://<hostname-actual>.trycloudflare.com/api/publishing/oauth/instagram/callback` como URI de redirección válida. En ViralClip, guarda el App ID, App Secret y Configuration ID de Facebook Login for Business.
4. Si configuras webhooks de Instagram, usa `https://<hostname-actual>.trycloudflare.com/api/publishing/instagram/webhook` y el valor local de `VIRALCLIP_META_WEBHOOK_VERIFY_TOKEN` para la verificación. El endpoint rechaza firmas inválidas y no almacena los eventos.
5. Abre ViralClip por la URL HTTPS del túnel; el navegador pedirá autenticación. No cierres las dos terminales durante la prueba. Si cambia el hostname, actualiza la variable local, el callback y el webhook en Meta.

La autenticación Basic protege el sitio público y sus API; solo se dejan sin ese desafío el callback OAuth (protegido por estado de un solo uso) y el webhook (protegido por token de verificación y firma HMAC de Meta). No configures un túnel sin contraseña. Quick Tunnel sirve para pruebas, no como despliegue permanente; para uso continuo utiliza un dominio y un túnel administrado por ti.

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
