// The house dashboards' fonts, and full screen on the tablet (#2060).
// Home Assistant loads this on every page (frontend: extra_module_url).
const base = new URL(".", import.meta.url).href;
const style = document.createElement("style");
style.textContent = `
@font-face { font-family: "IBM Plex Sans"; src: url("${base}fonts/ibm-plex-sans.woff2") format("woff2"); font-weight: 100 700; font-display: swap; }
@font-face { font-family: "Archivo"; src: url("${base}fonts/archivo_600_latin.woff2") format("woff2"); font-weight: 400 700; font-display: swap; }`;
document.head.append(style);

// The tablet's dashboard fills the screen. Home Assistant's own full-screen
// mode, asked for by the event the Companion app sends, hides the sidebar and
// the edit menus but keeps the top bar, so the bar is hidden here, inside the
// dashboard's own element. If a release renames that element, the bar shows
// again and nothing else changes. Every other page keeps both, so nothing is
// out of reach: open /profile to get back.
const tablet = () => location.pathname.startsWith("/house-tablet");
const find = (root, tag) => {
  for (const el of root.querySelectorAll("*")) {
    if (el.localName === tag) return el;
    const inner = el.shadowRoot && find(el.shadowRoot, tag);
    if (inner) return inner;
  }
};
const hideBar = () => {
  const root = find(document, "hui-root");
  if (!root?.shadowRoot || root.shadowRoot.querySelector("#house-full")) return;
  const css = document.createElement("style");
  css.id = "house-full";
  // Rows as tall as the screen allows, so the page fills it and is easy to tap.
  css.textContent = `.header { display: none !important; }
    :host { --header-height: 0px !important; --ha-section-grid-row-height: clamp(56px, 9vh, 88px); }`;
  root.shadowRoot.append(css);
};
let full = false;
let timer;
const sync = () => {
  const want = tablet();
  const hass = document.querySelector("home-assistant")?.hass;
  // Until Home Assistant has loaded it ignores the request, so ask again.
  if (!hass?.states) return void setTimeout(sync, 250);
  if (want !== full || (want && !hass.kioskMode)) {
    full = want;
    window.dispatchEvent(new CustomEvent("hass-kiosk-mode", { detail: { enable: want } }));
  }
  // The dashboard is drawn again after a reconnect or a reload of its file.
  clearInterval(timer);
  if (want) {
    hideBar();
    timer = setInterval(() => (tablet() ? hideBar() : sync()), 1000);
  }
};
sync();
window.addEventListener("location-changed", sync);
window.addEventListener("popstate", sync);
