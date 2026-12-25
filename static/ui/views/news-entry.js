/* Taste.io & Watch.Plex.tv inspired editorial News portal (General & Adults 18+). */

export const NEWS_DOMAIN = Object.freeze({ name: "news", status: "migrated" });

function initialsFor(title) {
  const words = String(title || "").replace(/[^A-Za-z0-9\s]/g, " ").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "MV";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}

export async function loadNewsFeed(ctx, force = false) {
  const { state, api, render } = ctx;
  const n = state.news;
  if (n.loading && !force) return;
  const key = `${n.category}|${n.type}|${n.q}`;
  if (!force && n.loaded && n.loadedKey === key) return;
  n.loading = true;
  n.error = "";
  if (state.view === "news") render();
  try {
    const params = new URLSearchParams({
      category: n.category || "general",
      type: n.type || "all",
      q: n.q || "",
    });
    const data = await api(`/api/news/feed?${params.toString()}`);
    n.articles = Array.isArray(data.articles) ? data.articles : [];
    n.picks = Array.isArray(data.picks) ? data.picks : [];
    n.keywords = Array.isArray(data.keywords) ? data.keywords : [];
    n.sources = Array.isArray(data.sources) ? data.sources : [];
    n.lastSync = data.last_sync || null;
    n.loaded = true;
    n.loadedKey = key;
  } catch (err) {
    n.error = err.message || "Failed to load news feed.";
  } finally {
    n.loading = false;
    if (state.view === "news") render();
  }
}

export async function refreshNewsFeed(ctx) {
  const { state, api, jsonBody, toast } = ctx;
  const n = state.news;
  const res = await api("/api/news/refresh", jsonBody({ category: n.category || "general" }));
  toast(res.note || "News feed refreshed.");
  await loadNewsFeed(ctx, true);
}

function posterVisual(el, pick) {
  if (pick.poster_url) {
    return el("img", {
      src: pick.poster_url,
      alt: pick.title || "Poster",
      loading: "lazy",
      onerror: (e) => {
        const img = e.currentTarget;
        if (img && img.parentElement) img.remove();
      },
    });
  }
  return el("div", { class: "tmh-news-pick__fallback" },
    el("span", { class: "tmh-news-pick__monogram", text: initialsFor(pick.title) }),
    el("span", { style: "font-size:12px;opacity:.85", text: pick.source_name || "Curated" })
  );
}

function openArticleReader(ctx, article, relatedPicks) {
  const { el, openModal, runDiscoveryQuery } = ctx;
  let activeModal = null;
  const body = el("div", { class: "v6-detail" },
    el("p", { class: "v6-panel__note", text: `${article.source_name || "Editorial"} · ${article.published_at || ""}` }),
    el("h2", { class: "v6-detail__title", text: article.title }),
    article.subtitle ? el("p", { class: "v6-panel__note", text: article.subtitle }) : null,
    el("p", { style: "line-height:1.65;max-width:68ch", text: article.body_text || article.summary || "" }),
    relatedPicks.length
      ? el("div", { class: "tmh-news-section", style: "margin-top:18px" },
        el("h3", { class: "tmh-news-section__title", text: "Featured picks in this brief" }),
        el("div", { class: "tmh-news-rail" },
          ...relatedPicks.map((pick) => el("div", { class: "tmh-news-pick" },
            el("div", { class: "tmh-news-pick__poster" }, posterVisual(el, pick)),
            el("div", { class: "tmh-news-pick__body" },
              el("div", {},
                el("h4", { class: "tmh-news-pick__title", text: pick.year ? `${pick.title} (${pick.year})` : pick.title }),
                el("div", { class: "tmh-news-pick__meta", text: [pick.score_label, pick.award_status].filter(Boolean).join(" · ") })
              ),
              el("button", {
                class: "v6-btn v6-btn--sm v6-btn--primary",
                type: "button",
                text: "Find in Discovery",
                onclick: () => {
                  if (activeModal && typeof activeModal.close === "function") activeModal.close();
                  runDiscoveryQuery(pick.title, article.category);
                },
              })
            )
          ))
        )
      )
      : null,
    article.source_url
      ? el("div", { class: "v6-inline", style: "margin-top:18px" },
        el("a", {
          class: "v6-btn v6-btn--sm",
          href: article.source_url,
          target: "_blank",
          rel: "noopener noreferrer",
          text: `Visit ${article.source_name || "source"}`,
        })
      )
      : null
  );
  activeModal = openModal(article.title, body);
}

export function renderNewsView(host, ctx) {
  const { state, el, runAsyncAction, runDiscoveryQuery, openCatalogSearch, adultGateApproved, renderAdultGatePanel } = ctx;
  const n = state.news;
  const isAdult = n.category === "adult";

  const switchCategory = (cat) => {
    if (n.category === cat) return;
    n.category = cat;
    n.type = "all";
    n.loaded = false;
    if (typeof ctx.syncNewsRoute === "function") ctx.syncNewsRoute(cat);
    loadNewsFeed(ctx, true);
  };

  const tabBar = el("div", {
    class: "tmh-news-cats",
    role: "tablist",
    "aria-label": "News categories",
    onkeydown: (e) => {
      const tabs = Array.from(tabBar.querySelectorAll('[role="tab"]'));
      const idx = tabs.indexOf(document.activeElement);
      if (idx < 0 || !tabs.length) return;
      let next = null;
      if (e.key === "ArrowRight") next = (idx + 1) % tabs.length;
      else if (e.key === "ArrowLeft") next = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = tabs.length - 1;
      if (next == null) return;
      e.preventDefault();
      tabs[next].click();
      tabs[next].focus();
    },
  },
    el("button", {
      type: "button",
      role: "tab",
      tabindex: !isAdult ? "0" : "-1",
      "aria-selected": String(!isAdult),
      class: "tmh-news-cat" + (!isAdult ? " is-active" : ""),
      text: "General Movies",
      onclick: () => switchCategory("general"),
    }),
    el("button", {
      type: "button",
      role: "tab",
      tabindex: isAdult ? "0" : "-1",
      "aria-selected": String(isAdult),
      class: "tmh-news-cat" + (isAdult ? " is-active" : ""),
      text: "Adults Movies (18+)",
      onclick: () => switchCategory("adult"),
    })
  );

  const masthead = el("div", { class: "tmh-news-masthead" },
    tabBar,
    el("div", { class: "tmh-news-controls" },
      el("input", {
        type: "search",
        class: "tmh-news-search",
        placeholder: isAdult ? "Search AVN, XBIZ, 18+ picks..." : "Search movies, awards, keywords...",
        value: n.q || "",
        "aria-label": "Search news and curated picks",
        oninput: (e) => {
          n.q = e.target.value;
          loadNewsFeed(ctx, true);
        },
      }),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Refresh feed",
        onclick: (e) => runAsyncAction(e.currentTarget, () => refreshNewsFeed(ctx), { busyText: "Refreshing..." }),
      })
    )
  );

  const portal = el("div", { class: "tmh-news-portal" + (isAdult ? " is-adult" : "") }, masthead);

  if (isAdult && !adultGateApproved()) {
    portal.append(renderAdultGatePanel("Unlock 18+ Adults Movies News, AVN/XBIZ awards, and curated picks."));
    host.append(portal);
    return;
  }

  const filterTypes = [
    ["all", "All stories"],
    ["recommendation", "Recommendations"],
    ["awards", "Awards"],
    ["hot_news", "Hot news"],
  ];
  portal.append(
    el("div", { class: "tmh-news-pills", role: "group", "aria-label": "Editorial filter" },
      ...filterTypes.map(([key, label]) => el("button", {
        type: "button",
        class: "tmh-news-pill" + ((n.type || "all") === key ? " is-active" : ""),
        text: label,
        onclick: () => {
          n.type = key;
          loadNewsFeed(ctx, true);
        },
      }))
    )
  );

  if (n.error) {
    portal.append(el("p", { class: "v6-panel__empty", text: n.error }));
  }

  if (n.loading && !n.articles.length) {
    portal.append(el("p", { class: "v6-panel__note", text: "Loading editorial feed..." }));
    host.append(portal);
    return;
  }

  const featured = n.articles[0] || null;
  const spotlightPicks = n.picks.slice(0, 3);
  if (featured) {
    const heroPicks = n.picks.filter((p) => p.article_id === featured.id);
    portal.append(
      el("section", { class: "tmh-news-hero" },
        el("div", { class: "tmh-news-hero__copy" },
          el("h1", { class: "tmh-news-hero__title", text: featured.title }),
          el("p", { class: "tmh-news-hero__sub", text: featured.summary || featured.subtitle || "" }),
          el("div", { class: "tmh-news-hero__meta" },
            featured.badge_label ? el("span", { class: "tmh-news-badge", text: featured.badge_label }) : null,
            featured.source_name ? el("span", { text: featured.source_name }) : null,
            featured.published_at ? el("span", { text: featured.published_at }) : null
          ),
          el("div", { class: "tmh-news-hero__actions" },
            el("button", {
              type: "button",
              class: "v6-btn v6-btn--primary",
              text: "Read full brief",
              onclick: () => openArticleReader(ctx, featured, heroPicks),
            }),
            featured.source_url
              ? el("a", {
                class: "v6-btn",
                href: featured.source_url,
                target: "_blank",
                rel: "noopener noreferrer",
                text: "Open reference guide",
              })
              : null
          )
        ),
        spotlightPicks.length
          ? el("div", { class: "tmh-news-spotlight", "aria-label": "Top spotlight picks" },
            ...spotlightPicks.map((pick) => el("button", {
              type: "button",
              class: "tmh-news-spot",
              title: `Find ${pick.title} in Discovery`,
              onclick: () => pick.in_library ? openCatalogSearch(pick.title) : runDiscoveryQuery(pick.title, n.category),
            },
              posterVisual(el, pick),
              el("span", { class: "tmh-news-spot__caption", text: pick.title })
            ))
          )
          : null
      )
    );
  }

  if (n.keywords.length) {
    portal.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("h2", { class: "tmh-news-section__title", text: "What viewers search when choosing what to watch" }),
          el("p", { class: "tmh-news-section__note", text: "Click any keyword to search Discovery" })
        ),
        el("div", { class: "tmh-news-keywords" },
          ...n.keywords.map((kw) => el("button", {
            type: "button",
            class: "tmh-news-kw",
            onclick: () => runDiscoveryQuery(kw.search_query || kw.label, n.category),
          },
            el("span", { class: "tmh-news-kw__tag", text: kw.intent_group || "topic" }),
            el("span", { text: kw.label })
          ))
        )
      )
    );
  }

  if (n.picks.length) {
    portal.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("h2", { class: "tmh-news-section__title", text: isAdult ? "Curated 18+ & Awards Picks" : "Curated & Award-Winning Picks" }),
          el("p", { class: "tmh-news-section__note", text: "Cross-checked with your Library" })
        ),
        el("div", { class: "tmh-news-rail" },
          ...n.picks.slice(0, 16).map((pick) => el("article", { class: "tmh-news-pick" },
            el("div", { class: "tmh-news-pick__poster" },
              posterVisual(el, pick),
              el("div", { class: "tmh-news-pick__overlay" },
                pick.award_status ? el("span", { class: "tmh-news-badge", text: pick.award_status }) : null,
                pick.in_library ? el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: "In Library" }) : null
              )
            ),
            el("div", { class: "tmh-news-pick__body" },
              el("div", {},
                el("h3", { class: "tmh-news-pick__title", text: pick.year ? `${pick.title} (${pick.year})` : pick.title }),
                el("div", { class: "tmh-news-pick__meta", text: [pick.score_label, pick.source_name].filter(Boolean).join(" · ") })
              ),
              pick.in_library
                ? el("button", {
                  type: "button",
                  class: "v6-btn v6-btn--sm",
                  text: "Open in Catalog",
                  onclick: () => openCatalogSearch(pick.title),
                })
                : el("button", {
                  type: "button",
                  class: "v6-btn v6-btn--sm v6-btn--primary",
                  text: "Find in Discovery",
                  onclick: () => runDiscoveryQuery(pick.title, n.category),
                })
            )
          ))
        )
      )
    );
  }

  const remainingArticles = featured ? n.articles.slice(1) : n.articles;
  if (remainingArticles.length) {
    portal.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("h2", { class: "tmh-news-section__title", text: "Latest editorial briefs & hot news" }),
          el("p", { class: "tmh-news-section__note", text: n.lastSync ? `Updated ${n.lastSync.finished_at || n.lastSync.started_at}` : "" })
        ),
        el("div", { class: "tmh-news-articles-grid" },
          ...remainingArticles.map((art) => {
            const rel = n.picks.filter((p) => p.article_id === art.id);
            return el("article", { class: "tmh-news-card" },
              el("div", {},
                el("div", { class: "tmh-news-card__meta" },
                  el("span", { class: "tmh-news-badge", text: art.badge_label || "Editorial" }),
                  el("span", { text: [art.source_name, art.published_at].filter(Boolean).join(" · ") })
                ),
                el("h3", { class: "tmh-news-card__title", text: art.title }),
                el("p", { class: "tmh-news-card__summary", text: art.summary || art.subtitle || "" })
              ),
              el("div", { class: "v6-inline" },
                el("button", {
                  type: "button",
                  class: "v6-btn v6-btn--sm v6-btn--primary",
                  text: "Read brief",
                  onclick: () => openArticleReader(ctx, art, rel),
                }),
                art.source_url
                  ? el("a", {
                    class: "v6-btn v6-btn--sm",
                    href: art.source_url,
                    target: "_blank",
                    rel: "noopener noreferrer",
                    text: "Source",
                  })
                  : null
              )
            );
          })
        )
      )
    );
  }

  if (n.sources.length) {
    portal.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("h2", { class: "tmh-news-section__title", text: "Reference curation portals" }),
          el("p", { class: "tmh-news-section__note", text: "Trusted sources powering Smart App recommendations" })
        ),
        el("div", { class: "tmh-news-sources-grid" },
          ...n.sources.map((src) => el("div", { class: "tmh-news-source" },
            el("div", {},
              el("strong", { text: src.name }),
              el("span", { style: "display:block;margin-top:4px", text: src.description || src.source_type })
            ),
            el("div", { class: "v6-inline" },
              el("a", {
                class: "v6-btn v6-btn--sm",
                href: src.base_url,
                target: "_blank",
                rel: "noopener noreferrer",
                text: "Open site",
              }),
              el("button", {
                type: "button",
                class: "v6-btn v6-btn--sm v6-btn--primary",
                text: "Find in Discovery",
                onclick: () => runDiscoveryQuery(src.name, n.category),
              })
            )
          ))
        )
      )
    );
  }

  host.append(portal);
}
