(() => {
  const state = {
    aspect_ratio: "auto",
    style: "dynamic",
    transition: "crossfade",
    audio_mode: "keep_fade",
    pickerSessionId: null,
    media: [],
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  function setFeedback(msg, isError = false) {
    const el = $("#source-feedback");
    el.textContent = msg || "";
    el.classList.toggle("error", Boolean(isError));
  }

  async function api(url, options = {}) {
    const res = await fetch(url, options);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `請求失敗 (${res.status})`);
    }
    return data;
  }

  // --- Status & Setup drawer ---
  async function loadStatus() {
    try {
      const data = await api("/api/status");
      const gp = data.google_photos;
      const gd = data.google_drive;

      const gpChip = $("#status-gphotos");
      if (gp.connected) {
        gpChip.textContent = "相簿：已連線";
        gpChip.className = "status-chip ok";
      } else if (gp.oauth_configured) {
        gpChip.textContent = "相簿：待授權";
        gpChip.className = "status-chip warn";
      } else {
        gpChip.textContent = "相簿：待設 OAuth";
        gpChip.className = "status-chip warn";
      }

      const gdChip = $("#status-gdrive");
      if (gd.connected) {
        gdChip.textContent = `硬碟：${gd.mode === "gdrive_cli" ? "CLI 已連線" : "已連線"}`;
        gdChip.className = "status-chip ok";
      } else {
        gdChip.textContent = "硬碟：未連線";
        gdChip.className = "status-chip warn";
      }

      $("#setup-gphotos-note").textContent = gp.api_note;
      $("#setup-redirect").textContent = gp.redirect_uri;
      $("#setup-folder-name").textContent = gd.output_folder_name || "google 相簿影片生成器";
      if (gd.output_folder_url) {
        $("#setup-folder-link").href = gd.output_folder_url;
      }
      $("#setup-mcp-url").textContent = `${window.location.origin}/mcp`;
      $("#setup-ext-mcp").textContent = gp.external_mcp_configured
        ? `外部 MCP 橋接：${gp.external_mcp_url}`
        : "外部 MCP 橋接：未設定（可於 .env 設定 EXTERNAL_GPHOTOS_MCP_URL）";

      if (gd.connected) {
        loadDriveFolders();
      } else {
        $("#gdrive-folder-select").innerHTML = `<option value="">尚未連接 Google 雲端硬碟</option>`;
      }
    } catch (err) {
      setFeedback(`狀態讀取失敗：${err.message}`, true);
    }
  }

  async function loadDriveFolders() {
    try {
      const data = await api("/api/gdrive/folders");
      const sel = $("#gdrive-folder-select");
      if (!data.folders.length) {
        sel.innerHTML = `<option value="">找不到資料夾</option>`;
        return;
      }
      sel.innerHTML = data.folders
        .map((f) => `<option value="${f.id}">${escapeHtml(f.name)}</option>`)
        .join("");
    } catch (err) {
      $("#gdrive-folder-select").innerHTML = `<option value="">載入失敗</option>`;
    }
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  // --- Media List Rendering ---
  async function loadMedia() {
    const data = await api("/api/media");
    state.media = data.items || [];
    renderMediaList();
  }

  function renderMediaList() {
    const list = $("#media-list");
    $("#media-count").textContent = state.media.length;
    if (!state.media.length) {
      list.innerHTML = `<p class="empty-state">尚未匯入素材。請從上方 Google 相簿、雲端硬碟或手機相簿加入照片與影片。</p>`;
      return;
    }
    list.innerHTML = state.media
      .map((item, idx) => {
        const tag = item.kind === "video" ? `影片 · ${item.duration}s` : "照片";
        const srcLabel =
          item.source === "google_photos"
            ? "相簿"
            : item.source === "google_drive"
            ? "硬碟"
            : "上傳";
        return `
          <div class="media-item" data-id="${item.id}">
            <img class="media-thumb" src="${item.thumbnail_url}" alt="${escapeHtml(item.name)}" loading="lazy" />
            <div class="media-meta">
              <p class="media-name">${escapeHtml(item.name)}</p>
              <p class="media-sub">${tag} · ${item.width}×${item.height} · ${srcLabel}</p>
            </div>
            <div class="media-actions">
              <button type="button" class="icon-btn move-up" data-idx="${idx}" title="往前移" ${idx === 0 ? "disabled" : ""}>↑</button>
              <button type="button" class="icon-btn move-down" data-idx="${idx}" title="往後移" ${idx === state.media.length - 1 ? "disabled" : ""}>↓</button>
              <button type="button" class="icon-btn del remove-item" data-id="${item.id}" title="移除">×</button>
            </div>
          </div>
        `;
      })
      .join("");

    $$(".move-up").forEach((btn) =>
      btn.addEventListener("click", () => moveItem(Number(btn.dataset.idx), -1))
    );
    $$(".move-down").forEach((btn) =>
      btn.addEventListener("click", () => moveItem(Number(btn.dataset.idx), 1))
    );
    $$(".remove-item").forEach((btn) =>
      btn.addEventListener("click", async () => {
        await api(`/api/media/${btn.dataset.id}`, { method: "DELETE" });
        await loadMedia();
      })
    );
  }

  async function moveItem(idx, delta) {
    const target = idx + delta;
    if (target < 0 || target >= state.media.length) return;
    const order = state.media.map((m) => m.id);
    const [moved] = order.splice(idx, 1);
    order.splice(target, 0, moved);
    await api("/api/media/reorder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ order }),
    });
    await loadMedia();
  }

  // --- Tabs & Controls ---
  $$(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".tab").forEach((b) => {
        b.classList.toggle("active", b === btn);
        b.setAttribute("aria-selected", String(b === btn));
      });
      const target = btn.dataset.tab;
      $$(".tab-panel").forEach((p) => {
        p.classList.toggle("active", p.id === `tab-${target}`);
      });
    });
  });

  $$(".seg-group").forEach((group) => {
    const key = group.dataset.group;
    group.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        group.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
        state[key] = btn.dataset.value;
      });
    });
  });

  const slider = $("#duration-slider");
  slider.addEventListener("input", () => {
    $("#duration-value").textContent = `${Number(slider.value).toFixed(1)} 秒`;
  });

  // Setup drawer
  $("#toggle-setup-btn").addEventListener("click", () => {
    const drawer = $("#setup-drawer");
    const open = drawer.classList.toggle("hidden");
    $("#toggle-setup-btn").setAttribute("aria-expanded", String(!open));
  });
  $("#close-setup-btn").addEventListener("click", () => {
    $("#setup-drawer").classList.add("hidden");
    $("#toggle-setup-btn").setAttribute("aria-expanded", "false");
  });

  // --- Google Photos Actions ---
  $("#gphotos-auth-btn").addEventListener("click", async () => {
    try {
      const data = await api("/api/auth/google/start");
      window.location.href = data.auth_url;
    } catch (err) {
      setFeedback(err.message, true);
    }
  });

  $("#gphotos-pick-btn").addEventListener("click", async () => {
    try {
      setFeedback("正在建立 Google 相簿選取階段…");
      const data = await api("/api/gphotos/picker/start", { method: "POST" });
      state.pickerSessionId = data.session_id;
      $("#picker-open-link").href = data.picker_uri;
      $("#picker-box").classList.remove("hidden");
      setFeedback("請點擊「開啟 Google 相簿選取頁」勾選素材，完成後再回來匯入。");
    } catch (err) {
      setFeedback(err.message, true);
    }
  });

  $("#picker-import-btn").addEventListener("click", async () => {
    if (!state.pickerSessionId) return;
    try {
      setFeedback("正在下載已選取的 Google 相簿素材…");
      const data = await api(`/api/gphotos/picker/${state.pickerSessionId}/import`, {
        method: "POST",
      });
      await loadMedia();
      setFeedback(`已匯入 ${data.count} 個 Google 相簿素材。`);
    } catch (err) {
      setFeedback(err.message, true);
    }
  });

  // --- Google Drive Actions ---
  $("#gdrive-refresh-btn").addEventListener("click", loadDriveFolders);
  $("#gdrive-import-btn").addEventListener("click", async () => {
    const folderId = $("#gdrive-folder-select").value;
    if (!folderId) {
      setFeedback("請先選擇一個 Google 雲端硬碟資料夾。", true);
      return;
    }
    const btn = $("#gdrive-import-btn");
    btn.disabled = true;
    try {
      setFeedback("正在從 Google 雲端硬碟下載照片與影片…");
      const data = await api("/api/gdrive/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folder_id: folderId }),
      });
      await loadMedia();
      setFeedback(`已從雲端硬碟匯入 ${data.count} 個素材。`);
    } catch (err) {
      setFeedback(err.message, true);
    } finally {
      btn.disabled = false;
    }
  });

  // --- Local Upload ---
  $("#file-input").addEventListener("change", async (e) => {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    try {
      setFeedback(`正在上傳 ${files.length} 個檔案…`);
      const data = await api("/api/upload", { method: "POST", body: form });
      await loadMedia();
      setFeedback(`已上傳並加入 ${data.count} 個素材。`);
    } catch (err) {
      setFeedback(err.message, true);
    } finally {
      e.target.value = "";
    }
  });

  $("#clear-media-btn").addEventListener("click", async () => {
    await api("/api/media/clear", { method: "POST" });
    await loadMedia();
    setFeedback("已清空素材時間軸。");
  });

  // --- Render Job ---
  $("#render-btn").addEventListener("click", async () => {
    if (!state.media.length) {
      setFeedback("請先匯入至少 1 個照片或影片素材。", true);
      return;
    }
    const btn = $("#render-btn");
    btn.disabled = true;
    $("#progress-box").classList.remove("hidden");
    $("#progress-bar").style.width = "4%";
    $("#progress-text").textContent = "正在啟動剪輯任務…";
    $("#result-panel").classList.add("hidden");

    try {
      const start = await api("/api/render", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          media_ids: state.media.map((m) => m.id),
          output_filename: $("#filename-input").value.trim() || "相簿精選_5秒短片.mp4",
          duration: Number(slider.value),
          aspect_ratio: state.aspect_ratio,
          style: state.style,
          transition: state.transition,
          title_text: $("#title-input").value.trim(),
          audio_mode: state.audio_mode,
          upload_to_gdrive: $("#upload-drive-toggle").checked,
        }),
      });

      const jobId = start.job_id;
      while (true) {
        await new Promise((r) => setTimeout(r, 700));
        const job = await api(`/api/jobs/${jobId}`);
        $("#progress-bar").style.width = `${Math.round((job.progress || 0) * 100)}%`;
        $("#progress-text").textContent = job.message || "處理中…";
        if (job.status === "done") {
          const r = job.result;
          $("#result-meta").textContent = `${r.width}×${r.height} · ${r.duration_sec}s · ${(r.size_bytes / 1024 / 1024).toFixed(2)} MB`;
          $("#result-video").src = `${r.video_url}?t=${Date.now()}`;
          $("#download-link").href = r.video_url;
          $("#download-link").download = r.filename;
          const driveLink = $("#drive-result-link");
          if (r.gdrive && r.gdrive.web_url) {
            driveLink.href = r.gdrive.web_url;
            driveLink.classList.remove("hidden");
          } else {
            driveLink.classList.add("hidden");
          }
          $("#result-panel").classList.remove("hidden");
          setFeedback("短片剪輯完成！");
          break;
        }
        if (job.status === "error") {
          throw new Error(job.error || job.message || "剪輯失敗");
        }
      }
    } catch (err) {
      $("#progress-text").textContent = `錯誤：${err.message}`;
      setFeedback(err.message, true);
    } finally {
      btn.disabled = false;
    }
  });

  // Boot
  const params = new URLSearchParams(window.location.search);
  if (params.get("auth") === "ok") {
    setFeedback("Google 相簿與雲端硬碟授權完成！");
  } else if (params.get("auth") === "error") {
    setFeedback(`Google 授權失敗：${params.get("msg") || "未知錯誤"}`, true);
  }
  loadStatus();
  loadMedia();
})();
