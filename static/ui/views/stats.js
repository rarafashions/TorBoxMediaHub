/* TorBox Media Hub - module: views/stats.js (dipisah dari home.js) */
import { statTile } from "../components/card.js";
import { api, jsonBody, toast } from "../core/api.js";
import { computedCounts, isEpisodeItem } from "../core/catalog.js";
import { CATEGORY_ORDER } from "../core/constants.js";
import { ICON, el, progressBar } from "../core/dom.js";
import { catLabel, numberLabel, pct, truthyFlag } from "../core/format.js";
import { viewHead } from "../core/router.js";
import { state } from "../core/state.js";
import { loadAll } from "../core/store.js";
import { runTask } from "../core/tasks.js";
/* ------------------------------- Stats -------------------------------- */

  function coverageItem(value, label) {
    return el(
      "div",
      { class: "coverage__item" },
      el("span", { class: "coverage__value", text: String(value) }),
      el("span", { class: "coverage__label", text: label })
    );
  }

function renderStats() {
    const counts = computedCounts();
    const items = state.items;
    const catCounts = {};
    let seriesCount = 0;
    for (const it of items) {
      const cat = it.content_category || "uncategorized";
      catCounts[cat] = (catCounts[cat] || 0) + 1;
      if (isEpisodeItem(it)) seriesCount += 1;
    }
    const maxCat = Math.max(1, ...Object.values(catCounts));

    const bars = el("div", { class: "bars" });
    for (const cat of CATEGORY_ORDER) {
      const n = catCounts[cat] || 0;
      if (!n) continue;
      bars.append(
        el(
          "div",
          {},
          el(
            "div",
            { class: "bar-meta" },
            el("span", { text: catLabel(cat) }),
            el("span", { class: "bar-meta__value", text: `${numberLabel(n)} · ${Math.round(pct(n, items.length))}%` })
          ),
          progressBar(pct(n, maxCat))
        )
      );
    }
    if (!bars.childElementCount) bars.append(el("p", { class: "panel__empty", text: "Belum ada data kategori." }));

    const stats = state.stats || {};
    const env = state.env || {};
    const total = Math.max(1, counts.total);

    const classification = [
      ["terklasifikasi otomatis", stats.classification_classified_count || 0, "ok"],
      ["diklasifikasikan manual", stats.classification_manual_count || 0, "completed"],
      ["perlu tinjauan", stats.classification_needs_review_count || 0, "queued"],
      ["belum tercatat", stats.classification_pending_count || 0, "idle"],
    ];

    const actions = [
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${ICON.refresh}<span>Segarkan data</span>`,
        onclick: () => loadAll(),
      }),
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${ICON.download}<span>Backup database</span>`,
        onclick: async (ev) => {
          const btn = ev.currentTarget;
          btn.disabled = true;
          try {
            const data = await api("/api/db/backup", jsonBody({}));
            toast(`Backup dibuat: ${data.backup_file || "ok"}`, "ok");
          } catch (err) {
            toast(err.message, "error");
          } finally {
            btn.disabled = false;
          }
        },
      }),
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${ICON.spark}<span>Klasifikasi ulang</span>`,
        onclick: () => runTask("classify", "Klasifikasi ulang"),
      }),
    ];

    const wrap = el(
      "section",
      { class: "view" },
      viewHead("Statistik", `${numberLabel(counts.total)} item · ${truthyFlag(env.is_headless) ? "headless" : "desktop"}`, actions),
      el(
        "div",
        { class: "stat-strip" },
        statTile(numberLabel(counts.total), "Total item", `${numberLabel(seriesCount)} baris serial`),
        statTile(numberLabel(counts.cloud), "TorBox Cloud", `${Math.round(pct(counts.cloud, total))}% katalog`),
        statTile(numberLabel(counts.local), "Lokal", `${Math.round(pct(counts.local, total))}% katalog`),
        statTile(numberLabel(counts.watched), "Ditonton", `${Math.round(pct(counts.watched, total))}% katalog`),
        statTile(numberLabel(state.playlists.length), "Playlist", `${numberLabel(stats.assigned_to_playlist_count || 0)} item terdaftar`),
        statTile(`${Number(stats.db_size_kb || 0).toFixed(0)} KB`, "Ukuran DB", "SQLite + WAL")
      ),
      el(
        "div",
        { class: "stats-wrap" },
        el(
          "div",
          { class: "panel" },
          el("div", { class: "panel__head" }, el("h2", { class: "panel__title", text: "Distribusi kategori" })),
          el("div", { class: "panel__body" }, bars)
        ),
        el(
          "div",
          { class: "panel" },
          el("div", { class: "panel__head" }, el("h2", { class: "panel__title", text: "Kelengkapan data" })),
          el(
            "div",
            { class: "panel__body" },
            el(
              "div",
              { class: "coverage" },
              coverageItem(`${Math.round(pct(counts.poster, total))}%`, "Cover tersedia"),
              coverageItem(
                `${Math.round(pct(counts.subEligible, Math.max(1, counts.subEligibleTotal)))}%`,
                "Subtitle non-adult"
              ),
              coverageItem(`${Math.round(pct(counts.watched, total))}%`, "Ditonton"),
              coverageItem(`${numberLabel(counts.total - counts.poster)}`, "Tanpa cover"),
              coverageItem(`${numberLabel(counts.subEligibleTotal - counts.subEligible)}`, "Tanpa subtitle"),
              coverageItem(`${numberLabel(stats.available_for_playlist_count || 0)}`, "Siap playlist")
            ),
            el("p", {
              class: "panel__note",
              text:
                "Cover = judul yang cocok dengan provider metadata. Persentase subtitle hanya menghitung item yang memang dicari subtitle-nya (" +
                numberLabel(counts.subEligibleTotal) +
                " item; konten Indo dan English adult dikecualikan).",
            })
          )
        ),
        el(
          "div",
          { class: "panel" },
          el("div", { class: "panel__head" }, el("h2", { class: "panel__title", text: "Status klasifikasi" })),
          el(
            "div",
            { class: "panel__body" },
            el(
              "div",
              { class: "rowlist" },
              ...classification.map(([label, value, kind]) =>
                el(
                  "div",
                  { class: "row" },
                  el("span", { class: "row__main" }, el("span", { class: "row__title", text: label })),
                  el("span", { class: "pill pill--" + kind, text: numberLabel(value) })
                )
              )
            ),
            el("p", {
              class: "panel__note",
              text:
                "“Belum tercatat” berarti jalur impor/enrich menyimpan kategori tanpa verdict klasifikasi. Tombol Klasifikasi ulang mencatat verdict untuk semua baris itu dan hanya memindahkan kategori bila buktinya cukup.",
            })
          )
        ),
        el(
          "div",
          { class: "panel" },
          el("div", { class: "panel__head" }, el("h2", { class: "panel__title", text: "Lingkungan" })),
          el(
            "div",
            { class: "panel__body" },
            el(
              "div",
              { class: "rowlist" },
              ...[
                ["Platform", `${env.os_platform || "?"} · ${env.arch || "?"}`],
                ["Python", env.python_version || "?"],
                ["ffmpeg / ffprobe", `${env.ffmpeg_available ? "ada" : "tidak ada"} / ${env.ffprobe_available ? "ada" : "tidak ada"}`],
                ["mpv", env.mpv_available ? "terdeteksi" : "tidak terdeteksi"],
                ["Server", `${env.host || "?"}:${env.port || "?"}`],
                ["LAN", env.lan_url || "—"],
                ["Versi aplikasi", state.version || "?"],
              ].map(([label, value]) =>
                el(
                  "div",
                  { class: "row" },
                  el("span", { class: "row__main" }, el("span", { class: "row__title", text: label })),
                  el("span", { class: "row__sub", style: "margin:0;white-space:normal", text: String(value) })
                )
              )
            )
          )
        )
      )
    );
    return wrap;
  }
export { coverageItem, renderStats };