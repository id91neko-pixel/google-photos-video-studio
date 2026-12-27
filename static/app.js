(() => {
  const DEFAULT_TRANSITIONS = [
    { id: "crossfade", name: "淡入淡出", short: "淡入", icon: "◐" },
    { id: "slide_left", name: "左滑切換", short: "左滑", icon: "←" },
    { id: "slide_right", name: "右滑切換", short: "右滑", icon: "→" },
    { id: "wipe_left", name: "向左擦除", short: "擦除", icon: "▤" },
    { id: "zoom_in", name: "縮放推進", short: "縮放", icon: "⊕" },
    { id: "fade_black", name: "黑場過渡", short: "黑場", icon: "▪" },
    { id: "cut", name: "俐落硬切", short: "硬切", icon: "│" },
  ];

  const DEFAULT_EFFECTS = [
    { id: "none", name: "原圖無濾鏡", short: "原圖", icon: "○", css: "none" },
    { id: "warm", name: "暖陽金", short: "暖陽", icon: "☀", css: "sepia(0.28) saturate(1.18) brightness(1.04)" },
    { id: "cool", name: "清新冷藍", short: "冷藍", icon: "❄", css: "hue-rotate(12deg) saturate(1.05) contrast(1.04)" },
    { id: "vintage", name: "復古底片", short: "復古", icon: "🎞", css: "sepia(0.45) contrast(0.95) brightness(0.98)" },
    { id: "bw", name: "經典黑白", short: "黑白", icon: "◑", css: "grayscale(1) contrast(1.12)" },
    { id: "vivid", name: "鮮明色彩", short: "鮮明", icon: "✦", css: "saturate(1.42) contrast(1.08)" },
    { id: "cinematic", name: "電影對比", short: "電影", icon: "◈", css: "contrast(1.22) saturate(0.88) brightness(0.96)" },
    { id: "vignette", name: "暗角柔焦", short: "暗角", icon: "◉", css: "contrast(1.08) brightness(0.95)" },
  ];

  const state = {
    aspect_ratio: "9:16",
    style: "dynamic",
    pickerSessionId: null,
    media: [], // library items from /api/media
    timeline: [], // [{ uid, media_id, duration_sec, trim_start, original_volume, caption, transition_after, transition_duration, effect }]
    transitions: DEFAULT_TRANSITIONS,
    effects: DEFAULT_EFFECTS,
    musicTracks: [],
    selectedBgmId: null,
    previewingBgmId: null,
    bgmVolume: 0.55,
    originalVolume: 1.0,
    pxPerSec: 32,
    selectedType: null, // "clip" | "trans" | null
    selectedIndex: -1,
    playheadSec: 0,
    isPlaying: false,
    playTimer: null,
    lastTickMs: 0,
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const uid = () => `c_${Math.random().toString(36).slice(2, 9)}`;

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setFeedback(msg, isError = false) {
    const el = $("#source-feedback");
    if (!el) return;
    el.textContent = msg || "";
    el.classList.toggle("error", Boolean(isError));
  }

  async function api(url, options = {}) {
    const res = await fetch(url, options);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `請求失敗 (${res.status})`);
    return data;
  }

  function getMediaById(id) {
    return state.media.find((m) => m.id === id) || null;
  }

  function getTransInfo(id) {
    return state.transitions.find((t) => t.id === id) || state.transitions[0];
  }

  function getEffectInfo(id) {
    return state.effects.find((e) => e.id === id) || state.effects[0];
  }

  function fmtTime(sec) {
    const s = Math.max(0, Number(sec) || 0);
    const mins = Math.floor(s / 60);
    const rem = (s % 60).toFixed(1).padStart(4, "0");
    return `${String(mins).padStart(2, "0")}:${rem}`;
  }

  function getTotalDuration() {
    return state.timeline.reduce((acc, c) => acc + Number(c.duration_sec || 0), 0);
  }

  function makeClipFromMedia(item) {
    const isVid = item.kind === "video";
    const dur = isVid ? Math.min(Math.max(1.5, Number(item.duration) || 4), 5.0) : 3.0;
    return {
      uid: uid(),
      media_id: item.id,
      duration_sec: Math.round(dur * 2) / 2,
      trim_start: 0.0,
      original_volume: 1.0,
      caption: "",
      transition_after: "crossfade",
      transition_duration: 0.35,
      effect: "none",
    };
  }

  // --- Status & Setup ---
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
        gdChip.textContent = `硬碟：${gd.mode === "gdrive_cli" ? "CLI" : "已連線"}`;
        gdChip.className = "status-chip ok";
      } else {
        gdChip.textContent = "硬碟：未連線";
        gdChip.className = "status-chip warn";
      }

      $("#setup-gphotos-note").textContent = gp.api_note;
      $("#setup-redirect").textContent = gp.redirect_uri;
      $("#setup-folder-name").textContent = gd.output_folder_name || "google 相簿影片生成器";
      if (gd.output_folder_url) $("#setup-folder-link").href = gd.output_folder_url;
      $("#setup-mcp-url").textContent = `${window.location.origin}/mcp`;
      $("#setup-ext-mcp").textContent = gp.external_mcp_configured
        ? `外部 MCP 橋接：${gp.external_mcp_url}`
        : "外部 MCP 橋接：未設定";

      if (gd.connected) {
        loadDriveFolders();
      } else {
        $("#gdrive-folder-select").innerHTML = `<option value="">尚未連接雲端硬碟</option>`;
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
    } catch {
      $("#gdrive-folder-select").innerHTML = `<option value="">載入失敗</option>`;
    }
  }

  // --- Transitions & Music ---
  async function loadTransitions() {
    try {
      const data = await api("/api/transitions");
      if (Array.isArray(data.transitions) && data.transitions.length) {
        state.transitions = data.transitions;
      }
    } catch {
      // keep default
    }
    renderTransitionLibrary();
    renderInspectorTransOptions();
  }

  function renderTransitionLibrary() {
    const grid = $("#transition-grid");
    const activeId =
      state.selectedType === "trans" && state.timeline[state.selectedIndex]
        ? state.timeline[state.selectedIndex].transition_after
        : null;
    grid.innerHTML = state.transitions
      .map(
        (t) => `
        <button type="button" class="trans-card ${t.id === activeId ? "active" : ""}" data-trans-id="${t.id}">
          <span class="trans-icon">${t.icon}</span>
          <span class="trans-label">${escapeHtml(t.name)}</span>
        </button>`
      )
      .join("");

    grid.querySelectorAll(".trans-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tid = btn.dataset.transId;
        if (state.selectedType === "trans" && state.timeline[state.selectedIndex]) {
          state.timeline[state.selectedIndex].transition_after = tid;
          setFeedback(`已將轉場設為「${getTransInfo(tid).name}」`);
        } else if (state.timeline.length >= 2) {
          // If no junction selected, apply to first junction (or selected clip's outgoing junction)
          const idx =
            state.selectedType === "clip" && state.selectedIndex < state.timeline.length - 1
              ? state.selectedIndex
              : 0;
          state.timeline[idx].transition_after = tid;
          state.selectedType = "trans";
          state.selectedIndex = idx;
          setFeedback(`已插入「${getTransInfo(tid).name}」轉場到第 ${idx + 1} 與第 ${idx + 2} 段之間`);
        } else {
          setFeedback("請先匯入至少 2 段素材才能插入轉場。", true);
          return;
        }
        renderAll();
      });
    });
  }

  function renderInspectorTransOptions() {
    const box = $("#insp-trans-options");
    if (!box) return;
    const activeId =
      state.selectedType === "trans" && state.timeline[state.selectedIndex]
        ? state.timeline[state.selectedIndex].transition_after
        : null;
    box.innerHTML = state.transitions
      .map(
        (t) => `
        <button type="button" class="trans-pill ${t.id === activeId ? "active" : ""}" data-trans-id="${t.id}">
          ${t.icon} ${escapeHtml(t.name)}
        </button>`
      )
      .join("");
    box.querySelectorAll(".trans-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (state.selectedType !== "trans" || !state.timeline[state.selectedIndex]) return;
        state.timeline[state.selectedIndex].transition_after = btn.dataset.transId;
        renderAll();
      });
    });
  }

  async function loadEffects() {
    try {
      const data = await api("/api/effects");
      if (Array.isArray(data.effects) && data.effects.length) {
        state.effects = data.effects;
      }
    } catch {
      // keep default
    }
    renderEffectLibrary();
  }

  function renderEffectLibrary() {
    const grid = $("#effect-grid");
    if (!grid) return;
    const activeId =
      state.selectedType === "clip" && state.timeline[state.selectedIndex]
        ? state.timeline[state.selectedIndex].effect || "none"
        : null;
    grid.innerHTML = state.effects
      .map(
        (fx) => `
        <button type="button" class="trans-card ${fx.id === activeId ? "active" : ""}" data-fx-id="${fx.id}">
          <span class="trans-icon">${fx.icon}</span>
          <span class="trans-label">${escapeHtml(fx.name)}</span>
        </button>`
      )
      .join("");

    grid.querySelectorAll(".trans-card").forEach((btn) => {
      btn.addEventListener("click", () => {
        const fxId = btn.dataset.fxId;
        const info = getEffectInfo(fxId);
        if (!state.timeline.length) {
          setFeedback("請先匯入素材再套用濾鏡效果。", true);
          return;
        }
        if (state.selectedType === "clip" && state.timeline[state.selectedIndex]) {
          state.timeline[state.selectedIndex].effect = fxId;
          setFeedback(`已將第 ${state.selectedIndex + 1} 段套用「${info.name}」`);
        } else {
          state.timeline.forEach((c) => { c.effect = fxId; });
          setFeedback(`已將「${info.name}」套用到全部片段`);
        }
        renderAll();
      });
    });
  }

  async function loadMusic() {
    try {
      const data = await api("/api/music");
      state.musicTracks = data.tracks || [];
    } catch {
      state.musicTracks = [];
    }
    renderMusicList();
  }

  function renderMusicList() {
    const list = $("#music-list");
    if (!state.musicTracks.length) {
      list.innerHTML = `<p class="empty-hint">目前沒有可用的背景音樂。</p>`;
      return;
    }
    list.innerHTML = state.musicTracks
      .map((t) => {
        const isActive = state.selectedBgmId === t.id;
        const isPrev = state.previewingBgmId === t.id;
        return `
          <div class="music-card ${isActive ? "active" : ""}" data-id="${t.id}">
            <div class="music-dot" style="background:${t.color || "#3b82f6"}"></div>
            <div class="music-info">
              <p class="music-name">${escapeHtml(t.name)}</p>
              <p class="music-mood">${escapeHtml(t.mood)}${t.bpm ? ` · ${t.bpm} BPM` : ""}</p>
            </div>
            <div class="music-actions">
              <button type="button" class="btn-secondary btn-sm music-prev-btn" data-id="${t.id}" title="試聽">${isPrev ? "■" : "▶"}</button>
              <button type="button" class="btn-teal btn-sm music-use-btn" data-id="${t.id}">${isActive ? "使用中" : "套用"}</button>
            </div>
          </div>`;
      })
      .join("");

    const audioEl = $("#bgm-preview-audio");
    list.querySelectorAll(".music-prev-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.id;
        const track = state.musicTracks.find((t) => t.id === id);
        if (!track) return;
        if (state.previewingBgmId === id) {
          audioEl.pause();
          state.previewingBgmId = null;
        } else {
          audioEl.src = track.audio_url;
          audioEl.volume = Math.min(1, state.bgmVolume);
          audioEl.loop = true;
          audioEl.play().catch(() => {});
          state.previewingBgmId = id;
        }
        renderMusicList();
      });
    });

    list.querySelectorAll(".music-use-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedBgmId = btn.dataset.id;
        const track = state.musicTracks.find((t) => t.id === btn.dataset.id);
        setFeedback(`已套用背景音樂：「${track ? track.name : btn.dataset.id}」`);
        renderMusicList();
        renderTimeline();
      });
    });
  }

  // --- Media Bin ---
  async function loadMedia(autoAppendNew = true) {
    const prevIds = new Set(state.media.map((m) => m.id));
    const data = await api("/api/media");
    state.media = data.items || [];
    const currentIds = new Set(state.media.map((m) => m.id));

    // Remove timeline clips whose underlying media was deleted
    state.timeline = state.timeline.filter((c) => currentIds.has(c.media_id));

    if (autoAppendNew) {
      state.media.forEach((item) => {
        if (!prevIds.has(item.id)) {
          state.timeline.push(makeClipFromMedia(item));
        }
      });
    } else if (!state.timeline.length && state.media.length) {
      state.media.forEach((item) => state.timeline.push(makeClipFromMedia(item)));
    }

    if (state.selectedType === "clip" && state.selectedIndex >= state.timeline.length) {
      state.selectedIndex = state.timeline.length - 1;
      if (state.selectedIndex < 0) state.selectedType = null;
    }
    if (state.selectedType === "trans" && state.selectedIndex >= state.timeline.length - 1) {
      state.selectedType = null;
      state.selectedIndex = -1;
    }

    renderAll();
  }

  function renderMediaBin() {
    const bin = $("#media-bin");
    $("#media-count").textContent = state.media.length;
    if (!state.media.length) {
      bin.innerHTML = `<p class="empty-hint">尚未匯入素材，請從上方匯入 Google 相簿、雲端硬碟或上傳檔案。</p>`;
      return;
    }
    bin.innerHTML = state.media
      .map((item) => {
        const label = item.kind === "video" ? `${item.duration}s` : "照片";
        return `
          <div class="bin-card" data-id="${item.id}">
            <div class="bin-thumb-wrap">
              <img src="${item.thumbnail_url}" alt="${escapeHtml(item.name)}" loading="lazy" />
              <span class="bin-kind-badge">${label}</span>
              <button type="button" class="bin-add-btn" data-id="${item.id}" title="加入時間軸">＋</button>
            </div>
            <div class="bin-meta">
              <p class="bin-name" title="${escapeHtml(item.name)}">${escapeHtml(item.name)}</p>
              <button type="button" class="btn-link-muted bin-del-btn" data-id="${item.id}" title="刪除素材">×</button>
            </div>
          </div>`;
      })
      .join("");

    bin.querySelectorAll(".bin-add-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = getMediaById(btn.dataset.id);
        if (!item) return;
        state.timeline.push(makeClipFromMedia(item));
        state.selectedType = "clip";
        state.selectedIndex = state.timeline.length - 1;
        setFeedback(`已將「${item.name}」加入時間軸`);
        renderAll();
      });
    });

    bin.querySelectorAll(".bin-del-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await api(`/api/media/${btn.dataset.id}`, { method: "DELETE" });
        await loadMedia(false);
      });
    });
  }

  // --- Timeline Rendering ---
  function renderTimeline() {
    const px = state.pxPerSec;
    const total = getTotalDuration();
    const minWidth = Math.max(820, Math.ceil((total + 3) * px));
    const canvas = $("#tl-canvas");
    canvas.style.width = `${minWidth}px`;
    $("#tl-total-label").textContent = `${total.toFixed(1)}s`;
    $("#tc-total").textContent = fmtTime(total);

    // Ruler ticks
    const ruler = $("#tl-ruler");
    const step = px >= 40 ? 1 : 2;
    let ticksHtml = "";
    const maxSec = Math.ceil(minWidth / px);
    for (let s = 0; s <= maxSec; s += step) {
      ticksHtml += `<div class="ruler-tick" style="left:${s * px}px">${fmtTime(s).slice(0, 5)}</div>`;
    }
    ruler.innerHTML = ticksHtml;

    // V1 Video Track
    const v1 = $("#track-v1");
    if (!state.timeline.length) {
      v1.innerHTML = `<div class="lane-empty">將媒體箱中的照片或影片加入時間軸</div>`;
    } else {
      let html = "";
      state.timeline.forEach((clip, idx) => {
        const media = getMediaById(clip.media_id);
        if (!media) return;
        const w = Math.max(18, clip.duration_sec * px);
        const isSel = state.selectedType === "clip" && state.selectedIndex === idx;
        const trimTag = media.kind === "video" && clip.trim_start > 0 ? ` · 起${clip.trim_start.toFixed(1)}s` : "";
        html += `
          <div class="tl-clip ${isSel ? "selected" : ""}" data-idx="${idx}" draggable="true" style="width:${w}px" title="點擊選取或拖曳調整順序">
            <div class="tl-clip-bg" style="background-image:url('${media.thumbnail_url}')"></div>
            <div class="tl-clip-content">
              <span class="tl-clip-name">${escapeHtml(media.name)}</span>
              <span class="tl-clip-meta">${clip.duration_sec.toFixed(1)}s${trimTag}</span>
            </div>
          </div>`;

        if (idx < state.timeline.length - 1) {
          const ti = getTransInfo(clip.transition_after);
          const isTransSel = state.selectedType === "trans" && state.selectedIndex === idx;
          html += `
            <button type="button" class="tl-trans-btn ${ti.id === "cut" ? "cut" : ""} ${isTransSel ? "selected" : ""}" data-trans-idx="${idx}" title="轉場：${escapeHtml(ti.name)} (${clip.transition_duration.toFixed(2)}s)">
              ${ti.icon}
            </button>`;
        }
      });
      v1.innerHTML = html;

      let dragFromIdx = null;
      const clearDropHints = () => {
        v1.querySelectorAll(".tl-clip").forEach((c) => {
          c.classList.remove("drop-before", "drop-after", "dragging");
        });
      };

      v1.querySelectorAll(".tl-clip").forEach((el) => {
        el.addEventListener("click", (e) => {
          const idx = Number(el.dataset.idx);
          state.selectedType = "clip";
          state.selectedIndex = idx;
          // Move playhead to exact clicked position inside the clip
          const rect = el.getBoundingClientRect();
          let clipStart = 0;
          for (let i = 0; i < idx; i++) clipStart += state.timeline[i].duration_sec;
          const localOffset = Math.max(0, Math.min(state.timeline[idx].duration_sec, (e.clientX - rect.left) / state.pxPerSec));
          state.playheadSec = Math.round((clipStart + localOffset) * 10) / 10;
          switchInspectorTab("selection");
          renderAll();
        });

        el.addEventListener("dragstart", (e) => {
          dragFromIdx = Number(el.dataset.idx);
          el.classList.add("dragging");
          e.dataTransfer.effectAllowed = "move";
          e.dataTransfer.setData("text/plain", String(dragFromIdx));
        });

        el.addEventListener("dragover", (e) => {
          if (dragFromIdx === null) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = "move";
          const targetIdx = Number(el.dataset.idx);
          if (targetIdx === dragFromIdx) return;
          const rect = el.getBoundingClientRect();
          const insertAfter = e.clientX > rect.left + rect.width / 2;
          v1.querySelectorAll(".tl-clip").forEach((c) => c.classList.remove("drop-before", "drop-after"));
          el.classList.add(insertAfter ? "drop-after" : "drop-before");
        });

        el.addEventListener("dragleave", () => {
          el.classList.remove("drop-before", "drop-after");
        });

        el.addEventListener("drop", (e) => {
          e.preventDefault();
          const targetIdx = Number(el.dataset.idx);
          const fromIdx = dragFromIdx !== null ? dragFromIdx : Number(e.dataTransfer.getData("text/plain"));
          const rect = el.getBoundingClientRect();
          const insertAfter = e.clientX > rect.left + rect.width / 2;
          clearDropHints();
          dragFromIdx = null;
          if (Number.isNaN(fromIdx) || fromIdx === targetIdx) return;
          const [moved] = state.timeline.splice(fromIdx, 1);
          let insertAt = targetIdx + (insertAfter ? 1 : 0);
          if (fromIdx < insertAt) insertAt -= 1;
          insertAt = Math.max(0, Math.min(state.timeline.length, insertAt));
          state.timeline.splice(insertAt, 0, moved);
          state.selectedType = "clip";
          state.selectedIndex = insertAt;
          setFeedback(`已將片段移至第 ${insertAt + 1} 段！`);
          renderAll();
        });

        el.addEventListener("dragend", () => {
          clearDropHints();
          dragFromIdx = null;
        });
      });

      v1.querySelectorAll(".tl-trans-btn").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          state.selectedType = "trans";
          state.selectedIndex = Number(btn.dataset.transIdx);
          switchInspectorTab("selection");
          renderAll();
        });
      });
    }

    // T1 Title & Caption Track
    const t1 = $("#track-t1");
    let tHtml = "";
    const openTitle = ($("#title-input").value || "").trim();
    if (openTitle && total > 0) {
      const tw = Math.min(total, 2.6) * px;
      tHtml += `<div class="tl-title-block" style="left:0px;width:${Math.max(50, tw)}px">開場：${escapeHtml(openTitle)}</div>`;
    }
    let cursor = 0;
    state.timeline.forEach((clip) => {
      if (clip.caption && clip.caption.trim()) {
        const w = Math.max(40, clip.duration_sec * px);
        tHtml += `<div class="tl-title-block" style="left:${cursor * px}px;width:${w}px;background:rgba(0,210,195,0.22);border-color:var(--teal);">${escapeHtml(clip.caption)}</div>`;
      }
      cursor += clip.duration_sec;
    });
    t1.innerHTML = tHtml || `<div class="lane-empty">可在右側輸入開場標題或單段字幕</div>`;

    // A1 Audio Track
    const a1 = $("#track-a1");
    const bgm = state.musicTracks.find((t) => t.id === state.selectedBgmId);
    if (!bgm) {
      a1.innerHTML = `<div class="lane-empty">尚未選擇背景音樂（可從左側「音樂」頁籤套用）</div>`;
    } else {
      const aw = Math.max(120, total * px);
      a1.innerHTML = `
        <div class="tl-audio-block" style="width:${aw}px">
          <span>♫ ${escapeHtml(bgm.name)}</span>
          <span>音量 ${Math.round(state.bgmVolume * 100)}%</span>
        </div>`;
    }

    updatePlayheadUI();
  }

  function updatePlayheadUI() {
    const total = getTotalDuration();
    state.playheadSec = Math.max(0, Math.min(total, state.playheadSec));
    $("#tl-playhead").style.left = `${state.playheadSec * state.pxPerSec}px`;
    $("#tc-current").textContent = fmtTime(state.playheadSec);
    updatePreviewMonitor();
  }

  // --- Preview Monitor ---
  function getClipAtTime(sec) {
    let cursor = 0;
    for (let i = 0; i < state.timeline.length; i++) {
      const clip = state.timeline[i];
      if (sec < cursor + clip.duration_sec || i === state.timeline.length - 1) {
        return { clip, index: i, localSec: Math.max(0, sec - cursor) };
      }
      cursor += clip.duration_sec;
    }
    return null;
  }

  function updatePreviewMonitor() {
    const frame = $("#preview-frame");
    frame.className = `preview-frame ar-${state.aspect_ratio.replace(":", "-")}`;
    const arLabels = { "9:16": "9:16 直式", "16:9": "16:9 橫式", "1:1": "1:1 方形", auto: "自動比例" };
    $("#monitor-ar-label").textContent = arLabels[state.aspect_ratio] || "自動";

    const imgEl = $("#preview-img");
    const vidEl = $("#preview-video");
    const emptyEl = $("#preview-empty");
    const capEl = $("#preview-caption");
    const badgeEl = $("#preview-trans-badge");

    const hit = getClipAtTime(state.playheadSec);
    if (!hit) {
      imgEl.classList.add("hidden");
      vidEl.classList.add("hidden");
      capEl.classList.add("hidden");
      badgeEl.classList.add("hidden");
      emptyEl.classList.remove("hidden");
      return;
    }

    emptyEl.classList.add("hidden");
    const media = getMediaById(hit.clip.media_id);
    if (!media) return;

    const fxCss = getEffectInfo(hit.clip.effect || "none").css || "none";
    imgEl.style.filter = fxCss;
    vidEl.style.filter = fxCss;

    if (media.kind === "image") {
      vidEl.pause();
      vidEl.classList.add("hidden");
      imgEl.classList.remove("hidden");
      if (imgEl.dataset.src !== media.file_url) {
        imgEl.src = media.file_url || media.thumbnail_url;
        imgEl.dataset.src = media.file_url;
      }
    } else {
      imgEl.classList.add("hidden");
      vidEl.classList.remove("hidden");
      if (vidEl.dataset.src !== media.file_url) {
        vidEl.src = media.file_url;
        vidEl.dataset.src = media.file_url;
      }
      const targetT = Math.min(Math.max(0, (hit.clip.trim_start || 0) + hit.localSec), Math.max(0, media.duration - 0.1));
      if (!state.isPlaying && Math.abs(vidEl.currentTime - targetT) > 0.25) {
        try { vidEl.currentTime = targetT; } catch {}
      }
      if (state.isPlaying && vidEl.paused) {
        vidEl.play().catch(() => {});
      } else if (!state.isPlaying && !vidEl.paused) {
        vidEl.pause();
      }
    }

    const openTitle = ($("#title-input").value || "").trim();
    if (openTitle && state.playheadSec <= 2.6) {
      capEl.textContent = openTitle;
      capEl.classList.remove("hidden");
    } else if (hit.clip.caption && hit.clip.caption.trim()) {
      capEl.textContent = hit.clip.caption.trim();
      capEl.classList.remove("hidden");
    } else {
      capEl.classList.add("hidden");
    }

    // Show subtle badge when near a transition junction
    const distToEnd = hit.clip.duration_sec - hit.localSec;
    if (hit.index < state.timeline.length - 1 && distToEnd <= 0.45) {
      const ti = getTransInfo(hit.clip.transition_after);
      badgeEl.textContent = `轉場：${ti.name}`;
      badgeEl.classList.remove("hidden");
    } else {
      badgeEl.classList.add("hidden");
    }
  }

  function togglePlay() {
    if (!state.timeline.length) return;
    if (state.isPlaying) {
      stopPlayback();
      return;
    }
    const total = getTotalDuration();
    if (state.playheadSec >= total - 0.05) state.playheadSec = 0;
    state.isPlaying = true;
    state.lastTickMs = performance.now();
    $("#btn-play").textContent = "⏸";

    // Sync BGM preview
    const bgmAudio = $("#bgm-preview-audio");
    const bgm = state.musicTracks.find((t) => t.id === state.selectedBgmId);
    if (bgm) {
      if (bgmAudio.dataset.bgmId !== bgm.id) {
        bgmAudio.src = bgm.audio_url;
        bgmAudio.dataset.bgmId = bgm.id;
      }
      bgmAudio.loop = true;
      bgmAudio.volume = Math.min(1, state.bgmVolume);
      try { bgmAudio.currentTime = state.playheadSec % (bgm.duration_sec || 16); } catch {}
      bgmAudio.play().catch(() => {});
    }

    state.playTimer = requestAnimationFrame(tickPlay);
  }

  function tickPlay(now) {
    if (!state.isPlaying) return;
    const dt = (now - state.lastTickMs) / 1000;
    state.lastTickMs = now;
    const total = getTotalDuration();
    state.playheadSec += dt;
    if (state.playheadSec >= total) {
      state.playheadSec = total;
      updatePlayheadUI();
      stopPlayback();
      return;
    }
    updatePlayheadUI();
    state.playTimer = requestAnimationFrame(tickPlay);
  }

  function stopPlayback() {
    state.isPlaying = false;
    if (state.playTimer) cancelAnimationFrame(state.playTimer);
    $("#btn-play").textContent = "▶";
    $("#preview-video").pause();
    if (!state.previewingBgmId) $("#bgm-preview-audio").pause();
  }

  // --- Inspector ---
  function switchInspectorTab(tabName) {
    $$(".insp-tab").forEach((b) => b.classList.toggle("active", b.dataset.insp === tabName));
    $$(".insp-panel").forEach((p) => p.classList.toggle("active", p.id === `insp-${tabName}`));
  }

  function switchLibraryTab(libName) {
    $$(".lib-tab").forEach((b) => b.classList.toggle("active", b.dataset.lib === libName));
    $$(".lib-panel").forEach((p) => p.classList.toggle("active", p.id === `lib-${libName}`));
  }

  function renderInspector() {
    const emptyEl = $("#insp-empty");
    const clipEl = $("#insp-clip");
    const transEl = $("#insp-trans");

    emptyEl.classList.add("hidden");
    clipEl.classList.add("hidden");
    transEl.classList.add("hidden");

    if (state.selectedType === "clip" && state.timeline[state.selectedIndex]) {
      const clip = state.timeline[state.selectedIndex];
      const media = getMediaById(clip.media_id);
      if (!media) { emptyEl.classList.remove("hidden"); return; }

      clipEl.classList.remove("hidden");
      $("#insp-clip-name").textContent = media.name;
      $("#insp-clip-kind").textContent = media.kind === "video" ? "影片" : "照片";

      const durSlider = $("#clip-dur-slider");
      const maxDur = media.kind === "video" ? Math.max(1, Math.min(30, media.duration - (clip.trim_start || 0))) : 15;
      durSlider.max = String(Math.max(1, maxDur));
      durSlider.value = String(Math.min(clip.duration_sec, maxDur));
      $("#clip-dur-val").textContent = `${Number(durSlider.value).toFixed(1)}s`;

      const trimGroup = $("#clip-trim-group");
      const volGroup = $("#clip-vol-group");
      if (media.kind === "video") {
        trimGroup.classList.remove("hidden");
        const trimSlider = $("#clip-trim-slider");
        trimSlider.max = String(Math.max(0, media.duration - 0.8));
        trimSlider.value = String(clip.trim_start || 0);
        $("#clip-trim-val").textContent = `${Number(clip.trim_start || 0).toFixed(1)}s`;
        volGroup.classList.toggle("hidden", !media.has_audio);
        $("#clip-vol-slider").value = String(Math.round((clip.original_volume ?? 1) * 100));
        $("#clip-vol-val").textContent = `${Math.round((clip.original_volume ?? 1) * 100)}%`;
      } else {
        trimGroup.classList.add("hidden");
        volGroup.classList.add("hidden");
      }

      $("#clip-caption-input").value = clip.caption || "";
      $("#clip-move-left").disabled = state.selectedIndex === 0;
      $("#clip-move-right").disabled = state.selectedIndex === state.timeline.length - 1;
    } else if (state.selectedType === "trans" && state.timeline[state.selectedIndex]) {
      const clip = state.timeline[state.selectedIndex];
      transEl.classList.remove("hidden");
      $("#insp-trans-title").textContent = `轉場：第 ${state.selectedIndex + 1} → ${state.selectedIndex + 2} 段`;
      $("#trans-dur-slider").value = String(clip.transition_duration || 0.35);
      $("#trans-dur-val").textContent = `${Number(clip.transition_duration || 0.35).toFixed(2)}s`;
      renderInspectorTransOptions();
    } else {
      emptyEl.classList.remove("hidden");
    }
  }

  function renderAll() {
    renderMediaBin();
    renderTransitionLibrary();
    renderEffectLibrary();
    renderInspector();
    renderTimeline();
  }

  // --- Clip Actions (Split at Playhead / Duplicate / Move / Delete) ---
  function splitSelectedClip() {
    if (!state.timeline.length) {
      setFeedback("時間軸目前沒有片段可以分割。", true);
      return;
    }

    // Find the clip directly under the playhead
    const hit = getClipAtTime(state.playheadSec);
    if (!hit) {
      setFeedback("請先將播放頭移到要分割的片段位置。", true);
      return;
    }

    const idx = hit.index;
    const clip = hit.clip;
    const cutAt = Math.round(hit.localSec * 10) / 10;
    const minPart = 0.4;

    if (cutAt >= minPart && clip.duration_sec - cutAt >= minPart) {
      const rightDur = Math.round((clip.duration_sec - cutAt) * 10) / 10;
      const second = {
        ...clip,
        uid: uid(),
        trim_start: Math.round(((clip.trim_start || 0) + cutAt) * 10) / 10,
        duration_sec: rightDur,
        caption: "",
      };
      clip.duration_sec = cutAt;
      state.timeline.splice(idx + 1, 0, second);
      state.selectedType = "clip";
      state.selectedIndex = idx + 1;
      setFeedback(`已在 ${fmtTime(state.playheadSec)} 分割成 ${cutAt.toFixed(1)}s + ${rightDur.toFixed(1)}s！`);
      renderAll();
      return;
    }

    // Fallback: if playhead is right at the edge of the clip, explain clearly
    setFeedback("播放頭離片段邊緣太近了，請點擊時間尺標將藍線移到片段中間再按「分割」。", true);
  }

  function duplicateSelectedClip() {
    if (state.selectedType !== "clip" || !state.timeline[state.selectedIndex]) return;
    const idx = state.selectedIndex;
    const copy = { ...state.timeline[idx], uid: uid() };
    state.timeline.splice(idx + 1, 0, copy);
    state.selectedIndex = idx + 1;
    setFeedback("已複製片段。");
    renderAll();
  }

  function moveSelectedClip(delta) {
    if (state.selectedType !== "clip") return;
    const idx = state.selectedIndex;
    const target = idx + delta;
    if (target < 0 || target >= state.timeline.length) return;
    const [item] = state.timeline.splice(idx, 1);
    state.timeline.splice(target, 0, item);
    state.selectedIndex = target;
    renderAll();
  }

  function deleteSelectedClip() {
    if (state.selectedType !== "clip" || !state.timeline[state.selectedIndex]) return;
    state.timeline.splice(state.selectedIndex, 1);
    state.selectedType = state.timeline.length ? "clip" : null;
    state.selectedIndex = Math.min(state.selectedIndex, state.timeline.length - 1);
    renderAll();
  }

  function applyTransitionToAll() {
    if (state.timeline.length < 2) {
      setFeedback("至少需要 2 段素材才能套用轉場。", true);
      return;
    }
    const tid =
      state.selectedType === "trans" && state.timeline[state.selectedIndex]
        ? state.timeline[state.selectedIndex].transition_after
        : "crossfade";
    state.timeline.forEach((c, i) => {
      if (i < state.timeline.length - 1) c.transition_after = tid;
    });
    setFeedback(`已將「${getTransInfo(tid).name}」套用到全部轉場！`);
    renderAll();
  }

  // --- Wire Events ---
  $$(".lib-tab").forEach((b) => b.addEventListener("click", () => switchLibraryTab(b.dataset.lib)));
  $$(".insp-tab").forEach((b) => b.addEventListener("click", () => switchInspectorTab(b.dataset.insp)));
  $$(".src-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".src-tab").forEach((b) => b.classList.toggle("active", b === btn));
      $$(".src-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${btn.dataset.tab}`));
    });
  });

  $$(".ar-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".ar-btn").forEach((b) => b.classList.toggle("active", b === btn));
      state.aspect_ratio = btn.dataset.value;
      updatePreviewMonitor();
    });
  });

  $$(".seg-group[data-group='style'] .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $$(".seg-group[data-group='style'] .seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      state.style = btn.dataset.value;
    });
  });

  // Inspector controls
  $("#clip-dur-slider").addEventListener("input", (e) => {
    if (state.selectedType !== "clip" || !state.timeline[state.selectedIndex]) return;
    const val = Number(e.target.value);
    state.timeline[state.selectedIndex].duration_sec = val;
    $("#clip-dur-val").textContent = `${val.toFixed(1)}s`;
    renderTimeline();
  });

  $("#clip-trim-slider").addEventListener("input", (e) => {
    if (state.selectedType !== "clip" || !state.timeline[state.selectedIndex]) return;
    const val = Number(e.target.value);
    const clip = state.timeline[state.selectedIndex];
    const media = getMediaById(clip.media_id);
    clip.trim_start = val;
    if (media && val + clip.duration_sec > media.duration) {
      clip.duration_sec = Math.max(0.8, Math.round((media.duration - val) * 2) / 2);
    }
    $("#clip-trim-val").textContent = `${val.toFixed(1)}s`;
    renderInspector();
    renderTimeline();
  });

  $("#clip-vol-slider").addEventListener("input", (e) => {
    if (state.selectedType !== "clip" || !state.timeline[state.selectedIndex]) return;
    const pct = Number(e.target.value);
    state.timeline[state.selectedIndex].original_volume = pct / 100;
    $("#clip-vol-val").textContent = `${pct}%`;
  });

  $("#clip-caption-input").addEventListener("input", (e) => {
    if (state.selectedType !== "clip" || !state.timeline[state.selectedIndex]) return;
    state.timeline[state.selectedIndex].caption = e.target.value;
    renderTimeline();
    updatePreviewMonitor();
  });

  $("#trans-dur-slider").addEventListener("input", (e) => {
    if (state.selectedType !== "trans" || !state.timeline[state.selectedIndex]) return;
    const val = Number(e.target.value);
    state.timeline[state.selectedIndex].transition_duration = val;
    $("#trans-dur-val").textContent = `${val.toFixed(2)}s`;
  });

  $("#bgm-vol-slider").addEventListener("input", (e) => {
    const pct = Number(e.target.value);
    state.bgmVolume = pct / 100;
    $("#bgm-vol-val").textContent = `${pct}%`;
    $("#bgm-preview-audio").volume = Math.min(1, state.bgmVolume);
    renderTimeline();
  });

  $("#orig-vol-slider").addEventListener("input", (e) => {
    const pct = Number(e.target.value);
    state.originalVolume = pct / 100;
    $("#orig-vol-val").textContent = `${pct}%`;
  });

  $("#title-input").addEventListener("input", () => {
    renderTimeline();
    updatePreviewMonitor();
  });

  $("#clip-move-left").addEventListener("click", () => moveSelectedClip(-1));
  $("#clip-move-right").addEventListener("click", () => moveSelectedClip(1));
  $("#clip-split-btn").addEventListener("click", splitSelectedClip);
  $("#clip-dup-btn").addEventListener("click", duplicateSelectedClip);
  $("#clip-del-btn").addEventListener("click", deleteSelectedClip);
  $("#tl-split-btn").addEventListener("click", splitSelectedClip);
  $("#tl-dup-btn").addEventListener("click", duplicateSelectedClip);
  $("#tl-del-btn").addEventListener("click", deleteSelectedClip);
  $("#tl-open-trans-btn").addEventListener("click", () => switchLibraryTab("transitions"));
  $("#tl-open-music-btn").addEventListener("click", () => switchLibraryTab("music"));
  $("#apply-trans-all-btn").addEventListener("click", applyTransitionToAll);
  $("#insp-trans-all-btn").addEventListener("click", applyTransitionToAll);
  $("#apply-fx-all-btn").addEventListener("click", () => {
    if (!state.timeline.length) {
      setFeedback("請先匯入素材再套用濾鏡效果。", true);
      return;
    }
    const fxId =
      state.selectedType === "clip" && state.timeline[state.selectedIndex]
        ? state.timeline[state.selectedIndex].effect || "none"
        : "warm";
    state.timeline.forEach((c) => { c.effect = fxId; });
    setFeedback(`已將「${getEffectInfo(fxId).name}」套用到全部片段！`);
    renderAll();
  });

  $("#bgm-clear-btn").addEventListener("click", () => {
    state.selectedBgmId = null;
    state.previewingBgmId = null;
    $("#bgm-preview-audio").pause();
    renderMusicList();
    renderTimeline();
    setFeedback("已移除背景音樂。");
  });

  $("#tl-zoom-slider").addEventListener("input", (e) => {
    state.pxPerSec = Number(e.target.value);
    renderTimeline();
  });

  $("#tl-ruler").addEventListener("click", (e) => {
    const rect = $("#tl-ruler").getBoundingClientRect();
    const x = Math.max(0, e.clientX - rect.left);
    state.playheadSec = x / state.pxPerSec;
    updatePlayheadUI();
  });

  // Transport controls
  $("#btn-play").addEventListener("click", togglePlay);
  $("#btn-to-start").addEventListener("click", () => {
    stopPlayback();
    state.playheadSec = 0;
    updatePlayheadUI();
  });
  $("#btn-step-next").addEventListener("click", () => {
    stopPlayback();
    const hit = getClipAtTime(state.playheadSec);
    if (!hit || hit.index >= state.timeline.length - 1) return;
    let cursor = 0;
    for (let i = 0; i <= hit.index; i++) cursor += state.timeline[i].duration_sec;
    state.playheadSec = cursor;
    updatePlayheadUI();
  });

  // Setup drawer
  $("#toggle-setup-btn").addEventListener("click", () => {
    const open = $("#setup-drawer").classList.toggle("hidden");
    $("#toggle-setup-btn").setAttribute("aria-expanded", String(!open));
  });
  $("#close-setup-btn").addEventListener("click", () => {
    $("#setup-drawer").classList.add("hidden");
    $("#toggle-setup-btn").setAttribute("aria-expanded", "false");
  });

  // Google Photos & Drive & Upload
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
      setFeedback("請開啟 Google 相簿選取頁勾選素材，再點「匯入已選」。");
    } catch (err) {
      setFeedback(err.message, true);
    }
  });

  $("#picker-import-btn").addEventListener("click", async () => {
    if (!state.pickerSessionId) return;
    try {
      setFeedback("正在下載已選取的 Google 相簿素材…");
      const data = await api(`/api/gphotos/picker/${state.pickerSessionId}/import`, { method: "POST" });
      await loadMedia(true);
      setFeedback(`已匯入 ${data.count} 個 Google 相簿素材並加入時間軸！`);
    } catch (err) {
      setFeedback(err.message, true);
    }
  });

  $("#gdrive-refresh-btn").addEventListener("click", loadDriveFolders);
  $("#gdrive-import-btn").addEventListener("click", async () => {
    const folderId = $("#gdrive-folder-select").value;
    if (!folderId) { setFeedback("請先選擇一個資料夾。", true); return; }
    const btn = $("#gdrive-import-btn");
    btn.disabled = true;
    try {
      setFeedback("正在從 Google 雲端硬碟下載…");
      const data = await api("/api/gdrive/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folder_id: folderId }),
      });
      await loadMedia(true);
      setFeedback(`已匯入 ${data.count} 個雲端硬碟素材！`);
    } catch (err) {
      setFeedback(err.message, true);
    } finally {
      btn.disabled = false;
    }
  });

  $("#file-input").addEventListener("change", async (e) => {
    const files = Array.from(e.target.files || []);
    if (!files.length) return;
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    try {
      setFeedback(`正在上傳 ${files.length} 個檔案…`);
      const data = await api("/api/upload", { method: "POST", body: form });
      await loadMedia(true);
      setFeedback(`已上傳並加入 ${data.count} 個素材！`);
    } catch (err) {
      setFeedback(err.message, true);
    } finally {
      e.target.value = "";
    }
  });

  $("#music-file-input").addEventListener("change", async (e) => {
    const file = (e.target.files || [])[0];
    if (!file) return;
    const form = new FormData();
    form.append("file", file);
    try {
      setFeedback(`正在上傳音樂「${file.name}」…`);
      const data = await api("/api/music/upload", { method: "POST", body: form });
      await loadMusic();
      if (data.track && data.track.id) {
        state.selectedBgmId = data.track.id;
        renderMusicList();
        renderTimeline();
      }
      setFeedback(`已上傳並套用背景音樂「${file.name}」！`);
    } catch (err) {
      setFeedback(err.message, true);
    } finally {
      e.target.value = "";
    }
  });

  $("#clear-media-btn").addEventListener("click", async () => {
    stopPlayback();
    await api("/api/media/clear", { method: "POST" });
    state.timeline = [];
    state.selectedType = null;
    state.selectedIndex = -1;
    state.playheadSec = 0;
    await loadMedia(false);
    setFeedback("已清空素材與時間軸。");
  });

  // --- Export / Render Modal ---
  $("#close-modal-btn").addEventListener("click", () => {
    $("#export-modal").classList.add("hidden");
  });

  $("#render-btn").addEventListener("click", async () => {
    stopPlayback();
    if (!state.timeline.length) {
      setFeedback("請先將至少 1 個照片或影片加入時間軸。", true);
      return;
    }
    const btn = $("#render-btn");
    btn.disabled = true;
    $("#export-modal").classList.remove("hidden");
    $("#progress-box").classList.remove("hidden");
    $("#result-panel").classList.add("hidden");
    $("#progress-bar").style.width = "4%";
    $("#progress-text").textContent = "正在啟動剪輯任務…";

    try {
      const start = await api("/api/render", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          timeline_clips: state.timeline.map((c) => ({
            media_id: c.media_id,
            duration_sec: c.duration_sec,
            trim_start: c.trim_start || 0,
            speed: 1.0,
            original_volume: c.original_volume ?? 1.0,
            caption: c.caption || "",
            transition_after: c.transition_after || "crossfade",
            transition_duration: c.transition_duration || 0.35,
            effect: c.effect || "none",
          })),
          output_filename: $("#filename-input").value.trim() || "相簿精選_剪輯.mp4",
          duration: Math.max(2, getTotalDuration()),
          aspect_ratio: state.aspect_ratio,
          style: state.style,
          transition: "crossfade",
          title_text: $("#title-input").value.trim(),
          audio_mode: state.originalVolume <= 0.01 ? "mute" : "keep_fade",
          bgm_id: state.selectedBgmId,
          bgm_volume: state.bgmVolume,
          original_volume: state.originalVolume,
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
        if (job.status === "error") throw new Error(job.error || job.message || "剪輯失敗");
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
  if (params.get("auth") === "ok") setFeedback("Google 相簿與雲端硬碟授權完成！");
  else if (params.get("auth") === "error") setFeedback(`Google 授權失敗：${params.get("msg") || "未知錯誤"}`, true);

  loadStatus();
  loadTransitions();
  loadEffects();
  loadMusic();
  loadMedia(false);
})();
