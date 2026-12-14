/* ==========================================================================
   GUARD! TV Pi5 — Non-Invasive Studio Layout & Live Telemetry Enhancer
   Re-parents existing DOM elements (preserving all IDs, handlers & PR #2 nodes)
   into the 3-column GUARD! TV Pi5 layout with real-time SVG gauges & 60s chart.
   ========================================================================== */
(function () {
  const MAX_HISTORY = 24;
  const fpsHistory = [];

  function polarToCartesian(cx, cy, r, angleDeg) {
    const rad = (angleDeg * Math.PI) / 180;
    return { x: cx + r * Math.cos(rad), y: cy + r * Math.sin(rad) };
  }

  function buildArcPath(cx, cy, rOuter, rInner, startDeg, endDeg) {
    const p1 = polarToCartesian(cx, cy, rOuter, startDeg);
    const p2 = polarToCartesian(cx, cy, rOuter, endDeg);
    const p3 = polarToCartesian(cx, cy, rInner, endDeg);
    const p4 = polarToCartesian(cx, cy, rInner, startDeg);
    return [
      `M ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`,
      `A ${rOuter} ${rOuter} 0 0 1 ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`,
      `L ${p3.x.toFixed(1)} ${p3.y.toFixed(1)}`,
      `A ${rInner} ${rInner} 0 0 0 ${p4.x.toFixed(1)} ${p4.y.toFixed(1)}`,
      "Z",
    ].join(" ");
  }

  function createGaugeSVG(idPrefix, colors) {
    const cx = 64;
    const cy = 62;
    const rOuter = 50;
    const rInner = 34;
    const segs = colors.length;
    const step = 180 / segs;

    let arcs = "";
    for (let i = 0; i < segs; i++) {
      const a0 = 180 + i * step;
      const a1 = 180 + (i + 1) * step;
      arcs += `<path d="${buildArcPath(cx, cy, rOuter, rInner, a0, a1)}" fill="${colors[i]}" stroke="#111111" stroke-width="2.2" stroke-linejoin="round"/>`;
    }

    return `
      <svg class="gtv-gauge-svg" viewBox="0 0 128 70" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        ${arcs}
        <g id="${idPrefix}-needle" transform="rotate(-35 64 62)">
          <line x1="64" y1="62" x2="64" y2="21" stroke="#111111" stroke-width="3.2" stroke-linecap="round"/>
          <polygon points="64,16 59,26 69,26" fill="#111111"/>
        </g>
        <circle cx="64" cy="62" r="6" fill="#111111"/>
        <circle cx="64" cy="62" r="2.2" fill="#ffffff"/>
      </svg>
    `;
  }

  function updateNeedle(idPrefix, ratio) {
    const clamped = Math.max(0, Math.min(1, ratio));
    const deg = -82 + clamped * 164;
    const el = document.getElementById(`${idPrefix}-needle`);
    if (el) el.setAttribute("transform", `rotate(${deg.toFixed(1)} 64 62)`);
  }

  function renderFpsChart(currentFps) {
    const poly = document.getElementById("gtv-fps-line");
    const area = document.getElementById("gtv-fps-area");
    const label = document.getElementById("gtv-chart-fps-val");
    if (!poly || !label) return;

    const val = Number.isFinite(currentFps) ? currentFps : 0;
    label.textContent = `FPS: ${val.toFixed(1)}`;

    if (fpsHistory.length === 0 && val > 0) {
      // Seed gentle baseline around initial live reading so chart looks alive immediately
      const offsets = [-1.8, 0.9, -1.2, 2.1, -0.6, 1.4, -2.0, 2.8, -0.8, 1.1, -0.4, 0];
      for (const d of offsets) {
        fpsHistory.push(Math.max(1, +(val + d).toFixed(1)));
      }
    } else {
      fpsHistory.push(val);
      if (fpsHistory.length > MAX_HISTORY) fpsHistory.shift();
    }

    const w = 240;
    const h = 68;
    const padX = 4;
    const padY = 8;
    const maxVal = Math.max(30, ...fpsHistory, 10);
    const n = Math.max(2, fpsHistory.length);

    const pts = fpsHistory.map((v, i) => {
      const x = padX + (i / (n - 1)) * (w - padX * 2);
      const y = h - padY - (Math.min(v, maxVal) / maxVal) * (h - padY * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });

    poly.setAttribute("points", pts.join(" "));
    if (area && pts.length >= 2) {
      const firstX = pts[0].split(",")[0];
      const lastX = pts[pts.length - 1].split(",")[0];
      area.setAttribute("points", `${firstX},${h - padY} ${pts.join(" ")} ${lastX},${h - padY}`);
    }
  }

  let isSyncing = false;

  function syncTelemetryUI() {
    if (isSyncing) return;
    isSyncing = true;
    try {
      // 1. Sync checkbox bars (.is-checked fallback for older browsers without :has)
      for (const id of ["chk-clahe", "chk-liveness"]) {
        const chk = document.getElementById(id);
        if (chk) {
          const item = chk.closest(".switch-item");
          if (item) item.classList.toggle("is-checked", chk.checked);
        }
      }

      // 2. Sync Online Pill color from #conn-dot
      const dot = document.getElementById("conn-dot");
      const onlinePill = document.getElementById("gtv-online-pill");
      const connText = document.getElementById("conn-text");
      if (dot && onlinePill) {
        const isErr = dot.classList.contains("err");
        const isWarn = dot.classList.contains("warn");
        onlinePill.classList.toggle("is-err", isErr);
        onlinePill.classList.toggle("is-warn", !isErr && isWarn);
        if (connText) {
          if (isErr && connText.textContent !== "服务离线") connText.textContent = "服务离线";
          else if (isWarn && connText.textContent !== "模型训练中") connText.textContent = "模型训练中";
          else if (connText.textContent.includes("管道")) connText.textContent = "监控在线";
        }
      }

      // 3. Parse live FPS & Latency from #m-fps and #m-ms to drive Gauges & 60s Chart
      const fpsRaw = (document.getElementById("m-fps")?.textContent || "").trim();
      const msRaw = (document.getElementById("m-ms")?.textContent || "").trim();
      const fpsMatch = fpsRaw.match(/([\d.]+)/);
      const msMatch = msRaw.match(/([\d.]+)/);

      if (fpsMatch) {
        const fpsNum = parseFloat(fpsMatch[1]);
        const gaugeFpsEl = document.getElementById("gtv-gauge-fps-val");
        if (gaugeFpsEl) gaugeFpsEl.textContent = `${fpsNum.toFixed(1)} FPS`;
        updateNeedle("gtv-fps", fpsNum / 35.0);
        renderFpsChart(fpsNum);
      }

      if (msMatch) {
        const msNum = parseFloat(msMatch[1]);
        const gaugeMsEl = document.getElementById("gtv-gauge-ms-val");
        if (gaugeMsEl) gaugeMsEl.textContent = `${msNum.toFixed(1)} ms`;
        updateNeedle("gtv-ms", msNum / 100.0);
      }

      // 4. Sync tilted comic TV sticker text & mood from live state
      const sticker = document.getElementById("gtv-tv-sticker");
      const toastTxt = (document.getElementById("toast")?.textContent || "").trim();
      const enrollBox = document.getElementById("enroll-box");
      const isEnrolling = enrollBox && enrollBox.style.display === "block";
      if (sticker) {
        sticker.classList.remove("is-warn", "is-alert");
        if (dot && dot.classList.contains("err")) {
          sticker.textContent = "连接中断";
          sticker.classList.add("is-alert");
        } else if (dot && dot.classList.contains("warn")) {
          sticker.textContent = "模型训练中";
          sticker.classList.add("is-warn");
        } else if (isEnrolling) {
          sticker.textContent = "样本采集中";
          sticker.classList.add("is-warn");
        } else if (toastTxt.includes("陌生人")) {
          sticker.textContent = "陌生人抓拍";
          sticker.classList.add("is-alert");
        } else if (toastTxt.includes("活体") || toastTxt.includes("打卡成功")) {
          sticker.textContent = "活体通过";
        } else {
          sticker.textContent = "实时守护中";
        }
      }

      // 5. Keep retrain button label compact ("重训" / "训练中")
      const retrainLbl = document.getElementById("label-retrain");
      if (retrainLbl) {
        if (retrainLbl.textContent === "重训模型") retrainLbl.textContent = "重训";
        else if (retrainLbl.textContent === "训练中...") retrainLbl.textContent = "训练中";
      }

      // 6. Shorten long attendance timestamp & algorithm labels smoothly in right table for tight fit
      const tbody = document.getElementById("records-body");
      if (tbody) {
        tbody.querySelectorAll("tr").forEach((tr) => {
          const cells = tr.querySelectorAll("td");
          if (cells.length === 5) {
            const tText = cells[0].textContent.trim();
            const m = tText.match(/(\d{2}:\d{2}:\d{2})$/);
            if (m && tText.length > 8) {
              cells[0].title = cells[0].title || tText;
              cells[0].textContent = m[1];
            }
            const algoSpan = cells[2].querySelector(".tag");
            if (algoSpan) {
              if (algoSpan.textContent === "YuNet+SFace") algoSpan.textContent = "YuNet";
              else if (algoSpan.textContent === "Haar+LBPH") algoSpan.textContent = "Haar";
            }
            const lvSpan = cells[4].querySelector(".tag");
            if (lvSpan) {
              if (lvSpan.textContent.includes("通过")) lvSpan.textContent = "通过";
              else if (lvSpan.textContent.includes("未启用")) lvSpan.textContent = "无活体";
            }
          }
        });
      }
    } finally {
      isSyncing = false;
    }
  }

  function initGuardTV() {
    if (document.body.classList.contains("guard-tv")) return;
    document.body.classList.add("guard-tv");

    // ------------------------------------------------------------------
    // 1. Header: GUARD! TV + Pi5 lockup & 4 colorful pills
    // ------------------------------------------------------------------
    const brand = document.querySelector(".brand");
    const connDot = document.getElementById("conn-dot");
    const connText = document.getElementById("conn-text");
    const backendEl = document.getElementById("m-backend");
    const telemetry = document.querySelector(".telemetry");

    if (brand) {
      const lockup = document.createElement("div");
      lockup.className = "gtv-logo-lockup";
      lockup.innerHTML = `
        <svg class="gtv-wordmark-svg" viewBox="0 0 242 54" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="GUARD! TV">
          <g transform="skewX(-7)">
            <text x="10" y="43" font-family="'Arial Black', Impact, 'Segoe UI', sans-serif" font-weight="900" font-size="39" letter-spacing="-1.5" fill="#111111" stroke="#111111" stroke-width="10" stroke-linejoin="round" transform="translate(3,4)">GUARD! TV</text>
            <text x="10" y="43" font-family="'Arial Black', Impact, 'Segoe UI', sans-serif" font-weight="900" font-size="39" letter-spacing="-1.5" fill="#FFFFFF" stroke="#111111" stroke-width="7" stroke-linejoin="round" paint-order="stroke fill">GUARD! TV</text>
          </g>
        </svg>
        <span class="gtv-pi5-pill">Pi5</span>
      `;
      if (backendEl) {
        backendEl.classList.add("gtv-backend-chip");
        lockup.appendChild(backendEl);
      }
      brand.prepend(lockup);
    }

    if (telemetry) {
      // Tag existing 3 metric pills
      const pills = Array.from(telemetry.querySelectorAll(".metric-pill"));
      if (pills[0]) pills[0].classList.add("gtv-pill-fps");
      if (pills[1]) {
        pills[1].classList.add("gtv-pill-ms");
        // Hide redundant "推理" prefix span so it reads cleanly like "41.2 ms"
        const lbl = pills[1].querySelector("span");
        if (lbl) lbl.style.display = "none";
      }
      if (pills[2]) pills[2].classList.add("gtv-pill-cpu");

      // Prepend Green Online Status Pill moving real #conn-dot + #conn-text
      if (connDot && connText) {
        const onlinePill = document.createElement("div");
        onlinePill.id = "gtv-online-pill";
        onlinePill.className = "gtv-pill gtv-pill-online";
        onlinePill.append(connDot, connText);
        telemetry.prepend(onlinePill);
      }
    }

    // ------------------------------------------------------------------
    // 2. Gather existing functional widgets (compatible with main & PR #2)
    // ------------------------------------------------------------------
    const mainEl = document.querySelector("main.layout-grid");
    if (!mainEl) return;

    const videoStage = document.querySelector(".video-stage");
    const statusBanner = document.querySelector(".status-banner");
    const algoGrid = document.querySelector(".algo-grid");
    const switchList = document.querySelector(".switch-list");
    const dnnHint = document.getElementById("dnn-hint");
    const modelReadiness = document.querySelector(".model-readiness");

    const enrollForm = document.querySelector(".enroll-form");
    const btnRetrain = document.getElementById("btn-retrain");
    const enrollBox = document.getElementById("enroll-box");
    const usersBox = document.getElementById("users-box");
    const userCount = document.getElementById("user-count");

    const strangersBox = document.getElementById("strangers-box");
    const strangerCount = document.getElementById("stranger-count");
    const btnClearStrangers = document.getElementById("btn-clear-strangers"); // PR #2 only

    const tableWrap = document.querySelector(".table-wrap");
    const csvLink = document.querySelector('a[href="/api/records/download"]');
    const clearRecordsBtn = document.querySelector('button[onclick*="confirmClearRecords"]');

    // Shorten toggle labels to crisp GUARD! TV style while keeping full description in title tooltip
    document.querySelectorAll(".switch-item").forEach((item) => {
      const titleEl = item.querySelector(".switch-title");
      const subEl = item.querySelector(".switch-sub");
      if (subEl) item.title = subEl.textContent.trim();
      if (titleEl) {
        if (titleEl.textContent.includes("CLAHE")) titleEl.textContent = "CLAHE 暗光增强";
        else if (titleEl.textContent.includes("活体")) titleEl.textContent = "双因子活体";
      }
    });

    // Keep algo card descriptions as tooltips
    document.querySelectorAll(".algo-card").forEach((btn) => {
      const desc = btn.querySelector(".algo-desc");
      if (desc) btn.title = desc.textContent.trim();
    });

    // ------------------------------------------------------------------
    // 3. Build 3-Column GUARD! TV Studio Grid
    // ------------------------------------------------------------------
    const grid = document.createElement("div");
    grid.className = "gtv-grid";

    // === LEFT COLUMN: 算法与遥测 ===
    const colLeft = document.createElement("section");
    colLeft.className = "gtv-col gtv-col-left";

    const algoPanel = document.createElement("div");
    algoPanel.className = "gtv-panel";
    algoPanel.innerHTML = `
      <div class="gtv-panel-head">
        <div class="gtv-panel-title">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">
            <rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/>
            <line x1="9" y1="1" x2="9" y2="4"/><line x1="15" y1="1" x2="15" y2="4"/>
            <line x1="9" y1="20" x2="9" y2="23"/><line x1="15" y1="20" x2="15" y2="23"/>
            <line x1="20" y1="9" x2="23" y2="9"/><line x1="20" y1="14" x2="23" y2="14"/>
            <line x1="1" y1="9" x2="4" y2="9"/><line x1="1" y1="14" x2="4" y2="14"/>
          </svg>
          <span>算法与遥测</span>
        </div>
      </div>
    `;

    if (algoGrid) algoPanel.appendChild(algoGrid);
    if (switchList) algoPanel.appendChild(switchList);

    // Dual Semicircular Gauges
    const gaugesEl = document.createElement("div");
    gaugesEl.className = "gtv-gauges";
    gaugesEl.innerHTML = `
      <div class="gtv-gauge-box">
        <div class="gtv-gauge-label">FPS</div>
        ${createGaugeSVG("gtv-fps", ["#45DB7D", "#4CE08A", "#7AE89F", "#FFD93D", "#FF8A7A"])}
        <div class="gtv-gauge-val" id="gtv-gauge-fps-val">-- FPS</div>
      </div>
      <div class="gtv-gauge-box">
        <div class="gtv-gauge-label">延时</div>
        ${createGaugeSVG("gtv-ms", ["#FFB09E", "#FF9B8C", "#FF857A", "#FF6B6B", "#F2545B"])}
        <div class="gtv-gauge-val" id="gtv-gauge-ms-val">-- ms</div>
      </div>
    `;
    algoPanel.appendChild(gaugesEl);

    // 60s FPS Trend Chart
    const chartEl = document.createElement("div");
    chartEl.className = "gtv-chart-box";
    chartEl.innerHTML = `
      <div class="gtv-chart-head">
        <span>60s 帧率趋势</span>
        <span class="gtv-chart-fps" id="gtv-chart-fps-val">FPS: --</span>
      </div>
      <svg class="gtv-chart-svg" viewBox="0 0 240 68" preserveAspectRatio="none" xmlns="http://www.w3.org/2000/svg">
        <line x1="0" y1="16" x2="240" y2="16" stroke="#e5e5df" stroke-width="1"/>
        <line x1="0" y1="34" x2="240" y2="34" stroke="#e5e5df" stroke-width="1"/>
        <line x1="0" y1="52" x2="240" y2="52" stroke="#e5e5df" stroke-width="1"/>
        <line x1="60" y1="4" x2="60" y2="62" stroke="#eeeeea" stroke-width="1"/>
        <line x1="120" y1="4" x2="120" y2="62" stroke="#eeeeea" stroke-width="1"/>
        <line x1="180" y1="4" x2="180" y2="62" stroke="#eeeeea" stroke-width="1"/>
        <polygon id="gtv-fps-area" fill="rgba(41, 98, 255, 0.12)" points=""/>
        <polyline id="gtv-fps-line" fill="none" stroke="#2962FF" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" points=""/>
      </svg>
      <div class="gtv-chart-axis">
        <span>0s</span><span>30s</span><span>60s</span>
      </div>
    `;
    algoPanel.appendChild(chartEl);

    if (dnnHint) algoPanel.appendChild(dnnHint);
    if (modelReadiness) algoPanel.appendChild(modelReadiness);

    // Bottom 3 Colorful Action Buttons: 截屏 / 重训 / 导出CSV
    const actionBar = document.createElement("div");
    actionBar.className = "gtv-action-bar";

    const shotBtn = document.createElement("button");
    shotBtn.type = "button";
    shotBtn.className = "btn gtv-btn-shot";
    shotBtn.innerHTML = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg><span>截屏</span>`;
    shotBtn.addEventListener("click", () => {
      if (typeof window.takeSnapshot === "function") window.takeSnapshot();
    });
    actionBar.appendChild(shotBtn);

    if (btnRetrain) {
      btnRetrain.className = "btn gtv-btn-retrain";
      const lbl = document.getElementById("label-retrain");
      if (lbl) lbl.textContent = "重训";
      actionBar.appendChild(btnRetrain);
    }

    if (csvLink) {
      csvLink.className = "btn gtv-btn-csv";
      const span = csvLink.querySelector("span");
      if (span) span.textContent = "导出CSV";
      actionBar.appendChild(csvLink);
    }

    algoPanel.appendChild(actionBar);
    colLeft.appendChild(algoPanel);

    // === CENTER COLUMN: Retro CRT TV + Enrollment Card ===
    const colCenter = document.createElement("section");
    colCenter.className = "gtv-col gtv-col-center";

    const tvSection = document.createElement("div");
    tvSection.className = "gtv-tv-section";
    tvSection.innerHTML = `
      <svg class="gtv-antenna-svg" viewBox="0 0 196 54" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <line x1="90" y1="42" x2="36" y2="8" stroke="#111111" stroke-width="6.5" stroke-linecap="round"/>
        <line x1="90" y1="42" x2="36" y2="8" stroke="#E8E8E3" stroke-width="2.5" stroke-linecap="round"/>
        <circle cx="35" cy="8" r="5" fill="#E8E8E3" stroke="#111111" stroke-width="2.5"/>
        <line x1="106" y1="42" x2="160" y2="8" stroke="#111111" stroke-width="6.5" stroke-linecap="round"/>
        <line x1="106" y1="42" x2="160" y2="8" stroke="#E8E8E3" stroke-width="2.5" stroke-linecap="round"/>
        <circle cx="161" cy="8" r="5" fill="#E8E8E3" stroke="#111111" stroke-width="2.5"/>
        <path d="M74 52 C74 34, 122 34, 122 52 Z" fill="#3B3B3B" stroke="#111111" stroke-width="3.2"/>
        <path d="M84 44 Q98 37 110 43" stroke="#7A7A7A" stroke-width="2.5" stroke-linecap="round" fill="none"/>
      </svg>
      <svg class="gtv-deco-star-tl" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 2 L14.6 9.4 L22 12 L14.6 14.6 L12 22 L9.4 14.6 L2 12 L9.4 9.4 Z" fill="#FFFDF5" stroke="#111111" stroke-width="2.2" stroke-linejoin="round"/>
      </svg>
      <svg class="gtv-deco-star-bl" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M12 2 L14.6 9.4 L22 12 L14.6 14.6 L12 22 L9.4 14.6 L2 12 L9.4 9.4 Z" fill="#FFFDF5" stroke="#111111" stroke-width="2.2" stroke-linejoin="round"/>
      </svg>
      <svg class="gtv-deco-burst-tr" viewBox="0 0 32 32" aria-hidden="true">
        <line x1="6" y1="14" x2="10" y2="3" stroke="#111111" stroke-width="3" stroke-linecap="round"/>
        <line x1="13" y1="18" x2="23" y2="8" stroke="#111111" stroke-width="3" stroke-linecap="round"/>
        <line x1="16" y1="25" x2="29" y2="21" stroke="#111111" stroke-width="3" stroke-linecap="round"/>
      </svg>
      <div class="gtv-tv-shell">
        <div class="gtv-tv-bezel" id="gtv-tv-screen-slot"></div>
      </div>
      <div class="gtv-tv-feet">
        <div class="gtv-tv-foot"></div>
        <div class="gtv-tv-foot"></div>
      </div>
    `;

    const screenSlot = tvSection.querySelector("#gtv-tv-screen-slot");
    if (videoStage && screenSlot) {
      // Add reconnect mini pill inside video overlay top-left
      const overlayTop = videoStage.querySelector(".video-overlay-top");
      if (overlayTop) {
        const recBtn = document.createElement("button");
        recBtn.type = "button";
        recBtn.className = "gtv-reconnect-chip";
        recBtn.title = "重新连接实时视频流";
        recBtn.innerHTML = `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6"><polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/></svg><span>重连</span>`;
        recBtn.addEventListener("click", () => {
          if (typeof window.reconnectStream === "function") window.reconnectStream();
        });
        overlayTop.appendChild(recBtn);
      }

      // Add tilted green comic sticker in bottom-right corner of TV screen
      const sticker = document.createElement("div");
      sticker.id = "gtv-tv-sticker";
      sticker.className = "gtv-tv-sticker";
      sticker.textContent = "活体通过";
      videoStage.appendChild(sticker);

      screenSlot.appendChild(videoStage);
    }

    if (statusBanner) tvSection.appendChild(statusBanner);
    colCenter.appendChild(tvSection);

    // Bottom Enrollment & Registered Users Card
    const enrollPanel = document.createElement("div");
    enrollPanel.className = "gtv-panel gtv-enroll-panel";

    if (enrollForm) {
      const input = document.getElementById("enroll-name");
      if (input) input.placeholder = "输入姓名...";
      enrollPanel.appendChild(enrollForm);
    }
    if (enrollBox) enrollPanel.appendChild(enrollBox);

    const usersRow = document.createElement("div");
    usersRow.className = "gtv-users-row";

    const usersLabel = document.createElement("span");
    usersLabel.className = "gtv-users-label";
    usersLabel.textContent = "已注册用户";
    usersRow.appendChild(usersLabel);

    if (userCount) usersRow.appendChild(userCount);
    if (usersBox) usersRow.appendChild(usersBox);

    const addPill = document.createElement("button");
    addPill.type = "button";
    addPill.className = "gtv-add-user-pill";
    addPill.title = "录入新用户";
    addPill.textContent = "+";
    addPill.addEventListener("click", () => {
      const inp = document.getElementById("enroll-name");
      if (inp) inp.focus();
    });
    usersRow.appendChild(addPill);

    enrollPanel.appendChild(usersRow);
    colCenter.appendChild(enrollPanel);

    // === RIGHT COLUMN: Unified 抓拍与考勤 Card ===
    const colRight = document.createElement("section");
    colRight.className = "gtv-col gtv-col-right";

    const rightPanel = document.createElement("div");
    rightPanel.className = "gtv-panel";
    rightPanel.innerHTML = `
      <div class="gtv-panel-head">
        <div class="gtv-panel-title">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round">
            <path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/>
            <circle cx="12" cy="13" r="4"/>
          </svg>
          <span>抓拍与考勤</span>
        </div>
      </div>
    `;

    // Sub-section 1: 陌生人抓拍
    const strangerBar = document.createElement("div");
    strangerBar.className = "gtv-section-bar";
    const strangerTitle = document.createElement("div");
    strangerTitle.className = "gtv-section-title";
    strangerTitle.innerHTML = "<span>陌生人抓拍</span>";
    if (strangerCount) strangerTitle.appendChild(strangerCount);
    strangerBar.appendChild(strangerTitle);
    if (btnClearStrangers) strangerBar.appendChild(btnClearStrangers);
    rightPanel.appendChild(strangerBar);

    if (strangersBox) rightPanel.appendChild(strangersBox);

    // Divider
    const hr = document.createElement("hr");
    hr.className = "gtv-section-divider";
    rightPanel.appendChild(hr);

    // Sub-section 2: 实时考勤表 (No 部门 column — uses real 5 columns!)
    const recordsBar = document.createElement("div");
    recordsBar.className = "gtv-section-bar";
    const recordsTitle = document.createElement("div");
    recordsTitle.className = "gtv-section-title";
    recordsTitle.textContent = "实时考勤表";
    recordsBar.appendChild(recordsTitle);
    if (clearRecordsBtn) recordsBar.appendChild(clearRecordsBtn);
    rightPanel.appendChild(recordsBar);

    if (tableWrap) {
      // Make "活体状态" column header concise -> "状态"
      const ths = tableWrap.querySelectorAll("thead th");
      if (ths[4]) ths[4].textContent = "状态";
      rightPanel.appendChild(tableWrap);
    }

    colRight.appendChild(rightPanel);

    // Mount 3-column grid into <main>
    grid.append(colLeft, colCenter, colRight);
    mainEl.replaceChildren(grid);

    // ------------------------------------------------------------------
    // 4. Keep gauges, 60s FPS chart, toggle bar colors & table in sync
    // ------------------------------------------------------------------
    for (const id of ["chk-clahe", "chk-liveness"]) {
      const chk = document.getElementById(id);
      if (chk) chk.addEventListener("change", syncTelemetryUI);
    }

    const mo = new MutationObserver(() => syncTelemetryUI());
    for (const id of ["m-fps", "m-ms", "toast"]) {
      const el = document.getElementById(id);
      if (el) mo.observe(el, { childList: true, characterData: true });
    }
    const connDotEl = document.getElementById("conn-dot");
    if (connDotEl) mo.observe(connDotEl, { attributes: true, attributeFilter: ["class"] });
    const recordsBodyEl = document.getElementById("records-body");
    if (recordsBodyEl) mo.observe(recordsBodyEl, { childList: true });

    syncTelemetryUI();
    setInterval(syncTelemetryUI, 1000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initGuardTV);
  } else {
    initGuardTV();
  }
})();
