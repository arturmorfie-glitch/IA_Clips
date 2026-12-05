const state = {
  file: null,
  performanceRecords: [],
  publishingClips: [],
  publishingProviders: [],
  publishingProfiles: [],
  publishingSelectedKey: "",
  jobs: [],
  jobsSignature: "",
  recentPage: 1,
  jobsPage: 1,
  libraryItems: [],
  libraryPage: 1,
  reviewJob: null,
  reviewVersion: 0,
  reviewBusy: false,
  reviewEnd: null,
  reviewWords: [],
  reviewActive: null,
  previewObjectUrl: null,
  previewVideo: null,
  previewBusy: false,
  previewGeneration: 0,
  rightsWizardStep: 0,
  rightsDraftId: sessionStorage.getItem("viralclipRightsDraft") || crypto.randomUUID(),
  rightsEvidenceGrant: null,
  agencyPage: 1,
};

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
  if (!file || !/\.(mp4|mov|mkv|avi|webm|m4v)$/i.test(file.name)) {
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

const ACTIVITY_PAGE_SIZE = 5;
const JOBS_PAGE_SIZE = 10;
const LIBRARY_PAGE_SIZE = 12;

function normalizedSearch(value) {
  return String(value || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase("es");
}

function renderPagination(container, total, page, pageSize, onPageChange) {
  const pageCount = Math.ceil(total / pageSize);
  if (pageCount <= 1) {
    container.hidden = true;
    container.replaceChildren();
    return;
  }
  const first = (page - 1) * pageSize + 1;
  const last = Math.min(page * pageSize, total);
  container.hidden = false;
  container.innerHTML = `
    <span>Mostrando ${first}–${last} de ${total}</span>
    <div class="pagination-actions">
      <button class="pagination-button" type="button" data-page="${page - 1}" aria-label="Página anterior" ${page === 1 ? "disabled" : ""}>← Anterior</button>
      <button class="pagination-button" type="button" data-page="${page + 1}" aria-label="Página siguiente" ${page === pageCount ? "disabled" : ""}>Siguiente →</button>
    </div>`;
  container.querySelectorAll("[data-page]").forEach(button => {
    button.addEventListener("click", () => onPageChange(Number(button.dataset.page)));
  });
}

function jobRow(job) {
  return `
    <div class="job-row ${job.status === "running" ? "is-running" : ""}">
      <span class="job-state ${job.status}">${escapeHtml(job.status)}</span>
      <div class="job-main">
        <strong>${escapeHtml(job.filename)}</strong>
        <small>${escapeHtml(job.progress)} · ${escapeHtml(job.created_at)}</small>
        ${job.result?.selection_note ? `<small class="selection-note">${escapeHtml(job.result.selection_note)}</small>` : ""}
        ${job.status === "running" ? '<div class="progress-track"><div class="progress-bar"></div></div>' : ""}
      </div>
      <div class="job-action">
        ${job.status === "done" ? `<small>${job.result?.clips ?? "—"}${(job.result?.requested_clips ?? job.clip_count) ? ` de ${job.result?.requested_clips ?? job.clip_count}` : ""} clips</small>` : ""}
        ${job.status === "review" ? `<button class="retry-button" data-review="${job.id}">Revisar candidatos</button>` : ""}
        ${job.status === "error" ? `<button class="retry-button" data-retry="${job.id}">Reintentar</button>` : ""}
        ${job.status === "done" ? `<button class="retry-button" data-regenerate="true" data-retry="${job.id}">Regenerar</button>` : ""}
      </div>
    </div>`;
}

function bindJobActions(container) {
  container.querySelectorAll("[data-review]").forEach(button => {
    button.addEventListener("click", () => openReview(button.dataset.review));
  });
  container.querySelectorAll("[data-retry]").forEach(button => button.addEventListener("click", async () => {
    const idleText = button.textContent;
    button.disabled = true;
    button.textContent = "Procesando...";
    try {
      const response = await fetch(`/api/jobs/${button.dataset.retry}/retry${button.dataset.regenerate ? "?review=true" : ""}`, { method: "POST" });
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

function renderRecentJobs() {
  const recent = document.getElementById("recentJobs");
  if (!state.jobs.length) {
    recent.innerHTML = '<div class="empty-state"><span>◇</span><p>Los nuevos trabajos aparecerán aquí.</p></div>';
    renderPagination(document.getElementById("recentJobsPagination"), 0, 1, ACTIVITY_PAGE_SIZE, () => {});
    return;
  }
  const pageCount = Math.ceil(state.jobs.length / ACTIVITY_PAGE_SIZE);
  state.recentPage = Math.min(state.recentPage, pageCount);
  const start = (state.recentPage - 1) * ACTIVITY_PAGE_SIZE;
  recent.innerHTML = state.jobs.slice(start, start + ACTIVITY_PAGE_SIZE).map(jobRow).join("");
  renderPagination(
    document.getElementById("recentJobsPagination"),
    state.jobs.length,
    state.recentPage,
    ACTIVITY_PAGE_SIZE,
    page => {
      state.recentPage = page;
      renderRecentJobs();
    },
  );
  bindJobActions(recent);
}

function renderJobs() {
  const list = document.getElementById("jobsList");
  const query = normalizedSearch(document.getElementById("jobSearch").value);
  const matches = state.jobs.filter(job => normalizedSearch([
    job.filename, job.status, job.progress, job.created_at, job.id, job.result?.selection_note,
  ].join(" ")).includes(query));
  document.getElementById("jobCounter").textContent = query
    ? `${matches.length} de ${state.jobs.length} trabajos`
    : `${state.jobs.length} trabajo${state.jobs.length === 1 ? "" : "s"}`;
  if (!state.jobs.length) {
    list.innerHTML = '<div class="empty-state large"><span>◷</span><p>No hay trabajos registrados.</p></div>';
    renderPagination(document.getElementById("jobsPagination"), 0, 1, JOBS_PAGE_SIZE, () => {});
    return;
  }
  if (!matches.length) {
    list.innerHTML = '<div class="empty-state large"><span>⌕</span><p>No hay trabajos que coincidan con esa búsqueda.</p></div>';
    renderPagination(document.getElementById("jobsPagination"), 0, 1, JOBS_PAGE_SIZE, () => {});
    return;
  }
  const pageCount = Math.ceil(matches.length / JOBS_PAGE_SIZE);
  state.jobsPage = Math.min(state.jobsPage, pageCount);
  const start = (state.jobsPage - 1) * JOBS_PAGE_SIZE;
  list.innerHTML = matches.slice(start, start + JOBS_PAGE_SIZE).map(jobRow).join("");
  renderPagination(
    document.getElementById("jobsPagination"),
    matches.length,
    state.jobsPage,
    JOBS_PAGE_SIZE,
    page => {
      state.jobsPage = page;
      renderJobs();
    },
  );
  bindJobActions(list);
}

async function loadJobs() {
  const response = await fetch("/api/jobs");
  if (!response.ok) return;
  const jobs = await response.json();
  const signature = JSON.stringify(jobs);
  if (signature === state.jobsSignature) return;
  state.jobsSignature = signature;
  state.jobs = jobs;
  renderRecentJobs();
  renderJobs();
}

function renderLibrary() {
  const grid = document.getElementById("libraryGrid");
  const query = normalizedSearch(document.getElementById("librarySearch").value);
  const matches = state.libraryItems.filter(item => {
    const clip = item.clip;
    const project = item.project;
    return normalizedSearch([
      clip.title, clip.file, clip.context, clip.description,
      project.source_filename, project.project,
    ].join(" ")).includes(query);
  });
  const counter = document.getElementById("clipCounter");
  counter.textContent = query
    ? `${matches.length} de ${state.libraryItems.length} clips`
    : `${state.libraryItems.length} clip${state.libraryItems.length === 1 ? "" : "s"}`;
  if (!state.libraryItems.length) {
    grid.innerHTML = '<div class="empty-state large"><span>▦</span><p>Aún no hay clips exportados.</p></div>';
    renderPagination(document.getElementById("libraryPagination"), 0, 1, LIBRARY_PAGE_SIZE, () => {});
    return;
  }
  if (!matches.length) {
    grid.innerHTML = '<div class="empty-state large"><span>⌕</span><p>No encontramos clips con ese nombre o vídeo de origen.</p></div>';
    renderPagination(document.getElementById("libraryPagination"), 0, 1, LIBRARY_PAGE_SIZE, () => {});
    return;
  }
  const pageCount = Math.ceil(matches.length / LIBRARY_PAGE_SIZE);
  state.libraryPage = Math.min(state.libraryPage, pageCount);
  const start = (state.libraryPage - 1) * LIBRARY_PAGE_SIZE;
  const pageItems = matches.slice(start, start + LIBRARY_PAGE_SIZE);
  const matchCounts = new Map();
  matches.forEach(item => {
    const key = item.project.project;
    matchCounts.set(key, (matchCounts.get(key) || 0) + 1);
  });
  const groups = new Map();
  pageItems.forEach(item => {
    const key = item.project.project;
    if (!groups.has(key)) groups.set(key, { project: item.project, clips: [] });
    groups.get(key).clips.push(item.clip);
  });
  grid.innerHTML = [...groups.entries()].map(([key, group]) => {
    const { project, clips } = group;
    const stages = project.stage_seconds || {};
    const timing = Object.keys(stages).length
      ? ` · Transcripción ${formatDuration(stages.transcription)} · Análisis ${formatDuration(stages.analysis)} · Render ${formatDuration(stages.rendering)} · Metadatos ${formatDuration(stages.metadata)}`
      : "";
    const clipCount = query
      ? `${matchCounts.get(key)} coincidencia${matchCounts.get(key) === 1 ? "" : "s"} de ${project.clips.length}`
      : `${project.clips.length}${project.requested_clips ? ` de ${project.requested_clips}` : ""} clips`;
    return `
      <section class="project-group">
        <div class="project-heading">
          <div><p class="eyebrow">VÍDEO DE ORIGEN</p><h3>${escapeHtml(project.source_filename || project.project)}</h3></div>
          <small>${clipCount} · ${formatDuration(project.seconds)}${timing}</small>
        </div>
        ${project.selection_note ? `<p class="selection-note">${escapeHtml(project.selection_note)}</p>` : ""}
        <div class="project-clips">${clips.map(clip => `
          <article class="clip-card">
            ${clip.thumbnail_url ? `<img src="${clip.thumbnail_url}" alt="" loading="lazy" decoding="async">` : ""}
            <div class="clip-info">
              <strong>${escapeHtml(clip.title || clip.file)}</strong>
              ${clip.orientation === "horizontal" ? "<small>Horizontal · 16:9</small>" : clip.orientation === "vertical" ? "<small>Vertical · 9:16</small>" : ""}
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
  renderPagination(
    document.getElementById("libraryPagination"),
    matches.length,
    state.libraryPage,
    LIBRARY_PAGE_SIZE,
    page => {
      state.libraryPage = page;
      renderLibrary();
    },
  );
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

async function loadLibrary() {
  const response = await fetch("/api/library");
  const projects = (await response.json()).filter(project => project.clips.length);
  state.libraryItems = projects.flatMap(project => project.clips.map(clip => ({ project, clip })));
  renderLibrary();
}

document.getElementById("librarySearch").addEventListener("input", () => {
  state.libraryPage = 1;
  renderLibrary();
});
document.getElementById("jobSearch").addEventListener("input", () => {
  state.jobsPage = 1;
  renderJobs();
});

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

function renderEditorialQuality(quality) {
  const container = document.getElementById("editorialQuality");
  container.replaceChildren();
  if (!quality?.reviewed_candidates) return;
  const summary = publishingElement(
    "p",
    "section-description",
    `${quality.accepted} de ${quality.reviewed_candidates} candidatos aceptados` +
      (quality.acceptance_pct == null ? "" : ` · ${formatMetric(quality.acceptance_pct)}%`) +
      ". Estas cifras describen tus decisiones, no predicen viralidad."
  );
  container.append(summary);
  if (quality.reasons?.length) {
    const list = publishingElement("ul", "editorial-quality-reasons");
    quality.reasons.forEach(reason => list.append(
      publishingElement("li", "", `${reason.label}: ${reason.count}`)
    ));
    container.append(list);
  }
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
    const editorial = data.editorial;
    document.getElementById("editorialSummary").textContent = editorial?.candidates
      ? editorial.accepted + " de " + editorial.candidates + " candidatos aceptados · " + editorial.sources + " vídeos revisados" +
        (editorial.median_seconds_to_approval == null ? "" : " · " +
          formatDuration(editorial.median_seconds_to_approval) + " hasta la primera aprobación (mediana)")
      : "Las decisiones de revisión aparecerán aquí.";
    document.getElementById("editorialPreferences").replaceChildren(
      ...(editorial?.preferences || []).map(item => publishingElement("li", "",
        item.label + " · " + item.sources + " de " + item.reviewed + " vídeos revisados"))
    );
    renderEditorialQuality(editorial?.quality);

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

const publishingStatusLabels = {
  queued: "En cola",
  uploading: "Subiendo",
  published: "Publicado",
  failed: "Revisar",
  interrupted: "Interrumpido",
  uncertain: "Sin confirmar",
};

const providerCredentialFields = {
  youtube: [
    ["client_id", "Client ID de Google", "text"],
    ["client_secret", "Client secret de Google", "password"],
  ],
  instagram: [
    ["app_id", "App ID de Meta", "text"],
    ["app_secret", "App secret de Meta", "password"],
    ["login_config_id", "Configuration ID de Facebook Login for Business", "text"],
    ["graph_api_version", "Versión Graph API", "text"],
  ],
  tiktok: [
    ["client_key", "Client key de TikTok", "text"],
    ["client_secret", "Client secret de TikTok", "password"],
  ],
};

function publishingElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text != null) element.textContent = text;
  return element;
}

function renderPublishingProviders(providers) {
  const container = document.getElementById("publishingProviders");
  container.replaceChildren();
  providers.forEach(provider => {
    const accounts = provider.accounts || [];
    const card = publishingElement("article", "publishing-provider");
    const header = publishingElement("div", "publishing-provider-heading");
    const identity = publishingElement("div");
    identity.append(
      publishingElement("strong", "", provider.label),
      publishingElement(
        "small",
        "",
        accounts.length
          ? `${accounts.length} cuenta${accounts.length === 1 ? "" : "s"} conectada${accounts.length === 1 ? "" : "s"}`
          : provider.configured ? "Credenciales guardadas · cuenta pendiente" : "Configura tu aplicación de desarrollador"
      )
    );
    const badge = publishingElement(
      "span",
      `provider-status ${accounts.length ? "connected" : ""}`,
      accounts.length ? `${accounts.length} ${accounts.length === 1 ? "CUENTA" : "CUENTAS"}` : provider.configured ? "LISTA PARA AUTORIZAR" : "CONFIGURAR"
    );
    header.append(identity, badge);
    card.append(header);

    if (accounts.length) {
      const accountList = publishingElement("div", "provider-account-list");
      accounts.forEach(account => {
        const accountForm = publishingElement("form", "provider-account-form");
        accountForm.dataset.connectionId = account.connection_id;
        const field = publishingElement("label", "provider-config-field", "Nombre para identificarla");
        const input = document.createElement("input");
        input.name = "label";
        input.value = account.label || account.username;
        input.maxLength = 100;
        input.required = true;
        field.append(input, publishingElement("small", "", `Cuenta conectada: ${account.username}`));
        const actions = publishingElement("div", "provider-account-actions");
        const saveLabel = publishingElement("button", "secondary-button", "Guardar nombre");
        saveLabel.type = "submit";
        const disconnect = publishingElement("button", "secondary-button", "Desconectar");
        disconnect.type = "button";
        disconnect.dataset.disconnect = account.connection_id;
        actions.append(saveLabel, disconnect);
        accountForm.append(field, actions);
        accountList.append(accountForm);
      });
      card.append(accountList);
    }

    const credentialForm = publishingElement("form", "provider-config-form");
    credentialForm.dataset.platform = provider.platform;
    if (provider.configured) {
      const details = publishingElement("details", "provider-config-details");
      details.append(publishingElement("summary", "", "Ver instrucciones o cambiar credenciales"));
      providerCredentialFields[provider.platform].forEach(([name, label, type]) => {
        const field = publishingElement("label", "provider-config-field", label);
        const input = document.createElement("input");
        input.name = name;
        input.type = type;
        input.required = false;
        input.autocomplete = "off";
        if (name === "graph_api_version") input.value = "v27.0";
        field.append(input);
        details.append(field);
      });
      details.append(publishingElement(
        "small",
        "provider-callback",
        provider.platform === "instagram" && provider.callback_url.startsWith("http://")
          ? "Instagram requiere HTTPS. Configura primero el túnel seguro para mostrar aquí el callback correcto."
          : `Registra este callback en el portal de desarrolladores: ${provider.callback_url}`
      ));
      details.addEventListener("toggle", () => {
        details.querySelectorAll("input").forEach(input => {
          input.required = details.open;
        });
      });
      credentialForm.append(details);
    } else {
      providerCredentialFields[provider.platform].forEach(([name, label, type]) => {
        const field = publishingElement("label", "provider-config-field", label);
        const input = document.createElement("input");
        input.name = name;
        input.type = type;
        input.required = true;
        input.autocomplete = "off";
        if (name === "graph_api_version") input.value = "v27.0";
        field.append(input);
        credentialForm.append(field);
      });
      credentialForm.append(publishingElement(
        "small",
        "provider-callback",
        provider.platform === "instagram" && provider.callback_url.startsWith("http://")
          ? "Instagram requiere HTTPS. Configura primero el túnel seguro para mostrar aquí el callback correcto."
          : `Registra este callback en el portal de desarrolladores: ${provider.callback_url}`
      ));
    }
    const actions = publishingElement("div", "provider-actions");
    const save = publishingElement("button", "secondary-button", provider.configured ? "Guardar credenciales" : "Guardar aplicación");
    save.type = "submit";
    actions.append(save);
    if (provider.configured) {
      const connect = publishingElement(
        "a",
        "secondary-button",
        accounts.length ? "Conectar otra cuenta" : "Autorizar cuenta"
      );
      connect.href = `/api/publishing/oauth/${encodeURIComponent(provider.platform)}/start`;
      actions.append(connect);
    }
    credentialForm.append(actions);
    card.append(credentialForm);

    if (provider.platform === "tiktok" && !provider.connected) {
      card.append(publishingElement(
        "small",
        "provider-guidance",
        "TikTok puede limitar a privado las publicaciones de aplicaciones que aún no han pasado su auditoría."
      ));
    } else if (provider.platform === "instagram") {
      card.append(publishingElement(
        "small",
        "provider-guidance",
        "Facebook Login for Business requiere una cuenta profesional vinculada a una Página de Facebook, acceso a las tareas de esa Página y un túnel HTTPS protegido."
      ));
    }
    container.append(card);
  });

  container.querySelectorAll(".provider-config-form").forEach(form => {
    form.addEventListener("submit", saveProviderCredentials);
  });
  container.querySelectorAll(".provider-account-form").forEach(form => {
    form.addEventListener("submit", savePublishingAccountLabel);
  });
  container.querySelectorAll("[data-disconnect]").forEach(button => {
    button.addEventListener("click", disconnectProvider);
  });
}

function publishingAccountName(account) {
  const label = account.label || account.username;
  return label === account.username ? label : `${label} · ${account.username}`;
}

function renderPublishingProfiles(profiles, providers) {
  const container = document.getElementById("nicheProfiles");
  container.replaceChildren();
  if (!profiles.length) {
    const empty = publishingElement("div", "empty-state");
    empty.append(
      publishingElement("span", "", "◇"),
      publishingElement("p", "", "Crea tu primer perfil y asígnale las cuentas que usará cada nicho.")
    );
    container.append(empty);
    return;
  }
  profiles.forEach(profile => {
    const form = publishingElement("form", "niche-profile-card");
    form.dataset.profileId = profile.id;
    const heading = publishingElement("div", "niche-profile-heading");
    const nameField = publishingElement("label", "provider-config-field", "Nombre del perfil");
    const nameInput = document.createElement("input");
    nameInput.name = "name";
    nameInput.value = profile.name;
    nameInput.maxLength = 60;
    nameInput.required = true;
    nameField.append(nameInput);
    heading.append(nameField, publishingElement("span", "profile-destination-count",
      `${Object.keys(profile.destinations || {}).length} destinos asignados`));
    form.append(heading);

    const destinations = publishingElement("div", "niche-profile-destinations");
    providers.forEach(provider => {
      const field = publishingElement("label", "provider-config-field", provider.label);
      const select = document.createElement("select");
      select.dataset.profilePlatform = provider.platform;
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Sin cuenta asignada";
      select.append(placeholder);
      (provider.accounts || []).forEach(account => {
        const option = document.createElement("option");
        option.value = account.connection_id;
        option.textContent = publishingAccountName(account);
        select.append(option);
      });
      select.value = profile.destinations?.[provider.platform] || "";
      field.append(select);
      destinations.append(field);
    });
    form.append(destinations);
    const actions = publishingElement("div", "niche-profile-actions");
    const save = publishingElement("button", "secondary-button", "Guardar perfil");
    save.type = "submit";
    const remove = publishingElement("button", "secondary-button", "Eliminar");
    remove.type = "button";
    remove.dataset.deleteProfile = profile.id;
    actions.append(save, remove);
    form.append(actions);
    container.append(form);
  });
  container.querySelectorAll(".niche-profile-card").forEach(form => {
    form.addEventListener("submit", saveNicheProfile);
  });
  container.querySelectorAll("[data-delete-profile]").forEach(button => {
    button.addEventListener("click", deleteNicheProfile);
  });
}

function renderPublishingProfileSelect(profiles) {
  const select = document.getElementById("publishingProfile");
  const selectedId = select.value;
  select.replaceChildren();
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = profiles.length ? "Selecciona un perfil…" : "Crea primero un perfil de nicho";
  placeholder.disabled = true;
  placeholder.selected = true;
  select.append(placeholder);
  profiles.forEach(profile => {
    const option = document.createElement("option");
    option.value = profile.id;
    option.textContent = profile.name;
    select.append(option);
  });
  select.value = profiles.some(profile => profile.id === selectedId)
    ? selectedId
    : profiles[0]?.id || "";
}

function renderPublishingDestinations(providers, profiles) {
  const container = document.getElementById("publishingDestinations");
  container.replaceChildren();
  const profileId = document.getElementById("publishingProfile").value;
  const profile = profiles.find(item => item.id === profileId);
  if (!profile) {
    container.append(publishingElement("p", "publishing-destination-empty",
      "Selecciona un perfil para ver sus cuentas asignadas."));
    updatePublishButton();
    return;
  }
  providers.forEach(provider => {
    const connectionId = profile.destinations?.[provider.platform];
    const account = (provider.accounts || []).find(item => item.connection_id === connectionId);
    const row = publishingElement("div", "publishing-destination");
    const label = publishingElement("label", "publishing-destination-check");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = provider.platform;
    checkbox.dataset.publishPlatform = provider.platform;
    checkbox.dataset.connectionId = account?.connection_id || "";
    checkbox.disabled = !account;
    label.append(
      checkbox,
      publishingElement("span", "", account
        ? `${provider.label} · ${publishingAccountName(account)}`
        : `${provider.label} · sin cuenta asignada`)
    );
    const privacyLabel = publishingElement("label", "publishing-privacy", "Privacidad");
    const privacy = document.createElement("select");
    privacy.dataset.publishPrivacy = provider.platform;
    privacy.disabled = !account;
    const options = account?.privacy_options || [];
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Selecciona privacidad";
    placeholder.disabled = true;
    placeholder.selected = true;
    privacy.append(placeholder);
    options.forEach(value => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = {
        private: "Privado",
        unlisted: "Oculto",
        public: "Público",
        SELF_ONLY: "Solo yo",
        MUTUAL_FOLLOW_FRIENDS: "Amigos",
        FOLLOWER_OF_CREATOR: "Seguidores",
        PUBLIC_TO_EVERYONE: "Público",
        PUBLIC: "Público · cuenta profesional",
      }[value] || value;
      privacy.append(option);
    });
    if (account && provider.platform !== "tiktok") {
      privacy.value = options.includes("private") ? "private" : options[0] || "";
    }
    privacyLabel.append(privacy);
    row.append(label, privacyLabel);
    container.append(row);
  });
  container.querySelectorAll("[data-publish-platform]").forEach(input => {
    input.addEventListener("change", () => {
      updatePublishingDisclosure();
      updatePublishButton();
    });
  });
  container.querySelectorAll("[data-publish-privacy]").forEach(input => {
    input.addEventListener("change", () => {
      updatePublishingDisclosure();
      updatePublishButton();
    });
  });
  updatePublishButton();
}

function publicationAction(id, label, action, confirmation, body) {
  const button = publishingElement("button", "retry-button", label);
  button.type = "button";
  button.addEventListener("click", async () => {
    if (confirmation && !window.confirm(confirmation)) return;
    button.disabled = true;
    try {
      const response = await fetch("/api/publishing/jobs/" + encodeURIComponent(id) + "/" + action, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(responseError(data, "No se pudo verificar la entrega"));
      toast(publishingStatusLabels[data.status] || data.status);
      await loadPublishingJobs();
    } catch (error) {
      toast(error.message);
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

function renderPublishingJobs(jobs) {
  const container = document.getElementById("publishingJobs");
  container.replaceChildren();
  if (!jobs.length) {
    container.append(
      publishingElement("div", "empty-state", "")
    );
    const empty = container.firstElementChild;
    empty.append(
      publishingElement("span", "", "◇"),
      publishingElement("p", "", "Aún no hay publicaciones iniciadas.")
    );
    return;
  }
  jobs.forEach(job => {
    const row = publishingElement("article", "publishing-job");
    const status = publishingElement(
      "span",
      `job-state ${job.status === "published" ? "done" : job.status === "failed" || job.status === "interrupted" ? "error" : "running"}`,
      publishingStatusLabels[job.status] || job.status
    );
    const main = publishingElement("div", "publishing-job-main");
    main.append(
      publishingElement("strong", "", `${job.profile_name || "Perfil anterior"} · ${job.platform_label} · ${job.destination_label || "Cuenta vinculada"} · ${job.title}`),
      publishingElement("small", "", `${job.project} / ${job.clip_file} · ${formatDate(job.created_at.slice(0, 10))}`)
    );
    if (job.error) main.append(publishingElement("small", "publishing-job-error", job.error));
    if (job.remote_id) main.append(publishingElement("small", "", `Referencia remota: ${job.remote_id}`));
    row.append(status, main);
    if (job.can_reconcile || job.can_close_unconfirmed) {
      const actions = publishingElement("div", "publishing-job-actions");
      if (job.can_reconcile) {
        actions.append(publicationAction(job.id, "Verificar estado", "reconcile"));
        if (job.platform === "youtube") {
          actions.append(publicationAction(job.id, "Reanudar YouTube", "reconcile?resume_youtube=true",
            "¿Reanudar la misma sesión de YouTube si aún admite datos?"));
        }
      }
      if (job.can_close_unconfirmed) {
        actions.append(publicationAction(job.id, "Marcar como no publicado", "close-unconfirmed",
          "Solo confirma si revisaste la cuenta original y el clip no aparece ni está procesándose.",
          { verified_absent: true }));
      }
      row.append(actions);
    }
    container.append(row);
  });
}

async function loadPublishing() {
  try {
    const response = await fetch("/api/publishing");
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo cargar el Centro de publicación"));
    state.publishingClips = data.clips;
    state.publishingProviders = data.providers;
    state.publishingProfiles = data.profiles || [];
    renderPublishingProviders(data.providers);
    renderPublishingProfiles(state.publishingProfiles, data.providers);
    renderPublishingProfileSelect(state.publishingProfiles);
    renderPublishingDestinations(data.providers, state.publishingProfiles);
    renderPublishingJobs(data.jobs);

    const select = document.getElementById("publishingClip");
    const selectedKey = select.value;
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
      option.textContent = `${clip.title} · ${clip.duration_seconds == null ? "duración n/d" : `${formatMetric(clip.duration_seconds)} s`}`;
      select.append(option);
      if (option.value === selectedKey) option.selected = true;
    });
    if (selectedKey && data.clips.some(clip => performanceClipKey(clip.project, clip.clip_file, clip.clip_id) === selectedKey)) {
      select.value = selectedKey;
    }
    select.onchange = prefillPublishingMetadata;
    const profileSelect = document.getElementById("publishingProfile");
    profileSelect.onchange = () => {
      document.getElementById("publishingConsent").checked = false;
      renderPublishingDestinations(state.publishingProviders, state.publishingProfiles);
      updatePublishingDisclosure();
      updatePublishButton();
    };
    document.getElementById("publishingConsent").onchange = updatePublishButton;
    document.getElementById("publishingForm").onsubmit = submitApprovedPublication;
    document.getElementById("nicheProfileCreateForm").onsubmit = createNicheProfile;
    document.getElementById("publishingTitle").oninput = updatePublishButton;
    document.getElementById("publishingCommercialDisclosure").onchange = updatePublishingDisclosure;
    document.getElementById("publishingOwnBrand").onchange = updatePublishingDisclosure;
    document.getElementById("publishingThirdPartyBrand").onchange = updatePublishingDisclosure;
    prefillPublishingMetadata();
    updatePublishingDisclosure();
    updatePublishButton();
  } catch (error) {
    toast(`No se pudo cargar Publicación: ${error.message}`);
  }
}

async function loadPublishingJobs() {
  try {
    const response = await fetch("/api/publishing/jobs");
    const jobs = await response.json();
    if (!response.ok) throw new Error(responseError(jobs, "No se pudo actualizar el historial"));
    renderPublishingJobs(jobs);
  } catch (error) {
    console.error("No se pudo actualizar el historial de publicaciones:", error);
  }
}

function prefillPublishingMetadata() {
  const key = document.getElementById("publishingClip").value;
  if (key === state.publishingSelectedKey) {
    updatePublishButton();
    return;
  }
  state.publishingSelectedKey = key;
  const clip = state.publishingClips.find(item =>
    performanceClipKey(item.project, item.clip_file, item.clip_id) === key
  );
  if (!clip) {
    document.getElementById("publishingTitle").value = "";
    document.getElementById("publishingCaption").value = "";
    updatePublishButton();
    return;
  }
  const title = document.getElementById("publishingTitle");
  const caption = document.getElementById("publishingCaption");
  title.value = String(clip.title || "").slice(0, 100);
  caption.value = String(clip.description || "").slice(0, 2200);
  if (Array.isArray(clip.hashtags) && clip.hashtags.length) {
    caption.value = `${caption.value}\n${clip.hashtags.join(" ")}`.trim().slice(0, 2200);
  }
  updatePublishButton();
}

function updatePublishingConsentText(tiktokSelected, thirdPartyBrand) {
  const text = document.getElementById("publishingConsentText");
  text.replaceChildren(
    document.createTextNode(
      "Confirmo que revisé el clip y autorizo subirlo a las cuentas y con la privacidad seleccionadas."
    )
  );
  if (!tiktokSelected) return;

  text.append(document.createTextNode(" Al publicar, acepto "));
  if (thirdPartyBrand) {
    const policy = publishingElement("a", "", "la Política de contenido de marca");
    policy.href = "https://www.tiktok.com/legal/page/global/bc-policy/en";
    policy.target = "_blank";
    policy.rel = "noopener noreferrer";
    text.append(policy, document.createTextNode(" y "));
  }
  const music = publishingElement("a", "", "la Confirmación de uso de música de TikTok");
  music.href = "https://www.tiktok.com/legal/page/global/music-usage-confirmation/en";
  music.target = "_blank";
  music.rel = "noopener noreferrer";
  text.append(music, document.createTextNode("."));
}

function updatePublishingDisclosure() {
  const tiktokSelected = Boolean(document.querySelector('[data-publish-platform="tiktok"]:checked'));
  const disclosureEnabled = document.getElementById("publishingCommercialDisclosure").checked;
  const ownBrandInput = document.getElementById("publishingOwnBrand");
  const thirdPartyBrandInput = document.getElementById("publishingThirdPartyBrand");
  if (!disclosureEnabled) {
    ownBrandInput.checked = false;
    thirdPartyBrandInput.checked = false;
  }
  const ownBrand = ownBrandInput.checked;
  const thirdPartyBrand = thirdPartyBrandInput.checked;
  const privacy = document.querySelector('[data-publish-privacy="tiktok"]')?.value || "";
  const section = document.getElementById("publishingCommercial");
  const options = document.getElementById("publishingCommercialOptions");
  const hint = document.getElementById("publishingCommercialHint");

  section.hidden = !tiktokSelected;
  options.hidden = !disclosureEnabled;
  hint.classList.remove("invalid");
  if (disclosureEnabled && !ownBrand && !thirdPartyBrand) {
    hint.textContent = "Selecciona si promocionas tu propio negocio, una marca de terceros o ambos.";
    hint.classList.add("invalid");
  } else if (thirdPartyBrand && privacy === "SELF_ONLY") {
    hint.textContent = "El contenido de marca no puede publicarse con privacidad «Solo yo».";
    hint.classList.add("invalid");
  } else if (disclosureEnabled && ownBrand && thirdPartyBrand) {
    hint.textContent = "TikTok etiquetará el vídeo como contenido promocional y asociación pagada.";
  } else if (disclosureEnabled && thirdPartyBrand) {
    hint.textContent = "TikTok etiquetará el vídeo como asociación pagada.";
  } else if (disclosureEnabled && ownBrand) {
    hint.textContent = "TikTok etiquetará el vídeo como contenido promocional.";
  } else {
    hint.textContent = "Desactivado por defecto; actívalo y elige una opción solo si el contenido es promocional.";
  }
  updatePublishingConsentText(tiktokSelected, thirdPartyBrand);
}

async function saveProviderCredentials(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const platform = form.dataset.platform;
  const button = form.querySelector('button[type="submit"]');
  const payload = Object.fromEntries(new FormData(form).entries());
  button.disabled = true;
  button.textContent = "Protegiendo credenciales…";
  try {
    const response = await fetch(`/api/publishing/config/${encodeURIComponent(platform)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudieron guardar las credenciales"));
    toast("Credenciales protegidas localmente con Windows DPAPI");
    await loadPublishing();
  } catch (error) {
    toast(error.message);
    button.disabled = false;
    button.textContent = "Guardar credenciales";
  }
}

async function savePublishingAccountLabel(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  try {
    const response = await fetch(`/api/publishing/accounts/${encodeURIComponent(form.dataset.connectionId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label: new FormData(form).get("label") }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo actualizar el nombre de la cuenta"));
    toast("Nombre de cuenta actualizado");
    await loadPublishing();
  } catch (error) {
    toast(error.message);
    button.disabled = false;
  }
}

function nicheProfilePayload(form) {
  const destinations = {};
  form.querySelectorAll("[data-profile-platform]").forEach(select => {
    if (select.value) destinations[select.dataset.profilePlatform] = select.value;
  });
  return {
    name: new FormData(form).get("name"),
    destinations,
  };
}

async function createNicheProfile(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  try {
    const response = await fetch("/api/publishing/profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: document.getElementById("nicheProfileName").value,
        destinations: {},
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo crear el perfil"));
    form.reset();
    await loadPublishing();
    const select = document.getElementById("publishingProfile");
    select.value = data.id;
    renderPublishingDestinations(state.publishingProviders, state.publishingProfiles);
    updatePublishButton();
    toast("Perfil creado; ahora asígnale sus cuentas");
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
  }
}

async function saveNicheProfile(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true;
  try {
    const response = await fetch(`/api/publishing/profiles/${encodeURIComponent(form.dataset.profileId)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(nicheProfilePayload(form)),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo guardar el perfil"));
    await loadPublishing();
    toast("Perfil de nicho actualizado");
  } catch (error) {
    toast(error.message);
    button.disabled = false;
  }
}

async function deleteNicheProfile(event) {
  const button = event.currentTarget;
  const profileId = button.dataset.deleteProfile;
  if (!window.confirm("¿Eliminar este perfil? Las publicaciones anteriores conservarán su historial.")) return;
  button.disabled = true;
  try {
    const response = await fetch(`/api/publishing/profiles/${encodeURIComponent(profileId)}`, {
      method: "DELETE",
    });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo eliminar el perfil"));
    await loadPublishing();
    toast("Perfil eliminado");
  } catch (error) {
    toast(error.message);
    button.disabled = false;
  }
}

async function disconnectProvider(event) {
  const button = event.currentTarget;
  const connectionId = button.dataset.disconnect;
  const label = button.closest(".provider-account-form")?.querySelector('input[name="label"]')?.value || "esta cuenta";
  if (!window.confirm(`¿Desconectar ${label}? Primero debe quitarse de sus perfiles de nicho. El token se borrará de este equipo, pero no se revocará en la plataforma.`)) return;
  button.disabled = true;
  try {
    const response = await fetch(`/api/publishing/accounts/${encodeURIComponent(connectionId)}`, { method: "DELETE" });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo desconectar la cuenta"));
    toast("Token eliminado de este equipo");
    await loadPublishing();
  } catch (error) {
    toast(error.message);
    button.disabled = false;
  }
}

function updatePublishButton() {
  const selectedPlatforms = [...document.querySelectorAll("[data-publish-platform]:checked")];
  const hasPrivacy = selectedPlatforms.every(input => {
    const privacy = document.querySelector(`[data-publish-privacy="${input.value}"]`);
    return privacy && privacy.value && input.dataset.connectionId;
  });
  const tiktokSelected = selectedPlatforms.some(input => input.value === "tiktok");
  const disclosureEnabled = document.getElementById("publishingCommercialDisclosure").checked;
  const ownBrand = document.getElementById("publishingOwnBrand").checked;
  const thirdPartyBrand = document.getElementById("publishingThirdPartyBrand").checked;
  const tiktokPrivacy = document.querySelector('[data-publish-privacy="tiktok"]')?.value || "";
  const validDisclosure = !tiktokSelected || !disclosureEnabled || ownBrand || thirdPartyBrand;
  const validBrandedPrivacy = !tiktokSelected || !thirdPartyBrand || tiktokPrivacy !== "SELF_ONLY";
  document.getElementById("publishButton").disabled = !(
    document.getElementById("publishingClip").value
    && document.getElementById("publishingProfile").value
    && document.getElementById("publishingTitle").value.trim()
    && selectedPlatforms.length
    && hasPrivacy
    && validDisclosure
    && validBrandedPrivacy
    && document.getElementById("publishingConsent").checked
  );
}

async function submitApprovedPublication(event) {
  event.preventDefault();
  const select = document.getElementById("publishingClip");
  const selected = state.publishingClips.find(clip =>
    performanceClipKey(clip.project, clip.clip_file, clip.clip_id) === select.value
  );
  const platforms = [...document.querySelectorAll("[data-publish-platform]:checked")].map(input => input.value);
  const profileId = document.getElementById("publishingProfile").value;
  const profile = state.publishingProfiles.find(item => item.id === profileId);
  if (!selected || !profile || !platforms.length || !document.getElementById("publishingConsent").checked) return;
  const selections = [...document.querySelectorAll("[data-publish-platform]:checked")];
  const destinations = selections.map(input => {
    const provider = state.publishingProviders.find(item => item.platform === input.value);
    const account = provider?.accounts.find(item => item.connection_id === input.dataset.connectionId);
    return provider && account ? { provider, account } : null;
  });
  if (destinations.some(destination => !destination)) return;
  const names = destinations.map(({ provider, account }) =>
    `${provider.label} · ${publishingAccountName(account)}`
  );
  const connections = Object.fromEntries(destinations.map(({ provider, account }) =>
    [provider.platform, account.connection_id]
  ));
  const privacy = Object.fromEntries(platforms.map(platform => [
    platform,
    document.querySelector(`[data-publish-privacy="${platform}"]`).value,
  ]));
  if (!window.confirm(
    `Vas a publicar "${selected.title}" usando el perfil "${profile.name}" en:\n${names.join("\n")}.\n\n` +
    "Al continuar, el vídeo y el texto se enviarán a esas plataformas. ¿Confirmas la publicación?"
  )) return;

  const button = document.getElementById("publishButton");
  button.disabled = true;
  button.querySelector("span").textContent = "Enviando a la cola…";
  try {
    const payload = {
        project: selected.project,
        clip_file: selected.clip_file,
        clip_id: selected.clip_id,
        profile_id: profile.id,
        platforms,
        title: document.getElementById("publishingTitle").value.trim(),
        caption: document.getElementById("publishingCaption").value.trim(),
        privacy,
        connections,
        brand_content_toggle: platforms.includes("tiktok")
          && document.getElementById("publishingThirdPartyBrand").checked,
        brand_organic_toggle: platforms.includes("tiktok")
          && document.getElementById("publishingOwnBrand").checked,
        confirmed: true,
    };
    const key = JSON.stringify(payload);
    const pending = JSON.parse(sessionStorage.getItem("viralclip.pendingPublication") || "null");
    const requestId = pending?.key === key ? pending.id : crypto.randomUUID();
    sessionStorage.setItem("viralclip.pendingPublication", JSON.stringify({ key, id: requestId }));
    const response = await fetch("/api/publishing/publish", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...payload, request_id: requestId }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo iniciar la publicación"));
    sessionStorage.removeItem("viralclip.pendingPublication");
    toast(`Publicación confirmada · ${data.jobs.length} destino${data.jobs.length === 1 ? "" : "s"}`);
    document.getElementById("publishingConsent").checked = false;
    await loadPublishing();
  } catch (error) {
    toast(error.message);
  } finally {
    button.querySelector("span").textContent = "Revisar y publicar";
    updatePublishButton();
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
  form.append("quality", document.getElementById("quality").value);
  form.append("goal", document.getElementById("editorialGoal").value);
  form.append("review", "true");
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
    button.querySelector("span").textContent = "Buscar candidatos";
  }
});

async function rightsJson(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "No fue posible completar la operación.");
  return data;
}

async function loadRights() {
  try {
    const [dashboard, creators, holders, grants, audit, representatives, assets] = await Promise.all([
      rightsJson("/api/rights/dashboard"),
      rightsJson("/api/rights/creators"),
      rightsJson("/api/rights/holders"),
      rightsJson("/api/rights/grants"),
      rightsJson("/api/rights/audit?limit=20"),
      rightsJson("/api/rights/representatives"),
      rightsJson("/api/rights/assets"),
    ]);
    document.getElementById("rightsDashboard").innerHTML = [
      ["Creadores", dashboard.creators],
      ["Activas", dashboard.active_grants],
      ["Pendientes", dashboard.pending_grants],
      ["Vencidas", dashboard.expired_grants],
      ["Revocadas", dashboard.revoked_grants],
      ["Assets", dashboard.assets],
    ].map(([label, value]) => `<article class="performance-stat"><span>${escapeHtml(label)}</span><strong>${value}</strong></article>`).join("");

    document.getElementById("rightsCreators").innerHTML = creators.length
      ? creators.map(item => `<article class="rights-row"><strong>${escapeHtml(item.display_name)}</strong><small>${escapeHtml(item.creator_type)} · ${escapeHtml(item.country || "País no definido")} · ${item.grant_count} autorizaciones</small></article>`).join("")
      : '<div class="empty-state"><span>◇</span><p>Aún no hay creadores.</p></div>';

    for (const [selectId, items, label] of [
      ["rightsGrantCreator", creators, "display_name"],
      ["rightsGrantHolder", holders, "name"],
      ["rightsRepresentativeCreator", creators, "display_name"],
      ["rightsGrantRepresentative", representatives.filter(item =>
        item.identity_status === "IDENTITY_CHECKED" && item.authority_status === "VERIFIED"
      ), "name"],
    ]) {
      const select = document.getElementById(selectId);
      select.innerHTML = `<option value="">Seleccionar ${selectId.includes("Creator") ? "creador" : "titular"}</option>` +
        items.map(item => `<option value="${item.id}">${escapeHtml(item[label])}</option>`).join("");
    }
    const assetsSelect = document.getElementById("rightsGrantAssets");
    assetsSelect.innerHTML = assets.map(item =>
      `<option value="${item.id}">${escapeHtml(item.original_filename || item.source_title || item.id)}</option>`
    ).join("");

    document.getElementById("rightsGrants").innerHTML = grants.length
      ? grants.map(item => `<article class="rights-row rights-grant-row" data-grant-id="${item.id}">
          <strong>${escapeHtml(item.title)}</strong>
          <small>${escapeHtml(item.creator_name)} · ${escapeHtml(item.holder_name)} · ${escapeHtml(item.approval_status)}</small>
          <div class="rights-actions">
            <button type="button" data-rights-evidence="${item.id}" data-rights-title="${escapeHtml(item.title)}">Evidencias</button>
            ${item.approval_status !== "DRAFT" ? '<button type="button" data-rights-renew="true">Renovar versión</button>' : ""}
            ${item.approval_status === "DRAFT" ? '<button type="button" data-rights-transition="submit">Enviar a revisión</button>' : ""}
            ${item.approval_status === "PENDING_REVIEW" ? '<button type="button" data-rights-transition="approve">Aprobar</button><button type="button" data-rights-transition="reject">Rechazar</button>' : ""}
            ${item.approval_status === "ACTIVE" ? '<button type="button" data-rights-transition="suspend">Suspender</button><button type="button" data-rights-transition="revoke">Revocar</button>' : ""}
          </div>
        </article>`).join("")
      : '<div class="empty-state"><span>◇</span><p>Aún no hay autorizaciones.</p></div>';

    document.querySelectorAll("[data-rights-transition]").forEach(button => {
      button.addEventListener("click", async () => {
        const row = button.closest("[data-grant-id]");
        const action = button.dataset.rightsTransition;
        if ((action === "approve" || action === "revoke" || action === "reject" || action === "suspend")
            && !window.confirm("Confirma esta acción crítica de derechos.")) return;
        try {
          await rightsJson(`/api/rights/grants/${row.dataset.grantId}/${action}`, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({approved_by: "Operador local", notes: ""}),
          });
          toast("Estado de derechos actualizado.");
          await loadRights();
        } catch (error) {
          toast(error.message);
        }
      });
    });

    document.querySelectorAll("[data-rights-evidence]").forEach(button => {
      button.addEventListener("click", () => openRightsEvidence(
        button.dataset.rightsEvidence,
        button.dataset.rightsTitle,
      ));
    });
    document.querySelectorAll("[data-rights-renew]").forEach(button => {
      button.addEventListener("click", async () => {
        if (!window.confirm("¿Crear una nueva versión inmutable de esta autorización?")) return;
        const row = button.closest("[data-grant-id]");
        try {
          await rightsJson(`/api/rights/grants/${row.dataset.grantId}/renew`, {
            method: "PUT",
            headers: {"Content-Type": "application/json"},
            body: "{}",
          });
          toast("Nueva versión creada en borrador.");
          await loadRights();
        } catch (error) {
          toast(error.message);
        }
      });
    });

    document.getElementById("rightsAudit").innerHTML = audit.length
      ? audit.map(item => `<article class="rights-row"><strong>${escapeHtml(item.event_type)}</strong><small>${escapeHtml(item.created_at)} · ${escapeHtml(item.entity_type)} · ${escapeHtml(item.actor || "")}</small></article>`).join("")
      : '<div class="empty-state"><span>◇</span><p>Sin eventos de auditoría.</p></div>';
    await restoreRightsDraft();
    renderRightsWizard();
  } catch (error) {
    toast(error.message);
  }
}

let rightsEvidenceSelectedFile = null;

async function openRightsEvidence(grantId, title) {
  state.rightsEvidenceGrant = grantId;
  document.getElementById("rightsEvidenceGrantTitle").textContent = title;
  document.getElementById("rightsEvidencePanel").hidden = false;
  await refreshRightsEvidence();
  document.getElementById("rightsEvidencePanel").scrollIntoView({behavior: "smooth", block: "start"});
}

async function refreshRightsEvidence() {
  if (!state.rightsEvidenceGrant) return;
  try {
    const evidence = await rightsJson(
      `/api/rights/grants/${encodeURIComponent(state.rightsEvidenceGrant)}/evidence`
    );
    const container = document.getElementById("rightsEvidenceList");
    container.innerHTML = evidence.length
      ? evidence.map(item => `
        <article class="rights-evidence-row" data-evidence-id="${item.id}">
          <div>
            <strong>${escapeHtml(item.original_filename)}</strong>
            <small>${escapeHtml(item.evidence_type || "Evidencia")} · ${escapeHtml(item.created_at)}</small>
            <code>${escapeHtml(item.sha256)}</code>
            <span class="rights-evidence-status ${item.verification_status.toLowerCase()}">${escapeHtml(item.verification_status)}</span>
          </div>
          <div class="rights-evidence-actions">
            <button type="button" data-evidence-action="download">Consultar</button>
            ${item.verification_status !== "VERIFIED"
              ? '<button type="button" data-evidence-action="verify">Aceptar</button>'
              : ""}
            ${item.verification_status !== "REJECTED"
              ? '<button type="button" data-evidence-action="reject">Rechazar corrección</button>'
              : ""}
          </div>
          ${item.verification_notes
            ? `<small>Notas: ${escapeHtml(item.verification_notes)}</small>`
            : ""}
        </article>
      `).join("")
      : '<div class="empty-state"><span>◇</span><p>No hay evidencias cargadas.</p></div>';
    container.querySelectorAll("[data-evidence-action]").forEach(button => {
      button.addEventListener("click", () => handleRightsEvidenceAction(button));
    });
  } catch (error) {
    toast(error.message);
  }
}

async function handleRightsEvidenceAction(button) {
  const row = button.closest("[data-evidence-id]");
  const evidenceId = row.dataset.evidenceId;
  const action = button.dataset.evidenceAction;
  if (action === "download") {
    window.open(`/api/rights/evidence/${encodeURIComponent(evidenceId)}`, "_blank", "noopener");
    return;
  }
  if (!window.confirm(action === "verify"
    ? "¿Aceptar esta evidencia para sustentar una autorización?"
    : "¿Registrar que esta evidencia fue rechazada o requiere corrección?")) return;
  const status = action === "verify" ? "VERIFIED" : "REJECTED";
  try {
    await rightsJson(`/api/rights/evidence/${encodeURIComponent(evidenceId)}/review`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        verification_status: status,
        verification_notes: document.getElementById("rightsEvidenceNotes").value.trim(),
        reviewed_by: "Operador local",
      }),
    });
    toast(status === "VERIFIED" ? "Evidencia aceptada." : "Corrección registrada.");
    await refreshRightsEvidence();
    await loadRights();
  } catch (error) {
    toast(error.message);
  }
}

async function sha256File(file) {
  const buffer = await file.arrayBuffer();
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, "0")).join("");
}

function validateRightsEvidenceFile(file) {
  if (!file) return "Selecciona un archivo.";
  if (file.size > 25 * 1024 * 1024) return "La evidencia excede el límite de 25 MB.";
  if (!/\.(pdf|jpe?g|png|webp)$/i.test(file.name)) return "Formato no admitido.";
  return "";
}

async function uploadRightsEvidence(file) {
  const error = validateRightsEvidenceFile(file);
  if (error) {
    toast(error);
    return;
  }
  if (!state.rightsEvidenceGrant) {
    toast("Abre primero una autorización.");
    return;
  }
  try {
    await sha256File(file);
  } catch {
    toast("No fue posible calcular SHA-256 en el navegador.");
    return;
  }
  const progress = document.getElementById("rightsEvidenceProgress");
  progress.hidden = false;
  progress.value = 0;
  const form = new FormData();
  form.append("evidence_type", document.getElementById("rightsEvidenceType").value);
  form.append("submitted_by", "Operador local");
  form.append("verification_status", "PENDING");
  form.append("verification_notes", document.getElementById("rightsEvidenceNotes").value.trim());
  form.append("file", file, file.name);
  await new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", `/api/rights/grants/${encodeURIComponent(state.rightsEvidenceGrant)}/evidence`);
    request.upload.addEventListener("progress", event => {
      if (event.lengthComputable) progress.value = Math.round(event.loaded / event.total * 100);
    });
    request.addEventListener("load", () => {
      if (request.status >= 200 && request.status < 300) resolve();
      else {
        try { reject(new Error(JSON.parse(request.responseText).detail)); }
        catch { reject(new Error("No fue posible cargar la evidencia.")); }
      }
    });
    request.addEventListener("error", () => reject(new Error("No fue posible cargar la evidencia.")));
    request.send(form);
  }).then(async () => {
    progress.value = 100;
    toast("Evidencia cargada. Pendiente de revisión.");
    await refreshRightsEvidence();
  }).catch(error => toast(error.message));
}

document.getElementById("rightsEvidenceChoose").addEventListener("click", () =>
  document.getElementById("rightsEvidenceFile").click()
);
document.getElementById("rightsEvidenceFile").addEventListener("change", event => {
  rightsEvidenceSelectedFile = event.target.files[0] || null;
  uploadRightsEvidence(rightsEvidenceSelectedFile);
});
document.getElementById("rightsEvidenceDrop").addEventListener("dragover", event => {
  event.preventDefault();
  event.currentTarget.classList.add("dragging");
});
document.getElementById("rightsEvidenceDrop").addEventListener("dragleave", event =>
  event.currentTarget.classList.remove("dragging")
);
document.getElementById("rightsEvidenceDrop").addEventListener("drop", event => {
  event.preventDefault();
  event.currentTarget.classList.remove("dragging");
  uploadRightsEvidence(event.dataTransfer.files[0]);
});
document.getElementById("rightsEvidenceClose").addEventListener("click", () => {
  document.getElementById("rightsEvidencePanel").hidden = true;
  state.rightsEvidenceGrant = null;
});

async function agencyJson(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "No fue posible completar la operación.");
  return data;
}

async function loadAgency() {
  try {
    const [dashboard, clients, services, finance, audit, quotes, projects, engagements, batches, deliverables, jobs] = await Promise.all([
      agencyJson("/api/agency/dashboard"),
      agencyJson(`/api/agency/clients?page=${state.agencyPage}&page_size=10&search=${encodeURIComponent(document.getElementById("agencyClientSearch").value || "")}`),
      agencyJson("/api/agency/services"),
      agencyJson("/api/agency/finance/summary"),
      agencyJson("/api/agency/audit?limit=20"),
      agencyJson("/api/agency/quotes?page_size=100"),
      agencyJson("/api/agency/projects?page_size=100"),
      agencyJson("/api/agency/engagements"),
      agencyJson("/api/agency/batches"),
      agencyJson("/api/agency/deliverables?page_size=100"),
      fetch("/api/jobs").then(response => response.json()),
    ]);
    document.getElementById("agencyDashboard").innerHTML = [
      ["Clientes activos", dashboard.active_clients],
      ["Prospectos", dashboard.leads],
      ["Propuestas", dashboard.pending_quotes],
      ["Proyectos activos", dashboard.active_projects],
      ["Pendientes", dashboard.clips_pending_review],
      ["Entregados", dashboard.clips_delivered],
      ["Publicados", dashboard.clips_published],
    ].map(([label, value]) => `<article class="performance-stat"><span>${escapeHtml(label)}</span><strong>${value}</strong></article>`).join("");
    document.getElementById("agencyClients").innerHTML = clients.items.length
      ? clients.items.map(item => `
        <article class="rights-row">
          <strong>${escapeHtml(item.display_name)}</strong>
          <small>${escapeHtml(item.client_type)} · ${escapeHtml(item.status)} · ${item.project_count} proyectos</small>
          ${item.email ? `<small>${escapeHtml(item.email)}</small>` : ""}
        </article>`).join("")
      : '<div class="empty-state"><span>◇</span><p>No hay clientes registrados.</p></div>';
    renderPagination(
      document.getElementById("agencyClientsPagination"),
      clients.total,
      clients.page,
      10,
      page => {
        state.agencyPage = page;
        loadAgency();
      },
    );
    document.getElementById("agencyServices").innerHTML = services.length
      ? services.map(item => `
        <article class="rights-row">
          <strong>${escapeHtml(item.name)}</strong>
          <small>${escapeHtml(item.service_code)} · ${escapeHtml(item.billing_model)} · ${Number(item.default_price_minor).toLocaleString("es-CO")} ${escapeHtml(item.currency)}</small>
        </article>`).join("")
      : '<div class="empty-state"><span>◇</span><p>No hay servicios configurados.</p></div>';
    document.getElementById("agencyFinance").innerHTML = `
      <article class="rights-row"><strong>Pagos recibidos</strong><small>${Number(finance.payments_received_minor).toLocaleString("es-CO")} COP menores</small></article>
      <article class="rights-row"><strong>Gastos registrados</strong><small>${Number(finance.expenses_minor).toLocaleString("es-CO")} COP menores</small></article>
      <article class="rights-row"><strong>Margen operativo</strong><small>${Number(finance.operating_margin_minor).toLocaleString("es-CO")} COP menores</small></article>`;
    document.getElementById("agencyAudit").innerHTML = audit.length
      ? audit.map(item => `<article class="rights-row"><strong>${escapeHtml(item.event_type)}</strong><small>${escapeHtml(item.created_at)} · ${escapeHtml(item.entity_type)} · ${escapeHtml(item.actor || "")}</small></article>`).join("")
      : '<div class="empty-state"><span>◇</span><p>Sin actividad registrada.</p></div>';
    const paymentSelect = document.getElementById("agencyPaymentClient");
    if (paymentSelect.dataset.loaded !== "true") {
      paymentSelect.innerHTML = `<option value="">Seleccionar cliente</option>` +
        clients.items.map(item => `<option value="${item.id}">${escapeHtml(item.display_name)}</option>`).join("");
      paymentSelect.dataset.loaded = "true";
    }
    const quoteClient = document.getElementById("agencyQuoteClient");
    const projectClient = document.getElementById("agencyProjectClient");
    const quoteOptions = `<option value="">Seleccionar cliente</option>` +
      clients.items.map(item => `<option value="${item.id}">${escapeHtml(item.display_name)}</option>`).join("");
    quoteClient.innerHTML = quoteOptions;
    projectClient.innerHTML = quoteOptions;
    document.getElementById("agencyQuoteService").innerHTML =
      `<option value="">Concepto personalizado</option>` +
      services.map(item => `<option value="${item.id}" data-price="${item.default_price_minor}" data-name="${escapeHtml(item.name)}">${escapeHtml(item.name)}</option>`).join("");
    document.getElementById("agencyProjectEngagement").innerHTML =
      `<option value="">Sin acuerdo</option>` +
      engagements.filter(item => item.status === "ACTIVE").map(item =>
        `<option value="${item.id}">${escapeHtml(item.agreement_reference)}</option>`
      ).join("");
    document.getElementById("agencyProjects").innerHTML = projects.items.length
      ? projects.items.map(item => `
        <article class="rights-row" data-agency-project="${item.id}">
          <strong>${escapeHtml(item.name)}</strong>
          <small>${escapeHtml(item.project_code)} · ${escapeHtml(item.client_name)} · ${escapeHtml(item.status)}</small>
          ${item.deadline ? `<small>Entrega: ${escapeHtml(item.deadline)}</small>` : ""}
        </article>`).join("")
      : '<div class="empty-state"><span>◇</span><p>No hay proyectos registrados.</p></div>';
    document.getElementById("agencyBatchProject").innerHTML =
      `<option value="">Seleccionar proyecto</option>` +
      projects.items.map(item => `<option value="${item.id}">${escapeHtml(item.project_code)} · ${escapeHtml(item.name)}</option>`).join("");
    document.getElementById("agencyBatchJob").innerHTML =
      `<option value="">Sin job vinculado</option>` +
      jobs.map(item => `<option value="${item.id}">${escapeHtml(item.filename)} · ${escapeHtml(item.status)}</option>`).join("");
    document.getElementById("agencyBatches").innerHTML = batches.length
      ? batches.map(item => `
        <article class="rights-row">
          <strong>Lote ${escapeHtml(item.id.slice(0, 8))}</strong>
          <small>${escapeHtml(item.status)} · objetivo ${item.clips_target} · generados ${item.clips_generated}</small>
          ${item.source_job_id ? `<button type="button" class="secondary-button" data-open-job="${escapeHtml(item.source_job_id)}">Abrir Sala de corte</button>` : ""}
        </article>`).join("")
      : '<div class="empty-state"><span>◇</span><p>No hay lotes registrados.</p></div>';
    document.querySelectorAll("[data-open-job]").forEach(button =>
      button.addEventListener("click", () => openReview(button.dataset.openJob))
    );
    document.getElementById("agencyDeliverables").innerHTML = deliverables.items.length
      ? deliverables.items.map(item => `
        <article class="rights-row" data-agency-deliverable="${item.id}">
          <strong>${escapeHtml(item.clip_id)}</strong>
          <small>${escapeHtml(item.status)} · ${escapeHtml(item.filename_reference)}</small>
          ${item.status === "DRAFT" || item.status === "INTERNAL_REVIEW"
            ? '<button type="button" data-deliverable-action="INTERNAL_REVIEW">Revisión interna</button>'
            : ""}
          ${item.status === "INTERNAL_REVIEW"
            ? '<button type="button" data-deliverable-action="CLIENT_REVIEW">Enviar a cliente</button>'
            : ""}
          ${item.status === "CLIENT_REVIEW"
            ? '<button type="button" data-deliverable-action="APPROVED">Aprobar cliente</button><button type="button" data-deliverable-action="REJECTED">Rechazar</button>'
            : ""}
        </article>`).join("")
      : '<div class="empty-state"><span>◇</span><p>No hay entregables registrados.</p></div>';
    document.querySelectorAll("[data-deliverable-action]").forEach(button =>
      button.addEventListener("click", async () => {
        const row = button.closest("[data-agency-deliverable]");
        const target = button.dataset.deliverableAction;
        if (target === "APPROVED" && !window.confirm("¿Registrar aprobación manual del cliente?")) return;
        try {
          await agencyJson(`/api/agency/deliverables/${row.dataset.agencyDeliverable}/status`, {
            method: "PUT",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({
              status: target,
              reviewer: "Operador local",
              channel: "MANUAL",
              comments: "",
            }),
          });
          toast("Estado del entregable actualizado.");
          await loadAgency();
        } catch (error) {
          toast(error.message);
        }
      })
    );
  } catch (error) {
    toast(error.message);
  }
}

document.getElementById("agencyClientSearch").addEventListener("input", () => {
  state.agencyPage = 1;
  loadAgency();
});

document.getElementById("agencyClientForm").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    await agencyJson("/api/agency/clients", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        client_type: document.getElementById("agencyClientType").value,
        display_name: document.getElementById("agencyClientName").value.trim(),
        email: document.getElementById("agencyClientEmail").value.trim(),
        status: document.getElementById("agencyClientStatus").value,
      }),
    });
    event.target.reset();
    toast("Cliente registrado.");
    await loadAgency();
  } catch (error) {
    toast(error.message);
  }
});

document.getElementById("agencyServiceForm").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    await agencyJson("/api/agency/services", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        service_code: document.getElementById("agencyServiceCode").value.trim(),
        name: document.getElementById("agencyServiceName").value.trim(),
        default_price_minor: Number(document.getElementById("agencyServicePrice").value),
        currency: "COP",
        billing_model: "FIXED_PROJECT",
      }),
    });
    event.target.reset();
    toast("Servicio registrado.");
    await loadAgency();
  } catch (error) {
    toast(error.message);
  }
});

document.getElementById("agencyPaymentForm").addEventListener("submit", async event => {
  event.preventDefault();
  const dateValue = document.getElementById("agencyPaymentDate").value;
  try {
    await agencyJson("/api/agency/payments", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        client_id: document.getElementById("agencyPaymentClient").value,
        amount_minor: Number(document.getElementById("agencyPaymentAmount").value),
        transaction_reference: document.getElementById("agencyPaymentReference").value.trim(),
        paid_at: new Date(dateValue).toISOString(),
        currency: "COP",
      }),
    });
    event.target.reset();
    toast("Pago registrado.");
    await loadAgency();
  } catch (error) {
    toast(error.message);
  }
});

document.getElementById("agencyQuoteService").addEventListener("change", event => {
  const selected = event.target.selectedOptions[0];
  if (selected?.dataset.price) {
    document.getElementById("agencyQuoteUnit").value = selected.dataset.price;
    document.getElementById("agencyQuoteDescription").value = selected.dataset.name || "Servicio";
  }
});

document.getElementById("agencyQuoteForm").addEventListener("submit", async event => {
  event.preventDefault();
  const quantity = Number(document.getElementById("agencyQuoteQuantity").value);
  const unit = Number(document.getElementById("agencyQuoteUnit").value);
  const discount = Number(document.getElementById("agencyQuoteDiscount").value || 0);
  try {
    const created = await agencyJson("/api/agency/quotes", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        client_id: document.getElementById("agencyQuoteClient").value,
        currency: "COP",
        discount_minor: Number(document.getElementById("agencyQuoteGlobalDiscount").value || 0),
        valid_until: document.getElementById("agencyQuoteValidUntil").value || null,
        terms_snapshot: document.getElementById("agencyQuoteTerms").value.trim(),
        items: [{
          service_id: document.getElementById("agencyQuoteService").value || null,
          description: document.getElementById("agencyQuoteDescription").value.trim(),
          quantity,
          unit_price_minor: unit,
          discount_minor: discount,
        }],
      }),
    });
    if (!window.confirm(`Cotización ${created.quote_number} creada por ${created.total_minor.toLocaleString("es-CO")} COP. ¿Aceptar ahora y crear el acuerdo comercial?`)) {
      await loadAgency();
      return;
    }
    await agencyJson(`/api/agency/quotes/${created.id}/accept`, {method: "POST"});
    toast("Cotización aceptada y acuerdo creado.");
    await loadAgency();
  } catch (error) {
    toast(error.message);
  }
});

document.getElementById("agencyProjectForm").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    await agencyJson("/api/agency/projects", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        client_id: document.getElementById("agencyProjectClient").value,
        engagement_id: document.getElementById("agencyProjectEngagement").value || null,
        name: document.getElementById("agencyProjectName").value.trim(),
        deadline: document.getElementById("agencyProjectDeadline").value || null,
        estimated_budget_minor: Number(document.getElementById("agencyProjectBudget").value || 0),
        currency: "COP",
      }),
    });
    event.target.reset();
    toast("Proyecto creado.");
    await loadAgency();
  } catch (error) {
    toast(error.message);
  }
});

document.getElementById("agencyBatchForm").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    await agencyJson("/api/agency/batches", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        project_id: document.getElementById("agencyBatchProject").value,
        source_job_id: document.getElementById("agencyBatchJob").value || null,
        clips_target: Number(document.getElementById("agencyBatchTarget").value || 0),
      }),
    });
    event.target.reset();
    toast("Lote de producción creado.");
    await loadAgency();
  } catch (error) {
    toast(error.message);
  }
});

document.getElementById("rightsCreatorForm").addEventListener("submit", async event => {
  event.preventEvent?.();
  event.preventDefault();
  try {
    await rightsJson("/api/rights/creators", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        display_name: document.getElementById("rightsCreatorName").value.trim(),
        creator_type: document.getElementById("rightsCreatorType").value,
        country: document.getElementById("rightsCreatorCountry").value.trim(),
      }),
    });
    event.target.reset();
    toast("Creador registrado.");
    await loadRights();
  } catch (error) {
    toast(error.message);
  }
});

document.getElementById("rightsHolderForm").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    await rightsJson("/api/rights/holders", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        holder_type: document.getElementById("rightsHolderType").value.trim(),
        name: document.getElementById("rightsHolderName").value.trim(),
      }),
    });
    event.target.reset();
    document.getElementById("rightsHolderType").value = "Creador";
    toast("Titular registrado.");
    await loadRights();
  } catch (error) {
    toast(error.message);
  }
});

document.getElementById("rightsRepresentativeForm").addEventListener("submit", async event => {
  event.preventDefault();
  const identityVerified = document.getElementById("rightsRepresentativeIdentity").checked;
  const authorityVerified = document.getElementById("rightsRepresentativeVerified").checked;
  try {
    await rightsJson("/api/rights/representatives", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        creator_id: document.getElementById("rightsRepresentativeCreator").value,
        name: document.getElementById("rightsRepresentativeName").value.trim(),
        organization: document.getElementById("rightsRepresentativeOrganization").value.trim(),
        authority_status: authorityVerified ? "VERIFIED" : "UNVERIFIED",
        identity_status: identityVerified ? "IDENTITY_CHECKED" : "UNVERIFIED",
        authority_scope: document.getElementById("rightsRepresentativeScope").value.trim(),
        authority_evidence_id: document.getElementById("rightsRepresentativeEvidence").value.trim() || null,
      }),
    });
    event.target.reset();
    toast("Representante registrado.");
    await loadRights();
  } catch (error) {
    toast(error.message);
  }
});

const rightsWizardSteps = [
  "Creador",
  "Titular",
  "Representante",
  "Contenido",
  "Plataformas",
  "Acciones",
  "Monetización",
  "Territorio y vigencia",
  "Restricciones",
  "Evidencias",
  "Resumen",
];

function rightsWizardPayload() {
  const territories = document.getElementById("rightsTerritories").value
    .split(",").map(item => item.trim()).filter(Boolean);
  return {
    creator_id: document.getElementById("rightsGrantCreator").value,
    rights_holder_id: document.getElementById("rightsGrantHolder").value,
    representative_id: document.getElementById("rightsGrantRepresentative").value || null,
    title: document.getElementById("rightsGrantTitle").value.trim(),
    asset_ids: [...document.getElementById("rightsGrantAssets").selectedOptions].map(item => item.value),
    platforms: [...document.querySelectorAll('input[name="rightsPlatform"]:checked')].map(item => item.value),
    actions: [...document.querySelectorAll('input[name="rightsAction"]:checked')].map(item => item.value),
    commercial_use_allowed: document.getElementById("rightsCommercial").checked,
    monetization_allowed: document.getElementById("rightsMonetization").checked,
    paid_promotion_allowed: document.getElementById("rightsPaidPromotion").checked,
    agency_service_allowed: document.getElementById("rightsAgency").checked,
    publication_on_agency_accounts_allowed: document.getElementById("rightsAgencyChannel").checked,
    publication_on_creator_accounts_allowed: document.getElementById("rightsCreatorChannel").checked,
    territory_scope: territories.length ? territories : [],
    validity_start: document.getElementById("rightsGrantStart").value
      ? new Date(document.getElementById("rightsGrantStart").value).toISOString()
      : null,
    validity_end: document.getElementById("rightsGrantEnd").value
      ? new Date(document.getElementById("rightsGrantEnd").value).toISOString()
      : null,
    attribution_required: document.getElementById("rightsAttribution").checked,
    sublicensing_allowed: document.getElementById("rightsSublicensing").checked,
    limitations: document.getElementById("rightsLimitations").value.trim(),
  };
}

async function saveRightsDraft() {
  sessionStorage.setItem("viralclipRightsDraft", state.rightsDraftId);
  try {
    await rightsJson(`/api/rights/drafts/${encodeURIComponent(state.rightsDraftId)}`, {
      method: "PUT",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({payload: rightsWizardPayload()}),
    });
  } catch (error) {
    document.getElementById("rightsWizardError").textContent =
      "No se pudo guardar el borrador automáticamente: " + error.message;
  }
}

async function restoreRightsDraft() {
  try {
    const draft = await rightsJson(`/api/rights/drafts/${encodeURIComponent(state.rightsDraftId)}`);
    const payload = draft.payload || {};
    const setValue = (id, value) => {
      const element = document.getElementById(id);
      if (element && value !== undefined && value !== null) element.value = value;
    };
    setValue("rightsGrantCreator", payload.creator_id);
    setValue("rightsGrantHolder", payload.rights_holder_id);
    setValue("rightsGrantRepresentative", payload.representative_id);
    setValue("rightsGrantTitle", payload.title);
    setValue("rightsTerritories", (payload.territory_scope || ["CO"]).join(", "));
    setValue("rightsLimitations", payload.limitations);
    document.getElementById("rightsCommercial").checked = Boolean(payload.commercial_use_allowed);
    document.getElementById("rightsMonetization").checked = Boolean(payload.monetization_allowed);
    document.getElementById("rightsPaidPromotion").checked = Boolean(payload.paid_promotion_allowed);
    document.getElementById("rightsAgency").checked = Boolean(payload.agency_service_allowed);
    document.getElementById("rightsAgencyChannel").checked = Boolean(payload.publication_on_agency_accounts_allowed);
    document.getElementById("rightsCreatorChannel").checked = Boolean(payload.publication_on_creator_accounts_allowed);
  } catch (error) {
    if (error.message !== "Borrador no encontrado.") return;
  }
}

function validateRightsWizardStep(step) {
  const payload = rightsWizardPayload();
  if (step === 0 && !payload.creator_id) return "Selecciona el creador.";
  if (step === 1 && (!payload.rights_holder_id || !payload.title)) return "Selecciona el titular y escribe el título.";
  if (step === 3 && !payload.asset_ids.length) return "Selecciona al menos un contenido autorizado.";
  if (step === 4 && !payload.platforms.length) return "Selecciona al menos una plataforma.";
  if (step === 5 && !payload.actions.length) return "Selecciona al menos una acción.";
  if (step === 7 && (!payload.validity_start || payload.territory_scope.length === 0)) return "Indica territorio e inicio de vigencia.";
  if (step === 10 && !document.getElementById("rightsSubmitConfirmation").checked) return "Confirma explícitamente el envío.";
  return "";
}

function renderRightsWizard() {
  const step = state.rightsWizardStep;
  document.querySelectorAll(".rights-wizard-step").forEach(element => {
    element.hidden = Number(element.dataset.step) !== step;
  });
  document.getElementById("rightsWizardStepLabel").textContent =
    `Paso ${step + 1} de ${rightsWizardSteps.length} · ${rightsWizardSteps[step]}`;
  document.getElementById("rightsWizardProgress").style.width =
    `${((step + 1) / rightsWizardSteps.length) * 100}%`;
  document.getElementById("rightsWizardPrevious").disabled = step === 0;
  document.getElementById("rightsWizardNext").hidden = step === rightsWizardSteps.length - 1;
  document.getElementById("rightsWizardSubmit").hidden = step !== rightsWizardSteps.length - 1;
  document.getElementById("rightsWizardError").textContent = "";
  if (step === 10) {
    const payload = rightsWizardPayload();
    document.getElementById("rightsWizardSummary").innerHTML = `
      <strong>${escapeHtml(payload.title)}</strong>
      <small>Vigencia desde ${escapeHtml(payload.validity_start || "sin definir")}${payload.validity_end ? " hasta " + escapeHtml(payload.validity_end) : " sin vencimiento"}</small>
      <small>Territorios: ${escapeHtml(payload.territory_scope.join(", ") || "ninguno")}</small>
      <small>Plataformas: ${escapeHtml(payload.platforms.join(", ") || "ninguna")}</small>
      <small>Acciones: ${escapeHtml(payload.actions.join(", ") || "ninguna")}</small>
      <small>Comercial: ${payload.commercial_use_allowed ? "Sí" : "No"} · Monetización: ${payload.monetization_allowed ? "Sí" : "No"} · Publicidad pagada: ${payload.paid_promotion_allowed ? "Sí" : "No"}</small>
    `;
  }
}

document.getElementById("rightsWizardPrevious").addEventListener("click", () => {
  if (state.rightsWizardStep > 0) state.rightsWizardStep -= 1;
  saveRightsDraft();
  renderRightsWizard();
});

document.getElementById("rightsWizardNext").addEventListener("click", () => {
  const error = validateRightsWizardStep(state.rightsWizardStep);
  if (error) {
    document.getElementById("rightsWizardError").textContent = error;
    return;
  }
  state.rightsWizardStep += 1;
  saveRightsDraft();
  renderRightsWizard();
});

document.getElementById("rightsGrantForm").addEventListener("submit", event => event.preventDefault());
document.querySelectorAll("#rightsGrantForm input, #rightsGrantForm select, #rightsGrantForm textarea")
  .forEach(element => element.addEventListener("change", saveRightsDraft));

document.getElementById("rightsWizardSubmit").addEventListener("click", async () => {
  const error = validateRightsWizardStep(10);
  if (error) {
    document.getElementById("rightsWizardError").textContent = error;
    return;
  }
  const payload = rightsWizardPayload();
  if (!payload.validity_start) {
    document.getElementById("rightsWizardError").textContent = "Indica el inicio de vigencia.";
    return;
  }
  try {
    const created = await rightsJson("/api/rights/grants", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    const submitted = await rightsJson(`/api/rights/grants/${created.id}/submit`, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({approved_by: "Operador local", notes: "Enviado desde asistente completo"}),
    });
    sessionStorage.removeItem("viralclipRightsDraft");
    state.rightsDraftId = crypto.randomUUID();
    state.rightsWizardStep = 0;
    document.getElementById("rightsGrantForm").reset();
    document.getElementById("rightsSubmitConfirmation").checked = false;
    toast(`Autorización creada y enviada a revisión · ${submitted.id}`);
    renderRightsWizard();
    await loadRights();
  } catch (error) {
    document.getElementById("rightsWizardError").textContent = error.message;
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
    rights: ["rightsView", "Rights Manager"],
    agency: ["agencyView", "ViralClip Agency"],
  };
  const [viewId, title] = names[button.dataset.view];
  document.getElementById(viewId).classList.add("active");
  document.getElementById("pageTitle").textContent = title;
  if (viewId === "libraryView") loadLibrary();
  if (viewId === "jobsView") loadJobs();
  if (viewId === "performanceView") {
    loadPerformance();
    loadPublishing();
  }
  if (viewId === "rightsView") loadRights();
  if (viewId === "agencyView") loadAgency();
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
  loadPublishing();
  toast("Información actualizada");
});

loadStatus();
loadJobs();
loadLibrary();
function poll(callback, delay) {
  setTimeout(async () => {
    try {
      if (!document.hidden) await callback();
    } catch (error) {
      console.warn("No se pudo actualizar el estado.", error);
    } finally {
      poll(callback, delay);
    }
  }, delay);
}
poll(loadStatus, 10000);
poll(loadJobs, 3000);
poll(async () => {
  if (document.getElementById("performanceView").classList.contains("active")) await loadPublishingJobs();
}, 5000);

const publishingQuery = new URLSearchParams(window.location.search);
if (publishingQuery.has("publishing_connected")) {
  toast(`Conexión completada · revisa y asigna las cuentas de ${publishingQuery.get("publishing_connected")}`);
  window.history.replaceState({}, "", window.location.pathname);
  loadPublishing();
} else if (publishingQuery.has("publishing_error")) {
  toast(`No se pudo completar la conexión con ${publishingQuery.get("publishing_error")}. Revisa la configuración y permisos.`);
  window.history.replaceState({}, "", window.location.pathname);
  loadPublishing();
}

const reviewDialog = document.getElementById("reviewDialog");
const reviewVideo = document.getElementById("reviewVideo");

function reviewCard(candidate, index, draft, preferences) {
  const card = publishingElement("fieldset", "review-card");
  card.dataset.candidate = candidate.candidate_id;
  const variants = candidate.variants || [{
    ...candidate, id: "original", label: "A · Corte propuesto",
  }];
  const recommended = variants.find(option => preferences.some(item => item.id === option.id)) || variants[0];
  let selected = variants.find(option => option.id === draft?.variant_id) || variants[0];

  const control = (tag, key) => {
    const element = document.createElement(tag);
    element.dataset.field = key;
    return element;
  };
  const field = (name, element) => {
    const label = publishingElement("label", "", name);
    label.append(element);
    return label;
  };
  const button = (label, action) => {
    const element = publishingElement("button", "retry-button", label);
    element.type = "button";
    element.addEventListener("click", action);
    return element;
  };

  const accepted = control("input", "approved");
  accepted.type = "checkbox";
  accepted.checked = draft?.approved ?? true;
  const title = control("input", "title");
  title.value = draft?.title ?? candidate.title.slice(0, 120);
  title.maxLength = 120;
  title.required = true;
  const caption = control("textarea", "captions");
  caption.rows = 3;
  caption.maxLength = 5000;
  const framing = control("select", "framing");
  framing.add(new Option("Automático", "auto"));
  framing.add(new Option("Conservar todo el plano", "fit"));
  framing.add(new Option("Llenar pantalla (recorte centrado)", "fill"));
  framing.add(new Option("Seguir al hablante (experimental)", "speaker"));
  framing.value = draft?.framing ?? "auto";
  const orientation = control("select", "orientation");
  orientation.add(new Option("Vertical · 1080 × 1920", "vertical"));
  orientation.add(new Option("Horizontal · 1920 × 1080", "horizontal"));
  orientation.add(new Option("Ambos · dos MP4", "both"));
  orientation.value = draft?.orientation ?? "vertical";
  const previewOrientation = control("select", "previewOrientation");
  previewOrientation.add(new Option("Vertical · 9:16", "vertical"));
  previewOrientation.add(new Option("Horizontal · 16:9", "horizontal"));
  previewOrientation.value = orientation.value === "horizontal" ? "horizontal" : "vertical";
  const previewOrientationField = field("Formato de la vista previa", previewOrientation);
  previewOrientationField.hidden = orientation.value !== "both";
  orientation.addEventListener("change", () => {
    previewOrientationField.hidden = orientation.value !== "both";
    if (orientation.value !== "both") previewOrientation.value = orientation.value;
  });
  const renderedPreview = publishingElement("video", "review-rendered-preview");
  renderedPreview.controls = true;
  renderedPreview.playsInline = true;
  renderedPreview.hidden = true;
  const previewStatus = publishingElement("p", "field-hint");
  previewStatus.setAttribute("role", "status");
  const previewButton = button("Previsualizar exportación", async () => {
    if (state.previewBusy) return;
    const jid = state.reviewJob;
    const version = state.reviewVersion;
    const requestedOrientation = orientation.value === "both"
      ? previewOrientation.value : orientation.value;
    const captions = getCaptionReplacement();
    const requestVersion = ++state.previewGeneration;
    state.previewBusy = true;
    previewButton.disabled = true;
    previewStatus.textContent = "Preparando una muestra ligera; no se guardará en la Biblioteca.";
    releaseRenderedPreview();
    try {
      const response = await fetch(`/api/jobs/${jid}/review/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          version,
          candidate_id: card.dataset.candidate,
          start: start.valueAsNumber,
          end: end.valueAsNumber,
          framing: framing.value,
          orientation: requestedOrientation,
          captions,
        }),
      });
      if (!response.ok) {
        const data = await response.json();
        throw new Error(responseError(data, "No se pudo crear la vista previa"));
      }
      const objectUrl = URL.createObjectURL(await response.blob());
      if (state.previewGeneration !== requestVersion || state.reviewJob !== jid || !reviewDialog.open) {
        URL.revokeObjectURL(objectUrl);
        return;
      }
      state.previewObjectUrl = objectUrl;
      state.previewVideo = renderedPreview;
      renderedPreview.src = objectUrl;
      renderedPreview.hidden = false;
      renderedPreview.load();
      previewStatus.textContent = `Vista previa ${requestedOrientation === "vertical" ? "vertical" : "horizontal"} · resolución reducida; la calidad final puede variar.`;
    } catch (error) {
      if (state.previewGeneration === requestVersion) previewStatus.textContent = error.message;
    } finally {
      if (state.previewGeneration === requestVersion) {
        state.previewBusy = false;
        previewButton.disabled = false;
      }
    }
  });
  const reason = control("input", "reason");
  reason.maxLength = 250;
  reason.placeholder = "Detalle opcional";
  reason.value = draft?.reason ?? "";
  const reasonCode = control("select", "reason_code");
  reasonCode.add(new Option("Sin motivo específico", ""));
  [
    ["context", "Faltaba contexto"],
    ["hook", "El gancho llegaba tarde"],
    ["framing", "El encuadre no funcionaba"],
    ["captions", "Subtítulos o transcripción"],
    ["interest", "El momento no interesaba"],
    ["other", "Otro motivo"],
  ].forEach(([value, label]) => reasonCode.add(new Option(label, value)));
  reasonCode.value = draft?.reason_code ?? "";

  function timeInput(key) {
    const input = control("input", key);
    input.type = "number";
    input.min = "0";
    input.step = "0.01";
    input.required = true;
    input.addEventListener("input", refreshCaptions);
    return input;
  }
  const start = timeInput("start");
  const end = timeInput("end");
  function refreshCaptions() {
    caption.disabled = start.value !== start.defaultValue || end.value !== end.defaultValue;
  }
    function getCaptionReplacement() {
      return !caption.disabled && caption.value !== caption.dataset.original ? caption.value : null;
    }
  const range = publishingElement("div", "review-range");
  range.append(field("Inicio (s)", start), field("Fin (s)", end));
  const transcript = publishingElement("div", "review-transcript");
  transcript.setAttribute("aria-label", "Transcripción sincronizada");

  function wordControls(option) {
    return (option.words || []).map(word => {
      const node = button(word.w, () => {
        selectReviewWords(timedWords);
        state.reviewEnd = Number(end.value);
        reviewVideo.currentTime = word.s;
      });
      node.className = "review-word";
      return { ...word, token: node };
    });
  }

  let timedWords = [];
  const choices = publishingElement("div", "review-variants");
  function useVariant(option, saved) {
    selected = option;
    card.dataset.variant = option.id;
    for (const input of [start, end]) {
      const key = input.dataset.field;
      input.defaultValue = option[key].toFixed(2);
      input.value = saved?.[key] ?? input.defaultValue;
    }
    caption.dataset.original = (option.transcript || "").slice(0, 5000);
    caption.value = saved?.captions ?? caption.dataset.original;
    refreshCaptions();
    if (state.reviewWords === timedWords && timedWords.length) selectReviewWords([]);
    timedWords = wordControls(option);
    transcript.replaceChildren(...timedWords.map(item => item.token));
    choices.querySelectorAll("[data-use-variant]").forEach(element => {
      const active = element.dataset.useVariant === option.id;
      element.setAttribute("aria-pressed", String(active));
      element.textContent = active ? "En tu edición" : "Usar este corte";
    });
  }

  for (const option of variants) {
    const tile = publishingElement("section", "review-variant");
    const length = (option.end - option.start).toFixed(1);
    tile.append(publishingElement("strong", "", option.label + " · " + length + " s"));
    if (option.id === recommended.id && variants.length > 1) {
      const preference = preferences.find(item => item.id === option.id);
      tile.append(publishingElement("small", "", preference
        ? "Sugerido por tus ajustes en " + preference.sources + " vídeos"
        : "Recomendado: conserva el corte evaluado por el analizador"));
    }
    if (option.explanation) {
      const tradeoff = option.id === "extend_end" ? "Añade: " : "Deja fuera: ";
      tile.append(publishingElement("p", "", option.explanation + " " + tradeoff + "«" + option.evidence + "»"));
    }
    const use = button("", () => {
      if (selected.id === option.id) return;
      const edited = caption.value !== caption.dataset.original || caption.disabled;
      if (!edited || window.confirm("Al cambiar de corte se restablecen los tiempos y los subtítulos editados. ¿Cambiar?")) {
        useVariant(option);
      }
    });
    use.dataset.useVariant = option.id;
    tile.append(button("Escuchar y ver", () => playCut(option.start, option.end,
      selected.id === option.id ? timedWords : [])), use);
    choices.append(tile);
  }
  useVariant(selected, draft);

  const previewActions = publishingElement("div", "review-buttons");
  previewActions.append(button("Reproducir mi edición", () => playCut(start.valueAsNumber, end.valueAsNumber, timedWords)));
  for (const [label, fraction] of [["Inicio", 0], ["Mitad", 0.5], ["Cierre", 0.9]]) {
    previewActions.append(button(label, () => {
      if (!validCut(start.valueAsNumber, end.valueAsNumber)) return;
      selectReviewWords(timedWords);
      reviewVideo.pause();
      state.reviewEnd = null;
      reviewVideo.currentTime = start.valueAsNumber + fraction * (end.valueAsNumber - start.valueAsNumber);
    }));
  }
  const framingCheck = publishingElement("p", "field-hint");
  framingCheck.setAttribute("role", "status");
  const inspect = button("Comprobar rostros en 9:16", async () => {
    if (!validCut(start.valueAsNumber, end.valueAsNumber)) return;
    const query = new URLSearchParams({ start: start.value, end: end.value });
    inspect.disabled = true;
    framingCheck.textContent = "Comprobando tres instantes…";
    try {
      const response = await fetch("/api/jobs/" + state.reviewJob + "/review/framing?" + query);
      const data = await response.json();
      if (!response.ok) throw new Error(responseError(data, "No se pudo comprobar el encuadre"));
      if (query.get("start") !== start.value || query.get("end") !== end.value) {
        framingCheck.textContent = "";
        return;
      }
      const readings = data.samples.map(sample => sample.phase + ": " +
        (sample.faces == null ? "sin muestra" : sample.faces === 0 ? "sin rostro detectado"
          : sample.outside ? sample.outside + " fuera del recorte" : "rostros dentro"));
      framingCheck.textContent = readings.join(" · ") +
        (data.suggest_fit ? ". Considera conservar todo el plano." : ". Es una comprobación indicativa.");
    } catch (error) {
      framingCheck.textContent = error.message;
    } finally {
      inspect.disabled = false;
    }
  });
  for (const input of [start, end]) input.addEventListener("input", () => framingCheck.replaceChildren());
  card.append(publishingElement("legend", "", "Candidato " + (index + 1)), choices,
    field("Exportar este clip", accepted), field("Título", title), range, previewActions,
    field("Formato de exportación", orientation), field("Encuadre", framing),
    publishingElement("small", "field-hint",
      "En horizontal se conserva el plano. Llenar pantalla recorta los bordes; no estira el vídeo."),
    previewOrientationField, previewButton, previewStatus, renderedPreview,
    inspect, framingCheck, transcript, field("Subtítulos", caption),
    publishingElement("small", "field-hint",
      "Al corregir subtítulos, conserva el número de palabras. Otros límites usan la transcripción automática."),
    field("Motivo principal (opcional)", reasonCode), field("Detalle adicional", reason));
  return card;
}

function validCut(start, end) {
  if (Number.isFinite(start) && Number.isFinite(end) && end > start && start >= 0) return true;
  toast("Selecciona un inicio y un fin válidos.");
  return false;
}

async function playCut(start, end, words) {
  if (!validCut(start, end)) return;
  try {
    selectReviewWords(words);
    state.reviewEnd = end;
    reviewVideo.currentTime = start;
    await reviewVideo.play();
  } catch {
    toast("Prueba la vista previa compatible.");
  }
}

function updateReviewGuide() {
  const guide = document.getElementById("reviewGuide");
  guide.hidden = !document.getElementById("showReviewGuide").checked || !reviewVideo.videoWidth;
  if (guide.hidden) return;
  const scale = Math.min(reviewVideo.clientWidth / reviewVideo.videoWidth,
    reviewVideo.clientHeight / reviewVideo.videoHeight);
  const height = reviewVideo.videoHeight * scale;
  guide.style.height = height + "px";
  guide.style.width = Math.min(height * 9 / 16, reviewVideo.videoWidth * scale) + "px";
}

reviewVideo.addEventListener("loadedmetadata", updateReviewGuide);
document.getElementById("showReviewGuide").addEventListener("change", updateReviewGuide);
new ResizeObserver(updateReviewGuide).observe(reviewVideo);

function selectReviewWords(words) {
  state.reviewActive?.classList.remove("active");
  state.reviewActive = null;
  state.reviewWords = words;
}

function releaseRenderedPreview() {
  if (state.previewVideo) {
    state.previewVideo.pause();
    state.previewVideo.removeAttribute("src");
    state.previewVideo.load();
    state.previewVideo.hidden = true;
  }
  if (state.previewObjectUrl) URL.revokeObjectURL(state.previewObjectUrl);
  state.previewVideo = null;
  state.previewObjectUrl = null;
}

async function openReview(jid) {
  try {
    const base = "/api/jobs/" + jid;
    const response = await fetch(base + "/review");
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo abrir la revisión"));
    state.reviewJob = jid;
    state.reviewVersion = data.version;
    document.getElementById("reviewNote").textContent = data.selection_note || "";
    const drafts = new Map(data.draft.map(item => [item.candidate_id, item]));
    document.getElementById("reviewCandidates").replaceChildren(...data.candidates.map(
      (candidate, index) => reviewCard(candidate, index, drafts.get(candidate.candidate_id), data.preferences)
    ));
    reviewVideo.src = base + "/preview";
    document.getElementById("reviewProxy").disabled = false;
    if (!reviewDialog.open) reviewDialog.showModal();
  } catch (error) {
    toast(error.message);
  }
}

document.getElementById("closeReview").addEventListener("click", () => reviewDialog.close());
document.getElementById("reviewProxy").addEventListener("click", event => {
  event.currentTarget.disabled = true;
  reviewVideo.src = "/api/jobs/" + state.reviewJob + "/preview?proxy=true";
});
reviewDialog.addEventListener("close", () => {
  state.previewGeneration += 1;
  state.previewBusy = false;
  releaseRenderedPreview();
  selectReviewWords([]);
  state.reviewEnd = null;
  reviewVideo.pause();
  reviewVideo.removeAttribute("src");
  reviewVideo.load();
});
reviewVideo.addEventListener("timeupdate", () => {
  const time = reviewVideo.currentTime;
  const active = state.reviewWords.find(word => word.s <= time && time < word.e)?.token;
  if (active !== state.reviewActive) {
    state.reviewActive?.classList.remove("active");
    active?.classList.add("active");
    state.reviewActive = active;
  }
  if (state.reviewEnd !== null && reviewVideo.currentTime >= state.reviewEnd) {
    reviewVideo.pause();
    state.reviewEnd = null;
  }
});

const reviewForm = document.getElementById("reviewForm");
const draftButton = document.getElementById("saveReviewDraft");
const exportButton = document.getElementById("approveReview");

async function saveReview(draft) {
  if (state.reviewBusy || !reviewForm.reportValidity()) return;
  const decisions = [...reviewForm.querySelectorAll("[data-candidate]")].map(card => {
    const get = key => card.querySelector('[data-field="' + key + '"]');
    const captions = get("captions");
    const time = key => get(key).value === get(key).defaultValue ? null : get(key).valueAsNumber;
    return {
      candidate_id: card.dataset.candidate,
      variant_id: card.dataset.variant,
      approved: get("approved").checked,
      start: time("start"),
      end: time("end"),
      title: get("title").value.trim(),
      framing: get("framing").value,
      orientation: get("orientation").value,
      reason: get("reason").value,
      reason_code: get("reason_code").value || null,
      captions: !captions.disabled && captions.value !== captions.dataset.original ? captions.value : null,
    };
  });
  const jid = state.reviewJob;
  state.reviewBusy = draftButton.disabled = exportButton.disabled = true;
  try {
    const response = await fetch("/api/jobs/" + jid + "/review" + (draft ? "/draft" : ""), {
      method: draft ? "PUT" : "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decisions, version: state.reviewVersion }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo guardar la revisión"));
    if (draft) {
      if (state.reviewJob === jid) state.reviewVersion = data.version;
      toast("Borrador guardado. No se inició ningún render.");
    } else {
      if (state.reviewJob === jid) reviewDialog.close();
      toast(data.approved ? data.approved + " clips en la cola de exportación" : "Revisión guardada, sin exportaciones");
      await loadJobs();
    }
  } catch (error) {
    toast(error.message);
  } finally {
    state.reviewBusy = draftButton.disabled = exportButton.disabled = false;
  }
}

draftButton.addEventListener("click", () => saveReview(true));
reviewForm.addEventListener("submit", event => {
  event.preventDefault();
  saveReview(false);
});
