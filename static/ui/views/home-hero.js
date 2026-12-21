/* Home Hero carousel.
 *
 * The carousel owns only DOM and interaction state. Catalog aggregates,
 * navigation, and the controller's teardown boundary are injected.
 */

const HERO_SLIDE_MS = 6000;

function heroSlides(ctx) {
  const { catalogTotals, numberLabel } = ctx;
  const totals = catalogTotals();
  return [
    {
      theme: "tmh",
      accent: "#00a8e1",
      image: "https://images.unsplash.com/photo-1489599849927-2ee91cede3ba?auto=format&fit=crop&w=1920&q=80",
      badge: "TORBOX MEDIA HUB • ZERO-DOWNLOAD STREAMING",
      stats: [
        ["Catalog", numberLabel(totals.total)],
        ["Cloud", numberLabel(totals.cloud)],
        ["Local", numberLabel(totals.total - totals.cloud)],
        ["Subtitles", numberLabel(totals.hasSub)],
      ],
      title: "Cloud-to-local streaming, with no downloads and no waiting.",
      copy: "TMH plays media straight from TorBox Cloud through its streaming API — zero downloads and zero duplicate storage. Subtitles are tracked automatically, watch progress is saved, Trakt fills in recommendations, and .m3u playlists are ready for VLC or MPV.",
      points: ["Direct API streaming", "Automatic subtitles", "Trakt integration", "Playlist .m3u · VLC & MPV"],
      actions: [
        { label: "Open library", primary: true, view: "library" },
        { label: "Settings", view: "settings" },
      ],
      note: "Self-hosted · All credentials stay on your own server",
    },
    {
      theme: "torbox",
      accent: "#22d3ee",
      image: "https://images.unsplash.com/photo-1558494949-ef010cbdcc31?auto=format&fit=crop&w=1920&q=80",
      badge: "TORBOX CLOUD • +7 DAYS BONUS",
      stats: [["Cache", "Instant"], ["Torrent", "Server-side"], ["Usenet", "Supported"], ["Bandwidth", "Unlimited"]],
      title: "The engine behind your instant streaming.",
      copy: "TorBox Cloud downloads torrents and Usenet on the server side, then serves them to TMH as cache that is ready to stream in seconds. Local storage stays free, no VPN is needed, and no seeding weighs down your home connection.",
      points: ["Cached torrents", "Usenet ready", "No local load", "No VPN"],
      actions: [
        { label: "Claim +7 days bonus", primary: true, href: "https://bit.ly/TorBox7DaysAdditions" },
        { label: "Create a TorBox account", href: "https://bit.ly/TorBox7DaysAdditions" },
      ],
      note: "Affiliate link · A TorBox account and subscription are required for related features",
    },
    {
      theme: "roxxy",
      accent: "#f472b6",
      image: "https://images.unsplash.com/photo-1522869635100-9f4c5e86aa37?auto=format&fit=crop&w=1920&q=80",
      badge: "ROXXY HUB • CURATED VIDEO FEEDS",
      stats: [["Feeds", "18+"], ["Catalog", "Curated"], ["Sources", "Multi"], ["Flow", "Cloud / Local"]],
      title: "Endless curated video feeds, seamless with your player.",
      copy: "Roxxy Hub brings curated video feeds — JAV, English Adult, OnlyFans, Donghua, and Indonesian films — right into TMH. Pick a source, review the details, then continue to the download or playback flow you use every day.",
      points: ["Multiple feeds", "Smart curation", "Integrated discovery", "Cloud or local"],
      actions: [
        { label: "Explore Roxxy feeds", primary: true, href: "https://bit.ly/VideoFeeds" },
        { label: "Open in TMH", view: "roxxy" },
      ],
      note: "Affiliate link · Catalog availability depends on Roxxy and its sources",
    },
  ];
}

export function renderHomeHero(host, ctx) {
  const { el, showView, getSlideIndex, setSlideIndex } = ctx;
  const slides = heroSlides(ctx);
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const root = el("section", {
    class: "v6-hcar",
    "aria-label": "TorBox Media Hub highlights",
    "aria-roledescription": "carousel",
  });
  const viewport = el("div", { class: "v6-hcar__viewport" });
  const panels = [];
  const dots = [];
  const dotFills = [];
  let active = 0;
  let elapsed = 0;
  let paused = false;
  let destroyed = false;
  let rafId = 0;
  let lastTs = 0;

  function slidePanel(slide, index) {
    const media = el("div", { class: "v6-hcar__media", "aria-hidden": "true" },
      el("img", {
        class: "v6-hcar__img", src: slide.image, alt: "",
        loading: index === 0 ? "eager" : "lazy", decoding: "async",
        referrerpolicy: "no-referrer",
        onerror: (event) => { event.currentTarget.style.display = "none"; },
      }),
      el("div", { class: "v6-hcar__scrim" })
    );
    const actions = el("div", { class: "v6-hcar__actions" });
    slide.actions.forEach((action) => {
      actions.append(action.href
        ? el("a", {
          class: "v6-hcar__cta" + (action.primary ? " v6-hcar__cta--primary" : ""),
          href: action.href, target: "_blank", rel: "noopener noreferrer sponsored", text: action.label,
        })
        : el("button", {
          class: "v6-hcar__cta" + (action.primary ? " v6-hcar__cta--primary" : ""),
          type: "button", text: action.label, onclick: () => showView(action.view),
        }));
    });
    return el("article", {
      class: "v6-hcar__slide", role: "group", "aria-roledescription": "slide",
      "aria-label": `${index + 1} of ${slides.length} — ${slide.badge}`,
    },
      media,
      el("div", { class: "v6-hcar__content" },
        el("span", { class: "v6-hcar__badge", text: slide.badge }),
        el("h1", { class: "v6-hcar__title", text: slide.title }),
        el("p", { class: "v6-hcar__copy", text: slide.copy }),
        el("div", { class: "v6-hcar__stats" },
          ...slide.stats.map(([label, value]) => el("span", { class: "v6-hcar__stat" },
            el("em", { text: value }), el("span", { text: label })
          ))
        ),
        el("div", { class: "v6-hcar__points" },
          ...slide.points.map((point) => el("span", { class: "v6-hcar__point", text: point }))
        ),
        actions,
        el("p", { class: "v6-hcar__note", text: slide.note })
      )
    );
  }

  slides.forEach((slide, index) => {
    const panel = slidePanel(slide, index);
    panel.dataset.theme = slide.theme;
    panel.style.setProperty("--hc-accent", slide.accent);
    panels.push(panel);
    viewport.append(panel);
  });
  root.append(viewport);

  const prevBtn = el("button", {
    class: "v6-hcar__nav v6-hcar__nav--prev", type: "button",
    "aria-label": "Previous slide", text: "‹", onclick: () => go(active - 1),
  });
  const nextBtn = el("button", {
    class: "v6-hcar__nav v6-hcar__nav--next", type: "button",
    "aria-label": "Next slide", text: "›", onclick: () => go(active + 1),
  });
  const dotRow = el("div", { class: "v6-hcar__dots", role: "group", "aria-label": "Choose slide" });
  slides.forEach((slide, index) => {
    const fill = el("span", { class: "v6-hcar__dot-fill" });
    const dot = el("button", {
      class: "v6-hcar__dot", type: "button",
      "aria-label": `Show slide ${index + 1}: ${slide.badge}`,
      onclick: () => go(index),
    }, fill);
    dots.push(dot);
    dotFills.push(fill);
    dotRow.append(dot);
  });
  root.append(prevBtn, nextBtn, dotRow);

  function paintProgress(progress) {
    const fill = dotFills[active];
    if (fill) fill.style.transform = `scaleX(${Math.max(0, Math.min(1, progress))})`;
  }
  function go(index, fromTimer) {
    active = (index + slides.length) % slides.length;
    panels.forEach((panel, i) => {
      const on = i === active;
      panel.classList.toggle("is-active", on);
      panel.setAttribute("aria-hidden", on ? "false" : "true");
    });
    dots.forEach((dot, i) => {
      const on = i === active;
      dot.classList.toggle("is-active", on);
      if (on) dot.setAttribute("aria-current", "true");
      else dot.removeAttribute("aria-current");
    });
    dotFills.forEach((fill, i) => { if (i !== active) fill.style.transform = "scaleX(0)"; });
    root.style.setProperty("--hc-accent", slides[active].accent);
    setSlideIndex(active);
    if (!fromTimer) elapsed = 0;
    paintProgress(elapsed / HERO_SLIDE_MS);
  }
  function destroy() {
    if (destroyed) return;
    destroyed = true;
    if (rafId) window.cancelAnimationFrame(rafId);
    rafId = 0;
    document.removeEventListener("visibilitychange", onVisibility);
  }
  function setPaused(value) {
    paused = value;
    root.classList.toggle("is-paused", value);
  }
  function tick(ts) {
    if (destroyed) return;
    if (!root.isConnected) { destroy(); return; }
    if (!lastTs) lastTs = ts;
    const delta = Math.min(ts - lastTs, 250);
    lastTs = ts;
    if (!paused && !reduceMotion) {
      elapsed += delta;
      if (elapsed >= HERO_SLIDE_MS) { elapsed = 0; go(active + 1, true); }
    }
    paintProgress(elapsed / HERO_SLIDE_MS);
    rafId = window.requestAnimationFrame(tick);
  }
  const onVisibility = () => setPaused(document.hidden);

  root.addEventListener("mouseenter", () => setPaused(true));
  root.addEventListener("mouseleave", () => setPaused(false));
  root.addEventListener("focusin", () => setPaused(true));
  root.addEventListener("focusout", (event) => {
    if (!root.contains(event.relatedTarget)) setPaused(false);
  });
  root.addEventListener("keydown", (event) => {
    if (event.key === "ArrowLeft") { event.preventDefault(); go(active - 1); }
    if (event.key === "ArrowRight") { event.preventDefault(); go(active + 1); }
  });
  let touchX = 0;
  let touchY = 0;
  root.addEventListener("touchstart", (event) => {
    const touch = event.changedTouches[0];
    touchX = touch.clientX; touchY = touch.clientY; setPaused(true);
  }, { passive: true });
  root.addEventListener("touchend", (event) => {
    const touch = event.changedTouches[0];
    const dx = touch.clientX - touchX;
    const dy = touch.clientY - touchY;
    if (Math.abs(dx) > 44 && Math.abs(dx) > Math.abs(dy)) go(active + (dx < 0 ? 1 : -1));
    setPaused(false);
  }, { passive: true });
  document.addEventListener("visibilitychange", onVisibility);
  go(Number(getSlideIndex()) % slides.length);
  host.append(root);
  if (!reduceMotion) rafId = window.requestAnimationFrame(tick);
  return destroy;
}
