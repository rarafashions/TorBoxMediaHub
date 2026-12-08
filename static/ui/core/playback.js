/* TorBox Media Hub - module: core/playback.js (dipisah dari home.js) */
import { api, jsonBody, toast } from "./api.js";
import { truthyFlag } from "./format.js";
function playSeries(group) {
    const target = group.items.find((it) => !truthyFlag(it.is_watched)) || group.items[0];
    if (target) playItem(target);
  }

function playItem(item) {
    return api(`/api/media/${item.id}/play`, jsonBody({}))
      .then(() => toast(`Memutar: ${item.title || item.file_name}`, "ok"))
      .catch((err) => toast(err.message, "error"));
  }
export { playItem, playSeries };