# ViralClip Studio — guía de uso y del proyecto

ViralClip toma un vídeo largo, busca momentos que se entiendan por sí solos y te deja revisarlos antes de exportarlos. Puedes crear clips **verticales**, **horizontales** o en ambos formatos. El procesamiento se hace en tu equipo; conectar una red social y enviarle un clip son pasos aparte y voluntarios.

## 1. Por qué ves dos carpetas

| Carpeta | Qué contiene |
| --- | --- |
| `C:\viralclip` | El proyecto original, en la rama `main`. También están aquí tu entorno de Python, modelos, biblioteca e historial existentes. |
| `C:\viralclip.worktrees\ok-me-gustan-tus-ideas-vamos-a-aplicarlas` | La carpeta de trabajo con la versión mejorada. Git la llama *worktree*: es otra carpeta para trabajar en una rama del mismo repositorio, no una copia completa de tus vídeos y modelos. |

**Para usar las mejoras, abre el código del worktree y conserva los datos en `C:\viralclip`.** El acceso directo de abajo deja fijada esa combinación: la aplicación nueva usa tu biblioteca de siempre. No hace falta copiar los vídeos ni mover la carpeta original. No ejecutes las dos versiones a la vez sobre la misma biblioteca.

Un término que verás en esta guía: `VF_ROOT` indica **dónde guardar o buscar los datos**, no qué versión de la aplicación se abre. Si arrancas desde el worktree sin indicar ese directorio, la app puede abrir una biblioteca aparte, vacía al principio. Eso no significa que tus vídeos se hayan borrado.

## 2. Crear el acceso directo en Windows

### Qué pasó con tu comando

Los acentos graves que rodeaban el nombre del script eran marcas de formato, **no forman parte del comando**. Además, PowerShell no busca scripts en la carpeta actual por su nombre: usa el prefijo `.`. Por ejemplo, para ejecutar el script existente desde su carpeta, el comando correcto sería:

```powershell
.\create_desktop_shortcut.ps1
```

**Pero ese script no es el adecuado para tu instalación actual:** busca `venv\Scripts\pythonw.exe` junto al propio script. En el worktree ese entorno no existe; está en `C:\viralclip`. Ejecutar el script desde la carpeta original, en cambio, apuntaría al código antiguo.

### Opción recomendada: un icono para la versión mejorada

Abre PowerShell **una sola vez**. Copia el bloque completo, sin las líneas que marcan el inicio y el final del bloque, pégalo y pulsa Enter. No hace falta estar en ninguna carpeta especial ni abrir PowerShell como administrador.

```powershell
$studio = 'C:\viralclip.worktrees\ok-me-gustan-tus-ideas-vamos-a-aplicarlas'
$data = 'C:\viralclip'
$pythonw = Join-Path $data 'venv\Scripts\pythonw.exe'
$launcher = Join-Path $studio 'launch_ui.py'

if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf) -or
    -not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw 'No se encontro Python o el lanzador. Comprueba las dos rutas del principio.'
}

$init = "import os,runpy; os.environ.update(VF_ROOT='C:/viralclip', VF_PYTHON='C:/viralclip/venv/Scripts/python.exe', HF_HOME='C:/viralclip/Models/hf', VF_YOLO_MODELS='C:/viralclip/app'); runpy.run_path('C:/viralclip.worktrees/ok-me-gustan-tus-ideas-vamos-a-aplicarlas/launch_ui.py', run_name='__main__')"
$desktop = [Environment]::GetFolderPath('Desktop')
$link = Join-Path $desktop 'ViralClip Studio - Mejorado.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '-B -c "' + $init + '"'
$shortcut.WorkingDirectory = $studio
$shortcut.IconLocation = $pythonw + ',0'
$shortcut.Description = 'Abre la version mejorada con tu biblioteca existente.'
$shortcut.Save()
Write-Host "Acceso directo creado: $link"
```

Cierra PowerShell y haz doble clic en **ViralClip Studio - Mejorado** en el escritorio. El lanzador espera a que la aplicación responda y abre [ViralClip Studio](http://127.0.0.1:8000) en el navegador sin dejar una terminal abierta. Si repites el bloque, actualizas ese mismo icono. Si mueves las carpetas, adapta todas las rutas antes de volver a crearlo.

**Si el icono abre otra versión:** el puerto 8000 solo admite una aplicación a la vez. El lanzador puede volver a abrir una instancia activa que ya usa la misma biblioteca; no reemplaza automáticamente el programa en ejecución. Cerrar la pestaña del navegador no detiene ViralClip. Antes de cambiar de versión, deja terminar los trabajos y las publicaciones, y cierra la instancia anterior. Si sigue en segundo plano, identifica el proceso con el PID del puerto en el Administrador de tareas; no cierres procesos de Python al azar:

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen |
    Select-Object LocalAddress, LocalPort, OwningProcess
```

### Arranque alternativo desde PowerShell

Si el acceso directo no abre, este arranque permite ver mensajes de error. También fija la biblioteca existente:

```powershell
Set-Location 'C:\viralclip.worktrees\ok-me-gustan-tus-ideas-vamos-a-aplicarlas'
$env:VF_ROOT = 'C:\viralclip'
.\run_ui.bat
```

`run_ui.bat` puede encontrar el entorno virtual del checkout principal. El script del acceso directo y los otros lanzadores no tienen por qué buscarlo de la misma manera. Para uso diario, quédate con el icono; para diagnosticar, usa este comando y consulta `C:\viralclip\Logs\viralclip-launcher.log`. Puedes comprobar qué carpeta de datos está usando la aplicación en [estado local](http://127.0.0.1:8000/api/health), en el campo `workspace`.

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
| **Guía de recorte vertical** | Dibuja un 9:16 centrado sobre el original. La comprobación de rostros revisa tres instantes; no simula el seguimiento final, ni detecta si se pierde un gesto, un objeto o una pantalla importante. |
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
- **Lo que pasa después de publicar.** Puedes registrar vistas e interacciones a mano o importar la plantilla CSV. No cambies los identificadores `project`, `clip_file` y `clip_id`; completa la plataforma y la fecha `YYYY-MM-DD`. Si conoces el promedio de segundos vistos, añade `average_watch_seconds`. Guardar de nuevo la misma fecha actualiza esa medición; importar una fecha antigua no sustituye la medición más reciente. Las comparaciones usadas para orientar al selector consideran la plataforma y la antigüedad de la publicación cuando existen datos comparables.

**Rendimiento → Centro de publicación** conecta YouTube, TikTok o Instagram mediante su pantalla de autorización. Necesitas configurar una aplicación de desarrollador en el servicio correspondiente. Usa exactamente la dirección de retorno (*callback*) que muestra el panel. Los permisos y la visibilidad final los decide cada plataforma; por ejemplo, subir a YouTube no obliga al servicio a clasificar el vídeo como Short.

Elige el archivo, revisa título, descripción, cuenta y privacidad, y confirma. **No hay publicación automática ni programada.** Si cambias la conexión antes del envío, una aprobación anterior no se transfiere a la cuenta nueva. Si la entrega se interrumpe, usa **Verificar estado**; en YouTube puedes reanudar la misma sesión si continúa válida. En TikTok e Instagram, la verificación consulta el estado sin volver a subir el MP4.

### Instagram: solo si quieres conectar esa red

Instagram usa Facebook Login for Business y una cuenta profesional vinculada a una página. El panel te pide App ID, App Secret y Configuration ID. El flujo necesita poder identificar la página vinculada y publicar en Instagram; comprueba en Meta los permisos que correspondan a tu configuración.

El estudio sigue siendo local en el **puerto 8000**. Para recibir el regreso de Meta se usa un servicio separado en el **puerto 8001**, que solo expone el callback y el webhook. **Nunca apuntes el túnel a 8000.**

1. Inicia el túnel con `cloudflared tunnel --url http://127.0.0.1:8001` y copia la dirección HTTPS que devuelve.
2. En PowerShell, desde el worktree, configura el servicio de Meta:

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
| PowerShell dice «no se reconoce» | No copies marcas de formato ni el texto anterior al comando. Para un script en la carpeta actual se usa `.` antes del nombre. En este worktree, usa el bloque del acceso directo, no el script que espera un entorno al lado. |
| Abre, pero la biblioteca está vacía | Comprueba `workspace` en [estado local](http://127.0.0.1:8000/api/health). Para ver tus datos anteriores debe apuntar a `C:\viralclip`. |
| El puerto 8000 ya está ocupado | Revisa si ViralClip ya está abierto. Si necesitas cambiar de versión, espera a que termine lo activo antes de cerrar la instancia. |
| La interfaz abre, pero el análisis falla | Revisa el indicador de Ollama. El lanzador abre el estudio; no inicia Ollama por sí solo. Arranca Ollama y verifica que tenga `qwen3:8b` y `qwen2.5:7b-instruct`. |
| El trabajo dice que no hay voz | Comprueba que la fuente tenga audio audible con diálogo. Música o ruido no bastan para crear cortes a partir del texto. |
| La vista previa del original no abre | En la Sala de corte, pulsa **Usar vista previa compatible**. Generar esa copia para el navegador puede tardar; no es el MP4 final. |
| El clip final tarda o falla | Prueba una exportación con calidad **Rápida**, comprueba espacio en disco y revisa el estado del trabajo. Para aislar problemas de GPU, inicia con `.
un_ui.bat --cpu-only`. |

## 7. Cómo está construido y qué queda por mejorar

- **Interfaz:** [app/static/](app/static) contiene las pantallas que usas en el navegador. [app/api.py](app/api.py) recibe solicitudes, administra la cola, guarda borradores, organiza la biblioteca y coordina publicaciones.
- **Procesamiento:** [app/pipeline.py](app/pipeline.py) une los pasos. [app/transcribe.py](app/transcribe.py) usa Whisper; [app/analyze.py](app/analyze.py) consulta a Ollama, reutiliza análisis compatibles y selecciona momentos sin solapar los cortes propuestos.
- **Edición:** [app/editorial.py](app/editorial.py) genera alternativas y señales de revisión; [app/edit.py](app/edit.py) y [app/subs.py](app/subs.py) componen el vídeo y los subtítulos. FFmpeg codifica desde el original: la copia pequeña de seguimiento no se usa como imagen final.
- **Aprendizaje y entrega:** [app/performance.py](app/performance.py) interpreta métricas y preferencias; [app/publishing.py](app/publishing.py) comunica las subidas a cada servicio. [launch_ui.py](launch_ui.py) abre el navegador cuando el servidor está listo.

**Requisitos para otra instalación:** Windows, Python 3.12, FFmpeg y FFprobe disponibles desde terminal, y Ollama para seleccionar candidatos. Las dependencias fijadas están en [requirements.txt](requirements.txt); las de pruebas, en [requirements-dev.txt](requirements-dev.txt). No necesitas una GPU NVIDIA para usar la aplicación. `run_ui.bat` inicia en CPU por defecto; `--whisper-gpu` acelera solo la transcripción; `--split-gpu` permite GPU por etapas en Whisper, Ollama y el codificador; `--auto-gpu` permite además usarla para el seguimiento de personas. El acceso directo recomendado usa los valores normales del lanzador gráfico, que intenta repartir la GPU por etapas según memoria y temperatura. Si ya había una instancia abierta, mantiene el modo de esa instancia.

**Balance de la revisión:** el mayor avance es que puedes revisar y corregir un corte antes de generar un MP4 y regresar a una versión anterior. El cuello de botella sigue dependiendo del vídeo y del equipo: una prueba rápida de render no mide todo el tiempo de transcripción y análisis. Para comparar perfiles con el mismo intervalo, usa [app/benchmark_render.py](app/benchmark_render.py). El seguimiento del hablante sigue siendo experimental; revisa el primer resultado cuando haya varias personas, pantallas compartidas o acción rápida. Las integraciones con redes dependen de la cuenta y sus permisos. Este examen verificó **75 pruebas locales**; no realizó publicaciones reales ni midió la precisión del seguimiento con un conjunto amplio de vídeos.
