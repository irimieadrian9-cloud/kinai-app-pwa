#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Kínai tanuló PWA — előre legenerált hangok (edge-tts).

Mit csinál:
  1. Kiolvassa a teljes tartalmat az index.html ágyazott JSON blokkjából
     (`<script id="tartalom-inline" type="application/json">`). A kinyerés
     szigorú: ha a blokk nem található vagy nem érvényes JSON, a script
     világos hibaüzenettel leáll — nem gyárt szemét fájlokat.
   2. Minden dialógus (d01…d21) minden sorához két MP3-at gyárt:
        - kínai sor  → zh-CN hang (A/B beszélőhöz más-más hang)
        - magyar fordítás → hu-HU hang (A/B beszélőhöz más-más hang)
      A Történetek (s01 画皮, s02 桃花源) mondataaihoz szintén két MP3
      készül, de NARRÁTOR-hangokkal (zh-CN-XiaoxiaoNeural +
      hu-HU-NoemiNeural), hogy az A/B beszélő-logika érintetlen maradjon.
  3. Kiírja a hangak/manifest.json fájlt, ami soronként a KÍNAI és a MAGYAR
     szöveg pontos alakjához rendeli a fájlneveket. Ez a szöveg a generátor
     és a lejátszó közötti szerződés — soha nem normalizálunk karaktert.
  4. Idempotens: a már meglévő, nem üres MP3-akat kihagyja, így az újrafuttatás
     csak a hiányokat tölti ki (új dialógus → push → csak annak hangja készül).

Használat:  python tools/gen_hangak.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX_HTML = ROOT / "index.html"
OUT_DIR = ROOT / "hangak"
MANIFEST = OUT_DIR / "manifest.json"

# A tartalom blokk jelölése az index.html-ben.
MARKER = '<script id="tartalom-inline"'
# A Történetek külön, szintén beágyazott JSON blokkja (nincs külső fetch).
MARKER_STORIES = '<script id="tartalom-tortenetek"'

# Beszélőnkénti hangok. A/B beszélő = a dialógus soraiban lévő "sp" mező.
# Ismeretlen beszélőnél az A hangokat használjuk.
VOICES = {
    "A": {"zh": "zh-CN-XiaoxiaoNeural", "hu": "hu-HU-NoemiNeural"},
    "B": {"zh": "zh-CN-YunxiNeural", "hu": "hu-HU-TamasNeural"},
}
DEFAULT_SPEAKER = "A"

# Történet-narrátor: a Történetek (s01 画皮, s02 桃花源) minden sora
# ugyanezzel a két hanggal készül, függetlenül az A/B beszélő-logikától,
# hogy a dialógusok hangjai érintetlenek maradjanak.
NARRATOR = {"zh": "zh-CN-XiaoxiaoNeural", "hu": "hu-HU-NoemiNeural"}

CONCURRENCY = 4      # párhuzamos szintézis (edge-tts kíméletesen)
RETRIES = 3          # hálózati hiba utáni újrapróbálkozások


def die(msg: str) -> "None":
    print("HIBA: " + msg, file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- kinyerés --

def read_block(text: str, marker: str, path: Path, required: bool) -> dict:
    """Egy beágyazott <script type="application/json"> blokk kiolvasása."""
    start = text.find(marker)
    if start < 0:
        if required:
            die("nem találom a '%s' jelölést %s-ben — a tartalom blokk átneveződött?"
                % (marker, path.name))
        return {}

    gt = text.find(">", start)
    end = text.find("</script>", gt if gt >= 0 else start)
    if gt < 0 or end < 0 or end <= gt:
        die("a(z) '%s' blokk nincs szabályosan lezárva (%s)" % (marker, path.name))

    raw = text[gt + 1:end]
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        die("a(z) '%s' blokk NEM érvényes JSON — sor %d, oszlop %d: %s\n"
            "  (a nyers blokk első 200 karaktere: %r)"
            % (marker, e.lineno, e.colno, e.msg, raw[:200]))

    if not isinstance(data, dict):
        die("a(z) '%s' blokk gyökere nem objektum, hanem %s"
            % (marker, type(data).__name__))
    return data


def load_content(path: Path) -> "tuple":
    """index.html → (dialógus lista, történet lista). Bármilyen hiba: világos leállás."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        die("nem tudom olvasni a(z) %s fájlt: %s" % (path, e))

    data = read_block(text, MARKER, path, required=True)
    tdata = read_block(text, MARKER_STORIES, path, required=False)

    dialogues = data.get("dialogues")
    if not isinstance(dialogues, list) or not dialogues:
        die("a 'dialogues' mező hiányzik vagy üres")

    seen = set()
    for i, d in enumerate(dialogues):
        if not isinstance(d, dict):
            die("a dialogues[%d] nem objektum" % i)
        did = d.get("id")
        if not isinstance(did, str) or not did:
            die("a dialogues[%d]-nek nincs érvényes 'id'-je" % i)
        if did in seen:
            die("duplikált dialógus id: %s" % did)
        seen.add(did)
        lines = d.get("lines")
        if not isinstance(lines, list) or not lines:
            die("a(z) %s dialógusnak nincs 'lines' listája" % did)
        for j, ln in enumerate(lines):
            if not isinstance(ln, dict):
                die("a(z) %s sorai között nem objektum van: lines[%d]" % (did, j))
            for key in ("zh", "hu"):
                v = ln.get(key)
                if not isinstance(v, str) or not v.strip():
                    die("a(z) %s dialógus %d. sorában nincs érvényes '%s' szöveg"
                        % (did, j, key))

    # ------------------------------------------------------- Történetek --
    # A tartalom-tortenetek JSON blokk `stories` listája. A lejátszó a
    # zh/hu szöveg szerint keres a manifest[sid] tömbben, ezért itt is
    # szigorúan a `zh`/`hu` mezők meglétét ellenőrizzük.
    stories = tdata.get("stories")
    if stories is None:
        stories = []
    if not isinstance(stories, list):
        die("a 'stories' mező nem lista, hanem %s" % type(stories).__name__)
    seen_s = set()
    for i, s in enumerate(stories):
        if not isinstance(s, dict):
            die("a stories[%d] nem objektum" % i)
        sid = s.get("id")
        if not isinstance(sid, str) or not sid:
            die("a stories[%d]-nek nincs érvényes 'id'-je" % i)
        if sid in seen_s:
            die("duplikált történet id: %s" % sid)
        if sid in seen:
            die("a történet id ütközik egy dialógus id-vel: %s" % sid)
        seen_s.add(sid)
        secs = s.get("sections")
        if not isinstance(secs, list) or not secs:
            die("a(z) %s történetnek nincs 'sections' listája" % sid)
        for si, sec in enumerate(secs):
            if not isinstance(sec, dict):
                die("a(z) %s történet %d. szekciója nem objektum" % (sid, si))
            lines = sec.get("lines")
            if not isinstance(lines, list) or not lines:
                die("a(z) %s %d. szekciónak nincs 'lines' listája" % (sid, si))
            for j, ln in enumerate(lines):
                if not isinstance(ln, dict):
                    die("a(z) %s szekció sorai között nem objektum van: lines[%d]"
                        % (sid, j))
                for key in ("zh", "hu"):
                    v = ln.get(key)
                    if not isinstance(v, str) or not v.strip():
                        die("a(z) %s történet egy sorában nincs érvényes '%s' szöveg"
                            % (sid, key))

    return dialogues, stories


# --------------------------------------------------------------- szintézis --

async def synth_one(sem: asyncio.Semaphore, text: str, voice: str,
                    dest: Path) -> None:
    import edge_tts  # a CI-ben telepítve van

    async with sem:
        last = None
        for attempt in range(1, RETRIES + 1):
            try:
                await edge_tts.Communicate(text, voice).save(str(dest))
                if dest.exists() and dest.stat().st_size > 0:
                    return
                last = RuntimeError("üres fájl született")
            except Exception as e:  # hálózati hiba / szolgáltatás hiba
                last = e
            if dest.exists() and dest.stat().st_size == 0:
                try:
                    dest.unlink()
                except OSError:
                    pass
            if attempt < RETRIES:
                await asyncio.sleep(1.5 * attempt)
        raise RuntimeError("%s → %s: %s" % (voice, dest.name, last))


async def generate(jobs: list) -> list:
    sem = asyncio.Semaphore(CONCURRENCY)
    tasks = [synth_one(sem, text, voice, dest) for text, voice, dest in jobs]
    return await asyncio.gather(*tasks, return_exceptions=True)


# -------------------------------------------------------------------- main --

def main() -> int:
    dialogues, stories = load_content(INDEX_HTML)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    jobs = []          # (szöveg, hang, cél)
    plan = []          # (did, [bejegyzés...]) — manifest építéshez
    created = skipped = 0

    for d in dialogues:
        did = d["id"]
        entries = []
        for i, ln in enumerate(d["lines"]):
            sp = ln.get("sp") if isinstance(ln.get("sp"), str) else ""
            v = VOICES.get(sp.upper(), VOICES[DEFAULT_SPEAKER])
            zhf = "%s/%03d-zh.mp3" % (did, i)
            huf = "%s/%03d-hu.mp3" % (did, i)
            zh_path = OUT_DIR / zhf
            hu_path = OUT_DIR / huf
            (OUT_DIR / did).mkdir(parents=True, exist_ok=True)

            if zh_path.exists() and zh_path.stat().st_size > 0:
                skipped += 1
            else:
                jobs.append((ln["zh"], v["zh"], zh_path))
                created += 1
            if hu_path.exists() and hu_path.stat().st_size > 0:
                skipped += 1
            else:
                jobs.append((ln["hu"], v["hu"], hu_path))
                created += 1

            # A szöveg itt ÉPEN, változtatás nélkül kerül a manifestbe.
            entries.append({"zh": ln["zh"], "hu": ln["hu"],
                            "zhf": zhf, "huf": huf})
        plan.append((did, entries))

    # ---------------------------------------------------------- Történetek --
    # Ugyanaz a manifest-szerkezet ({zh, hu, zhf, huf}), ugyanaz a
    # lejátszó-keresés (entryFor/fileFor a zh+hu szöveg szerint), csak
    # narrátor-hangokkal és saját alkönyvtárral: hangak/s01/000-zh.mp3…
    story_lines = 0
    for s in stories:
        sid = s["id"]
        entries = []
        (OUT_DIR / sid).mkdir(parents=True, exist_ok=True)
        i = 0
        for sec in s["sections"]:
            for ln in sec["lines"]:
                zhf = "%s/%03d-zh.mp3" % (sid, i)
                huf = "%s/%03d-hu.mp3" % (sid, i)
                zh_path = OUT_DIR / zhf
                hu_path = OUT_DIR / huf

                if zh_path.exists() and zh_path.stat().st_size > 0:
                    skipped += 1
                else:
                    jobs.append((ln["zh"], NARRATOR["zh"], zh_path))
                    created += 1
                if hu_path.exists() and hu_path.stat().st_size > 0:
                    skipped += 1
                else:
                    jobs.append((ln["hu"], NARRATOR["hu"], hu_path))
                    created += 1

                # A szöveg itt is ÉPEN, változtatás nélkül kerül a manifestbe.
                entries.append({"zh": ln["zh"], "hu": ln["hu"],
                                "zhf": zhf, "huf": huf})
                i += 1
                story_lines += 1
        plan.append((sid, entries))

    print("dialógusok: %d, történetek: %d, sorok: %d, MP3 összesen: %d "
          "(új: %d, már megvan: %d)"
          % (len(dialogues), len(stories), sum(len(p[1]) for p in plan),
             sum(len(p[1]) for p in plan) * 2, created, skipped))

    if "--dry-run" in sys.argv:
        for sid, entries in plan:
            print("  terv %s: %d sor" % (sid, len(entries)))
        print("száraz futás — sem fájl, sem manifest nem íródik.")
        return 0

    if jobs:
        print("szintézis indul (%d fájl, %d párhuzamos)…" % (len(jobs), CONCURRENCY))
        results = asyncio.run(generate(jobs))
        errors = [r for r in results if isinstance(r, BaseException)]
        if errors:
            for e in errors[:10]:
                print("  HIBA: %s" % e, file=sys.stderr)
            print("HIBA: %d szintézis nem sikerült — a manifest NEM frissül, "
                  "hogy ne kerüljön hibás hivatkozás a lejátszóhoz." % len(errors),
                  file=sys.stderr)
            return 1

    manifest = {
        "_meta": {
            "generator": "tools/gen_hangak.py",
            "voices": {
                "A": dict(VOICES["A"]),
                "B": dict(VOICES["B"]),
            },
            "dialogues": len(dialogues),
            "stories": len(stories),
            "story_lines": story_lines,
            "narrator": dict(NARRATOR),
            "lines": sum(len(p[1]) for p in plan),
        }
    }
    for did, entries in plan:
        manifest[did] = entries

    new_text = json.dumps(manifest, ensure_ascii=False, indent=1,
                          sort_keys=False) + "\n"
    old_text = MANIFEST.read_text(encoding="utf-8") if MANIFEST.exists() else None
    if old_text != new_text:
        MANIFEST.write_text(new_text, encoding="utf-8")
        print("manifest írva: %s" % MANIFEST.relative_to(ROOT))
    else:
        print("manifest változatlan")

    total = sum(f.stat().st_size for f in OUT_DIR.rglob("*.mp3"))
    count = len(list(OUT_DIR.rglob("*.mp3")))
    print("kész: %d MP3, összesen %.1f MB" % (count, total / 1024 / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
