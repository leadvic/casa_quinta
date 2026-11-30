"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const fmtInt = new Intl.NumberFormat("es-CL", { maximumFractionDigits: 0 });
const fmtUF = new Intl.NumberFormat("es-CL", { maximumFractionDigits: 2 });
const fmtDate = new Intl.DateTimeFormat("es-CL", { dateStyle: "medium", timeStyle: "short", timeZone: "America/Santiago" });
const PER = 24;
const TIPO_LABEL = { casa: "Casa", departamento: "Departamento" };

const state = {
  comuna: [], tipo: [], moneda: "UF", min: "", max: "", dorm: "", banos: "", m2: "",
  texto: "", mapa: false, fotos: false, multi: false, orden: "recientes", page: 1, vista: "lista",
};
let comunasData = [];
let map = null, cluster = null, detailMap = null, reqSeq = 0, detailPushed = false, lastListKey = null, mapKey = null;

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const uf = (v) => (v == null ? "—" : `UF ${fmtUF.format(Number(v))}`);
const clp = (v) => (v == null ? "—" : `$${fmtInt.format(Number(v))}`);
const num = (s) => { const n = Number(String(s).replace(/\./g, "").replace(",", ".")); return Number.isFinite(n) && n > 0 ? n : ""; };

/* ---------------- estado <-> URL ---------------- */
function readURL() {
  const p = new URLSearchParams(location.search);
  state.comuna = p.getAll("comuna");
  state.tipo = p.getAll("tipo");
  for (const k of ["moneda", "min", "max", "dorm", "banos", "m2", "texto", "orden", "vista"]) if (p.has(k)) state[k] = p.get(k);
  for (const k of ["mapa", "fotos", "multi"]) state[k] = p.get(k) === "1";
  state.page = Math.max(1, Number(p.get("page")) || 1);
}
function apiParams(extra = {}) {
  const p = new URLSearchParams();
  state.comuna.forEach((c) => p.append("comuna", c));
  state.tipo.forEach((t) => p.append("tipo", t));
  p.set("moneda", state.moneda);
  for (const k of ["min", "max", "dorm", "banos", "m2", "texto"]) if (state[k] !== "" && state[k] != null) p.set(k, state[k]);
  for (const k of ["mapa", "fotos", "multi"]) if (state[k]) p.set(k, "true");
  for (const [k, v] of Object.entries(extra)) p.set(k, v);
  return p;
}
function writeURL(replace = false) {
  const p = new URLSearchParams();
  state.comuna.forEach((c) => p.append("comuna", c));
  state.tipo.forEach((t) => p.append("tipo", t));
  if (state.moneda !== "UF") p.set("moneda", state.moneda);
  for (const k of ["min", "max", "dorm", "banos", "m2", "texto"]) if (state[k]) p.set(k, state[k]);
  for (const k of ["mapa", "fotos", "multi"]) if (state[k]) p.set(k, "1");
  if (state.orden !== "recientes") p.set("orden", state.orden);
  if (state.vista !== "lista") p.set("vista", state.vista);
  if (state.page > 1) p.set("page", state.page);
  const url = "/" + (p.toString() ? "?" + p : "");
  history[replace ? "replaceState" : "pushState"]({}, "", url);
}

/* ---------------- controles ---------------- */
function syncControls() {
  $$('input[name="tipo"]').forEach((i) => (i.checked = state.tipo.includes(i.value)));
  $$('input[name="moneda"]').forEach((i) => (i.checked = i.value === state.moneda));
  $$('input[name="vista"]').forEach((i) => (i.checked = i.value === state.vista));
  $("#min").value = state.min ? fmtInt.format(state.min) : "";
  $("#max").value = state.max ? fmtInt.format(state.max) : "";
  for (const k of ["dorm", "banos", "m2", "orden"]) $("#" + k).value = state[k] || (k === "orden" ? "recientes" : "");
  $("#q").value = state.texto;
  for (const k of ["mapa", "fotos", "multi"]) $("#" + k).checked = state[k];
  $("#priceHint").textContent = state.moneda === "UF" ? "Ej.: 3.000 a 6.000 UF" : "Ej.: 120.000.000 a 250.000.000";
  renderComunas();
  const n = state.comuna.length + state.tipo.length + ["min", "max", "dorm", "banos", "m2"].filter((k) => state[k]).length +
    ["mapa", "fotos", "multi"].filter((k) => state[k]).length;
  $("#filterCount").textContent = n ? `(${n})` : "";
}

function renderComunas() {
  const term = $("#comunaSearch").value.trim().toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
  let html = "", prov = null;
  for (const c of comunasData) {
    const plain = c.comuna.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
    if (term && !plain.includes(term)) continue;
    if (c.provincia !== prov) { prov = c.provincia; html += `<div class="prov">${esc(prov)}</div>`; }
    html += `<label class="${c.count ? "" : "zero"}"><input type="checkbox" value="${esc(c.comuna)}" ${state.comuna.includes(c.comuna) ? "checked" : ""}>
      ${esc(c.comuna)}<span class="n">${fmtInt.format(c.count)}</span></label>`;
  }
  $("#comunas").innerHTML = html || '<p class="hint">Sin coincidencias</p>';
  $("#comunaChips").innerHTML = state.comuna.map((c) => `<button type="button" class="chip" data-c="${esc(c)}">${esc(c)}</button>`).join("");
}

function changed({ resetPage = true } = {}) {
  if (resetPage) state.page = 1;
  writeURL();
  syncControls();
  load();
}

function bind() {
  $$('input[name="tipo"]').forEach((i) => i.addEventListener("change", () => {
    state.tipo = $$('input[name="tipo"]:checked').map((x) => x.value); changed();
  }));
  $$('input[name="moneda"]').forEach((i) => i.addEventListener("change", () => {
    state.moneda = i.value; state.min = ""; state.max = ""; changed();
  }));
  $$('input[name="vista"]').forEach((i) => i.addEventListener("change", () => { state.vista = i.value; changed({ resetPage: false }); }));
  for (const id of ["min", "max", "m2"]) {
    $("#" + id).addEventListener("change", (e) => { state[id] = num(e.target.value); changed(); });
  }
  for (const id of ["dorm", "banos", "orden"]) $("#" + id).addEventListener("change", (e) => { state[id] = e.target.value; changed(); });
  for (const id of ["mapa", "fotos", "multi"]) $("#" + id).addEventListener("change", (e) => { state[id] = e.target.checked; changed(); });
  let t;
  $("#q").addEventListener("input", (e) => { clearTimeout(t); t = setTimeout(() => { state.texto = e.target.value.trim(); changed(); }, 350); });
  $("#comunaSearch").addEventListener("input", renderComunas);
  $("#comunas").addEventListener("change", (e) => {
    if (e.target.type !== "checkbox") return;
    const v = e.target.value;
    state.comuna = e.target.checked ? [...new Set([...state.comuna, v])] : state.comuna.filter((c) => c !== v);
    changed();
  });
  $("#comunaChips").addEventListener("click", (e) => {
    const c = e.target.dataset.c; if (!c) return;
    state.comuna = state.comuna.filter((x) => x !== c); changed();
  });
  $("#clear").addEventListener("click", () => {
    Object.assign(state, { comuna: [], tipo: [], min: "", max: "", dorm: "", banos: "", m2: "", texto: "", mapa: false, fotos: false, multi: false });
    $("#comunaSearch").value = ""; changed();
  });
  $("#openFilters").addEventListener("click", () => $("#filters").classList.add("open"));
  $("#closeFilters").addEventListener("click", () => $("#filters").classList.remove("open"));
  $("#dlgClose").addEventListener("click", closeDetail);
  $("#detail").addEventListener("close", () => {
    if (!location.pathname.startsWith("/propiedad/")) return;
    if (detailPushed) { detailPushed = false; history.back(); }
    else { history.replaceState({}, "", "/" + location.search); route(); }  // se entró directo a la ficha
  });
  $("#detail").addEventListener("click", (e) => { if (e.target.id === "detail") closeDetail(); });
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[data-nav]");
    if (a && !e.metaKey && !e.ctrlKey) { e.preventDefault(); history.pushState({}, "", a.getAttribute("href")); route(); }
    const card = e.target.closest("[data-pid]");
    if (card && !e.metaKey && !e.ctrlKey && e.button === 0) { e.preventDefault(); openDetail(card.dataset.pid); }
  });
  window.addEventListener("popstate", route);
}

/* ---------------- carga de datos ---------------- */
async function getJSON(url) {
  const r = await fetch(url, { headers: { Accept: "application/json" } });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

async function loadMeta() {
  try {
    const m = await getJSON("/api/meta");
    const parts = [];
    if (m.uf) parts.push(`<span class="uf" title="Fuente: ${esc(m.uf.provider)}">UF hoy $${fmtUF.format(m.uf.value)}</span>`);
    if (m.counts) parts.push(`<span>${fmtInt.format(m.counts.properties)} propiedades · ${fmtInt.format(m.counts.sources)} fuentes</span>`);
    if (m.running_since) parts.push(`<span>Actualizando…</span>`);
    else if (m.last_run) parts.push(`<span>Actualizado ${fmtDate.format(new Date(m.last_run.finished_at))}</span>`);
    $("#meta").innerHTML = parts.join("");
  } catch { /* sin meta no se bloquea la búsqueda */ }
}

async function load(force = false) {
  const key = location.search + "|" + state.vista;
  if (!force && key === lastListKey && $("#grid").children.length && state.vista === "lista") return;
  lastListKey = key;
  const seq = ++reqSeq;
  if (state.vista === "mapa") return loadMap(seq);
  $("#mapView").hidden = true; $("#grid").hidden = false; $("#pager").hidden = false;
  $("#grid").innerHTML = Array.from({ length: 6 }, () => '<div class="skeleton"></div>').join("");
  try {
    const data = await getJSON("/api/properties?" + apiParams({ page: state.page, per: PER, orden: state.orden }));
    if (seq !== reqSeq) return;
    $("#count").innerHTML = `<b>${fmtInt.format(data.total)}</b> propiedades en venta`;
    $("#grid").innerHTML = data.items.length ? data.items.map(card).join("") :
      '<div class="empty">No hay propiedades con estos filtros. Prueba ampliando el precio o quitando comunas.</div>';
    pager(data.total);
  } catch (e) {
    $("#grid").innerHTML = `<div class="empty">No se pudo cargar (${esc(e.message)}).</div>`;
  }
}

function card(p) {
  const alt = state.moneda === "CLP" ? uf(p.price_uf) : clp(p.price_clp);
  const main = state.moneda === "CLP" ? clp(p.price_clp) : uf(p.price_uf);
  const specs = [p.bedrooms != null && `${p.bedrooms} dorm.`, p.bathrooms != null && `${p.bathrooms} baños`,
    p.m2_built && `${fmtInt.format(p.m2_built)} m²`].filter(Boolean).map((s) => `<span>${s}</span>`).join("");
  return `<a class="card" href="/propiedad/${p.id}" data-pid="${p.id}">
    <div class="ph">${p.thumb ? `<img src="${esc(p.thumb)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">` : ""}
      <div class="noimg">${p.thumb ? "Foto no disponible" : "Sin fotos"}</div>
      <div class="badges"><span class="badge">${TIPO_LABEL[p.ptype] || p.ptype}</span>
        ${p.source_count > 1 ? `<span class="badge multi">${p.source_count} fuentes</span>` : ""}
        ${p.lat != null ? '<span class="badge pin" title="Ubicación exacta">📍</span>' : ""}</div></div>
    <div class="body"><div class="price">${main}<small>${alt}</small></div>
      <div class="where">${esc(p.comuna)}</div><h4>${esc(p.title || "")}</h4><div class="specs">${specs}</div></div></a>`;
}

function pager(total) {
  const pages = Math.ceil(total / PER);
  if (pages <= 1) { $("#pager").innerHTML = ""; return; }
  const cur = state.page, btn = (n, label = n, dis = false) =>
    `<button type="button" data-p="${n}" ${n === cur ? 'aria-current="page"' : ""} ${dis ? "disabled" : ""}>${label}</button>`;
  const set = new Set([1, pages, cur - 2, cur - 1, cur, cur + 1, cur + 2].filter((n) => n >= 1 && n <= pages));
  let html = btn(cur - 1, "‹", cur === 1), last = 0;
  for (const n of [...set].sort((a, b) => a - b)) { if (n - last > 1) html += "<span>…</span>"; html += btn(n); last = n; }
  html += btn(cur + 1, "›", cur === pages);
  $("#pager").innerHTML = html;
  $("#pager").onclick = (e) => {
    const p = Number(e.target.dataset.p); if (!p || p === cur) return;
    state.page = p; writeURL(); load(); window.scrollTo({ top: 0, behavior: "smooth" });
  };
}

async function loadMap(seq) {
  $("#grid").hidden = true; $("#pager").hidden = true; $("#mapView").hidden = false;
  if (!window.L) { $("#mapView").innerHTML = '<div class="empty">No se pudo cargar el mapa.</div>'; return; }
  if (!map) {
    map = L.map("mapView", { scrollWheelZoom: true }).setView([-33.03, -71.45], 9);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    }).addTo(map);
    cluster = L.markerClusterGroup({ chunkedLoading: true, maxClusterRadius: 50 });
    map.addLayer(cluster);
  }
  setTimeout(() => map.invalidateSize(), 50);
  const data = await getJSON("/api/map?" + apiParams());
  if (seq !== reqSeq) return;
  $("#count").innerHTML = `<b>${fmtInt.format(data.points.length)}</b> propiedades con ubicación exacta`;
  cluster.clearLayers();
  const markers = data.points.map(([id, lat, lng, price, tipo]) => {
    const m = L.circleMarker([lat, lng], { radius: 7, weight: 2, color: "#fff", fillOpacity: .95, fillColor: tipo === "casa" ? "#e4572e" : "#0e7c86" });
    m.bindTooltip(`${uf(price)} · ${TIPO_LABEL[tipo] || tipo}`);
    m.on("click", () => openDetail(id));
    return m;
  });
  cluster.addLayers(markers);
  const key = apiParams().toString();
  if (markers.length && key !== mapKey) {
    map.fitBounds(cluster.getBounds(), { padding: [30, 30], maxZoom: 14 });
    mapKey = key;
  }
}

/* ---------------- detalle ---------------- */
async function openDetail(id, push = true) {
  const dlg = $("#detail");
  $("#detailBody").innerHTML = '<div style="padding:60px;text-align:center;color:#5d6b78">Cargando…</div>';
  if (!dlg.open) dlg.showModal();
  if (push && location.pathname !== `/propiedad/${id}`) {
    history.pushState({ detail: true }, "", `/propiedad/${id}${location.search}`);
    detailPushed = true;
  }
  let p;
  try { p = await getJSON(`/api/properties/${id}`); } catch (e) {
    $("#detailBody").innerHTML = `<div style="padding:60px;text-align:center">No se encontró la propiedad (${esc(e.message)}).</div>`; return;
  }
  document.title = `${p.title || "Propiedad"} · CasaQuinta`;
  const imgs = p.images || [];
  const specs = [[p.bedrooms, "dormitorios"], [p.bathrooms, "baños"], [p.m2_built && fmtInt.format(p.m2_built), "m² útiles"],
    [p.m2_total && fmtInt.format(p.m2_total), "m² totales"],
    [p.m2_built && p.price_uf && fmtUF.format(Math.round(p.price_uf / p.m2_built * 10) / 10), "UF/m²"]]
    .filter(([v]) => v != null && v !== "" && v !== 0).map(([v, l]) => `<div><b>${v}</b><span>${l}</span></div>`).join("");
  const sources = p.sources.map((s) => `<div class="src"><div class="who"><b>${esc(s.source)}</b>
      <span>${s.price_currency === "UF" ? uf(s.price_value) : clp(s.price_value)}${s.broker ? " · " + esc(s.broker) : ""} · visto ${fmtDate.format(new Date(s.last_seen))}</span></div>
      <a class="btn" href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">Ver aviso ↗</a></div>`).join("");
  $("#detailBody").innerHTML = `
    ${imgs.length ? `<div class="gallery"><div class="main"><img id="gMain" src="${esc(imgs[0])}" alt="" referrerpolicy="no-referrer">
      ${imgs.length > 1 ? '<button class="nav prev" type="button" aria-label="Anterior">‹</button><button class="nav next" type="button" aria-label="Siguiente">›</button>' : ""}</div>
      ${imgs.length > 1 ? `<div class="thumbs">${imgs.map((u, i) => `<img src="${esc(u)}" data-i="${i}" class="${i ? "" : "on"}" loading="lazy" referrerpolicy="no-referrer" alt="" onerror="this.remove()">`).join("")}</div>` : ""}</div>` : ""}
    <div class="d-body">
      <div>
        <div class="where">${TIPO_LABEL[p.ptype] || p.ptype} · ${esc(p.comuna)}${p.address ? " · " + esc(p.address) : ""}</div>
        <h2>${esc(p.title || "")}</h2>
        <div class="d-price">${uf(p.price_uf)}</div>
        <div class="d-price-alt">${clp(p.price_clp)} <span class="hint">(UF del día)</span></div>
        <div class="d-specs">${specs}</div>
        ${p.description ? `<div class="desc ${p.description.length > 420 ? "clamp" : ""}" id="desc">${esc(p.description)}</div>
          ${p.description.length > 420 ? '<button class="link" id="more" type="button">Ver descripción completa</button>' : ""}` : ""}
      </div>
      <div>
        ${p.lat != null ? `<div class="d-map" id="dMap"></div>
          <p class="hint" style="margin:-10px 0 18px"><a href="https://www.google.com/maps?q=${p.lat},${p.lng}" target="_blank" rel="noopener">Abrir en Google Maps ↗</a></p>`
          : '<div class="no-map">Esta propiedad no publica su ubicación exacta.</div>'}
        <div class="sources"><h3>Dónde está publicada (${p.sources.length})</h3>${sources || '<p class="hint">Sin avisos vigentes.</p>'}</div>
      </div>
    </div>`;
  let gi = 0;
  const show = (i) => {
    gi = (i + imgs.length) % imgs.length; $("#gMain").src = imgs[gi];
    $$(".thumbs img").forEach((t) => t.classList.toggle("on", Number(t.dataset.i) === gi));
  };
  $(".gallery .prev")?.addEventListener("click", () => show(gi - 1));
  $(".gallery .next")?.addEventListener("click", () => show(gi + 1));
  $(".thumbs")?.addEventListener("click", (e) => { if (e.target.dataset.i) show(Number(e.target.dataset.i)); });
  let failed = 0;
  $("#gMain")?.addEventListener("error", () => {
    failed += 1;
    if (failed >= imgs.length) $(".gallery")?.remove(); else show(gi + 1);
  });
  $("#more")?.addEventListener("click", (e) => { $("#desc").classList.remove("clamp"); e.target.remove(); });
  if (p.lat != null && !window.L) $("#dMap")?.remove();
  if (p.lat != null && window.L) {
    if (detailMap) { detailMap.remove(); detailMap = null; }
    detailMap = L.map("dMap", { scrollWheelZoom: false }).setView([p.lat, p.lng], 16);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: "&copy; OpenStreetMap" }).addTo(detailMap);
    L.marker([p.lat, p.lng]).addTo(detailMap);
    setTimeout(() => detailMap.invalidateSize(), 80);
  }
}
function closeDetail() {
  const dlg = $("#detail");
  if (dlg.open) dlg.close();
  document.title = "CasaQuinta · Casas y departamentos en venta en la Región de Valparaíso";
}

/* ---------------- fuentes ---------------- */
async function loadSources() {
  const rows = await getJSON("/api/sources");
  const ok = rows.filter((r) => r.enabled && r.last_status === "ok").length;
  $("#sourcesTable").innerHTML = `<thead><tr><th>Fuente</th><th>Estado</th><th>Avisos vigentes</th><th>Última corrida</th><th>Duración</th><th>Detalle</th></tr></thead><tbody>` +
    rows.map((r) => `<tr><td><b>${esc(r.name)}</b><br><a href="${esc(r.base_url || "#")}" target="_blank" rel="noopener">${esc(r.base_url || "")}</a></td>
      <td>${r.enabled ? `<span class="st ${esc(r.last_status || "")}">${esc(r.last_status || "pendiente")}</span>` : "desactivada"}</td>
      <td>${fmtInt.format(r.active_listings)}</td><td>${r.last_run_at ? fmtDate.format(new Date(r.last_run_at)) : "—"}</td>
      <td>${r.last_duration_s != null ? Math.round(r.last_duration_s) + " s" : "—"}</td><td class="err">${esc(r.last_error || "")}</td></tr>`).join("") + "</tbody>";
  $("#sourcesPage .hint").textContent = `${ok} de ${rows.filter((r) => r.enabled).length} fuentes activas terminaron bien en la última corrida diaria (04:00, hora de Chile).`;
}

/* ---------------- rutas ---------------- */
function route() {
  const path = location.pathname;
  const onSources = path === "/fuentes";
  $("#sourcesPage").hidden = !onSources;
  $("#filters").hidden = onSources; $("#results").hidden = onSources;
  if (onSources) { closeDetail(); loadSources(); return; }
  readURL(); syncControls();
  const m = path.match(/^\/propiedad\/(\d+)/);
  if (m) { openDetail(m[1], false); if (!$("#grid").children.length) load(); return; }
  closeDetail();
  load();
}

(async function init() {
  bind();
  readURL();
  try { comunasData = await getJSON("/api/comunas"); } catch { comunasData = []; }
  syncControls();
  loadMeta();
  route();
})();
