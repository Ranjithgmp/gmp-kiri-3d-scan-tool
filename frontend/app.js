/**
 * KIRI Photo Scan UI — talks to web_server.py only (same origin).
 * POST /api/scan (multipart), GET /api/status, GET /api/zip-url
 */
const API = "";
const MIN_IMAGES = 20;

const fileInput = document.getElementById("fileInput");
const videoInput = document.getElementById("videoInput");
const drop = document.getElementById("drop");
const dropVideo = document.getElementById("dropVideo");
const videoOpts = document.getElementById("videoOpts");
const frameCountEl = document.getElementById("frameCount");
const previews = document.getElementById("previews");
const countEl = document.getElementById("count");
const clearBtn = document.getElementById("clearBtn");
const uploadBtn = document.getElementById("uploadBtn");
const statusLine = document.getElementById("statusLine");
const actions = document.getElementById("actions");
const downloadLink = document.getElementById("downloadLink");
const uploadProgress = document.getElementById("uploadProgress");
const progressBar = document.getElementById("progressBar");
const progressLabel = document.getElementById("progressLabel");

/** @type {File[]} */
let files = [];
/** @type {File | null} */
let videoFile = null;

function renderPreviews() {
  previews.innerHTML = "";
  if (videoFile) {
    const p = document.createElement("p");
    p.className = "video-note";
    const n = Number(frameCountEl.value) || 60;
    p.textContent = `Video: ${videoFile.name} — ${n} frames will be extracted (evenly spaced) and sent to KIRI.`;
    previews.appendChild(p);
    countEl.textContent = `1 video → ${n} frames`;
    clearBtn.disabled = false;
    uploadBtn.disabled = false;
    return;
  }
  const frag = document.createDocumentFragment();
  const max = 48;
  const slice = files.slice(0, max);
  for (const f of slice) {
    const img = document.createElement("img");
    img.alt = f.name;
    img.src = URL.createObjectURL(f);
    img.onload = () => URL.revokeObjectURL(img.src);
    frag.appendChild(img);
  }
  previews.appendChild(frag);
  const n = files.length;
  let label = `${n} image${n === 1 ? "" : "s"}`;
  if (n > max) {
    label += ` (showing first ${max} thumbnails)`;
  }
  countEl.textContent = label;
  clearBtn.disabled = n === 0;
  uploadBtn.disabled = n === 0;
}

function setVideoMode(on) {
  videoOpts.hidden = !on;
}

function addFiles(fileList) {
  videoFile = null;
  videoInput.value = "";
  setVideoMode(false);
  const next = [...files];
  for (const f of fileList) {
    if (!f.type.startsWith("image/")) continue;
    next.push(f);
  }
  files = next;
  renderPreviews();
}

function setVideoFile(file) {
  if (!file) return;
  files = [];
  fileInput.value = "";
  videoFile = file;
  setVideoMode(true);
  renderPreviews();
}

fileInput.addEventListener("change", () => {
  addFiles(fileInput.files);
  fileInput.value = "";
});

videoInput.addEventListener("change", () => {
  const f = videoInput.files && videoInput.files[0];
  if (f) setVideoFile(f);
  videoInput.value = "";
});

frameCountEl.addEventListener("input", () => {
  if (videoFile) renderPreviews();
});

drop.addEventListener("click", () => fileInput.click());

drop.addEventListener("dragover", (e) => {
  e.preventDefault();
  drop.classList.add("dragover");
});
drop.addEventListener("dragleave", () => drop.classList.remove("dragover"));
drop.addEventListener("drop", (e) => {
  e.preventDefault();
  drop.classList.remove("dragover");
  addFiles(e.dataTransfer.files);
});

dropVideo.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropVideo.classList.add("dragover");
});
dropVideo.addEventListener("dragleave", () => dropVideo.classList.remove("dragover"));
dropVideo.addEventListener("drop", (e) => {
  e.preventDefault();
  dropVideo.classList.remove("dragover");
  const list = e.dataTransfer.files;
  const v = list && list[0];
  if (v && v.type.startsWith("video/")) setVideoFile(v);
});

clearBtn.addEventListener("click", () => {
  files = [];
  videoFile = null;
  videoInput.value = "";
  setVideoMode(false);
  renderPreviews();
  statusLine.textContent = "";
  actions.classList.add("hidden");
  uploadProgress.classList.add("hidden");
});

function buildFormData() {
  const fd = new FormData();
  if (videoFile) {
    fd.append("video", videoFile, videoFile.name);
    let n = Math.min(300, Math.max(20, Number(frameCountEl.value) || 60));
    frameCountEl.value = String(n);
    fd.append("frameCount", String(n));
  } else {
    for (const f of files) {
      fd.append("images", f, f.name);
    }
  }
  fd.append("modelQuality", document.getElementById("modelQuality").value);
  fd.append("textureQuality", document.getElementById("textureQuality").value);
  fd.append("fileFormat", document.getElementById("fileFormat").value);
  fd.append("isMask", document.getElementById("isMask").checked ? "1" : "0");
  fd.append("textureSmoothing", document.getElementById("textureSmoothing").checked ? "1" : "0");
  return fd;
}

async function parseJsonResponse(res) {
  const text = await res.text();
  try {
    return JSON.parse(text);
  } catch {
    throw new Error(text.slice(0, 200) || `HTTP ${res.status}`);
  }
}

/**
 * POST multipart with upload progress (XHR).
 * @returns {Promise<{ ok: boolean, serialize?: string, error?: string }>}
 */
function postScanWithProgress(formData) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API}/api/scan`);
    xhr.upload.onprogress = (ev) => {
      if (!ev.lengthComputable) return;
      const pct = Math.round((100 * ev.loaded) / ev.total);
      progressBar.style.width = `${pct}%`;
      progressLabel.textContent = `Uploading… ${pct}%`;
    };
    xhr.onload = () => {
      try {
        const data = JSON.parse(xhr.responseText || "{}");
        if (xhr.status >= 200 && xhr.status < 300 && data.ok) {
          resolve(data);
        } else {
          resolve({
            ok: false,
            error: data.error || `HTTP ${xhr.status}`,
          });
        }
      } catch {
        reject(new Error(xhr.responseText?.slice(0, 200) || `HTTP ${xhr.status}`));
      }
    };
    xhr.onerror = () => reject(new Error("Network error during upload"));
    xhr.send(formData);
  });
}

async function pollStatus(serialize) {
  const r = await fetch(
    `${API}/api/status?serialize=${encodeURIComponent(serialize)}`
  );
  const j = await parseJsonResponse(r);
  if (!j.ok) throw new Error(j.error || "status failed");
  return j;
}

async function getZipUrl(serialize) {
  const r = await fetch(
    `${API}/api/zip-url?serialize=${encodeURIComponent(serialize)}`
  );
  const j = await parseJsonResponse(r);
  if (!j.ok) throw new Error(j.error || "zip url failed");
  return j.modelUrl;
}

uploadBtn.addEventListener("click", async () => {
  actions.classList.add("hidden");
  statusLine.textContent = "";

  if (!videoFile && files.length === 0) {
    statusLine.textContent = "Add images or one video.";
    return;
  }

  if (!videoFile && files.length < MIN_IMAGES) {
    statusLine.textContent = `KIRI requires at least ${MIN_IMAGES} images; you have ${files.length}. Or upload a video.`;
    return;
  }

  uploadBtn.disabled = true;
  clearBtn.disabled = true;
  uploadProgress.classList.remove("hidden");
  progressBar.style.width = "0%";
  progressLabel.textContent = "Uploading…";

  try {
    const formData = buildFormData();
    const data = await postScanWithProgress(formData);

    if (!data.ok) {
      throw new Error(data.error || "Upload failed");
    }

    const serialize = data.serialize;
    uploadProgress.classList.add("hidden");
    const cnt = data.imageCount ?? (videoFile ? Number(frameCountEl.value) : files.length);
    statusLine.textContent = `Job started (${cnt} images to KIRI). id=${serialize}\nWaiting for KIRI ...`;

    let delay = 3000;
    for (;;) {
      await new Promise((r) => setTimeout(r, delay));
      const st = await pollStatus(serialize);
      statusLine.textContent = `id=${serialize}\n${st.label} (status ${st.status})`;

      if (st.status === 2) {
        const url = await getZipUrl(serialize);
        downloadLink.href = url;
        downloadLink.download = `kiri_${serialize}.zip`;
        actions.classList.remove("hidden");
        break;
      }
      if (st.status === 1) throw new Error("KIRI reported failure (status 1).");
      if (st.status === 4) throw new Error("Job expired (status 4).");
      delay = Math.min(delay + 1000, 15000);
    }
  } catch (e) {
    uploadProgress.classList.add("hidden");
    statusLine.textContent = `Error: ${e instanceof Error ? e.message : String(e)}`;
  } finally {
    const has = videoFile || files.length > 0;
    uploadBtn.disabled = !has;
    clearBtn.disabled = !has;
  }
});
