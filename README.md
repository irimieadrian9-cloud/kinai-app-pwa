# Kínai tanuló — PWA csomag

Töltsd fel a mappa teljes tartalmát egy HTTPS-oldal gyökerébe (pl. GitHub Pages), majd a
böngésző „Telepítés" menüjével rakd az asztalra — a tartalom offline is fut.

- **index.html** — az eredeti alkalmazás + a PWA-bejegyzések (manifest link, theme-color,
  apple-touch-icon, SW regisztráció); a tartalma byte-pontosan az eredeti, és `file://` alatt
  a SW-regisztráció nem fut, így a régi változat érintetlen marad.
- **manifest.webmanifest** — telepítési adatok: `start_url: "./"`, `scope: "./"` (relatív, ezért
  user- és project-pages alatt is működik), `display: standalone`, színek, ikonok.
- **icon-192.png / icon-512.png / icon-maskable-512.png** — kézzel generált PNG-ikonok
  (sötét mélyvörös négyzet + fehér 中); a maskable változat a biztonsági zónában tartja a grafikát.
- **sw.js** — service worker: installkor cache-eli az app shellt, activatekor törli a régi
  cache-eket, a fetch handler cache-first + network-fallback, ezért offline is működik.

**Frissítés:** módosítsd a fájlokat, növeld a `sw.js` tetején lévő `VERSION` konstanst
(`'v1'` → `'v2'`), és töltsd fel újra az egész mappát. A böngésző 24 óránként automatikusan
lekéri az új service worker verziót (minden látogatáskor ellenőrzi), az `activate` pedig
törli a régi cache-t — a felhasználónak nincs dolga.
