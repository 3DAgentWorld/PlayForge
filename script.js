const PLAYABLE_GAMES = [
  {
    slug: "banner-keep-siege",
    title: "Banner Keep",
    genre: "First-Person Medieval Siege",
    cat: "fp",
    summary: "First-person medieval siege with campaign checkpoints, directional longsword & shield combat, and gatehouse winch.",
    controls: [
      ["WASD", "Move"],
      ["Mouse", "Look & Slash Direction"],
      ["LMB", "Directional Sword Attack"],
      ["RMB", "Raise Heater Shield"],
      ["F", "Turn Portcullis Winch"],
      ["ESC", "Save & Load Menu"]
    ]
  },
  {
    slug: "iron-breach-fps",
    title: "Iron Breach",
    genre: "Sci-Fi Tactical FPS",
    cat: "fp",
    summary: "First-person orbital facility breach featuring a 3D rotating planet drop map, checkpoint save/load slots, holographic ADS rifle optics, and a 12-bone Exo-Warden mech boss.",
    controls: [
      ["WASD", "Move"],
      ["Shift", "Sprint"],
      ["Mouse", "Aim"],
      ["LMB", "Fire Rifle"],
      ["RMB", "Holographic ADS Scope"],
      ["R", "Reload"],
      ["F", "Interact Console"],
      ["ESC", "Save & Load Menu"]
    ]
  },
  {
    slug: "aetherborne-sanctum",
    title: "Aetherborne Sanctum",
    genre: "First-Person Arcane Action",
    cat: "fp",
    summary: "First-person spellblade combat across floating celestial islands with Solar-Lance projectiles, Runic Ward shield parries, crystalline light-bridges, and the winged Sanctum Archon.",
    controls: [
      ["WASD", "Move"],
      ["Mouse", "Aim"],
      ["LMB", "Cast Solar-Lance"],
      ["RMB", "Runic Ward Parry"],
      ["F", "Attune Bridge & Gate"],
      ["ESC", "Pause & Checkpoints"]
    ]
  },
  {
    slug: "neon-drift-apex",
    title: "Neon Drift Apex",
    genre: "Urban Street Racing",
    cat: "flight",
    summary: "High-speed cyberpunk street circuit racing with wet-asphalt planar reflections, drift slipstream scoring, nitro boost, and AI rival racers.",
    controls: [
      ["W / Up", "Accelerate"],
      ["S / Down", "Brake & Reverse"],
      ["A / D", "Steer"],
      ["Space", "Handbrake Drift"],
      ["Shift", "Nitro Boost"],
      ["C", "Switch Camera"]
    ]
  },
  {
    slug: "starfall-dogfight",
    title: "Starfall Dogfight",
    genre: "3D Orbital Space Combat",
    cat: "flight",
    summary: "Six-degree-of-freedom orbital fighter combat along a dreadnought reactor trench with lead-reticle plasma cannons and lock-on missiles.",
    controls: [
      ["W / S", "Throttle"],
      ["A / D", "Roll & Turn"],
      ["Mouse", "Pitch & Yaw"],
      ["LMB / J", "Plasma Cannons"],
      ["F / K", "Missile Lock"],
      ["Shift", "Afterburner"]
    ]
  },
  {
    slug: "aether-bastion-rts",
    title: "Aether Bastion",
    genre: "3D Real-Time Strategy",
    cat: "strategy",
    summary: "Tactical 3D real-time strategy with box-selectable mechanized squads, energy shield domes, bridge chokepoint assaults, and orbital artillery.",
    controls: [
      ["LMB Drag", "Select Units"],
      ["RMB", "Move / Attack Order"],
      ["WASD", "Pan Tactical Camera"],
      ["Wheel", "Zoom"],
      ["Q / E / R", "Command Card Abilities"]
    ]
  },
  {
    slug: "abyssal-leviathan",
    title: "Abyssal Leviathan",
    genre: "Deep-Sea Submersible Action",
    cat: "fp",
    summary: "Underwater 3D submersible exploration and boss combat through sunken ruins with volumetric ocean caustics, sonar lock, and torpedo volleys.",
    controls: [
      ["WASD", "Maneuver Submersible"],
      ["Space / Shift", "Ascend / Descend"],
      ["Mouse", "Aim Turret"],
      ["LMB", "Fire Sonar Torpedo"],
      ["E", "Pulse Sonar"]
    ]
  },
  {
    slug: "mecha-core-overdrive",
    title: "Mecha Core Overdrive",
    genre: "3D Armored Mecha Action",
    cat: "flight",
    summary: "High-mobility 3D armored mecha combat featuring thruster dash-strafing, multi-target missile salvos, and high-energy thermal beam duels.",
    controls: [
      ["WASD", "Thruster Strafe"],
      ["Space", "Boost Jump"],
      ["Shift", "Overdrive Dash"],
      ["Mouse", "Target Lock"],
      ["LMB", "Pulse Cannon"],
      ["RMB / E", "Thermal Beam"]
    ]
  },
  {
    slug: "rift-citadel-defense",
    title: "Rift Citadel",
    genre: "3D Arcane Tower Defense",
    cat: "strategy",
    summary: "3D citadel defense against crystalline monster waves using chain-lightning pylons, frost obelisks, artillery spires, and reactor abilities.",
    controls: [
      ["LMB", "Select Pad & Build Tower"],
      ["WASD / Drag", "Move Camera"],
      ["Wheel", "Zoom"],
      ["Space", "Call Next Wave"]
    ]
  },
  {
    slug: "skyborne-sanctum",
    title: "Skyborne Sanctum",
    genre: "3D Dragon Aerial Combat",
    cat: "flight",
    summary: "Aerial dragon-rider combat across suspended sky sanctuaries with wing-banking flight physics and breath-fire bombardments.",
    controls: [
      ["WASD", "Fly & Bank"],
      ["Space / Q", "Climb / Dive"],
      ["Shift", "Wing Surge"],
      ["Mouse", "Aim"],
      ["LMB / F", "Dragon Firebreath"]
    ]
  }
];

const CHART_MODES = {
  efficiency: {
    note: "GameCraft-Bench (45 tasks, DeepSeek-V4.1-Flash). A single pass of PlayRoute (3B-active selector, 0.06% trainable gates) beats 3-round Claude Code while cutting acceptance verification tokens by 27.5%.",
    bars: [
      { label: "PlayRoute (1 Pass, 0.06% Gates)", score: 83.98, sub: "66.7M verify (-20.3%)", color: "#2e5aa8", ours: true },
      { label: "PlayForge / ReWire (Multi-Round)", score: 83.35, sub: "Zero regressions", color: "#1c8257", ours: true },
      { label: "Claude Code (3-Round Loop)", score: 79.69, sub: "Multi-round retries", color: "#7f92b0", ours: false },
      { label: "HoH (Multi-Role Prompting)", score: 79.27, sub: "Static roles", color: "#95a5bf", ours: false },
      { label: "Claude Code + Raw Video", score: 72.23, sub: "Unguided browsing", color: "#a9b7cd", ours: false },
      { label: "HarnessPro (Offline Tuned)", score: 72.10, sub: "Frozen harness", color: "#b9c5d8", ours: false }
    ]
  },
  deepseek: {
    note: "Multi-round GameCraft-Bench dimensions on DeepSeek-V4.1-Flash-1017. Largest margin (+6.80) appears in Functional Visuals.",
    bars: [
      { label: "PlayForge / ReWire (Ours)", score: 83.35, sub: "Visuals 80.09 | Mech 92.97", color: "#2e5aa8", ours: true },
      { label: "Claude Code (3 Rounds)", score: 79.69, sub: "Visuals 73.29 | Mech 89.28", color: "#7f92b0", ours: false },
      { label: "OpenGame", score: 72.20, sub: "Visuals 65.86 | Mech 81.65", color: "#95a5bf", ours: false },
      { label: "HarnessPro", score: 70.48, sub: "Visuals 63.66 | Mech 82.08", color: "#a9b7cd", ours: false },
      { label: "GCA", score: 67.26, sub: "Visuals 62.25 | Mech 78.03", color: "#b9c5d8", ours: false }
    ]
  },
  qwen: {
    note: "Multi-round GameCraft-Bench dimensions on Qwen3.8-max (+4.47 overall and +5.85 Functional Visuals over strongest baseline).",
    bars: [
      { label: "PlayForge / ReWire (Ours)", score: 77.98, sub: "Visuals 72.37 | Depth 72.93", color: "#1c8257", ours: true },
      { label: "OpenGame", score: 73.51, sub: "Visuals 66.52 | Depth 67.43", color: "#7f92b0", ours: false },
      { label: "Claude Code (3 Rounds)", score: 68.13, sub: "Visuals 61.88 | Depth 63.66", color: "#95a5bf", ours: false },
      { label: "HarnessPro", score: 61.05, sub: "Visuals 55.67 | Depth 57.69", color: "#a9b7cd", ours: false },
      { label: "GCA", score: 57.76, sub: "Visuals 47.72 | Depth 50.11", color: "#b9c5d8", ours: false }
    ]
  }
};

document.addEventListener("DOMContentLoaded", () => {
  // 0. Subtle Interactive 3D Blueprint Hero Canvas
  const meshCanvas = document.getElementById("hero-mesh");
  if (meshCanvas) {
    const ctx = meshCanvas.getContext("2d");
    let w = 0, h = 0, t = 0;
    const resize = () => {
      const r = meshCanvas.parentElement.getBoundingClientRect();
      w = meshCanvas.width = Math.max(320, Math.floor(r.width));
      h = meshCanvas.height = Math.max(240, Math.floor(r.height));
    };
    resize();
    window.addEventListener("resize", resize);
    const nodes = Array.from({ length: 26 }, (_, i) => ({
      x: ((i * 137) % 100) / 100,
      y: ((i * 251) % 100) / 100,
      vx: ((i % 2 === 0 ? 1 : -1) * (0.00012 + (i % 5) * 0.00003)),
      vy: ((i % 3 === 0 ? 1 : -1) * (0.00010 + (i % 4) * 0.00003))
    }));
    function drawMesh() {
      t += 1;
      ctx.clearRect(0, 0, w, h);
      nodes.forEach((n) => {
        n.x = (n.x + n.vx + 1) % 1;
        n.y = (n.y + n.vy + 1) % 1;
      });
      for (let i = 0; i < nodes.length; i++) {
        for (let j = i + 1; j < nodes.length; j++) {
          const dx = (nodes[i].x - nodes[j].x) * w;
          const dy = (nodes[i].y - nodes[j].y) * h;
          const dist = Math.hypot(dx, dy);
          if (dist < 190) {
            ctx.strokeStyle = `rgba(46, 90, 168, ${(1 - dist / 190) * 0.14})`;
            ctx.lineWidth = 1;
            ctx.beginPath();
            ctx.moveTo(nodes[i].x * w, nodes[i].y * h);
            ctx.lineTo(nodes[j].x * w, nodes[j].y * h);
            ctx.stroke();
          }
        }
      }
      nodes.forEach((n) => {
        ctx.fillStyle = "rgba(46, 90, 168, 0.24)";
        ctx.beginPath();
        ctx.arc(n.x * w, n.y * h, 2.4, 0, Math.PI * 2);
        ctx.fill();
      });
      requestAnimationFrame(drawMesh);
    }
    requestAnimationFrame(drawMesh);
  }

  // 1. Main Demo Video Chapter Seeking
  const mainVideo = document.getElementById("main-demo-video");
  const chapterBtns = Array.from(document.querySelectorAll(".video-chapter-btn"));

  chapterBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const t = parseFloat(btn.dataset.seek || "0");
      if (mainVideo) {
        mainVideo.currentTime = t;
        mainVideo.play().catch(() => {});
      }
      chapterBtns.forEach((b) => b.classList.toggle("active", b === btn));
    });
  });

  if (mainVideo) {
    mainVideo.addEventListener("timeupdate", () => {
      const cur = mainVideo.currentTime;
      let activeIdx = 0;
      chapterBtns.forEach((btn, idx) => {
        if (cur >= parseFloat(btn.dataset.seek || "0") - 0.25) activeIdx = idx;
      });
      chapterBtns.forEach((b, idx) => b.classList.toggle("active", idx === activeIdx));
    });
  }

  // 2. Interactive SVG Quality & Token Efficiency Chart
  const chartBox = document.getElementById("interactive-svg-chart");
  const chartNote = document.getElementById("interactive-chart-note");
  const chartTabBtns = Array.from(document.querySelectorAll("[data-chart-mode]"));

  function renderSvgChart(modeKey) {
    const spec = CHART_MODES[modeKey];
    if (!spec || !chartBox) return;
    const rows = spec.bars;
    const svgH = rows.length * 48 + 20;
    const minScore = 50;
    const maxScore = 90;
    let svg = `<svg viewBox="0 0 520 ${svgH}" width="100%" height="${svgH}" role="img" aria-label="PlayForge benchmark comparison chart">`;
    rows.forEach((r, idx) => {
      const y = 14 + idx * 48;
      const pct = Math.max(0.08, Math.min(1, (r.score - minScore) / (maxScore - minScore)));
      const barW = Math.round(pct * 228);
      const weight = r.ours ? "700" : "500";
      const labelCol = r.ours ? "#14223c" : "#4b5b75";
      svg += `
        <text x="4" y="${y + 15}" font-size="12.5" font-weight="${weight}" fill="${labelCol}">${r.label}</text>
        <text x="4" y="${y + 31}" font-size="10.5" fill="#6b7c96">${r.sub}</text>
        <rect x="236" y="${y + 6}" width="232" height="22" rx="6" fill="#eef3fa" />
        <rect x="236" y="${y + 6}" width="${barW}" height="22" rx="6" fill="${r.color}" />
        <text x="514" y="${y + 22}" font-size="13" font-weight="700" fill="${labelCol}" text-anchor="end">${r.score.toFixed(2)}</text>
      `;
    });
    svg += `</svg>`;
    chartBox.innerHTML = svg;
    if (chartNote) chartNote.textContent = spec.note;
  }

  chartTabBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      chartTabBtns.forEach((b) => b.classList.toggle("active", b === btn));
      renderSvgChart(btn.dataset.chartMode);
    });
  });
  renderSvgChart("efficiency");

  // 3. Interactive 10-Game Browser Arcade + Genre Filter
  const gridEl = document.getElementById("game-selector-grid");
  const stageEl = document.getElementById("game-stage");
  const overlayEl = document.getElementById("game-poster-overlay");
  const titleEl = document.getElementById("active-game-title");
  const genreEl = document.getElementById("active-game-genre");
  const overlayTitleEl = document.getElementById("overlay-game-title");
  const overlayDescEl = document.getElementById("overlay-game-desc");
  const controlsListEl = document.getElementById("controls-chip-list");
  const launchBtn = document.getElementById("launch-game-btn");
  const reloadBtn = document.getElementById("reload-game-btn");
  const stopBtn = document.getElementById("stop-game-btn");
  const fullscreenBtn = document.getElementById("fullscreen-game-btn");
  const newtabLink = document.getElementById("newtab-game-link");
  const filterBtns = Array.from(document.querySelectorAll("[data-game-filter]"));

  let currentIdx = 0;
  let liveIframe = null;

  const gameUrl = (slug) => `./games/${slug}/index.html`;
  const thumbUrl = (slug) => `./assets/games/${slug}.jpg`;

  function destroyIframe() {
    if (document.pointerLockElement) document.exitPointerLock?.();
    if (liveIframe) {
      liveIframe.src = "about:blank";
      liveIframe.remove();
      liveIframe = null;
    }
    overlayEl.hidden = false;
    reloadBtn.disabled = true;
    stopBtn.disabled = true;
  }

  function mountIframe(slug) {
    destroyIframe();
    if (mainVideo && !mainVideo.paused) mainVideo.pause();
    const iframe = document.createElement("iframe");
    iframe.src = gameUrl(slug);
    iframe.title = `${PLAYABLE_GAMES[currentIdx].title} Live Playable 3D Game`;
    iframe.allow = "fullscreen; pointer-lock; autoplay; gamepad";
    iframe.setAttribute("allowfullscreen", "true");
    stageEl.appendChild(iframe);
    liveIframe = iframe;
    overlayEl.hidden = true;
    reloadBtn.disabled = false;
    stopBtn.disabled = false;
    iframe.addEventListener("load", () => iframe.focus());
  }

  function selectGame(idx, autoLaunch = false) {
    currentIdx = idx;
    const g = PLAYABLE_GAMES[idx];
    titleEl.textContent = g.title;
    genreEl.textContent = g.genre;
    overlayTitleEl.textContent = g.title;
    overlayDescEl.textContent = g.summary;
    overlayEl.style.backgroundImage = `url('${thumbUrl(g.slug)}')`;
    newtabLink.href = gameUrl(g.slug);

    controlsListEl.innerHTML = "";
    g.controls.forEach(([k, action]) => {
      const span = document.createElement("span");
      span.className = "key-chip";
      span.innerHTML = `<kbd>${k}</kbd> ${action}`;
      controlsListEl.appendChild(span);
    });

    Array.from(gridEl.children).forEach((btn, bIdx) => {
      btn.classList.toggle("selected", bIdx === idx);
    });

    if (autoLaunch) mountIframe(g.slug);
    else destroyIframe();
  }

  PLAYABLE_GAMES.forEach((g, idx) => {
    const tile = document.createElement("button");
    tile.type = "button";
    tile.dataset.cat = g.cat;
    tile.className = "game-tile" + (idx === 0 ? " selected" : "");
    tile.innerHTML = `
      <div class="game-tile-thumb">
        <img src="${thumbUrl(g.slug)}" alt="${g.title}">
      </div>
      <div class="game-tile-name">${g.title}</div>
      <div class="game-tile-genre">${g.genre}</div>
    `;
    tile.addEventListener("click", () => {
      const wasRunning = Boolean(liveIframe);
      selectGame(idx, wasRunning);
    });
    gridEl.appendChild(tile);
  });

  filterBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const cat = btn.dataset.gameFilter;
      filterBtns.forEach((b) => b.classList.toggle("active", b === btn));
      Array.from(gridEl.children).forEach((tile) => {
        tile.hidden = cat !== "all" && tile.dataset.cat !== cat;
      });
    });
  });

  launchBtn.addEventListener("click", () => mountIframe(PLAYABLE_GAMES[currentIdx].slug));
  reloadBtn.addEventListener("click", () => { if (liveIframe) mountIframe(PLAYABLE_GAMES[currentIdx].slug); });
  stopBtn.addEventListener("click", () => destroyIframe());
  fullscreenBtn.addEventListener("click", () => {
    if (!liveIframe) mountIframe(PLAYABLE_GAMES[currentIdx].slug);
    const target = liveIframe || stageEl;
    if (target.requestFullscreen) target.requestFullscreen();
  });

  selectGame(0, false);

  // 4. Dual-Case Replay Video vs Diagnostic Keyframe Inspector
  function bindReplayInspector(prefix) {
    const vidB = document.getElementById(`${prefix}-before-video`);
    const vidA = document.getElementById(`${prefix}-after-video`);
    const sBtn = document.getElementById(`${prefix}-sync-btn`);
    const mVidBtn = document.getElementById(`${prefix}-mode-video`);
    const mKfBtn = document.getElementById(`${prefix}-mode-keyframe`);
    const pVid = document.getElementById(`${prefix}-video-pair`);
    const pKf = document.getElementById(`${prefix}-keyframe-pair`);

    if (mVidBtn && mKfBtn && pVid && pKf) {
      mVidBtn.addEventListener("click", () => {
        mVidBtn.classList.add("active");
        mKfBtn.classList.remove("active");
        pVid.hidden = false;
        pKf.hidden = true;
      });
      mKfBtn.addEventListener("click", () => {
        mKfBtn.classList.add("active");
        mVidBtn.classList.remove("active");
        pKf.hidden = false;
        pVid.hidden = true;
      });
    }

    if (vidB && vidA && sBtn) {
      sBtn.addEventListener("click", () => {
        mVidBtn?.click();
        vidB.currentTime = 0;
        vidA.currentTime = 0;
        vidB.play().catch(() => {});
        vidA.play().catch(() => {});
      });
    }
    return { vidB, vidA };
  }

  const meleeInsp = bindReplayInspector("replay");
  const rtsInsp = bindReplayInspector("rts");

  const replayCaseBtns = Array.from(document.querySelectorAll("[data-replay-case]"));
  const replayCasePanels = Array.from(document.querySelectorAll("[data-replay-case-panel]"));
  replayCaseBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.replayCase;
      replayCaseBtns.forEach((b) => b.classList.toggle("active", b === btn));
      replayCasePanels.forEach((p) => { p.hidden = p.dataset.replayCasePanel !== target; });
      const pair = target === "rts" ? rtsInsp : meleeInsp;
      if (pair.vidB && pair.vidA) {
        pair.vidB.currentTime = 0;
        pair.vidA.currentTime = 0;
        pair.vidB.play().catch(() => {});
        pair.vidA.play().catch(() => {});
      }
    });
  });

  // 5. Evaluation Table Tabs
  const evalBtns = Array.from(document.querySelectorAll("[data-eval-tab]"));
  const evalPanels = Array.from(document.querySelectorAll("[data-eval-panel]"));
  evalBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.evalTab;
      evalBtns.forEach((b) => b.classList.toggle("active", b === btn));
      evalPanels.forEach((p) => { p.hidden = p.dataset.evalPanel !== target; });
    });
  });

  // 6. Figure Lightbox
  const dialog = document.getElementById("figure-lightbox");
  const dialogImg = document.getElementById("lightbox-img");
  const dialogTitle = document.getElementById("lightbox-title");
  const dialogClose = document.getElementById("lightbox-close");

  document.querySelectorAll(".zoomable-fig").forEach((box) => {
    box.addEventListener("click", () => {
      const img = box.querySelector("img");
      if (!img || !dialog) return;
      dialogImg.src = img.src;
      dialogImg.alt = img.alt;
      dialogTitle.textContent = box.dataset.title || img.alt || "Figure Preview";
      dialog.showModal();
    });
  });

  if (dialog && dialogClose) {
    dialogClose.addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
  }

  // 7. Copy BibTeX
  const copyBibBtn = document.getElementById("copy-bibtex-btn");
  const bibCode = document.getElementById("bibtex-code");
  if (copyBibBtn && bibCode) {
    copyBibBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(bibCode.textContent.trim());
        const orig = copyBibBtn.textContent;
        copyBibBtn.textContent = "Copied!";
        setTimeout(() => { copyBibBtn.textContent = orig; }, 1800);
      } catch {}
    });
  }

  // 8. Conference Slide-Deck Presentation Mode
  const slides = Array.from(document.querySelectorAll(".deck-slide"));
  const presentBtn = document.getElementById("present-mode-btn");
  const deckBar = document.getElementById("deck-bar");
  const deckIdxEl = document.getElementById("deck-i");
  const deckTotEl = document.getElementById("deck-n");
  const deckTitleEl = document.getElementById("deck-title");
  const deckFillEl = document.getElementById("deck-fill");
  const deckPrev = document.getElementById("deck-prev");
  const deckNext = document.getElementById("deck-next");
  const deckExit = document.getElementById("deck-exit");
  let slideIdx = 0;

  function updateSlide() {
    slides.forEach((s, i) => s.classList.toggle("active-slide", i === slideIdx));
    if (deckIdxEl) deckIdxEl.textContent = String(slideIdx + 1);
    if (deckTotEl) deckTotEl.textContent = String(slides.length);
    if (deckTitleEl) deckTitleEl.textContent = slides[slideIdx]?.dataset.slideTitle || "";
    if (deckFillEl) deckFillEl.style.width = `${((slideIdx + 1) / slides.length) * 100}%`;
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function setPresentMode(on) {
    document.body.classList.toggle("present-mode", on);
    if (deckBar) deckBar.hidden = !on;
    if (on) updateSlide();
  }

  presentBtn?.addEventListener("click", () => setPresentMode(!document.body.classList.contains("present-mode")));
  deckPrev?.addEventListener("click", () => { slideIdx = (slideIdx - 1 + slides.length) % slides.length; updateSlide(); });
  deckNext?.addEventListener("click", () => { slideIdx = (slideIdx + 1) % slides.length; updateSlide(); });
  deckExit?.addEventListener("click", () => setPresentMode(false));

  window.addEventListener("keydown", (e) => {
    if (!document.body.classList.contains("present-mode") || liveIframe) return;
    if (e.key === "ArrowRight" || e.key === "PageDown") {
      slideIdx = Math.min(slides.length - 1, slideIdx + 1);
      updateSlide();
    } else if (e.key === "ArrowLeft" || e.key === "PageUp") {
      slideIdx = Math.max(0, slideIdx - 1);
      updateSlide();
    } else if (e.key === "Escape") {
      setPresentMode(false);
    }
  });
});
