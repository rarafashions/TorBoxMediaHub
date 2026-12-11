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
        ["Katalog", numberLabel(totals.total)],
        ["Cloud", numberLabel(totals.cloud)],
        ["Lokal", numberLabel(totals.total - totals.cloud)],
        ["Subtitle", numberLabel(totals.hasSub)],
      ],
      title: "Streaming cloud-to-local, tanpa unduh dan tanpa menunggu.",
      copy: "TMH memutar media langsung dari TorBox Cloud lewat API streaming — nol unduhan dan nol duplikasi penyimpanan. Subtitle terlacak otomatis, progres tonton tersimpan, Trakt mengisi rekomendasi, dan playlist .m3u siap diputar di VLC maupun MPV.",
      points: ["Direct API Streaming", "Subtitle Otomatis", "Integrasi Trakt", "Playlist .m3u · VLC & MPV"],
      actions: [
        { label: "Buka Library", primary: true, view: "library" },
        { label: "Pengaturan", view: "settings" },
      ],
      note: "Self-hosted · Seluruh kredensial tetap tersimpan di server Anda",
    },
    {
      theme: "torbox",
      accent: "#22d3ee",
      image: "https://images.unsplash.com/photo-1558494949-ef010cbdcc31?auto=format&fit=crop&w=1920&q=80",
      badge: "TORBOX CLOUD • +7 DAYS BONUS",
      stats: [["Cache", "Instant"], ["Torrent", "Server-side"], ["Usenet", "Supported"], ["Bandwidth", "Unlimited"]],
      title: "Mesin di balik streaming instan Anda.",
      copy: "TorBox Cloud mengunduh torrent dan usenet di sisi server, lalu menyajikannya ke TMH sebagai cache yang siap streaming dalam hitungan detik. Penyimpanan lokal tetap lega, tidak perlu VPN, dan tidak ada seeding yang membebani koneksi rumah.",
      points: ["Cached Torrents", "Usenet Ready", "Tanpa Beban Lokal", "Tanpa VPN"],
      actions: [
        { label: "Klaim +7 Days Bonus", primary: true, href: "https://bit.ly/TorBox7DaysAdditions" },
        { label: "Buat Akun TorBox", href: "https://bit.ly/TorBox7DaysAdditions" },
      ],
      note: "Tautan afiliasi · Akun dan langganan TorBox diperlukan untuk fitur terkait",
    },
    {
      theme: "roxxy",
      accent: "#f472b6",
      image: "https://images.unsplash.com/photo-1522869635100-9f4c5e86aa37?auto=format&fit=crop&w=1920&q=80",
      badge: "ROXXY HUB • CURATED VIDEO FEEDS",
      stats: [["Feeds", "18+"], ["Katalog", "Kurasi"], ["Sumber", "Multi"], ["Alur", "Cloud / Lokal"]],
      title: "Kurasi video feed tanpa batas, mulus dengan pemutar Anda.",
      copy: "Roxxy Hub menghadirkan feed video terkurasi — JAV, English Adult, OnlyFans, Donghua, hingga film Indonesia — langsung di dalam TMH. Pilih sumber, tinjau detail, lalu lanjutkan ke alur unduhan atau pemutaran yang Anda pakai sehari-hari.",
      points: ["Multiple Feeds", "Smart Curation", "Discovery Terintegrasi", "Cloud atau Lokal"],
      actions: [
        { label: "Jelajahi Roxxy Feeds", primary: true, href: "https://bit.ly/VideoFeeds" },
        { label: "Buka di TMH", view: "roxxy" },
      ],
      note: "Tautan afiliasi · Ketersediaan katalog bergantung pada Roxxy dan sumbernya",
    },
  ];
}

export function renderHomeHero(host, ctx) {
  const { el, showView, getSlideIndex, setSlideIndex } = ctx;
  const slides = heroSlides(ctx);
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const root = el("section", {
    class: "v6-hcar",
    "aria-label": "Sorotan TorBox Media Hub",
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
      "aria-label": `${index + 1} dari ${slides.length} — ${slide.badge}`,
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
    "aria-label": "Slide sebelumnya", text: "‹", onclick: () => go(active - 1),
  });
  const nextBtn = el("button", {
    class: "v6-hcar__nav v6-hcar__nav--next", type: "button",
    "aria-label": "Slide berikutnya", text: "›", onclick: () => go(active + 1),
  });
  const dotRow = el("div", { class: "v6-hcar__dots", role: "tablist", "aria-label": "Pilih slide" });
  slides.forEach((slide, index) => {
    const fill = el("span", { class: "v6-hcar__dot-fill" });
    const dot = el("button", {
      class: "v6-hcar__dot", type: "button", role: "tab",
      "aria-label": `Tampilkan slide ${index + 1}: ${slide.badge}`,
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
      dot.setAttribute("aria-current", on ? "true" : "false");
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
