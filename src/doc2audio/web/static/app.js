const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("fileInput");
const dropTitle = document.getElementById("dropTitle");
const voiceSelect = document.getElementById("voiceSelect");
const langSelect = document.getElementById("langSelect");
const formatSelect = document.getElementById("formatSelect");
const speedInput = document.getElementById("speedInput");
const speedValue = document.getElementById("speedValue");
const workersSelect = document.getElementById("workersSelect");
const exportChapters = document.getElementById("exportChapters");
const normNumbers = document.getElementById("normNumbers");
const normLoudness = document.getElementById("normLoudness");
const submitBtn = document.getElementById("submitBtn");
const formError = document.getElementById("formError");
const convertForm = document.getElementById("convertForm");
const jobsList = document.getElementById("jobsList");
const refreshBtn = document.getElementById("refreshBtn");
const activePlayerBox = document.getElementById("activePlayerBox");
const playerTitle = document.getElementById("playerTitle");
const playerSub = document.getElementById("playerSub");
const audioPlayer = document.getElementById("audioPlayer");

const outputDirInput = document.getElementById("outputDirInput");
const browseDirBtn = document.getElementById("browseDirBtn");
const saveDirBtn = document.getElementById("saveDirBtn");
const openBaseDirBtn = document.getElementById("openBaseDirBtn");
const storageStats = document.getElementById("storageStats");
const storageMsg = document.getElementById("storageMsg");
const clearCacheBtn = document.getElementById("clearCacheBtn");
const clearJobsBtn = document.getElementById("clearJobsBtn");

let selectedFile = null;

function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let idx = 0;
  let val = bytes;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx++;
  }
  return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}

function showStorageMessage(text, isError = false) {
  storageMsg.textContent = text;
  storageMsg.style.color = isError ? "var(--danger)" : "var(--success)";
}

async function loadSettings() {
  try {
    const res = await fetch("/api/settings");
    const data = await res.json();
    if (document.activeElement !== outputDirInput) {
      outputDirInput.value = data.output_dir || "";
    }
    storageStats.textContent =
      `Cache: ${formatBytes(data.cache_size_bytes)} (${data.cache_files} trechos) | ` +
      `Temporarios de jobs: ${formatBytes(data.jobs_size_bytes)} (${data.cleanable_jobs} limpaveis)`;
    if (workersSelect && data.default_workers) {
      const autoOption = workersSelect.querySelector('option[value="auto"]');
      if (autoOption) {
        autoOption.textContent = `Automatico (${data.default_workers} paralelos)`;
      }
    }
  } catch (err) {
    console.error(err);
  }
}

async function openFolder(path = null) {
  try {
    const res = await fetch("/api/open-folder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Nao foi possivel abrir a pasta.");
    }
  } catch (err) {
    showStorageMessage(err.message, true);
  }
}

browseDirBtn.addEventListener("click", async () => {
  showStorageMessage("Abrindo seletor de pastas do Windows...");
  try {
    const res = await fetch("/api/settings/browse", { method: "POST" });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Erro ao abrir seletor.");
    }
    const data = await res.json();
    if (data.selected) {
      outputDirInput.value = data.selected;
      showStorageMessage(`Pasta de destino atualizada para: ${data.selected}`);
      await loadSettings();
    } else {
      showStorageMessage("");
    }
  } catch (err) {
    showStorageMessage(err.message, true);
  }
});

saveDirBtn.addEventListener("click", async () => {
  const val = outputDirInput.value.trim();
  if (!val) {
    showStorageMessage("Informe um caminho valido.", true);
    return;
  }
  try {
    const res = await fetch("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ output_dir: val }),
    });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Erro ao salvar pasta.");
    }
    const data = await res.json();
    outputDirInput.value = data.output_dir;
    showStorageMessage(`Pasta de destino salva: ${data.output_dir}`);
    await loadSettings();
  } catch (err) {
    showStorageMessage(err.message, true);
  }
});

openBaseDirBtn.addEventListener("click", () => openFolder(outputDirInput.value.trim() || null));

clearCacheBtn.addEventListener("click", async () => {
  try {
    const res = await fetch("/api/storage/cache", { method: "DELETE" });
    const data = await res.json();
    showStorageMessage(
      `Cache limpo: ${data.removed_files} arquivos removidos (${formatBytes(data.freed_bytes)} liberados).`
    );
    await loadSettings();
  } catch (err) {
    showStorageMessage("Erro ao limpar cache.", true);
  }
});

clearJobsBtn.addEventListener("click", async () => {
  try {
    const res = await fetch("/api/storage/jobs", { method: "DELETE" });
    const data = await res.json();
    showStorageMessage(
      `Historico limpo: ${data.removed_jobs} jobs antigos removidos (${formatBytes(data.freed_bytes)} liberados; seus audios finais foram preservados).`
    );
    await loadSettings();
    await fetchJobs();
  } catch (err) {
    showStorageMessage("Erro ao limpar jobs antigos.", true);
  }
});

async function loadVoices() {
  const res = await fetch("/api/voices");
  const voices = await res.json();
  voiceSelect.innerHTML = "";
  const autoOpt = document.createElement("option");
  autoOpt.value = "auto";
  autoOpt.textContent = "Automatico (pelo idioma do documento)";
  voiceSelect.appendChild(autoOpt);

  for (const v of voices) {
    const opt = document.createElement("option");
    opt.value = v.id;
    opt.textContent = `${v.name} — ${v.language}`;
    if (v.id === "pf_dora") opt.selected = true;
    voiceSelect.appendChild(opt);
  }
}

function setFile(file) {
  selectedFile = file;
  if (file) {
    const kb = (file.size / 1024).toFixed(1);
    dropTitle.textContent = `${file.name} (${kb} KB)`;
    submitBtn.disabled = false;
    formError.textContent = "";
  } else {
    dropTitle.textContent = "Arraste um PDF, EPUB, TXT ou Markdown aqui";
    submitBtn.disabled = true;
  }
}

dropzone.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", (e) => setFile(e.target.files[0] || null));

dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("dragover");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  if (e.dataTransfer.files.length > 0) {
    setFile(e.dataTransfer.files[0]);
  }
});

speedInput.addEventListener("input", () => {
  speedValue.textContent = `${parseFloat(speedInput.value).toFixed(2)}x`;
});

convertForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!selectedFile) return;

  submitBtn.disabled = true;
  formError.textContent = "";

  const formData = new FormData();
  formData.append("file", selectedFile);
  formData.append("voice", voiceSelect.value);
  formData.append("language", langSelect.value);
  formData.append("speed", speedInput.value);
  formData.append("output_format", formatSelect.value);
  formData.append("export_chapter_files", exportChapters.checked ? "true" : "false");
  formData.append("normalize_numbers", normNumbers.checked ? "true" : "false");
  formData.append("normalize_loudness", normLoudness.checked ? "true" : "false");
  if (outputDirInput.value.trim()) {
    formData.append("output_dir", outputDirInput.value.trim());
  }
  if (workersSelect && workersSelect.value !== "auto") {
    formData.append("max_workers", workersSelect.value);
  }

  try {
    const res = await fetch("/api/jobs", { method: "POST", body: formData });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Erro ao iniciar conversao.");
    }
    setFile(null);
    fileInput.value = "";
    await fetchJobs();
  } catch (err) {
    formError.textContent = err.message;
    submitBtn.disabled = false;
  }
});

function playAudio(url, title, subtitle) {
  activePlayerBox.classList.remove("hidden");
  playerTitle.textContent = title;
  playerSub.textContent = subtitle;
  audioPlayer.src = url;
  audioPlayer.play().catch(() => {});
}

async function pauseJob(jobId) {
  try {
    const res = await fetch(`/api/jobs/${jobId}/pause`, { method: "POST" });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Erro ao pausar job.");
    }
    showStorageMessage("Pausa solicitada. Os trechos ja sintetizados permanecem salvos em cache.");
    await fetchJobs();
  } catch (err) {
    showStorageMessage(err.message, true);
  }
}

async function resumeJob(jobId) {
  try {
    const res = await fetch(`/api/jobs/${jobId}/resume`, { method: "POST" });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Erro ao retomar job.");
    }
    showStorageMessage("Conversao retomada! Os trechos ja prontos serao reaproveitados do cache.");
    await fetchJobs();
  } catch (err) {
    showStorageMessage(err.message, true);
  }
}

async function deleteJob(jobId) {
  try {
    const res = await fetch(`/api/jobs/${jobId}`, { method: "DELETE" });
    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Erro ao remover job.");
    }
    await fetchJobs();
    await loadSettings();
  } catch (err) {
    showStorageMessage(err.message, true);
  }
}

function renderJobs(jobs) {
  if (!jobs.length) {
    jobsList.innerHTML = `<p class="empty-state">Nenhuma conversao ainda. Envie um arquivo ao lado para comecar.</p>`;
    return;
  }

  jobsList.innerHTML = "";
  for (const job of jobs) {
    const item = document.createElement("div");
    item.className = "job-item";

    const badgeClass =
      job.status === "completed"
        ? "completed"
        : job.status === "failed"
        ? "failed"
        : job.status === "paused"
        ? "paused"
        : "running";

    const meta = `${job.filename} | Voz: ${job.voice} | Idioma: ${job.detected_language} | ${job.output_format.toUpperCase()}`;

    item.innerHTML = `
      <div class="job-head">
        <div>
          <div class="job-title">${job.title || job.filename}</div>
          <div class="job-meta">${meta}</div>
        </div>
        <span class="badge ${badgeClass}">${job.status}</span>
      </div>
      <div class="progress-track">
        <div class="progress-fill" style="width: ${job.progress_percent}%"></div>
      </div>
      <div class="job-meta">
        Trechos: ${job.completed_chunks}/${job.total_chunks} (${job.progress_percent}%)
        ${job.duration_seconds ? ` | Duracao: ${job.duration_seconds.toFixed(1)}s` : ""}
        ${job.chapter_files && job.chapter_files.length ? ` | ${job.chapter_files.length} capitulos ordenados na pasta` : ""}
      </div>
    `;

    if (job.output_dir && job.status === "completed") {
      const folderEl = document.createElement("div");
      folderEl.className = "job-folder";
      folderEl.textContent = `Pasta: ${job.output_dir}`;
      item.appendChild(folderEl);
    }

    if (job.error) {
      const errEl = document.createElement("p");
      errEl.className = "error-msg";
      errEl.textContent = `Erro: ${job.error}`;
      item.appendChild(errEl);
    }

    if (job.chapters && job.chapters.length > 0) {
      const chRow = document.createElement("div");
      chRow.className = "chapters-row";
      for (const ch of job.chapters) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "ch-btn";
        btn.disabled = !ch.audio_ready;
        btn.textContent = ch.audio_ready
          ? `Ouvir Cap. ${ch.index}: ${ch.title.slice(0, 28)}`
          : `Cap. ${ch.index} (${ch.completed_chunks}/${ch.total_chunks})`;
        btn.addEventListener("click", () =>
          playAudio(
            `/api/jobs/${job.job_id}/chapters/${ch.index}/audio`,
            `${job.title} — ${ch.title}`,
            `Capitulo ${ch.index} (${ch.duration_seconds.toFixed(1)}s)`
          )
        );
        chRow.appendChild(btn);
      }
      item.appendChild(chRow);
    }

    const actions = document.createElement("div");
    actions.className = "job-actions";

    const isActive = ["queued", "parsing", "synthesizing", "packaging"].includes(job.status);

    if (isActive) {
      const pauseBtn = document.createElement("button");
      pauseBtn.type = "button";
      pauseBtn.className = "btn-ghost btn-danger-outline";
      pauseBtn.textContent = "Pausar / Interromper";
      pauseBtn.addEventListener("click", () => pauseJob(job.job_id));
      actions.appendChild(pauseBtn);
    }

    if (job.status === "paused" || job.status === "failed") {
      const resumeBtn = document.createElement("button");
      resumeBtn.type = "button";
      resumeBtn.className = "btn-resume";
      resumeBtn.textContent = "Retomar Conversao";
      resumeBtn.addEventListener("click", () => resumeJob(job.job_id));
      actions.appendChild(resumeBtn);
    }

    if (job.status === "completed") {
      const playFull = document.createElement("button");
      playFull.type = "button";
      playFull.className = "btn-ghost";
      playFull.textContent = "Reproduzir Completo";
      playFull.addEventListener("click", () =>
        playAudio(
          `/api/jobs/${job.job_id}/download`,
          job.title || job.filename,
          `Completo (${job.output_format.toUpperCase()})`
        )
      );
      actions.appendChild(playFull);

      if (job.output_dir) {
        const openBtn = document.createElement("button");
        openBtn.type = "button";
        openBtn.className = "btn-ghost";
        openBtn.textContent = "Abrir Pasta do Livro";
        openBtn.addEventListener("click", () => openFolder(job.output_dir));
        actions.appendChild(openBtn);
      }

      const dl = document.createElement("a");
      dl.className = "btn-download";
      dl.href = `/api/jobs/${job.job_id}/download`;
      dl.textContent = `Baixar .${job.output_format}`;
      actions.appendChild(dl);
    }

    if (!isActive) {
      const rmBtn = document.createElement("button");
      rmBtn.type = "button";
      rmBtn.className = "btn-ghost btn-danger-outline";
      rmBtn.textContent = "Remover";
      rmBtn.addEventListener("click", () => deleteJob(job.job_id));
      actions.appendChild(rmBtn);
    }

    if (actions.children.length > 0) {
      item.appendChild(actions);
    }

    jobsList.appendChild(item);
  }
}

async function fetchJobs() {
  try {
    const res = await fetch("/api/jobs");
    const jobs = await res.json();
    renderJobs(jobs);
  } catch (err) {
    console.error(err);
  }
}

refreshBtn.addEventListener("click", () => {
  fetchJobs();
  loadSettings();
});

loadVoices();
loadSettings();
fetchJobs();
setInterval(() => {
  fetchJobs();
  loadSettings();
}, 2500);
