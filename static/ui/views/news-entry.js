/* Taste.io & Watch.Plex.tv inspired editorial News portal (General & Adults 18+). */
import { LIBRARY_STATES } from "../core/media-contract.js";
import { libraryStatusMeta } from "../core/status.js";
import { cancelTask, runMonitoredTask, watchTask } from "../core/task-client.js";
import { createSourceStorageDashboard } from "./source-storage.js";
import { createConfirmDialog } from "../core/v6-ui.js";
import { torboxRequest } from "../core/discovery/download.js";

export const NEWS_DOMAIN = Object.freeze({ name: "news", status: "migrated" });

let newsSearchTimer = null;

export function resetNewsCategory(state, category) {
  const n = state.news;
  const nextCategory = category === "adult" ? "adult" : "general";
  if (n.category === nextCategory) return false;
  n.loadRequestSeq = (Number(n.loadRequestSeq) || 0) + 1;
  n.category = nextCategory;
  n.type = "all";
  n.segment = "all";
  n.q = "";
  n.articles = [];
  n.picks = [];
  n.keywords = [];
  n.sources = [];
  n.feederHealth = [];
  n.lastSync = null;
  n.needsRefresh = false;
  n.dailyRefresh = null;
  n.curatedExtras = {};
  n.articleFilterCounts = {};
  n.articleFilterCountsKey = "";
  n.forYou = null;
  n.forYouCategory = "";
  n.watches = [];
  n.watchesCategory = "";
  n.artistsState = null;
  n.loading = false;
  n.loaded = false;
  n.loadedKey = "";
  n.error = "";
  return true;
}

function containNewsOverlayFocus(overlay, onEscape) {
  const opener = document.activeElement;
  let closed = false;
  const focusable = () => Array.from(overlay.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
  )).filter((node) => !node.hidden && node.getAttribute("aria-hidden") !== "true" && node.offsetParent !== null);
  const onKeyDown = (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      onEscape();
      return;
    }
    if (event.key !== "Tab") return;
    const items = focusable();
    if (!items.length) {
      event.preventDefault();
      overlay.focus();
      return;
    }
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && (document.activeElement === first || !overlay.contains(document.activeElement))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (document.activeElement === last || !overlay.contains(document.activeElement))) {
      event.preventDefault();
      first.focus();
    }
  };
  overlay.addEventListener("keydown", onKeyDown);
  (focusable()[0] || overlay).focus();
  return () => {
    if (closed) return;
    closed = true;
    overlay.removeEventListener("keydown", onKeyDown);
    if (opener && opener.isConnected && typeof opener.focus === "function") opener.focus();
  };
}

async function runNewsTask(path, body, opts = {}) {
  let payload = body;
  if (payload && typeof payload === "object" && typeof payload.body === "string" && payload.method) {
    try {
      payload = JSON.parse(payload.body);
    } catch {
      payload = body;
    }
  }
  const res = await runMonitoredTask(path, payload, opts);
  if (res && res.truncated) {
    throw new Error(res.message || "The task result could not be displayed.");
  }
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

function dailyRefreshLabel(status = {}) {
  if (status.status === "failed" || status.status === "cancelled" || status.status === "blocked") return "AUTO REFRESH FAILED TODAY";
  if (status.status === "starting") return "AUTO REFRESH STARTING";
  if (status.status === "completed" || status.status === "partial") return "AUTO CHECKED TODAY";
  if (status.status === "satisfied_by_manual") return "REFRESHED TODAY";
  if (status.status === "recovered_by_manual") return "MANUAL REFRESH COMPLETED TODAY";
  if (status.status === "disabled") return "AUTO REFRESH DISABLED";
  if (status.status === "state_unavailable") return "AUTO REFRESH STATUS UNAVAILABLE";
  return status.due ? "AUTO REFRESH DUE" : "";
}

function updateDailyRefreshLabel(status = {}) {
  const node = document.querySelector(".tmh-news-daily-refresh-status");
  if (!node) return;
  const label = dailyRefreshLabel(status);
  node.textContent = label;
  node.hidden = !label;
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

const XBIZ_GENERIC_COVER_URL = "https://www.xbiz.com/static/images/xbiznews.jpg";

function articleCoverUrl(article) {
  const coverUrl = safeHref(article && article.cover_url);
  return coverUrl === XBIZ_GENERIC_COVER_URL ? "" : coverUrl;
}

function articleVisualCoverUrl(article, relatedPicks = []) {
  return articleCoverUrl(article)
    || relatedPicks.map((pick) => safeHref(pick && pick.poster_url)).find(Boolean)
    || "";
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
  const requestCategory = n.category || "general";
  const requestType = n.type || "all";
  const requestQuery = n.q || "";
  const key = `${requestCategory}|${requestType}|${requestQuery}`;
  if (!force && n.loaded && n.loadedKey === key) return;
  const requestSeq = (Number(n.loadRequestSeq) || 0) + 1;
  n.loadRequestSeq = requestSeq;
  n.loading = true;
  n.error = "";
  const existingResults = document.querySelector(".tmh-news-results");
  if (state.view === "news" && !existingResults) render();
  try {
    const params = new URLSearchParams({
      category: requestCategory,
      type: requestType,
      q: requestQuery,
    });
    const data = await api(`/api/news/feed?${params.toString()}`);
    if (requestSeq !== n.loadRequestSeq) return;
    const countKey = `${requestCategory}|${requestQuery}`;
    if (n.articleFilterCountsKey !== countKey) {
      const countTypes = ["all", "recommendation", "awards", "hot_news"];
      const countResults = await Promise.allSettled(countTypes.map(async (type) => {
        if (type === requestType) return [type, data];
        const countParams = new URLSearchParams({
          category: requestCategory,
          type,
          q: requestQuery,
        });
        return [type, await api(`/api/news/feed?${countParams.toString()}`)];
      }));
      if (requestSeq !== n.loadRequestSeq) return;
      const counts = {};
      for (const result of countResults) {
        if (result.status !== "fulfilled") continue;
        const [type, payload] = result.value;
        if (Array.isArray(payload.articles)) counts[type] = payload.articles.length;
      }
      if (requestSeq === n.loadRequestSeq && countKey === `${n.category || "general"}|${n.q || ""}`) {
        n.articleFilterCounts = counts;
        n.articleFilterCountsKey = countTypes.every((type) => Number.isFinite(counts[type])) ? countKey : "";
      }
    }
    if (requestSeq !== n.loadRequestSeq) return;
    n.articles = Array.isArray(data.articles) ? data.articles : [];
    n.picks = Array.isArray(data.picks) ? data.picks : [];
    n.keywords = Array.isArray(data.keywords) ? data.keywords : [];
    n.sources = Array.isArray(data.sources) ? data.sources : [];
    n.feederHealth = Array.isArray(data.feeder_health) ? data.feeder_health : [];
    n.curatedExtras = data.curated_extras || {};
    n.lastSync = data.last_sync || null;
    n.needsRefresh = Boolean(data.needs_refresh);
    n.dailyRefresh = data.daily_refresh || null;
    updateDailyRefreshLabel(n.dailyRefresh);
    n.loaded = true;
    n.loadedKey = key;
    loadForYouTaste(ctx, false);
    loadWatches(ctx, false);
    if (data.daily_refresh?.due) {
      const attemptKey = String(data.daily_refresh.local_date || "today");
      if (n.autoRefreshAttemptKey !== attemptKey) {
        n.autoRefreshAttemptKey = attemptKey;
        setTimeout(() => { refreshNewsFeed(ctx, { auto: true }); }, 0);
      }
    }
  } catch (err) {
    if (requestSeq === n.loadRequestSeq) n.error = err.message || "Failed to load news feed.";
  } finally {
    if (requestSeq === n.loadRequestSeq) n.loading = false;
    if (requestSeq === n.loadRequestSeq && state.view === "news") {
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

function formatRelativeCheckTime(iso) {
  const raw = String(iso || "").trim();
  if (!raw) return "No recorded activity";
  const ts = Date.parse(raw);
  if (Number.isNaN(ts)) return "Recently updated";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "Updated just now";
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `Updated ${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `Updated ${diffHr}h ago`;
  const diffDays = Math.floor(diffHr / 24);
  return `Updated ${diffDays}d ago`;
}

function isWatchStale(w) {
  const raw = String((w && w.last_checked_at) || "").trim();
  if (!raw) return true;
  const ts = Date.parse(raw);
  if (Number.isNaN(ts)) return true;
  return (Date.now() - ts) >= 21600000;
}

function radarActivityFromResult(result) {
  const checked = Math.max(0, Number(result?.checked) || 0);
  const failed = Math.max(0, Number(result?.failed) || 0);
  const partial = Math.max(0, Number(result?.partial) || 0);
  const deferred = Math.max(0, Number(result?.deferred) || 0);
  const found = Math.max(0, Number(result?.total_new) || 0);
  const labels = (rows) => (Array.isArray(rows) ? rows : []).map((row) => String(row?.label || "Unnamed topic").trim()).filter(Boolean);
  const details = [];
  if (failed) details.push(`Failed: ${labels(result.errors).join(", ") || `${failed} topic(s)`}.`);
  if (partial) details.push(`Some sources unavailable: ${labels(result.partial_watches).join(", ") || `${partial} topic(s)`}.`);
  if (deferred) details.push(`${deferred} topic(s) were not checked due to the per-run limit${labels(result.deferred_watches).length ? `: ${labels(result.deferred_watches).join(", ")}` : ""}.`);
  if (failed && !checked) return { kind: "error", message: `Release Radar could not check ${failed} topic(s). Saved alerts remain available.`, details };
  if (!checked && !failed) return { kind: "info", message: "No topics were checked.", details };
  const prefix = failed || partial || deferred ? "Release Radar check incomplete." : "Release Radar check completed.";
  return { kind: failed || partial || deferred ? "warn" : "info", message: `${prefix} Checked ${checked} topic(s); found ${found} new title(s).`, details };
}

function setRadarActivity(ctx, category, activity) {
  const { state, el } = ctx;
  const n = state.news;
  n.radarActivity = n.radarActivity || {};
  n.radarActivity[category] = activity;
  if (state.view !== "news" || (n.category || "general") !== category) return;
  const host = document.querySelector(".tmh-news-watches-slot");
  if (host) {
    const status = host.querySelector(".tmh-radar-activity");
    if (status) {
      status.hidden = false;
      status.className = `tmh-radar-activity tmh-radar-activity--${activity.kind}`;
      status.replaceChildren(el("p", { text: activity.message }), ...(activity.details || []).map((detail) => el("p", { text: detail })));
    }
    const button = host.querySelector(".tmh-news-watches__check-btn");
    if (button) {
      button.disabled = Boolean(n.watchCheckInFlight);
      button.textContent = n.watchCheckInFlight ? "Checking..." : "Check updates";
    }
  }
}

export async function loadWatches(ctx, force = false) {
  const { state, api, toast } = ctx;
  const n = state.news;
  const cat = n.category || "general";
  if (!force && n.watches && n.watchesCategory === cat) return;
  try {
    const res = await api(`/api/news/agent/watches?category=${encodeURIComponent(cat)}`);
    if ((n.category || "general") !== cat) return;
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
    const autoKey = `tmh_radar_auto_${cat}`;
    let alreadyAutoChecked = false;
    n.radarAutoAttempted = n.radarAutoAttempted || {};
    try {
      alreadyAutoChecked = sessionStorage.getItem(autoKey) === "1" || Boolean(n.radarAutoAttempted[cat]);
    } catch (_) {
      alreadyAutoChecked = Boolean(n.radarAutoAttempted[cat]);
    }
    if (!alreadyAutoChecked && n.watches.length > 0 && n.watches.some(isWatchStale) && !n.watchCheckInFlight) {
      try { sessionStorage.setItem(autoKey, "1"); } catch (_) {}
      n.radarAutoAttempted[cat] = true;
      n.watchCheckInFlight = true;
      setRadarActivity(ctx, cat, { kind: "info", message: "Release Radar is checking followed topics...", details: [] });
      runNewsTask("/api/news/agent/watches/check", { category: cat, only_stale: true })
        .then((chk) => {
          n.watchCheckInFlight = false;
          const activity = radarActivityFromResult(chk || {});
          setRadarActivity(ctx, cat, activity);
          if ((activity.kind !== "info" || Number(chk?.total_new) > 0) && typeof toast === "function") toast(activity.message, activity.kind);
          return loadWatches(ctx, true);
        })
        .catch((err) => {
          n.watchCheckInFlight = false;
          const message = err?.conflict ? "A Release Radar check is already running. See Task Monitor." : "Release Radar check failed. Saved alerts remain available; try again.";
          setRadarActivity(ctx, cat, { kind: "error", message, details: [] });
          if (typeof toast === "function") toast(message, "error");
        });
    }
  } catch (_) {
    const message = "Could not load followed topics. Please try again.";
    setRadarActivity(ctx, cat, { kind: "error", message, details: [] });
    if (typeof toast === "function") toast(message, "error");
  }
}

function buildWatchesSection(ctx) {
  const { state, el, api, toast, runAsyncAction } = ctx;
  const n = state.news;
  const watches = Array.isArray(n.watches) ? n.watches : [];
  if (!watches.length) return null;
  const cat = n.category || "general";
  const totalNew = watches.reduce((acc, w) => acc + (Number(w.new_count) || 0), 0);
  const activity = n.radarActivity?.[cat];
  return el("section", { class: "tmh-news-section tmh-news-watches" },
    el("div", { class: "tmh-news-section__head" },
      el("div", {},
        el("div", { class: "v6-inline" },
          el("h2", { class: "tmh-news-section__title", text: "Watched topics & alerts" }),
          totalNew > 0 ? el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: `+${totalNew} new` }) : null
        ),
        el("p", { class: "tmh-news-section__note", text: "Proactive release radar for followed topics and artists." })
      ),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm tmh-news-watches__check-btn",
        text: n.watchCheckInFlight ? "Checking..." : "Check updates",
        disabled: Boolean(n.watchCheckInFlight),
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          if (n.watchCheckInFlight) return;
          n.watchCheckInFlight = true;
          n.radarAutoAttempted = n.radarAutoAttempted || {};
          n.radarAutoAttempted[cat] = true;
          try { sessionStorage.setItem(`tmh_radar_auto_${cat}`, "1"); } catch (_) {}
          setRadarActivity(ctx, cat, { kind: "info", message: "Release Radar is checking followed topics...", details: [] });
          try {
            const res = await runNewsTask("/api/news/agent/watches/check", { category: cat, force: true });
            n.watchCheckInFlight = false;
            const activity = radarActivityFromResult(res || {});
            setRadarActivity(ctx, cat, activity);
            toast(activity.message, activity.kind);
            await loadWatches(ctx, true);
          } catch (err) {
            const message = err?.conflict ? "A Release Radar check is already running. See Task Monitor." : "Release Radar check failed. Saved alerts remain available; try again.";
            n.watchCheckInFlight = false;
            setRadarActivity(ctx, cat, { kind: "error", message, details: [] });
            toast(message, "error");
          } finally {
            n.watchCheckInFlight = false;
          }
        }, { busyText: "Checking..." }),
      })
    ),
    el("div", { class: `tmh-radar-activity tmh-radar-activity--${activity?.kind || "info"}`, role: "status", "aria-live": "polite", hidden: !activity },
      activity ? el("p", { text: activity.message }) : null,
      ...((activity && activity.details) || []).map((detail) => el("p", { text: detail }))
    ),
    el("div", { class: "tmh-news-watches__list" },
      ...watches.map((w) => {
        const newTitles = Array.isArray(w.new_titles) ? w.new_titles : [];
        const hasNew = (Number(w.new_count) || 0) > 0;
        const previewTitles = newTitles.slice(0, 4);
        const remainingCount = Math.max(0, newTitles.length - previewTitles.length);
        const makeTitleButton = (item) => {
          const titleText = typeof item === "string" ? item : String((item && (item.title || item.code)) || "");
          const yearText = item && item.year ? ` (${item.year})` : "";
          const libText = item && item.in_library ? " · In Library" : "";
          return el("button", {
            type: "button",
            class: "tmh-news-watch-new__chip",
            text: `${titleText}${yearText}${libText}`,
            title: `Check sources for ${titleText}`,
            "aria-label": `Check sources for ${titleText}`,
            disabled: !titleText.trim(),
            onclick: () => openReleaseRadarSources(ctx, item, cat, w.plan || {}),
          });
        };
        return el("div", { class: `tmh-news-watch-card${hasNew ? " tmh-news-watch-card--has-new" : ""}` },
          el("div", { class: "tmh-news-watch-card__top" },
            el("div", { class: "tmh-news-watch-card__info" },
              el("strong", { text: w.label || w.prompt }),
              el("div", { class: "tmh-news-pick__meta" },
                el("span", { text: `${w.last_count || 0} tracked` }),
                el("span", { text: " · " }),
                el("span", { text: formatRelativeCheckTime(w.last_checked_at) }),
                hasNew ? el("span", { text: " · " }) : null,
                hasNew ? el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: `+${w.new_count} new` }) : null
              )
            ),
            el("div", { class: "v6-inline" },
              el("button", {
                type: "button",
                class: "v6-btn v6-btn--sm v6-btn--primary",
                text: "Open",
                onclick: () => openAiCuratorModal(ctx, w.prompt, { initialPlan: w.plan || null }),
              }),
              hasNew ? el("button", {
                type: "button",
                class: "v6-btn v6-btn--sm",
                text: "Mark seen",
                onclick: (e) => runAsyncAction(e.currentTarget, async () => {
                  await api(`/api/news/agent/watches/${encodeURIComponent(w.watch_key)}/ack`, { method: "POST" });
                  toast("Marked new alerts as seen.");
                  await loadWatches(ctx, true);
                }, { busyText: "Saving..." }),
              }) : null,
              el("button", {
                type: "button",
                class: "v6-btn v6-btn--sm",
                text: "Unfollow",
                onclick: (e) => runAsyncAction(e.currentTarget, async () => {
                  await api(`/api/news/agent/watches/${encodeURIComponent(w.watch_key)}`, { method: "DELETE" });
                  toast("Topic unfollowed.");
                  await loadWatches(ctx, true);
                }, { busyText: "Removing..." }),
              })
            )
          ),
          previewTitles.length ? el("div", { class: "tmh-news-watch-new" },
            el("span", { class: "tmh-news-watch-new__label", text: "New · select a title to check sources:" }),
            ...previewTitles.map(makeTitleButton),
            remainingCount > 0 ? el("button", {
              type: "button",
              class: "v6-btn v6-btn--sm",
              text: `Show ${remainingCount} more`,
              onclick: (event) => {
                const button = event.currentTarget;
                const extraButtons = newTitles.slice(4).map(makeTitleButton);
                button.replaceWith(...extraButtons);
                if (extraButtons[0]) extraButtons[0].focus();
              },
            }) : null
          ) : (hasNew ? el("p", { class: "tmh-news-pick__meta", text: "New title details are unavailable. Open the topic to search." }) : null)
        );
      })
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
    if ((n.category || "general") !== cat) return;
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
    const res = await runNewsTask("/api/news/refresh", {
      category: auto ? "all" : (n.category || "general"),
      automatic: auto,
    }, {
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
      if (auto) n.autoRefreshAttemptKey = "";
    } else {
      toast(err.message || "News refresh failed.", "error");
    }
    if (auto && !(err && err.conflict)) await loadNewsFeed(ctx, true);
  } finally {
    n.refreshing = false;
    n.refreshTaskId = "";
    setNewsRefreshStatus(ctx, "");
  }
}

const SHOWCASE_PAGE_SIZE = 20;

function openSourceStorageDashboard(ctx) {
  const confirmDialog = createConfirmDialog(ctx.openModal);
  if (!document.getElementById("tmh-source-storage-style")) {
    const style = document.createElement("link");
    style.id = "tmh-source-storage-style";
    style.rel = "stylesheet";
    style.href = "/static/ui/styles/source-storage.css";
    document.head.append(style);
  }
  const dashboard = createSourceStorageDashboard({
    loadSummary: () => ctx.api("/api/news/download-sources/stats"),
    confirmDelete: ({ message }) => confirmDialog({
      title: "Delete old source records?", message, confirmLabel: "Delete old records",
    }),
    deleteExpired: async ({ onUpdate }) => {
      try {
        return await runNewsTask("/api/news/download-sources/cleanup", { confirm: true }, { onUpdate });
      } catch (error) {
        const active = error && error.activeTask;
        if (!error || !error.conflict || !active || !active.task_id) throw error;
        if (active.task_type !== "news_source_cleanup") {
          error.code = "other_task_active";
          error.activeLabel = active.label || "Another task";
          throw error;
        }
        onUpdate(active);
        const result = await watchTask(active.task_id, { onUpdate });
        if (!result || result.ok === false || result.status === "failed" || result.status === "cancelled") {
          throw new Error("Active cleanup did not complete.");
        }
        return result;
      }
    },
    cancelCleanup: (taskId) => cancelTask(taskId),
  });
  ctx.openModal("Download source storage", dashboard.element, () => dashboard.dispose());
  dashboard.load();
}

function openNewsShowcase(ctx, { category = "general", eyebrow = "Curated", title = "", actions = [] } = {}) {
  const { el, api, jsonBody, toast, runAsyncAction } = ctx;
  const isAdult = category === "adult";
  const metaRow = el("div", { class: "tmh-news-hero__meta" });
  const titleNode = el("h2", { class: "tmh-news-showcase__title", text: title });
  const statusSpinner = el("span", { class: "v6-spinner", "aria-hidden": "true", hidden: true });
  const statusTextEl = el("span", { class: "tmh-news-showcase__status-text", text: "Loading..." });
  const statusNote = el("p", { class: "tmh-news-showcase__status", role: "status", "aria-live": "polite" }, statusSpinner, statusTextEl);
  const setStatus = (text, { busy = false } = {}) => {
    statusSpinner.hidden = !busy;
    statusNote.classList.toggle("is-busy", Boolean(busy));
    statusTextEl.textContent = text || "";
  };
  const batchBar = el("div", { class: "tmh-news-batchbar", hidden: true });
  const gridHost = el("div", { class: "tmh-news-showcase__grid" });
  const pagerHost = el("div", { class: "tmh-news-pager" });
  const sourceFilterBar = el("div", { class: "tmh-news-source-filter", hidden: true });
  const foldContent = el("div", { class: "tmh-news-showcase__fold-body" }, sourceFilterBar, batchBar, gridHost, pagerHost);
  const foldToggleBtn = el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm",
    "aria-expanded": "true",
    text: "Fold results",
    onclick: () => {
      const folded = foldContent.hidden;
      foldContent.hidden = !folded;
      foldToggleBtn.setAttribute("aria-expanded", String(folded));
      foldToggleBtn.textContent = folded
        ? "Fold results"
        : `Show results (${currentPicks.length})`;
    },
  });
  const foldHeader = el("div", { class: "tmh-news-showcase__fold-head", hidden: true },
    el("span", { class: "tmh-news-showcase__fold-label", text: "Curated results" }),
    foldToggleBtn
  );
  const sourcePanel = el("section", { class: "tmh-news-source-panel", hidden: true, "aria-label": "Inline source search & queue" });
  const scrollBody = el("div", { class: "tmh-news-showcase__body" }, foldHeader, foldContent, sourcePanel);
  const selectedTitles = new Set();
  const sourceResultsMap = new Map();
  const selectedCandidateKeys = new Set();
  let sourceSearching = false;
  let sourceSearchTimer = null;
  let sourceProgressText = "";
  let sourceProgressPct = 0;
  let currentPicks = [];
  let visiblePicks = [];
  let sourceFilter = "all";
  let currentPage = 1;
  let currentOnNavigate = null;
  let availabilityMap = {};

  let restoreShowcaseFocus = () => {};
  const close = () => {
    restoreShowcaseFocus();
    if (overlay.parentNode) overlay.remove();
  };

  const overlay = el("div", {
    class: `tmh-news-showcase-backdrop${isAdult ? " is-adult" : ""}`,
    role: "dialog",
    "aria-modal": "true",
    "aria-label": title || "Curated picks",
    tabindex: "-1",
    onclick: (e) => {
      if (e.target === overlay) close();
    },
  },
    el("div", { class: "tmh-news-showcase" },
      el("header", { class: "tmh-news-showcase__head" },
        el("div", { class: "tmh-news-showcase__titles" },
          el("span", { class: "tmh-news-badge", text: eyebrow }),
          titleNode,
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
  restoreShowcaseFocus = containNewsOverlayFocus(overlay, close);

  const formatSizeMb = (bytesVal) => {
    const n = Number(bytesVal || 0);
    if (!Number.isFinite(n) || n <= 0) return "";
    const gb = n / (1024 * 1024 * 1024);
    if (gb >= 1) return `${gb.toFixed(2)} GB`;
    const mb = n / (1024 * 1024);
    return `${mb.toFixed(0)} MB`;
  };

  const candKey = (pickTitle, cand, idx) => `${pickTitle}::${cand.kind || "torrent"}::${cand.hash || cand.info_hash || cand.magnet || cand.source_token || cand.nzb_item_id || cand.nzb_url || cand.title || idx}`;
  const sourceName = (cand) => cand.source_name || cand.source || cand.indexer_label || cand.indexer || cand.provider || "";
  const sourceGroupFor = (cand) => {
    const identity = [
      ...(Array.isArray(cand._sourceNames) ? cand._sourceNames : []),
      cand.source_name, cand.source, cand.indexer_label, cand.indexer, cand.provider, cand.nzb_indexer,
    ].filter(Boolean).join(" ").toLowerCase();
    if (/javword|jav[\s_-]*local|local[\s_-]*magnet/.test(identity)) return "magnet";
    if (/drunken[\s_-]*slug|dslug/.test(identity)) return "drunkenslug";
    if (/prowlarr|jackett|newznab|nzbgeek|nzbfinder/.test(identity)) return "prowlarr";
    if (!identity && cand.magnet && cand.kind !== "usenet") return "magnet";
    return "other";
  };

  // Evidence only: a similar release name is not proof that it is the same video.
  const sourceMatch = (pick, cand) => {
    const tokens = (value) => String(value || "").normalize("NFKD").toLowerCase().match(/[\p{L}\p{N}]+/gu) || [];
    const titleTokens = tokens(pick.release_code || pick.title).filter((t) => t.length > 1);
    const releaseTokens = new Set(tokens(cand.title));
    if (!titleTokens.length) return 0;
    const matched = titleTokens.filter((t) => releaseTokens.has(t)).length;
    const years = (String(cand.title || "").match(/\b(?:19|20)\d{2}\b/g) || []).map(Number);
    if (pick.year && years.length && !years.includes(Number(pick.year))) return -1;
    if (matched === titleTokens.length) return 2;
    return matched / titleTokens.length >= 0.7 ? 1 : -1;
  };

  const javCodeForPick = (pick) => {
    const match = `${(pick && pick.release_code) || ""} ${(pick && pick.title) || ""}`
      .match(/\b(?:FC2-PPV-\d{3,}|[A-Z]{2,8}-\d{2,6})\b/i);
    return match ? match[0].toUpperCase() : "";
  };

  const categoryForPick = (pick) => {
    if (isAdult) {
      if (pick && ["jav", "english_adult"].includes(pick.search_category)) return pick.search_category;
      return pick && pick.release_code ? "jav" : "english_adult";
    }
    return pick && pick.search_category === "tv_show" ? "tv_show" : "general_movie";
  };

  const submitCandidateToQueue = async (pick, cand) => {
    if (cand.historical_only) throw new Error("Search again to obtain a current source before queueing.");
    const isUsenet = cand.kind === "usenet" || Boolean(cand.nzb_url || cand.nzb_item_id);
    const catName = categoryForPick(pick);
    const exactPickMatch = sourceMatch(pick, cand) === 2;
    const sourceKey = cand.source_key || cand.sourceKey || (exactPickMatch ? (pick.source_key || pick.sourceKey) : undefined);
    const pickMetadata = pick.metadata && typeof pick.metadata === "object"
      ? pick.metadata
      : Object.fromEntries([
        ["description", pick.overview || pick.description],
        ["studio", pick.studio],
        ["year", pick.year],
        ["runtime", pick.runtime],
        ["genres", pick.genres],
        ["cast", pick.cast],
        ["tmdb_id", pick.tmdb_id],
        ["anilist_id", pick.anilist_id],
        ["_metadataSource", pick.metadata_source],
      ].filter(([, value]) => value != null && value !== ""));
    const metadata = (cand.metadata && typeof cand.metadata === "object")
      ? cand.metadata
      : (exactPickMatch && Object.keys(pickMetadata).length ? pickMetadata : undefined);
    const subtitles = Array.isArray(cand.subtitles)
      ? cand.subtitles
      : (exactPickMatch && Array.isArray(pick.subtitles) ? pick.subtitles : undefined);
    const posterUrl = exactPickMatch ? (pick.poster_url || "") : "";
    // Only attach the pick's cover when the selected release matches its title
    // or release code. The shared builder unwraps supported poster proxies.
    const { body: payload } = torboxRequest({
      kind: isUsenet ? "usenet" : "torrent",
      cacheMode: cand.cached && !cand.stale && cand.last_check_outcome !== "error" ? "cached" : "uncached",
      magnet: cand.magnet || "",
      nzbUrl: cand.nzb_url || "",
      nzbIndexer: cand.nzb_indexer || cand.indexer || "",
      nzbItemId: cand.nzb_item_id || "",
      title: cand.title || (pick && pick.title) || "",
      category: catName,
      sourceKey,
      metadata,
      subtitles,
      seriesTitle: cand.series_title || (exactPickMatch ? pick.series_title : undefined) || undefined,
      posterUrl,
    });
    if (cand.source_token) {
      return api("/api/news/agent/direct-source/submit", jsonBody({
        source_token: cand.source_token,
        category: catName,
        source_key: payload.source_key || undefined,
        metadata: payload.metadata || undefined,
        subtitles: payload.subtitles || undefined,
        series_title: payload.series_title || undefined,
        poster_url: payload.poster_url || "",
      }));
    }
    return api("/api/download/submit", jsonBody(payload));
  };

  const renderSourcePanel = () => {
    if (!sourceSearching && sourceResultsMap.size === 0) {
      sourcePanel.hidden = true;
      sourcePanel.replaceChildren();
      return;
    }
    sourcePanel.hidden = false;
    const entries = Array.from(sourceResultsMap.values());
    const readyCount = selectedCandidateKeys.size;
    const queueBtn = el("button", {
      type: "button",
      class: "v6-btn v6-btn--sm v6-btn--primary",
      disabled: readyCount === 0 || sourceSearching,
      text: readyCount ? `Send selected to Queue (${readyCount})` : "Select sources to queue",
      onclick: async (e) => {
        const btn = e.currentTarget;
        const chosenPairs = [];
        for (const entry of entries) {
          (entry.candidates || []).forEach((c, idx) => {
            const k = candKey(entry.pick.title, c, idx);
            if (selectedCandidateKeys.has(k) && !c._queued) {
              chosenPairs.push({ entry, cand: c, key: k });
            }
          });
        }
        if (!chosenPairs.length) return;
        await runAsyncAction(btn, async () => {
          let okCount = 0;
          let failCount = 0;
          for (let i = 0; i < chosenPairs.length; i += 1) {
            const { entry, cand, key } = chosenPairs[i];
            btn.textContent = `Queueing ${i + 1}/${chosenPairs.length}...`;
            try {
              const res = await submitCandidateToQueue(entry.pick, cand);
              if (res && res.ok !== false) {
                cand._queued = true;
                cand._queueError = "";
                selectedCandidateKeys.delete(key);
                okCount += 1;
              } else {
                cand._queueError = (res && res.error) || "Queue failed";
                failCount += 1;
              }
            } catch (err) {
              cand._queueError = (err && err.message) || "Queue failed";
              failCount += 1;
            }
          }
          renderSourcePanel();
          if (okCount && !failCount) toast(`Queued ${okCount} release(s) to TorBox.`);
          else if (okCount) toast(`Queued ${okCount} release(s); ${failCount} failed.`, "warning");
          else toast(`Failed to queue selected release(s).`, "error");
        }, { busyText: "Queueing..." });
      },
    });

    const head = el("div", { class: "tmh-news-source-panel__head" },
      el("div", {},
        el("h3", { class: "tmh-news-source-panel__title", text: "Inline Source Search & Queue" }),
        el("p", {
          class: "tmh-news-source-panel__sub",
          text: sourceSearching
            ? sourceProgressText
            : `Checked ${entries.length} title(s) — review each release before sending it to TorBox Queue.`,
        })
      ),
      el("div", { class: "v6-inline" },
        queueBtn,
        el("button", {
          type: "button",
          class: "v6-btn v6-btn--sm",
          disabled: sourceSearching,
          text: "Clear sources",
          onclick: () => {
            sourceResultsMap.clear();
            selectedCandidateKeys.clear();
            renderSourcePanel();
          },
        })
      )
    );

    const progressNode = sourceSearching
      ? el("div", { class: "tmh-news-source-progress", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(sourceProgressPct) },
        el("div", { class: "tmh-news-source-progress__bar", style: `width:${sourceProgressPct}%` })
      )
      : null;

    const groups = entries.map((entry) => {
      const cands = entry.candidates || [];
      const notices = entry.notices || [];
      return el("div", { class: "tmh-news-source-group" },
        el("div", { class: "tmh-news-source-group__head" },
          el("div", { class: "v6-inline" },
            entry.pick.release_code ? el("span", { class: "tmh-news-badge", text: entry.pick.release_code }) : null,
            el("strong", { text: entry.pick.year ? `${entry.pick.title} (${entry.pick.year})` : entry.pick.title }),
            entry.status === "searching"
              ? el("span", { class: "tmh-news-badge", text: "Searching..." })
              : (entry.error
                ? el("span", { class: "tmh-news-badge tmh-news-badge--warn", text: entry.error })
                : el("span", {
                  class: `tmh-news-badge ${cands.some((c) => c.cached) ? "tmh-news-badge--ok" : ""}`,
                  text: cands.length
                    ? `${cands.length} source(s) · ${cands.filter((c) => c.cached).length} cached`
                    : entry.incomplete ? "Search incomplete" : "No sources found",
                }))
          ),
          el("button", {
            type: "button", class: "v6-btn v6-btn--sm", text: "Search again", disabled: sourceSearching,
            onclick: () => findSourcesInline([entry.pick], { forceSearch: true }),
          }),
          el("button", {
            type: "button", class: "v6-btn v6-btn--sm", text: "Refresh availability",
            disabled: sourceSearching || !cands.some((c) => c.source_id),
            onclick: async (e) => {
              const ids = cands.map((c) => c.source_id).filter(Boolean).slice(0, 25);
              if (!ids.length) return;
              await runAsyncAction(e.currentTarget, async () => {
                try {
                  const result = await runNewsTask("/api/news/download-sources/refresh", {
                    category: categoryForPick(entry.pick), source_ids: ids,
                  }, { onUpdate: (task) => {
                    setStatus(task.message || "Refreshing saved sources...", { busy: true });
                  }});
                  for (const row of result.results || []) {
                    const cand = cands.find((c) => c.source_id === row.source_id);
                    if (!cand || !row.found) continue;
                    cand.cached = row.availability_state === "cached" ? true : row.availability_state === "uncached" ? false : null;
                    cand.stale = row.stale;
                    cand.last_check_outcome = row.last_check_outcome;
                    cand.availability_checked_at = row.availability_checked_at;
                  }
                  entry.notices = [cands.filter((c) => c.source_id).length > ids.length
                    ? "First 25 saved sources checked. Failed or unsupported checks retain their previous status."
                    : "Availability refreshed. Failed or unsupported checks retain their previous status."];
                } catch (err) {
                  const active = err && err.activeTask;
                  if (err && err.conflict && active && active.task_id && active.task_type === "news_source_refresh") {
                    entry.notices = [`${active.label || "Source refresh"} is already running. Tracking it in Task Monitor.`];
                    renderSourcePanel();
                    try {
                      await watchTask(active.task_id, { onUpdate: (task) => setStatus(task.message || "Tracking active source refresh...", { busy: true }) });
                      entry.notices = ["The active refresh finished. Refresh these sources again to update their status."];
                    } catch (_) {
                      entry.notices = ["The active refresh could not be tracked; previous results are retained."];
                    }
                  } else if (err && err.conflict && active) {
                    entry.notices = [`${active.label || "Another task"} is running. Check Task Monitor and try again.`];
                  } else {
                    entry.notices = ["Availability could not be refreshed; previous results are retained."];
                  }
                }
                setStatus("Review each source before sending it to the queue.", { busy: false });
                renderSourcePanel();
              }, { busyText: "Refreshing..." });
            },
          }),
          el("button", {
            type: "button",
            class: "v6-btn v6-btn--sm",
            text: isAdult ? "Open in Manual Finder" : "Open in Discovery",
            title: "Opens in a new tab",
            onclick: () => {
              const q = String(entry.pick.release_code || entry.pick.title || "").trim();
              const params = new URLSearchParams({
                finder_q: q,
                finder_mode: isAdult ? "manual" : "mainstream",
              });
              window.open(`/discover?${params.toString()}`, "_blank", "noopener,noreferrer");
            },
          })
        ),
        notices.length
          ? el("div", { class: "tmh-news-source-group__notice" }, ...notices.map((notice) => el("p", { text: notice })))
          : null,
        cands.length
          ? (() => {
            const sourceGroups = new Map([
              ["magnet", { label: "Magnet · JAV Local", rows: [] }],
              ["prowlarr", { label: "Prowlarr", rows: [] }],
              ["drunkenslug", { label: "DrunkenSlug", rows: [] }],
              ["other", { label: "Other indexers", rows: [] }],
            ]);
            cands.forEach((cand, idx) => sourceGroups.get(sourceGroupFor(cand)).rows.push({ cand, idx }));
            let firstGroup = true;
            return el("div", { class: "tmh-news-source-groups" },
              ...Array.from(sourceGroups.entries()).filter(([, group]) => group.rows.length).map(([groupKey, group]) => {
                const isOpen = firstGroup;
                firstGroup = false;
                const rows = group.rows.map(({ cand, idx }) => {
              const key = candKey(entry.pick.title, cand, idx);
              const checked = selectedCandidateKeys.has(key);
              const sizeStr = formatSizeMb(cand.size_bytes || cand.size);
              const cacheLabel = cand.kind === "usenet" ? "NZB" : cand.cached === true ? "Cached" : cand.cached === false ? "Uncached" : "Cache unknown";
              const match = sourceMatch(entry.pick, cand);
              const quality = cand.quality || cand.resolution || (Array.isArray(cand.tags) && cand.tags.length ? cand.tags.join(" · ") : "");
              const subtitleLabel = cand.has_sub || cand.subtitles || cand.subtitled ? "Subtitled" : "Subtitle not listed";
              const metaParts = [
                (cand.kind || "torrent").toUpperCase(),
                (cand._sourceNames || [sourceName(cand)]).filter(Boolean).join(" / "),
                quality,
                subtitleLabel,
                sizeStr,
                cand.seeders ? `${cand.seeders} seeders` : "",
                cand.source_id ? `Saved · ${cand.stale ? "status stale" : "status current"}` : "",
                cand.last_check_outcome === "error" ? "Last check failed" : cand.last_check_outcome === "unsupported" ? "Refresh unsupported" : "",
                cand.historical_only ? "Historical only — search again" : "",
                cand.availability_checked_at ? `Checked ${cand.availability_checked_at}` : "",
                match === 2 ? "Title terms match — verify release" : match === 1 ? "Partial title match — verify release" : "Check title and year",
                entry.pick.poster_url && match !== 2 ? "Cover not transferred: release match unverified" : "",
              ].filter(Boolean);
              return el("div", { class: `tmh-news-source-row${cand._queued ? " is-queued" : ""}` },
                el("label", { class: "tmh-news-source-row__check" },
                  el("input", {
                    type: "checkbox",
                    "aria-label": `Select source ${cand.title || entry.pick.title}`,
                    checked,
                    disabled: Boolean(cand._queued || cand.historical_only),
                    onchange: (e) => {
                      if (e.target.checked) selectedCandidateKeys.add(key);
                      else selectedCandidateKeys.delete(key);
                      renderSourcePanel();
                    },
                  })
                ),
                el("div", { class: "tmh-news-source-row__main" },
                  el("div", { class: "tmh-news-source-row__title", text: cand.title || entry.pick.title, title: cand.title || entry.pick.title }),
                  el("div", { class: "tmh-news-source-row__meta" },
                    el("span", {
                      class: `tmh-news-badge ${cand.cached === true ? "tmh-news-badge--ok" : ""}`,
                      text: cacheLabel,
                    }),
                    el("span", { text: metaParts.slice(1).join(" · ") }),
                    cand._queueError ? el("span", { class: "tmh-news-badge tmh-news-badge--warn", text: cand._queueError }) : null
                  )
                ),
                el("button", {
                  type: "button",
                  class: `v6-btn v6-btn--sm ${cand._queued ? "" : "v6-btn--primary"}`,
                  disabled: Boolean(cand._queued || cand.historical_only),
                  text: cand._queued ? "Queued ✓" : cand.historical_only ? "Search again" : "Send to Queue",
                  onclick: async (e) => {
                    const b = e.currentTarget;
                    await runAsyncAction(b, async () => {
                      const res = await submitCandidateToQueue(entry.pick, cand);
                      if (res && res.ok !== false) {
                        cand._queued = true;
                        cand._queueError = "";
                        selectedCandidateKeys.delete(key);
                        toast(`Queued '${cand.title || entry.pick.title}' to TorBox.`);
                      } else {
                        cand._queueError = (res && res.error) || "Queue failed";
                        toast(cand._queueError, "error");
                      }
                      renderSourcePanel();
                    }, { busyText: "Queueing..." });
                  },
                })
              );
                });
                return el("details", {
                  class: `tmh-news-source-origin tmh-news-source-origin--${groupKey}`,
                  open: isOpen,
                },
                  el("summary", { class: "tmh-news-source-origin__summary" },
                    el("strong", { text: group.label }),
                    el("span", { class: "tmh-news-source-origin__count", text: `${group.rows.length} ${group.rows.length === 1 ? "release" : "releases"}` })
                  ),
                  el("div", { class: "tmh-news-source-list" }, ...rows)
                );
              })
            );
          })()
          : null
      );
    });

    sourcePanel.replaceChildren(...[head, progressNode, ...groups].filter(Boolean));
  };

  const findSourcesInline = async (picksList, { scroll = true, forceSearch = false } = {}) => {
    const targets = (picksList || []).filter((p) => p && p.title).slice(0, 10);
    if (!targets.length || sourceSearching) return;
    sourceSearching = true;
    sourceProgressPct = 5;
    sourceProgressText = `Searching sources for ${targets.length} title(s)...`;
    targets.forEach((p) => {
      for (const key of selectedCandidateKeys) {
        if (key.startsWith(`${p.title}::`)) selectedCandidateKeys.delete(key);
      }
      sourceResultsMap.set(p.title.toLowerCase(), {
        pick: p,
        status: "searching",
        candidates: [],
        notices: [],
        error: "",
      });
    });
    renderSourcePanel();
    if (scroll) sourcePanel.scrollIntoView({ behavior: "smooth", block: "nearest" });

    for (let i = 0; i < targets.length; i += 1) {
      if (!overlay.isConnected) break;
      const p = targets[i];
      const mapKey = p.title.toLowerCase();
      sourceProgressText = `Searching ${i + 1}/${targets.length}: ${p.release_code || p.title}`;
      sourceProgressPct = Math.round(((i + 0.5) / targets.length) * 100);
      renderSourcePanel();

      const discCategory = categoryForPick(p);
      const searchQuery = discCategory === "jav"
        ? javCodeForPick(p)
        : Array.from(String(p.title || "").trim()).slice(0, 150).join("");
      const directSources = Array.isArray(p.direct_sources) ? p.direct_sources : [];
      const association = p.association_scope && p.association_key
        ? { association_scope: p.association_scope, association_key: p.association_key } : {};
      if (!forceSearch && association.association_key) {
        try {
          const saved = await api("/api/news/download-sources/lookup", jsonBody({ category: discCategory, ...association }));
          const rows = (saved.sources || []).map((row) => ({
            ...row, title: row.display_title, kind: row.source_kind === "nzb" ? "usenet" : "torrent",
            source: row.provider_indexer || row.provider_key,
            hash: row.identity_kind === "infohash" ? row.release_identity : "",
            magnet: row.identity_kind === "infohash" ? `magnet:?xt=urn:btih:${row.release_identity}` : "",
            nzb_indexer: row.identity_kind === "drunkenslug_guid" ? "drunkenslug" : "",
            nzb_item_id: row.identity_kind === "drunkenslug_guid" ? row.release_identity : "",
            cached: row.availability_state === "cached" ? true : row.availability_state === "uncached" ? false : null,
          }));
          if (rows.length) {
            for (const direct of directSources) {
              const match = rows.find((row) => (direct.hash && row.hash === direct.hash)
                || (direct.nzb_item_id && row.nzb_item_id === direct.nzb_item_id
                  && row.nzb_indexer === direct.nzb_indexer));
              if (!match) rows.push({ ...direct });
            }
            sourceResultsMap.set(mapKey, { pick: p, status: "done", candidates: rows, notices: ["Saved sources shown; check their status before queueing."], error: "" });
            renderSourcePanel();
            continue;
          }
        } catch (_) { /* Continue with the existing source search. */ }
      }
      if (directSources.length && !forceSearch) {
        sourceResultsMap.set(mapKey, {
          pick: p,
          status: "done",
          candidates: directSources.map((source) => ({ ...source })),
          notices: ["Source retained from the original search result. Review the release before queueing.",
            ...(!p.search_category ? ["The source category is unverified; run a categorized source search to save it."] : [])],
          error: "",
        });
        renderSourcePanel();
        continue;
      }
      if (!searchQuery) {
        sourceResultsMap.set(mapKey, {
          pick: p, status: "error", candidates: [], notices: [],
          error: "No JAV release code found. Open Manual Finder to search by title.",
        });
        renderSourcePanel();
        continue;
      }
      const candidates = [];
      const seen = new Map();
      const notices = [];
      let successfulStages = 0;
      let incomplete = false;
      let configuredStageAvailable = true;
      for (const stage of (isAdult ? ["local", "configured"] : ["fast", "configured"])) {
        if (!overlay.isConnected) break;
        if (stage === "configured" && !configuredStageAvailable) break;
        try {
          const res = isAdult
            ? await api("/api/adult/availability/search", { ...jsonBody({ q: searchQuery, content: discCategory, stage, ...association }), timeout: 120000, retry: false })
            : await api("/api/discover/search-cache", {
              ...jsonBody({ query: searchQuery, category: discCategory, year: p.year || null, stage, ...association }),
              timeout: 60000, retry: false,
            });
          if (res.ok === false) throw new Error(res.error || "Search failed");
          successfulStages += 1;
          if (isAdult && stage === "local") configuredStageAvailable = Boolean(res.stage2 && res.stage2.configured);
          const buckets = res.torrents || {};
          const rows = isAdult
            ? [...(buckets.cached || []), ...(buckets.uncached || []), ...(buckets.unknown || []), ...(res.nzb || [])]
            : (Array.isArray(res.results) ? res.results : []);
          for (const cand of rows) {
            const key = candKey(p.title, cand, candidates.length);
            const existing = seen.get(key);
            if (existing) {
              if (cand.cached === true) existing.cached = true;
              else if (existing.cached == null && cand.cached === false) existing.cached = false;
              const name = sourceName(cand);
              if (name && !existing._sourceNames.includes(name)) existing._sourceNames.push(name);
              continue;
            }
            cand._sourceNames = [sourceName(cand)].filter(Boolean);
            seen.set(key, cand);
            candidates.push(cand);
          }
          for (const notice of (Array.isArray(res.provider_notices) ? res.provider_notices : [])) {
            if (!notices.includes(notice)) notices.push(notice);
          }
          if (!isAdult && Number(res.total_checked) > rows.length) {
            notices.push(`${stage === "fast" ? "Public" : "Configured"} indexers returned more results than this search can display.`);
          }
          if (res.cache_check_ok === false && !notices.includes("TorBox cache status could not be verified.")) {
            notices.push("TorBox cache status could not be verified.");
          }
          if (isAdult && res.search && ((res.search.errors || []).length ||
            [...(res.search.torrent || []), ...(res.search.nzb || [])].some((state) => state.status === "error"))) {
            incomplete = true;
            notices.push("Some indexers could not be reached; results may be incomplete.");
          }
          if (isAdult && res.cache && res.cache.ok === false) notices.push("TorBox cache status could not be verified.");
        } catch (err) {
          incomplete = true;
          notices.push(`${stage === "fast" || stage === "local" ? "Public indexers" : "Prowlarr/configured indexers"} unavailable: ${(err && err.message) || "Search failed"}`);
        }
        candidates.sort((a, b) => sourceMatch(p, b) - sourceMatch(p, a)
          || (b.cached === true ? 1 : 0) - (a.cached === true ? 1 : 0));
        if (candidates.some((cand) => cand.kind !== "usenet" && cand.cached == null) && !notices.includes("Cache status is unknown for some releases; they will be submitted as uncached.")) {
          notices.push("Cache status is unknown for some releases; they will be submitted as uncached.");
        }
        sourceResultsMap.set(mapKey, {
          pick: p,
          status: stage !== "configured" && configuredStageAvailable ? "searching" : "done",
          candidates: [...candidates],
          notices: [...notices],
          incomplete,
          error: (stage === "configured" || !configuredStageAvailable) && !successfulStages ? "Source searches failed" : "",
        });
        renderSourcePanel();
      }
    }
    sourceSearching = false;
    sourceProgressPct = 100;
    renderSourcePanel();
    scheduleSelectedSourceSearch();
  };

  const scheduleSelectedSourceSearch = () => {
    if (sourceSearchTimer) clearTimeout(sourceSearchTimer);
    sourceSearchTimer = setTimeout(async () => {
      sourceSearchTimer = null;
      if (sourceSearching || !overlay.isConnected) return;
      const pending = currentPicks.filter((pick) => pick.title && selectedTitles.has(pick.title)
        && !sourceResultsMap.has(pick.title.toLowerCase()));
      if (pending.length) await findSourcesInline(pending, { scroll: false });
    }, 350);
  };

  const syncBatchBar = (slice) => {
    if (!selectedTitles.size) {
      batchBar.hidden = true;
      batchBar.replaceChildren();
      return;
    }
    batchBar.hidden = false;
    const chosen = Array.from(selectedTitles);
    const chosenPicks = currentPicks.filter((p) => p.title && selectedTitles.has(p.title));
    batchBar.replaceChildren(
      el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: `${chosen.length} selected` }),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Select page",
        onclick: () => {
          slice.forEach((p) => { if (p.title) selectedTitles.add(p.title); });
          renderPage(currentPicks, currentPage, { onNavigate: currentOnNavigate });
          scheduleSelectedSourceSearch();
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
        text: `Find sources inline (${Math.min(chosenPicks.length, 10)})`,
        onclick: () => {
          findSourcesInline(chosenPicks);
        },
      })
    );
  };

  const checkPageAvailability = async (btn) => {
    const titles = visiblePicks.slice((currentPage - 1) * SHOWCASE_PAGE_SIZE, currentPage * SHOWCASE_PAGE_SIZE)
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
    const typesFor = (pick) => {
      if (Array.isArray(pick.source_types) && pick.source_types.length) return pick.source_types;
      const source = String(pick.source_name || "").toLowerCase();
      const types = [];
      if (source.includes("prowlarr")) types.push("prowlarr");
      if (source.includes("theporndb")) types.push("theporndb");
      if (source.replace(/[^a-z0-9]/g, "").includes("drunkenslug")) types.push("drunkenslug");
      return types.length ? types : ["other"];
    };
    const types = new Set(picks.flatMap(typesFor));
    if (sourceFilter !== "all" && !types.has(sourceFilter)) sourceFilter = "all";
    sourceFilterBar.hidden = picks.length === 0;
    sourceFilterBar.replaceChildren();
    if (picks.length) {
      const select = el("select", {
        class: "v6-input tmh-news-source-filter__select",
        "aria-label": "Filter search results by source",
        onchange: (event) => {
          sourceFilter = event.target.value;
          renderPage(currentPicks, 1, { onNavigate: currentOnNavigate });
        },
      });
      [["all", "All sources"], ["prowlarr", "Prowlarr"], ["drunkenslug", "DrunkenSlug"], ["theporndb", "ThePornDB"], ["other", "Other sources"]]
        .filter(([key]) => key === "all" || types.has(key))
        .forEach(([key, label]) => select.append(el("option", { value: key, text: label, selected: key === sourceFilter })));
      sourceFilterBar.append(el("label", { class: "tmh-news-source-filter__label" }, el("span", { text: "Filter results by source" }), select));
    }
    visiblePicks = sourceFilter === "all" ? picks : picks.filter((pick) => typesFor(pick).includes(sourceFilter));
    if (picks.length) sourceFilterBar.append(el("span", { class: "tmh-news-source-filter__count", text: `${visiblePicks.length} of ${picks.length} results` }));
    const total = visiblePicks.length;
    foldHeader.hidden = picks.length === 0;
    if (foldContent.hidden) {
      foldToggleBtn.textContent = `Show results (${total})`;
    }
    const totalPages = Math.max(1, Math.ceil(total / SHOWCASE_PAGE_SIZE));
    const safePage = Math.min(Math.max(1, page), totalPages);
    currentPage = safePage;
    const start = (safePage - 1) * SHOWCASE_PAGE_SIZE;
    const slice = visiblePicks.slice(start, start + SHOWCASE_PAGE_SIZE);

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
                "aria-label": `Select ${pick.title || "title"} for source search`,
                checked: isChecked,
                onchange: (e) => {
                  if (!pick.title) return;
                  if (e.target.checked) selectedTitles.add(pick.title);
                  else selectedTitles.delete(pick.title);
                  syncBatchBar(slice);
                  e.target.closest(".tmh-news-pick")?.classList.toggle("is-selected", e.target.checked);
                  if (e.target.checked) scheduleSelectedSourceSearch();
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
              pick.taste_score ? el("span", { class: "tmh-news-badge tmh-news-badge--match", text: `${pick.taste_score}% Taste fit` }) : null
            )
          ),
          el("div", { class: "tmh-news-pick__body" },
            el("div", {},
              pick.release_code ? el("span", { class: "tmh-news-badge", style: "margin-bottom:4px", text: pick.release_code }) : null,
              el("h4", { class: "tmh-news-pick__title", text: pick.year ? `${pick.title} (${pick.year})` : pick.title }),
              el("div", { class: "tmh-news-pick__meta", text: dedupeMeta(pick.score_label, pick.source_name) }),
              (pick.relevance_label || pick.year_constraint_status === "unknown" || pick.market_constraint_status === "unknown")
                ? el("div", { class: "v6-inline" },
                  pick.relevance_label ? el("span", { class: "tmh-news-badge", text: pick.relevance_label }) : null,
                  pick.year_constraint_status === "unknown" ? el("span", { class: "tmh-news-badge tmh-news-badge--warn", text: "Release year unknown" }) : null,
                  pick.market_constraint_status === "unknown" ? el("span", { class: "tmh-news-badge tmh-news-badge--warn", text: "Region unverified" }) : null
                ) : null,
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
              (p) => openAiCuratorModal(ctx, `List popular and most watched titles for ${p.title}`),
              (p) => findSourcesInline([p])
            ),
            buildTasteFeedbackControls(ctx, pick, category)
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
      const pageNums = [];
      if (totalPages <= 7) {
        for (let p = 1; p <= totalPages; p += 1) pageNums.push(p);
      } else {
        pageNums.push(1);
        const winStart = Math.max(2, safePage - 1);
        const winEnd = Math.min(totalPages - 1, safePage + 1);
        if (winStart > 2) pageNums.push("...");
        for (let p = winStart; p <= winEnd; p += 1) pageNums.push(p);
        if (winEnd < totalPages - 1) pageNums.push("...");
        pageNums.push(totalPages);
      }
      pageNums.forEach((p) => {
        if (p === "...") {
          pagesWrap.append(el("span", { class: "tmh-news-pager__ellipsis", text: "…" }));
          return;
        }
        pagesWrap.append(el("button", {
          type: "button",
          class: `tmh-news-pager__btn${p === safePage ? " is-active" : ""}`,
          text: String(p),
          "aria-current": p === safePage ? "page" : null,
          onclick: () => goPage(p),
        }));
      });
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

  const setTitle = (text) => {
    titleNode.textContent = text;
    overlay.setAttribute("aria-label", text);
  };
  return { close, metaRow, statusNote, setStatus, setTitle, scrollBody, foldHeader, gridHost, pagerHost, renderPage, findSourcesInline };
}

function openReleaseRadarSources(ctx, item, category, plan = {}, categoryOverride = "") {
  const entry = item && typeof item === "object" ? item : { title: item };
  const title = String(entry.title || entry.code || "").trim();
  if (!title) return;
  const rawCode = String(entry.code || entry.release_code || "").trim();
  const releaseCode = /^(?:[a-z]{2,8}-\d{2,6}|fc2-ppv-\d{3,})$/i.test(rawCode) ? rawCode.toUpperCase() : "";
  const contentHint = String(plan.content_hint || "").toLowerCase();
  const mediaType = String(entry.media_type || "").toLowerCase();
  const searchCategory = category === "adult"
    ? (categoryOverride || (["jav", "english_adult"].includes(entry.search_category) ? entry.search_category : (releaseCode ? "jav" : (["jav", "english_adult"].includes(contentHint) ? contentHint : "english_adult"))))
    : (["tv", "tv_show"].includes(mediaType) ? "tv_show" : "general_movie");
  const pick = {
    title,
    release_code: category === "adult" && searchCategory === "english_adult" ? "" : releaseCode,
    year: entry.year || null,
    in_library: Boolean(entry.in_library),
    search_category: searchCategory,
    poster_url: entry.cover_url || entry.poster_url || "",
    association_scope: entry.association_scope || "",
    association_key: entry.association_key || "",
  };
  if (Array.isArray(entry.direct_sources)) pick.direct_sources = entry.direct_sources;
  const isTv = searchCategory === "tv_show";
  const isJav = searchCategory === "jav";
  const actions = [ctx.el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm",
    text: category === "general" ? (isTv ? "Search as movie" : "Search as TV show") : (isJav ? "Search as Western" : "Search as JAV"),
    onclick: () => {
      showcase.close();
      if (category === "general") {
        openReleaseRadarSources(ctx, { ...entry, media_type: isTv ? "movie" : "tv" }, category, plan);
      } else {
        openReleaseRadarSources(ctx, entry, category, plan, isJav ? "english_adult" : "jav");
      }
    },
  })];
  const showcase = openNewsShowcase(ctx, { category, eyebrow: "Release Radar", title, actions });
  const sourceKind = category === "general" ? (isTv ? "TV show" : "movie") : (isJav ? "JAV" : "Western");
  showcase.setStatus(`Searching ${sourceKind} sources...`, { busy: true });
  showcase.findSourcesInline([pick], { scroll: false }).then(() => {
    showcase.setStatus(`Search type: ${sourceKind}. Review each source before sending it to the queue.`, { busy: false });
  }).catch(() => {
    showcase.setStatus("Could not complete the source search. Please try again.", { busy: false });
  });
}

function openAiCuratorModal(ctx, initialPrompt, { usePlaywright = true, excludeInLibrary = false, initialPlan = null, useTaste: initialUseTaste = null } = {}) {
  const { state, el, api, jsonBody, toast, runAsyncAction } = ctx;
  const category = (state.news && state.news.category) || "general";
  let useTaste = initialUseTaste == null ? Boolean(state.news && state.news.useTaste) : Boolean(initialUseTaste);
  let showcase = null;
  let activePrompt = initialPrompt;
  let proposedPlan = initialPlan || null;
  let excludeLibraryFilter = excludeInLibrary;
  let lastPickTitles = [];
  let activeTaskId = "";
  const chatHistory = [{ role: "user", content: initialPrompt }];

  const followBtn = el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm",
    text: "Follow topic",
    onclick: (e) => runAsyncAction(e.currentTarget, async () => {
      await api("/api/news/agent/watches", jsonBody({
        category,
        label: activePrompt,
        prompt: activePrompt,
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

  const cancelSearchBtn = el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm v6-btn--danger",
    text: "Cancel search",
    hidden: true,
    onclick: async () => {
      if (!activeTaskId) return;
      cancelSearchBtn.disabled = true;
      showcase.setStatus("Cancelling search...", { busy: true });
      try {
        await api(`/api/tasks/${encodeURIComponent(activeTaskId)}/cancel`, { method: "POST" });
      } catch {
        // Task may have already finished; polling will settle state.
      }
    },
  });
  const tasteToggle = el("input", {
    type: "checkbox",
    checked: useTaste,
    "aria-label": "Use my category taste profile",
    onchange: (e) => {
      useTaste = Boolean(e.target.checked);
      if (state.news) state.news.useTaste = useTaste;
      const pagePreference = document.querySelector(".tmh-news-curator__taste-toggle input");
      if (pagePreference) pagePreference.checked = useTaste;
    },
  });
  const chatBox = el("section", { class: "tmh-news-chat" },
    collapsedBar,
    el("label", { class: "tmh-news-chat__taste" },
      tasteToggle,
      el("span", {},
        el("strong", { text: "Use my category taste profile" }),
        el("small", { text: "Includes this category’s taste summary in the AI plan and uses it to rank results." })
      )
    ),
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
      executeBtn,
      cancelSearchBtn
    )
  );
  showcase.scrollBody.insertBefore(chatBox, showcase.foldHeader || showcase.scrollBody.firstChild);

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
    if (excludeLibraryFilter) tags.push("Excluding titles in Library");
    if (tags.length) {
      planPreview.append(
        el("span", { class: "tmh-news-badge", text: "Proposed plan" }),
        ...tags.map((t) => el("span", { class: "tmh-news-chat__tag", text: t }))
      );
    }
  };

  const sendChatTurn = async (userReply) => {
    if (userReply && /^(?:please\s+)?exclude\b.*\blibrary\b/i.test(String(userReply).trim())) {
      excludeLibraryFilter = true;
      chatHistory.push({ role: "user", content: userReply });
      chatHistory.push({ role: "assistant", content: "Library titles will be excluded from this search." });
      renderThread();
      renderPlanSummary(proposedPlan);
      return;
    }
    if (userReply && /^\s*(?:instead\s+(?:search|find|show|look)\b|ganti\s+(?:topik|tema)\b)/i.test(String(userReply))) {
      activePrompt = String(userReply).trim();
      showcase.setTitle(activePrompt);
    }
    if (userReply) chatHistory.push({ role: "user", content: userReply });
    renderThread();
    showcase.setStatus("Step 1/2: AI Agent is analyzing your request and preparing a narrow-down plan...", { busy: true });
    executeBtn.disabled = true;
    activeTaskId = "";
    cancelSearchBtn.hidden = true;
    cancelSearchBtn.disabled = false;
    try {
      const res = await runNewsTask("/api/news/agent/chat", {
        category,
        prompt: activePrompt,
        messages: chatHistory,
        use_taste: useTaste,
      }, {
        onUpdate: (task) => {
          if (task.task_id) {
            activeTaskId = task.task_id;
            cancelSearchBtn.hidden = false;
          }
          if (task.message) showcase.setStatus(task.message, { busy: true });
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
          onclick: () => {
            if (String(chip).trim().toLowerCase() === "exclude titles in library") {
              excludeLibraryFilter = true;
              chatHistory.push({ role: "user", content: chip });
              chatHistory.push({ role: "assistant", content: "Library titles will be excluded from this search." });
              renderThread();
              renderPlanSummary(proposedPlan);
              return;
            }
            sendChatTurn(chip);
          },
        }))
      );
      executeBtn.disabled = false;
      showcase.setStatus("Review the plan above, narrow down via chat, or click Approve & Execute Search.", { busy: false });
    } catch (err) {
      showcase.setStatus(err.message || "Could not prepare AI plan.", { busy: false });
      executeBtn.disabled = false;
    } finally {
      activeTaskId = "";
      cancelSearchBtn.hidden = true;
      cancelSearchBtn.disabled = false;
    }
  };

  const executePlan = async (refresh = false) => {
    showcase.setStatus(
      refresh
        ? "Step 1/5: Running fresh live scrape & context ranking..."
        : "Step 1/5: Executing approved plan based on your prompt context...",
      { busy: true }
    );
    executeBtn.disabled = true;
    activeTaskId = "";
    cancelSearchBtn.hidden = true;
    cancelSearchBtn.disabled = false;
    try {
      const res = await runNewsTask("/api/news/agent/ask", {
        category,
        prompt: activePrompt,
        use_playwright: usePlaywright,
        exclude_in_library: excludeLibraryFilter,
        refresh,
        approved_plan: proposedPlan,
        use_taste: useTaste,
      }, {
        onUpdate: (task) => {
          if (task.task_id) {
            activeTaskId = task.task_id;
            cancelSearchBtn.hidden = false;
          }
          if (task.message) showcase.setStatus(task.message, { busy: true });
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
      let picks = Array.isArray(res.picks) ? res.picks : [];
      if (res.result_token) {
        picks = [];
        let offset = 0;
        do {
          const page = await api(`/api/news/agent/results/${encodeURIComponent(res.result_token)}?offset=${offset}`);
          if (!Array.isArray(page.items) || (page.next_offset !== null && (!Number.isInteger(page.next_offset) || page.next_offset <= offset))) {
            throw new Error("Could not load all search results. Please try again.");
          }
          picks.push(...page.items);
          offset = page.next_offset;
        } while (offset !== null);
        if (picks.length !== res.result_count) throw new Error("Search results were incomplete. Please try again.");
      }
      lastPickTitles = picks.map((p) => p.title).filter(Boolean);
      const newCount = picks.filter((p) => !p.in_library).length;
      if (picks.length) {
        showcase.metaRow.append(el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: `${picks.length} results` }));
        if (newCount > 0) {
          showcase.metaRow.append(el("span", { class: "tmh-news-badge", text: `${newCount} not in Library` }));
        }
      }
      const parts = [res.agent_note, ...(res.scrape_notes || [])].filter(Boolean);
      showcase.setStatus(
        parts.join(" · ") || (picks.length
          ? `Found ${picks.length} titles (${newCount} not yet in your Library). Pick any title or click Refine chat.`
          : "No matching picks found yet. Try clicking Refine chat with broader keywords."),
        { busy: false }
      );
      executeBtn.disabled = false;
      if (!picks.length) {
        showcase.gridHost.replaceChildren();
        showcase.pagerHost.replaceChildren();
        return;
      }
      showcase.renderPage(picks, 1);
    } catch (err) {
      showcase.setStatus(err.message || "AI Curator failed.", { busy: false });
      executeBtn.disabled = false;
    } finally {
      activeTaskId = "";
      cancelSearchBtn.hidden = true;
      cancelSearchBtn.disabled = false;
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

function buildPosterCard(el, pick, category, { openCatalogSearch, runDiscoveryQuery, onExplore, showTaste = false, ctx = null } = {}) {
  const isAdult = category === "adult";
  const textOnly = isAdult && !pick.poster_url;
  const actionBtn = pickActionButton(
    el,
    pick,
    category,
    openCatalogSearch,
    runDiscoveryQuery,
    null,
    onExplore
  );
  if (textOnly) {
    return el("article", { class: "tmh-news-pick tmh-news-pick--text" },
      el("div", { class: "tmh-news-pick__body" },
        el("div", {},
          el("div", { class: "tmh-news-hero__meta", style: "margin-bottom:6px" },
            pick.release_code ? el("span", { class: "tmh-news-badge", text: pick.release_code }) : null,
            pick.award_status ? el("span", { class: "tmh-news-badge", text: pick.award_status }) : null,
            libraryBadgeNode(el, pick)
          ),
          el("h3", { class: "tmh-news-pick__title", text: pick.year ? `${pick.title} (${pick.year})` : pick.title }),
          el("div", { class: "tmh-news-pick__meta", text: dedupeMeta(pick.score_label, pick.source_name) }),
          showTaste && ctx ? buildTasteFeedbackControls(ctx, pick, category) : null
        ),
        actionBtn
      )
    );
  }
  return el("article", { class: "tmh-news-poster-card" },
    el("div", { class: "tmh-news-poster-card__media" },
      posterVisual(el, pick),
      el("div", { class: "tmh-news-poster-card__badges" },
        (showTaste && pick.taste_score)
          ? el("span", { class: "tmh-news-badge tmh-news-badge--match", text: `${pick.taste_score}% Taste fit` })
          : null,
        (!showTaste && pick.award_status)
          ? el("span", { class: "tmh-news-badge", text: pick.award_status })
          : null,
        libraryBadgeNode(el, pick)
      )
    ),
    el("div", { class: "tmh-news-poster-card__body" },
      el("div", { class: "tmh-news-poster-card__info" },
        pick.release_code ? el("span", { class: "tmh-news-badge", style: "margin-bottom:4px", text: pick.release_code }) : null,
        el("h3", { class: "tmh-news-poster-card__title", text: pick.title }),
        el("div", { class: "tmh-news-poster-card__sub", text: [pick.year, dedupeMeta(pick.score_label, pick.source_name)].filter(Boolean).join(" · ") })
      ),
      showTaste && ctx ? buildTasteFeedbackControls(ctx, pick, category) : null,
      actionBtn
    )
  );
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
        el("div", { class: "tmh-news-section__subrow" },
          el("span", { class: "tmh-news-section__note", text: fy.taste_summary || "Based on your watch history and saved library" }),
          el("button", {
            type: "button",
            class: "tmh-news-inline-link",
            text: "Refresh taste",
            onclick: (e) => runAsyncAction(e.currentTarget, async () => {
              const res = await runNewsTask("/api/news/agent/taste/refresh", { category: n.category || "general" });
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
        )
      )
    ),
    el("div", { class: "tmh-news-poster-grid" },
      ...fy.picks.slice(0, 12).map((pick) => buildPosterCard(el, pick, n.category, {
        openCatalogSearch,
        runDiscoveryQuery,
        onExplore: (p) => openAiCuratorModal(ctx, `List popular and most watched titles for ${p.title}`),
        showTaste: true,
        ctx,
      }))
    )
  );
}

function buildTasteFeedbackControls(ctx, pick, category) {
  if (!ctx || !pick || !pick.title) return null;
  const { el, api, jsonBody, toast } = ctx;
  const wrap = el("div", { class: "tmh-news-taste-feedback", role: "group", "aria-label": `Taste feedback for ${pick.title}` });
  let saving = false;
  const buttons = {};
  const paint = () => {
    for (const [value, button] of Object.entries(buttons)) {
      const active = pick.user_feedback === value;
      button.setAttribute("aria-pressed", String(active));
      button.classList.toggle("is-active", active);
      button.disabled = saving;
    }
  };
  const submit = async (value) => {
    if (saving) return;
    const next = pick.user_feedback === value ? "clear" : value;
    saving = true;
    paint();
    try {
      const result = await api("/api/news/agent/feedback", jsonBody({
        category,
        title: pick.title,
        year: pick.year || null,
        genres: Array.isArray(pick.genres) ? pick.genres.slice(0, 10) : [],
        feedback: next,
      }));
      pick.user_feedback = result.feedback || null;
      toast(next === "clear" ? "Taste feedback cleared." : (next === "like" ? "Taste profile will favor similar titles." : "Taste profile will avoid similar titles."));
      await loadForYouTaste(ctx, true);
    } catch (error) {
      toast(error.message || "Could not save taste feedback.", "error");
    } finally {
      saving = false;
      paint();
    }
  };
  for (const [value, label] of [["like", "More like this"], ["dislike", "Not for me"]]) {
    const button = el("button", {
      type: "button",
      class: "tmh-news-taste-feedback__button",
      "aria-pressed": String(pick.user_feedback === value),
      text: label,
      onclick: () => submit(value),
    });
    buttons[value] = button;
    wrap.append(button);
  }
  paint();
  return wrap;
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
  const coverNote = pick && (pick.cover_note || (pick.cover_status === "unavailable" ? "Cover not available at sources" : ""));
  return el("div", { class: "tmh-news-pick__fallback" },
    el("span", { class: "tmh-news-pick__monogram", text: initialsFor(pick.title) }),
    coverNote
      ? el("span", { class: "tmh-news-pick__cover-note", text: coverNote })
      : (showSource ? el("span", { class: "tmh-news-pick__src", text: pick.source_name || "Curated" }) : null)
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
          img.replaceWith(posterFallbackNode(el, { ...pick, cover_note: "Cover not available at sources" }, showSource));
        }
      },
    });
  }
  return posterFallbackNode(el, pick, showSource);
}

function isConcreteMediaPick(pick, category) {
  if (!pick || !pick.title) return false;
  if (Array.isArray(pick.direct_sources) && pick.direct_sources.length) return true;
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
    const fromRealCatalog = src.includes("theporndb") || src.includes("drunkenslug") || src.includes("adults index") || src.includes("jav local") || src.includes("javword");
    if (!hasCode && !fromRealCatalog && !pick.year) return false;
  }
  return true;
}

function pickActionButton(el, pick, category, openCatalogSearch, runDiscoveryQuery, onNavigate, onExplore, onFindSources = null) {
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
  if (typeof onFindSources === "function") {
    return el("button", {
      type: "button",
      class: "v6-btn v6-btn--sm v6-btn--primary",
      text: "Find sources",
      onclick: () => onFindSources(pick),
    });
  }
  return el("button", {
    type: "button",
    class: "v6-btn v6-btn--sm v6-btn--primary",
    text: category === "adult" ? "Find in Manual Finder" : "Find in Discovery",
    title: "Opens in a new tab",
    onclick: () => {
      const q = String(pick.release_code || pick.title || "").trim();
      const params = new URLSearchParams({
        finder_q: q,
        finder_mode: category === "adult" ? "manual" : "mainstream",
      });
      window.open(`/discover?${params.toString()}`, "_blank", "noopener,noreferrer");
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
      const res = await runNewsTask("/api/news/explore", {
        category,
        query,
        label,
        keyword_key: keywordKey,
        refresh,
      }, {
        onUpdate: (task) => {
          if (task.message) showcase.statusNote.textContent = task.message;
        },
      });
      const picks = Array.isArray(res.picks) ? res.picks : [];
      const sourceNotices = Array.isArray(res.source_notices) ? res.source_notices : [];
      if (!picks.length) {
        showcase.gridHost.replaceChildren();
        showcase.pagerHost.replaceChildren();
        showcase.statusNote.textContent = sourceNotices.length
          ? `No matching titles found. Source status: ${sourceNotices.join("; ")}.`
          : "No matching titles found yet. Try refreshing or searching Discovery directly.";
        return;
      }
      showcase.metaRow.replaceChildren(
        el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: `${picks.length} titles` })
      );
      showcase.statusNote.textContent = category === "adult"
        ? `${picks.length} curated 18+ titles ready — pick one to send to Manual Finder.`
        : `${picks.length} curated titles ready — pick one to search in Discovery.`;
      if (sourceNotices.length) showcase.statusNote.textContent += ` Source status: ${sourceNotices.join("; ")}.`;
      showcase.renderPage(picks, 1);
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
  const bodyText = String(article.body_text || article.summary || "").trim();
  const bodyParagraphs = bodyText.split(/\n\s*\n/).map((paragraph) => paragraph.trim()).filter(Boolean);
  if (!bodyParagraphs.length && bodyText) bodyParagraphs.push(bodyText);
  const briefCover = articleVisualCoverUrl(article, relatedPicks);
  const briefCoverFallback = () => {
    const fallback = posterFallbackNode(el, article, true);
    fallback.style.height = "160px";
    fallback.style.boxSizing = "border-box";
    return fallback;
  };
  const body = el("div", { class: "tmh-news-brief" },
    el("div", { class: "tmh-news-brief__cover" },
      briefCover
        ? el("img", {
          src: briefCover,
          alt: article.title || "Brief cover",
          loading: "lazy",
          onerror: (e) => {
            const img = e.currentTarget;
            if (img) img.replaceWith(briefCoverFallback());
          },
        })
        : briefCoverFallback()
    ),
    el("div", { class: "tmh-news-hero__meta" },
      article.badge_label ? el("span", { class: "tmh-news-badge", text: article.badge_label }) : null,
      article.content_label ? el("span", { class: "tmh-news-content-label", text: article.content_label }) : null,
      el("span", { text: [article.source_name || "Editorial", article.published_at].filter(Boolean).join(" · ") })
    ),
    article.subtitle ? el("p", { class: "v6-panel__note", style: "margin:0", text: article.subtitle }) : null,
    article.content_notice
      ? el("p", { class: "tmh-news-brief__content-note", role: "note", text: article.content_notice })
      : null,
    el("div", {
      class: `tmh-news-brief__body${article.content_status === "full_article" ? " tmh-news-brief__body--full" : ""}`,
    }, ...bodyParagraphs.map((paragraph) => el("p", { text: paragraph }))),
    article.source_notice
      ? el("div", { class: "tmh-news-brief__notice", role: "status" },
        el("span", { text: article.source_notice }),
        safeHref(article.source_url)
          ? el("a", {
            class: "tmh-news-brief__notice-link",
            href: safeHref(article.source_url),
            target: "_blank",
            rel: "noopener noreferrer",
            text: safeHref(article.source_url),
          })
          : null
      )
      : null,
    briefPoints.length
      ? el("div", { class: "tmh-news-brief__editorial" },
        el("p", { class: "tmh-news-brief__editorial-label", text: article.brief_points_origin === "tmh_editorial" ? "TMH editorial context" : "Source-derived context" }),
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

function formatMastheadDate() {
  try {
    return new Date().toLocaleDateString("en-US", {
      weekday: "short",
      month: "short",
      day: "numeric",
      year: "numeric",
    }).toUpperCase();
  } catch (_) {
    return "";
  }
}

let artistsSearchTimer = null;

function ensureArtistsState(state) {
  if (!state.news.artistsState) {
    state.news.artistsState = {
      items: [],
      total: 0,
      loading: false,
      error: "",
      q: "",
      generalRole: "all",
      spotlight: "all",
      spotlightCounts: {},
      directoryCounts: {},
      directoryCountsKey: "",
      directoryCountsLoadingKey: "",
      offset: 0,
      limit: 48,
      loadedKey: "",
    };
  }
  return state.news.artistsState;
}

async function loadArtistFilterCounts(ctx) {
  const { state, api } = ctx;
  const n = state.news;
  const aState = ensureArtistsState(state);
  const requestCategory = n.category || "general";
  const isAdult = requestCategory === "adult";
  const query = String(n.type || "").startsWith("artists") ? (aState.q || "") : "";
  const spotlight = aState.spotlight || "all";
  const countKey = `${requestCategory}|${query}|${spotlight}`;
  if (aState.directoryCountsKey === countKey || aState.directoryCountsLoadingKey === countKey) return;
  aState.directoryCountsLoadingKey = countKey;

  const scopes = isAdult ? ["western", "jav"] : ["all", "actor", "director"];
  try {
    const results = await Promise.all(scopes.map(async (scope) => {
      const params = new URLSearchParams({ category: requestCategory, limit: "1", offset: "0" });
      if (scope !== "all") params.set("sub_type", scope);
      if (spotlight !== "all") params.set("spotlight", spotlight);
      if (query) params.set("q", query);
      const payload = await api(`/api/artists?${params.toString()}`);
      return [scope, Number(payload.total)];
    }));
    if (n.category !== requestCategory || n.artistsState !== aState || aState.directoryCountsLoadingKey !== countKey) return;
    if (results.every(([, total]) => Number.isFinite(total))) {
      aState.directoryCounts = Object.fromEntries(results);
      aState.directoryCountsKey = countKey;
      const host = document.querySelector(".tmh-news-results");
      if (host && n.category === requestCategory && !String(n.type || "").startsWith("artists")) {
        const labels = isAdult
          ? [["artists_western", "English Performers", "western"], ["artists_jav", "JAV Performers", "jav"]]
          : [["artists", "Artists & Directors", "all"]];
        for (const [key, label, scope] of labels) {
          const button = host.querySelector(`[data-news-filter-key="${key}"]`);
          const total = aState.directoryCounts[scope];
          if (button && Number.isFinite(total)) button.textContent = `${label} (${total})`;
        }
      }
    }
  } catch {
    // Counts are supplementary; keep the feed usable if the directory endpoint is unavailable.
  } finally {
    if (aState.directoryCountsLoadingKey === countKey) aState.directoryCountsLoadingKey = "";
  }
}

async function loadArtistsDirectory(ctx, { reset = false } = {}) {
  const { state, api } = ctx;
  const n = state.news;
  const aState = ensureArtistsState(state);
  const requestCategory = n.category || "general";
  if (reset) aState.offset = 0;

  const isAdult = n.category === "adult";
  const activeType = n.type || "all";
  let subType = "";
  if (isAdult) {
    subType = activeType === "artists_western" ? "western" : "jav";
  } else if (aState.generalRole && aState.generalRole !== "all") {
    subType = aState.generalRole;
  }

  const reqKey = `${n.category}|${activeType}|${subType}|${aState.spotlight || "all"}|${aState.q}|${aState.offset}`;
  if (aState.loading && aState.loadedKey === reqKey) return;
  aState.loading = true;
  aState.error = "";
  aState.loadedKey = reqKey;
  const isCurrentRequest = () => (n.category || "general") === requestCategory && n.artistsState === aState && aState.loadedKey === reqKey;

  const host = document.querySelector(".tmh-news-artists-slot");
  if (host) {
    host.replaceChildren();
    host.append(buildArtistsDirectorySection(ctx));
  }

  try {
    const params = new URLSearchParams({
      category: isAdult ? "adult" : "general",
      limit: String(aState.limit),
      offset: String(aState.offset),
    });
    if (subType) params.set("sub_type", subType);
    if (aState.spotlight && aState.spotlight !== "all") params.set("spotlight", aState.spotlight);
    if (aState.q) params.set("q", aState.q);
    const data = await api(`/api/artists?${params.toString()}`);
    if (!isCurrentRequest()) return;
    aState.items = Array.isArray(data.artists) ? data.artists : [];
    aState.total = Number(data.total || 0);
    aState.spotlightCounts = data.spotlight_counts || {};
    const countKey = `${requestCategory}|${aState.q || ""}|${aState.spotlight || "all"}`;
    if (aState.directoryCountsKey !== countKey) {
      const countScopes = isAdult ? ["western", "jav"] : ["all", "actor", "director"];
      const activeScope = isAdult ? (activeType === "artists_western" ? "western" : "jav") : (aState.generalRole || "all");
      const countResults = await Promise.allSettled(countScopes.map(async (scope) => {
        if (scope === activeScope) return [scope, data];
        const countParams = new URLSearchParams({
          category: isAdult ? "adult" : "general",
          limit: "1",
          offset: "0",
        });
        if (scope !== "all") countParams.set("sub_type", scope);
        if (aState.spotlight && aState.spotlight !== "all") countParams.set("spotlight", aState.spotlight);
        if (aState.q) countParams.set("q", aState.q);
        return [scope, await api(`/api/artists?${countParams.toString()}`)];
      }));
      if (!isCurrentRequest()) return;
      const directoryCounts = {};
      for (const result of countResults) {
        if (result.status !== "fulfilled") continue;
        const [scope, payload] = result.value;
        if (Number.isFinite(Number(payload.total))) directoryCounts[scope] = Number(payload.total);
      }
      aState.directoryCounts = directoryCounts;
      aState.directoryCountsKey = countScopes.every((scope) => Number.isFinite(directoryCounts[scope])) ? countKey : "";
    }
  } catch (err) {
    if (isCurrentRequest()) {
      aState.error = err.message || "Failed to load artists.";
    }
  } finally {
    if (!isCurrentRequest()) return;
    aState.loading = false;
    const slot = document.querySelector(".tmh-news-artists-slot");
    if (slot) {
      slot.replaceChildren();
      slot.append(buildArtistsDirectorySection(ctx));
    }
  }
}

async function openArtistDetailModal(ctx, artistSeed) {
  const { state, el, api, jsonBody, toast, runAsyncAction, openCatalogSearch, runDiscoveryQuery } = ctx;
  const isAdult = (artistSeed.category || state.news.category) === "adult";
  let loadedWorks = [];
  const watches = Array.isArray(state.news && state.news.watches) ? state.news.watches : [];
  const artistName = String(artistSeed.name || "Artist").trim();
  const isArtistFollowed = () => watches.some((w) => {
    const lbl = String(w.label || "").toLowerCase();
    const pn = String((w.plan && w.plan.person_name) || "").toLowerCase();
    return lbl === `artist: ${artistName.toLowerCase()}` || pn === artistName.toLowerCase();
  });
  let followed = isArtistFollowed();

  const followArtistBtn = el("button", {
    type: "button",
    class: `v6-btn v6-btn--sm ${followed ? "" : "v6-btn--primary"}`,
    disabled: followed,
    text: followed ? "Following ✓" : "Follow artist",
    onclick: async (e) => {
      const btn = e.currentTarget;
      await runAsyncAction(btn, async () => {
        const promptText = isAdult
          ? `JAV and adult releases starring ${artistName}`
          : `Movies and series starring ${artistName}`;
        const seenTitles = loadedWorks.map((w) => w.title).filter(Boolean);
        await api("/api/news/agent/watches", jsonBody({
          category: isAdult ? "adult" : "general",
          label: `Artist: ${artistName}`,
          prompt: promptText,
          plan: {
            person_name: artistName,
            search_query: artistName,
            content_hint: artistSeed.sub_type === "jav" ? "jav" : "all",
          },
          seen_titles: seenTitles,
        }));
        followed = true;
        toast(`Now following ${artistName} in Watched topics & alerts.`);
        await loadWatches(ctx, true);
      }, { busyText: "Following..." });
      if (followed) {
        followArtistBtn.textContent = "Following ✓";
        followArtistBtn.className = "v6-btn v6-btn--sm";
        followArtistBtn.disabled = true;
      }
    },
  });

  const bodyHost = el("div", { class: "tmh-news-showcase__body" },
    el("p", { class: "v6-panel__note", text: "Loading filmography & works..." })
  );

  let restoreArtistFocus = () => {};
  const close = () => {
    restoreArtistFocus();
    if (overlay.parentNode) overlay.remove();
  };

  const overlay = el("div", {
    class: `tmh-news-showcase-backdrop${isAdult ? " is-adult" : ""}`,
    role: "dialog",
    "aria-modal": "true",
    "aria-label": artistSeed.name || "Artist details",
    tabindex: "-1",
    onclick: (e) => { if (e.target === overlay) close(); },
  },
    el("div", { class: "tmh-news-showcase tmh-news-artist-modal" },
      el("header", { class: "tmh-news-showcase__head" },
        el("div", { class: "tmh-news-showcase__titles" },
          el("span", { class: "tmh-news-badge", text: (artistSeed.sub_type || artistSeed.category || "Artist").toUpperCase() }),
          el("h2", { class: "tmh-news-showcase__title", text: artistSeed.name || "Artist" })
        ),
        el("div", { class: "tmh-news-showcase__actions" },
          followArtistBtn,
          el("button", {
            type: "button",
            class: "v6-btn v6-btn--sm",
            text: isAdult ? "Find in Manual Finder" : "Search Discovery",
            onclick: () => {
              close();
              runDiscoveryQuery(artistSeed.name, isAdult ? "adult" : "general");
            },
          }),
          el("button", {
            type: "button",
            class: "v6-btn v6-btn--sm",
            text: "Ask AI Agent",
            onclick: () => {
              close();
              openAiCuratorModal(ctx, isAdult ? `JAV and adult releases starring ${artistSeed.name}` : `Best movies and series featuring ${artistSeed.name}`);
            },
          }),
          el("button", {
            type: "button",
            class: "tmh-news-showcase__close",
            "aria-label": "Close",
            text: "✕",
            onclick: close,
          })
        )
      ),
      bodyHost
    )
  );
  document.body.append(overlay);
  restoreArtistFocus = containNewsOverlayFocus(overlay, close);

  try {
    try {
      await api(`/api/artists/${encodeURIComponent(artistSeed.id)}/sync-library`, { method: "POST" });
    } catch (_) {
      toast("Could not sync this artist with the Library; showing existing works.");
    }
    const res = await api(`/api/artists/${encodeURIComponent(artistSeed.id)}`);
    const artist = res.artist || artistSeed;
    const works = Array.isArray(res.works) ? res.works : [];
    loadedWorks = works;
    const bio = artist.bio_meta || {};
    const alts = Array.isArray(artist.alt_names) ? artist.alt_names : [];
    const bioParts = [
      bio.cup ? `${bio.cup} Cup` : "",
      bio.height_cm ? `${bio.height_cm} cm` : "",
      `${works.length} recorded works`,
      artist.media_count ? `${artist.media_count} in Library` : "",
    ].filter(Boolean);

    const profileHeader = el("div", { class: "tmh-news-artist-hero" },
      el("div", { class: "tmh-news-artist-hero__avatar" },
        artist.avatar_url
          ? el("img", {
            src: artist.avatar_url,
            alt: artist.name,
            onerror: (e) => {
              const img = e.currentTarget;
              if (img && img.parentElement) img.replaceWith(posterFallbackNode(el, { title: artist.name, source_name: artist.sub_type }, false));
            },
          })
          : posterFallbackNode(el, { title: artist.name, source_name: artist.sub_type }, false)
      ),
      el("div", { class: "tmh-news-artist-hero__info" },
        alts.length ? el("div", { class: "tmh-news-artist-hero__alts", text: alts.join(" · ") }) : null,
        bioParts.length ? el("div", { class: "tmh-news-hero__meta", text: bioParts.join(" · ") }) : null,
        artist.profile_url
          ? el("a", {
            class: "tmh-news-hero-feature__link",
            href: artist.profile_url,
            target: "_blank",
            rel: "noopener noreferrer",
            text: "Open external profile ↗",
          })
          : null
      )
    );

    const renderMagnetItems = (drawer, work, magnets, emptyMsg = "") => {
      drawer.replaceChildren();
      drawer._tmhCheckCache = null;
      if (!magnets || !magnets.length) {
        drawer.append(el("div", {
          class: "tmh-news-magnet-empty",
          text: emptyMsg || "No magnet links found on JavWord for this release. Use 'Find in Manual Finder' instead.",
        }));
        return;
      }
      const magnetHash = (magnet) => {
        const match = /urn:btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})/.exec(String(magnet || ""));
        return match ? match[1].toLowerCase() : "";
      };
      const fullTitle = work.release_code && !String(work.title || "").toUpperCase().includes(work.release_code.toUpperCase())
        ? `${work.release_code} ${work.title}`
        : (work.title || work.release_code || "JAV Release");
      const cacheBadges = new Map();
      const staleBadges = new Map();
      const cachedButtons = new Map();
      const uncachedButtons = new Map();

      const applyCacheState = (magnet, result) => {
        const state = ["cached", "uncached"].includes(result && result.state) ? result.state : "unknown";
        const stale = Boolean(result && result.stale);
        const message = String((result && result.message) || "");
        const badge = cacheBadges.get(magnet);
        if (badge) {
          badge.textContent = state === "cached" ? "CACHED" : (state === "uncached" ? "UNCACHED" : "CACHE UNKNOWN");
          badge.className = `tmh-news-badge${state === "cached" ? " tmh-news-badge--ok" : ""}`;
          badge.title = message || (state === "unknown" ? "TorBox cache status could not be confirmed." : "");
        }
        const staleBadge = staleBadges.get(magnet);
        if (staleBadge) staleBadge.hidden = !(stale && state !== "unknown");
        const cachedButton = cachedButtons.get(magnet);
        const confirmed = state === "cached" && !stale;
        if (cachedButton) {
          cachedButton.hidden = !confirmed;
          cachedButton.disabled = !confirmed;
          cachedButton.title = confirmed
            ? "Send this magnet using TorBox cached-only mode."
            : (state === "cached"
              ? "Cache result is stale; check again before using cached-only send."
              : "Only available when TorBox confirms the release is cached.");
        }
        const uncachedButton = uncachedButtons.get(magnet);
        if (uncachedButton) uncachedButton.classList.toggle("v6-btn--primary", !confirmed);
      };

      const sendMagnet = async (magnet, mode) => {
        const res = await api("/api/download/submit", ctx.jsonBody({
          kind: "torrent",
          magnet: magnet.magnet,
          title: fullTitle,
          category: "jav",
          cacheMode: mode,
          poster_url: work.poster_url || artist.avatar_url || "",
          metadata: {
            code_id: work.release_code || "",
            title: fullTitle,
            actresses: artist.name ? [artist.name] : [],
            _metadataSource: "javword",
          },
        }));
        if (res && res.ok !== false) {
          ctx.toast(`Sent ${work.release_code || fullTitle} (${magnet.quality || "magnet"}) to TorBox ${mode === "cached" ? "from cache" : "as uncached"}.`);
        } else {
          ctx.toast((res && res.error) || "Failed to send magnet to TorBox.");
        }
      };

      let checkRunning = false;
      let cacheChecked = false;
      const checkButton = el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Check cache",
        onclick: () => runCacheCheck(true),
      });
      const cacheNote = el("p", {
        class: "v6-panel__note",
        text: "Cache status has not been checked yet. Open this drawer to check it before submit.",
      });
      drawer.append(el("div", { class: "v6-inline" }, checkButton, cacheNote));

      const runCacheCheck = async (force = false) => {
        if (checkRunning || (cacheChecked && !force)) return;
        checkRunning = true;
        cacheChecked = true;
        checkButton.disabled = true;
        checkButton.textContent = "Checking cache...";
        cacheNote.textContent = "Checking TorBox cache for these local magnets...";
        for (const magnet of magnets) {
          const badge = cacheBadges.get(magnet);
          if (badge) badge.textContent = "CHECKING...";
        }
        try {
          const res = await api("/api/download/cache-check", ctx.jsonBody({
            category: "jav",
            code: work.release_code || "",
            items: magnets.map((magnet) => ({
              title: magnet.release_name || work.release_code || work.title || "JAV Local release",
              hash: magnetHash(magnet.magnet),
            })),
          }));
          const results = Array.isArray(res && res.results) ? res.results : [];
          magnets.forEach((magnet, index) => {
            const result = results.find((entry) => Number(entry && entry.index) === index) || {
              state: "unknown", stale: true, message: "No cache result was returned.",
            };
            applyCacheState(magnet, result);
          });
          const counts = (res && res.cache_counts) || {};
          cacheNote.textContent = `TorBox cache: ${Number(counts.cached || 0)} cached, ${Number(counts.uncached || 0)} uncached, ${Number(counts.unknown || 0)} unknown.`;
        } catch (err) {
          for (const magnet of magnets) {
            applyCacheState(magnet, {
              state: "unknown",
              stale: true,
              message: (err && err.message) || "Cache check failed.",
            });
          }
          cacheNote.textContent = "Cache status could not be checked; normal Send uncached remains available.";
        } finally {
          checkRunning = false;
          checkButton.disabled = false;
          checkButton.textContent = "Check cache";
        }
      };
      drawer._tmhCheckCache = () => runCacheCheck(false);

      const sources = new Map();
      for (const magnet of magnets) {
        const sourceName = String(magnet.source || "JavWord").trim() || "JavWord";
        if (!sources.has(sourceName)) sources.set(sourceName, []);
        sources.get(sourceName).push(magnet);
      }

      for (const [sourceName, sourceMagnets] of sources) {
        const variants = new Map();
        for (const magnet of sourceMagnets) {
          const quality = String(magnet.quality || "SD").trim() || "SD";
          const hasSub = Boolean(magnet.has_sub);
          const key = `${quality.toLowerCase()}|${hasSub ? "sub" : "no-sub"}`;
          if (!variants.has(key)) variants.set(key, { quality, hasSub, magnets: [] });
          variants.get(key).magnets.push(magnet);
        }

        drawer.append(el("section", { class: "tmh-news-magnet-source-group" },
          el("h4", { class: "tmh-news-magnet-source-group__title" },
            el("span", { text: sourceName }),
            el("span", { class: "tmh-news-magnet-source-group__count", text: `${sourceMagnets.length} options` })
          ),
          ...[...variants.values()].map((variant) => el("div", { class: "tmh-news-magnet-variant" },
            el("div", { class: "tmh-news-magnet-variant__head" },
              el("span", { class: "tmh-news-badge tmh-news-badge--qual", text: variant.quality }),
              el("span", {
                class: `tmh-news-badge${variant.hasSub ? " tmh-news-badge--ok" : ""}`,
                text: variant.hasSub ? "Subtitled" : "No subtitles",
              }),
              el("span", { class: "tmh-news-magnet-variant__count", text: `${variant.magnets.length} ${variant.magnets.length === 1 ? "release" : "releases"}` })
            ),
            ...variant.magnets.map((m) => {
              const metaLine = [
                m.size || "",
                m.bitrate ? `≈ ${m.bitrate}` : "",
                m.seeds != null ? `▲ ${m.seeds} seeds` : "",
              ].filter(Boolean).join(" · ");
              const cacheBadge = el("span", {
                class: "tmh-news-badge",
                text: "CACHE UNKNOWN",
              });
              const staleBadge = el("span", {
                class: "tmh-news-badge",
                text: "STALE",
                hidden: true,
                title: "The current cache result is older than the freshness window; check again before using cached-only send.",
              });
              const cachedButton = el("button", {
                type: "button",
                class: "v6-btn v6-btn--sm v6-btn--primary",
                text: "Send cached",
                hidden: true,
                onclick: (e) => ctx.runAsyncAction(e.currentTarget, async () => {
                  await sendMagnet(m, "cached");
                }, { busyText: "Sending..." }),
              });
              cachedButton.disabled = true;
              const uncachedButton = el("button", {
                type: "button",
                class: "v6-btn v6-btn--sm v6-btn--primary",
                text: "Send uncached",
                onclick: (e) => ctx.runAsyncAction(e.currentTarget, async () => {
                  await sendMagnet(m, "uncached");
                }, { busyText: "Sending..." }),
              });
              cacheBadges.set(m, cacheBadge);
              staleBadges.set(m, staleBadge);
              cachedButtons.set(m, cachedButton);
              uncachedButtons.set(m, uncachedButton);
              return el("div", { class: "tmh-news-magnet-item" },
                el("div", { class: "tmh-news-magnet-item__info" },
                  el("div", { class: "tmh-news-magnet-item__name", text: m.release_name || work.release_code || work.title }),
                  metaLine ? el("div", { class: "tmh-news-magnet-item__meta", text: metaLine }) : null,
                  el("div", { class: "v6-inline" }, cacheBadge, staleBadge)
                ),
                el("div", { class: "v6-inline" },
                  el("button", {
                    type: "button",
                    class: "v6-btn v6-btn--sm",
                    text: "Copy",
                    onclick: async () => {
                      try {
                        await navigator.clipboard.writeText(m.magnet || "");
                        ctx.toast("Magnet link copied.");
                      } catch (_) {
                        ctx.toast("Copy failed — clipboard unavailable.");
                      }
                    },
                  }),
                  cachedButton,
                  uncachedButton
                )
              );
            })
          ))
        ));
      }
    };

    const renderIndexerResults = (drawer, work, rows, notices = []) => {
      drawer._tmhCheckCache = null;
      const groups = new Map([["Prowlarr", []], ["DrunkenSlug", []]]);
      for (const row of rows || []) {
        const identity = `${row.source || ""} ${row.source_name || ""} ${row.indexer || ""} ${row.indexer_label || ""} ${row.nzb_indexer || ""}`.toLowerCase();
        const group = row._sourceGroup || (identity.includes("drunkenslug") ? "DrunkenSlug" : "Prowlarr");
        if (groups.has(group)) groups.get(group).push(row);
      }
      const sections = [];
      for (const [name, items] of groups) {
        if (!items.length) continue;
        sections.push(el("section", { class: "tmh-news-magnet-source-group" },
          el("h4", { class: "tmh-news-magnet-source-group__title" },
            el("span", { text: name }),
            el("span", { class: "tmh-news-magnet-source-group__count", text: `${items.length} results` })
          ),
          ...items.map((item) => {
            const isUsenet = item.kind === "usenet" || Boolean(item.nzb_url || item.nzb_item_id);
            const quality = String(item.quality || item.resolution || (Array.isArray(item.tags) && item.tags.length ? item.tags.join(" · ") : "Quality unknown"));
            const hasSub = Boolean(item.has_sub || item.subtitles || item.subtitled);
            const meta = [item.size || "", item.seeders != null ? `${item.seeders} seeds` : "", item.indexer_label || item.nzb_indexer || ""]
              .filter(Boolean).join(" · ");
            return el("div", { class: "tmh-news-magnet-item" },
              el("div", { class: "tmh-news-magnet-item__info" },
                el("div", { class: "tmh-news-magnet-item__name", text: item.title || work.release_code || work.title }),
                el("div", { class: "tmh-news-magnet-item__meta", text: `${quality} · ${hasSub ? "Subtitled" : "Subtitle not listed"}${meta ? ` · ${meta}` : ""}` })
              ),
              el("button", {
                type: "button", class: "v6-btn v6-btn--sm v6-btn--primary", text: "Send to TorBox",
                onclick: (e) => ctx.runAsyncAction(e.currentTarget, async () => {
                  const { body } = torboxRequest({
                    kind: isUsenet ? "usenet" : "torrent",
                    cacheMode: item.cached ? "cached" : "uncached",
                    magnet: item.magnet || "",
                    nzbUrl: item.nzb_url || "",
                    nzbIndexer: item.nzb_indexer || item.indexer || "",
                    nzbItemId: item.nzb_item_id || "",
                    title: item.title || `${work.release_code} ${work.title || ""}`.trim(),
                    category: "jav",
                    posterUrl: work.poster_url || artist.avatar_url || "",
                  });
                  const result = await api("/api/download/submit", ctx.jsonBody(body));
                  if (result && result.ok !== false) ctx.toast("Release sent to TorBox.");
                  else ctx.toast((result && result.error) || "Failed to send release to TorBox.");
                }, { busyText: "Sending..." }),
              })
            );
          })
        ));
      }
      drawer.replaceChildren(...sections, ...(notices || []).map((notice) => el("div", { class: "tmh-news-magnet-empty", text: notice })));
      if (!sections.length && !(notices || []).length) {
        drawer.append(el("div", { class: "tmh-news-magnet-empty", text: "No configured Prowlarr or DrunkenSlug releases found." }));
      }
    };

    const workCards = [];
    let updateFilmography = () => {};
    const worksList = works.length
      ? el("div", { class: "tmh-news-artist-works" },
        ...works.map((w) => {
          const inLib = Boolean(w.media_id);
          const searchTerm = w.release_code || w.title;
          const initialMagnets = Array.isArray(w.magnets) ? w.magnets : [];
          const magnetDrawer = el("div", { class: "tmh-news-magnet-drawer", hidden: true });
          if (initialMagnets.length) renderMagnetItems(magnetDrawer, w, initialMagnets);
          const createWorkCover = () => {
            const coverUrl = safeHref(w.poster_url);
            return el("div", { class: "tmh-news-work-card__cover" },
              coverUrl
                ? el("img", {
                  src: coverUrl,
                  alt: w.title ? `Cover: ${w.title}` : "Film cover",
                  loading: "lazy",
                  onerror: (e) => {
                    const img = e.currentTarget;
                    if (img && img.parentElement) {
                      img.replaceWith(posterFallbackNode(el, { title: w.title || w.release_code }, false));
                    }
                  },
                })
                : posterFallbackNode(el, { title: w.title || w.release_code }, false)
            );
          };
          let workCover = createWorkCover();

          const magnetBtn = (isAdult && w.release_code)
            ? el("button", {
              type: "button",
              class: "v6-btn v6-btn--sm",
              text: initialMagnets.length ? `Magnets (${initialMagnets.length})` : "Get Magnets",
              onclick: async (e) => {
                const btn = e.currentTarget;
                if (!magnetDrawer.hidden && magnetDrawer.childElementCount > 0) {
                  magnetDrawer.hidden = true;
                  return;
                }
                if (Array.isArray(w.magnets) && w.magnets.length) {
                  magnetDrawer.hidden = false;
                  if (typeof magnetDrawer._tmhCheckCache === "function") magnetDrawer._tmhCheckCache();
                  return;
                }
                let nextLabel = "";
                await ctx.runAsyncAction(btn, async () => {
                  try {
                    const url = `/api/artists/work-magnets?code=${encodeURIComponent(w.release_code)}&source_url=${encodeURIComponent(w.source_url || "")}`;
                    const res = await api(url);
                    const mags = Array.isArray(res.magnets) ? res.magnets : [];
                    w.magnets = mags;
                    if (res.poster_url && !w.poster_url) {
                      w.poster_url = res.poster_url;
                      const nextCover = createWorkCover();
                      workCover.replaceWith(nextCover);
                      workCover = nextCover;
                      updateFilmography();
                    }
                    renderMagnetItems(magnetDrawer, w, mags, res.message || "");
                    magnetDrawer.hidden = false;
                    if (typeof magnetDrawer._tmhCheckCache === "function") magnetDrawer._tmhCheckCache();
                    nextLabel = `Magnets (${mags.length})`;
                  } catch (err) {
                    renderMagnetItems(magnetDrawer, w, [], (err && err.message) || "Failed to fetch magnets from JavWord.");
                    magnetDrawer.hidden = false;
                    nextLabel = "Magnets (0)";
                  }
                }, { busyText: "Loading..." });
                if (btn && nextLabel) btn.textContent = nextLabel;
              },
            })
            : null;
          const indexerBtn = (isAdult && w.release_code)
            ? el("button", {
              type: "button", class: "v6-btn v6-btn--sm", text: "Search Prowlarr + DrunkenSlug",
              onclick: async (e) => {
                const btn = e.currentTarget;
                await ctx.runAsyncAction(btn, async () => {
                  try {
                    const responses = await Promise.all(["local", "configured"].map((stage) => api("/api/adult/availability/search", {
                      ...ctx.jsonBody({ q: w.release_code, content: "jav", stage, nzb: true }),
                      timeout: 120000,
                      retry: false,
                    })));
                    const rows = [];
                    const notices = [];
                    for (const [index, response] of responses.entries()) {
                      if (response && response.ok === false) {
                        notices.push(response.error || "Indexer search failed.");
                        continue;
                      }
                      const buckets = response.torrents || {};
                      const stageRows = [...(buckets.cached || []), ...(buckets.uncached || []), ...(buckets.unknown || []), ...(response.nzb || [])];
                      for (const row of stageRows) {
                        const identity = `${row.source || ""} ${row.source_name || ""} ${row.indexer || ""} ${row.indexer_label || ""} ${row.nzb_indexer || ""}`.toLowerCase();
                        if (index === 0 && identity.includes("drunkenslug")) rows.push({ ...row, _sourceGroup: "DrunkenSlug" });
                        if (index === 1) rows.push({ ...row, _sourceGroup: "Prowlarr" });
                      }
                      for (const notice of (Array.isArray(response.provider_notices) ? response.provider_notices : [])) {
                        if (!notices.includes(notice)) notices.push(notice);
                      }
                    }
                    renderIndexerResults(magnetDrawer, w, rows, notices);
                    magnetDrawer.hidden = false;
                  } catch (err) {
                    renderIndexerResults(magnetDrawer, w, [], [(err && err.message) || "Indexer search failed."]);
                    magnetDrawer.hidden = false;
                  }
                }, { busyText: "Searching indexers..." });
              },
            })
            : null;

          const card = el("div", { class: "tmh-news-work-card" },
            el("div", { class: "tmh-news-work-row" },
              workCover,
              el("div", { class: "tmh-news-work-row__main" },
                el("div", { class: "tmh-news-work-row__badges" },
                  w.release_code ? el("span", { class: "tmh-news-badge", text: w.release_code }) : null,
                  w.has_sub ? el("span", { class: "tmh-news-badge tmh-news-badge--ok", text: "SUB" }) : null,
                  w.rating ? el("span", { class: "tmh-news-badge", text: `★ ${w.rating}` }) : null,
                  w.year ? el("span", { class: "tmh-news-badge", text: String(w.year) }) : null,
                  el("span", {
                    class: `tmh-news-badge ${inLib ? "tmh-news-badge--lib-in" : "tmh-news-badge--lib-not"}`,
                    text: libraryStatusMeta(inLib ? LIBRARY_STATES.IN : LIBRARY_STATES.NOT).label(),
                  })
                ),
                el("div", { class: "tmh-news-work-row__title", text: w.title })
              ),
              el("div", { class: "v6-inline" },
                magnetBtn,
                indexerBtn,
                inLib
                  ? el("button", {
                    type: "button",
                    class: "v6-btn v6-btn--sm",
                    text: "Open in Catalog",
                    onclick: () => {
                      close();
                      openCatalogSearch(w.release_code || w.title);
                    },
                  })
                  : el("button", {
                    type: "button",
                    class: "v6-btn v6-btn--sm v6-btn--primary",
                    text: isAdult ? "Find in Manual Finder" : "Find in Discovery",
                    onclick: () => {
                      close();
                      runDiscoveryQuery(searchTerm, isAdult ? "adult" : "general");
                    },
                  })
              )
            ),
            magnetDrawer
          );
          workCards.push({ work: w, card });
          return card;
        })
      )
      : el("p", { class: "v6-panel__note", text: "No recorded works yet for this artist." });

    if (works.length) {
      const filterInput = el("input", {
        type: "search",
        class: "v6-input tmh-news-filmography__search",
        placeholder: "Filter by title or release code...",
        "aria-label": "Filter filmography by title or release code",
      });
      const statusFilter = el("select", {
        class: "v6-input tmh-news-filmography__status",
        "aria-label": "Filter filmography by status",
      },
        el("option", { value: "all", text: "All works" }),
        el("option", { value: "in_library", text: "In Library" }),
        el("option", { value: "not_in_library", text: "Not in Library" }),
        el("option", { value: "subtitled", text: "Subtitled" }),
        el("option", { value: "with_cover", text: "With cover" })
      );
      const resultCount = el("p", {
        class: "tmh-news-filmography__count",
        role: "status",
        "aria-live": "polite",
        "aria-atomic": "true",
      });
      const emptyFilterNote = el("p", {
        class: "v6-panel__empty tmh-news-filmography__empty",
        text: "No films match these filters. Try another title or status.",
        hidden: true,
      });
      updateFilmography = () => {
        const query = String(filterInput.value || "").trim().toLocaleLowerCase();
        const mode = statusFilter.value;
        let visible = 0;
        for (const { work, card } of workCards) {
          const text = [work.title, work.release_code, work.year].filter(Boolean).join(" ").toLocaleLowerCase();
          const matchesText = !query || text.includes(query);
          const matchesStatus = mode === "all"
            || (mode === "in_library" && Boolean(work.media_id))
            || (mode === "not_in_library" && !work.media_id)
            || (mode === "subtitled" && Boolean(work.has_sub))
            || (mode === "with_cover" && Boolean(safeHref(work.poster_url)));
          card.hidden = !(matchesText && matchesStatus);
          if (matchesText && matchesStatus) visible += 1;
        }
        resultCount.textContent = `Showing ${visible} of ${works.length} films`;
        emptyFilterNote.hidden = visible > 0;
      };
      filterInput.addEventListener("input", updateFilmography);
      statusFilter.addEventListener("change", updateFilmography);
      updateFilmography();

      bodyHost.replaceChildren(
        profileHeader,
        el("div", { class: "tmh-news-filmography__heading" },
          el("h3", { class: "tmh-news-section__title", text: "Filmography" }),
          resultCount
        ),
        el("div", { class: "tmh-news-filmography__filters" }, filterInput, statusFilter),
        emptyFilterNote,
        worksList
      );
    } else {
      bodyHost.replaceChildren(profileHeader, worksList);
    }
  } catch (err) {
    bodyHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message || "Failed to load artist details." }));
  }
}

function buildArtistsDirectorySection(ctx) {
  const { state, el, api, toast, runAsyncAction } = ctx;
  const n = state.news;
  const aState = ensureArtistsState(state);
  const isAdult = n.category === "adult";
  const activeType = n.type || "all";
  const isJavTab = isAdult && activeType === "artists_jav";
  const isWesternTab = isAdult && activeType === "artists_western";
  const directoryQuery = activeType.startsWith("artists") ? (aState.q || "") : "";
  const directoryCountsKey = `${n.category || "general"}|${directoryQuery}|${aState.spotlight || "all"}`;
  const directoryCounts = aState.directoryCountsKey === directoryCountsKey ? (aState.directoryCounts || {}) : {};

  const heading = isAdult
    ? (isWesternTab ? "English / Western Adult Performers (Non-JAV)" : "JAV Performers Directory")
    : "General Cinema Artists & Directors";

  const toolbar = el("div", { class: "tmh-news-artists-toolbar" },
    el("div", {},
      el("h2", { class: "tmh-news-section__title", text: heading }),
      el("p", {
        class: "tmh-news-section__note",
        text: aState.loading
          ? "Loading artists..."
          : `${aState.total.toLocaleString()} ${isAdult ? "performer(s)" : "artist(s)"} recorded · Click any profile to view & save movies`,
      })
    ),
    el("div", { class: "tmh-news-artists-toolbar__controls" },
      !isAdult
        ? el("div", { class: "tmh-news-pills", role: "group", "aria-label": "Artist role filter" },
          ...[["all", "All"], ["actor", "Actors"], ["director", "Directors"]].map(([rk, rl]) => el("button", {
            type: "button",
            class: `tmh-news-pill${aState.generalRole === rk ? " is-active" : ""}`,
            text: Number.isFinite(directoryCounts[rk]) ? `${rl} (${directoryCounts[rk]})` : rl,
            onclick: () => {
              aState.generalRole = rk;
              loadArtistsDirectory(ctx, { reset: true });
            },
          }))
        )
        : null,
      el("input", {
        type: "search",
        class: "tmh-news-search",
        placeholder: isJavTab ? "Search name or Japanese..." : "Search artist name...",
        value: aState.q || "",
        "aria-label": "Search artists",
        oninput: (e) => {
          aState.q = e.target.value;
          if (artistsSearchTimer) clearTimeout(artistsSearchTimer);
          artistsSearchTimer = setTimeout(() => loadArtistsDirectory(ctx, { reset: true }), 240);
        },
      }),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Sync Library",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const res = await api("/api/artists/sync-library", { method: "POST" });
          toast(`Synced ${res.general_artists || 0} general & ${res.adult_artists || 0} adult artists.`);
          await loadArtistsDirectory(ctx, { reset: true });
        }, { busyText: "Syncing..." }),
      })
    )
  );

  const spotlightTabs = [
    ["all", "All"],
    ["top_week", "Top of the Week"],
    ["award_winner", "Award Winners"],
    ["fan_favorite", "Fan Favorites"],
    ["in_library", "In Your Library"],
  ];
  const sCounts = aState.spotlightCounts || {};
  const activeSpotlight = aState.spotlight || "all";
  const spotlightBar = el("div", { class: "tmh-news-pills", role: "group", "aria-label": "Performer spotlight filter", style: "margin-bottom:14px" },
    ...spotlightTabs.map(([sk, sl]) => {
      const cnt = sCounts[sk];
      const label = typeof cnt === "number" ? `${sl} (${cnt})` : sl;
      return el("button", {
        type: "button",
        class: `tmh-news-pill${activeSpotlight === sk ? " is-active" : ""}`,
        "aria-pressed": String(activeSpotlight === sk),
        text: label,
        onclick: () => {
          aState.spotlight = sk;
          loadArtistsDirectory(ctx, { reset: true });
        },
      });
    })
  );

  if (aState.error) {
    return el("section", { class: "tmh-news-section" }, toolbar, spotlightBar, el("p", { class: "v6-panel__empty", text: aState.error }));
  }

  if (!aState.items.length && !aState.loading) {
    return el("section", { class: "tmh-news-section" },
      toolbar,
      spotlightBar,
      el("div", { class: "tmh-news-empty" },
        el("h3", { class: "tmh-news-section__title", text: "No artists match your filter." }),
        el("p", { class: "tmh-news-section__note", text: "Try switching spotlight filters, clearing the search box, or clicking Sync Library." })
      )
    );
  }

  const followedSet = new Set(
    (Array.isArray(n.watches) ? n.watches : [])
      .map((w) => String((w.plan && w.plan.person_name) || "").trim().toLowerCase() || String(w.label || "").replace(/^artist:\s*/i, "").trim().toLowerCase())
      .filter(Boolean)
  );

  const renderArtistCard = (art) => {
    const bio = art.bio_meta || {};
    const subBits = [
      art.media_count ? `${art.media_count} in Library` : "",
      art.works_count ? `${art.works_count} works` : "",
      bio.cup ? `${bio.cup} Cup` : "",
    ].filter(Boolean).join(" · ");
    const altText = Array.isArray(art.alt_names) && art.alt_names.length ? art.alt_names[0] : "";
    const isFollowed = followedSet.has(String(art.name || "").trim().toLowerCase());
    const spotLabel = art.spotlight_label || "";

    return el("button", {
      type: "button",
      class: "tmh-news-artist-card",
      onclick: () => openArtistDetailModal(ctx, art),
    },
      el("div", { class: "tmh-news-artist-card__media" },
        art.avatar_url
          ? el("img", {
            src: art.avatar_url,
            alt: art.name,
            loading: "lazy",
            onerror: (e) => {
              const img = e.currentTarget;
              if (img && img.parentElement) img.replaceWith(posterFallbackNode(el, { title: art.name, source_name: art.sub_type || art.category }, false));
            },
          })
          : posterFallbackNode(el, { title: art.name, source_name: art.sub_type || art.category }, false),
        el("span", { class: "tmh-news-badge tmh-news-artist-card__role", text: (art.sub_type || art.category || "artist").toUpperCase() }),
        isFollowed ? el("span", { class: "tmh-news-badge tmh-news-badge--ok tmh-news-artist-card__follow", text: "Following" }) : null
      ),
      el("div", { class: "tmh-news-artist-card__body" },
        spotLabel ? el("span", { class: "tmh-news-artist-card__spot", text: spotLabel }) : null,
        el("strong", { class: "tmh-news-artist-card__name", text: art.name }),
        altText ? el("span", { class: "tmh-news-artist-card__alt", text: altText }) : null,
        el("span", { class: "tmh-news-artist-card__meta", text: subBits || "Click to view works" })
      )
    );
  };

  const grid = el("div", { class: "tmh-news-artists-grid" },
    ...aState.items.map(renderArtistCard)
  );

  const pageNum = Math.floor(aState.offset / aState.limit) + 1;
  const totalPages = Math.max(1, Math.ceil(aState.total / aState.limit));
  const pager = totalPages > 1
    ? el("div", { class: "tmh-news-pager" },
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "← Previous",
        disabled: aState.offset <= 0,
        onclick: () => {
          aState.offset = Math.max(0, aState.offset - aState.limit);
          loadArtistsDirectory(ctx, { reset: false });
        },
      }),
      el("span", { class: "tmh-news-section__note", text: `Page ${pageNum} of ${totalPages}` }),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Next →",
        disabled: aState.offset + aState.limit >= aState.total,
        onclick: () => {
          aState.offset = aState.offset + aState.limit;
          loadArtistsDirectory(ctx, { reset: false });
        },
      })
    )
    : null;

  return el("section", { class: "tmh-news-section" }, toolbar, spotlightBar, grid, pager);
}

function renderNewsResults(container, ctx) {
  const { state, el, runDiscoveryQuery, openCatalogSearch } = ctx;
  const n = state.news;
  const isAdult = n.category === "adult";
  const activeType = n.type || "all";
  const aState = ensureArtistsState(state);
  const directoryQuery = activeType.startsWith("artists") ? (aState.q || "") : "";
  const directoryCountsKey = `${n.category || "general"}|${directoryQuery}|${aState.spotlight || "all"}`;
  const directoryCounts = aState.directoryCountsKey === directoryCountsKey ? (aState.directoryCounts || {}) : {};
  if (!activeType.startsWith("artists")) void loadArtistFilterCounts(ctx);

  const feederRuns = Array.isArray(n.lastSync?.feeders) ? n.lastSync.feeders : [];
  if (feederRuns.length) {
    const status = String(n.lastSync?.status || "completed");
    const statusLabel = status === "partial"
      ? "Some feeders need attention"
      : status === "failed" ? "No feeder completed successfully" : "Latest feeder check";
    container.append(el("section", {
      class: `tmh-news-feeder-health${status === "completed" ? "" : " is-warning"}`,
      "aria-label": "News feeder health",
    },
      el("div", { class: "tmh-news-feeder-health__head" },
        el("strong", { text: statusLabel }),
        el("span", { text: n.lastSync?.finished_at ? `Checked ${formatSyncTime(n.lastSync.finished_at)}` : "Check time unavailable" })
      ),
      el("div", { class: "tmh-news-feeder-health__items" },
        ...feederRuns.map((feeder) => {
          const feederStatus = String(feeder.status || "unknown");
          const health = (n.feederHealth || []).find((item) => item.key === feeder.key);
          const label = feederStatus === "updated"
            ? `Updated ${Number(feeder.items_upserted) || 0} article(s)`
            : feederStatus === "no_new_items" || feederStatus === "success"
              ? (feeder.message || "No new items")
              : `${feederStatus.replace(/_/g, " ")}: ${feeder.message || "Source unavailable"}`;
          const lastGood = health?.last_success_at
            ? ` · Last good ${formatSyncTime(health.last_success_at)}`
            : " · No successful check recorded";
          return el("div", {
            class: `tmh-news-feeder-health__item${["error", "blocked", "rate_limited", "invalid_xml", "empty", "no_items", "not_configured"].includes(feederStatus) ? " is-error" : ""}`,
          },
            el("strong", { text: feeder.name || "News feeder" }),
            el("span", { text: label + (feederStatus === "updated" || feederStatus === "no_new_items" || feederStatus === "success" ? "" : lastGood) })
          );
        })
      )
    ));
  }

  const isArtistsTab = activeType.startsWith("artists");
  const filterTypes = isAdult
    ? [
      ["all", "All stories"],
      ["recommendation", "Recommendations"],
      ["awards", "Awards"],
      ["hot_news", "Hot news"],
      ["artists_western", "English Performers", "western"],
      ["artists_jav", "JAV Performers", "jav"],
    ]
    : [
      ["all", "All stories"],
      ["recommendation", "Recommendations"],
      ["awards", "Awards"],
      ["hot_news", "Hot news"],
      ["artists", "Artists & Directors"],
    ];

  const fy = n.forYou || {};
  const topGenres = ((fy.profile && fy.profile.top_genres) || []).slice(0, 2).map((g) => g.name);
  const tonightPrompt = isAdult
    ? "Top trending JAV and adult releases matching my taste"
    : (topGenres.length
      ? `Top acclaimed ${topGenres.join(" & ")} movies 2022-2026 not in my library`
      : "Top acclaimed movies 2023-2026 not in my library");

  const promptExamples = isAdult
    ? ["AVN winners", "Top performers"]
    : ["Mind-bending sci-fi", "Acclaimed thrillers"];

  const aiInput = el("input", {
    type: "search",
    class: "tmh-news-curator__input",
    placeholder: isAdult
      ? "Ask AI Curator for performers, JAV codes, or awards..."
      : "Ask AI Curator for sci-fi, awards, or 4K drops...",
    "aria-label": "Ask AI Curator",
  });
  let usePlaywright = true;
  let useTaste = Boolean(n.useTaste);
  let hideLibrary = false;
  const submitAiPrompt = (textOverride) => {
    const q = String(textOverride != null ? textOverride : aiInput.value).trim();
    if (!q) return;
    aiInput.value = q;
    useTaste = Boolean(n.useTaste);
    n.useTaste = useTaste;
    openAiCuratorModal(ctx, q, { usePlaywright, excludeInLibrary: hideLibrary, useTaste });
  };

  container.append(
    el("form", {
      class: "tmh-news-curator",
      onsubmit: (e) => {
        e.preventDefault();
        submitAiPrompt();
      },
    },
      el("div", { class: "tmh-news-curator__left" },
        el("span", { class: "tmh-news-curator__label", text: "✦ AI Curator:" }),
        aiInput,
        el("button", { type: "submit", class: "v6-btn v6-btn--sm v6-btn--primary", text: "Ask AI" }),
        el("button", {
          type: "button",
          class: "v6-btn v6-btn--sm",
          text: "Recommend Tonight",
          onclick: () => submitAiPrompt(tonightPrompt),
        })
      ),
      el("div", { class: "tmh-news-curator__right" },
        el("label", { class: "tmh-news-curator__check" },
          el("input", {
            type: "checkbox",
            checked: true,
            onchange: (e) => { usePlaywright = e.target.checked; },
          }),
          el("span", { text: "Use live web" })
        ),
        el("label", { class: "tmh-news-curator__check" },
          el("input", {
            type: "checkbox",
            checked: false,
            onchange: (e) => { hideLibrary = e.target.checked; },
          }),
          el("span", { text: "Hide in library" })
        ),
        el("label", { class: "tmh-news-curator__check tmh-news-curator__taste-toggle" },
          el("input", {
            type: "checkbox",
            checked: useTaste,
            "aria-label": "Personalize AI Curator with my taste",
            onchange: (e) => {
              useTaste = Boolean(e.target.checked);
              n.useTaste = useTaste;
            },
          }),
          el("span", { text: "Personalize with my taste" })
        ),
        el("div", { class: "tmh-news-curator__chips" },
          ...promptExamples.map((ex) => el("button", {
            type: "button",
            class: "tmh-news-chip",
            text: ex,
            onclick: () => submitAiPrompt(ex),
          }))
        )
      )
    )
  );

  if (n.error) {
    container.append(el("p", { class: "v6-panel__empty", text: n.error }));
  }

  if (n.loading && !n.articles.length && !n.picks.length) {
    container.append(el("p", { class: "v6-panel__note", text: "Loading editorial feed..." }));
    return;
  }

  const dedupeByTitle = (items) => {
    const out = [];
    const seen = new Set();
    for (const item of Array.isArray(items) ? items : []) {
      const key = String((item && item.title) || "").trim().toLowerCase();
      if (key) {
        if (seen.has(key)) continue;
        seen.add(key);
      }
      out.push(item);
    }
    return out;
  };

  const uniqueArticles = dedupeByTitle(n.articles);
  const uniquePicks = dedupeByTitle(n.picks);
  const articleIds = new Set(uniqueArticles.map((a) => a.id));
  const visiblePicks = activeType === "all"
    ? uniquePicks
    : uniquePicks.filter((p) => !p.article_id || articleIds.has(p.article_id));

  const featured = uniqueArticles[0] || null;
  const sideArticles = uniqueArticles.slice(1, 4);

  if (featured) {
    const heroPicks = n.picks.filter((p) => p.article_id === featured.id);
    const heroBackdrop = articleVisualCoverUrl(featured, heroPicks);
    const eyebrowText = [featured.badge_label || "Featured Brief", featured.source_name || "Editorial"]
      .filter(Boolean)
      .join(" · ");

    const sideRailNode = sideArticles.length
      ? el("div", { class: "tmh-news-side-stories", "aria-label": "Top stories" },
        ...sideArticles.map((art) => {
          const rel = n.picks.filter((p) => p.article_id === art.id);
          const thumbUrl = articleVisualCoverUrl(art, rel);
          const hasInLib = rel.some((p) => p.in_library);
          const statusLabel = rel.length
            ? libraryStatusMeta(hasInLib ? LIBRARY_STATES.IN : LIBRARY_STATES.NOT).label()
            : "BRIEF";
          const statusCls = hasInLib ? "tmh-news-badge--lib-in" : "tmh-news-badge--lib-not";
          return el("button", {
            type: "button",
            class: "tmh-news-side-card",
            onclick: () => openArticleReader(ctx, art, rel),
          },
            el("div", { class: "tmh-news-side-card__thumb" },
              thumbUrl
                ? el("img", {
                  src: thumbUrl,
                  alt: art.title || "Story",
                  loading: "lazy",
                  onerror: (e) => {
                    const img = e.currentTarget;
                    if (img && img.parentElement) img.replaceWith(posterFallbackNode(el, art, false));
                  },
                })
                : posterFallbackNode(el, art, false)
            ),
            el("div", { class: "tmh-news-side-card__body" },
              el("span", { class: "tmh-news-side-card__eyebrow", text: art.badge_label || "Critics Desk" }),
              el("h2", { class: "tmh-news-side-card__title", text: art.title }),
              el("div", { class: "tmh-news-side-card__foot" },
                el("span", { class: "tmh-news-side-card__meta", text: [art.source_name, art.published_at].filter(Boolean).join(" · ") }),
                el("span", { class: `tmh-news-badge ${statusCls}`, text: statusLabel })
              )
            )
          );
        })
      )
      : null;

    container.append(
      el("section", { class: "tmh-news-editorial-top" },
        el("article", { class: "tmh-news-hero-feature" },
          heroBackdrop
            ? el("img", {
              class: "tmh-news-hero-feature__bg",
              src: heroBackdrop,
              alt: featured.title || "Featured cinema",
              loading: "eager",
              onerror: (e) => { e.currentTarget.remove(); },
            })
            : null,
          el("div", { class: "tmh-news-hero-feature__scrim" }),
          el("div", { class: "tmh-news-hero-feature__content" },
            el("span", { class: "tmh-news-hero-feature__eyebrow", text: eyebrowText }),
            el("h1", { class: "tmh-news-hero-feature__title", text: featured.title }),
            el("p", { class: "tmh-news-hero-feature__sub", text: featured.summary || featured.subtitle || "" }),
            el("div", { class: "tmh-news-hero__actions" },
              el("button", {
                type: "button",
                class: "v6-btn v6-btn--primary",
                text: "Read Full Brief →",
                onclick: () => openArticleReader(ctx, featured, heroPicks),
              }),
              featured.source_url
                ? el("a", {
                  class: "tmh-news-hero-feature__link",
                  href: featured.source_url,
                  target: "_blank",
                  rel: "noopener noreferrer",
                  text: "Open reference guide",
                })
                : null
            )
          )
        ),
        sideRailNode
      )
    );
  }

  const activeSegment = isAdult ? (n.segment || "all") : "all";
  const articleFilterCounts = n.articleFilterCountsKey === `${n.category || "general"}|${n.q || ""}`
    ? (n.articleFilterCounts || {})
    : {};
  const segmentCounts = visiblePicks.reduce((counts, pick) => {
    const segment = pick.segment || "western";
    counts[segment] = (counts[segment] || 0) + 1;
    return counts;
  }, { western: 0, jav: 0 });
  const segmentPicks = activeSegment === "all"
    ? visiblePicks
    : visiblePicks.filter((pick) => (pick.segment || "western") === activeSegment);
  container.append(
    el("div", { class: "tmh-news-story-tabs", role: "group", "aria-label": "Editorial filter" },
      el("div", { class: "tmh-news-story-tabs__list" },
        ...filterTypes.map(([key, label, directoryScope]) => {
          const active = activeType === key;
          const count = directoryScope ? directoryCounts[directoryScope] : articleFilterCounts[key];
          return el("button", {
            type: "button",
            "data-news-filter-key": key,
            "aria-pressed": String(active),
            class: "tmh-news-story-tab" + (active ? " is-active" : ""),
            text: Number.isFinite(count) ? `${label} (${count})` : label,
            onclick: () => {
              n.type = key;
              if (key.startsWith("artists")) {
                const aState = ensureArtistsState(state);
                aState.q = "";
                aState.offset = 0;
                aState.loadedKey = "";
                const resultsHost = document.querySelector(".tmh-news-results");
                if (resultsHost) {
                  resultsHost.replaceChildren();
                  renderNewsResults(resultsHost, ctx);
                }
                loadArtistsDirectory(ctx, { reset: true });
              } else {
                loadNewsFeed(ctx, true);
              }
            },
          });
        })
      ),
      isAdult && !isArtistsTab
        ? el("div", { class: "tmh-news-pills", role: "group", "aria-label": "18+ release segment" },
          ...[["all", "All 18+", visiblePicks.length], ["western", "Western / Awards", segmentCounts.western], ["jav", "JAV & Fanza", segmentCounts.jav]].map(([segKey, segLabel, count]) => el("button", {
            type: "button",
            class: `tmh-news-pill${activeSegment === segKey ? " is-active" : ""}`,
            "aria-pressed": String(activeSegment === segKey),
            text: `${segLabel} (${count})`,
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
        : null
    )
  );

  if (isArtistsTab) {
    const artistsSlot = el("div", { class: "tmh-news-artists-slot" });
    artistsSlot.append(buildArtistsDirectorySection(ctx));
    container.append(artistsSlot);
    const aState = ensureArtistsState(state);
    if (!aState.items.length && !aState.loading && !aState.error) {
      loadArtistsDirectory(ctx, { reset: true });
    }
    return;
  }

  const activeFilterLabel = filterTypes.find(([key]) => key === activeType)?.[1] || "All stories";
  const activeArticleCount = Number.isFinite(articleFilterCounts[activeType])
    ? articleFilterCounts[activeType]
    : uniqueArticles.length;
  const shownPickCount = Math.min(segmentPicks.length, 18);
  const filterSummaryText = activeType === "all"
    ? `Showing ${activeArticleCount} ${activeArticleCount === 1 ? "story" : "stories"}; ${shownPickCount} of ${segmentPicks.length} available curated ${segmentPicks.length === 1 ? "pick" : "picks"} shown.`
    : `Showing ${activeArticleCount} ${activeArticleCount === 1 ? "story" : "stories"} in ${activeFilterLabel}; ${shownPickCount} of ${segmentPicks.length} available curated ${segmentPicks.length === 1 ? "pick" : "picks"} shown.`;
  if (n.loaded && !n.loading) {
    container.append(el("p", {
      class: "tmh-news-filter-summary",
      role: "status",
      "aria-live": "polite",
      "aria-atomic": "true",
      text: filterSummaryText,
    }));
  }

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

  const forYouSlot = el("div", { class: "tmh-news-foryou-slot" });
  const initialForYou = buildForYouSection(ctx);
  if (initialForYou) forYouSlot.append(initialForYou);
  const watchesSlot = el("div", { class: "tmh-news-watches-slot" });
  const initialWatches = buildWatchesSection(ctx);
  if (initialWatches) watchesSlot.append(initialWatches);
  container.append(forYouSlot, watchesSlot);

  if (segmentPicks.length) {
    container.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("div", {},
            el("h2", { class: "tmh-news-section__title", text: isAdult ? "Curated 18+ & awards picks" : "Curated & award-winning picks" }),
            el("p", { class: "tmh-news-section__note", text: `Cross-checked with your Library · Showing ${shownPickCount} of ${segmentPicks.length} available picks` })
          )
        ),
        el("div", { class: "tmh-news-poster-grid" },
          ...segmentPicks.slice(0, 18).map((pick) => buildPosterCard(el, pick, n.category, {
            openCatalogSearch,
            runDiscoveryQuery,
            onExplore: (p) => openAiCuratorModal(ctx, `List popular and most watched titles for ${p.title}`),
            showTaste: false,
          }))
        )
      )
    );
  }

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

  const remainingArticles = featured ? uniqueArticles.slice(4) : uniqueArticles;
  if (remainingArticles.length) {
    const syncText = n.lastSync ? formatSyncTime(n.lastSync.finished_at || n.lastSync.started_at) : "";
    container.append(
      el("section", { class: "tmh-news-section" },
        el("div", { class: "tmh-news-section__head" },
          el("h2", { class: "tmh-news-section__title", text: "More editorial briefs & hot news" }),
          syncText ? el("p", { class: "tmh-news-section__note", text: `Updated ${syncText}` }) : null
        ),
        el("div", { class: "tmh-news-articles-grid" },
          ...remainingArticles.map((art) => {
            const rel = n.picks.filter((p) => p.article_id === art.id);
            const cardCover = articleVisualCoverUrl(art, rel);
            return el("article", { class: "tmh-news-card" },
              el("div", {},
                el("div", { class: "tmh-news-card__cover" },
                  cardCover
                    ? el("img", {
                      src: cardCover,
                      alt: art.title || "Editorial brief",
                      loading: "lazy",
                      onerror: (e) => {
                        const img = e.currentTarget;
                        if (img && img.parentElement) img.replaceWith(posterFallbackNode(el, art, false));
                      },
                    })
                    : posterFallbackNode(el, art, false)
                ),
                el("div", { class: "tmh-news-card__meta" },
                  el("span", { class: "tmh-news-badge", text: art.badge_label || "Editorial" }),
                  art.content_label ? el("span", { class: "tmh-news-content-label", text: art.content_label }) : null,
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
          el("h2", { class: "tmh-news-section__title", text: "Configured reference sources" }),
          el("p", { class: "tmh-news-section__note", text: "This registry includes references and catalogs; feeder health above lists sources actually checked by the latest refresh." })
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
    if (!resetNewsCategory(state, cat)) return;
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
      text: "General Cinema",
      onclick: () => switchCategory("general"),
    }),
    el("button", {
      type: "button",
      role: "tab",
      tabindex: isAdult ? "0" : "-1",
      "aria-selected": String(isAdult),
      class: "tmh-news-cat" + (isAdult ? " is-active" : ""),
      text: "Adults 18+",
      onclick: () => switchCategory("adult"),
    })
  );

  const picksCount = Array.isArray(n.picks) ? n.picks.length : 0;
  const syncText = n.lastSync ? formatSyncTime(n.lastSync.finished_at || n.lastSync.started_at) : "";
  const mastheadMeta = [
    formatMastheadDate(),
    picksCount ? `${picksCount} CURATED PICKS` : "",
    syncText ? `UPDATED ${syncText.toUpperCase()}` : "",
  ].filter(Boolean).join(" · ");

  const masthead = el("div", { class: "tmh-news-masthead" },
    tabBar,
    el("div", { class: "tmh-news-controls" },
      mastheadMeta ? el("span", { class: "tmh-news-masthead__meta", text: mastheadMeta }) : null,
      el("span", {
        class: "tmh-news-masthead__meta tmh-news-daily-refresh-status",
        "aria-live": "polite",
        text: dailyRefreshLabel(n.dailyRefresh || {}),
        hidden: !dailyRefreshLabel(n.dailyRefresh || {}),
      }),
      el("input", {
        type: "search",
        class: "tmh-news-search",
        placeholder: "Filter articles...",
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
        text: "Manage sources",
        onclick: () => openSourceStorageDashboard(ctx),
      }),
      el("button", {
        type: "button",
        class: "v6-btn v6-btn--sm",
        text: "Refresh",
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
