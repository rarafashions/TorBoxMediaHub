/* Adult Finder direct-availability panel.
 *
 * This module owns the optional v6-manual flow only. The parent Discovery
 * controller injects state, API policy, shared DOM helpers, and adult labels;
 * the mainstream/adult Finder view remains in gui-v6.js.
 */

export function finderAvailabilityMeta(ctx, row) {
  const { formatBytes, numberLabel } = ctx;
  const parts = [];
  const score = Number(row.match_score);
  if (row.match_score != null && Number.isFinite(score) && score > 0) {
    parts.push(`Kecocokan ${Math.round(Math.min(1, score) * 100)}%`);
  }
  if (Array.isArray(row.sources) && row.sources.length) parts.push(row.sources.join(", "));
  else if (row.indexer_label) parts.push(row.indexer_label);
  if (row.size_bytes) parts.push(formatBytes(row.size_bytes));
  if (row.seeders != null) parts.push(`Seed ${numberLabel(row.seeders)}`);
  if (row.leechers != null) parts.push(`Leech ${numberLabel(row.leechers)}`);
  if (row.published) parts.push(String(row.published).slice(0, 10));
  return parts.join(" · ");
}

export function finderAvailabilityRow(ctx, row, mode, av) {
  const { el, sourceFactsNode, sourceLinkNode, formatBytes, numberLabel } = ctx;
  const key = `${row.kind}:${row.hash}:${mode}`;
  const sent = av.sent.has(key);
  const sending = av.sending === key;
  const label = sent
    ? "Terkirim"
    : sending
      ? "Mengirim..."
      : row.kind === "usenet"
        ? "Kirim NZB"
        : mode === "cached" ? "Kirim cached" : "Kirim uncached";
  return el("div", { class: "v6-availability__row" },
    el("div", { class: "v6-availability__copy" },
      el("strong", { class: "v6-availability__title", text: row.title || "Sumber" }),
      el("span", { class: "v6-panel__note", text: finderAvailabilityMeta(ctx, row) }),
      sourceFactsNode(row, { bytesLabel: formatBytes, numberLabel }),
      sourceLinkNode(row)
    ),
    el("button", {
      class: "v6-btn v6-btn--sm" + (mode === "cached" && !sent ? " v6-btn--primary" : ""),
      type: "button",
      text: label,
      disabled: sent || Boolean(av.sending),
      onclick: () => av.onSend(row, mode),
    })
  );
}

export function finderAvailabilityGroup(ctx, title, note, rows, mode, av) {
  const { el, numberLabel } = ctx;
  if (!Array.isArray(rows) || !rows.length) return null;
  return el("section", { class: "v6-availability__group" },
    el("div", { class: "v6-availability__group-head" },
      el("h4", { class: "v6-availability__group-title", text: `${title} (${numberLabel(rows.length)})` }),
      note ? el("span", { class: "v6-panel__note", text: note }) : null
    ),
    ...rows.map((row) => finderAvailabilityRow(ctx, row, mode, av))
  );
}

export function finderAvailabilityPanel(ctx, av) {
  const { el, numberLabel } = ctx;
  const box = el("section", { class: "v6-availability" },
    el("div", { class: "v6-section-head" },
      el("h3", { class: "v6-section-title", text: av.label || "Ketersediaan TorBox" }),
      av.data ? el("span", {
        class: "v6-panel__note",
        text: av.data.cache_state && av.data.cache_state.hit
          ? `cache · ${numberLabel(av.data.cache_state.age_seconds || 0)} dtk`
          : `${numberLabel(av.data.elapsed_ms || 0)} ms`,
      }) : null
    )
  );
  if (av.loading) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Mencari indexer publik lalu memeriksa status cache TorBox...",
    }));
    return box;
  }
  if (av.error) {
    box.append(
      el("p", { class: "v6-panel__note", text: av.error }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Coba lagi",
        onclick: () => av.onCheck(false),
      })
    );
    return box;
  }
  if (!av.data) {
    box.append(
      el("p", {
        class: "v6-panel__note",
        text: "Cari sumber di indexer torrent/NZB publik dan cek cache TorBox. Metadata dan cover dibaca dari halaman rilis; tidak ada media yang diunduh dari sini.",
      }),
      el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: "Cek ketersediaan TorBox", onclick: () => av.onCheck(false),
      })
    );
    return box;
  }

  const data = av.data;
  const counts = data.counts || {};
  const chips = [
    ["Cached", counts.cached || 0],
    ["Uncached", counts.uncached || 0],
    ...(counts.unknown ? [["Unknown", counts.unknown]] : []),
    ["NZB", counts.nzb || 0],
  ];
  box.append(el("div", { class: "v6-tagrow" },
    ...chips.map(([label, value]) => el("span", {
      class: "v6-tag", text: `${label}: ${numberLabel(value)}`,
    }))
  ));
  const order = Array.isArray(data.recommended_order) ? data.recommended_order : [];
  if (order.length) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Urutan rekomendasi sumber: "
        + order
          .slice()
          .sort((a, b) => (a.rank || 0) - (b.rank || 0))
          .map((row) => `${numberLabel(row.rank || 0)}. ${row.label || row.id}`
            + (typeof row.count === "number" ? ` (${numberLabel(row.count)})` : ""))
          .join(" → ")
        + ". Trailer/sampel tidak dihitung sebagai video penuh.",
    }));
  }
  if (data.cache && data.cache.ok === false) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: `Status cache TorBox tidak dapat diverifikasi${data.cache.http_status ? ` (HTTP ${data.cache.http_status})` : ""}. Torrent tetap bisa dikirim sebagai uncached.`,
    }));
  } else if (data.cache && data.cache.checked) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: `${numberLabel(data.cache.cached)} dari ${numberLabel(data.cache.checked)} torrent cocok sudah cached di TorBox.`,
    }));
  }
  if (data.cache_state && data.cache_state.hit) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: `Hasil dari cache lokal (${numberLabel(data.cache_state.age_seconds || 0)} detik). Tekan Periksa ulang untuk status terbaru.`,
    }));
  }
  if (data.message) box.append(el("p", { class: "v6-panel__note", text: data.message }));
  const attempts = Array.isArray(data.query_attempts) ? data.query_attempts : [];
  if (attempts.length > 1) {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Percobaan kata kunci: "
        + attempts
          .map((row, index) => `${index + 1}. «${row.query}»${row.broadened ? " (diperlonggar)" : ""}`)
          .join(" → ")
        + ".",
    }));
  }

  const groups = [
    finderAvailabilityGroup(ctx, "1 · Cached di TorBox", "Paling cepat: langsung tersedia di akun TorBox.", data.torrents.cached, "cached", av),
    finderAvailabilityGroup(ctx, "2 · NZB lengkap", "Usenet lewat TorBox; file NZB diambil dari indexer.", data.nzb, "nzb", av),
    finderAvailabilityGroup(ctx, "3 · Torrent uncached", "TorBox akan mengunduh dari swarm.", data.torrents.uncached, "uncached", av),
    finderAvailabilityGroup(ctx, "Status cache tidak diketahui", "Kirim sebagai uncached bila ingin tetap mencoba.", data.torrents.unknown, "uncached", av),
  ].filter(Boolean);
  if (groups.length) box.append(...groups);
  else {
    box.append(el("p", {
      class: "v6-panel__note",
      text: "Tidak ada sumber yang cocok di indexer publik. Coba periksa ulang beberapa saat lagi.",
    }));
  }
  box.append(el("button", {
    class: "v6-btn v6-btn--sm", type: "button", text: "Periksa ulang",
    disabled: Boolean(av.sending), onclick: () => av.onCheck(true),
  }));
  return box;
}

export async function finderSendSource(ctx, row, mode, av, release, repaint) {
  const { api, confirmDialog, jsonBody, toast } = ctx;
  if (!row || av.sending) return;
  const detail = release || {};
  const kind = row.kind === "usenet" ? "usenet" : "torrent";
  const label = kind === "usenet" ? "NZB" : mode === "cached" ? "cached" : "uncached";
  if (!await confirmDialog({
    title: "Kirim ke TorBox",
    message: `Kirim "${row.title || detail.title || "rilis"}" ke TorBox sebagai ${label}?`,
    confirmLabel: "Kirim",
    danger: false,
  })) return;
  const key = `${row.kind}:${row.hash}:${mode}`;
  av.sending = key;
  repaint();
  try {
    const payload = {
      kind,
      cache_mode: mode === "cached" ? "cached" : "uncached",
      title: row.title || detail.title || "Adults Media Finder",
      category: detail.category === "jav" || detail.metadata_endpoint === "jav" ? "jav" : "english_adult",
      poster_url: detail.poster_url || detail.thumb || "",
      delete_remote_on_replace: true,
    };
    if (kind === "usenet") {
      payload.nzb_indexer = row.indexer;
      payload.nzb_item_id = row.nzb_item_id;
    } else {
      payload.magnet = row.magnet;
    }
    const data = await api("/api/torbox/add-cached", jsonBody(payload));
    av.sent.add(key);
    toast(data.message || "Dikirim ke TorBox Cloud.");
  } catch (err) {
    const extra = err.data || {};
    const hint = extra.premium
      ? "Key NZBFinder hanya aktif untuk akun premium."
      : kind === "usenet"
        ? "Coba sumber NZB lain atau torrent alternatif di daftar."
        : "Coba magnet lain atau periksa status TorBox.";
    toast(`Gagal mengirim ke TorBox: ${err.message} ${hint}`);
  } finally {
    av.sending = "";
    repaint();
  }
}

export async function runManualAvailability(ctx, force) {
  const { state, api, toast, render } = ctx;
  const m = state.discover.finder.manual;
  const q = m.q.trim();
  if (q.length < 2) {
    toast("Kata kunci minimal 2 karakter.");
    return;
  }
  if (m.loading) return;
  const key = `${q}|${m.content}`;
  if (m.requestKey !== key) {
    m.sent = new Set();
    m.data = null;
  }
  m.requestKey = key;
  m.loading = true;
  m.error = "";
  render();
  try {
    const params = new URLSearchParams({ q, content: m.content });
    if (force) params.set("force", "1");
    const data = await api(`/api/adult/availability/search?${params.toString()}`);
    if (m.requestKey !== key) return;
    m.data = data;
  } catch (err) {
    if (m.requestKey !== key) return;
    m.error = err.message;
  } finally {
    m.loading = false;
    render();
  }
}

function finderManualGuide(ctx) {
  const { el } = ctx;
  const tips = [
    "JAV: ketik kode rilis seperti MIDV-123, MIDV_123, atau MIDV123. Bila tidak ada hasil, pencarian otomatis diulang tanpa tanda hubung.",
    "Judul yang diawali kode (mis. \"SIVR-544 Judul Panjang\") juga dicari memakai kodenya saja.",
    "English adult: pakai judul scene apa adanya; tag kualitas seperti 1080p atau XXX tidak perlu ditulis.",
    "Studio atau nama situs boleh jadi kata kunci tambahan bila judul terlalu umum, mis. \"Brazzers coffee morning\".",
    "Tempel judul atau kode saja, bukan URL. Pemisah kata cukup spasi dan tanda baca sederhana.",
    "Persentase kecocokan pada tiap hasil menunjukkan kedekatan judul indexer dengan kata kunci Anda.",
    "Indexer yang aktif: 1337x, BTDigg, TorrentsCSV, Knaben, APIBay, Sukebei, plus NZBGeek/NZBFinder/Newznab/Prowlarr jika API key diisi di Pengaturan.",
  ];
  return el("details", { class: "v6-manual__guide" },
    el("summary", { class: "v6-manual__guide-summary", text: "Panduan kata kunci & indexer" }),
    el("ul", { class: "v6-manual__tips" },
      ...tips.map((text) => el("li", { text }))
    )
  );
}

export function finderManualNode(ctx) {
  const { state, el, numberLabel, finderContentLabel, render } = ctx;
  const f = state.discover.finder;
  const m = f.manual;
  const details = el("details", {
    class: "v6-manual",
    open: m.open ? true : null,
  });
  details.addEventListener("toggle", () => { m.open = details.open; });
  const summary = el("summary", { class: "v6-manual__summary" },
    el("span", { text: "Cek ketersediaan langsung" }),
    m.data
      ? el("span", {
        class: "v6-panel__note",
        text: ` · ${numberLabel((m.data.counts || {}).cached || 0)} cached`,
      })
      : null
  );
  const body = el("div", { class: "v6-manual__body" });
  const input = el("input", {
    class: "v6-input", type: "search", value: m.q,
    placeholder: "Judul rilis atau kode JAV, mis. MIDV-123",
    "aria-label": "Kata kunci ketersediaan TorBox",
    style: "flex:1 1 260px",
  });
  input.addEventListener("input", () => {
    m.q = input.value;
    if (m.loading) m.requestKey = "";
  });
  const contentRow = el("div", { class: "v6-chips" });
  [["all", "Semua"], ["english_adult", finderContentLabel("english_adult")], ["jav", finderContentLabel("jav")]]
    .forEach(([key, label]) => {
      contentRow.append(el("button", {
        class: "v6-chip" + (m.content === key ? " is-active" : ""),
        type: "button", text: label,
        "aria-pressed": m.content === key ? "true" : "false",
        onclick: () => {
          m.content = key;
          m.data = null;
          m.error = "";
          m.requestKey = "";
          render();
        },
      }));
    });
  const form = el("form", {
    class: "v6-manual__form",
    onsubmit: (event) => {
      event.preventDefault();
      m.q = input.value;
      runManualAvailability(ctx, false);
    },
  },
    input,
    el("button", {
      class: "v6-btn v6-btn--primary", type: "submit",
      text: m.loading ? "Mencari..." : "Cek ketersediaan",
      disabled: m.loading,
    })
  );
  body.append(
    el("p", {
      class: "v6-panel__note",
      text: "Untuk judul atau kode yang tidak ada di katalog. Hanya teks pencarian; URL tidak diterima. Hasil cached/uncached/NZB bisa langsung dikirim ke TorBox. Bila hasil kosong, pencarian diulang otomatis dengan variasi kata kunci yang lebih longgar.",
    }),
    form,
    el("div", { class: "v6-filter" },
      el("span", { class: "v6-filter__label", text: "Jenis konten" }),
      contentRow
    ),
    finderManualGuide(ctx)
  );
  const av = {
    loading: m.loading, sending: m.sending, error: m.error, data: m.data,
    sent: m.sent,
    label: m.data && m.data.query ? `Ketersediaan TorBox · ${m.data.query}` : "Ketersediaan TorBox",
    onCheck: (force) => runManualAvailability(ctx, Boolean(force)),
    onSend: (row, mode) => finderSendSource(ctx, row, mode, av, (m.data && m.data.release) || {}, render),
  };
  if (m.loading || m.error || m.data) body.append(finderAvailabilityPanel(ctx, av));
  details.append(summary, body);
  return details;
}
