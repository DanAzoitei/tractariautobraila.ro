#!/usr/bin/env python3
"""
build.py — Generator pagini portofoliu pentru tractariautobraila.ro
===================================================================
Citește data/prestatii.csv (sau un Google Sheets publicat ca CSV)
și generează:
  - portofoliu/<slug>.html  pentru fiecare rând
  - portofoliu.html          (lista de carduri, regenerat complet)
  - sitemap.xml              (paginile din rădăcină + toate lucrările)
  - header și footer inline în toate paginile, luate din header.html / footer.html
    (sursă unică; nu mai depind de JavaScript). Pentru a schimba meniul sau footerul:
    editezi header.html / footer.html și rulezi python build.py.

UTILIZARE:
  python build.py

GOOGLE SHEETS (opțional):
  Publică sheet-ul: File → Share → Publish to web → CSV → copiază URL
  Dezcommentează linia SHEETS_CSV_URL de mai jos și pune URL-ul tău.
"""

import csv
import io
import json
import os
import re
import sys
import urllib.request
from datetime import datetime
from html import escape as esc
from pathlib import Path

# ── Configurare ────────────────────────────────────────────────────────────────

# Sursa de date: CSV local (implicit) sau Google Sheets publicat
LOCAL_CSV   = "data/prestatii.csv"
SHEETS_CSV_URL = "https://docs.google.com/spreadsheets/d/e/2PACX-1vSwmMj6flcSMZT9N6QH8lrh9psaJV3XvLFCniOoDpWj2O8Reh0PYtc0Z3PLUs9KbGFT33-4utmxxoSm/pub?gid=82738278&single=true&output=csv"   # ← tab-ul „public” (doar coloanele A–V), publicat cu File → Share → Publish to web; Sheet-ul în sine e restricționat

# Folderul cu imaginile de portofoliu (relativ față de rădăcina proiectului)
IMAGES_DIR  = "assets/img/portfolio"

# Telefon afișat pe pagini
TELEFON     = "0736 390 565"
TELEFON_URL = "tel:+40736390565"

# Primul element din breadcrumb (în loc de „Acasă”): cuvinte-cheie pe fiecare pagină
BRAND       = "Tractări Auto Brăila"

# Firma care operează serviciul (apare în schema JSON-LD și pe paginile de lucrare)
FIRMA       = "I&R START TRANS S.R.L."
FIRMA_ID    = "https://tractariautobraila.ro/#firma"   # același @id ca în JSON-LD din index.html
REVIEW_URL  = "https://g.page/r/CQeWvmGZrU59EBM/review"   # link direct „Scrie o recenzie” din Google Business Profile

# Domeniul site-ului (folosit în sitemap.xml)
SITE_URL    = "https://tractariautobraila.ro"

# Fișiere-sursă pentru header/footer: nu sunt pagini (excluse din sitemap și din procesare)
FRAGMENT_FILES = {"header.html", "footer.html"}

# ── GTM / cookie snippet (copiat din paginile existente) ──────────────────────
GTM_HEAD = """<script>
  window.dataLayer = window.dataLayer || [];
  function gtag(){ dataLayer.push(arguments); }
  gtag('consent', 'default', {
    'ad_storage': 'denied','analytics_storage': 'denied',
    'ad_user_data': 'denied','ad_personalization': 'denied'
  });
  try {
    if (localStorage.getItem('cookieConsent') === 'granted') {
      gtag('consent', 'update', {
        'ad_storage': 'granted','analytics_storage': 'granted',
        'ad_user_data': 'granted','ad_personalization': 'granted'
      });
      dataLayer.push({event: 'consent_already_granted'});
    }
  } catch(e) {}
</script>
<!-- Google Tag Manager -->
<script>(function(w,d,s,l,i){w[l]=w[l]||[];w[l].push({'gtm.start':
new Date().getTime(),event:'gtm.js'});var f=d.getElementsByTagName(s)[0],
j=d.createElement(s),dl=l!='dataLayer'?'&l='+l:'';j.async=true;j.src=
'https://www.googletagmanager.com/gtm.js?id='+i+dl;f.parentNode.insertBefore(j,f);
})(window,document,'script','dataLayer','GTM-T3JBRMFG');</script>
<!-- End Google Tag Manager -->"""

GTM_BODY = """<!-- Google Tag Manager (noscript) -->
<noscript><iframe src="https://www.googletagmanager.com/ns.html?id=GTM-T3JBRMFG"
height="0" width="0" style="display:none;visibility:hidden"></iframe></noscript>
<!-- End Google Tag Manager (noscript) -->"""

COOKIE_BANNER = """<div id="cookie-banner" class="cookie-banner" role="dialog" aria-live="polite" aria-label="Consimțământ cookie">
  <span>Folosim cookie-uri (ex. Google Analytics) pentru a îmbunătăți experiența. Prin accept, ne permiți măsurarea traficului.</span>
  <div class="cookie-actions">
    <button id="cookie-accept" class="btn-accept">Accept</button>
    <button id="cookie-close" class="btn-close" aria-label="Închide">Mai târziu</button>
  </div>
</div>
<script>
(function(){
  const banner = document.getElementById('cookie-banner');
  const btnAccept = document.getElementById('cookie-accept');
  const btnClose = document.getElementById('cookie-close');
  try {
    if (localStorage.getItem('cookieConsent') === 'granted' || localStorage.getItem('cookieConsent') === 'dismissed') {
      banner.style.display = 'none';
    }
  } catch(e){}
  btnAccept?.addEventListener('click', function(){
    try { localStorage.setItem('cookieConsent','granted'); } catch(e){}
    if (typeof gtag === 'function') {
      gtag('consent', 'update', {'ad_storage':'granted','analytics_storage':'granted','ad_user_data':'granted','ad_personalization':'granted'});
      dataLayer.push({event:'consent_granted'});
    }
    banner.style.display = 'none';
  });
  btnClose?.addEventListener('click', function(){
    try { localStorage.setItem('cookieConsent','dismissed'); } catch(e){}
    dataLayer.push({event:'consent_dismissed'});
    banner.style.display = 'none';
  });
})();
</script>"""

# ── Funcții helpers ────────────────────────────────────────────────────────────

# Coloane interne din Sheet: nu ajung nici pe site, nici în CSV-ul din depozit (care e public pe GitHub)
COLOANE_INTERNE = {"facebook_postat", "FB_postat", "facebook_text", "avarie_intern"}


def curata_rand(row):
    """Textele din Sheet ajung direct în HTML: scoatem < > și înlocuim ghilimelele drepte,
    ca un text greșit (sau modificat de altcineva) să nu poată strica pagina sau injecta cod."""
    out = {}
    for k, v in row.items():
        if k is None or k in COLOANE_INTERNE:
            continue
        v = (v or "").replace("<", "").replace(">", "").replace('"', "”")
        out[k] = v
    return out


def load_rows():
    """Încarcă rândurile din CSV local sau Google Sheets."""
    if SHEETS_CSV_URL:
        print(f"  📥 Fetch Google Sheets: {SHEETS_CSV_URL[:60]}...")
        try:
            with urllib.request.urlopen(SHEETS_CSV_URL) as r:
                content = r.read().decode("utf-8-sig").replace('\x00', '')
            rows = list(csv.DictReader(io.StringIO(content)))
            # Protecție: dacă Sheet-ul nu e public, Google întoarce o pagină de login (HTML), nu CSV
            if not rows or "slug" not in rows[0] or "data_iso" not in rows[0]:
                raise ValueError("răspunsul nu e CSV-ul așteptat (Sheet nepublicat sau link greșit)")
            rows = [curata_rand(r) for r in rows if (r.get("slug") or "").strip()]
            print(f"  ✓ {len(rows)} rânduri din Google Sheets")
            # Actualizează și CSV-ul local ca backup
            with open(LOCAL_CSV, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            return rows
        except Exception as e:
            print(f"  ⚠ Nu pot accesa Google Sheets ({e}), folosesc CSV local.")

    with open(LOCAL_CSV, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(line.replace('\x00', '') for line in f))
    rows = [curata_rand(r) for r in rows if (r.get("slug") or "").strip()]
    print(f"  ✓ {len(rows)} rânduri din {LOCAL_CSV}")
    return rows


def images_for_row(row):
    """Returnează lista completă de imagini (cover + extra)."""
    folder  = row.get("folder", "").strip()
    cover   = row.get("cover", "").strip()
    extra   = [x.strip() for x in row.get("imagini_extra", "").split("|") if x.strip()]
    all_imgs = []
    if cover:
        all_imgs.append((folder, cover))
    for img in extra:
        all_imgs.append((folder, img))
    return all_imgs   # list of (folder, filename)


def img_src(folder, filename):
    """URL relativ la rădăcina site-ului pentru o imagine."""
    if folder:
        return f"/assets/img/portfolio/{folder}/{filename}"
    return f"/assets/img/portfolio/{filename}"


# ── Imagini optimizate (WebP, 600 și 1200 px) ─────────────────────────────────
# Necesită Pillow (pip install pillow). Fără Pillow, paginile folosesc jpg-urile originale.
OPT_DIR    = "assets/img/opt"
OPT_WIDTHS = (600, 1200)
try:
    from PIL import Image, ImageOps
except ImportError:
    Image = None
_opt_warned = False
_opt_new = 0


def _opt_path(folder, filename, w):
    stem = Path(filename).stem
    return Path(OPT_DIR) / (folder or "") / f"{stem}-{w}.webp"


def optimize_image(folder, filename):
    """Generează (doar dacă lipsesc sau sunt mai vechi decât originalul) variantele WebP.
    Întoarce True dacă variantele există."""
    global _opt_warned, _opt_new
    src = Path(IMAGES_DIR) / (folder or "") / filename
    if not src.exists():
        return False
    if Image is None:
        # Fără Pillow: folosim variantele WebP doar dacă există deja (generate anterior)
        if all(_opt_path(folder, filename, w).exists() for w in OPT_WIDTHS):
            return True
        if not _opt_warned:
            print("  ⚠ Pillow lipsește (pip install pillow) — pentru pozele noi folosesc jpg-ul original")
            _opt_warned = True
        return False
    for w in OPT_WIDTHS:
        out = _opt_path(folder, filename, w)
        if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(src) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            if im.width > w:
                im = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
            im.save(out, "WEBP", quality=78, method=6)
        _opt_new += 1
    return True


def img_attrs(folder, filename, sizes):
    """Atributele src/srcset/sizes pentru <img>: WebP dacă se poate, altfel jpg-ul original."""
    if optimize_image(folder, filename):
        def url(w):
            return "/" + _opt_path(folder, filename, w).as_posix()
        srcset = ", ".join(f"{url(w)} {w}w" for w in OPT_WIDTHS)
        return f'src="{url(OPT_WIDTHS[-1])}" srcset="{srcset}" sizes="{sizes}"'
    return f'src="{img_src(folder, filename)}"'


SIZES_THUMB   = "(max-width: 700px) 50vw, 300px"
SIZES_GALLERY = "(max-width: 700px) 100vw, 1100px"


def field(row, key):
    """Valoare curată dintr-un câmp opțional; lipsa coloanei, None și '--' = gol."""
    v = (row.get(key) or "").strip()
    return "" if v == "--" else v


def traseu(row):
    """Text scurt de traseu din coloanele noi (fallback când `locatie` e goală)."""
    plecare = field(row, "plecare_oras")
    dest    = field(row, "destinatie_oras")
    if plecare and dest and dest.lower() != plecare.lower():
        return f"{plecare} → {dest}"
    return plecare


def detalii_html(row, serviciu, data_disp):
    """Bloc «Detalii intervenție» + «Ce a fost deosebit».
    Gol dacă lucrarea nu are niciuna dintre coloanele noi completate."""
    vehicul = field(row, "vehicul")
    p_oras  = field(row, "plecare_oras")
    p_zona  = field(row, "plecare_zona")
    p_strada = field(row, "plecare_strada")
    d_oras  = field(row, "destinatie_oras")
    special = field(row, "deosebit")
    if not any([vehicul, p_oras, p_zona, p_strada, d_oras, special]):
        return ""

    # Adresa de la specific la general: stradă, zonă/cartier, oraș
    plecare = ", ".join(x for x in (p_strada, p_zona, p_oras) if x)
    if d_oras and d_oras.lower() != p_oras.lower():
        destinatie = d_oras
    elif p_oras:
        destinatie = f"în {p_oras}"      # destinația goală = același oraș
    else:
        destinatie = ""

    fapte = [("Serviciu", serviciu), ("Vehicul", vehicul), ("Plecare", plecare),
             ("Destinație", destinatie), ("Data", data_disp)]
    dl = "\n".join(f"        <dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in fapte if v)
    out = f"""    <section class="prestatie-detalii" aria-labelledby="detalii-titlu">
      <h2 id="detalii-titlu">Detalii intervenție</h2>
      <dl class="prestatie-facts">
{dl}
      </dl>"""
    if special:
        out += f"""
      <p class="prestatie-special"><strong>Ce a fost deosebit:</strong> {esc(special)}</p>"""
    out += """
    </section>
"""
    return out


def raport_date_noi(rows):
    """Câte lucrări au coloanele de specificitate completate (afișat la final de build)."""
    if rows and "deosebit" not in rows[0]:
        print("\n⚠ Coloanele noi (vehicul, plecare_*, destinatie_oras, deosebit) lipsesc din sursa de date.")
        print("  Paginile se generează ca înainte; adaugă coloanele în Google Sheet ca să apară detaliile.")
        return
    total = len([r for r in rows if field(r, "slug")])
    print("\n📊 Completare date de specificitate:")
    for col in ("vehicul", "plecare_zona", "plecare_strada", "destinatie_oras", "deosebit"):
        n = len([r for r in rows if field(r, "slug") and field(r, col)])
        print(f"   {col:<16} {n}/{total}")


# ── Generator pagini individuale ──────────────────────────────────────────────

# ── Header / footer inline (sursă unică: header.html + footer.html) ─────────────
#
# Paginile conțin header/footer direct în HTML, între markere:
#     <!-- @header:start active=servicii --> ... <!-- @header:end -->
# La fiecare build blocul e rescris din header.html / footer.html, deci toate paginile
# rămân identice. Placeholder-ele vechi (<div id="header-placeholder" data-active="...">)
# sunt convertite automat la primul build. main.js rămâne doar ca plasă de siguranță
# pentru o pagină nerebuilduită (dacă nu găsește placeholder, nu face nimic).

_RE_HDR = re.compile(
    r'(?:[ \t]*<!--\s*Header injectat\s*-->[ \t]*\n)?[ \t]*'
    r'(?:<div id="header-placeholder"(?:\s+data-active="([^"]*)")?\s*></div>'
    r'|<!-- @header:start(?: active=([\w-]+))? -->.*?<!-- @header:end -->)',
    re.S)
_RE_FTR = re.compile(
    r'(?:[ \t]*<!--\s*Footer injectat\s*-->[ \t]*\n)?[ \t]*'
    r'(?:<div id="footer-placeholder"\s*></div>'
    r'|<!-- @footer:start -->.*?<!-- @footer:end -->)',
    re.S)


def read_fragment(name):
    """Conținutul unui fragment (header.html / footer.html), fără comentariul de pe prima linie."""
    text = Path(name).read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    text = re.sub(r'^\s*<!--\s*' + re.escape(name) + r'\s*-->\s*', "", text)
    return text.strip()


def render_header(active=""):
    src = read_fragment("header.html")
    if active:
        pat = re.compile(r'<a href="([^"]*)" data-nav="' + re.escape(active) + r'"')
        src, n = pat.subn(
            lambda m: f'<a href="{m.group(1)}" class="active" aria-current="page" data-nav="{active}"', src)
        if n == 0:
            print(f'  ⚠ data-active="{active}" nu are corespondent (data-nav) în header.html')
    attr = f" active={active}" if active else ""
    return (f"<!-- @header:start{attr} -->\n"
            "<!-- generat din header.html de build.py — nu edita aici -->\n"
            f"{src}\n"
            "<!-- @header:end -->")


def render_footer():
    src = read_fragment("footer.html").replace(
        '<span id="y-copy"></span>', f'<span id="y-copy">{datetime.now().year}</span>')
    return ("<!-- @footer:start -->\n"
            "<!-- generat din footer.html de build.py — nu edita aici -->\n"
            f"{src}\n"
            "<!-- @footer:end -->")


def _indent(block, prefix="  "):
    return "\n".join((prefix + line) if line else line for line in block.split("\n"))


def apply_shared(page):
    """Pune header/footer actuale în pagină (înlocuiește placeholder-ul sau blocul existent)."""
    page = _RE_HDR.sub(lambda m: _indent(render_header(m.group(1) or m.group(2) or "")), page)
    page = _RE_FTR.sub(lambda m: _indent(render_footer()), page)
    return page


def sync_static_pages():
    """Aplică header/footer inline în paginile scrise de mână din rădăcină (index, servicii, contact…).
    portofoliu.html e generat separat. Păstrează sfârșiturile de linie ale fișierului (CRLF/LF)
    și rescrie fișierul doar dacă s-a schimbat ceva."""
    for path in sorted(Path(".").glob("*.html")):
        if path.name in FRAGMENT_FILES or path.name == "portofoliu.html":
            continue
        raw = path.read_bytes().decode("utf-8")
        crlf = "\r\n" in raw
        new = apply_shared(raw.replace("\r\n", "\n"))
        if crlf:
            new = new.replace("\n", "\r\n")
        if new != raw:
            path.write_bytes(new.encode("utf-8"))
            print(f"  ✓ {path.name} (header/footer inline)")
        else:
            print(f"  = {path.name} (neschimbat)")


# ── Sitemap ───────────────────────────────────────────────────────────────────

def _iso_publicare(row):
    """data_publicare normalizată la AAAA-LL-ZZ (acceptă și ZZ.LL.AAAA); "" dacă lipsește/invalidă."""
    dp = field(row, "data_publicare")
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", dp)
    if m:
        dp = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return dp if re.fullmatch(r"\d{4}-\d{2}-\d{2}", dp) else ""


def data_aparitie(row):
    """Data la care lucrarea a apărut pe site: data_publicare dacă e mai nouă decât data intervenției."""
    return max(field(row, "data_iso"), _iso_publicare(row))


def build_sitemap(rows):
    """Generează sitemap.xml: paginile HTML din rădăcină + fiecare lucrare din portofoliu.
    lastmod: lucrări = data apariției pe site (data_publicare, altfel data intervenției);
    index.html și portofoliu.html = data celei mai noi lucrări publicate (se schimbă „Lucrări recente”)."""
    ultima = max((data_aparitie(r) for r in rows if field(r, "slug")), default="")
    cu_lastmod = {"index.html", "portofoliu.html"}
    ordine = {"index.html": 0, "servicii.html": 1, "portofoliu.html": 2, "contact.html": 3}
    urls = []
    pagini = sorted((p for p in Path(".").glob("*.html") if p.name not in FRAGMENT_FILES),
                    key=lambda p: (ordine.get(p.name, 99), p.name))
    for path in pagini:
        head = path.read_text(encoding="utf-8-sig")
        if re.search(r'<meta[^>]+name=["\']robots["\'][^>]+noindex', head, re.I):
            continue
        loc = f"{SITE_URL}/" if path.name == "index.html" else f"{SITE_URL}/{path.name}"
        urls.append((loc, ultima if path.name in cu_lastmod else ""))
    for row in sorted(rows, key=lambda r: r.get("data_iso", ""), reverse=True):
        slug = field(row, "slug")
        if slug:
            urls.append((f"{SITE_URL}/portofoliu/{slug}.html", data_aparitie(row)))

    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod in urls:
        lines.append("  <url>")
        lines.append(f"    <loc>{esc(loc)}</loc>")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", lastmod or ""):
            lines.append(f"    <lastmod>{lastmod}</lastmod>")
        lines.append("  </url>")
    lines.append("</urlset>")
    Path("sitemap.xml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"  ✓ sitemap.xml ({len(urls)} URL-uri)")


def build_page(row):
    slug        = row["slug"].strip()
    data_iso    = row["data_iso"].strip()
    data_disp   = row["data_display"].strip()
    datetime_at = row["datetime_attr"].strip()
    titlu       = row["titlu"].strip()
    titlu_seo   = row["titlu_seo"].strip()
    serviciu    = row["serviciu"].strip()
    locatie     = (field(row, "locatie") or traseu(row))
    desc_pagina = row["descriere_pagina"].strip()
    meta_desc   = row["meta_desc"].strip()
    folder      = row.get("folder", "").strip()
    imgs        = images_for_row(row)
    zona        = field(row, "plecare_zona")
    detalii     = detalii_html(row, serviciu, data_disp)
    chip_locatie = f'<span class="chip">{locatie}</span>' if locatie else ""

    canonical = f"https://tractariautobraila.ro/portofoliu/{slug}.html"

    # ── Open Graph (titlu/descriere/imagine specifice acestei lucrări) ───────
    og_title = titlu_seo if titlu_seo else titlu
    if meta_desc and meta_desc != "--":
        og_desc = meta_desc
    elif desc_pagina and desc_pagina != "--":
        og_desc = desc_pagina
    else:
        og_desc = "Intervenție de tractare auto documentată — Tractări Auto Brăila."
    if imgs:
        og_folder, og_filename = imgs[0]
        # Imagine og dedicată 1200x630 cu watermark (assets/img/og/<cover>.jpg), dacă există
        og_file = Path("assets/img/og") / f"{Path(og_filename).stem}.jpg"
        if og_file.exists():
            og_image = f"https://tractariautobraila.ro/{og_file.as_posix()}"
            og_extra = '\n  <meta property="og:image:width" content="1200">\n  <meta property="og:image:height" content="630">'
        else:
            og_image = f"https://tractariautobraila.ro{img_src(og_folder, og_filename)}"
            og_extra = ""
    else:
        og_image = "https://tractariautobraila.ro/assets/img/og-cover.png"
        og_extra = ""

    # ── Schema BreadcrumbList ────────────────────────────────────────────────
    schema_breadcrumb = f"""{{
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    "itemListElement": [
      {{"@type":"ListItem","position":1,"name":"{BRAND}","item":"https://tractariautobraila.ro/"}},
      {{"@type":"ListItem","position":2,"name":"Portofoliu","item":"https://tractariautobraila.ro/portofoliu.html"}},
      {{"@type":"ListItem","position":3,"name":"{titlu}","item":"{canonical}"}}
    ]
  }}"""

    # ── Schema Service: leagă lucrarea de firmă (provider = @id din index.html) ─
    schema_service = json.dumps({
        "@context": "https://schema.org",
        "@type": "Service",
        "name": titlu,
        "serviceType": serviciu,
        "url": canonical,
        "areaServed": ["Brăila", "Galați"],
        "provider": {"@type": "TowingService", "@id": FIRMA_ID,
                     "name": BRAND, "legalName": FIRMA},
    }, ensure_ascii=False, indent=2).replace("\n", "\n  ").replace("</", "<\\/")

    # ── Galerie imagini ──────────────────────────────────────────────────────
    gallery_html = ""
    for i, (fld, fname) in enumerate(imgs):
        attrs = img_attrs(fld, fname, SIZES_GALLERY)
        alt_base = f"{titlu}, {zona}" if zona else titlu
        alt  = esc(f"{alt_base} — fotografie {i+1}")
        load = "eager" if i == 0 else "lazy"
        gallery_html += f'  <img {attrs} alt="{alt}" loading="{load}" width="1200" height="900">\n'

    # ── HTML complet ─────────────────────────────────────────────────────────
    html = f"""<!doctype html>
<html lang="ro">
<head>
{GTM_HEAD}
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{titlu_seo}</title>
  <meta name="description" content="{meta_desc}">
  <link rel="canonical" href="{canonical}">

  <!-- Open Graph / SEO -->
  <meta property="og:title" content="{og_title}">
  <meta property="og:description" content="{og_desc}">
  <meta property="og:type" content="website">
  <meta property="og:url" content="{canonical}">
  <meta property="og:image" content="{og_image}">{og_extra}

  <link rel="stylesheet" href="/assets/css/styles.css">
  <link rel="icon" type="image/png" sizes="192x192" href="/favicon/favicon-192.png">
  <link rel="icon" type="image/png" sizes="32x32" href="/favicon/favicon.png">
  <link rel="apple-touch-icon" href="/favicon/apple-touch-icon.png">
  <script defer src="/assets/js/main.js"></script>
  <script type="application/ld+json">
  {schema_breadcrumb}
  </script>
  <script type="application/ld+json">
  {schema_service}
  </script>
</head>
<body>
{GTM_BODY}
  <div id="header-placeholder" data-active="portofoliu"></div>

  <main class="container">

    <!-- Breadcrumbs -->
    <nav aria-label="Breadcrumb">
      <ol class="breadcrumb">
        <li><a href="/">{BRAND}</a></li>
        <li><a href="/portofoliu.html">Portofoliu</a></li>
        <li>{titlu}</li>
      </ol>
    </nav>

    <div class="prestatie-header">
      <h1>{titlu}</h1>
      <div class="prestatie-meta">
        <span class="chip">
          <time datetime="{datetime_at}">{data_disp}</time>
        </span>
        <span class="chip">{serviciu}</span>
        {chip_locatie}
      </div>
    </div>

    <!-- Galerie foto -->
    <div class="prestatie-gallery">
{gallery_html}    </div>

    <!-- Descriere -->
    <p class="prestatie-desc">{desc_pagina}</p>

{detalii}
    <!-- Legătura către pagina principală -->
    <p class="prestatie-parent">Intervenția face parte din serviciul nostru de <a href="/">tractări și platformă auto în Brăila</a>. Servicii și tarife: <a href="/servicii.html">pagina de servicii și tarife</a>.</p>
    <p class="prestatie-firma muted">Intervenție realizată de echipa {esc(FIRMA)} — asistență rutieră non-stop, 24/7.</p>
    <p class="prestatie-review">Ai apelat la noi? <a href="{REVIEW_URL}" target="_blank" rel="noopener">Lasă-ne o recenzie pe Google</a> — ne ajută să fim găsiți de cei care au nevoie.</p>

    <!-- CTA -->
    <div class="prestatie-cta">
      <a class="btn btn-primary" href="{TELEFON_URL}"><svg viewBox="0 0 24 24" class="icon" aria-hidden="true"><path d="M6.6 10.8a15.1 15.1 0 006.6 6.6l2.2-2.2a1 1 0 011-.25 11 11 0 003.5.56 1 1 0 011 1V20a1 1 0 01-1 1A17 17 0 013 4a1 1 0 011-1h3.5a1 1 0 011 1 11 11 0 00.56 3.5 1 1 0 01-.25 1z"/></svg> Sună acum — {TELEFON}</a>
      <a class="btn btn-outline" href="/portofoliu.html">← Înapoi la portofoliu</a>
    </div>

  </main>

  <div id="footer-placeholder"></div>
  {COOKIE_BANNER}
</body>
</html>
"""
    out_path = Path("portofoliu") / f"{slug}.html"
    out_path.write_text(apply_shared(html), encoding="utf-8")
    print(f"  ✓ portofoliu/{slug}.html")


# ── „Lucrări recente” pe pagina principală ───────────────────────────────────

NR_RECENTE = 4
_RE_RECENTE = re.compile(r'<!-- @recente:start -->.*?<!-- @recente:end -->', re.S)


def build_home_recent(rows):
    """Pune în index.html coperțile ultimelor NR_RECENTE lucrări, cu link către pagina lor.
    Înlocuiește blocul dintre <!-- @recente:start --> și <!-- @recente:end -->."""
    path = Path("index.html")
    raw = path.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    page = raw.replace("\r\n", "\n")
    m = _RE_RECENTE.search(page)
    if not m:
        print("  ⚠ index.html nu are markerele @recente — sar peste")
        return
    # indentarea markerului de start
    line_start = page.rfind("\n", 0, m.start()) + 1
    ind = page[line_start:m.start()]

    recente = [r for r in sorted(rows, key=lambda r: r.get("data_iso", ""), reverse=True)
               if field(r, "slug") and field(r, "cover")][:NR_RECENTE]
    items = []
    for r in recente:
        href = f"/portofoliu/{field(r, 'slug')}.html"
        attrs = img_attrs(field(r, "folder"), field(r, "cover"), SIZES_THUMB)
        alt  = esc(f"{field(r, 'titlu')} — {field(r, 'data_display')}")
        items.append(f'{ind}  <a href="{href}" title="{alt}"><img loading="lazy" {attrs} alt="{alt}" width="1200" height="900"></a>')
    block = ("<!-- @recente:start -->\n"
             f"{ind}<!-- generat de build.py din ultimele {NR_RECENTE} lucrări — nu edita aici -->\n"
             f'{ind}<div class="grid-portfolio">\n' + "\n".join(items) + "\n"
             f"{ind}</div>\n"
             f"{ind}<!-- @recente:end -->")
    new = page[:m.start()] + block + page[m.end():]
    if crlf:
        new = new.replace("\n", "\r\n")
    if new != raw:
        path.write_bytes(new.encode("utf-8"))
        print(f"  ✓ index.html — {len(items)} lucrări recente")
    else:
        print("  = index.html (lucrări recente neschimbate)")


# ── Generator portofoliu.html ─────────────────────────────────────────────────

def build_index(rows):
    """Regenerează portofoliu.html cu toate cardurile, sortate descrescător după dată."""
    sorted_rows = sorted(rows, key=lambda r: r.get("data_iso",""), reverse=True)

    cards_html = ""
    for row in sorted_rows:
        if not row.get("slug", "").strip():
            continue
        slug        = row["slug"].strip()
        datetime_at = row["datetime_attr"].strip()
        data_disp   = row["data_display"].strip()
        titlu       = row["titlu"].strip()
        serviciu    = row["serviciu"].strip()
        locatie     = (field(row, "locatie") or traseu(row))
        desc_card   = row["descriere_card"].strip()
        folder      = row.get("folder","").strip()
        cover       = row.get("cover","").strip()
        attrs       = (img_attrs(folder, cover, SIZES_THUMB) if cover
                       else 'src="/assets/img/portfolio/caz-01.jpg"')
        href        = f"/portofoliu/{slug}.html"
        alt         = f"{data_disp} – {titlu}"

        cards_html += f"""
      <article class="card">
        <a class="card__media" href="{href}">
          <img
            {attrs}
            alt="{alt}"
            loading="lazy"
            width="1200"
            height="900"
          >
        </a>
        <div class="card__body">
          <p class="card__label">
            <time datetime="{datetime_at}">{data_disp}</time> – {titlu}
          </p>
          <p class="card__desc">{desc_card}</p>
          <ul class="card__chips">
            <li>{serviciu}</li>
            <li>{locatie}</li>
          </ul>
        </div>
      </article>"""

    html = f"""<!doctype html>
<html lang="ro">
<head>
{GTM_HEAD}
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Portofoliu Prestații — Tractări Auto Brăila</title>
  <meta name="description" content="Galerie de intervenții reale: tractări auto, platformă și asistență rutieră în Brăila și Galați. Actualizat periodic.">
  <link rel="canonical" href="https://tractariautobraila.ro/portofoliu.html" />

  <!-- Open Graph / SEO -->
  <meta property="og:title" content="Portofoliu Prestații — Tractări Auto Brăila">
  <meta property="og:description" content="Galerie de intervenții reale: tractări auto, platformă și asistență rutieră în Brăila și Galați.">
  <meta property="og:type" content="website">
  <meta property="og:url" content="https://tractariautobraila.ro/portofoliu.html">
  <meta property="og:image" content="https://tractariautobraila.ro/assets/img/og-cover.png">

  <link rel="stylesheet" href="/assets/css/styles.css">
  <link rel="icon" type="image/png" sizes="192x192" href="/favicon/favicon-192.png">
  <link rel="icon" type="image/png" sizes="32x32" href="/favicon/favicon.png">
  <link rel="apple-touch-icon" href="/favicon/apple-touch-icon.png">
  <script defer src="/assets/js/main.js"></script>
  <script type="application/ld+json">
  {{
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    "itemListElement": [
      {{"@type":"ListItem","position":1,"name":"{BRAND}","item":"https://tractariautobraila.ro/"}},
      {{"@type":"ListItem","position":2,"name":"Portofoliu","item":"https://tractariautobraila.ro/portofoliu.html"}}
    ]
  }}
  </script>
</head>
<body>
{GTM_BODY}
  <div id="header-placeholder" data-active="portofoliu"></div>

  <main class="container">

    <!-- Breadcrumbs -->
    <nav aria-label="Breadcrumb">
      <ol class="breadcrumb">
        <li><a href="/">{BRAND}</a></li>
        <li>Portofoliu</li>
      </ol>
    </nav>

    <h1>Portofoliu prestații</h1>
    <p class="muted">Intervenții documentate din teren — actualizat periodic.</p>

    <section class="portfolio wall" aria-label="Intervenții documentate">
{cards_html}
    </section>

  </main>

  <div id="footer-placeholder"></div>
  {COOKIE_BANNER}
</body>
</html>
"""
    Path("portofoliu.html").write_text(apply_shared(html), encoding="utf-8")
    print("  ✓ portofoliu.html (regenerat)")


# ── Entry point ───────────────────────────────────────────────────────────────

def filtreaza_programate(rows):
    """Coloana opțională `data_publicare` (AAAA-LL-ZZ): lucrarea apare pe site abia când data a sosit.
    Gol = se publică imediat. Întoarce doar rândurile de publicat și afișează coada."""
    azi = datetime.now().strftime("%Y-%m-%d")
    publicate, in_asteptare = [], []
    for r in rows:
        dp = field(r, "data_publicare")
        m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", dp)   # acceptă și ZZ.LL.AAAA
        if m:
            dp = f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
        if dp and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dp):
            print(f"  ⚠ data_publicare invalidă la {field(r, 'slug')}: „{dp}” (format AAAA-LL-ZZ sau ZZ.LL.AAAA) — public acum")
            dp = ""
        (in_asteptare if dp and dp > azi else publicate).append((dp, r))
    if in_asteptare:
        print(f"\n⏳ {len(in_asteptare)} lucrări programate (nepublicate încă):")
        for dp, r in sorted(in_asteptare, key=lambda x: x[0]):
            slug = field(r, "slug")
            extra = "  ⚠ pagina există deja în portofoliu/ — ștearg-o dacă nu trebuie să fie online" \
                if slug and (Path("portofoliu") / f"{slug}.html").exists() else ""
            print(f"   {dp}  {field(r, 'titlu')} ({field(r, 'data_display')}){extra}")
    return [r for _, r in publicate]


def main():
    # Schimbă directorul de lucru la rădăcina proiectului
    script_dir = Path(__file__).parent
    os.chdir(script_dir)

    print("\n🚀 Build tractariautobraila.ro — portofoliu\n")

    rows = load_rows()
    if not rows:
        print("⚠ Nu am găsit rânduri în CSV. Verifică data/prestatii.csv")
        sys.exit(1)
    rows = filtreaza_programate(rows)

    print("\n📄 Generez paginile individuale...")
    Path("portofoliu").mkdir(exist_ok=True)
    for row in rows:
        if row.get("slug","").strip():
            build_page(row)

    print("\n🗂 Regenerez portofoliu.html...")
    build_index(rows)

    print("\n🏠 Lucrări recente pe pagina principală...")
    build_home_recent(rows)

    print("\n🧩 Header/footer inline în paginile din rădăcină...")
    sync_static_pages()

    print("\n🗺 Generez sitemap.xml...")
    build_sitemap(rows)

    if _opt_new:
        print(f"\n🖼 {_opt_new} imagini WebP noi în {OPT_DIR}/ (de inclus în commit)")
    raport_date_noi(rows)
    print(f"\n✅ Gata! {len(rows)} prestații procesate.")
    print("   Urmează: commit + push în GitHub Desktop.\n")


if __name__ == "__main__":
    main()
