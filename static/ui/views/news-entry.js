/* Taste.io & Watch.Plex.tv inspired editorial News portal (General & Adults 18+). */
import { LIBRARY_STATES } from "../core/media-contract.js";
import { libraryStatusMeta } from "../core/status.js";
import { cancelTask, runMonitoredTask } from "../core/task-client.js";

export const NEWS_DOMAIN = Object.freeze({ name: "news", status: "migrated" });

let newsSearchTimer = null;

async function runNewsTask(path, body, opts = {}) {
  const res = await runMonitoredTask(path, body, opts);
  if (res && (res.status === "failed" || res.status === "cancelled")) {
    throw new Error(res.error || res.message || "News task did not finish.");
  }
  if (res && res.ok === false) {
    throw new Error(res.error || "News task failed.");
  }
  return res;
}

function setNewsRefreshStatus(ctx, message, { active = false, taskId = "" } = {}) {
  const node = document.querySelector(".tmh-news-refresh-status");
  if (!node) return;
  node.hidden = !message;
  const text = node.querySelector(".tmh-news-refresh-status__text");
  if (text) text.textContent = message || "";
  const cancel = node.querySelector(".tmh-news-refresh-status__cancel");
  if (cancel) {
    cancel.hidden = !(active && taskId);
    cancel.dataset.taskId = taskId || "";
  }
}

function safeHref(value) {
  const raw = String(value || "").trim();
  if (!raw || /[\u0000-\u001f\u007f]/.test(raw)) return "";
  try {
    const parsed = new URL(raw);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : "";
  } catch (_) {
    return "";
  }
}

function initialsFor(title) {
  const words = String(title || "").replace(/[^A-Za-z0-9\s]/g, " ").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "MV";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}

function formatSyncTime(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  const parsed = new Date(s);
  if (Number.isNaN(parsed.getTime())) return s.replace("T", " ").slice(0, 16);
  try {
    return parsed.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch (_) {
    return s.replace("T", " ").slice(0, 16);
  }
}

export async function loadNewsFeed(ctx, force = false) {
  const { state, api, render } = ctx;
  const n = state.news;
  if (n.loading && !force) return;
  const key = `${n.category}|${n.type}|${n.q}`;
  if (!force && n.loaded && n.loadedKey === key) return;
  n.loading = true;
  n.error = "";
  const existingResults = document.querySelector(".tmh-news-results");
  if (state.view === "news" && !existingResults) render();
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
    n.curatedExtras = data.curated_extras || {};
    n.lastSync = data.last_sync || null;
    n.needsRefresh = Boolean(data.needs_refresh);
    n.loaded = true;
    n.loadedKey = key;
    loadForYouTaste(ctx, false);
    loadWatches(ctx, false);
    if (data.needs_refresh) {
      const cat = n.category || "general";
      if (n.autoRefreshCategory !== cat) {
        n.autoRefreshCategory = cat;
        setTimeout(() => { refreshNewsFeed(ctx, { auto: true }); }, 0);
      }
    }
  } catch (err) {
    n.error = err.message || "Failed to load news feed.";
  } finally {
    n.loading = false;
    if (state.view === "news") {
      const resultsHost = document.querySelector(".tmh-news-results");
      if (resultsHost) {
        resultsHost.replaceChildren();
        renderNewsResults(resultsHost, ctx);
      } else {
        render();
      }
    }
  }
}

export async function loadWatches(ctx, force = false) {
  const { state, api } = ctx;
  const n = state.news;
  const cat = n.category || "general";
  if (!force && n.watches && n.watchesCategory === cat) return;
  try {
    const res = await api(`/api/news/agent/watches?category=${encodeURIComponent(cat)}`);
    n.watches = Array.isArray(res.watches) ? res.watches : [];
    n.watchesCategory = cat;
    if (state.view === "news") {
      const host = document.querySelector(".tmh-news-watches-slot");
      if (host) {
        host.replaceChildren();
        const section = buildWatchesSection(ctx);
        if (section) host.append(section);
      }
    }
  } catch (_) {
    /* Non-blocking enhancement */
  }
}

function buildWatchesSection(ctx) {
  const { state, el, api, jsonBody, toast, runAsyncAction } = ctx;
  const n = state.news;
  const watches = Array.isArray(n.watches) ? n.watches : [];
  if (!watches.length) return null;
  const cat = n.category || "general";
  return el("section", { class: "tmh-news-section tmh-news-watches" },
    el("div", { class: "tmh-news-section__head" },
      el("div", {},
        el("h2", { class: "tmh-news-section__title", text: "Watched topics & alerts" }),
        el("p", { class: "tmh-news-section__note", text: "Followed topics tracked for new releases." })
      ),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Check updates",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const res = await runNewsTask("/api/news/agent/watches/check", jsonBody({ category: cat }));
          toast(res.total_new ? `Found ${res.total_new} new title(s) across followed topics.` : "All watched topics are up to date.");
          await loadWatches(ctx, true);
        }, { busyText: "Checking..." }),
      })
    ),
    el("div", { class: "tmh-news-watches__list" },
      ...watches.map((w) => el("div", { class: "tmh-news-watch-card" },
        el("div", { class: "tmh-news-watch-card__info" },
          el("strong", { text: w.label || w.prompt }),
          el("div", { class: "tmh-news-pick__meta" },
            el("span", { text: `${w.last_count || 0} tracked` }),
            w.new_count > 0 ? el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: `+${w.new_count} new` }) : null
          )
        ),
        el("div", { class: "v6-inline" },
          el("button", {
            type: "button",
            class: "v6-btn v6-btn--sm v6-btn--primary",
            text: "Open",
            onclick: () => openAiCuratorModal(ctx, w.prompt, { initialPlan: w.plan || null }),
          }),
          el("button", {
            type: "button",
            class: "v6-btn v6-btn--sm",
            text: "Unfollow",
            onclick: async () => {
              await api(`/api/news/agent/watches/${encodeURIComponent(w.watch_key)}`, { method: "DELETE" });
              toast("Topic unfollowed.");
              await loadWatches(ctx, true);
            },
          })
        )
      ))
    )
  );
}

export async function loadForYouTaste(ctx, force = false) {
  const { state, api } = ctx;
  const n = state.news;
  const cat = n.category || "general";
  if (!force && n.forYou && n.forYouCategory === cat) return;
  try {
    const res = await api(`/api/news/agent/for-you?category=${encodeURIComponent(cat)}&limit=10`);
    n.forYou = res;
    n.forYouCategory = cat;
    if (state.view === "news") {
      const greetingSub = document.querySelector(".tmh-news-greeting__sub");
      if (greetingSub && res && res.taste_summary) {
        greetingSub.textContent = `Learned from your library: ${res.taste_summary}`;
      }
      const host = document.querySelector(".tmh-news-foryou-slot");
      if (host) {
        host.replaceChildren();
        const section = buildForYouSection(ctx);
        if (section) host.append(section);
      }
    }
  } catch (_) {
    /* Non-blocking enhancement */
  }
}

export async function refreshNewsFeed(ctx, { auto = false } = {}) {
  const { state, jsonBody, toast } = ctx;
  const n = state.news;
  if (n.refreshing) return;
  n.refreshing = true;
  n.autoRefreshCategory = n.category || "general";
  setNewsRefreshStatus(ctx, auto ? "Refreshing news feed in the background..." : "Starting news refresh...");
  try {
    const res = await runNewsTask("/api/news/refresh", jsonBody({ category: n.category || "general" }), {
      onUpdate: (task) => {
        n.refreshTaskId = task.task_id || "";
        const progress = task.total ? ` (${task.current}/${task.total})` : "";
        setNewsRefreshStatus(ctx, `${task.message || "Refreshing news feed..."}${progress}`, {
          active: Boolean(task.running && task.cancellable),
          taskId: task.task_id || "",
        });
      },
    });
    n.needsRefresh = false;
    toast(res.note || "News feed refreshed.");
    await loadNewsFeed(ctx, true);
  } catch (err) {
    if (err && err.conflict) {
      toast("A news refresh is already running. Track it in the Task Monitor.");
    } else {
      toast(err.message || "News refresh failed.", "error");
    }
  } finally {
    n.refreshing = false;
    n.refreshTaskId = "";
    setNewsRefreshStatus(ctx, "");
  }
}

const SHOWCASE_PAGE_SIZE = 20;

function openNewsShowcase(ctx, { category = "general", eyebrow = "Curated", title = "", actions = [] } = {}) {
  const { el, api, jsonBody, toast, runAsyncAction } = ctx;
  const isAdult = category === "adult";
  const metaRow = el("div", { class: "tmh-news-hero__meta" });
  const statusNote = el("p", { class: "tmh-news-showcase__status", text: "Loading..." });
  const batchBar = el("div", { class: "tmh-news-batchbar", hidden: true });
  const gridHost = el("div", { class: "tmh-news-showcase__grid" });
  const pagerHost = el("div", { class: "tmh-news-pager" });
  const scrollBody = el("div", { class: "tmh-news-showcase__body" }, batchBar, gridHost, pagerHost);
  const selectedTitles = new Set();
  let currentPicks = [];
  let currentPage = 1;
  let currentOnNavigate = null;
  let availabilityMap = {};

  const close = () => {
    document.removeEventListener("keydown", onKeyDown);
    if (overlay.parentNode) overlay.remove();
  };
  const onKeyDown = (e) => {
    if (e.key === "Escape") close();
  };
  document.addEventListener("keydown", onKeyDown);

  const overlay = el("div", {
    class: `tmh-news-showcase-backdrop${isAdult ? " is-adult" : ""}`,
    role: "dialog",
    "aria-modal": "true",
    "aria-label": title || "Curated picks",
    onclick: (e) => {
      if (e.target === overlay) close();
    },
  },
    el("div", { class: "tmh-news-showcase" },
      el("header", { class: "tmh-news-showcase__head" },
        el("div", { class: "tmh-news-showcase__titles" },
          el("span", { class: "tmh-news-badge", text: eyebrow }),
          el("h2", { class: "tmh-news-showcase__title", text: title }),
          metaRow,
          statusNote
        ),
        el("div", { class: "tmh-news-showcase__actions" },
          ...actions,
          el("button", {
            type: "button",
            class: "tmh-news-showcase__close",
            "aria-label": "Close showcase",
            text: "✕",
            onclick: close,
          })
        )
      ),
      scrollBody
    )
  );
  document.body.append(overlay);

  const syncBatchBar = (slice) => {
    const { runDiscoveryQuery } = ctx;
    if (!selectedTitles.size) {
      batchBar.hidden = true;
      batchBar.replaceChildren();
      return;
    }
    batchBar.hidden = false;
    const chosen = Array.from(selectedTitles);
    batchBar.replaceChildren(
      el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: `${chosen.length} selected` }),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Select page",
        onclick: () => {
          slice.forEach((p) => { if (p.title) selectedTitles.add(p.title); });
          renderPage(currentPicks, currentPage, { onNavigate: currentOnNavigate });
        },
      }),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Clear",
        onclick: () => {
          selectedTitles.clear();
          renderPage(currentPicks, currentPage, { onNavigate: currentOnNavigate });
        },
      }),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm v6-btn--primary",
        text: isAdult ? "Send selected to Manual Finder" : "Send selected to Discovery",
        onclick: () => {
          if (chosen.length > 1 && navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(chosen.join("\n")).catch(() => {});
          }
          if (currentOnNavigate) currentOnNavigate();
          runDiscoveryQuery(chosen[0], category);
          if (chosen.length > 1) {
            toast(`Opened '${chosen[0]}' and copied ${chosen.length} selected titles to clipboard.`);
          }
        },
      })
    );
  };

  const checkPageAvailability = async (btn) => {
    const titles = currentPicks.slice((currentPage - 1) * SHOWCASE_PAGE_SIZE, currentPage * SHOWCASE_PAGE_SIZE)
      .map((p) => p.title)
      .filter(Boolean);
    if (!titles.length) return;
    await runAsyncAction(btn, async () => {
      const res = await api("/api/news/agent/availability", jsonBody({ category, titles }));
      availabilityMap = { ...availabilityMap, ...(res.status_by_title || {}) };
      renderPage(currentPicks, currentPage, { onNavigate: currentOnNavigate });
      toast("Availability status updated.");
    }, { busyText: "Checking..." });
  };

  const availBtn = el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm",
    text: "Check availability",
    onclick: (e) => checkPageAvailability(e.currentTarget),
  });
  const headActionsEl = overlay.querySelector(".tmh-news-showcase__actions");
  if (headActionsEl) headActionsEl.insertBefore(availBtn, headActionsEl.firstChild);

  const renderPage = (picks, page = 1, { onNavigate = close } = {}) => {
    const { openCatalogSearch, runDiscoveryQuery } = ctx;
    currentPicks = picks;
    currentOnNavigate = onNavigate;
    const total = picks.length;
    const totalPages = Math.max(1, Math.ceil(total / SHOWCASE_PAGE_SIZE));
    const safePage = Math.min(Math.max(1, page), totalPages);
    currentPage = safePage;
    const start = (safePage - 1) * SHOWCASE_PAGE_SIZE;
    const slice = picks.slice(start, start + SHOWCASE_PAGE_SIZE);

    syncBatchBar(slice);
    gridHost.replaceChildren();
    slice.forEach((pick) => {
      const isChecked = Boolean(pick.title && selectedTitles.has(pick.title));
      const avail = pick.title ? availabilityMap[pick.title.toLowerCase()] : null;
      gridHost.append(
        el("article", { class: `tmh-news-pick tmh-news-pick--showcase${isChecked ? " is-selected" : ""}` },
          el("div", { class: "tmh-news-pick__poster" },
            posterVisual(el, pick),
            el("label", { class: "tmh-news-pick__select", title: "Select for batch action" },
              el("input", {
                type: "checkbox",
                checked: isChecked,
                onchange: (e) => {
                  if (!pick.title) return;
                  if (e.target.checked) selectedTitles.add(pick.title);
                  else selectedTitles.delete(pick.title);
                  syncBatchBar(slice);
                  e.target.closest(".tmh-news-pick")?.classList.toggle("is-selected", e.target.checked);
                },
              })
            ),
            el("div", { class: "tmh-news-pick__overlay" },
              libraryBadgeNode(el, pick),
              (avail && avail.ready_label && !avail.in_library)
                ? el("span", {
                  class: `tmh-news-badge ${avail.indexed ? "tmh-news-badge--ok" : ""}`,
                  text: avail.ready_label,
                })
                : null,
              pick.taste_score ? el("span", { class: "tmh-news-badge tmh-news-badge--match", text: `${pick.taste_score}% Match` }) : null
            )
          ),
          el("div", { class: "tmh-news-pick__body" },
            el("div", {},
              pick.release_code ? el("span", { class: "tmh-news-badge", style: "margin-bottom:4px", text: pick.release_code }) : null,
              el("h4", { class: "tmh-news-pick__title", text: pick.year ? `${pick.title} (${pick.year})` : pick.title }),
              el("div", { class: "tmh-news-pick__meta", text: dedupeMeta(pick.score_label, pick.source_name) }),
              (Array.isArray(pick.genres) && pick.genres.length)
                ? el("div", { class: "tmh-news-pick__genres", text: pick.genres.slice(0, 2).join(" · ") })
                : null,
              pick.taste_reason ? el("div", { class: "tmh-news-pick__reason", text: pick.taste_reason }) : null
            ),
            pickActionButton(
              el,
              pick,
              category,
              openCatalogSearch,
              runDiscoveryQuery,
              onNavigate,
              (p) => openAiCuratorModal(ctx, `List popular and most watched titles for ${p.title}`)
            )
          )
        )
      );
    });

    pagerHost.replaceChildren();
    if (total > SHOWCASE_PAGE_SIZE) {
      const goPage = (p) => {
        renderPage(picks, p, { onNavigate });
        scrollBody.scrollTo({ top: 0, behavior: "smooth" });
      };
      const pagesWrap = el("div", { class: "tmh-news-pager__pages" });
      for (let p = 1; p <= totalPages; p += 1) {
        pagesWrap.append(el("button", {
          type: "button",
          class: `tmh-news-pager__btn${p === safePage ? " is-active" : ""}`,
          text: String(p),
          "aria-current": p === safePage ? "page" : null,
          onclick: () => goPage(p),
        }));
      }
      pagerHost.append(
        el("span", {
          class: "tmh-news-pager__info",
          text: `Showing ${start + 1}–${Math.min(start + slice.length, total)} of ${total}`,
        }),
        el("div", { class: "tmh-news-pager__controls" },
          el("button", {
            type: "button",
            class: "tmh-news-pager__btn",
            text: "← Prev",
            disabled: safePage <= 1,
            onclick: () => goPage(safePage - 1),
          }),
          pagesWrap,
          el("button", {
            type: "button",
            class: "tmh-news-pager__btn",
            text: "Next →",
            disabled: safePage >= totalPages,
            onclick: () => goPage(safePage + 1),
          })
        )
      );
    }
  };

  return { close, metaRow, statusNote, scrollBody, gridHost, pagerHost, renderPage };
}

function openAiCuratorModal(ctx, initialPrompt, { usePlaywright = true, excludeInLibrary = false, initialPlan = null } = {}) {
  const { state, el, api, jsonBody, toast, runAsyncAction } = ctx;
  const category = (state.news && state.news.category) || "general";
  let showcase = null;
  let proposedPlan = initialPlan || null;
  let lastPickTitles = [];
  const chatHistory = [{ role: "user", content: initialPrompt }];

  const followBtn = el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm",
    text: "Follow topic",
    onclick: (e) => runAsyncAction(e.currentTarget, async () => {
      await api("/api/news/agent/watches", jsonBody({
        category,
        label: initialPrompt,
        prompt: initialPrompt,
        plan: proposedPlan || {},
        seen_titles: lastPickTitles,
      }));
      toast("Topic added to Watched Topics.");
      loadWatches(ctx, true);
    }, { busyText: "Saving..." }),
  });

  const refreshBtn = el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm",
    text: "Re-scrape live",
    hidden: true,
    onclick: (e) => runAsyncAction(e.currentTarget, () => executePlan(true), { busyText: "Scraping..." }),
  });

  showcase = openNewsShowcase(ctx, {
    category,
    eyebrow: "AI Curator",
    title: initialPrompt,
    actions: [followBtn, refreshBtn],
  });

  const chatThread = el("div", { class: "tmh-news-chat__thread" });
  const chipsRow = el("div", { class: "tmh-news-chat__chips" });
  const planPreview = el("div", { class: "tmh-news-chat__plan" });
  const isAdultCategory = category === "adult";
  const replyInput = el("input", {
    type: "text",
    class: "v6-input tmh-news-chat__input",
    placeholder: isAdultCategory
      ? "Reply to narrow down (e.g. '2022–2026 only', 'focus NTR / blackmail', or 'Magic Mirror')..."
      : "Reply to narrow down (e.g. '2020–2026 only', 'focus sci-fi drama', or 'indie thrillers')...",
    "aria-label": "Narrow down reply",
  });
  const executeBtn = el("button", {
    type: "button",
    class: "v6-btn v6-btn--primary",
    text: "Approve & Execute Search",
    disabled: true,
    onclick: (e) => runAsyncAction(e.currentTarget, () => executePlan(false), { busyText: "Searching..." }),
  });

  const collapsedSummary = el("span", { text: "Plan ready" });
  const collapsedBar = el("div", { class: "tmh-news-chat__collapsed-bar" },
    collapsedSummary,
    el("button", {
      type: "button",
      class: "v6-btn v6-btn--sm",
      text: "Refine chat",
      onclick: () => {
        chatBox.classList.remove("is-collapsed");
        replyInput.focus();
      },
    })
  );

  const chatBox = el("section", { class: "tmh-news-chat" },
    collapsedBar,
    chatThread,
    planPreview,
    chipsRow,
    el("form", {
      class: "tmh-news-chat__form",
      onsubmit: (e) => {
        e.preventDefault();
        const msg = replyInput.value.trim();
        if (!msg) return;
        replyInput.value = "";
        sendChatTurn(msg);
      },
    },
      replyInput,
      el("button", { type: "submit", class: "v6-btn v6-btn--sm", text: "Refine" }),
      executeBtn
    )
  );
  showcase.scrollBody.insertBefore(chatBox, showcase.gridHost);

  const renderThread = () => {
    chatThread.replaceChildren(
      ...chatHistory.map((m) => el("div", { class: `tmh-news-chat__msg is-${m.role}` },
        el("span", { class: "tmh-news-chat__role", text: m.role === "assistant" ? "AI" : "You" }),
        el("span", { class: "tmh-news-chat__text", text: m.content })
      ))
    );
  };

  const renderPlanSummary = (plan) => {
    planPreview.replaceChildren();
    if (!plan || typeof plan !== "object") return;
    const tags = [];
    const queries = Array.isArray(plan.adult_search_queries) && plan.adult_search_queries.length
      ? plan.adult_search_queries
      : (plan.search_query ? [plan.search_query] : []);
    if (queries.length) tags.push(`Queries: ${queries.join(", ")}`);
    if (plan.person_name) tags.push(`Person: ${plan.person_name}`);
    if (Array.isArray(plan.recommended_titles) && plan.recommended_titles.length) {
      tags.push(`${plan.recommended_titles.length} curated titles`);
    }
    if (plan.year_min || plan.year_max) {
      tags.push(`Years: ${plan.year_min || "any"}–${plan.year_max || "now"}`);
    }
    if (tags.length) {
      planPreview.append(
        el("span", { class: "tmh-news-badge", text: "Proposed plan" }),
        ...tags.map((t) => el("span", { class: "tmh-news-chat__tag", text: t }))
      );
    }
  };

  const sendChatTurn = async (userReply) => {
    if (userReply) chatHistory.push({ role: "user", content: userReply });
    renderThread();
    showcase.statusNote.textContent = "AI Agent is analyzing your request and preparing a narrow-down plan...";
    executeBtn.disabled = true;
    try {
      const res = await runNewsTask("/api/news/agent/chat", jsonBody({
        category,
        prompt: initialPrompt,
        messages: chatHistory,
      }), {
        onUpdate: (task) => {
          if (task.message) showcase.statusNote.textContent = task.message;
        },
      });
      showcase.metaRow.replaceChildren();
      if (res.provider) {
        showcase.metaRow.append(el("span", { class: "tmh-news-badge", text: `AI: ${res.provider}${res.model ? ` (${res.model})` : ""}` }));
      }
      if (res.scraper_capabilities) {
        const pw = res.scraper_capabilities.playwright_available ? "Playwright + HTTP" : "HTTP / TMDB";
        showcase.metaRow.append(el("span", { class: "tmh-news-badge", text: `Scraper: ${pw}` }));
      }
      if (res.assistant_reply) {
        chatHistory.push({ role: "assistant", content: res.assistant_reply });
      }
      renderThread();
      proposedPlan = res.proposed_plan || null;
      renderPlanSummary(proposedPlan);
      chipsRow.replaceChildren(
        ...(Array.isArray(res.suggested_refinements) ? res.suggested_refinements : []).map((chip) => el("button", {
          type: "button",
          class: "tmh-news-kw",
          text: chip,
          onclick: () => sendChatTurn(chip),
        }))
      );
      executeBtn.disabled = false;
      showcase.statusNote.textContent = "Review the plan above, narrow down via chat, or click Approve & Execute Search.";
    } catch (err) {
      showcase.statusNote.textContent = err.message || "Could not prepare AI plan.";
      executeBtn.disabled = false;
    }
  };

  const executePlan = async (refresh = false) => {
      showcase.statusNote.textContent = refresh
      ? "Running fresh live scrape & context ranking (up to 100 titles)..."
      : "Executing approved plan based on your prompt context (up to 100 titles)...";
    try {
      const res = await runNewsTask("/api/news/agent/ask", jsonBody({
        category,
        prompt: initialPrompt,
        use_playwright: usePlaywright,
        exclude_in_library: excludeInLibrary,
        refresh,
        approved_plan: proposedPlan,
      }), {
        onUpdate: (task) => {
          if (task.message) showcase.statusNote.textContent = task.message;
        },
      });
      refreshBtn.hidden = false;
      showcase.metaRow.replaceChildren();
      if (res.provider) {
        showcase.metaRow.append(el("span", { class: "tmh-news-badge", text: `AI: ${res.provider}${res.model ? ` (${res.model})` : ""}` }));
      }
      if (res.scraper_capabilities) {
        const pw = res.scraper_capabilities.playwright_available ? "Playwright + HTTP" : "HTTP / TMDB";
        showcase.metaRow.append(el("span", { class: "tmh-news-badge", text: `Scraper: ${pw}` }));
      }
      const picks = Array.isArray(res.picks) ? res.picks : [];
      lastPickTitles = picks.map((p) => p.title).filter(Boolean);
      const newCount = picks.filter((p) => !p.in_library).length;
      if (picks.length) {
        showcase.metaRow.append(el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: `${picks.length} results` }));
        if (newCount > 0) {
          showcase.metaRow.append(el("span", { class: "tmh-news-badge", text: `${newCount} not in Library` }));
        }
      }
      const parts = [res.agent_note, ...(res.scrape_notes || [])].filter(Boolean);
      showcase.statusNote.textContent = parts.join(" · ") || (picks.length
        ? `Found ${picks.length} verified titles (${newCount} not yet in your Library). Pick any title or click Refine chat.`
        : "No matching picks found yet. Try clicking Refine chat with broader keywords.");
      if (!picks.length) {
        showcase.gridHost.replaceChildren();
        showcase.pagerHost.replaceChildren();
        return;
      }
      showcase.renderPage(picks, 1);
      collapsedSummary.textContent = `Plan executed · ${picks.length} results`;
      chatBox.classList.add("is-collapsed");
    } catch (err) {
      showcase.statusNote.textContent = err.message || "AI Curator failed.";
    }
  };

  renderThread();
  if (proposedPlan) {
    renderPlanSummary(proposedPlan);
    executeBtn.disabled = false;
    executePlan(false);
  } else {
    sendChatTurn("");
  }
}

function buildForYouSection(ctx) {
  const { state, el, api, jsonBody, toast, openCatalogSearch, runDiscoveryQuery, runAsyncAction } = ctx;
  const n = state.news;
  const fy = n.forYou;
  if (!fy || !Array.isArray(fy.picks) || !fy.picks.length) return null;
  const isAdult = n.category === "adult";
  return el("section", { class: "tmh-news-section tmh-news-taste-section" },
    el("div", { class: "tmh-news-section__head" },
      el("div", {},
        el("h2", { class: "tmh-news-section__title", text: isAdult ? "Picked for your 18+ taste" : "Picked for your library" }),
        el("p", { class: "tmh-news-section__note", text: fy.taste_summary || "Learned from your library, ratings, and recent searches." })
      ),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Refresh taste",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const res = await runNewsTask("/api/news/agent/taste/refresh", jsonBody({ category: n.category || "general" }));
          n.forYou = res;
          n.forYouCategory = n.category || "general";
          toast("Taste profile updated from your library.");
          const host = document.querySelector(".tmh-news-foryou-slot");
          if (host) {
            host.replaceChildren();
            const updated = buildForYouSection(ctx);
            if (updated) host.append(updated);
          }
        }, { busyText: "Learning..." }),
      })
    ),
    el("div", { class: "tmh-news-rail" },
      ...fy.picks.slice(0, 10).map((pick) => el("article", { class: "tmh-news-pick" },
        el("div", { class: "tmh-news-pick__poster" },
          posterVisual(el, pick),
          (pick.in_library || pick.taste_score)
            ? el("div", { class: "tmh-news-pick__overlay" },
              pick.in_library ? el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: "In Library" }) : null,
              pick.taste_score ? el("span", { class: "tmh-news-badge tmh-news-badge--match", text: `${pick.taste_score}% Match` }) : null
            )
            : null
        ),
        el("div", { class: "tmh-news-pick__body" },
          el("div", {},
            pick.release_code ? el("span", { class: "tmh-news-badge", style: "margin-bottom:4px", text: pick.release_code }) : null,
            el("h3", { class: "tmh-news-pick__title", text: pick.year ? `${pick.title} (${pick.year})` : pick.title }),
            el("div", { class: "tmh-news-pick__meta", text: dedupeMeta(pick.score_label, pick.source_name) }),
            pick.taste_reason ? el("div", { class: "tmh-news-pick__reason", text: pick.taste_reason }) : null
          ),
          pickActionButton(
            el,
            pick,
            n.category,
            openCatalogSearch,
            runDiscoveryQuery,
            null,
            (p) => openAiCuratorModal(ctx, `List popular and most watched titles for ${p.title}`)
          )
        )
      ))
    )
  );
}

function dedupeMeta(a, b) {
  const s1 = String(a || "").trim();
  const s2 = String(b || "").trim();
  if (!s1) return s2;
  if (!s2) return s1;
  if (s1.toLowerCase() === s2.toLowerCase() || s1.toLowerCase().includes(s2.toLowerCase())) return s1;
  if (s2.toLowerCase().includes(s1.toLowerCase())) return s2;
  return `${s1} · ${s2}`;
}

function libraryBadgeNode(el, pick) {
  if (pick.in_library) {
    return el("span", { class: "tmh-news-badge tmh-news-badge--lib-in", text: libraryStatusMeta(LIBRARY_STATES.IN).label() });
  }
  if (pick.was_in_library) {
    return el("span", { class: "tmh-news-badge tmh-news-badge--lib-was", text: libraryStatusMeta(LIBRARY_STATES.WAS).label() });
  }
  return el("span", { class: "tmh-news-badge tmh-news-badge--lib-not", text: libraryStatusMeta(LIBRARY_STATES.NOT).label() });
}

function posterFallbackNode(el, pick, showSource = true) {
  return el("div", { class: "tmh-news-pick__fallback" },
    el("span", { class: "tmh-news-pick__monogram", text: initialsFor(pick.title) }),
    showSource ? el("span", { class: "tmh-news-pick__src", text: pick.source_name || "Curated" }) : null
  );
}

function posterVisual(el, pick, { showSource = true } = {}) {
  if (pick.poster_url) {
    return el("img", {
      src: pick.poster_url,
      alt: pick.title || "Poster",
      loading: "lazy",
      onerror: (e) => {
        const img = e.currentTarget;
        if (img && img.parentElement) {
          img.replaceWith(posterFallbackNode(el, pick, showSource));
        }
      },
    });
  }
  return posterFallbackNode(el, pick, showSource);
}

function isConcreteMediaPick(pick, category) {
  if (!pick || !pick.title) return false;
  if (pick.item_kind === "explore" || pick.is_explore) return false;
  const title = String(pick.title || "").trim();
  if (/\b(showcase|spotlight|awards?|winners?|nominees?|watchlist|collection|top\s+\d+|best\s+of|series\s+pack)\b/i.test(title)) {
    return false;
  }
  const award = String(pick.award_status || "").toLowerCase();
  const genres = Array.isArray(pick.genres) ? pick.genres.map((g) => String(g).toLowerCase()) : [];
  if (award.includes("pack") || genres.includes("series")) {
    return false;
  }
  if (category === "adult") {
    const hasCode = Boolean(pick.release_code || /\b[A-Z]{2,6}-\d{2,5}\b/.test(title.toUpperCase()));
    const src = String(pick.source_name || "").toLowerCase();
    const fromRealCatalog = src.includes("theporndb") || src.includes("drunkenslug") || src.includes("adults index");
    if (!hasCode && !fromRealCatalog && !pick.year) return false;
  }
  return true;
}

function pickActionButton(el, pick, category, openCatalogSearch, runDiscoveryQuery, onNavigate, onExplore) {
  if (pick.in_library) {
    return el("button", {
      type: "button",
      class: "v6-btn v6-btn--sm",
      text: "Open in Catalog",
      onclick: () => {
        if (onNavigate) onNavigate();
        openCatalogSearch(pick.title);
      },
    });
  }
  if (!isConcreteMediaPick(pick, category) && typeof onExplore === "function") {
    return el("button", {
      type: "button",
      class: "v6-btn v6-btn--sm",
      text: "Explore titles",
      onclick: () => {
        if (onNavigate) onNavigate();
        onExplore(pick);
      },
    });
  }
  return el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm v6-btn--primary",
    text: category === "adult" ? "Find in Manual Finder" : "Find in Discovery",
    onclick: () => {
      if (onNavigate) onNavigate();
      runDiscoveryQuery(pick.title, category);
    },
  });
}

function openTopicExplorer(ctx, { category, query, label, keywordKey = "" }) {
  const { el, api, jsonBody, runDiscoveryQuery, runAsyncAction } = ctx;
  let showcase = null;
  const refreshBtn = el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm",
    text: "Refresh picks",
    onclick: (e) => runAsyncAction(e.currentTarget, () => loadTopic(true), { busyText: "Scraping..." }),
  });
  const directSearchBtn = el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm v6-btn--primary",
    text: category === "adult" ? "Search in Manual Finder" : "Search in Discovery",
    onclick: () => {
      if (showcase) showcase.close();
      runDiscoveryQuery(query || label, category);
    },
  });

  showcase = openNewsShowcase(ctx, {
    category,
    eyebrow: category === "adult" ? "18+ Topic Explorer" : "Curated Explorer",
    title: label || query || "Curated picks",
    actions: [refreshBtn, directSearchBtn],
  });

  const loadTopic = async (refresh = false) => {
    showcase.statusNote.textContent = refresh ? "Scraping fresh titles & covers..." : "Loading curated titles and covers...";
    try {
      const res = await runNewsTask("/api/news/explore", jsonBody({
        category,
        query,
        label,
        keyword_key: keywordKey,
        refresh,
      }), {
        onUpdate: (task) => {
          if (task.message) showcase.statusNote.textContent = task.message;
        },
      });
      const picks = Array.isArray(res.picks) ? res.picks : [];
      if (!picks.length) {
        showcase.gridHost.replaceChildren();
        showcase.pagerHost.replaceChildren();
        showcase.statusNote.textContent = "No matching titles found yet. Try refreshing or searching Discovery directly.";
        return;
      }
      showcase.metaRow.replaceChildren(
        el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: `${picks.length} titles` })
      );
      showcase.statusNote.textContent = category === "adult"
        ? `${picks.length} curated 18+ titles ready — pick one to send to Manual Finder.`
        : `${picks.length} curated titles ready — pick one to search in Discovery.`;
      showcase.renderPage(picks, 1);
      collapsedSummary.textContent = `Plan executed · ${picks.length} results`;
      chatBox.classList.add("is-collapsed");
    } catch (err) {
      showcase.statusNote.textContent = err.message || "Could not load topic picks.";
    }
  };
  loadTopic(false);
}

function openArticleReader(ctx, article, relatedPicks) {
  const { el, openModal, runDiscoveryQuery, openCatalogSearch } = ctx;
  let activeModal = null;
  const closeCurrent = () => {
    if (activeModal && typeof activeModal.close === "function") activeModal.close();
  };
  const briefPoints = Array.isArray(article.brief_points) ? article.brief_points : [];
  const body = el("div", { class: "tmh-news-brief" },
    el("div", { class: "tmh-news-hero__meta" },
      article.badge_label ? el("span", { class: "tmh-news-badge", text: article.badge_label }) : null,
      el("span", { text: [article.source_name || "Editorial", article.published_at].filter(Boolean).join(" · ") })
    ),
    article.subtitle ? el("p", { class: "v6-panel__note", style: "margin:0", text: article.subtitle }) : null,
    el("p", { style: "margin:0;line-height:1.65;max-width:68ch", text: article.body_text || article.summary || "" }),
    briefPoints.length
      ? el("div", { class: "tmh-news-brief__editorial" },
        ...briefPoints.map((pt) => el("div", { class: "tmh-news-brief__point" },
          el("strong", { text: pt.heading || "Editorial note" }),
          el("span", { text: pt.text || "" })
        ))
      )
      : null,
    relatedPicks.length
      ? el("div", { class: "tmh-news-section", style: "margin-top:8px" },
        el("h3", { class: "tmh-news-section__title", text: "Featured picks in this brief" }),
        el("div", { class: "tmh-news-brief__picks" },
          ...relatedPicks.map((pick) => el("div", { class: "tmh-news-pick" },
            el("div", { class: "tmh-news-pick__poster" }, posterVisual(el, pick)),
            el("div", { class: "tmh-news-pick__body" },
              el("div", {},
                el("h4", { class: "tmh-news-pick__title", text: pick.year ? `${pick.title} (${pick.year})` : pick.title }),
                el("div", { class: "tmh-news-pick__meta", text: [pick.score_label, pick.award_status].filter(Boolean).join(" · ") })
              ),
              pickActionButton(
                el,
                pick,
                article.category,
                openCatalogSearch,
                runDiscoveryQuery,
                closeCurrent,
                (p) => openAiCuratorModal(ctx, `List popular and most watched titles for ${p.title}`)
              )
            )
          ))
        )
      )
      : null,
    el("div", { class: "v6-inline", style: "margin-top:6px" },
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm v6-btn--primary",
        text: "Explore titles from this brief",
        onclick: () => {
          closeCurrent();
          openAiCuratorModal(ctx, `List popular and most watched titles related to ${article.title}`);
        },
      }),
      safeHref(article.source_url)
        ? el("a", {
          class: "v6-btn v6-btn--sm",
          href: safeHref(article.source_url),
          target: "_blank",
          rel: "noopener noreferrer",
          text: `Visit ${article.source_name || "source"}`,
        })
        : null
    )
  );
  activeModal = openModal(article.title, body);
}

function timeOfDayGreeting() {
  const hr = new Date().getHours();
  if (hr < 12) return "Good morning";
  if (hr < 17) return "Good afternoon";
  return "Good evening";
}

function buildAiGreetingBanner(ctx, submitAiPrompt) {
  const { state, el } = ctx;
  const n = state.news;
  const isAdult = n.category === "adult";
  const fy = n.forYou || {};
  const picks = Array.isArray(n.picks) ? n.picks : [];
  const notInLib = picks.filter((p) => !p.in_library).length;
  const watchCount = Array.isArray(n.watches) ? n.watches.length : 0;
  const lastSyncStr = n.lastSync && n.lastSync.finished_at ? formatSyncTime(n.lastSync.finished_at) : "";
  const topGenres = ((fy.profile && fy.profile.top_genres) || []).slice(0, 2).map((g) => g.name);
  const tonightPrompt = isAdult
    ? "Top trending JAV and adult releases matching my taste"
    : (topGenres.length
      ? `Top acclaimed ${topGenres.join(" & ")} movies 2022-2026 not in my library`
      : "Top acclaimed movies 2023-2026 not in my library");

  const statsLine = [
    `${picks.length} curated picks`,
    `${notInLib} new to your Library`,
    watchCount ? `${watchCount} watched topic${watchCount === 1 ? "" : "s"}` : "",
    lastSyncStr ? `Updated ${lastSyncStr}` : "",
  ].filter(Boolean).join(" · ");

  return el("div", { class: "tmh-news-greeting" },
    el("div", { class: "tmh-news-greeting__copy" },
      el("div", { class: "tmh-news-greeting__head" },
        el("span", { class: "tmh-news-badge", text: "AI Companion" }),
        el("strong", {
          class: "tmh-news-greeting__title",
          text: `${timeOfDayGreeting()} — here is your ${isAdult ? "18+ & JAV" : "Cinema"} briefing`,
        })
      ),
      el("p", {
        class: "tmh-news-greeting__sub",
        text: fy.taste_summary
          ? `Learned from your library: ${fy.taste_summary}`
          : "Ask AI Curator anything or explore the rubrics below — I learn from your Library and clicks to surface better matches.",
      }),
      el("div", { class: "tmh-news-greeting__stats", text: statsLine })
    ),
    el("button", {
      type: "button",
      class: "v6-btn v6-btn--sm v6-btn--primary",
      text: "Recommend for tonight",
      onclick: () => submitAiPrompt(tonightPrompt),
    })
  );
}

function renderNewsResults(container, ctx) {
  const { state, el, runDiscoveryQuery, openCatalogSearch } = ctx;
  const n = state.news;
  const isAdult = n.category === "adult";
  const activeType = n.type || "all";

  const filterTypes = [
    ["all", "All stories"],
    ["recommendation", "Recommendations"],
    ["awards", "Awards"],
    ["hot_news", "Hot news"],
  ];

  const promptExamples = isAdult
    ? [
      "Top AVN award winners & trending performers",
      "High-rated romantic 18+ films 2024-2026",
    ]
    : [
      "Mind-bending sci-fi 2020-2026 not in my library",
      "Rotten Tomatoes & Letterboxd acclaimed thrillers",
    ];
  const aiInput = el("input", {
    type: "search",
    class: "v6-input tmh-news-curator__input",
    placeholder: isAdult
      ? "Ask AI Curator (e.g. 'AVN winners 2025-2026' or 'top trending performers')..."
      : "Ask AI Curator (e.g. 'Mind-bending sci-fi 2020-2026 not in my library')...",
    "aria-label": "Ask AI Curator",
  });
  let usePlaywright = true;
  let hideLibrary = false;
  const submitAiPrompt = (textOverride) => {
    const q = String(textOverride != null ? textOverride : aiInput.value).trim();
    if (!q) return;
    aiInput.value = q;
    openAiCuratorModal(ctx, q, { usePlaywright, excludeInLibrary: hideLibrary });
  };
  container.append(
    buildAiGreetingBanner(ctx, submitAiPrompt),
    el("form", {
      class: "tmh-news-curator",
      onsubmit: (e) => {
        e.preventDefault();
        submitAiPrompt();
      },
    },
      el("div", { class: "tmh-news-curator__row" },
        el("span", { class: "tmh-news-badge", text: "AI Curator" }),
        aiInput,
        el("button", { type: "submit", class: "v6-btn v6-btn--primary", text: "Ask AI Agent" })
      ),
      el("div", { class: "tmh-news-curator__opts" },
        el("label", { class: "tmh-news-curator__check" },
          el("input", {
            type: "checkbox",
            checked: true,
            onchange: (e) => { usePlaywright = e.target.checked; },
          }),
          el("span", { text: "Use live web / Playwright scrape" })
        ),
        el("label", { class: "tmh-news-curator__check" },
          el("input", {
            type: "checkbox",
            checked: false,
            onchange: (e) => { hideLibrary = e.target.checked; },
          }),
          el("span", { text: "Hide titles already in library" })
        ),
        el("div", { class: "tmh-news-curator__chips" },
          ...promptExamples.map((ex) => el("button", {
            type: "button",
            class: "tmh-news-kw",
            text: ex,
            onclick: () => submitAiPrompt(ex),
          }))
        )
      )
    )
  );

  container.append(
    el("div", { class: "tmh-news-pills", role: "group", "aria-label": "Editorial filter" },
      ...filterTypes.map(([key, label]) => {
        const active = activeType === key;
        return el("button", {
          type: "button",
          "aria-pressed": String(active),
          class: "tmh-news-pill" + (active ? " is-active" : ""),
          text: label,
          onclick: () => {
            n.type = key;
            container.querySelectorAll(".tmh-news-pill").forEach((btn, i) => {
              const isAct = filterTypes[i][0] === key;
              btn.classList.toggle("is-active", isAct);
              btn.setAttribute("aria-pressed", String(isAct));
            });
            loadNewsFeed(ctx, true);
          },
        });
      })
    )
  );

  if (n.error) {
    container.append(el("p", { class: "v6-panel__empty", text: n.error }));
  }

  if (n.loading && !n.articles.length && !n.picks.length) {
    container.append(el("p", { class: "v6-panel__note", text: "Loading editorial feed..." }));
    return;
  }

  const articleIds = new Set(n.articles.map((a) => a.id));
  const visiblePicks = activeType === "all"
    ? n.picks
    : n.picks.filter((p) => !p.article_id || articleIds.has(p.article_id));

  if (!n.articles.length && !visiblePicks.length) {
    container.append(
      el("div", { class: "tmh-news-empty" },
        el("h2", { class: "tmh-news-section__title", text: n.q ? `No stories or picks match "${n.q}".` : "No stories match this filter yet." }),
        el("p", { class: "tmh-news-section__note", text: "Clear the search or switch back to All stories to see all curated picks." }),
        el("button", {
          type: "button",
          class: "v6-btn v6-btn--sm v6-btn--primary",
          text: "Reset filters",
          onclick: () => {
            n.q = "";
            n.type = "all";
            const searchInput = document.querySelector(".tmh-news-search");
            if (searchInput) searchInput.value = "";
            loadNewsFeed(ctx, true);
          },
        })
      )
    );
  }

  const featured = n.articles[0] || null;
  const spotlightPicks = visiblePicks.slice(0, 3);
  if (featured) {
    const heroPicks = n.picks.filter((p) => p.article_id === featured.id);
    container.append(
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
            safeHref(featured.source_url)
              ? el("a", {
                class: "v6-btn",
                href: safeHref(featured.source_url),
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
              posterVisual(el, pick, { showSource: false }),
              el("span", { class: "tmh-news-spot__caption", text: pick.title })
            ))
          )
          : null
      )
    );
  }

  const forYouSlot = el("div", { class: "tmh-news-foryou-slot" });
  const initialForYou = buildForYouSection(ctx);
  if (initialForYou) forYouSlot.append(initialForYou);
  const watchesSlot = el("div", { class: "tmh-news-watches-slot" });
  const initialWatches = buildWatchesSection(ctx);
  if (initialWatches) watchesSlot.append(initialWatches);
  container.append(forYouSlot, watchesSlot);

  const extras = n.curatedExtras || {};
  if (!isAdult && Array.isArray(extras.rubrics) && extras.rubrics.length) {
    container.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("h2", { class: "tmh-news-section__title", text: "Editorial rubrics & spotlights" }),
          el("p", { class: "tmh-news-section__note", text: "Jump into curated film rails by format, festival, or craft" })
        ),
        el("div", { class: "tmh-news-sources-grid" },
          ...extras.rubrics.map((rb) => el("div", { class: "tmh-news-source-card" },
            el("span", { class: "tmh-news-badge", text: rb.tag || "Spotlight" }),
            el("h3", { class: "tmh-news-source-card__name", text: rb.label }),
            el("button", {
              type: "button",
              class: "v6-btn v6-btn--sm v6-btn--primary",
              text: "Explore rubric",
              onclick: () => openTopicExplorer(ctx, {
                category: "general",
                query: rb.query,
                label: rb.label,
                keywordKey: rb.key,
              }),
            })
          ))
        )
      )
    );
  }

  if (isAdult && (Array.isArray(extras.performers) || Array.isArray(extras.studios))) {
    container.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("h2", { class: "tmh-news-section__title", text: "Trending performers & top studios" }),
          el("p", { class: "tmh-news-section__note", text: "Click any performer or studio to launch AI Curator or Manual Finder" })
        ),
        el("div", { class: "tmh-news-spotlight-strip" },
          ...(extras.performers || []).map((name) => el("button", {
            type: "button",
            class: "tmh-news-kw",
            onclick: () => openAiCuratorModal(ctx, `JAV and adult releases starring ${name}`),
          },
            el("span", { class: "tmh-news-kw__tag", text: "Performer" }),
            el("span", { text: name })
          )),
          ...(extras.studios || []).map((studio) => el("button", {
            type: "button",
            class: "tmh-news-kw",
            onclick: () => openAiCuratorModal(ctx, `Top releases from ${studio}`),
          },
            el("span", { class: "tmh-news-kw__tag", text: "Studio" }),
            el("span", { text: studio })
          ))
        )
      )
    );
  }

  if (n.keywords.length) {
    container.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("h2", { class: "tmh-news-section__title", text: "What viewers search when choosing what to watch" }),
          el("p", { class: "tmh-news-section__note", text: "Click any keyword to search Discovery" })
        ),
        el("div", { class: "tmh-news-keywords" },
          ...n.keywords.map((kw) => el("button", {
            type: "button",
            class: "tmh-news-kw",
            onclick: () => openTopicExplorer(ctx, {
              category: n.category,
              query: kw.search_query || kw.label,
              label: kw.label,
              keywordKey: kw.keyword_key || "",
            }),
          },
            el("span", { class: "tmh-news-kw__tag", text: kw.intent_group || "topic" }),
            el("span", { text: kw.label })
          ))
        )
      )
    );
  }

  if (visiblePicks.length) {
    const activeSegment = isAdult ? (n.segment || "all") : "all";
    const segmentPicks = activeSegment === "all"
      ? visiblePicks
      : visiblePicks.filter((p) => (p.segment || "western") === activeSegment);
    const rail = el("div", { class: "tmh-news-rail" },
      ...segmentPicks.slice(0, 16).map((pick) => {
        const textOnly = isAdult && !pick.poster_url;
        return textOnly
          ? el("article", { class: "tmh-news-pick tmh-news-pick--text" },
            el("div", { class: "tmh-news-pick__body" },
              el("div", {},
                el("div", { class: "tmh-news-hero__meta", style: "margin-bottom:6px" },
                  pick.release_code ? el("span", { class: "tmh-news-badge", text: pick.release_code }) : null,
                  pick.award_status ? el("span", { class: "tmh-news-badge", text: pick.award_status }) : null,
                  libraryBadgeNode(el, pick)
                ),
                el("h3", { class: "tmh-news-pick__title", text: pick.year ? `${pick.title} (${pick.year})` : pick.title }),
                el("div", { class: "tmh-news-pick__meta", text: dedupeMeta(pick.score_label, pick.source_name) })
              ),
              pickActionButton(
            el,
            pick,
            n.category,
            openCatalogSearch,
            runDiscoveryQuery,
            null,
            (p) => openAiCuratorModal(ctx, `List popular and most watched titles for ${p.title}`)
          )
            )
          )
          : el("article", { class: "tmh-news-pick" },
            el("div", { class: "tmh-news-pick__poster" },
              posterVisual(el, pick),
              el("div", { class: "tmh-news-pick__overlay" },
                pick.award_status ? el("span", { class: "tmh-news-badge", text: pick.award_status }) : null,
                libraryBadgeNode(el, pick)
              )
            ),
            el("div", { class: "tmh-news-pick__body" },
              el("div", {},
                pick.release_code ? el("span", { class: "tmh-news-badge", style: "margin-bottom:4px", text: pick.release_code }) : null,
                el("h3", { class: "tmh-news-pick__title", text: pick.year ? `${pick.title} (${pick.year})` : pick.title }),
                el("div", { class: "tmh-news-pick__meta", text: dedupeMeta(pick.score_label, pick.source_name) })
              ),
              pickActionButton(
            el,
            pick,
            n.category,
            openCatalogSearch,
            runDiscoveryQuery,
            null,
            (p) => openAiCuratorModal(ctx, `List popular and most watched titles for ${p.title}`)
          )
            )
          );
      })
    );
    const segmentBar = isAdult
      ? el("div", { class: "tmh-news-pills", role: "group", "aria-label": "18+ release segment", style: "margin-bottom:10px" },
        ...[["all", "All 18+"], ["western", "Western / Awards"], ["jav", "JAV & Fanza"]].map(([segKey, segLabel]) => el("button", {
          type: "button",
          class: `tmh-news-pill${activeSegment === segKey ? " is-active" : ""}`,
          "aria-pressed": String(activeSegment === segKey),
          text: segLabel,
          onclick: () => {
            n.segment = segKey;
            const resultsHost = document.querySelector(".tmh-news-results");
            if (resultsHost) {
              resultsHost.replaceChildren();
              renderNewsResults(resultsHost, ctx);
            }
          },
        }))
      )
      : null;
    const scrollRail = (dir) => {
      rail.scrollBy({ left: dir * 640, behavior: "smooth" });
    };
    container.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("div", {},
            el("h2", { class: "tmh-news-section__title", text: isAdult ? "Curated 18+ & awards picks" : "Curated & award-winning picks" }),
            el("p", { class: "tmh-news-section__note", text: "Cross-checked with your Library" })
          ),
          segmentPicks.length > 4
            ? el("div", { class: "tmh-news-rail-controls" },
              el("button", { type: "button", class: "tmh-news-rail-btn", "aria-label": "Scroll picks left", text: "‹", onclick: () => scrollRail(-1) }),
              el("button", { type: "button", class: "tmh-news-rail-btn", "aria-label": "Scroll picks right", text: "›", onclick: () => scrollRail(1) })
            )
            : null
        ),
        segmentBar,
        rail
      )
    );
  }

  const remainingArticles = featured ? n.articles.slice(1) : n.articles;
  if (remainingArticles.length) {
    const syncText = n.lastSync ? formatSyncTime(n.lastSync.finished_at || n.lastSync.started_at) : "";
    container.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("h2", { class: "tmh-news-section__title", text: "Latest editorial briefs & hot news" }),
          syncText ? el("p", { class: "tmh-news-section__note", text: `Updated ${syncText}` }) : null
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
                safeHref(art.source_url)
                  ? el("a", {
                    class: "v6-btn v6-btn--sm",
                    href: safeHref(art.source_url),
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
    container.append(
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
              safeHref(src.base_url) ? el("a", {
                class: "v6-btn v6-btn--sm",
                href: safeHref(src.base_url),
                target: "_blank",
                rel: "noopener noreferrer",
                text: "Open site",
              }) : null,
              el("button", {
                type: "button",
                class: "v6-btn v6-btn--sm v6-btn--primary",
                text: "Explore picks",
                onclick: () => openTopicExplorer(ctx, {
                  category: n.category,
                  query: src.name,
                  label: `${src.name} curated picks`,
                  keywordKey: src.source_key || "",
                }),
              })
            )
          ))
        )
      )
    );
  }
}

export function renderNewsView(host, ctx) {
  const { state, el, toast, runAsyncAction, adultGateApproved, renderAdultGatePanel } = ctx;
  const n = state.news;
  const isAdult = n.category === "adult";

  const switchCategory = (cat) => {
    if (n.category === cat) return;
    n.category = cat;
    n.type = "all";
    n.segment = "all";
    n.loaded = false;
    if (typeof ctx.syncNewsRoute === "function") ctx.syncNewsRoute(cat);
    if (typeof ctx.render === "function") ctx.render();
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
        placeholder: "Filter feed...",
        value: n.q || "",
        "aria-label": "Filter news feed",
        oninput: (e) => {
          n.q = e.target.value;
          if (newsSearchTimer) clearTimeout(newsSearchTimer);
          newsSearchTimer = setTimeout(() => loadNewsFeed(ctx, true), 220);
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

  const refreshStatus = el("div", { class: "tmh-news-refresh-status", hidden: !n.refreshing },
    el("span", { class: "tmh-news-refresh-status__text", text: n.refreshing ? "Refreshing news feed..." : "" }),
    el("button", {
      type: "button",
      class: "v6-btn v6-btn--sm tmh-news-refresh-status__cancel",
      text: "Cancel refresh",
      hidden: true,
      onclick: () => {
        const taskId = n.refreshTaskId;
        if (!taskId) return;
        cancelTask(taskId)
          .then(() => toast("Stopping news refresh; saved changes are kept."))
          .catch((err) => toast(err.message || "Could not cancel the news refresh.", "error"));
      },
    })
  );

  const portal = el("div", { class: "tmh-news-portal" + (isAdult ? " is-adult" : "") }, masthead, refreshStatus);

  if (isAdult && !adultGateApproved()) {
    portal.append(renderAdultGatePanel("Unlock 18+ Adults Movies News, AVN/XBIZ awards, and curated picks."));
    host.append(portal);
    return;
  }

  const resultsHost = el("div", { class: "tmh-news-results" });
  renderNewsResults(resultsHost, ctx);
  portal.append(resultsHost);
  host.append(portal);
}
