/* Home Hero carousel.
 *
 * The carousel owns only DOM and interaction state. Navigation
 * and the controller's teardown boundary are injected.
 */

const HERO_SLIDE_MS = 6000;
let manualPause = null;

function heroSlides() {
  return [
    {
      theme: "tmh",
      accent: "#00a8e1",
      image: "/static/ui/cinematic/promo0.jpg",
      badge: "TORBOX MEDIA HUB",
      title: "Your cinema.",
      subtitle: "Your next story.",
      copy: "Pick up where you left off or find a film for tonight, from TorBox or your own collection.",
      actions: [
        { label: "Tonight’s picks", primary: true, jump: "tonight" },
        { label: "My watchlist", jump: "saved" },
      ],
    },
    {
      theme: "torbox",
      accent: "#22d3ee",
      image: "/static/ui/cinematic/promo1.jpg",
      badge: "TORBOX CLOUD",
      title: "Stream from TorBox.",
      subtitle: "Save disk space.",
      copy: "Play cached torrents and Usenet files from the cloud without saving a second copy.",
      facts: ["Affiliate link","Subscription required","Check bonus eligibility on TorBox"],
      actions: [
        { label: "Sign up · 7-day bonus offer", primary: true, href: "https://bit.ly/TorBox7DaysAdditions" },
      ],
    },
    {
      theme: "roxxy",
      accent: "#f472b6",
      image: "/static/ui/cinematic/promo2.jpg",
      badge: "ROXXY HUB",
      title: "Curated feeds.",
      subtitle: "Your next watch.",
      copy: "Explore Donghua, Indonesian cinema and more. Review the sources before choosing a video.",
      facts: ["18+ feeds","Affiliate link","Availability varies by source"],
      actions: [
        { label: "Explore Roxxy feeds", primary: true, href: "https://bit.ly/VideoFeeds" },
        { label: "Open in TMH", view: "roxxy" },
      ],
    },
  ];
}

export function renderHomeHero(host, ctx) {
  const { el, showView, getSlideIndex, setSlideIndex, openSettingsSection } = ctx;
  const slides = heroSlides();
  const hasItems = Boolean(ctx.state && Array.isArray(ctx.state.items) && ctx.state.items.length);
  if (!hasItems) {
    slides[0].copy = "Connect TorBox Cloud or add your local media folders to build your personal cinema catalog.";
    slides[0].actions = [
      { label: "Start setup", primary: true, settingsSection: "connections" },
      { label: "Browse curated films", view: "discover" },
    ];
    if (slides.length > 2) slides.pop();
  }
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
          type: "button",
          text: action.label,
          onclick: () => {
            if (action.jump) ctx.jump(action.jump);
            else if (action.settingsSection && typeof openSettingsSection === "function") openSettingsSection(action.settingsSection);
            else showView(action.view);
          },
        }));
    });
    return el("article", {
      class: "v6-hcar__slide", role: "group", "aria-roledescription": "slide",
      "aria-label": `${index + 1} of ${slides.length} — ${slide.badge}`,
    },
      media,
      el("div", { class: "v6-hcar__content" },
        el("span", { class: "v6-hcar__badge", text: slide.badge }),
        el("h1", { class: "v6-hcar__title" }, slide.title, el("span", { text: slide.subtitle })),
        el("p", { class: "v6-hcar__copy", text: slide.copy }),
        actions,
        slide.facts ? el("p", { class: "v6-hcar__note" },...slide.facts.map(text=>el("span",{text}))) : null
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
  const stopped = () => manualPause ?? reduceMotion;
  const pauseButton = el("button", { class: "tmh-pause", type: "button" });
  function refreshPause() {
    const label = stopped() ? "Resume rotation" : "Pause rotation";
    pauseButton.title = label;
    pauseButton.setAttribute("aria-label", label);
    pauseButton.classList.toggle("is-stopped", stopped());
  }
  pauseButton.addEventListener("click", () => {
    manualPause = !stopped();
    refreshPause();
    if (!stopped()) { paused = false; pauseButton.blur(); }
  });
  refreshPause();
  root.append(el("div", {class: "tmh-controls"}, prevBtn, dotRow, nextBtn, pauseButton));

  function paintProgress(progress) {
    const fill = dotFills[active];
    if (fill) fill.style.transform = `scaleX(${Math.max(0, Math.min(1, progress))})`;
  }
  function go(index, fromTimer) {
    active = (index + slides.length) % slides.length;
    panels.forEach((panel, i) => {
      const on = i === active;
      panel.inert = !on;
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
    if (!paused && !stopped() && !document.hidden) {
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
  root.addEventListener("touchcancel", () => setPaused(false));
  document.addEventListener("visibilitychange", onVisibility);
  go(Number(getSlideIndex()) % slides.length);
  host.append(root);
  rafId = window.requestAnimationFrame(tick);
  return destroy;
}
