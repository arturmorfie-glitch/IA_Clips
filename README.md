# ViralClip Studio

ViralClip Studio es una aplicación local de escritorio y navegador para convertir vídeos largos en clips cortos revisables, editables y listos para descargar o publicar. Convierte la voz en texto, encuentra fragmentos autocontenidos con modelos locales, permite revisar cada propuesta en una sala de corte, genera subtítulos, adapta el encuadre a vertical u horizontal y organiza los resultados en una biblioteca local.

El centro de procesamiento es el equipo de `C:\viralclip`: los vídeos, las transcripciones, el análisis, las revisiones, los MP4 exportados, el historial y las credenciales de publicación pueden permanecer en disco local. La interfaz web se sirve únicamente para accesos locales de este equipo en `http://127.0.0.1:8000`.

## Índice

1. [Qué hace ViralClip Studio](#qué-hace-viralclip-studio)
2. [Aplicación local y privacidad](#aplicación-local-y-privacidad)
3. [Equipo y especificaciones completas](#equipo-y-especificaciones-completas)
4. [Versiones de software](#versiones-de-software)
5. [Paquetes Python principales](#paquetes-python-principales)
6. [Inicio rápido](#inicio-rápido)
7. [Uso completo por secciones](#uso-completo-por-secciones)
8. [Formatos, calidad y encuadre](#formatos-calidad-y-encuadre)
9. [Arquitectura del proyecto](#arquitectura-del-proyecto)
10. [Flujo de procesamiento](#flujo-de-procesamiento)
11. [Optimización y GPU](#optimización-y-gpu)
12. [Sistema de archivos](#sistema-de-archivos)
13. [Base de datos SQLite](#base-de-datos-sqlite)
14. [API local](#api-local)
15. [Rendimiento y aprendizaje editorial](#rendimiento-y-aprendizaje-editorial)
16. [Publicación en redes](#publicación-en-redes)
17. [Instagram mediante Meta](#instagram-mediante-meta)
18. [Recuperación de errores y trabajos](#recuperación-de-errores-y-trabajos)
19. [Instalación y ejecución manual](#instalación-y-ejecución-manual)
20. [Variables de entorno](#variables-de-entorno)
21. [Pruebas y validación](#pruebas-y-validación)
22. [Limitaciones conocidas](#limitaciones-conocidas)
23. [Solución de problemas](#solución-de-problemas)
24. [Rights Manager](#rights-manager)
25. [ViralClip Agency](#viralclip-agency)

---

## Qué hace ViralClip Studio

ViralClip Studio cubre todo el flujo desde el vídeo original hasta la entrega:

- carga o arrastre de archivos locales;
- admisión de MP4, MOV, MKV, AVI, M4V y WEBM;
- límite predeterminado de carga de 10 GiB por vídeo;
- extracción de la pista de audio con FFmpeg;
- transcripción local con Whisper `large-v3-turbo`;
- timestamps por segmento y por palabra;
- caché de transcripciones identificada por contenido, modelo y configuración;
- análisis de contenido con Ollama y `qwen3:8b`;
- selección de candidatos dentro de intervalos de 30 a 75 segundos;
- objetivo configurable de 3, 5 u 8 clips;
- direcciones editoriales: equilibrada, enseñar, historia, conversación y portafolio;
- optimización sin solapes entre candidatos;
- puntuación por gancho, curiosidad, emoción, retención, historia, conflicto, patrón, acción, autoridad y educación;
- filtro de fragmentos que no se entienden por sí solos;
- variantes A/B basadas en el texto real;
- ampliación de un cierre o entrada por la siguiente frase completa;
- Sala de corte con reproducción, selección y rechazo;
- edición exacta de segundos inicial y final;
- edición de subtítulos sin alterar su cantidad de palabras;
- vista previa ligera vertical de 540 × 960 o horizontal de 960 × 540;
- vista previa del original compatible con el navegador;
- borrador persistente de la revisión;
- exportación vertical de 1080 × 1920;
- exportación horizontal de 1920 × 1080;
- opción de exportar ambos formatos desde el mismo corte;
- generación de miniatura JPG;
- metadatos generados localmente con `qwen2.5:7b-instruct`;
- biblioteca local con búsqueda, paginación y descarga;
- eliminación controlada de clips;
- cola persistente de trabajos;
- reintento y regeneración de trabajos;
- recuperación automática después de cierres inesperados;
- registro de decisiones editoriales;
- registro manual o CSV de vistas, interacciones y retención;
- perfiles de nicho con destinos por cuenta;
- conexión a YouTube, TikTok e Instagram;
- autorizaciones OAuth/PKCE;
- publicación explícita y sin programación automática;
- verificación y conciliación de entregas inciertas;
- protección DPAPI de secretos en Windows;
- bloqueo entre instancias para evitar escrituras simultáneas sobre la misma biblioteca;
- registro gráfico y de consola;
- aislamiento local frente a anfitriones públicos;
- separación opcional de un callback público para Meta.

## Aplicación local y privacidad

ViralClip Studio está diseñado para procesar el contenido en el equipo.

- El Studio principal escucha solamente en `127.0.0.1:8000`.
- Solo permite conexiones cuyo anfitrión sea `127.0.0.1`, `localhost` o `::1`.
- Rechaza solicitudes públicas al puerto principal.
- Bloquea cambios con origen distinto al estudio local.
- Los vídeos no se envían a un servidor de IA propio de ViralClip.
- Whisper se ejecuta localmente en Python.
- Ollama se ejecuta localmente en `127.0.0.1:11434`.
- Las transcripciones y cachés se guardan dentro de `C:\viralclip`.
- Las credenciales de desarrollador y cuentas se cifran con el DPAPI de Windows para el usuario actual.
- La conexión cifrada no garantiza que los secretos sean recuperables si se copian a otro equipo o usuario.
- La publicación a redes es una operación voluntaria y separada.
- El análisis por el CLI legado es una excepción: ese programa puede enviar texto a Anthropic solo si se usa `--allow-anthropic`.
- El flujo normal de la interfaz no usa Anthropic ni servicios externos de IA.
- Instagram requiere una URL pública mediante un túnel solamente para su callback separado.

El acceso directo recomendado inicia el servidor sin mostrar una terminal. Cerrar la pestaña del navegador no detiene el servidor. Para detenerlo, debe cerrarse el proceso Uvicorn iniciado por el lanzador o desde la terminal.

## Equipo y especificaciones completas

La siguiente información corresponde al equipo mostrado en la captura adjunta y a comprobaciones locales del 5 de diciembre de 2026:

| Componente | Especificación |
| --- | --- |
| Nombre del equipo | `DESKTOP-JTOC4BQ` |
| Modelo/código mostrado | `MS-7E67` |
| Tipo de sistema | PC basado en x64 |
| Arquitectura | Windows de 64 bits |
| Procesador | AMD Ryzen 7 8700F 8-Core Processor |
| Núcleos/hilos reportados | 8 núcleos, 16 hilos |
| Frecuencia base mostrada | 4.10 GHz |
| Memoria RAM instalada | 32.0 GB, 31.38 GB utilizables |
| Memoria física detectada | 33.703.071.744 bytes |
| Gráfica | NVIDIA GeForce RTX 5060, 8 GB |
| Memoria VRAM mostrada | 8151 MB |
| Driver NVIDIA detectado | 621.47 |
| Unidad principal | Kingston SNV3S1000G |
| Tipo | SSD |
| Interfaz | SCSI |
| Capacidad total | 1.000.202.273.280 bytes, aproximadamente 931.5 GB |
| Espacio útil capturado | aproximadamente 219.6 GB libres sobre aproximadamente 711 GB usados |
| Espacio restante visible en la unidad C | aproximadamente 235.810.320.384 bytes |
| Sistema operativo mostrado | Windows 11 Pro |
| Versión de Windows mostrada | 26100 |
| Compilación mostrada | 26100.2937 |
| Características | Sistema operativo de 64 bits, procesador x64 |
| Carpeta de entrada y salida | `C:\viralclip` |

Nota sobre la versión de Windows: la captura adjunta muestra Windows 11 Pro, versión 26100.2937, mientras que `Get-ComputerInfo` en el equipo reportó Windows 10 Pro, build 26300. Ambas fuentes muestran la misma instalación física; el dato visual de la pantalla prevalece para identificar la edición mostrada al usuario.

## Versiones de software

| Componente | Versión comprobada |
| --- | --- |
| Aplicación FastAPI | 2.1 |
| Python | 3.12.10 |
| FastAPI | 0.165.0 |
| Uvicorn | 0.55.0 |
| FFmpeg | 9.1-full_build, Gyan.dev |
| FFprobe | 9.1 |
| Ollama | 0.40.21 |
| Whisper de ejecución | Faster-Whisper 1.2.1 |
| Modelo Whisper predeterminado | `large-v3-turbo` |
| Modelo Ollama editorial | `qwen3:8b` |
| Modelo Ollama de metadatos | `qwen2.5:7b-instruct` |
| PyTorch | 2.11.0+cu128 |
| TorchVision | 0.26.0+cu128 |
| TorchAudio | 2.11.0+cu128 |
| CTranslate2 | 4.9.1 |
| ONNX Runtime | 1.32.0 |
| Ultralytics | 8.4.222 |
| Ultralytics-Thop | 2.2.5 |
| Meta Graph API predeterminada | v27.0 |

FFmpeg fue construido con soporte de NVENC, CUDA, AMF, VAAPI, DXVA, QSV y una amplia colección de códecs. La aplicación selecciona y controla cada etapa y prueba límites de seguridad antes de usar aceleración.

## Paquetes Python principales

Las dependencias de ejecución fijadas están en `requirements.txt`:

| Paquete | Versión |
| --- | --- |
| fastapi | 0.165.0 |
| uvicorn[standard] | 0.55.0 |
| python-multipart | 0.0.34 |
| requests | 2.34.2 |
| numpy | 2.5.5 |
| scipy | 1.18.1 |
| opencv-python | 4.14.0.94 |
| torch | 2.11.0 |
| faster-whisper | 1.2.1 |
| ultralytics | 8.4.222 |

Paquetes adicionales comprobados en el entorno virtual:

| Paquete | Versión |
| --- | --- |
| httpx | 0.29.0 |
| httpx2 | 2.16.2 |
| anthropic | 2.14.0 |
| ctranslate2 | 4.9.1 |
| Jinja2 | 3.1.6 |
| ONNX Runtime | 1.32.0 |
| Pillow | 13.0.0 |
| Pydantic | 2.14.4 |
| Pydantic Core | 2.50.5 |
| Starlette | 1.10.0 |
| colorama | 0.4.6 |

`requirements-dev.txt` incluye `httpx==0.29.0` además de las dependencias principales. `requirements-legacy.txt` contiene `anthropic==2.14.0` para el CLI opcional.

No se debe mezclar el entorno virtual de una worktree secundaria con el entorno principal sin comprobar las rutas. El lanzador puede buscar otro entorno de Git worktree, pero `C:\viralclip` es la carpeta oficial.

## Inicio rápido

### Método recomendado

Desde PowerShell:

```powershell
Set-Location 'C:\viralclip'
.\create_desktop_shortcut.ps1
```

Esto crea `ViralClip Studio.lnk` en el Escritorio. El acceso directo ejecuta `pythonw.exe` y abre el navegador sin dejar una consola visible.

También puede iniciarse desde PowerShell:

```powershell
Set-Location 'C:\viralclip'
.\run_ui.bat
```

El navegador se abre en:

```text
http://127.0.0.1:8000
```

El lanzador:

1. comprueba `venv\Scripts\python.exe`;
2. comprueba `app\api.py`;
3. adquiere el bloqueo `Logs\launcher.lock`;
4. revisa si ya existe una instancia válida;
5. evita ocupar el puerto si otro proceso lo usa;
6. inicia Uvicorn con registros en `Logs\viralclip-launcher.log`;
7. espera hasta 60 segundos;
8. abre el navegador;
9. muestra errores sin consola mediante un cuadro de Windows.

### Modos de inicio

```powershell
.\run_ui.bat --cpu-only
.\run_ui.bat --whisper-gpu
.\run_ui.bat --split-gpu
.\run_ui.bat --auto-gpu
```

| Modo | Whisper | Ollama | NVENC | Seguimiento YOLO |
| --- | --- | --- | --- | --- |
| `--cpu-only` | CPU | CPU | CPU | CPU |
| `--whisper-gpu` | GPU protegida | CPU | CPU | CPU |
| `--split-gpu` | GPU protegida | GPU por etapas | NVENC protegido | CPU |
| `--auto-gpu` | GPU protegida | GPU por etapas | NVENC protegido | GPU cuando sea seguro |

El acceso directo usa las variables normales del lanzador: CPU por defecto, con Whisper, Ollama y NVENC habilitados por la configuración gráfica del proceso según memoria, temperatura y uso. Si ya existe una instancia compatible, el lanzador abre esa instancia y conserva su modo.

### Ollama

El Studio no inicia Ollama por sí solo. Ollama debe ejecutarse antes de analizar el vídeo y debe tener disponibles:

```text
qwen3:8b
qwen2.5:7b-instruct
```

Puede comprobarse desde una terminal:

```powershell
ollama list
```

## Uso completo por secciones

### 1. Crear clips

La pantalla principal permite arrastrar un vídeo o elegirlo desde el equipo.

Opciones disponibles:

- **Dirección editorial**:
  - Equilibrada;
  - Enseñar algo práctico;
  - Contar una historia;
  - Abrir conversación;
  - Combinar ideas, historias y opiniones.
- **Objetivo**: 3, 5 u 8 candidatos.
- **Calidad**: Rápida, Equilibrada o Máxima.

La cantidad solicitada es un objetivo, no una garantía. Puede generarse menos si no hay suficientes frases completas, contexto suficiente o momentos de calidad.

Después de iniciar el trabajo:

1. ViralClip prepara el archivo y registra el trabajo.
2. Extrae audio mono a 16 kHz.
3. Transcribe segmentos con marcas de palabra.
4. Resume los bloques largos en un contexto global.
5. Busca candidatos dentro de ventanas de contenido.
6. Ajusta los límites a frases completas.
7. Descarta solapes y candidatos por debajo de los umbrales.
8. Crea variantes A/B cuando existe una variación válida basada en texto.
9. Deja el trabajo en estado de revisión.

No se genera el MP4 final en esta fase.

### 2. Trabajos

El centro de trabajos muestra:

- nombre del archivo;
- estado;
- progreso;
- errores;
- resultado;
- fecha de creación y actualización;
- opción de reintentar;
- opción de regenerar;
- acceso a la revisión;
- acceso a borradores;
- recuperación de trabajos activos tras reinicios.

Estados principales: en cola, ejecutándose, pendiente de revisión, terminado y con error.

**Reintentar** mantiene el trabajo fallido y vuelve a procesarlo cuando corresponde.

**Regenerar** crea un trabajo nuevo para una revisión nueva y no sobrescribe la exportación anterior.

### 3. Sala de corte

La Sala de corte se abre desde un trabajo pendiente de revisión. Contiene:

| Función | Comportamiento |
| --- | --- |
| Escuchar y ver A/B | Permite reproducir cada propuesta sobre el vídeo original. |
| Usar este corte | Lleva los límites A o B a la edición actual. |
| Inicio exacto | Cambia el segundo inicial. |
| Fin exacto | Cambia el segundo final. |
| Subtítulos editables | Permite cambiar palabras sin cambiar la cantidad de palabras. |
| Previsualización | Crea una representación ligera solo bajo demanda. |
| Guía vertical | Superpone una guía 9:16 y analiza tres instantes para detectar rostros fuera del recorte. |
| Guardar borrador | Persiste selección y ajustes sin iniciar render. |
| Exportar seleccionados | Pone en cola la exportación de candidatos aprobados. |
| Aprobar/rechazar | Decide qué candidatos llegan a la biblioteca. |
| Motivo de rechazo | Permite registrar contexto, gancho, encuadre, subtítulos, interés u otro motivo. |

B solo aparece si existe una alternativa basada en texto real:

- ampliar el cierre con una frase siguiente;
- entrar por la siguiente frase completa;
- no se inventa texto ni se genera una variación sin evidencia.

Cambiar el intervalo también reorganiza el texto automático en esa selección.

### 4. Biblioteca

Cada revisión completada contiene una carpeta dentro de `Exports`. La biblioteca muestra sus archivos MP4, miniaturas e información de publicación.

Desde la biblioteca puede:

- buscar por nombre o clip;
- navegar por páginas;
- reproducir el MP4;
- descargar el archivo;
- ver los metadatos;
- enviar el clip a un perfil de publicación;
- eliminar el MP4 y sus recursos asociados;
- conservar el proyecto si quedan más clips.

No se permite eliminar un clip mientras exista un procesamiento activo o una entrega pendiente.

## Formatos, calidad y encuadre

### Formatos de salida

| Formato | Resolución | Uso recomendado |
| --- | --- | --- |
| Vertical | 1080 × 1920 | TikTok, Reels y Shorts móviles |
| Horizontal | 1920 × 1080 | Vídeos apaisados, entrevistas y demostraciones |
| Ambos | Ambos archivos independientes | Publicar el mismo corte en dos presentaciones |

En modo Ambos se crean dos MP4 con nombres separados y un mismo identificador de clip.

### Calidad de exportación

| Perfil | Preset CPU | CRF CPU | Preset NVENC | CQ NVENC |
| --- | --- | --- | --- | --- |
| Rápida | `ultrafast` | 21 | p3 | 22 |
| Equilibrada | `veryfast` | 19 | p4 | 20 |
| Máxima | `superfast` | 15 | p4 | 17 |

La calidad máxima produce archivos grandes y tarda más. La calidad rápida facilita pruebas y vistas previas, pero no reemplaza el análisis ni implica reducción automática de resolución final.

### Encuadre vertical

| Modo | Comportamiento |
| --- | --- |
| Conservar plano completo | Ajusta y rellena sin recortar toda la imagen. En vertical usa fondo difuminado para llenar el margen. |
| Llenar pantalla | Aumenta la imagen y recorta el centro. Puede quitar personas o texto de los bordes. |
| Automático | Detecta personas y mueve una ventana 9:16 de forma suave. Puede conservar el plano completo si no identifica un sujeto claro. |
| Seguir al hablante | Usa también correlación entre movimiento de boca y energía de audio. Es experimental. |

La cámara automática utiliza:

- YOLO 11 para detecciones;
- ByteTrack para persistencia;
- muestreo reducido cada tres fotogramas;
- ventana vertical aproximada;
- suavizado de 0.9 segundos;
- zona muerta;
- límites de movimiento;
- detección de cambios de plano;
- modelo CPU o GPU según seguridad térmica y de VRAM;
- fallback completo cuando no hay un sujeto dominante claro.

La aplicación no garantiza identidad entre personas ni seguimiento perfecto en escenas rápidas.

### Encadre horizontal

- 1920 × 1080;
- conserva la relación original;
- rellena con bordes negros si no coincide el formato;
- no aplica seguimiento automático de hablante.

## Arquitectura del proyecto

La estructura principal es:

```text
C:\viralclip
├── app\
│   ├── api.py
│   ├── pipeline.py
│   ├── transcribe.py
│   ├── analyze.py
│   ├── editorial.py
│   ├── edit.py
│   ├── subs.py
│   ├── active_speaker.py
│   ├── hardware.py
│   ├── performance.py
│   ├── publishing.py
│   ├── publish.py
│   ├── storage.py
│   ├── config.py
│   ├── benchmark_render.py
│   ├── yolo11n.pt
│   ├── yolo11s.pt
│   ├── test_*.py
│   └── static\
│       ├── index.html
│       ├── styles.css
│       └── app.js
├── Logs\
├── Archive\
├── Incoming\
├── Processing\
├── Transcripts\
├── Clips\
├── Subtitles\
├── Exports\
├── Published\
├── Models\
├── docs\
├── tests\
├── venv\
├── launch_ui.py
├── viralclip.py
├── run_ui.bat
├── run_api.bat
├── run_ui.sh
└── requirements*.txt
```

### Responsabilidades

| Archivo | Responsabilidad |
| --- | --- |
| `app/api.py` | Servidor FastAPI, cola, SQLite, trabajos, revisión, biblioteca y publicación |
| `app/pipeline.py` | Orquesta transcripción, selección y render por revisiones |
| `app/transcribe.py` | Carga audio, ejecuta Whisper y almacena transcripciones |
| `app/analyze.py` | Prompt, caché, ventanas, puntuación y optimización de candidatos |
| `app/editorial.py` | Alternativas A/B, feedback, motivos y guía de recorte |
| `app/edit.py` | Render FFmpeg, composición, encuadre YOLO y NVENC/CPU |
| `app/subs.py` | Generación ASS con palabras resaltadas |
| `app/active_speaker.py` | Heurística experimental de hablante |
| `app/hardware.py` | Telemetría NVIDIA, límites térmicos y VRAM |
| `app/performance.py` | Métricas, aprendizaje y resúmenes de rendimiento |
| `app/publishing.py` | OAuth, cuentas, perfiles, secretos y proveedores |
| `app/publish.py` | Metadatos y extracción de miniaturas |
| `app/storage.py` | Hash SHA-256, escritura JSON atómica y bloqueos |
| `app/config.py` | Carpetas, modelos, dimensiones y perfiles de calidad |
| `launch_ui.py` | Lanzador gráfico, bloqueo de arranque y registro |
| `viralclip.py` | CLI legado independiente, no usado por el Studio |

### Interfaz

La interfaz es HTML, CSS y JavaScript sin framework frontend. Se sirve desde `app/static`. Tiene cuatro zonas principales:

- Crear clips;
- Biblioteca;
- Trabajos;
- Rendimiento.

También incluye el diálogo modal de la Sala de corte y el centro de publicación integrado en Rendimiento.

## Flujo de procesamiento

### Identidad de archivo

Todos los archivos originales se identifican con SHA-256. Esto permite:

- reutilizar transcripciones;
- reutilizar análisis compatibles;
- impedir exportar una revisión con un original cambiado;
- relacionar métricas con el clip;
- evitar duplicar cachés por nombre de archivo.

### Transcripción

`transcribe.py`:

1. calcula el digest del vídeo;
2. convierte el audio a mono 16 kHz mediante FFmpeg;
3. rechaza pistas vacías o sin energía audible;
4. carga Faster-Whisper;
5. usa VAD;
6. obtiene timestamps por palabra;
7. aplica beam size 5;
8. desactiva el contexto previo;
9. guarda los segmentos con su inicio, fin y texto.

El caché depende de:

- versión del formato;
- digest del contenido;
- modelo Whisper;
- revisión del modelo;
- versión de Faster-Whisper;
- parámetros de audio y timestamp.

### Análisis

`analyze.py` usa ventanas de 480 segundos con 90 segundos de solape, salvo cuando el límite de caracteres exige resúmenes adicionales.

El prompt pide:

- planteamiento;
- desenlace o idea completa;
- frases completas;
- un gancho en los primeros tres segundos;
- contexto independiente;
- duración de 30 a 75 segundos;
- hasta cinco clips por selección;
- diez señales editoriales;
- una línea de contexto corta.

Los candidatos se ajustan a límites de segmento y se descartan si:

- no tienen autocontención suficiente;
- están por debajo del umbral 45 como reserva;
- están por debajo de 60 en selección fuerte;
- se solapan excesivamente;
- no terminan en frase completa;
- quedan fuera de 30 a 75 segundos.

La puntuación viral combina diez señales con pesos configurados y multiplica por una medida de autocontención.

### Exportación

El pipeline:

1. verifica que el digest siga coincidiendo;
2. abre la transcripción ligada al análisis;
3. genera ASS;
4. crea una proxy si necesita YOLO;
5. busca personas;
6. calcula la trayectoria de cámara;
7. compone el formato;
8. aplica filtros de audio;
9. codifica con NVENC o CPU;
10. renombra el archivo parcial solo al completarse;
11. genera una miniatura;
12. solicita metadatos locales;
13. escribe JSON de checkpoint;
14. renombra staging a una carpeta definitiva.

El archivo parcial no se considera terminado.

## Optimización y GPU

### Protección térmica y de memoria

El módulo `hardware.py` consulta `nvidia-smi` cada vez que necesita decidir un recurso.

Limitaciones predeterminadas:

| Variable | Umbral |
| --- | --- |
| Temperatura máxima | 80 °C |
| VRAM libre mínima general | 1400 MB |
| Uso máximo antes de usar GPU | 92 % |
| Ollama mínimo de preflight | 6500 MB |
| Whisper mínimo | 4500 MB |
| NVENC mínimo de preflight | 4500 MB |
| Margen Ollama en ejecución | 1500 MB |
| Margen NVENC en ejecución | 256 MB |
| Ollama GPU | 22 capas |

El modo gráfico verifica el estado antes y durante:

- Whisper;
- Ollama;
- NVENC;
- YOLO.

Si el recurso deja el intervalo seguro, Whisper, Ollama, YOLO o el render detienen CUDA y hacen fallback a CPU o finalizan de forma controlada.

### Cachés

Hay cachés para:

- transcripción por hash;
- selección por transcripción, modelo y parámetros;
- vista previa compatible por hash del original;
- vista previa de revisión por configuración exacta;
- archivo parcial y checkpoint de exportación;
- metadatos compartidos entre formatos.

Las vistas previas del navegador mayores de siete días se limpian al iniciar el servidor.

### Optimizaciones de exportación

- uso de proxy reducido para seguir personas;
- YOLO `yolo11n.pt` en CPU;
- YOLO `yolo11s.pt` en GPU;
- muestreo cada tres fotogramas;
- modelo YOLO 640;
- seguimiento ByteTrack persistente;
- interpolación de trayectoria;
- suavizado uniforme;
- zona muerta para evitar microtemblores;
- velocidad máxima de movimiento limitada;
- máximo 30 FPS en la salida;
- codec acelerado mediante NVENC cuando pasa los controles;
- fallback automizado a H.264 CPU;
- archivo parcial más checkpoint;
- lectura atómica de JSON;
- limpieza de temporales.

### Benchmark

`app/benchmark_render.py` permite comparar perfiles de render con el mismo intervalo. Para un benchmark válido debe conservarse:

- el mismo vídeo;
- el mismo inicio y fin;
- el mismo formato;
- el mismo encuadre;
- los mismos subtítulos;
- cambios de calidad aislados.

## Sistema de archivos

### Carpetas oficiales

| Carpeta | Contenido |
| --- | --- |
| `C:\viralclip\Incoming` | Entrada auxiliar para archivos locales |
| `C:\viralclip\Archive` | Copias originales cargadas desde el navegador |
| `C:\viralclip\Processing` | Archivos temporales, proxies y seguimiento |
| `C:\viralclip\Transcripts` | Transcripciones y cachés de análisis |
| `C:\viralclip\Clips` | Área auxiliar de clips |
| `C:\viralclip\Subtitles` | Área auxiliar de subtítulos |
| `C:\viralclip\Exports` | Revisiones exportadas y reportes finales |
| `C:\viralclip\Published` | Área auxiliar de publicación |
| `C:\viralclip\Logs` | SQLite, bloqueos y registros |
| `C:\viralclip\Models\hf` | Caché Hugging Face, si se utiliza |
| `C:\viralclip\Models\ollama` | Modelos localizados o prefijados, si se configura |

`VF_ROOT` cambia la raíz completa de datos. Por seguridad, no se debe iniciar una instancia con una raíz distinta sobre los mismos archivos, ni mover `Logs\viralclip.db` sin mover sus archivos asociados.

### Convenciones de exportación

Cada revisión utiliza:

```text
Exports\<nombre-fuente>-<run_id>\
```

Dentro contiene:

```text
Clip_01\
  nombre_clip01.mp4
  nombre_clip01.jpg
  nombre_clip01.json
  nombre_clip01_horizontal.mp4
  nombre_clip01_horizontal.jpg
  nombre_clip01_horizontal.json
report.json
```

El JSON incluye:

- archivo relativo;
- inicio y fin;
- puntuación;
- contexto;
- identificador estable;
- título;
- descripción;
- hashtags;
- texto de miniatura;
- calidad;
- orientación;
- señales de análisis;
- tiempos de render y metadatos.

## Base de datos SQLite

El archivo oficial es:

```text
C:\viralclip\Logs\viralclip.db
```

Se usa SQLite en modo WAL y con bloqueos exclusivos de proceso.

Tablas principales:

- `jobs`: cola, estado, análisis, borrador y decisiones;
- `clip_performance`: medición vigente por plataforma;
- `performance_snapshots`: historial por fecha;
- `publishing_config`: credenciales de desarrollador;
- `publishing_accounts`: cuentas conectadas;
- `publishing_profiles`: perfiles de nicho;
- `publishing_profile_accounts`: asignación exacta cuenta-plataforma;
- `publishing_oauth_states`: estado y PKCE temporal;
- `publishing_jobs`: entregas, estado remoto y recuperación;
- tablas de migración conservadas temporalmente según la versión.

El bloqueo `Logs\viralclip.lock` impide que dos instancias recuperen trabajos.

`Logs\launcher.lock` protege el arranque del lanzador.

Las credenciales se almacenan como JSON cifrado con DPAPI. La base no debe considerarse exportable a otro usuario o equipo.

## API local

ViralClip FastAPI ofrece una API interna que no forma parte de una API pública.

### Salud y estado

- `GET /api/health`
- `GET /api/status`

`/api/health` devuelve workspace y servicio.

`/api/status` devuelve GPU, CUDA, Ollama, modelos disponibles, temperatura, memoria libre, modo GPU y longitud de cola.

### Procesamiento

- `POST /api/process`
- `POST /api/upload`
- `GET /api/jobs`
- `GET /api/jobs/{jid}`
- `POST /api/jobs/{jid}/retry`

### Revisión

- `GET /api/jobs/{jid}/review`
- `PUT /api/jobs/{jid}/review/draft`
- `POST /api/jobs/{jid}/review/preview`
- `POST /api/jobs/{jid}/review`
- `GET /api/jobs/{jid}/preview`
- `GET /api/jobs/{jid}/review/framing`

### Biblioteca

- `GET /api/library`
- `DELETE /api/library/{project}/{filename}`
- `GET /api/media/{project}/{filename}`

### Rendimiento

- `GET /api/performance`
- `GET /api/performance/template`
- `POST /api/performance`
- `POST /api/performance/import`

### Publicación

- `GET /api/publishing`
- `GET /api/publishing/jobs`
- `POST /api/publishing/profiles`
- `PUT /api/publishing/profiles/{profile_id}`
- `DELETE /api/publishing/profiles/{profile_id}`
- `PATCH /api/publishing/accounts/{connection_id}`
- `DELETE /api/publishing/accounts/{connection_id}`
- `PUT /api/publishing/config/{platform}`
- `DELETE /api/publishing/config/{platform}`
- `GET /api/publishing/oauth/{platform}/start`
- `GET /api/publishing/oauth/{platform}/callback`
- `POST /api/publishing/jobs/{job_id}/reconcile`
- `POST /api/publishing/jobs/{job_id}/close-unconfirmed`
- `POST /api/publishing/publish`

Meta también expone:

- `GET /api/publishing/instagram/webhook`
- `POST /api/publishing/instagram/webhook`

La OpenAPI generada puede inspeccionarse en:

```text
http://127.0.0.1:8000/docs
```

## Rendimiento y aprendizaje editorial

La sección Rendimiento tiene tres fuentes:

### Decisiones del usuario

ViralClip registra:

- ampliar cierre;
- entrar más directo;
- conservar plano completo;
- aceptación o rechazo;
- motivo de calidad;
- tiempo hasta aprobación.

Las preferencias solo aparecen después de evidencia suficiente. No reentrenan ni sustituyen a Ollama. El sistema usa ajustes acotados sobre candidatos existentes.

### Motivos de revisión

Los motivos posibles son:

- contexto;
- gancho tardío;
- encuadre;
- subtítulos o transcripción;
- momento poco interesante;
- otro motivo.

El resumen muestra candidatos revisados, aceptados y porcentaje de aceptación.

### Métricas públicas

Puede registrarse manualmente o mediante CSV:

| Campo | Uso |
| --- | --- |
| `project` | Identificador del proyecto |
| `clip_file` | Ruta relativa del MP4 |
| `clip_id` | Identificador estable del clip |
| `platform` | Plataforma |
| `measured_on` | Fecha `YYYY-MM-DD` |
| `views` | Visitas |
| `likes` | Likes |
| `comments` | Comentarios |
| `shares` | Compartidos |
| `saves` | Guardados |
| `average_watch_seconds` | Promedio opcional de segundos vistos |

Importar la misma fecha actualiza la medición de esa fecha. Las mediciones antiguas no sustituyen mediciones posteriores. Las comparaciones consideran plataforma y antigüedad cuando existen datos comparables.

## Publicación en redes

El sistema admite YouTube, TikTok e Instagram.

### Perfiles de nicho

Un perfil guarda:

- nombre;
- cuenta exacta por plataforma;
- identidad seleccionada al aprobar la publicación.

Cambiar un perfil después de aprobar una publicación no redirige la entrega ya aprobada.

Las cuentas no se pueden desconectar si están asignadas a perfiles o si tienen entregas pendientes.

### Confirmación explícita

Cada publicación requiere:

- perfil;
- clip;
- plataforma;
- título;
- descripción;
- cuenta;
- privacidad;
- confirmación explícita.

No existe publicación automática ni programada.

### Estado de entregas

Los estados incluyen:

- en cola;
- subiendo;
- incierto;
- interrumpido;
- completado;
- error;
- cerrado manualmente.

YouTube puede reanudar una sesión remota resumible si sigue válida.

TikTok e Instagram permiten reconciliar el estado sin repetir automáticamente el MP4.

## Instagram mediante Meta

Instagram utiliza Facebook Login for Business y una cuenta profesional vinculada a una página de Facebook.

Configuración necesaria:

- App ID;
- App Secret;
- Configuration ID;
- permisos para páginas y cuenta profesional;
- Graph API;
- URL pública HTTPS;
- token de verificación opcional del webhook.

El Studio principal sigue en `8000`. El callback Meta usa un servicio lateral en `8001`.

En el puerto 8001 se permiten únicamente el callback y el webhook de Meta.

### Iniciar el túnel

```powershell
cloudflared tunnel --url http://127.0.0.1:8001
```

Copie la URL HTTPS devuelta.

### Iniciar el callback de Meta

```powershell
Set-Location 'C:\viralclip'
$env:VF_ROOT = 'C:\viralclip'
$env:VIRALCLIP_PUBLIC_BASE_URL = 'https://TU-DIRECCION-PUBLICA'
& 'C:\viralclip\venv\Scripts\python.exe' -m uvicorn api:tunnel_app --app-dir app --host 127.0.0.1 --port 8001
```

En Meta registre:

```text
https://TU-DIRECCION-PUBLICA/api/publishing/oauth/instagram/callback
```

Para el webhook:

```text
https://TU-DIRECCION-PUBLICA/api/publishing/instagram/webhook
```

Configure en el proceso:

```powershell
$env:VIRALCLIP_META_WEBHOOK_VERIFY_TOKEN = 'UN-TOKEN-LARGO-Y-UNICO'
```

El callback debe usar el mismo `VF_ROOT` que el estudio para compartir la base de datos.

Nunca apunte el túnel a `8000`.

## Recuperación de errores y trabajos

Al iniciar el servidor:

- vuelve a poner en cola trabajos que estaban en ejecución;
- conserva análisis ya almacenados;
- reutiliza transcripciones;
- reutiliza MP4 ya completos;
- puede recuperar entregas publicadas.

La recuperación no sobrescribe revisiones comprometidas ni reemplaza borradores ya guardados.

Una exportación fallida puede conservar:

- análisis;
- borrador;
- transcripción;
- archivos completados;
- checkpoints parciales.

Cuando falla solo la miniatura o los metadatos, el MP4 puede seguir disponible.

Una entrega fallida no debe asumirse como fallida o completada sin verificar el proveedor.

## Instalación y ejecución manual

### Requisitos

- Windows 10/11 de 64 bits;
- Python 3.12;
- entorno virtual `C:\viralclip\venv`;
- FFmpeg en `PATH`;
- FFprobe en `PATH`;
- Ollama;
- modelos indicados;
- suficiente espacio libre en disco;
- GPU NVIDIA opcional para aceleración.

### Entorno virtual

```powershell
Set-Location 'C:\viralclip'
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install --upgrade pip
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

Para herramientas de desarrollo:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

### Ejecución directa

```powershell
Set-Location 'C:\viralclip\app'
& 'C:\viralclip\venv\Scripts\python.exe' -m uvicorn api:app --host 127.0.0.1 --port 8000
```

También existe `run_api.bat`.

### Ejecución Linux o Bash

`run_ui.sh` acepta los mismos modos GPU y espera `venv/Scripts/python.exe`, por lo que está previsto para entornos compatibles con esa estructura de Python y rutas de Windows.

## Variables de entorno

| Variable | Uso |
| --- | --- |
| `VF_ROOT` | Raíz de datos |
| `VF_PYTHON` | Ruta alternativa de Python |
| `VF_CPU_ONLY` | Desactiva el uso automático de GPU |
| `VF_WHISPER_GPU` | Habilita Whisper CUDA |
| `VF_OLLAMA_GPU` | Habilita Ollama CUDA |
| `VF_NVENC_GPU` | Habilita NVENC |
| `VF_WHISPER_MODEL` | Modelo Whisper, predeterminado `large-v3-turbo` |
| `VF_WHISPER_REVISION` | Revisión específica opcional |
| `VF_LLM_MODEL` | Modelo Ollama editorial |
| `VF_META_MODEL` | Modelo Ollama de metadatos |
| `VF_OLLAMA_URL` | URL de Ollama |
| `VF_OLLAMA_REVISION` | Revisión incluida en caché |
| `VF_YOLO_MODELS` | Carpeta con `yolo11n.pt` y `yolo11s.pt` |
| `VF_MAX_UPLOAD_BYTES` | Límite de carga, 10 GiB por defecto |
| `VIRALCLIP_PUBLIC_BASE_URL` | URL pública HTTPS para Meta |
| `VIRALCLIP_META_WEBHOOK_VERIFY_TOKEN` | Token de verificación del webhook |

Ejemplo:

```powershell
$env:VF_ROOT = 'C:\viralclip'
$env:VF_CPU_ONLY = '0'
$env:VF_WHISPER_GPU = '1'
$env:VF_OLLAMA_GPU = '1'
$env:VF_NVENC_GPU = '1'
```

`VF_ROOT` debe señalar una ubicación que el usuario pueda leer y escribir. Los lanzadores deben compartir la misma raíz.

## Pruebas y validación

El proyecto contiene pruebas `unittest` dentro de `app`:

```text
test_analysis_cache.py
test_framing.py
test_hardware.py
test_performance.py
test_publishing.py
test_workflow.py
```

Ejecutar todas las pruebas:

```powershell
Set-Location 'C:\viralclip\app'
& 'C:\viralclip\venv\Scripts\python.exe' -m unittest discover -s . -p 'test_*.py' -v
```

Resultado comprobado en el equipo:

```text
Ran 107 tests
OK
```

Las pruebas cubren:

- caché de transcripción y análisis;
- cachés distintas por GPU;
- cacheado parcial ante fallos;
- validación de timestamps;
- límites de calidad;
- optimización de solapes;
- direcciones editoriales;
- borradores y revisiones;
- exportación vertical y horizontal;
- fallback y recuperación;
- telemetría GPU;
- límites Whisper, Ollama y NVENC;
- suavizado de cámara;
- fallback de plano completo;
- velocidad de paneo;
- métricas y aprendizaje;
- CSV;
- doble aprobación;
- perfiles de nicho;
- identidad exacta de cuentas;
- secretos DPAPI;
- OAuth y PKCE;
- estado de Instagram;
- chunks TikTok;
- uploads de YouTube;
- webhook Meta;
- seguridad de origen;
- límites de carga.

Las pruebas no realizan publicaciones reales en redes ni verifican precisión viral con un conjunto masivo de vídeos.

## Limitaciones conocidas

- no hay garantía de que un clip sea viral;
- Ollama puede omitir candidatos o fallar por tiempo;
- el número solicitado puede no alcanzarse;
- Whisper depende del idioma y de la calidad del audio;
- música o ruido sin voz pueden producir trabajos sin candidatos;
- el seguimiento YOLO puede fallar con escenas rápidas;
- el seguimiento del hablante es experimental;
- el seguimiento no identifica personas por nombre;
- la versión de Windows puede mostrar una compilación distinta según la herramienta usada;
- el modelado de viralidad no reemplaza pruebas reales con audiencia;
- las métricas importadas son solamente tan precisas como las cifras manuales;
- YouTube, TikTok e Instagram pueden cambiar criterios y permisos;
- Meta requiere una cuenta profesional y configuración de desarrollador válida;
- una publicación incierta debe reconciliarse;
- los modelos locales consumen disco y memoria;
- una exportación de alta calidad puede tardar mucho;
- el CLI legado puede enviar texto a Anthropic;
- un vídeo antiguo puede haber llevado metadatos de rotación incorrectos;
- los archivos antiguos no se corrigen automáticamente;
- las nuevas exportaciones crean revisiones nuevas.

## Solución de problemas

| Problema | Comprobación |
| --- | --- |
| No abre el acceso directo | Comprueba `C:\viralclip\venv\Scripts\pythonw.exe` y vuelve a ejecutar `create_desktop_shortcut.ps1`. |
| La aplicación no inicia | Lee `C:\viralclip\Logs\viralclip-launcher.log`. |
| El puerto está ocupado | Busca otra instancia en ejecución y ciérrala antes de iniciar. |
| La biblioteca está vacía | Comprueba `GET /api/health`; `workspace` debe ser `C:\viralclip`. |
| Ollama no conectado | Ejecuta Ollama y comprueba los modelos con `ollama list`. |
| Falta voz transcribible | Comprueba que el audio tenga diálogo, no solo música o ruido. |
| Whisper falla en GPU | Usa `.\run_ui.bat --cpu-only`. |
| Ollama falla en GPU | La aplicación reintenta en CPU cuando recibe errores específicos. |
| El render falla | Prueba calidad Rápida y revisa espacio libre. |
| NVENC falla | Usa CPU o `--cpu-only`. |
| El vídeo no se reproduce | Usa `Usar vista previa compatible` en la Sala de corte. |
| El preview tarda | Es una vista ligera y puede tardarse en renderizar según el clip. |
| El MP4 antiguo aparece deformado | Crea una nueva revisión o regeneración y elige el formato correcto. |
| `run_ui.bat` no reconoce argumentos | Usa solo `--cpu-only`, `--whisper-gpu`, `--split-gpu` o `--auto-gpu`. |
| Meta no devuelve al navegador | Comprueba el túnel HTTPS, el callback 8001 y `VIRALCLIP_PUBLIC_BASE_URL`. |
| La cuenta se rechaza | Revisa permisos, página vinculada, cuenta profesional y Graph API. |
| Una publicación está incierta | Usa Verificar estado o reconciliación antes de volver a subir. |
| La base no reconoce credenciales | DPAPI está ligado al usuario y equipo; no copie la base como respaldo portátil de secretos. |

## Comandos rápidos

```powershell
# Acceso directo
Set-Location 'C:\viralclip'
.\create_desktop_shortcut.ps1

# Iniciar en CPU
.\run_ui.bat --cpu-only

# Iniciar Whisper en GPU
.\run_ui.bat --whisper-gpu

# Iniciar etapas GPU protegidas
.\run_ui.bat --split-gpu

# Iniciar modo GPU automático
.\run_ui.bat --auto-gpu

# Ver estado local
Invoke-RestMethod 'http://127.0.0.1:8000/api/status'

# Ejecutar pruebas
Set-Location 'C:\viralclip\app'
& 'C:\viralclip\venv\Scripts\python.exe' -m unittest discover -s . -p 'test_*.py' -v

# Ver log del lanzador
Get-Content 'C:\viralclip\Logs\viralclip-launcher.log' -Tail 100
```

## Rights Manager

ViralClip incluye una primera implementación local de gestión de derechos audiovisuales. El módulo no sustituye la revisión jurídica y no convierte una declaración pública en una autorización comercial.

- Creadores, representantes, titulares de derechos, assets y autorizaciones.
- Estados: `DRAFT`, `PENDING_REVIEW`, `ACTIVE`, `REJECTED`, `SUSPENDED`, `EXPIRED`, `REVOKED` y `DISPUTED`.
- Evidencias almacenadas fuera de `app/static`, en `C:\viralclip\Rights\Evidence`, con identificadores aleatorios y hash SHA-256.
- Carga visual por arrastre o selector, con progreso, firma de archivo y revisión de evidencias.
- Asistente de autorización de 11 pasos con borradores recuperables.
- Representantes diferenciados por identidad comprobada y facultades verificadas.
- Renovación mediante nuevas versiones; los clips conservan la versión histórica.
- Evidencias aceptadas no pueden borrarse ni rechazarse silenciosamente mediante la aplicación.
- Motor central `RightsPolicyService` para plataforma, acción, territorio, vigencia, contexto comercial, evidencia y representante.
- Vinculación de clips con el asset y la versión de autorización utilizada.
- Bloqueo de publicación desde el endpoint y una nueva comprobación antes del envío al trabajador.
- Migración SQLite incremental e idempotente con copia `viralclip.rights-backup.sqlite`.

El panel está disponible en la sección `Rights Manager`. Los datos sensibles deben gestionarse por operadores locales autorizados y las autorizaciones comerciales deben contar con revisión humana y evidencia verificada.

APIs principales:

- `GET /api/rights/dashboard`
- `GET|POST /api/rights/creators`
- `GET|POST /api/rights/representatives`
- `GET|POST /api/rights/holders`
- `GET|POST /api/rights/assets`
- `GET|POST /api/rights/grants`
- `POST /api/rights/grants/{id}/submit|approve|reject|suspend|revoke`
- `PUT /api/rights/grants/{id}/renew`
- `PUT|GET /api/rights/drafts/{id}`
- `GET|POST /api/rights/grants/{id}/evidence`
- `GET /api/rights/evidence/{id}`
- `POST /api/rights/evidence/{id}/review`
- `POST /api/rights/representatives/{id}/verify`
- `POST /api/rights/evaluate`
- `GET /api/rights/audit`

Para probar el módulo sobre datos temporales:

```powershell
Set-Location 'C:\viralclip\app'
& 'C:\viralclip\venv\Scripts\python.exe' -m unittest test_rights.py -v
```

### Operación diaria de derechos

1. Registra el creador y el titular.
2. Registra al representante y adjunta una evidencia aceptada.
3. Comprueba identidad y alcance antes de marcarlo como autorizado.
4. Usa el asistente de 11 pasos y selecciona asset, plataformas, acciones y contexto comercial.
5. Crea el borrador y carga evidencias desde la ficha de la autorización.
6. Revisa cada documento y acepta o rechaza su verificación.
7. Envía la autorización a revisión y aprueba únicamente si existe evidencia verificada.
8. Asocia el asset y procesa la transmisión normalmente.
9. Publica o entrega únicamente después de una nueva evaluación del motor.
10. Renueva creando una versión nueva; no sobrescribas la versión histórica.
11. Revoca para bloquear nuevas operaciones comerciales y conserva la auditoría.

### Restauración

- Antes de cada migración Rights Manager crea `C:\viralclip\Logs\viralclip.rights-backup.sqlite`.
- Detén ViralClip antes de copiar o restaurar la base.
- Copia la base original a una ruta segura y restaura mediante el mecanismo de archivos local:

```powershell
Copy-Item 'C:\viralclip\Logs\viralclip.rights-backup.sqlite' 'C:\viralclip\Logs\viralclip.db' -Force
.\run_ui.bat
```

## ViralClip Agency

Documentación operativa de piloto:

- [PILOT_RUNBOOK.md](PILOT_RUNBOOK.md)
- [PILOT_READINESS_REPORT.md](PILOT_READINESS_REPORT.md)

ViralClip Agency administra la operación comercial local sobre los módulos audiovisuales y de derechos existentes.

### CRM y comercial

- Clientes, contactos y relaciones con creadores de Rights Manager.
- Servicios y paquetes configurables.
- Cotizaciones calculadas con importes enteros en unidades menores.
- Descuentos, acuerdos comerciales y proyectos independientes.
- Estados comerciales y archivado lógico.

### Operación

- Proyectos, tareas y lotes de producción vinculados a jobs y assets existentes.
- Entregables asociados a clips, assets, grants y versiones históricas.
- Aprobaciones internas y del cliente.
- Destinos de publicación para cuentas del creador o de la agencia.
- Planes de publicación revalidados mediante `RightsPolicyService`.

### Finanzas

- Pagos, periodos de facturación y asignaciones.
- Gastos directos por proyecto.
- Margen operativo calculado a partir de pagos registrados menos gastos.
- Referencias de transacción protegidas contra duplicados.
- Importes en unidades menores; no se usan valores monetarios flotantes.

### API principal

- `GET /api/agency/dashboard`
- `GET|POST /api/agency/clients`
- `POST /api/agency/contacts`
- `POST /api/agency/client-creators`
- `GET|POST /api/agency/services`
- `GET|POST /api/agency/service-packages`
- `GET|POST /api/agency/quotes`
- `POST /api/agency/quotes/{id}/accept`
- `GET|POST /api/agency/engagements`
- `GET|POST /api/agency/projects`
- `PUT /api/agency/projects/{id}/status`
- `GET|POST /api/agency/tasks`
- `GET|POST /api/agency/batches`
- `GET|POST /api/agency/deliverables`
- `PUT /api/agency/deliverables/{id}/status`
- `POST /api/agency/publication-targets`
- `POST /api/agency/posting-plans`
- `GET|POST /api/agency/payments`
- `GET|POST /api/agency/expenses`
- `POST /api/agency/billing-periods`
- `POST /api/agency/payment-allocations`
- `GET /api/agency/finance/summary`
- `GET /api/agency/audit`
- `POST /api/agency/simulation/run`

La interfaz está disponible en la sección principal `Agency`.

### Operación visual completada de la Fase 3.1

- Cotizaciones con selección de cliente, servicio, conceptos, cantidades, descuentos y validez.
- Aceptación automática de cotización que crea o vincula un acuerdo comercial.
- Proyectos con cliente, acuerdo, fecha límite y presupuesto.
- Creación de lotes vinculados a proyectos y jobs existentes.
- Apertura directa de la Sala de corte desde un lote.
- Bandeja de entregables con revisión interna, envío al cliente y aprobación/rechazo manual.
- Controles de publicación por cuenta del creador o cuenta de agencia.
- Revalidación central de derechos antes de iniciar un plan de publicación.
- Integración de planes Agency con el flujo de publicación OAuth existente.

Las publicaciones reales no se consideran probadas por las pruebas unitarias; requieren cuentas, permisos y confirmación del proveedor autorizados.

### Backup de Agency

La migración V3 crea automáticamente `C:\viralclip\Logs\viralclip.agency-backup.sqlite`.

```powershell
# Detener la aplicación antes de restaurar manualmente
Copy-Item 'C:\viralclip\Logs\viralclip.agency-backup.sqlite' 'C:\viralclip\Logs\viralclip.db' -Force
.\run_ui.bat
```

## Versión y alcance de esta guía

Esta guía describe la implementación encontrada en `C:\viralclip`, incluyendo:

- FastAPI 2.1;
- Python 3.12.10;
- Windows 11 Pro mostrado en la captura;
- AMD Ryzen 7 8700F;
- 32 GB de RAM;
- NVIDIA RTX 5060 con 8 GB;
- SSD Kingston de 1 TB;
- 107 pruebas locales ejecutadas correctamente;
- funcionamiento local en el puerto 8000;
- publicación opcional a YouTube, TikTok e Instagram.
