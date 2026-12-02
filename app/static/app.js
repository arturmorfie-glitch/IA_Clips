const state = { file: null, performanceRecords: [] };

function toast(message) {
  const element = document.getElementById("toast");
  element.textContent = message;
  element.classList.add("show");
  setTimeout(() => element.classList.remove("show"), 2800);
}

function formatBytes(bytes) {
  if (!bytes) return "0 MB";
  return `${(bytes / 1024 / 1024).toFixed(bytes < 10485760 ? 1 : 0)} MB`;
}

function formatDuration(seconds) {
  const minutes = Math.floor((seconds || 0) / 60);
  const remainder = Math.round((seconds || 0) % 60);
  return minutes ? `${minutes} min ${remainder} s` : `${remainder} s`;
}

function selectFile(file) {
  if (!file || !file.type.startsWith("video/")) {
    toast("Selecciona un archivo de vídeo válido");
    return;
  }
  state.file = file;
  document.getElementById("fileName").textContent = file.name;
  document.getElementById("fileSize").textContent = formatBytes(file.size);
  document.querySelector(".file-type").textContent = file.name.split(".").pop().toUpperCase();
  document.getElementById("fileChip").classList.remove("hidden");
  document.querySelector(".upload-card").classList.add("has-file");
  document.getElementById("generateButton").disabled = false;
}

function clearFile() {
  state.file = null;
  document.getElementById("fileInput").value = "";
  document.getElementById("fileChip").classList.add("hidden");
  document.querySelector(".upload-card").classList.remove("has-file");
  document.getElementById("generateButton").disabled = true;
}

async function loadStatus() {
  try {
    const response = await fetch("/api/status");
    const status = await response.json();
    document.getElementById("gpuName").textContent = status.gpu || "CPU · sin GPU CUDA";
    const gpuDetail = status.gpu_temperature == null
      ? "telemetría no disponible · CPU por seguridad"
      : `${status.gpu_temperature}°C · ${(status.gpu_memory_free / 1024).toFixed(1)} GB libres`;
    const gpuStages = [
      status.whisper_gpu_enabled && ["Whisper", status.whisper_gpu_safe],
      status.ollama_gpu_enabled && ["Ollama", status.ollama_gpu_safe],
      status.nvenc_gpu_enabled && ["NVENC", status.nvenc_gpu_safe],
    ].filter(Boolean);
    const gpuStagesSafe = gpuStages.every(([, safe]) => safe);
    const gpuSafety = gpuStages.length
      ? gpuStagesSafe
        ? `${gpuStages.map(([name]) => name).join(" · ")} por etapas`
        : "Protección activa · una o más etapas usarán CPU"
      : status.gpu_mode === "CPU-only"
        ? "CPU-only activado"
        : status.gpu_safe ? "GPU en rango" : "protección activa";
    const ollamaDetail = status.ollama
      ? `Ollama · ${status.models.length} modelo${status.models.length === 1 ? "" : "s"}`
      : "Ollama · desconectado";
    document.getElementById("ollamaStatus").textContent = `${gpuSafety} · ${gpuDetail} · ${ollamaDetail}`;
    document.querySelector(".pulse").classList.toggle("warning", gpuStages.length
      ? !gpuStagesSafe : !status.gpu_safe);
  } catch {
    document.getElementById("gpuName").textContent = "API desconectada";
  }
}

async function loadJobs() {
  const response = await fetch("/api/jobs");
  const jobs = await response.json();
  const recent = document.getElementById("recentJobs");
  const list = document.getElementById("jobsList");
  if (!jobs.length) {
    recent.innerHTML = '<div class="empty-state"><span>◇</span><p>Los nuevos trabajos aparecerán aquí.</p></div>';
    list.innerHTML = '<div class="empty-state large"><span>◷</span><p>No hay trabajos registrados.</p></div>';
    return;
  }
  const rows = jobs.map(job => `
    <div class="job-row ${job.status === "running" ? "is-running" : ""}">
      <span class="job-state ${job.status}">${job.status}</span>
      <div class="job-main">
        <strong>${escapeHtml(job.filename)}</strong>
        <small>${escapeHtml(job.progress)} · ${job.created_at}</small>
        ${job.result?.selection_note ? `<small class="selection-note">${escapeHtml(job.result.selection_note)}</small>` : ""}
        ${job.status === "running" ? '<div class="progress-track"><div class="progress-bar"></div></div>' : ""}
      </div>
      <div class="job-action">
        ${job.status === "done" ? `<small>${job.result?.clips ?? "—"}${(job.result?.requested_clips ?? job.clip_count) ? ` de ${job.result?.requested_clips ?? job.clip_count}` : ""} clips</small>` : ""}
        ${job.status === "error" ? `<button class="retry-button" data-retry="${job.id}">Reintentar</button>` : ""}
        ${job.status === "done" && job.result?.clips < (job.result?.requested_clips ?? job.clip_count) ? `<button class="retry-button" data-retry="${job.id}">Regenerar</button>` : ""}
      </div>
    </div>`).join("");
  recent.innerHTML = rows;
  list.innerHTML = rows;
  document.querySelectorAll("[data-retry]").forEach(button => button.addEventListener("click", async () => {
    const idleText = button.textContent;
    button.disabled = true;
    button.textContent = "Procesando...";
    try {
      const response = await fetch(`/api/jobs/${button.dataset.retry}/retry`, { method: "POST" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "No fue posible reintentar");
      toast(`Nuevo trabajo iniciado · ${data.job}`);
      await loadJobs();
    } catch (error) {
      toast(error.message);
      button.disabled = false;
      button.textContent = idleText;
    }
  }));
}

async function loadLibrary() {
  const response = await fetch("/api/library");
  const projects = (await response.json()).filter(project => project.clips.length);
  const clips = projects.flatMap(project => project.clips.map(clip => ({ ...clip, project: project.project })));
  document.getElementById("clipCounter").textContent = `${clips.length} clip${clips.length === 1 ? "" : "s"}`;
  const grid = document.getElementById("libraryGrid");
  if (!clips.length) {
    grid.innerHTML = '<div class="empty-state large"><span>▦</span><p>Aún no hay clips exportados.</p></div>';
    return;
  }
  grid.innerHTML = projects.map(project => {
    const stages = project.stage_seconds || {};
    const timing = Object.keys(stages).length
      ? ` · Transcripción ${formatDuration(stages.transcription)} · Análisis ${formatDuration(stages.analysis)} · Render ${formatDuration(stages.rendering)} · Metadatos ${formatDuration(stages.metadata)}`
      : "";
    return `
      <section class="project-group">
        <div class="project-heading">
          <div><p class="eyebrow">VÍDEO DE ORIGEN</p><h3>${escapeHtml(project.source_filename || project.project)}</h3></div>
          <small>${project.clips.length}${project.requested_clips ? ` de ${project.requested_clips}` : ""} clips · ${formatDuration(project.seconds)}${timing}</small>
        </div>
        ${project.selection_note ? `<p class="selection-note">${escapeHtml(project.selection_note)}</p>` : ""}
        <div class="project-clips">${project.clips.map(clip => `
          <article class="clip-card">
            ${clip.thumbnail_url ? `<img src="${clip.thumbnail_url}" alt="">` : ""}
            <div class="clip-info">
              <strong>${escapeHtml(clip.title || clip.file)}</strong>
              ${clip.context ? `<p class="clip-context"><span>Contexto</span>${escapeHtml(clip.context)}</p>` : ""}
              ${clip.description ? `<p>${escapeHtml(clip.description)}</p>` : ""}
              <div class="clip-actions">
                <a href="${clip.video_url}" target="_blank" rel="noopener">Ver clip</a>
                <a href="${clip.video_url}" download>Descargar</a>
                ${clip.file ? `<button class="delete-button" data-delete-project="${escapeHtml(project.project)}" data-delete-file="${escapeHtml(clip.file)}" data-delete-title="${escapeHtml(clip.title || clip.file)}">Eliminar</button>` : ""}
              </div>
            </div>
          </article>`).join("")}</div>
      </section>`;
  }).join("");
  grid.querySelectorAll("[data-delete-file]").forEach(button => button.addEventListener("click", async () => {
    const title = button.dataset.deleteTitle;
    if (!window.confirm(`¿Eliminar "${title}" y sus archivos generados? El vídeo original y los demás clips se conservarán.`)) return;

    button.disabled = true;
    button.textContent = "Eliminando...";
    try {
      const project = encodeURIComponent(button.dataset.deleteProject);
      const filename = button.dataset.deleteFile.split("/").map(encodeURIComponent).join("/");
      const response = await fetch(`/api/library/${project}/${filename}`, { method: "DELETE" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "No se pudo eliminar el clip");
      toast("Clip eliminado; el vídeo original se conservó");
      await loadLibrary();
    } catch (error) {
      toast(error.message);
      button.disabled = false;
      button.textContent = "Eliminar";
    }
  }));
}

function formatMetric(value) {
  return new Intl.NumberFormat("es-MX", { maximumFractionDigits: 1 }).format(value);
}

function formatDate(value) {
  const [year, month, day] = String(value || "").split("-");
  return year && month && day ? `${day}/${month}/${year}` : "—";
}

function performanceClipKey(project, clipFile, clipId) {
  return JSON.stringify([project, clipFile, clipId]);
}

function todayLocalDate() {
  const value = new Date();
  return [
    value.getFullYear(),
    String(value.getMonth() + 1).padStart(2, "0"),
    String(value.getDate()).padStart(2, "0"),
  ].join("-");
}

function responseError(data, fallback) {
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail)) return data.detail.map(item => item.msg).join(". ");
  return fallback;
}

function renderPerformanceInsights(insights) {
  const container = document.getElementById("performanceInsights");
  container.replaceChildren();
  if (!insights.length) return;

  insights.forEach(insight => {
    const card = document.createElement("article");
    card.className = "insight-card";
    const title = document.createElement("strong");
    title.textContent = `Señal a observar: ${insight.label}`;
    const detail = document.createElement("p");
    detail.textContent = `Retención media: ${formatMetric(insight.higher_retention_pct)}% en clips con puntuación alta y ${formatMetric(insight.lower_retention_pct)}% en clips con puntuación más baja.`;
    const sample = document.createElement("small");
    sample.textContent = `${insight.higher_sample} vs. ${insight.lower_sample} clips · relación descriptiva, no causal`;
    card.append(title, detail, sample);
    container.append(card);
  });
}

function renderPerformanceRecords(records) {
  const container = document.getElementById("performanceRecords");
  container.replaceChildren();
  if (!records.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    const icon = document.createElement("span");
    icon.textContent = "◇";
    const text = document.createElement("p");
    text.textContent = "Aún no registras resultados publicados.";
    empty.append(icon, text);
    container.append(empty);
    return;
  }

  records.forEach(record => {
    const row = document.createElement("article");
    row.className = "performance-record";
    const main = document.createElement("div");
    main.className = "performance-record-main";
    const title = document.createElement("strong");
    title.textContent = record.title;
    const date = document.createElement("small");
    date.textContent = `${record.platform_label} · ${formatDate(record.measured_on)}`;
    main.append(title, date);
    row.append(main);

    [
      ["REPRODUCCIONES", formatMetric(record.views)],
      ["RETENCIÓN", record.retention_pct == null ? "—" : `${formatMetric(record.retention_pct)}%`],
      ["INTERACCIÓN", record.engagement_pct == null ? "—" : `${formatMetric(record.engagement_pct)}%`],
      ["DURACIÓN", record.duration_seconds == null ? "—" : `${formatMetric(record.duration_seconds)} s`],
    ].forEach(([label, value]) => {
      const metric = document.createElement("div");
      metric.className = "performance-record-metric";
      const metricLabel = document.createElement("span");
      metricLabel.textContent = label;
      const metricValue = document.createElement("strong");
      metricValue.textContent = value;
      metric.append(metricLabel, metricValue);
      row.append(metric);
    });
    container.append(row);
  });
}

async function loadPerformance() {
  try {
    const response = await fetch("/api/performance");
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudieron cargar las métricas"));

    const summary = data.summary;
    document.getElementById("performanceViews").textContent = formatMetric(summary.views);
    document.getElementById("performanceRetention").textContent =
      summary.average_retention_pct == null ? "—" : `${formatMetric(summary.average_retention_pct)}%`;
    document.getElementById("performanceEngagement").textContent =
      summary.engagement_pct == null ? "—" : `${formatMetric(summary.engagement_pct)}%`;
    document.getElementById("performanceTracked").textContent = formatMetric(summary.tracked_clips);
    const observationLabel = summary.observations === 1 ? "medición" : "mediciones";
    document.getElementById("performanceObservations").textContent =
      `${formatMetric(summary.observations)} ${observationLabel} · ${formatMetric(summary.platforms)} plataforma${summary.platforms === 1 ? "" : "s"}`;
    document.getElementById("performanceInsightNote").textContent = summary.insight_note;
    renderPerformanceInsights(summary.insights);
    renderPerformanceRecords(data.records);
    state.performanceRecords = data.records;

    const select = document.getElementById("performanceClip");
    const selected = select.selectedOptions[0];
    const selectedKey = selected?.dataset.project
      ? performanceClipKey(selected.dataset.project, selected.dataset.clipFile, selected.dataset.clipId)
      : "";
    select.replaceChildren();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = data.clips.length ? "Selecciona un clip…" : "Primero genera un clip";
    placeholder.disabled = true;
    placeholder.selected = true;
    select.append(placeholder);

    data.clips.forEach(clip => {
      const option = document.createElement("option");
      option.value = performanceClipKey(clip.project, clip.clip_file, clip.clip_id);
      option.dataset.project = clip.project;
      option.dataset.clipFile = clip.clip_file;
      option.dataset.clipId = clip.clip_id;
      option.textContent = `${clip.title} · ${clip.duration_seconds == null ? "duración n/d" : `${formatMetric(clip.duration_seconds)} s`}`;
      select.append(option);
      if (option.value === selectedKey) option.selected = true;
    });
    if (selectedKey && !data.clips.some(clip => performanceClipKey(clip.project, clip.clip_file, clip.clip_id) === selectedKey)) {
      placeholder.selected = true;
    }
    document.getElementById("savePerformanceButton").disabled = data.clips.length === 0;
    prefillPerformanceEntry();
  } catch (error) {
    toast(`No se pudo cargar ViralLoop: ${error.message}`);
  }
}

function prefillPerformanceEntry() {
  const selected = document.getElementById("performanceClip").selectedOptions[0];
  if (!selected?.dataset.project) return;
  const platform = document.getElementById("performancePlatform").value;
  const record = state.performanceRecords.find(item =>
    item.project === selected.dataset.project
    && item.clip_file === selected.dataset.clipFile
    && item.clip_id === selected.dataset.clipId
    && item.platform === platform
  );
  document.getElementById("performanceViewsInput").value = record ? String(record.views) : "";
  document.getElementById("performanceLikesInput").value = record ? String(record.likes) : "0";
  document.getElementById("performanceCommentsInput").value = record ? String(record.comments) : "0";
  document.getElementById("performanceSharesInput").value = record ? String(record.shares) : "0";
  document.getElementById("performanceSavesInput").value = record ? String(record.saves) : "0";
  document.getElementById("performanceWatchInput").value =
    record?.average_watch_seconds == null ? "" : String(record.average_watch_seconds);
  document.getElementById("performanceDate").value = record?.measured_on || todayLocalDate();
}

function escapeHtml(value) {
  const element = document.createElement("span");
  element.textContent = value == null ? "" : String(value);
  return element.innerHTML;
}

document.queryElement = null;
document.getElementById("chooseButton").addEventListener("click", () => document.getElementById("fileInput").click());
document.getElementById("fileInput").addEventListener("change", event => selectFile(event.target.files[0]));
document.getElementById("removeFile").addEventListener("click", clearFile);

const dropZone = document.getElementById("dropZone");
dropZone.addEventListener("dragenter", () => dropZone.classList.add("dragging"));
dropZone.addEventListener("dragover", event => { event.preventDefault(); dropZone.classList.add("dragging"); });
dropZone.addEventListener("dragleave", () => dropZone.classList.remove("dragging"));
dropZone.addEventListener("drop", event => {
  event.preventDefault();
  dropZone.classList.remove("dragging");
  selectFile(event.dataTransfer.files[0]);
});

document.getElementById("generateButton").addEventListener("click", async () => {
  if (!state.file) return;
  const button = document.getElementById("generateButton");
  button.disabled = true;
  button.querySelector("span").textContent = "Subiendo vídeo...";
  const form = new FormData();
  form.append("file", state.file);
  form.append("clip_count", document.getElementById("clipCount").value);
  try {
    const response = await fetch("/api/upload", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "No se pudo iniciar");
    toast(`Trabajo iniciado · ${data.job}`);
    clearFile();
    await loadJobs();
  } catch (error) {
    toast(error.message);
  } finally {
    button.querySelector("span").textContent = "Generar clips";
  }
});

document.querySelectorAll(".nav-item").forEach(button => button.addEventListener("click", () => {
  document.querySelectorAll(".nav-item").forEach(item => item.classList.remove("active"));
  button.classList.add("active");
  document.querySelectorAll(".view").forEach(view => view.classList.remove("active"));
  const names = {
    studio: ["studioView", "Crear clips virales"],
    library: ["libraryView", "Biblioteca"],
    jobs: ["jobsView", "Trabajos"],
    performance: ["performanceView", "Rendimiento"],
  };
  const [viewId, title] = names[button.dataset.view];
  document.getElementById(viewId).classList.add("active");
  document.getElementById("pageTitle").textContent = title;
  if (viewId === "libraryView") loadLibrary();
  if (viewId === "jobsView") loadJobs();
  if (viewId === "performanceView") loadPerformance();
}));

const performanceForm = document.getElementById("performanceForm");
document.getElementById("performanceClip").addEventListener("change", prefillPerformanceEntry);
document.getElementById("performancePlatform").addEventListener("change", prefillPerformanceEntry);
performanceForm.addEventListener("submit", async event => {
  event.preventDefault();
  const selected = document.getElementById("performanceClip").selectedOptions[0];
  if (!selected || !selected.dataset.project) return;
  const button = document.getElementById("savePerformanceButton");
  button.disabled = true;
  button.querySelector("span").textContent = "Guardando resultados…";
  const averageWatch = document.getElementById("performanceWatchInput").value;
  const payload = {
    project: selected.dataset.project,
    clip_file: selected.dataset.clipFile,
    clip_id: selected.dataset.clipId,
    platform: document.getElementById("performancePlatform").value,
    measured_on: document.getElementById("performanceDate").value,
    views: Number(document.getElementById("performanceViewsInput").value),
    likes: Number(document.getElementById("performanceLikesInput").value || 0),
    comments: Number(document.getElementById("performanceCommentsInput").value || 0),
    shares: Number(document.getElementById("performanceSharesInput").value || 0),
    saves: Number(document.getElementById("performanceSavesInput").value || 0),
    average_watch_seconds: averageWatch ? Number(averageWatch) : null,
  };
  try {
    const response = await fetch("/api/performance", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudieron guardar las métricas"));
    toast(data.updated ? "Resultados actualizados para este clip" : "Resultados guardados localmente");
    document.getElementById("performanceViewsInput").value = "";
    document.getElementById("performanceLikesInput").value = "0";
    document.getElementById("performanceCommentsInput").value = "0";
    document.getElementById("performanceSharesInput").value = "0";
    document.getElementById("performanceSavesInput").value = "0";
    document.getElementById("performanceWatchInput").value = "";
    await loadPerformance();
  } catch (error) {
    toast(error.message);
  } finally {
    button.querySelector("span").textContent = "Guardar resultados";
    button.disabled = !document.getElementById("performanceClip").options.length
      || document.getElementById("performanceClip").options.length === 1;
  }
});

const performanceDate = document.getElementById("performanceDate");
performanceDate.value = todayLocalDate();

const performanceCsvInput = document.getElementById("performanceCsvInput");
const importPerformanceCsv = document.getElementById("importPerformanceCsv");
document.getElementById("choosePerformanceCsv").addEventListener("click", () => performanceCsvInput.click());
performanceCsvInput.addEventListener("change", () => {
  importPerformanceCsv.disabled = !performanceCsvInput.files.length;
});
importPerformanceCsv.addEventListener("click", async () => {
  if (!performanceCsvInput.files.length) return;
  importPerformanceCsv.disabled = true;
  const originalLabel = importPerformanceCsv.textContent;
  importPerformanceCsv.textContent = "Importando…";
  const form = new FormData();
  form.append("file", performanceCsvInput.files[0]);
  try {
    const response = await fetch("/api/performance/import", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo importar el CSV"));
    toast(`${data.imported} nuevas · ${data.updated} actualizadas`);
    performanceCsvInput.value = "";
    await loadPerformance();
  } catch (error) {
    toast(error.message);
  } finally {
    importPerformanceCsv.textContent = originalLabel;
    importPerformanceCsv.disabled = !performanceCsvInput.files.length;
  }
});

document.getElementById("refreshButton").addEventListener("click", () => {
  loadStatus();
  loadJobs();
  loadLibrary();
  loadPerformance();
  toast("Información actualizada");
});

loadStatus();
loadJobs();
loadLibrary();
setInterval(loadStatus, 10000);
setInterval(loadJobs, 3000);
