# ViralClip Studio — guía de uso y del proyecto

ViralClip toma un vídeo largo, busca momentos que se entiendan por sí solos y te deja revisarlos antes de exportarlos. Puedes crear clips **verticales**, **horizontales** o en ambos formatos. El procesamiento se hace en tu equipo; conectar una red social y enviarle un clip son pasos aparte y voluntarios.

## 1. Carpeta oficial

Usa `C:\viralclip` para abrir y actualizar ViralClip Studio. Es el proyecto principal e incluye el entorno de Python, los modelos, la biblioteca y el historial local. Si también existe `C:\viralclip.worktrees\ok-me-gustan-tus-ideas-vamos-a-aplicarlas`, es una carpeta de trabajo secundaria; no la uses para crear un acceso directo ni la ejecutes sobre la misma biblioteca.

`VF_ROOT` indica **dónde guardar o buscar los datos**. Para el uso normal, deja que el lanzador use `C:\viralclip`. Si cambias esta variable, podrías abrir otra biblioteca local.

## 2. Crear el acceso directo en Windows

Desde PowerShell, en `C:\viralclip`, ejecuta:

```powershell
.\create_desktop_shortcut.ps1
```

El script crea un acceso directo que abre la aplicación principal sin dejar una terminal abierta. También puedes iniciar desde PowerShell:

```powershell
Set-Location 'C:\viralclip'
.\run_ui.bat
```

Para diagnosticar problemas, usa el comando desde PowerShell y consulta `C:\viralclip\Logs\viralclip-launcher.log`. El lanzador espera a que el servidor responda y abre [ViralClip Studio](http://127.0.0.1:8000). Cerrar la pestaña del navegador no detiene la aplicación. No ejecutes dos instancias sobre la misma biblioteca.

## 3. Crear tu primer clip

1. **Crear clips.** Arrastra el vídeo. Elige qué quieres encontrar —un consejo práctico, una historia, una opinión o una mezcla—, la cantidad deseada y la calidad. La cantidad es un objetivo: si hay poco diálogo útil o los cortes no se entienden solos, puedes recibir menos.
2. **Buscar candidatos.** Whisper convierte la voz en texto con tiempos. Ollama analiza ese texto para encontrar momentos. Todavía no se han creado MP4 finales.
3. **Trabajos → Revisar candidatos.** Abre la **Sala de corte**, reproduce cada propuesta y marca cuáles quieres exportar. A veces verás dos cortes del mismo momento; no son dos clips distintos.
4. **Elige el formato y el encuadre de cada clip.** Puedes conservar todo el plano o llenar la pantalla recortando. Si necesitas cerrar la app antes de terminar, usa **Guardar borrador**.
5. **Exportar seleccionados.** La aplicación genera los MP4 marcados y los añade a la **Biblioteca**. Allí puedes verlos o descargarlos. Exportar no publica nada en redes.

### Qué hace cada control de la Sala de corte

| Control | Qué cambia |
| --- | --- |
| **Escuchar y ver** | Reproduce A o B sobre el original. No selecciona ni exporta esa versión. |
| **Usar este corte** | Lleva los límites de esa versión a tu edición. B aparece solo si hay una alternativa basada en texto real: añadir una frase de cierre o entrar por una frase posterior. |
| **Inicio / Fin** | Cambian los segundos exactos de tu edición. Puedes apartarte de A y B. |
| **Subtítulos** | Puedes sustituir palabras manteniendo su cantidad para conservar la sincronía. Si cambias los límites, se genera el texto automático para ese intervalo. |
| **Previsualizar exportación** | Renderiza bajo demanda una versión ligera con el corte, encuadre, formato y subtítulos elegidos. No se guarda en la Biblioteca ni reemplaza la exportación final. |
| **Guía de recorte vertical** | Dibuja un 9:16 centrado sobre el original. La comprobación de rostros revisa tres instantes y es orientativa; la vista previa de exportación permite revisar el encuadre automático antes de exportar. |
| **Guardar borrador** | Guarda la selección y los ajustes. Puedes cerrar y volver más tarde sin iniciar el render. |
| **Exportar seleccionados** | Genera archivos solo para los candidatos marcados. A/B no equivale a exportar dos archivos; **Ambos** sí, porque significa dos formatos del mismo corte. |

### Formato y encuadre: no son lo mismo

| Opción | Cuándo elegirla |
| --- | --- |
| **Vertical · 1080 × 1920** | Para pantalla de móvil. Si la acción ocurre a lo ancho, conservar todo el plano ocupa menos pantalla pero evita perder los lados. |
| **Horizontal · 1920 × 1080** | Para entrevistas, deportes, demostraciones y vídeos que quieres ver a pantalla ancha. El modo normal conserva el plano completo; puede añadir márgenes si la fuente no coincide. |
| **Ambos** | Genera dos MP4 identificados en la biblioteca. Pueden publicarse o descargarse por separado. |
| **Conservar todo el plano** | Prioriza que se vea toda la imagen. En vertical puede aparecer fondo desenfocado; en horizontal, márgenes. |
| **Llenar pantalla** | Recorta el centro para llenar el formato elegido. No estira la imagen, pero puede cortar personas u objetos de los bordes. |
| **Automático / Seguir al hablante** | En vertical, el automático intenta seguir al sujeto cuando hay evidencia suficiente. El seguimiento de hablante es experimental y puede volver al encuadre normal. No se usa para seguir personas en horizontal. |

**Ejemplo: boxeo.** Elige **Horizontal → Conservar todo el plano** si quieres ver a los dos boxeadores y el cuadrilátero. Si también quieres un archivo para móvil, elige **Ambos** con ese encuadre y revisa el vertical antes de publicarlo.

**Si un MP4 antiguo se ve aplastado:** algunos archivos se grabaron con tamaño vertical, pero con una etiqueta que indicaba al reproductor que debía mostrarlos en horizontal. El arreglo solo se aplica a nuevas exportaciones. Ve a **Trabajos → Regenerar**, vuelve a revisar el candidato y exporta en el formato deseado. Se crea una revisión nueva: el archivo antiguo no se corrige ni se sobrescribe automáticamente.

## 4. Dónde están los archivos y qué pasa si algo falla

Con el acceso directo anterior, todas estas carpetas están dentro de `C:\viralclip`:

| Ubicación | Qué guarda |
| --- | --- |
| `Archive/<trabajo>/` | Originales subidos desde el navegador. Un trabajo que apunta a un archivo local no mueve ese archivo. |
| `Exports/<vídeo>-<ejecución>/` | Cada revisión terminada, con MP4, miniaturas e informe. Solo aparece en Biblioteca cuando la exportación termina. |
| `Transcripts/` | Texto con tiempos y resultados de análisis reutilizables. La transcripción se identifica por el contenido y el modelo, no solo por el nombre del archivo. |
| `Processing/` | Material temporal y vistas previas. No borres la carpeta completa: trabajos antiguos podrían tener allí su única copia del original. |
| `Logs/viralclip.db` | Historial, cola, borradores, métricas y configuración de publicación. Las credenciales se protegen con Windows DPAPI para el usuario de Windows. Copiar la base a otro equipo no garantiza poder recuperarlas. |
| `Logs/viralclip-launcher.log` | Registro de inicio; revísalo si la aplicación no abre. |

**Reintentar** retoma un trabajo fallido; **Regenerar** crea otro trabajo y otra revisión. Tras un cierre inesperado, el servidor vuelve a poner en cola los trabajos de procesamiento que estaban en marcha. Puede reutilizar el análisis guardado y los archivos ya terminados. Si solo falla el título o la miniatura, el MP4 puede quedar listo igualmente. Un fallo en una subida a redes es distinto: verifica primero qué recibió la plataforma para no duplicar la publicación.

## 5. Rendimiento y publicación

**Rendimiento** tiene dos fuentes de información:

- **Tus decisiones de edición.** ViralClip registra cambios como alargar el cierre, abrir más directo o conservar el plano completo. Si ve un patrón en distintos vídeos, puede sugerirlo. No vuelve a entrenar el modelo, no selecciona B por ti y no garantiza que un corte sea viral.
- **Motivos de revisión.** Si indicas por qué un candidato necesitó cambios o fue descartado, Rendimiento resume esos motivos y la proporción aceptada. Es una lectura de tus decisiones, no una predicción de viralidad.
- **Lo que pasa después de publicar.** Puedes registrar vistas e interacciones a mano o importar la plantilla CSV. No cambies los identificadores `project`, `clip_file` y `clip_id`; completa la plataforma y la fecha `YYYY-MM-DD`. Si conoces el promedio de segundos vistos, añade `average_watch_seconds`. Guardar de nuevo la misma fecha actualiza esa medición; importar una fecha antigua no sustituye la medición más reciente. Las comparaciones usadas para orientar al selector consideran la plataforma y la antigüedad de la publicación cuando existen datos comparables.

**Rendimiento → Centro de publicación** conecta YouTube, TikTok o Instagram mediante su pantalla de autorización. Necesitas configurar una aplicación de desarrollador en el servicio correspondiente. Usa exactamente la dirección de retorno (*callback*) que muestra el panel. Los permisos y la visibilidad final los decide cada plataforma; por ejemplo, subir a YouTube no obliga al servicio a clasificar el vídeo como Short.

Puedes conectar varias cuentas por plataforma y cambiarles el nombre visible para reconocerlas. En **Perfiles de nicho**, crea un perfil por marca o tema y asigna la cuenta exacta que usará cada plataforma; una cuenta no se desconecta mientras siga asignada a un perfil. YouTube empieza con un nombre genérico, así que cámbialo para distinguir tus canales.

Al publicar, selecciona el perfil y revisa título, descripción, cuenta y privacidad. ViralClip valida y guarda el perfil y la conexión concreta junto con cada trabajo; cambiar un perfil después no redirige una publicación ya aprobada. **No hay publicación automática ni programada.** Si la entrega se interrumpe, usa **Verificar estado**; en YouTube puedes reanudar la misma sesión si continúa válida. En TikTok e Instagram, la verificación consulta el estado sin volver a subir el MP4.

### Instagram: solo si quieres conectar esa red

Instagram usa Facebook Login for Business y una cuenta profesional vinculada a una página. El panel te pide App ID, App Secret y Configuration ID. El flujo necesita poder identificar la página vinculada y publicar en Instagram; comprueba en Meta los permisos que correspondan a tu configuración.

El estudio sigue siendo local en el **puerto 8000**. Para recibir el regreso de Meta se usa un servicio separado en el **puerto 8001**, que solo expone el callback y el webhook. **Nunca apuntes el túnel a 8000.**

1. Inicia el túnel con `cloudflared tunnel --url http://127.0.0.1:8001` y copia la dirección HTTPS que devuelve.
2. En PowerShell, desde `C:\viralclip`, configura el servicio de Meta:

   ```powershell
   $env:VF_ROOT = 'C:\viralclip'
   $env:VIRALCLIP_PUBLIC_BASE_URL = 'https://TU-DIRECCION-PUBLICA'
   & 'C:\viralclip\venv\Scripts\python.exe' -m uvicorn api:tunnel_app --app-dir app --host 127.0.0.1 --port 8001
   ```

3. Inicia o reinicia también el estudio con el mismo `VF_ROOT` y `VIRALCLIP_PUBLIC_BASE_URL` en el entorno del proceso. Registra en Meta la URL pública seguida de `/api/publishing/oauth/instagram/callback`. Al terminar, el navegador vuelve al estudio local.
4. Si activas el webhook, su ruta es `/api/publishing/instagram/webhook`; configura `VIRALCLIP_META_WEBHOOK_VERIFY_TOKEN` en el servicio de Meta con el valor que registraste. No compartas el token ni los secretos. Si el túnel temporal cambia de dirección, actualiza ambas instancias y Meta.

## 6. Si algo no funciona

| Lo que ves | Qué comprobar |
| --- | --- |
| PowerShell dice «no se reconoce» | No copies marcas de formato ni el texto anterior al comando. Para iniciar el estudio, ejecuta `.\run_ui.bat` desde `C:\viralclip`; para Meta, sigue el bloque de configuración de esta guía. |
| Abre, pero la biblioteca está vacía | Comprueba `workspace` en [estado local](http://127.0.0.1:8000/api/health). Para ver tus datos anteriores debe apuntar a `C:\viralclip`. |
| El puerto 8000 ya está ocupado | Revisa si ViralClip ya está abierto. Si necesitas cambiar de versión, espera a que termine lo activo antes de cerrar la instancia. |
| La interfaz abre, pero el análisis falla | Revisa el indicador de Ollama. El lanzador abre el estudio; no inicia Ollama por sí solo. Arranca Ollama y verifica que tenga `qwen3:8b` y `qwen2.5:7b-instruct`. |
| El trabajo dice que no hay voz | Comprueba que la fuente tenga audio audible con diálogo. Música o ruido no bastan para crear cortes a partir del texto. |
| La vista previa del original no abre | En la Sala de corte, pulsa **Usar vista previa compatible**. Generar esa copia para el navegador puede tardar; no es el MP4 final. |
| La vista previa de exportación tarda o falla | Se renderiza solo cuando la pides y a resolución reducida. Si no puede generarse, revisa el formato del original e inténtalo otra vez; aún puedes exportar el clip normal. |
| El clip final tarda o falla | Prueba una exportación con calidad **Rápida**, comprueba espacio en disco y revisa el estado del trabajo. Para aislar problemas de GPU, inicia con `.\run_ui.bat --cpu-only`. |

## 7. Cómo está construido y qué queda por mejorar

- **Interfaz:** [app/static/](app/static) contiene las pantallas que usas en el navegador. [app/api.py](app/api.py) recibe solicitudes, administra la cola, guarda borradores, organiza la biblioteca y coordina publicaciones.
- **Procesamiento:** [app/pipeline.py](app/pipeline.py) une los pasos. [app/transcribe.py](app/transcribe.py) usa Whisper; [app/analyze.py](app/analyze.py) consulta a Ollama, reutiliza análisis compatibles y selecciona momentos sin solapar los cortes propuestos.
- **Edición:** [app/editorial.py](app/editorial.py) genera alternativas y señales de revisión; [app/edit.py](app/edit.py) y [app/subs.py](app/subs.py) componen el vídeo y los subtítulos. La vista previa usa el mismo proceso de encuadre y subtítulos en menor resolución; FFmpeg codifica desde el original para la exportación final.
- **Aprendizaje y entrega:** [app/performance.py](app/performance.py) interpreta métricas y preferencias; [app/publishing.py](app/publishing.py) comunica las subidas a cada servicio. [launch_ui.py](launch_ui.py) abre el navegador cuando el servidor está listo.
- **CLI antiguo:** [viralclip.py](viralclip.py) no forma parte del Studio ni es la ruta recomendada. Si se ejecuta con `--allow-anthropic`, envía texto de la transcripción a Anthropic para el análisis. El flujo normal del Studio usa los modelos locales configurados para la aplicación. El SDK opcional está en [requirements-legacy.txt](requirements-legacy.txt); requiere además `ANTHROPIC_API_KEY` y tu confirmación explícita en cada ejecución.

**Requisitos para otra instalación:** Windows, Python 3.12, FFmpeg y FFprobe disponibles desde terminal, y Ollama para seleccionar candidatos. Las dependencias fijadas están en [requirements.txt](requirements.txt); las de pruebas, en [requirements-dev.txt](requirements-dev.txt). No necesitas una GPU NVIDIA para usar la aplicación. `run_ui.bat` inicia en CPU por defecto; `--whisper-gpu` acelera solo la transcripción; `--split-gpu` permite GPU por etapas en Whisper, Ollama y el codificador; `--auto-gpu` permite además usarla para el seguimiento de personas. El acceso directo recomendado usa los valores normales del lanzador gráfico, que intenta repartir la GPU por etapas según memoria y temperatura. Si ya había una instancia abierta, mantiene el modo de esa instancia.

**Balance de la revisión:** el mayor avance es que puedes revisar y corregir un corte antes de generar un MP4 y regresar a una versión anterior. El cuello de botella sigue dependiendo del vídeo y del equipo: una prueba rápida de render no mide todo el tiempo de transcripción y análisis. Para comparar perfiles con el mismo intervalo, usa [app/benchmark_render.py](app/benchmark_render.py). El seguimiento del hablante sigue siendo experimental; revisa el primer resultado cuando haya varias personas, pantallas compartidas o acción rápida. Las integraciones con redes dependen de la cuenta y sus permisos. Este examen verificó **75 pruebas locales**; no realizó publicaciones reales ni midió la precisión del seguimiento con un conjunto amplio de vídeos.
