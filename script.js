const PLAYABLE_GAMES = [
  {
    slug: "banner-keep-siege",
    title: "Banner Keep",
    genre: "First-Person Medieval Siege",
    summary: "Featured PlayForge case study: open-world campaign map, reusable save/load checkpoints, directional longsword & heater-shield parries, gatehouse boss duel, and iron portcullis winch.",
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

document.addEventListener("DOMContentLoaded", () => {
  // 1. Main Demo Video Chapter Seeking
  const mainVideo = document.getElementById("main-demo-video");
  const chapterBtns = Array.from(document.querySelectorAll(".chapter-btn"));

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
        if (cur >= parseFloat(btn.dataset.seek || "0") - 0.2) activeIdx = idx;
      });
      chapterBtns.forEach((b, idx) => b.classList.toggle("active", idx === activeIdx));
    });
  }

  // 2. Interactive 10-Game Browser Arcade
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

  let currentIdx = 0;
  let liveIframe = null;

  function gameUrl(slug) {
    return `./games/${slug}/index.html`;
  }

  function thumbUrl(slug) {
    return `./assets/games/${slug}.jpg`;
  }

  function destroyIframe() {
    if (document.pointerLockElement) {
      document.exitPointerLock?.();
    }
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
    // Pause main demo video so audio tracks don't overlap
    if (mainVideo && !mainVideo.paused) {
      mainVideo.pause();
    }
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
    iframe.addEventListener("load", () => {
      iframe.focus();
    });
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

    if (autoLaunch) {
      mountIframe(g.slug);
    } else {
      destroyIframe();
    }
  }

  PLAYABLE_GAMES.forEach((g, idx) => {
    const tile = document.createElement("button");
    tile.type = "button";
    tile.className = "game-tile" + (idx === 0 ? " selected" : "");
    tile.innerHTML = `
      <div class="game-tile-thumb">
        <img src="${thumbUrl(g.slug)}" alt="${g.title}" loading="lazy">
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

  launchBtn.addEventListener("click", () => {
    mountIframe(PLAYABLE_GAMES[currentIdx].slug);
  });

  reloadBtn.addEventListener("click", () => {
    if (liveIframe) mountIframe(PLAYABLE_GAMES[currentIdx].slug);
  });

  stopBtn.addEventListener("click", () => {
    destroyIframe();
  });

  fullscreenBtn.addEventListener("click", () => {
    if (!liveIframe) {
      mountIframe(PLAYABLE_GAMES[currentIdx].slug);
    }
    const target = liveIframe || stageEl;
    if (target.requestFullscreen) target.requestFullscreen();
  });

  selectGame(0, false);

  // 3. Synchronized Same-Checkpoint Before/After Replay Controls
  const vidBefore = document.getElementById("replay-before-video");
  const vidAfter = document.getElementById("replay-after-video");
  const syncBtn = document.getElementById("replay-sync-btn");
  const toggleReplayBtn = document.getElementById("replay-toggle-btn");

  if (vidBefore && vidAfter && syncBtn && toggleReplayBtn) {
    syncBtn.addEventListener("click", () => {
      vidBefore.currentTime = 0;
      vidAfter.currentTime = 0;
      vidBefore.play().catch(() => {});
      vidAfter.play().catch(() => {});
      toggleReplayBtn.textContent = "Pause Comparison";
    });
    toggleReplayBtn.addEventListener("click", () => {
      if (vidBefore.paused) {
        vidAfter.currentTime = vidBefore.currentTime;
        vidBefore.play().catch(() => {});
        vidAfter.play().catch(() => {});
        toggleReplayBtn.textContent = "Pause Comparison";
      } else {
        vidBefore.pause();
        vidAfter.pause();
        toggleReplayBtn.textContent = "Resume Comparison";
      }
    });
  }

  // 4. Evaluation Table Tabs
  const evalBtns = Array.from(document.querySelectorAll("[data-eval-tab]"));
  const evalPanels = Array.from(document.querySelectorAll("[data-eval-panel]"));
  evalBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.evalTab;
      evalBtns.forEach((b) => b.classList.toggle("active", b === btn));
      evalPanels.forEach((p) => {
        p.hidden = p.dataset.evalPanel !== target;
      });
    });
  });

  // 5. Figure Click-to-Enlarge Lightbox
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
    dialog.addEventListener("click", (e) => {
      if (e.target === dialog) dialog.close();
    });
  }

  // 6. Copy BibTeX Button
  const copyBibBtn = document.getElementById("copy-bibtex-btn");
  const bibCode = document.getElementById("bibtex-code");
  if (copyBibBtn && bibCode) {
    copyBibBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(bibCode.textContent.trim());
        const orig = copyBibBtn.textContent;
        copyBibBtn.textContent = "Copied!";
        setTimeout(() => {
          copyBibBtn.textContent = orig;
        }, 1800);
      } catch {}
    });
  }
});
