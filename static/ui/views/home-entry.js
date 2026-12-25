import { durationText } from "./library-grid.js";
/* Home view module owns home rendering contract and funnel composition. */
import { renderHomeHero } from "./home-hero.js";
import { renderHomeExplore } from "./home-library-components.js";
import { renderHomeRail, renderSmartHome, renderHomeTop10, renderTasteProfile, cancelHomeRequests } from "./home-rails.js";
import { collapseSeriesRows } from "../core/series-groups.js";

export const HOME_VIEW = Object.freeze({ name: "home", fallback: "gui-v6.js", status: "native" });
export { renderHomeExplore, renderHomeHero, renderHomeRail, renderSmartHome, renderHomeTop10, renderTasteProfile, cancelHomeRequests };

// Only a local row ID and its creation timestamp are needed for a bookmark.
// Personal notes never leave this browser.
const SAVED_KEY = "tmh.watchlist.1";
const token = item => String(item.id) + "|" + (item.created_at || "");
export function savedTitles() {
  try {
    const keys=JSON.parse(localStorage.getItem(SAVED_KEY) || "[]");
    return Array.isArray(keys) ? keys.filter(k=>typeof k==="string") : [];
  } catch { return []; }
}

export function bookmark(ctx,item,compact=false) {
  const {el,toast,state}=ctx;
  const key=token(item);
  const button=el("button",{type:"button",class:compact?"watch-save":"v6-btn watch-full"});
  button.dataset.bookmark=key;
  function label(node,added) {
    const msg=added?"Remove from My watchlist":"Add to My watchlist";
    node.textContent=node.classList.contains("watch-save") ? (added?"✓":"+") : (added?"✓ In watchlist":"+ Watchlist");
    node.setAttribute("aria-pressed",String(added));
    node.setAttribute("aria-label",msg+" · "+(item.title || item.file_name || "Video"));
    node.title=msg+" · Saved in this browser";
  }
  label(button,savedTitles().includes(key));
  button.addEventListener("click",()=>{
    const saved=savedTitles(),adding=!saved.includes(key);
    const next=adding?[key,...saved]:saved.filter(k=>k!==key);
    try { localStorage.setItem(SAVED_KEY,JSON.stringify(next)); }
    catch { toast("This browser could not save your watchlist.","error");return; }
    for(const node of document.querySelectorAll("[data-bookmark]")) if(node.dataset.bookmark===key) label(node,adding);
    const home=state.smart.home;
    home.savedRows=adding?[item,...(home.savedRows||[]).filter(x=>token(x)!==key)]:(home.savedRows||[]).filter(x=>token(x)!==key);
    if(state.view==="home") home.updateSaved?.();
    else home.loaded=false;
    toast(adding?"Saved to My watchlist on this browser":"Removed from My watchlist");
  });
  return button;
}

export function journal(el,item,toast) {
  const key="tmh.note.1."+token(item);
  const field=el("textarea",{rows:3,maxlength:3000,placeholder:"What stayed with you?","aria-label":"My film note"});
  try { field.value=localStorage.getItem(key)||""; } catch {}
  const summary=el("summary",{text:field.value?"My film note · Saved":"Write a film note"});
  return el("details",{class:"watch-note"},summary,field,
    el("div",{},el("span",{text:"Only in this browser. Save an empty note to remove it."}),
      el("button",{type:"button",class:"v6-btn v6-btn--sm",text:"Save note",onclick:()=>{
        const note=field.value.trim();
        try{
          if(note) localStorage.setItem(key,note);else localStorage.removeItem(key);
          summary.textContent=note?"My film note · Saved":"Write a film note";
          toast(note?"Note saved":"Note removed");
        }catch{toast("Unable to save in this browser.","error");}
      }})));
}

function viewingCard(ctx,item,mode) {
  const {el,posterUrl,initials,openMediaDetail,openSeriesDetail,openBrowserPlayer,truthyFlag,HOVER_REVEAL_CATEGORIES}=ctx;
  const group=item._seriesGroup||null;
  const title=group ? group.title : (item.title||item.file_name||"Untitled");
  const resume=mode==="resume";
  const privateArt=HOVER_REVEAL_CATEGORIES.has(String(item.content_category||"").toLowerCase())||truthyFlag(item.is_adult);
  const url=posterUrl(item);
  const duration=Number(item.watch_duration_sec),pos=Number(item.watch_position_sec);
  const left=duration>pos ? Math.ceil((duration-pos)/60)+" min left" : "Resume";
  const picture=el("span",{class:"watch-art"},
    el("span",{class:"watch-initials","aria-hidden":"true",text:initials(title)}));
  if(url){
    const image=el("img",{src:url,alt:"",loading:"lazy",decoding:"async"});
    image.addEventListener("load",()=>picture.classList.add("has-art"),{once:true});
    image.addEventListener("error",()=>image.remove(),{once:true});
    if(image.complete && image.naturalWidth>0) picture.classList.add("has-art");
    picture.append(image);
  }
  const episode=item.episode_num!=null?"S"+(item.season_num||1)+" E"+item.episode_num:"";
  const seriesMeta=group
    ? [
      group.seasonCount > 1 ? group.seasonCount+" seasons" : "",
      (group.episodeCount || group.total) + " episodes",
    ].filter(Boolean).join(" · ")
    : "";
  const rating=mode==="rated" ? "Your rating "+item.rating_star+"/5" : Number(item.rating)>0 ? "★ "+Number(item.rating).toFixed(1)+"/10":"";
  const meta=group
    ? [resume ? episode : "", seriesMeta, item.year, !resume && rating].filter(Boolean)
    : [episode,item.year,durationText(item.runtime),!resume&&rating].filter(Boolean);
  if(resume) picture.append(el("span",{class:"watch-left",text:left}));
  else if(group) picture.append(el("span",{class:"watch-left",text:(group.episodeCount||group.total)+" EP"}));
  if(resume && duration>0) picture.append(el("progress",{max:duration,value:pos,"aria-label":"Playback progress"}));
  const card=el("article",{class:"watch-card"+(privateArt?" watch-private":"")});
  const detail=el("button",{
    class:"watch-details",type:"button",title,"aria-label":"Details · "+title,
    onclick:()=> (group && typeof openSeriesDetail==="function" ? openSeriesDetail(group) : openMediaDetail(item)),
  },
    picture,el("span",{class:"watch-title",text:title}),el("span",{class:"watch-meta"},...meta.map(m=>el("span",{text:m}))));
  if(mode==="related"&&item.smart_reason) detail.append(el("span",{class:"watch-reason",text:item.smart_reason}));
  if(mode==="tonight"){
    const reason=String(item.smart_reason||"").split(" · ").find(x=>/^(Studio|Genre) /.test(x)) ||
      (Array.isArray(item.genres)?item.genres.slice(0,2).join(" · "):"");
    if(reason) detail.append(el("span",{class:"watch-reason",text:reason.replace(/^Genre /,"").replace(/^Studio /,"From ")}));
  }
  card.append(detail,bookmark(ctx,item,true));
  if(resume) card.append(el("button",{class:"watch-resume",type:"button",title:"Resume in browser",
    "aria-label":"Resume "+title,onclick:()=>openBrowserPlayer(item)},el("span",{"aria-hidden":"true",class:"watch-triangle"})));
  return card;
}

function shelf(ctx,id,title,rows,control=null) {
  const {el}=ctx;
  const rail=el("div",{class:"v6-rail watch-rail","aria-label":title,role:"group"});
  const countPill=el("span",{class:"watch-count",hidden:true});
  const titleWrap=el("div",{class:"watch-title-wrap"},el("h2",{text:title,title}),countPill);
  const head=el("div",{class:"watch-head"},titleWrap,control);
  const section=el("section",{class:"watch-shelf watch-"+id,id:"watch-"+id,tabindex:"-1"},head,rail);
  function arrow(direction) {
    return el("button",{type:"button",class:"watch-arrow","aria-label":(direction<0?"Previous · ":"Next · ")+title,
      text:direction<0?"‹":"›",onclick:()=>rail.scrollBy({left:direction*rail.clientWidth*.93,
        behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"})});
  }
  const prev=arrow(-1),next=arrow(1);
  head.append(prev,next);
  function sync(){
    const end=rail.scrollWidth-rail.clientWidth;
    prev.hidden=next.hidden=end<=2;
    prev.disabled=rail.scrollLeft<2;
    next.disabled=rail.scrollLeft>=end-2;
  }
  rail.addEventListener("scroll",sync,{passive:true});
  ctx.observer?.observe(rail);
  rail._sync=sync;
  function fill(list){
    const grouped=collapseSeriesRows(list,ctx.state&&ctx.state.items,ctx.posterUrl);
    countPill.textContent=String(grouped.length);
    countPill.hidden=grouped.length<1;
    rail.replaceChildren(...grouped.map(x=>viewingCard(ctx,x,id)));
    rail.scrollLeft=0;
    requestAnimationFrame(sync);
  }
  fill(rows);
  return {section,fill};
}

function renderViewing(ctx,host) {
  const {el,state,truthyFlag,showView}=ctx;
  const home=state.smart.home;
  const v=home.viewing;
  const recent=state.items.slice().sort((a,b)=>String(b.created_at||"").localeCompare(String(a.created_at||""))||b.id-a.id);
  const resume=v?.resume || recent.filter(x=>Number(x.watch_position_sec)>5&&!truthyFlag(x.is_watched))
    .sort((a,b)=>String(b.last_watched_at||"").localeCompare(String(a.last_watched_at||"")));
  const add=(id,title,rows)=>{if(rows?.length) host.append(shelf(ctx,id,title,rows).section);};
  add("resume","Continue watching",resume);
  const moods=v?.moods || {"Any mood":recent.filter(x=>!truthyFlag(x.is_watched)&&!truthyFlag(x.is_adult)
    && ["general_movie","tv_show","anime","donghua","indo_movie"].includes(x.content_category)&&!(Number(x.watch_position_sec)>5)).slice(0,12)};
  const names=["Any mood",...Object.keys(moods).filter(k=>k!=="Any mood")].filter(k=>moods[k]?.length);
  if(names.length){
    if(!names.includes(home.mood)) home.mood=names[0];
    home.maxRuntime=Number(home.maxRuntime||0);
    const choice=el("select",{class:"v6-input","aria-label":"Choose a mood or runtime"},
      ...names.map(k=>el("option",{value:k,text:k,selected:home.mood===k})));
    const timeSelect=el("select",{class:"v6-input","aria-label":"Filter by available time"},
      ...[
        [0,"Any length"],
        [45,"Up to 45 min"],
        [90,"Up to 90 min"],
        [120,"Up to 120 min"],
      ].map(([mins,label])=>el("option",{value:String(mins),text:label,selected:home.maxRuntime===mins})));
    const filterTonight=()=>{
      const base=moods[home.mood]||[];
      const maxMin=Number(home.maxRuntime||0);
      if(!maxMin) return base;
      const matching=base.filter(x=>Number(x.runtime)>0&&Number(x.runtime)<=maxMin);
      return matching.length ? matching : base;
    };
    const surprise=el("button",{
      type:"button",
      class:"v6-btn v6-btn--ghost watch-surprise",
      text:"Surprise pick",
      title:"Open a random title from Tonight’s picks",
      onclick:()=>{
        const pool=filterTonight();
        if(!pool.length) return;
        const picked=pool[Math.floor(Math.random()*pool.length)];
        const group=picked?._seriesGroup||null;
        if(group && typeof ctx.openSeriesDetail==="function") ctx.openSeriesDetail(group);
        else ctx.openMediaDetail(picked);
      },
    });
    const controls=el("div",{class:"watch-head__controls"},names.length>1?choice:null,timeSelect,surprise);
    const pick=shelf(ctx,"tonight","Tonight’s picks",filterTonight(),controls);
    choice.addEventListener("change",()=>{home.mood=choice.value;pick.fill(filterTonight());});
    timeSelect.addEventListener("change",()=>{home.maxRuntime=Number(timeSelect.value);pick.fill(filterTonight());});
    host.append(pick.section);
  } else {
    const cta=el("section",{class:"watch-invite",id:"watch-tonight",tabindex:"-1"},
      el("div",{},el("h2",{text:"Find your next film"}),el("p",{text:"Browse films and series in Discovery or revisit a favorite."})),
      el("button",{class:"v6-btn v6-btn--primary",type:"button",text:"Explore Discovery",onclick:()=>showView("discover")}));
    host.append(cta);
  }
  const saved=shelf(ctx,"saved","My watchlist",[]);
  const empty=el("p",{class:"watch-tip",text:"Choose + on a title to save it here in this browser."});
  saved.section.append(empty);
  host.append(saved.section);
  home.updateSaved=()=>{
    const available=new Map([...(home.viewing ? [] : state.items),...(home.savedRows||[])].map(x=>[token(x),x]));
    const list=savedTitles().map(k=>available.get(k)).filter(Boolean);
    saved.fill(list);
    empty.hidden=!!list.length;
    saved.section.classList.toggle("is-empty",!list.length);
    saved.section.hidden=!list.length&&!home.showSaved;
  };
  home.updateSaved();
  add("recent","Recently added",v?.recent||recent.slice(0,12));
  if(v?.related?.length) add("related","Because you watched "+v.seed,v.related);
  add("gems","Hidden gems",v?.gems);
  add("rated","Your highest ratings",v?.rated||recent.filter(x=>x.rating_star>0).sort((a,b)=>b.rating_star-a.rating_star).slice(0,12));
  add("history","Watch again",v?.history);
  if(home.error) host.append(el("button",{type:"button",class:"watch-retry",text:"Refresh personal picks",onclick:()=>ctx.loadSmartHome()}));
  const top=renderHomeTop10(ctx);
  if(top) host.append(top);
}

export function renderHomeContent(host, ctx) {
  const {
    state, el, appendAll, render, skeletonGrid, emptyState,
    refreshBootstrap, loadHomeTop10, loadSmartHome, loadTasteProfile, runAsyncAction, runTask,
  } = ctx;

  if (state.bootLoading && !state.items.length) {
    host.append(skeletonGrid(6, true));
    return null;
  }
  if (!state.items.length && state.bootError) {
    host.append(emptyState(
      "Your videos could not load",
      "Check your connection to the local server and try again.",
      [el("button", {
        class: "v6-btn v6-btn--primary", type: "button", text: "Try again",
        onclick: async (e) => {
          const btn = e.currentTarget;
          await runAsyncAction(btn, async () => {
            state.bootLoading = true;
            render();
            try {
              await refreshBootstrap(true);
            } finally {
              state.bootLoading = false;
              render();
            }
          }, { busyText: "Loading..." });
        },
      })]
    ));
    return null;
  }

  const home=state.smart.home;
  const observer=new ResizeObserver(entries=>entries.forEach(e=>e.target._sync?.()));
  const jump=id=>{
    if(id==="saved"){home.showSaved=true;home.updateSaved?.();}
    const section=host.querySelector("#watch-"+id);
    section?.focus({preventScroll:true});
    section?.scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth",block:"start"});
  };
  const heroDestroy=renderHomeHero(host,{...ctx,jump});
  if (!state.items.length) {
    const setup = state.setup || {};
    const hasSource = Boolean(setup.has_torbox_api_key || (setup.local_folders_count || 0) > 0);
    const hasTmdb = Boolean(setup.has_tmdb_api_key);
    const stepRow = (done, num, label, actionText, onAction) => el("div", {
      class: "v6-inline",
      style: "justify-content:space-between;padding:8px 0;border-bottom:1px solid rgba(255,255,255,.08)",
    },
      el("span", { text: `${done ? "✓" : `${num}.`} ${label}` }),
      actionText
        ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: actionText, onclick: onAction })
        : null
    );
    const checklist = el("div", { style: "width:100%;max-width:620px;margin:12px auto 4px;text-align:left" },
      stepRow(hasSource, 1, "Choose your media source (TorBox Cloud or local folders)", "Configure", () => {
        if (typeof ctx.openSettingsSection === "function") ctx.openSettingsSection(setup.has_torbox_api_key ? "folders" : "connections");
        else ctx.showView("settings");
      }),
      stepRow(hasTmdb, 2, "Add TMDb API key for posters, synopses, and Discovery", hasTmdb ? "Configured" : "Add key", () => {
        if (typeof ctx.openSettingsSection === "function") ctx.openSettingsSection("connections");
        else ctx.showView("settings");
      }),
      stepRow(false, 3, "Scan local folders or Sync TorBox Cloud to build your catalog", null, null)
    );
    host.append(emptyState(
      "The catalog is empty",
      "Follow these three steps to set up your media sources and unlock your catalog.",
      [
        el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Open settings",
          onclick: () => (typeof ctx.openSettingsSection === "function" ? ctx.openSettingsSection("connections") : ctx.showView("settings")),
        }),
        el("button", { class: "v6-btn", type: "button", text: "Sync cloud", onclick: () => runTask("sync") }),
        el("button", { class: "v6-btn", type: "button", text: "Scan local", onclick: () => runTask("scan") }),
      ]
    ));
    const emptyCard = host.lastElementChild;
    if (emptyCard) {
      const actionsEl = emptyCard.querySelector(".v6-empty__actions");
      if (actionsEl) actionsEl.before(checklist);
      else emptyCard.append(checklist);
    }
  }
  renderViewing({...ctx,observer},host);
  if (state.items.length) {
    if (!state.taste.loaded && !state.taste.loading) loadTasteProfile();
    appendAll(host, renderTasteProfile(ctx));
  }
  appendAll(host, renderSmartHome(ctx), renderHomeExplore(ctx));
  if((!state.setup || state.setup.has_tmdb_api_key) && !state.homeTop.loaded && !state.homeTop.loading) loadHomeTop10();
  if(!home.loaded && !home.loading) loadSmartHome();
  return ()=>{observer.disconnect();home.updateSaved=null;heroDestroy();};
}

export function renderHomeView(host, ctx) {
  if (!ctx || typeof ctx.renderHome !== "function") {
    throw new Error("Home view context missing renderHome");
  }
  return ctx.renderHome(host);
}
