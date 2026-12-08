/* TorBox Media Hub - module: views/detail.js (dipisah dari home.js) */
import { categorySelect, field, textInput } from "../components/controls.js";
import { api, jsonBody, toast } from "../core/api.js";
import { entryStar, episodeLabel, episodeOrder, groupSeries, posterUrl, provenanceLabel, qualityLabel, readItem, seasonNumbers, subtitleBadgeText, subtitleLanguagesForItem } from "../core/catalog.js";
import { CATEGORY_LABEL, CATEGORY_ORDER } from "../core/constants.js";
import { $, ICON, el, pill, progressBar } from "../core/dom.js";
import { bytesLabel, catLabel, dateLabel, initials, normalizeProgress, numberLabel, runtimeLabel, truthyFlag } from "../core/format.js";
import { confirmDialog, openModal } from "../core/modal.js";
import { playItem, playSeries } from "../core/playback.js";
import { render } from "../core/router.js";
import { state } from "../core/state.js";
import { loadAll, refreshPlaylists } from "../core/store.js";
import { runTask, waitForTask } from "../core/tasks.js";
import { openCreatePlaylistModal } from "./playlists.js";
function refreshMediaAfterCuration(itemId) {
    return loadAll({ silent: true }).then(() => {
      closeDetail();
      const fresh = readItem(itemId);
      if (fresh) openDetail(fresh);
    });
  }

function openEditMetadataSheet(item) {
    const title = textInput(item.title || "");
    const seriesTitle = textInput(item.series_title || "");
    const category = categorySelect(item.content_category);
    const season = textInput(item.season_num || "", { type: "number", min: "0" });
    const episode = textInput(item.episode_num || "", { type: "number", min: "0" });
    const code = textInput(item.code_id || "");
    const year = textInput(item.year || "", { type: "number", min: "0" });
    const runtime = textInput(item.runtime || "", { type: "number", min: "0" });
    const studio = textInput(item.studio || "");
    const plot = el("textarea", { class: "input", rows: "3", value: item.plot || "" });

    const save = el("button", { class: "btn btn--primary", type: "button", text: "Simpan metadata" });
    const modal = openModal({
      title: "Edit metadata",
      subtitle: item.file_name || "",
      wide: true,
      body: el(
        "div",
        { class: "curate-grid" },
        field("Judul", title),
        field("Serial", seriesTitle),
        field("Kategori", category),
        field("Season", season),
        field("Episode", episode),
        field("Kode", code),
        field("Tahun", year),
        field("Durasi (menit)", runtime),
        field("Studio", studio),
        el("div", { class: "curate-grid__full" }, field("Sinopsis", plot))
      ),
      footer: el(
        "div",
        { class: "curate-actions" },
        el("button", { class: "btn btn--ghost", type: "button", text: "Batal", onclick: () => modal.close() }),
        save
      ),
    });

    save.addEventListener("click", async () => {
      save.disabled = true;
      save.textContent = "Menyimpan...";
      try {
        await api(
          `/api/media/${item.id}/manual`,
          jsonBody({
            title: title.value,
            series_title: seriesTitle.value,
            content_category: category.value,
            season_num: season.value,
            episode_num: episode.value,
            code_id: code.value,
            year: year.value,
            runtime: runtime.value,
            studio: studio.value,
            plot: plot.value,
          })
        );
        modal.close();
        toast("Metadata disimpan", "ok");
        await refreshMediaAfterCuration(item.id);
      } catch (err) {
        toast(err.message, "error");
        save.disabled = false;
        save.textContent = "Simpan metadata";
      }
    });
  }

function openClassificationSheet(item) {
    const normalized = textInput(item.title || "");
    const category = categorySelect(item.content_category);
    const lock = el("input", { type: "checkbox", checked: true, "aria-label": "Kunci klasifikasi" });
    const previewBox = el("div", { class: "classification-preview" });

    const previewBtn = el("button", {
      class: "btn btn--ghost",
      type: "button",
      html: `${ICON.spark}<span>Pratinjau</span>`,
    });
    const applyBtn = el("button", { class: "btn btn--primary", type: "button", text: "Simpan klasifikasi" });

    const modal = openModal({
      title: "Klasifikasi manual",
      subtitle: item.title || "",
      wide: true,
      body: el(
        "div",
        { class: "curate-grid" },
        field("Judul ternormalisasi", normalized),
        field("Kategori", category),
        el(
          "label",
          { class: "field field--inline" },
          lock,
          el("span", { class: "field__label", text: "Kunci klasifikasi (jangan ditimpa otomatis)" })
        ),
        el("div", { class: "curate-grid__full" }, previewBox)
      ),
      footer: el("div", { class: "curate-actions" }, previewBtn, applyBtn),
    });

    previewBtn.addEventListener("click", async () => {
      previewBtn.disabled = true;
      previewBox.replaceChildren(el("p", { class: "search-panel__note", text: "Menjalankan klasifikasi..." }));
      try {
        const data = await api(
          `/api/media/${item.id}/classification/preview`,
          jsonBody({ normalized_title: normalized.value })
        );
        const result = data.result || {};
        const detected = result.detected_category || "needs_review";
        const confidence = result.category_confidence != null ? Number(result.category_confidence) : null;
        const warnings = Array.isArray(result.warnings) ? result.warnings : [];
        const signals = Array.isArray(result.signals) ? result.signals : [];
        previewBox.replaceChildren(
          el("p", {
            class: "classification-preview__title",
            text: `Rekomendasi: ${CATEGORY_LABEL[detected] || "Needs Review"}${confidence != null ? ` (${Math.round(confidence * 100)}% yakin)` : ""}`,
          }),
          el("p", { class: "search-panel__note", text: signals.length ? `Sinyal: ${signals.join(", ")}` : "Tidak ada sinyal kuat." }),
          el("p", { class: "search-panel__note", text: warnings.length ? `Peringatan: ${warnings.join("; ")}` : "Tanpa peringatan." })
        );
        if (result.detected_category && CATEGORY_ORDER.includes(result.detected_category)) {
          category.value = result.detected_category;
        }
      } catch (err) {
        previewBox.replaceChildren(el("p", { class: "search-panel__note", text: `Gagal pratinjau: ${err.message}` }));
      } finally {
        previewBtn.disabled = false;
      }
    });

    applyBtn.addEventListener("click", async () => {
      applyBtn.disabled = true;
      applyBtn.textContent = "Menyimpan...";
      try {
        await api(
          `/api/media/${item.id}/classification/apply`,
          jsonBody({
            category: category.value,
            normalized_title: normalized.value,
            lock: lock.checked,
            note: "Manual confirmation from v2 Discovery",
          })
        );
        modal.close();
        toast(`Kategori disimpan: ${catLabel(category.value)}`, "ok");
        await refreshMediaAfterCuration(item.id);
      } catch (err) {
        toast(err.message, "error");
        applyBtn.disabled = false;
        applyBtn.textContent = "Simpan klasifikasi";
      }
    });
  }

function openPosterSheet(item) {
    const status = item.poster_status || (item.has_poster ? "found" : "not_checked");
    const input = textInput(item.poster_is_manual ? item.poster_url || "" : "", {
      placeholder: "https://.../poster.jpg",
    });
    const save = el("button", { class: "btn btn--primary", type: "button", text: "Simpan poster" });
    const automatic = item.poster_is_manual
      ? el("button", { class: "btn btn--ghost", type: "button", text: "Kembali ke poster otomatis" })
      : null;
    const retry = el("button", { class: "btn btn--ghost", type: "button", text: "Coba poster provider" });

    const modal = openModal({
      title: "Poster",
      subtitle: `Status: ${String(status).replace(/_/g, " ")}${item.poster_is_manual ? " · manual" : ""}`,
      body: el(
        "div",
        { class: "curate-grid" },
        el("div", { class: "curate-grid__full" }, field("URL poster manual", input)),
        el("p", {
          class: "search-panel__note",
          text: "Gambar diunduh dan divalidasi dulu; poster manual tidak akan ditimpa oleh pencarian otomatis.",
        })
      ),
      footer: el(
        "div",
        { class: "curate-actions" },
        automatic,
        retry,
        save
      ),
    });

    save.addEventListener("click", async () => {
      const url = input.value.trim();
      if (!url) {
        toast("Tempel URL gambar poster dulu.", "error");
        return;
      }
      save.disabled = true;
      save.textContent = "Mengunduh...";
      try {
        await api(`/api/media/${item.id}/poster/manual`, jsonBody({ poster_url: url }));
        modal.close();
        toast("Poster manual disimpan dan dikunci", "ok");
        await refreshMediaAfterCuration(item.id);
      } catch (err) {
        toast(err.message, "error");
        save.disabled = false;
        save.textContent = "Simpan poster";
      }
    });

    if (automatic) {
      automatic.addEventListener("click", async () => {
        automatic.disabled = true;
        try {
          await api(`/api/media/${item.id}/poster/automatic`, jsonBody({}));
          modal.close();
          toast("Poster otomatis dipulihkan", "ok");
          await refreshMediaAfterCuration(item.id);
        } catch (err) {
          toast(err.message, "error");
          automatic.disabled = false;
        }
      });
    }

    retry.addEventListener("click", async () => {
      retry.disabled = true;
      try {
        await api(`/api/media/${item.id}/poster/retry`, jsonBody({}));
        modal.close();
        toast("Pencarian poster dijalankan", "ok");
        await refreshMediaAfterCuration(item.id);
      } catch (err) {
        toast(err.message, "error");
        retry.disabled = false;
      }
    });
  }

async function deletePhysicalItem(item) {
    const where = item.source_type === "cloud" ? "TorBox Cloud" : "disk lokal";
    const target = item.file_path || item.file_name || "";
    const ok = await confirmDialog({
      title: "Hapus file permanen",
      message: `Hapus "${item.title || item.file_name}" dari ${where}?\n\nTarget: ${target}\n\nFile sumber dan entri Library/playlist akan dihapus. Identitas serta metadata akan disimpan sebagai riwayat agar Discovery dan Roxxy dapat menandai judul ini sebagai pernah diunduh. Tindakan ini tidak bisa dibatalkan.`,
      confirmLabel: "Hapus permanen",
      danger: true,
    });
    if (!ok) return;
    try {
      const data = await api(
        `/api/media/${item.id}/delete-physical`,
        jsonBody({ delete_local: true, delete_remote: true })
      );
      closeDetail();
      toast(data.message || `"${item.title || item.file_name}" dihapus permanen`, "ok");
      await loadAll({ silent: true });
    } catch (err) {
      toast(err.message, "error");
    }
  }

/* ------------------------------- Detail -------------------------------- */

  function fact(label, value, isNode) {
    if (!value && value !== 0) return null;
    return el(
      "div",
      { class: "fact" },
      el("span", { class: "fact__label", text: label }),
      isNode ? value : el("span", { class: "fact__value", text: String(value) })
    );
  }

function buildStars(item) {
    const row = el("div", { class: "stars", role: "group", "aria-label": "Rating" });
    const current = Number(item.rating_star || 0);
    for (let i = 1; i <= 5; i++) {
      const star = el("button", {
        class: "stars__star" + (i <= current ? " is-on" : ""),
        type: "button",
        "aria-label": `${i} bintang`,
        text: "★",
        onclick: async () => {
          try {
            await api(`/api/media/${item.id}/rating`, jsonBody({ rating_star: i }));
            item.rating_star = i;
            [...row.children].forEach((c, idx) => c.classList.toggle("is-on", idx < i));
            toast(`Rating ${i} bintang disimpan`, "ok");
          } catch (err) {
            toast(err.message, "error");
          }
        },
      });
      row.append(star);
    }
    return row;
  }

function closeDetail() {
    const panels = document.querySelectorAll(".detail");
    const panel = panels[panels.length - 1];
    if (!panel) return;
    panel.remove();
    if (!document.querySelector(".detail")) document.body.style.overflow = "";
    if (panel.classList.contains("detail--single")) {
      state.detailId = null;
      if (String(location.hash).startsWith("#media-")) {
        history.replaceState(null, "", `#/${state.view}`);
      }
    }
    render();
  }

function playlistsForItem(itemId) {
    return state.playlists.filter((pl) =>
      (Array.isArray(pl.items) ? pl.items : []).some((it) => Number(it.id) === Number(itemId))
    );
  }

async function openWebPlayerModal(item) {
    if (!item || !item.id) return;
    let streamInfo;
    try {
      streamInfo = await api(`/api/media/${item.id}/web-stream-url`);
    } catch (err) {
      toast(err.message || "Gagal memuat stream browser.", "error");
      return;
    }
    const video = el("video", {
      controls: true,
      autoplay: true,
      playsinline: true,
      style: "width:100%;max-height:70vh;background:#000;border-radius:10px;",
      src: streamInfo.url,
    });
    const tracks = Array.isArray(streamInfo.subtitles) ? streamInfo.subtitles : [];
    tracks.forEach((tr, idx) => {
      video.append(
        el("track", {
          kind: "subtitles",
          srclang: tr.language,
          label: tr.label || tr.language.toUpperCase(),
          src: tr.vtt_url,
          default: idx === 0,
        })
      );
    });
    const statusNote = el("p", {
      class: "search-panel__note",
      text: "Jika video tidak muncul atau tanpa suara (mis. MKV/HEVC/AC3), gunakan tombol Putar untuk VLC/MPV.",
    });
    const resumeSec = Number(streamInfo.watch_position_sec || 0);
    if (resumeSec > 5) {
      video.addEventListener("loadedmetadata", () => {
        if (video.duration && resumeSec < video.duration - 10) {
          video.currentTime = resumeSec;
        }
      }, { once: true });
    }
    let lastSavedAt = 0;
    const saveProgress = (force) => {
      const pos = Math.floor(video.currentTime || 0);
      const dur = Math.floor(video.duration || 0);
      if (!force && Date.now() - lastSavedAt < 10000) return;
      lastSavedAt = Date.now();
      api(`/api/media/${item.id}/progress`, jsonBody({ position_sec: pos, duration_sec: dur }))
        .then((res) => {
          if (res && typeof res.watch_position_sec === "number") {
            item.watch_position_sec = res.watch_position_sec;
            item.watch_duration_sec = res.watch_duration_sec;
            if (res.is_watched) item.is_watched = 1;
          }
        })
        .catch(() => {});
    };
    video.addEventListener("timeupdate", () => saveProgress(false));
    video.addEventListener("pause", () => saveProgress(true));
    video.addEventListener("ended", () => saveProgress(true));
    video.addEventListener("error", () => {
      statusNote.textContent = "Browser tidak mendukung format/codec video ini. Gunakan tombol Putar untuk VLC atau MPV.";
    });
    openModal({
      title: item.title || item.file_name || "Pemutar Browser",
      subtitle: resumeSec > 5 ? `Melanjutkan dari ${Math.floor(resumeSec / 60)}m ${resumeSec % 60}d` : "Pemutar HTML5",
      wide: true,
      body: el("div", { class: "sheet__section" }, video, statusNote),
      onClose: () => {
        saveProgress(true);
        video.pause();
        video.removeAttribute("src");
        video.load();
      },
    });
  }

function openDetail(idOrItem, options) {
    const item = idOrItem && typeof idOrItem === "object" ? idOrItem : readItem(idOrItem);
    if (!item) return;
    const opts = options || {};
    state.detailId = Number(item.id);

    const poster = item.has_poster
      ? el("img", { class: "detail__poster", alt: "", src: posterUrl(item) })
      : el("div", { class: "detail__poster card__fallback", text: initials(item.title || item.file_name) });

    const metaRow = el("div", { class: "detail__meta" });
    [item.year, runtimeLabel(item.runtime), qualityLabel(item), catLabel(item.content_category), bytesLabel(item.file_size), dateLabel(item.updated_at)]
      .filter(Boolean)
      .forEach((t, i) => {
        if (i > 0) metaRow.append(el("span", { class: "dot", text: "·" }));
        metaRow.append(el("span", { text: t }));
      });

    const tags = [];
    if (Array.isArray(item.genres) && item.genres.length) tags.push(...item.genres.slice(0, 10));
    if (Array.isArray(item.actresses) && item.actresses.length) {
      tags.push(...item.actresses.slice(0, 8).map((a) => String(a)));
    }

    const isWatched = () => truthyFlag(item.is_watched);
    const watchedBtn = el("button", {
      class: "btn btn--ghost",
      type: "button",
      html: `${isWatched() ? ICON.check : ICON.plus}<span>${isWatched() ? "Sudah Ditonton" : "Tandai Ditonton"}</span>`,
      onclick: async (ev) => {
        const btn = ev.currentTarget;
        const next = isWatched() ? 0 : 1;
        btn.disabled = true;
        try {
          await api(`/api/media/${item.id}/watched`, jsonBody({ is_watched: next }));
          item.is_watched = next;
          btn.innerHTML = `${next ? ICON.check : ICON.plus}<span>${next ? "Sudah Ditonton" : "Tandai Ditonton"}</span>`;
          btn.classList.toggle("is-on", Boolean(next));
          toast(next ? "Ditandai sudah ditonton" : "Ditandai belum ditonton", "ok");
        } catch (err) {
          toast(err.message, "error");
        } finally {
          btn.disabled = false;
        }
      },
    });
    watchedBtn.classList.toggle("is-on", isWatched());

    const chipsHost = el("div", { class: "detail__playlists" });
    const addHost = el("div", { class: "detail__extra" });
    const curationHost = el(
      "div",
      { class: "detail__extra detail__extra--curation" },
      el("span", { class: "detail__extra-label", text: "Kurasi" }),
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${ICON.list}<span>Edit metadata</span>`,
        onclick: () => openEditMetadataSheet(item),
      }),
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${ICON.spark}<span>Klasifikasi</span>`,
        onclick: () => openClassificationSheet(item),
      }),
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${ICON.film}<span>Poster</span>`,
        onclick: () => openPosterSheet(item),
      }),
      el("span", { style: "flex:1 1 auto" }),
      el("button", {
        class: "btn btn--danger btn--sm",
        type: "button",
        html: `${ICON.trash}<span>Hapus fisik</span>`,
        onclick: () => deletePhysicalItem(item),
      })
    );

    function paintPlaylistSection() {
      const mine = playlistsForItem(item.id);
      chipsHost.replaceChildren(
        ...mine.map((pl) =>
          el(
            "span",
            { class: "pl-chip" },
            el("span", { text: pl.name || "Playlist" }),
            el("button", {
              class: "pl-chip__x",
              type: "button",
              "aria-label": `Hapus dari ${pl.name}`,
              text: "×",
              onclick: async (ev) => {
                ev.currentTarget.disabled = true;
                try {
                  await api(`/api/playlists/${pl.id}/items/${item.id}`, { method: "DELETE" });
                  await refreshPlaylists();
                  paintPlaylistSection();
                  toast(`Dihapus dari "${pl.name}"`, "ok");
                } catch (err) {
                  toast(err.message, "error");
                }
              },
            })
          )
        )
      );

      const available = state.playlists.filter((pl) => !mine.some((m) => Number(m.id) === Number(pl.id)));
      let selectEl = null;
      if (available.length) {
        selectEl = el("select", { class: "select", "aria-label": "Pilih playlist tujuan" });
        for (const pl of available) {
          selectEl.append(el("option", { value: String(pl.id), text: pl.name || "Playlist" }));
        }
      }

      addHost.replaceChildren(
        el("span", { class: "detail__extra-label", text: "Tambah ke playlist" }),
        selectEl || el("span", { class: "muted", style: "font-size:12px", text: state.playlists.length ? "Sudah ada di semua playlist" : "Belum ada playlist" }),
        available.length
          ? el("button", {
              class: "btn btn--ghost btn--sm",
              type: "button",
              html: `${ICON.plus}<span>Tambah</span>`,
              onclick: async (ev) => {
                const btn = ev.currentTarget;
                btn.disabled = true;
                try {
                  await api(`/api/playlists/${selectEl.value}/items`, jsonBody({ media_ids: [item.id] }));
                  await waitForTask();
                  await refreshPlaylists();
                  paintPlaylistSection();
                  toast("Ditambahkan ke playlist", "ok");
                } catch (err) {
                  toast(err.message, "error");
                } finally {
                  btn.disabled = false;
                }
              },
            })
          : null,
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.list}<span>Playlist baru</span>`,
          onclick: () => openCreatePlaylistModal([item.id]),
        })
      );
    }

    function subtitleAction(language, label) {
      return el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        text: label,
        onclick: async (ev) => {
          const btn = ev.currentTarget;
          btn.disabled = true;
          const original = btn.textContent;
          btn.textContent = "Mencari...";
          try {
            const data = await api(`/api/media/${item.id}/subtitle/${language}`, jsonBody({}));
            item.has_subtitle = 1;
            item.subtitle_lang = language;
            const subtitleLanguages = new Set(subtitleLanguagesForItem(item));
            subtitleLanguages.add(language);
            item.subtitle_languages = ["en", "id"].filter((lang) => subtitleLanguages.has(lang));
            item.subtitle_tracks = item.subtitle_languages.map((lang) => ({ language: lang }));
            const subtitleBadge = document.querySelector(".detail__subtitle-badge");
            if (subtitleBadge) {
              subtitleBadge.textContent = subtitleBadgeText(item);
              subtitleBadge.classList.toggle("pill--ok", item.subtitle_languages.length > 0);
              subtitleBadge.classList.toggle("pill--idle", item.subtitle_languages.length === 0);
            }
            btn.textContent = data && data.already_available ? `${label} ✓` : `${label} siap`;
            toast(
              data && data.already_available
                ? `Subtitle ${language.toUpperCase()} sudah tersedia`
                : `Subtitle ${language.toUpperCase()} diunduh`,
              "ok"
            );
          } catch (err) {
            btn.textContent = original;
            btn.disabled = false;
            toast(err.message, "error");
          }
        },
      });
    }

    const AUDIT_STATUS_LABEL = {
      healthy: "Sehat",
      warning: "Perlu dicek",
      invalid: "Bermasalah",
      not_applicable: "Embedded",
      not_available: "Belum ada subtitle",
    };

    const subtitleAuditHost = el("div", { class: "detail__audit" });

    function paintAuditResult(result) {
      if (!result) {
        subtitleAuditHost.replaceChildren(
          el("p", { class: "detail__audit-line", text: "Hasil audit tidak tersedia." })
        );
        return;
      }
      const tracks = Array.isArray(result.tracks) ? result.tracks : [];
      const nodes = [
        el(
          "p",
          { class: "detail__audit-line" },
          el("strong", { text: `Audit: ${AUDIT_STATUS_LABEL[result.status] || result.status || "-"}` }),
          el("span", { text: ` · ${numberLabel(tracks.length)} track` })
        ),
      ];
      for (const track of tracks) {
        const language = String(track.language || "?").toUpperCase();
        const source = track.source === "embedded" ? "embedded" : "file";
        const status = AUDIT_STATUS_LABEL[track.status] || track.status || "-";
        const issues = Array.isArray(track.issues) && track.issues.length ? ` · ${numberLabel(track.issues.length)} catatan` : "";
        nodes.push(el("p", { class: "detail__audit-line", text: `${language} · ${source} · ${status}${issues}` }));
      }
      subtitleAuditHost.replaceChildren(...nodes);
    }

    const auditBtn = el("button", {
      class: "btn btn--ghost btn--sm",
      type: "button",
      html: `${ICON.activity}<span>Audit subtitle</span>`,
      title: "Periksa berkas subtitle item ini tanpa mengubah data",
      onclick: async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        btn.innerHTML = `${ICON.refresh}<span>Mengaudit...</span>`;
        try {
          const data = await api("/api/subtitle-quality/audit", jsonBody({ media_ids: [item.id] }));
          paintAuditResult((data.results || [])[0]);
        } catch (err) {
          toast(err.message, "error");
        } finally {
          btn.disabled = false;
          btn.innerHTML = `${ICON.activity}<span>Audit subtitle</span>`;
        }
      },
    });

    const enriching = el("button", {
      class: "btn btn--ghost btn--sm",
      type: "button",
      html: `${ICON.spark}<span>Enrich ulang</span>`,
      onclick: async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        btn.innerHTML = `${ICON.refresh}<span>Mengambil metadata...</span>`;
        try {
          await api(`/api/media/${item.id}/enrich`, jsonBody({}));
          await loadAll({ silent: true });
          const fresh = readItem(item.id);
          if (fresh) {
            closeDetail();
            openDetail(fresh, { push: "replace" });
          }
          toast("Metadata diperbarui", "ok");
        } catch (err) {
          toast(err.message, "error");
          btn.disabled = false;
          btn.innerHTML = `${ICON.spark}<span>Enrich ulang</span>`;
        }
      },
    });

    const posterBtn = !item.has_poster
      ? el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.refresh}<span>Coba poster</span>`,
          onclick: async (ev) => {
            const btn = ev.currentTarget;
            btn.disabled = true;
            try {
              await api(`/api/media/${item.id}/poster/retry`, jsonBody({}));
              toast("Pencarian poster dijalankan", "ok");
            } catch (err) {
              toast(err.message, "error");
            } finally {
              btn.disabled = false;
            }
          },
        })
      : null;

    const timelineList = el("div", { class: "rowlist" }, el("p", { class: "panel__empty", text: "Memuat riwayat proses…" }));
    const timelinePanel = el("div", { class: "panel", style: "margin-top:14px" },
      el("div", { class: "panel__head" },
        el("h2", { class: "panel__title", text: "Riwayat Proses" }),
        el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Segarkan", onclick: refreshProcessTimeline })
      ),
      el("div", { class: "panel__body" }, timelineList)
    );

    async function retryProcessStage(stage, language) {
      try {
        if (stage === "metadata") {
          await api(`/api/media/${item.id}/enrich`, jsonBody({}));
          await loadAll({ silent: true });
        } else if (stage === "cover") {
          await api(`/api/media/${item.id}/poster/retry`, jsonBody({}));
        } else if (stage === "subtitle") {
          if (!language) throw new Error("Bahasa subtitle tidak tercatat; pilih Cari subtitle EN atau ID di atas.");
          await api(`/api/media/${item.id}/subtitle/${language}`, jsonBody({}));
          await loadAll({ silent: true });
        } else if (stage === "classification") {
          await runTask("classify", "Klasifikasi ulang");
          return;
        }
        await refreshProcessTimeline();
        toast("Percobaan ulang dijalankan", "ok");
      } catch (err) { toast(err.message, "error"); }
    }

    async function refreshProcessTimeline() {
      try {
        const data = await api(`/api/media/${item.id}/process-history`);
        const labels = { download: "File tersedia / unduhan", auto_add: "Auto-add ke Library", metadata: "Metadata", classification: "Klasifikasi", cover: "Cover", subtitle: "Subtitle" };
        const statusLabels = { completed: "Selesai", classified: "Terklasifikasi", manually_classified: "Manual", needs_review: "Perlu ditinjau", missing: "Belum ada", failed: "Gagal", pending: "Menunggu", processing: "Diproses" };
        const rows = (data.events || []).slice().reverse().map((event) => {
          const status = String(event.status || "info").toLowerCase();
          const tone = ["completed", "classified", "manually_classified"].includes(status) ? "ok" : ["failed"].includes(status) ? "failed" : ["missing", "needs_review"].includes(status) ? "queued" : "idle";
          let when = "Waktu tidak tercatat";
          if (event.created_at) {
            const date = new Date(event.created_at);
            if (!Number.isNaN(date.getTime())) when = date.toLocaleString("id-ID");
          }
          const main = el("span", { class: "row__main" },
            el("span", { class: "row__title", text: labels[event.stage] || event.stage || "Proses" }),
            el("span", { class: "row__sub row__title--wrap", text: [event.message, event.source ? `Sumber: ${provenanceLabel(event.source) || event.source}` : "", when].filter(Boolean).join(" · ") })
          );
          const children = [main, el("span", { class: `pill pill--${tone}`, text: statusLabels[status] || status })];
          if (["metadata", "cover", "subtitle", "classification"].includes(event.stage) && ["failed", "missing", "needs_review", "pending"].includes(status)) {
            if (event.stage === "classification" && status === "needs_review") {
              children.push(el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Tinjau", onclick: () => openClassificationSheet(item) }));
            } else if (event.stage === "subtitle" && !["en", "id"].includes(String(event.language || "").toLowerCase())) {
              children.push(el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Cari EN", onclick: () => retryProcessStage("subtitle", "en") }));
              children.push(el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Cari ID", onclick: () => retryProcessStage("subtitle", "id") }));
            } else {
              children.push(el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Coba lagi", onclick: () => retryProcessStage(event.stage, event.language) }));
            }
          }
          return el("div", { class: "row", style: "flex-wrap:wrap" }, ...children);
        });
        timelineList.replaceChildren(...(rows.length ? rows : [el("p", { class: "panel__empty", text: "Belum ada riwayat." })]));
      } catch (err) {
        timelineList.replaceChildren(el("p", { class: "panel__empty", text: `Riwayat proses gagal dimuat: ${err.message}` }));
      }
    }

    const torboxStatusLine = el("p", { class: "panel__note", text: "Status TorBox belum diperiksa." });
    const torboxStatusButton = item.source_type === "cloud" && item.torbox_item_id
      ? el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Status TorBox", onclick: async (ev) => {
          const button = ev.currentTarget;
          button.disabled = true;
          try {
            const statusData = await api("/api/torbox/watch-status?consume_imported=0");
            const key = `${item.torbox_kind || "torrent"}:${item.torbox_item_id}`;
            const entries = [...(statusData.active || []), ...(statusData.syncing || []), ...(statusData.newly_imported || [])];
            const match = entries.find((entry) => entry.key === key || (String(entry.kind || "") + ":" + String(entry.item_id || "")) === key);
            torboxStatusLine.textContent = match
              ? `${match.library_message || match.download_state || match.library_stage || "Aktif"}${match.progress != null ? ` · ${Number(match.progress).toFixed(1)}%` : ""}`
              : "Tidak ada tugas aktif di monitor. Item ini tersimpan sebagai sumber TorBox Cloud.";
          } catch (err) { torboxStatusLine.textContent = `Status TorBox gagal dibaca: ${err.message}`; }
          finally { button.disabled = false; }
        } })
      : null;
    torboxStatusLine.hidden = !torboxStatusButton;

    const badges = el(
      "div",
      { class: "detail__badges" },
      el("span", { class: "pill pill--idle", text: catLabel(item.content_category) }),
      el("span", { class: "pill pill--idle", text: item.source_type === "local" ? "Lokal" : "TorBox Cloud" }),
      el("span", { class: "pill pill--" + (isWatched() ? "ok" : "idle"), text: isWatched() ? "Ditonton" : "Belum ditonton" }),
      el("span", { class: "detail__subtitle-badge pill pill--" + (subtitleLanguagesForItem(item).length ? "ok" : "idle"), text: subtitleBadgeText(item) }),
      el("span", { class: "pill pill--" + (truthyFlag(item.has_poster) ? "ok" : "idle"), text: truthyFlag(item.has_poster) ? "Cover ada" : "Tanpa cover" })
    );

    const panel = el(
      "div",
      { class: "detail detail--single" },
      el("button", { class: "detail__close", type: "button", "aria-label": "Tutup", html: ICON.back, onclick: closeDetail }),
      el(
        "div",
        { class: "detail__hero" },
        el("div", {
          class: "detail__art",
          style: item.has_poster ? `background-image:url('${posterUrl(item)}')` : "",
        }),
        el("div", { class: "detail__scrim" }),
        el(
          "div",
          { class: "detail__inner" },
          el(
            "div",
            { class: "detail__layout" },
            poster,
            el(
              "div",
              {},
              el("h1", { class: "detail__title", text: item.title || item.file_name || "Tanpa Judul" }),
              metaRow,
              badges,
              item.plot ? el("p", { class: "detail__plot", text: item.plot }) : null,
              el(
                "div",
                { class: "detail__actions" },
                el("button", {
                  class: "btn btn--light",
                  type: "button",
                  html: `${ICON.play}<span>Putar</span>`,
                  onclick: () => playItem(item),
                }),
                el("button", {
                  class: "btn btn--ghost",
                  type: "button",
                  html: `${ICON.film}<span>Browser</span>`,
                  title: "Putar langsung di browser (HTML5 fallback)",
                  onclick: () => openWebPlayerModal(item),
                }),
                el("a", {
                  class: "btn btn--ghost",
                  href: `/api/media/${item.id}/remote-m3u`,
                  html: `${ICON.download}<span>M3U LAN</span>`,
                  title: "Unduh M3U remote untuk pemutar di perangkat LAN",
                }),
                torboxStatusButton,
                watchedBtn,
                buildStars(item)
              )
            )
          ),
          el(
            "div",
            { class: "detail__extra" },
            el("span", { class: "detail__extra-label", text: "Subtitle" }),
            subtitleAction("id", "Cari subtitle ID"),
            subtitleAction("en", "Cari subtitle EN"),
            auditBtn,
            el("span", { style: "flex:1 1 auto" }),
            enriching,
            posterBtn
          ),
          subtitleAuditHost,
          timelinePanel,
          torboxStatusLine,
          chipsHost,
          addHost,
          curationHost,
          el(
            "div",
            { class: "detail__facts" },
            fact("Studio", item.studio),
            fact("Sutradara", item.director),
            fact("Sumber", item.source_type === "local" ? "Lokal" : item.source_type === "cloud" ? "TorBox Cloud" : item.source_type),
            fact("Ukuran", bytesLabel(item.file_size)),
            fact("Kualitas", qualityLabel(item)),
            fact("Tahun", item.year),
            fact("Kode", item.code_id),
            fact("Seri", item.series_title),
            fact(
              "Episode",
              item.season_num || item.episode_num
                ? `S${item.season_num || "?"} · E${item.episode_num || "?"}`
                : null
            ),
            fact("Klasifikasi", item.classification_status || "pending"),
            fact("Kategori", catLabel(item.content_category)),
            fact("Sumber metadata", provenanceLabel(item.metadata_source) || (item.has_metadata ? "Provider tidak tercatat" : "Belum ada")),
            fact("Sumber cover", provenanceLabel(item.poster_source) || (item.has_poster ? "Tersedia, sumber tidak tercatat" : "Belum ada")),
            fact("Playlist", item.playlist_names && item.playlist_names.length ? item.playlist_names.join(", ") : null),
            tags.length
              ? el(
                  "div",
                  { class: "fact" },
                  el("span", { class: "fact__label", text: "Tag" }),
                  el("div", { class: "tagrow" }, ...tags.map((t) => el("span", { class: "tag", text: t })))
                )
              : null
          ),
          item.file_name ? el("p", { class: "detail__filename", text: item.file_name }) : null
        )
      )
    );

    paintPlaylistSection();
    document.body.append(panel);
    document.body.style.overflow = "hidden";
    refreshProcessTimeline();

    if (opts.push !== false) {
      const url = `#media-${item.id}`;
      if (location.hash !== url) {
        if (opts.push === "replace") history.replaceState({ detail: item.id }, "", url);
        else history.pushState({ detail: item.id }, "", url);
      }
    }

    panel.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape") {
        ev.stopPropagation();
        closeDetail();
      }
    });
    $(".detail__close", panel)?.focus();
  }

/* --------------------------- Series panel ----------------------------- */

  function openSeries(group) {
    closeDetail();
    const fresh = groupSeries(state.items).find((g) => g.key === group.key);
    if (fresh) group = fresh;

    const posterItem = group.posterItem || group.items[0];
    const seasons = seasonNumbers(group);
    let activeSeason = seasons[0] || 1;
    let status = null;
    let officialSeasons = [];
    let loadingStatus = false;
    let statusToken = 0;

    state.detailId = null;

    const seasonBar = el("div", { class: "series__seasons", role: "tablist", "aria-label": "Pilih season" });
    const statusLine = el("p", { class: "series__status" });
    const listHost = el("div", { class: "series__list" });
    const searchHost = el("div", { class: "series__search" });
    const downloadHost = el("div", { class: "series__downloads", "aria-live": "polite" });
    const seasonActions = el("div", { class: "detail__actions", style: "margin-top:12px" });
    const searchState = { loading: false, scope: "", data: null, error: "" };
    const downloadState = {
      active: [],
      syncing: [],
      imported: [],
      handled: new Set(),
      loading: false,
      error: "",
      timer: null,
    };
    let searchToken = 0;

    const allSeasons = () => {
      const set = new Set(seasons);
      for (const s of officialSeasons) set.add(Number(s.season_number) || 1);
      return Array.from(set).sort((a, b) => a - b);
    };

    const countIn = (season) =>
      group.items.filter((it) => Number(it.season_num || 1) === Number(season)).length;

    const itemsFor = (season) => {
      if (status && Number(status.active_season) === Number(season) && Array.isArray(status.items)) {
        return status.items
          .map((it) => state.items.find((x) => Number(x.id) === Number(it.id)) || it)
          .sort(episodeOrder);
      }
      return group.items.filter((it) => Number(it.season_num || 1) === Number(season));
    };

    function paintTabs() {
      seasonBar.replaceChildren(
        ...allSeasons().map((season) => {
          const count = countIn(season);
          const official = officialSeasons.find((s) => Number(s.season_number) === Number(season));
          const expected = official ? Number(official.episode_count || 0) : 0;
          const isActive = Number(season) === Number(activeSeason);
          const summary = expected
            ? `${count}/${expected}`
            : count
              ? String(count)
              : "";
          return el("button", {
            class: "series__tab" + (isActive ? " is-active" : ""),
            type: "button",
            role: "tab",
            "aria-selected": isActive ? "true" : "false",
            text: `Season ${String(season).padStart(2, "0")}${summary ? ` · ${summary}` : ""}`,
            title: expected
              ? `${count} dari ${expected} episode ada di library`
              : `${count} episode di library`,
            onclick: () => selectSeason(season),
          });
        })
      );
    }

    function paintStatus() {
      let text;
      if (loadingStatus) {
        text = "Memuat struktur season resmi...";
      } else if (status && Number(status.active_season) === Number(activeSeason)) {
        text = status.status_message || "";
        const missing = status.missing_episodes || [];
        if (missing.length) {
          const shown = missing.slice(0, 24).map(episodeLabel).join(", ");
          text += `${text ? " · " : ""}Belum ada: ${shown}${missing.length > 24 ? " …" : ""}`;
        }
      } else {
        const count = itemsFor(activeSeason).length;
        text = count
          ? `${count} episode tersedia di library`
          : "Belum ada episode season ini di library";
      }
      statusLine.textContent = text;
      statusLine.classList.toggle("is-loading", loadingStatus);
    }

    function missingEpisodes() {
      if (status && Number(status.active_season) === Number(activeSeason) && Array.isArray(status.missing_episodes)) {
        return status.missing_episodes.map(Number).filter((n) => n > 0);
      }
      return [];
    }

    function paintSeasonActions() {
      const items = itemsFor(activeSeason);
      const missing = missingEpisodes();
      const statusReady = Boolean(status && Number(status.active_season) === Number(activeSeason));
      const allWatched = items.length > 0 && items.every((it) => truthyFlag(it.is_watched));
      seasonActions.replaceChildren(
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${allWatched ? ICON.check : ICON.plus}<span>${allWatched ? "Tandai belum ditonton" : "Tandai season ditonton"}</span>`,
          disabled: items.length === 0,
          onclick: () => markSeason(items, !allWatched),
        }),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.play}<span>Putar season</span>`,
          disabled: items.length === 0,
          onclick: () => playSeason(),
        }),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.search}<span>Cari semua episode hilang</span>`,
          disabled: !statusReady || missing.length === 0 || searchState.loading,
          onclick: () => runEpisodeSearch(missing),
        })
      );
    }

    function episodeRow(episode) {
      const watched = truthyFlag(episode.is_watched);
      const meta = [
        runtimeLabel(episode.runtime),
        bytesLabel(episode.file_size),
        subtitleBadgeText(episode),
      ]
        .filter(Boolean)
        .join(" · ");

      return el(
        "article",
        { class: "episode" + (watched ? " is-watched" : "") },
        el("span", { class: "episode__num", text: episodeLabel(episode.episode_num), "aria-hidden": "true" }),
        el(
          "button",
          { class: "episode__body", type: "button", onclick: () => openDetail(episode) },
          el("span", { class: "episode__title", text: episode.title || episode.file_name || "Tanpa Judul" }),
          episode.file_name ? el("span", { class: "episode__file", text: episode.file_name }) : null,
          meta ? el("span", { class: "episode__meta", text: meta }) : null
        ),
        el(
          "div",
          { class: "episode__actions" },
          el("button", {
            class: "btn btn--ghost btn--sm" + (watched ? " is-on" : ""),
            type: "button",
            "aria-pressed": watched ? "true" : "false",
            title: watched ? "Tandai belum ditonton" : "Tandai ditonton",
            "aria-label": watched ? "Tandai belum ditonton" : "Tandai ditonton",
            html: ICON.check,
            onclick: () => toggleEpisodeWatched(episode),
          }),
          el("button", {
            class: "btn btn--light btn--sm",
            type: "button",
            html: `${ICON.play}<span>Putar</span>`,
            onclick: () => playItem(episode),
          })
        )
      );
    }

    function missingRow(episode) {
      return el(
        "article",
        { class: "episode episode--missing" },
        el("span", { class: "episode__num", text: episodeLabel(episode), "aria-hidden": "true" }),
        el(
          "div",
          { class: "episode__body" },
          el("span", { class: "episode__title", text: `Episode ${String(episode).padStart(2, "0")} — belum ada di library` }),
          el("span", { class: "episode__meta", text: "Cari rilis dari TorBox cache, torrent publik, NZB, atau Roxxy." })
        ),
        el(
          "div",
          { class: "episode__actions" },
          el("button", {
            class: "btn btn--ghost btn--sm",
            type: "button",
            html: `${ICON.search}<span>Cari episode</span>`,
            disabled: searchState.loading,
            onclick: () => runEpisodeSearch([episode]),
          })
        )
      );
    }

    function releaseRow(release, torboxReady) {
      const seeds = release.seeders;
      const leech = release.leechers;
      const peers = release.peers != null ? release.peers : (seeds != null || leech != null ? (seeds || 0) + (leech || 0) : null);
      const peerText = seeds != null || leech != null
        ? `Seed ${numberLabel(seeds || 0)} · Leech ${numberLabel(leech || 0)}${peers != null ? ` · Peer ${numberLabel(peers)}` : ""}`
        : "";
      const meta = [
        peerText,
        release.size ? bytesLabel(release.size) : "",
        release.quality || "",
        release.kind === "usenet" ? "NZB" : "Torrent",
      ]
        .filter(Boolean)
        .join(" · ");

      return el(
        "div",
        { class: "release" },
        el(
          "div",
          { class: "release__main" },
          el(
            "div",
            { class: "release__badges" },
            el("span", {
              class:
                "pill " +
                (release.cached === true ? "pill--ok" : release.cached === false ? "" : "pill--idle"),
              text: release.cached === true ? "CACHED" : release.cached === false ? "UNCACHED" : "CACHE ?",
              title:
                release.cached === true
                  ? "Sudah tersedia di cache TorBox"
                  : release.cached === false
                    ? "Belum ada di cache TorBox"
                    : "Status cache NZB tidak dapat dipastikan",
            }),
            el("span", { class: "release__source", text: release.source || release.indexer || "-" }),
            release.indexer && release.indexer !== release.source
              ? el("span", { class: "release__source", text: release.indexer })
              : null,
            release.episode ? el("span", { class: "release__ep", text: episodeLabel(release.episode) }) : null
          ),
          el("div", { class: "release__title", text: release.title || "-", title: release.title || "" }),
          el("div", { class: "release__meta", text: meta })
        ),
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          text: release.busy ? "Menambah..." : "+ TorBox",
          disabled: Boolean(release.busy) || !torboxReady,
          title: torboxReady ? "" : "TorBox API key belum diatur",
          onclick: () => addReleaseToTorbox(release),
        })
      );
    }

    function releaseGroup(entry, torboxReady) {
      const label = entry.episode
        ? `Episode ${String(entry.episode).padStart(2, "0")}`
        : entry.label || "Paket season";
      return el(
        "div",
        { class: "release-group" },
        el(
          "div",
          { class: "release-group__head" },
          el("span", { class: "release-group__title", text: label }),
          el("span", {
            class: "release-group__meta",
            text: `${entry.candidates.length} rilis · ${entry.cached_count || 0} cached`,
          })
        ),
        ...entry.candidates.map((release) => releaseRow(release, torboxReady))
      );
    }

    function sourceChip(source) {
      const kind = source.state === "ok" ? "is-ok" : source.state === "error" ? "is-error" : source.state === "unconfigured" ? "is-warn" : "";
      const count = source.count ? ` · ${source.count}` : "";
      return el(
        "span",
        {
          class: "source-chip " + kind,
          title: source.error || source.note || "",
        },
        el("span", { class: "source-chip__dot" }),
        el("span", { text: `${source.label}${count}` })
      );
    }

    function searchPanel(data) {
      const groups = (data.episodes || []).filter((entry) => (entry.candidates || []).length);
      const torboxReady = Boolean(data.torbox && data.torbox.configured);
      const notes = Array.isArray(data.notes) ? data.notes : [];
      const sourceRow = el("div", { class: "source-row" }, ...(data.sources || []).map(sourceChip));

      const body = [];
      if (notes.length) {
        body.push(el("p", { class: "search-panel__note", text: notes.join(" ") }));
      }
      body.push(sourceRow);
      const directRoxxy = (data.sources || []).find(
        (source) => source.key === "roxxy" && source.note && source.state === "ok"
      );
      if (directRoxxy) {
        body.push(
          el(
            "p",
            { class: "search-panel__note" },
            el("span", { text: `${directRoxxy.note} ` }),
            el("a", { class: "search-panel__link", href: "/roxxy", text: "Buka Roxxy" })
          )
        );
      }
      if (groups.length) {
        body.push(...groups.map((entry) => releaseGroup(entry, torboxReady)));
      } else {
        body.push(
          el("p", {
            class: "search-panel__empty",
            text: data.total_checked
              ? "Tidak ada rilis magnet/NZB yang cocok untuk episode ini."
              : "Tidak ada rilis ditemukan. Torrent publik bisa sedang sepi; NZB premium (NZBGeek) membantu untuk episode baru.",
          })
        );
      }

      return el(
        "div",
        { class: "search-panel" },
        el(
          "div",
          { class: "search-panel__head" },
          el("span", { class: "search-panel__title", text: `Hasil pencarian · Season ${String(activeSeason).padStart(2, "0")}` }),
          el("span", {
            class: "search-panel__meta",
            text: `${numberLabel(data.cached_count || 0)} cached / ${numberLabel(data.total_checked || 0)} rilis · ${numberLabel(data.elapsed_ms || 0)} ms`,
          })
        ),
        ...body
      );
    }

    function paintSearch() {
      const missing = missingEpisodes();
      const statusReady = Boolean(status && Number(status.active_season) === Number(activeSeason));
      const seasonLabel = String(activeSeason).padStart(2, "0");
      const children = [];
      children.push(
        el(
          "div",
          { class: "series__searchbar" },
          el(
            "div",
            { class: "series__searchbar-text" },
            el("strong", {
              text: !statusReady
                ? "Memuat struktur season..."
                : missing.length
                  ? `${missing.length} episode belum ada di Season ${seasonLabel}`
                  : `Season ${seasonLabel} lengkap`,
            }),
            el("span", {
              text: !statusReady
                ? "Jumlah episode resmi sedang diambil dari TMDb/TVMaze/AniList."
                : missing.length
                  ? "Cari di TorBox cache, torrent publik, NZB, dan Roxxy (Anime/Donghua)."
                  : "Semua episode resmi sudah ada di library.",
            })
          ),
          el("button", {
            class: "btn btn--primary btn--sm",
            type: "button",
            html: `${ICON.search}<span>Cari semua episode hilang</span>`,
            disabled: !statusReady || searchState.loading || missing.length === 0,
            onclick: () => runEpisodeSearch(missing),
          })
        )
      );
      if (searchState.loading) {
        children.push(
          el(
            "div",
            { class: "search-panel" },
            el("p", { class: "search-panel__note", text: searchState.label || "Mencari rilis..." })
          )
        );
      } else if (searchState.error) {
        children.push(
          el(
            "div",
            { class: "search-panel" },
            el("p", { class: "search-panel__note", text: searchState.error })
          )
        );
      } else if (searchState.data) {
        children.push(searchPanel(searchState.data));
      }
      searchHost.replaceChildren(...children);
    }

    function downloadTitle(entry) {
      return [entry.episode ? episodeLabel(entry.episode) : "", entry.title || "TorBox item"]
        .filter(Boolean)
        .join(" · ");
    }

    function paintDownloads() {
      const { active, syncing, imported, error } = downloadState;
      const total = active.length + syncing.length + imported.length;
      if (!total && !error) {
        downloadHost.replaceChildren();
        return;
      }
      const rows = [];
      for (const entry of active) {
        const progress = normalizeProgress(entry.progress);
        rows.push(
          el(
            "div",
            { class: "row series-dl" },
            el(
              "span",
              { class: "row__main" },
              el("span", {
                class: "row__title row__title--wrap",
                text: downloadTitle(entry),
                title: entry.title || "",
              }),
              el("span", {
                class: "row__sub",
                text: [entry.kind === "usenet" ? "NZB" : "Torrent", entry.download_state || "queued"]
                  .filter(Boolean)
                  .join(" · "),
              }),
              el(
                "div",
                { class: "meterline" },
                progressBar(progress),
                el("span", { class: "meterline__val", text: `${Math.round(progress)}%` })
              )
            ),
            pill("downloading")
          )
        );
      }
      for (const entry of syncing) {
        rows.push(
          el(
            "div",
            { class: "row series-dl" },
            el(
              "span",
              { class: "row__main" },
              el("span", { class: "row__title row__title--wrap", text: downloadTitle(entry) }),
              el("span", {
                class: "row__sub",
                text: [entry.library_stage || "import", entry.library_message || "Menyiapkan Library..."]
                  .filter(Boolean)
                  .join(" · "),
              })
            ),
            el("span", { class: "pill pill--queued", text: "IMPORT" })
          )
        );
      }
      for (const entry of imported) {
        rows.push(
          el(
            "div",
            { class: "row series-dl" },
            el(
              "span",
              { class: "row__main" },
              el("span", { class: "row__title row__title--wrap", text: downloadTitle(entry) }),
              el("span", { class: "row__sub", text: "Selesai · sudah masuk Library" })
            ),
            pill("completed")
          )
        );
      }
      downloadHost.replaceChildren(
        el(
          "div",
          { class: "search-panel series__downloads-panel" },
          el(
            "div",
            { class: "search-panel__head" },
            el("span", { class: "search-panel__title", text: "Unduhan episode" }),
            el("span", { class: "search-panel__meta", text: `${numberLabel(total)} dipantau` })
          ),
          error ? el("p", { class: "search-panel__note", text: error }) : null,
          el("div", { class: "rowlist" }, ...rows)
        )
      );
    }

    async function refreshImportedEpisodes(entries) {
      const fresh = [];
      for (const entry of entries || []) {
        const key = String(entry.key || "");
        if (!key || downloadState.handled.has(key)) continue;
        downloadState.handled.add(key);
        fresh.push(entry);
      }
      if (!fresh.length) return;
      const episodes = fresh
        .map((entry) => Number(entry.episode))
        .filter((num) => num > 0);
      toast(
        episodes.length
          ? `${episodes.map(episodeLabel).join(", ")} selesai diimpor ke Library`
          : "Unduhan selesai diimpor ke Library",
        "ok"
      );
      if (searchState.data && Array.isArray(searchState.data.episodes)) {
        searchState.data.episodes = searchState.data.episodes.filter(
          (entry) => !episodes.includes(Number(entry.episode))
        );
      }
      await loadAll({ silent: true });
      const freshGroup = groupSeries(state.items).find((g) => g.key === group.key);
      if (freshGroup) group = freshGroup;
      paintDownloads();
      await loadStatus(activeSeason);
    }

    async function pollSeriesDownloads() {
      if (downloadState.loading) return;
      downloadState.loading = true;
      const seasonAtStart = Number(activeSeason);
      try {
        const params = new URLSearchParams({
          series_title: group.title,
          season: String(seasonAtStart),
        });
        const data = await api(`/api/series/download-status?${params.toString()}`);
        if (!document.body.contains(panel) || seasonAtStart !== Number(activeSeason)) return;
        downloadState.active = Array.isArray(data.active) ? data.active : [];
        downloadState.syncing = Array.isArray(data.syncing) ? data.syncing : [];
        downloadState.imported = Array.isArray(data.newly_imported) ? data.newly_imported : [];
        downloadState.error = "";
        paintDownloads();
        await refreshImportedEpisodes(downloadState.imported);
      } catch (err) {
        if (seasonAtStart !== Number(activeSeason)) return;
        downloadState.error = err.message;
        paintDownloads();
      } finally {
        downloadState.loading = false;
      }
    }

    function stopDownloadPoll() {
      if (downloadState.timer) {
        clearInterval(downloadState.timer);
        downloadState.timer = null;
      }
    }

    function startDownloadPoll() {
      stopDownloadPoll();
      downloadState.timer = setInterval(() => {
        if (!document.body.contains(panel)) {
          stopDownloadPoll();
          return;
        }
        if (document.hidden) return;
        pollSeriesDownloads();
      }, 5000);
    }

    async function runEpisodeSearch(episodes) {
      const wanted = (episodes || []).map(Number).filter((n) => n > 0);
      if (!wanted.length || searchState.loading) return;
      const token = ++searchToken;
      const seasonAtStart = Number(activeSeason);
      searchState.loading = true;
      searchState.error = "";
      searchState.data = null;
      searchState.scope = wanted.join(",");
      searchState.label =
        wanted.length === 1
          ? `Mencari Episode ${String(wanted[0]).padStart(2, "0")} di TorBox cache, indexer, dan Roxxy...`
          : `Mencari ${wanted.length} episode hilang di TorBox cache, indexer, dan Roxxy...`;
      paintSearch();
      try {
        const data = await api(
          "/api/series/episode-search",
          jsonBody({
            series_title: group.title,
            category: group.category || "tv_show",
            season: seasonAtStart,
            episodes: wanted,
            tmdb_id: (status && status.tmdb_id) || null,
          })
        );
        if (token !== searchToken || seasonAtStart !== Number(activeSeason)) return;
        searchState.data = data;
      } catch (err) {
        if (token !== searchToken) return;
        searchState.error = err.message;
      } finally {
        if (token === searchToken) {
          searchState.loading = false;
          paintSearch();
        }
      }
    }

    async function addReleaseToTorbox(release) {
      if (!release || release.busy) return;
      release.busy = true;
      paintSearch();
      try {
        const data = await api(
          "/api/torbox/add-cached",
          jsonBody({
            kind: release.kind || "torrent",
            magnet: release.magnet || "",
            nzb_url: release.nzb_url || "",
            title: release.title || "",
            series_title: group.title,
            category: group.category || "tv_show",
            cache_mode: release.kind === "usenet" ? "uncached" : release.cached === true ? "cached" : "uncached",
            season: Number(activeSeason),
            episode: Number(release.episode) || null,
          })
        );
        toast(data.message || "Rilis ditambahkan ke TorBox", "ok");
        pollSeriesDownloads();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        release.busy = false;
        paintSearch();
      }
    }

    function paintEpisodes() {
      const items = itemsFor(activeSeason);
      paintSeasonActions();
      const expected = status && Number(status.active_season) === Number(activeSeason)
        ? Number(status.expected_total || 0)
        : 0;

      const byEpisode = new Map();
      const unnumbered = [];
      let maxPresent = 0;
      for (const item of items) {
        const number = parseInt(item.episode_num, 10);
        if (Number.isFinite(number) && number > 0) {
          if (!byEpisode.has(number)) byEpisode.set(number, []);
          byEpisode.get(number).push(item);
          maxPresent = Math.max(maxPresent, number);
        } else {
          unnumbered.push(item);
        }
      }

      const total = Math.max(expected, maxPresent);
      const rows = [];
      for (let episode = 1; episode <= total; episode += 1) {
        const copies = byEpisode.get(episode);
        if (copies && copies.length) {
          rows.push(...copies.map(episodeRow));
        } else {
          rows.push(missingRow(episode));
        }
      }
      rows.push(...unnumbered.map(episodeRow));

      if (!rows.length) {
        listHost.replaceChildren(
          el("p", { class: "series__empty", text: `Belum ada episode Season ${activeSeason} di library.` })
        );
        return;
      }
      listHost.replaceChildren(...rows);
    }

    function paintAll() {
      paintTabs();
      paintStatus();
      paintEpisodes();
      paintDownloads();
      paintSearch();
    }

    function selectSeason(season) {
      const next = Number(season);
      if (next === Number(activeSeason) && status && Number(status.active_season) === next) return;
      activeSeason = next;
      status = null;
      searchToken += 1;
      searchState.loading = false;
      searchState.data = null;
      searchState.error = "";
      downloadState.active = [];
      downloadState.syncing = [];
      downloadState.imported = [];
      downloadState.error = "";
      paintAll();
      loadStatus(next);
      pollSeriesDownloads();
    }

    async function loadStatus(season) {
      const token = ++statusToken;
      loadingStatus = true;
      paintStatus();
      try {
        const params = new URLSearchParams({
          series_title: group.title,
          category: group.category || "tv_show",
          season: String(season),
        });
        const data = await api(`/api/series/episodes-status?${params.toString()}`);
        if (token !== statusToken || Number(season) !== Number(activeSeason)) return;
        status = data;
        if (Array.isArray(data.seasons) && data.seasons.length) {
          officialSeasons = data.seasons;
        }
      } catch (err) {
        if (token !== statusToken) return;
        status = null;
      } finally {
        if (token === statusToken) {
          loadingStatus = false;
          paintAll();
        }
      }
    }

    async function toggleEpisodeWatched(episode) {
      const next = truthyFlag(episode.is_watched) ? 0 : 1;
      try {
        await api(`/api/media/${episode.id}/watched`, jsonBody({ is_watched: next }));
        episode.is_watched = next;
        const local = group.items.find((it) => Number(it.id) === Number(episode.id));
        if (local) local.is_watched = next;
        paintAll();
      } catch (err) {
        toast(err.message, "error");
      }
    }

    async function markSeason(items, value) {
      let failures = 0;
      for (const it of items) {
        try {
          await api(`/api/media/${it.id}/watched`, jsonBody({ is_watched: value ? 1 : 0 }));
          it.is_watched = value ? 1 : 0;
          const local = group.items.find((x) => Number(x.id) === Number(it.id));
          if (local) local.is_watched = value ? 1 : 0;
        } catch (err) {
          failures += 1;
        }
      }
      paintAll();
      toast(
        failures
          ? `${items.length - failures} episode diperbarui, ${failures} gagal`
          : `${items.length} episode ditandai ${value ? "sudah" : "belum"} ditonton`,
        failures ? "error" : "ok"
      );
    }

    async function playSeason() {
      const items = itemsFor(activeSeason);
      if (!items.length) {
        toast(`Belum ada episode Season ${activeSeason} di library`, "error");
        return;
      }
      try {
        const data = await api("/api/media/play-batch", jsonBody({
          media_ids: items.map((it) => it.id),
          label: `${group.title} · Season ${activeSeason}`,
        }));
        toast(data.message || `Season ${activeSeason} dikirim ke player`, "ok");
      } catch (err) {
        toast(err.message, "error");
      }
    }

    const metaRow = el("div", { class: "detail__meta" });
    [group.year, `${seasons.length} Season`, `${group.items.length} Episode`, catLabel(group.category)]
      .filter(Boolean)
      .forEach((text, i) => {
        if (i > 0) metaRow.append(el("span", { class: "dot", text: "·" }));
        metaRow.append(el("span", { text: String(text) }));
      });
    if (entryStar(group)) {
      metaRow.append(el("span", { class: "dot", text: "·" }));
      metaRow.append(el("span", { text: `★ ${entryStar(group)}/5` }));
    }

    const poster = posterItem
      ? el("img", { class: "detail__poster", alt: "", src: posterUrl(posterItem) })
      : el("div", { class: "detail__poster card__fallback", text: initials(group.title) });

    const panel = el(
      "div",
      { class: "detail detail--series" },
      el("button", { class: "detail__close", type: "button", "aria-label": "Tutup", html: ICON.back, onclick: closeDetail }),
      el(
        "div",
        { class: "detail__hero" },
        el("div", {
          class: "detail__art",
          style: posterItem && posterItem.has_poster ? `background-image:url('${posterUrl(posterItem)}')` : "",
        }),
        el("div", { class: "detail__scrim" }),
        el(
          "div",
          { class: "detail__inner" },
          el(
            "div",
            { class: "detail__layout" },
            poster,
            el(
              "div",
              {},
              el("span", { class: "billboard__eyebrow", text: catLabel(group.category) }),
              el("h1", { class: "detail__title", text: group.title }),
              metaRow,
              group.plot ? el("p", { class: "detail__plot clamp-3", text: group.plot }) : null,
              el(
                "div",
                { class: "detail__actions" },
                el("button", {
                  class: "btn btn--light",
                  html: `${ICON.play}<span>Putar Episode Berikutnya</span>`,
                  onclick: () => playSeries(group),
                }),
                el("button", {
                  class: "btn btn--ghost",
                  html: `${ICON.list}<span>Putar Season</span>`,
                  onclick: playSeason,
                })
              )
            )
          ),
          el("div", { class: "series" }, seasonBar, statusLine, seasonActions, downloadHost, searchHost, listHost)
        )
      )
    );

    document.body.append(panel);
    document.body.style.overflow = "hidden";
    paintAll();
    loadStatus(activeSeason);
    startDownloadPoll();
    pollSeriesDownloads();
    $(".detail__close", panel)?.focus();
  }
export { buildStars, closeDetail, deletePhysicalItem, fact, openClassificationSheet, openDetail, openEditMetadataSheet, openPosterSheet, openSeries, openWebPlayerModal, playlistsForItem, refreshMediaAfterCuration };