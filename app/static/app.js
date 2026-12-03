const state = {
  file: null,
  performanceRecords: [],
  publishingClips: [],
  publishingProviders: [],
  publishingSelectedKey: "",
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

const publishingStatusLabels = {
  queued: "En cola",
  uploading: "Subiendo",
  published: "Publicado",
  failed: "Revisar",
  interrupted: "Interrumpido",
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
    const card = publishingElement("article", "publishing-provider");
    const header = publishingElement("div", "publishing-provider-heading");
    const identity = publishingElement("div");
    identity.append(
      publishingElement("strong", "", provider.label),
      publishingElement(
        "small",
        "",
        provider.account
          ? `Conectada como ${provider.account.username}`
          : provider.configured ? "Credenciales guardadas · cuenta pendiente" : "Configura tu aplicación de desarrollador"
      )
    );
    const badge = publishingElement(
      "span",
      `provider-status ${provider.connected ? "connected" : ""}`,
      provider.connected ? "CONECTADA" : provider.configured ? "LISTA PARA AUTORIZAR" : "CONFIGURAR"
    );
    header.append(identity, badge);
    card.append(header);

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
    if (provider.configured && !provider.connected) {
      const connect = publishingElement("a", "secondary-button", "Autorizar cuenta");
      connect.href = `/api/publishing/oauth/${encodeURIComponent(provider.platform)}/start`;
      actions.append(connect);
    }
    if (provider.connected) {
      const disconnect = publishingElement("button", "secondary-button", "Desconectar");
      disconnect.type = "button";
      disconnect.dataset.disconnect = provider.platform;
      actions.append(disconnect);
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
  container.querySelectorAll("[data-disconnect]").forEach(button => {
    button.addEventListener("click", disconnectProvider);
  });
}

function renderPublishingDestinations(providers) {
  const container = document.getElementById("publishingDestinations");
  container.replaceChildren();
  providers.forEach(provider => {
    const row = publishingElement("div", "publishing-destination");
    const label = publishingElement("label", "publishing-destination-check");
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = provider.platform;
    checkbox.dataset.publishPlatform = provider.platform;
    checkbox.disabled = !provider.connected;
    label.append(checkbox, publishingElement("span", "", provider.label));
    const privacyLabel = publishingElement("label", "publishing-privacy", "Privacidad");
    const privacy = document.createElement("select");
    privacy.dataset.publishPrivacy = provider.platform;
    privacy.disabled = !provider.connected;
    const options = provider.account?.privacy_options || [];
    if (provider.platform === "tiktok") {
      const placeholder = document.createElement("option");
      placeholder.value = "";
      placeholder.textContent = "Selecciona privacidad";
      placeholder.disabled = true;
      placeholder.selected = true;
      privacy.append(placeholder);
    }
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
    if (provider.platform !== "tiktok" && options.includes("private")) {
      privacy.value = "private";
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
      publishingElement("strong", "", `${job.platform_label} · ${job.title}`),
      publishingElement("small", "", `${job.project} / ${job.clip_file} · ${formatDate(job.created_at.slice(0, 10))}`)
    );
    if (job.error) main.append(publishingElement("small", "publishing-job-error", job.error));
    if (job.remote_id) main.append(publishingElement("small", "", `ID de publicación: ${job.remote_id}`));
    row.append(status, main);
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
    renderPublishingProviders(data.providers);
    renderPublishingDestinations(data.providers);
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
    document.getElementById("publishingConsent").onchange = updatePublishButton;
    document.getElementById("publishingForm").onsubmit = submitApprovedPublication;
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

async function disconnectProvider(event) {
  const button = event.currentTarget;
  const platform = button.dataset.disconnect;
  if (!window.confirm(`¿Desconectar ${platform}? Se borrará de este equipo el token guardado; no se revocará desde la plataforma.`)) return;
  button.disabled = true;
  try {
    const response = await fetch(`/api/publishing/accounts/${encodeURIComponent(platform)}`, { method: "DELETE" });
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
    return privacy && privacy.value;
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
  if (!selected || !platforms.length || !document.getElementById("publishingConsent").checked) return;
  const names = platforms.map(platform =>
    state.publishingProviders.find(provider => provider.platform === platform)?.label || platform
  );
  const privacy = Object.fromEntries(platforms.map(platform => [
    platform,
    document.querySelector(`[data-publish-privacy="${platform}"]`).value,
  ]));
  if (!window.confirm(
    `Vas a subir "${selected.title}" a ${names.join(", ")}.\n\n` +
    "Al continuar, el vídeo y el texto se enviarán a esas plataformas. ¿Confirmas la publicación?"
  )) return;

  const button = document.getElementById("publishButton");
  button.disabled = true;
  button.querySelector("span").textContent = "Enviando a la cola…";
  try {
    const response = await fetch("/api/publishing/publish", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        request_id: crypto.randomUUID(),
        project: selected.project,
        clip_file: selected.clip_file,
        clip_id: selected.clip_id,
        platforms,
        title: document.getElementById("publishingTitle").value.trim(),
        caption: document.getElementById("publishingCaption").value.trim(),
        privacy,
        brand_content_toggle: platforms.includes("tiktok")
          && document.getElementById("publishingThirdPartyBrand").checked,
        brand_organic_toggle: platforms.includes("tiktok")
          && document.getElementById("publishingOwnBrand").checked,
        confirmed: true,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(responseError(data, "No se pudo iniciar la publicación"));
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
  if (viewId === "performanceView") {
    loadPerformance();
    loadPublishing();
  }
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
setInterval(loadStatus, 10000);
setInterval(loadJobs, 3000);
setInterval(() => {
  if (document.getElementById("performanceView").classList.contains("active")) loadPublishingJobs();
}, 5000);

const publishingQuery = new URLSearchParams(window.location.search);
if (publishingQuery.has("publishing_connected")) {
  toast(`Cuenta conectada · ${publishingQuery.get("publishing_connected")}`);
  window.history.replaceState({}, "", window.location.pathname);
  loadPublishing();
} else if (publishingQuery.has("publishing_error")) {
  toast(`No se pudo completar la conexión con ${publishingQuery.get("publishing_error")}. Revisa la configuración y permisos.`);
  window.history.replaceState({}, "", window.location.pathname);
  loadPublishing();
}
