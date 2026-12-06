"""Tiny SVG figure kit: measured text, layout checks, headless-browser render.

Text widths are measured with the same TrueType fonts the browser uses
(Segoe UI / Cascadia Mono, shipped with Windows), so `Fig.check()` can
report labels that overflow their box, overlap each other, cross a wire
or leave the canvas before anything is rendered.
"""
import html
import os
import pathlib
import shutil
import subprocess
import tempfile

from PIL import Image, ImageFont

# ---------------------------------------------------------------- palette
PAGE = "#FFFFFF"
PANEL = "#F8FAFC"
LINE = "#E2E8F0"
INK = "#0F172A"
INK2 = "#334155"
MUTED = "#475569"
FAINT = "#64748B"
GRID = "#E2E8F0"

# semantic families: (fill, stroke, strong text/accent)
SLATE = ("#F1F5F9", "#CBD5E1", "#334155")
INDIGO = ("#EEF2FF", "#A5B4FC", "#4338CA")
EMERALD = ("#ECFDF5", "#6EE7B7", "#047857")
AMBER = ("#FFFBEB", "#FCD34D", "#B45309")
CORAL = ("#FFF1F2", "#FDA4AF", "#BE123C")
CYAN = ("#ECFEFF", "#67E8F9", "#0E7490")

C_BEFORE = "#F59E0B"   # amber bars = legacy / before
C_AFTER = "#10B981"    # emerald bars = phase 3 / after
C_CORE = "#4F46E5"
C_CORAL = "#F43F5E"
C_CYAN = "#06B6D4"

SANS = "'Segoe UI', 'Inter', Roboto, Arial, sans-serif"
MONO = "'Cascadia Mono', 'JetBrains Mono', Consolas, monospace"

_WIN_FONTS = pathlib.Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_FONT_FILES = {
    (False, False): "segoeui.ttf",
    (False, True): "segoeuib.ttf",
    (True, False): "CascadiaMono.ttf",
    (True, True): "CascadiaMono.ttf",
}
_font_cache = {}


def text_width(s, size, bold=False, mono=False):
    key = (mono, bold, size)
    f = _font_cache.get(key)
    if f is None:
        f = ImageFont.truetype(str(_WIN_FONTS / _FONT_FILES[(mono, bold)]), size=int(size * 4))
        if mono and bold:
            try:
                f.set_variation_by_axes([700])
            except Exception:
                pass
        _font_cache[key] = f
    w = f.getlength(s) / 4.0 * 1.015
    if mono and bold:
        w *= 1.03
    return w


def esc(s):
    return html.escape(str(s), quote=True)


class Fig:
    def __init__(self, w, h, bg=PAGE, min_font=13):
        self.w, self.h, self.bg = w, h, bg
        self.min_font = min_font
        self.els = []
        self.texts = []      # dict(x0,y0,x1,y1,s,box)
        self.boxes = {}      # name -> (x,y,w,h)
        self.wires = []      # list of point lists (segments checked against text)
        self.markers = set()
        self.issues = []

    # ------------------------------------------------------------ primitives
    def raw(self, s):
        self.els.append(s)

    def rect(self, x, y, w, h, fill=PANEL, stroke=LINE, rx=10, sw=1.2, dash=None, name=None, opacity=None):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        o = f' fill-opacity="{opacity}"' if opacity is not None else ""
        st = f'stroke="{stroke}" stroke-width="{sw}"' if stroke else 'stroke="none"'
        self.els.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}"{o} {st}{d}/>')
        if name:
            self.boxes[name] = (x, y, w, h)
        return (x, y, w, h)

    def hatch(self, x, y, w, h, color, rx=4, name=None, bg="#FFFFFF"):
        pid = "h" + color.strip("#")
        if pid not in self.markers:
            self.markers.add(pid)
            self.els.insert(0, f'<defs><pattern id="{pid}" width="7" height="7" patternUnits="userSpaceOnUse" '
                               f'patternTransform="rotate(45)"><rect width="7" height="7" fill="{bg}"/>'
                               f'<line x1="0" y1="0" x2="0" y2="7" stroke="{color}" stroke-width="3"/></pattern></defs>')
        self.els.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="url(#{pid})" '
                        f'stroke="{color}" stroke-width="1.2"/>')
        if name:
            self.boxes[name] = (x, y, w, h)

    def text(self, x, y, s, size=14, bold=False, fill=INK, anchor="start", mono=False, box=None,
             italic=False, check=True, halo=None):
        """s: str or list of (str, {mono, bold, fill}) spans. y is the baseline."""
        spans = [(s, {})] if isinstance(s, str) else s
        width = 0.0
        parts = []
        for txt, st in spans:
            m = st.get("mono", mono)
            b = st.get("bold", bold)
            width += text_width(txt, size, b, m)
            attrs = []
            if m != mono:
                attrs.append(f'font-family="{MONO if m else SANS}"')
            if b != bold:
                attrs.append(f'font-weight="{700 if b else 400}"')
            if "fill" in st:
                attrs.append(f'fill="{st["fill"]}"')
            parts.append(f'<tspan {" ".join(attrs)}>{esc(txt)}</tspan>' if attrs else esc(txt))
        fam = MONO if mono else SANS
        it = ' font-style="italic"' if italic else ""
        if halo:
            it += f' stroke="{halo}" stroke-width="5" stroke-linejoin="round" paint-order="stroke"'
        self.els.append(
            f'<text x="{x}" y="{y}" font-family="{fam}" font-size="{size}" font-weight="{700 if bold else 400}" '
            f'fill="{fill}" text-anchor="{anchor}"{it} xml:space="preserve">{"".join(parts)}</text>')
        x0 = x if anchor == "start" else (x - width / 2 if anchor == "middle" else x - width)
        if check:
            if size < self.min_font:
                self.issues.append(f"font {size}px < {self.min_font}px: {''.join(t for t, _ in spans)!r}")
            self.texts.append(dict(x0=x0, y0=y - size * 0.78, x1=x0 + width, y1=y + size * 0.24,
                                   s="".join(t for t, _ in spans), box=box))
        return width

    def lines(self, x, y, rows, size=14, gap=None, **kw):
        gap = gap or round(size * 1.4)
        for i, r in enumerate(rows):
            self.text(x, y + i * gap, r, size=size, **kw)
        return y + (len(rows) - 1) * gap

    def _marker(self, color):
        mid = "a" + color.strip("#")
        if mid not in self.markers:
            self.markers.add(mid)
            self.els.insert(0, f'<defs><marker id="{mid}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
                               f'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" '
                               f'fill="{color}"/></marker></defs>')
        return mid

    def wire(self, pts, color=MUTED, sw=1.8, dash=None, end=True, start=False, check=True):
        mid = self._marker(color)
        d = " ".join(f"{'M' if i == 0 else 'L'}{x},{y}" for i, (x, y) in enumerate(pts))
        me = f' marker-end="url(#{mid})"' if end else ""
        ms = f' marker-start="url(#{mid})"' if start else ""
        da = f' stroke-dasharray="{dash}"' if dash else ""
        self.els.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{sw}"{da}{me}{ms} '
                        f'stroke-linejoin="round"/>')
        if check:
            self.wires.append(pts)

    def line(self, x1, y1, x2, y2, color=GRID, sw=1, dash=None):
        da = f' stroke-dasharray="{dash}"' if dash else ""
        self.els.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{sw}"{da}/>')

    def pill(self, x, y, s, fam=SLATE, size=13, mono=True, h=24, pad=9, bold=False, anchor="start", fill=None,
             stroke=None, color=None):
        w = text_width(s, size, bold, mono) + 2 * pad
        if anchor == "middle":
            x = x - w / 2
        elif anchor == "end":
            x = x - w
        self.rect(x, y, w, h, fill=fill or fam[0], stroke=stroke or fam[1], rx=h / 2, sw=1)
        self.text(x + pad, y + h / 2 + size * 0.36, s, size=size, mono=mono, bold=bold, fill=color or fam[2])
        return w

    def tag(self, x, y, s, fam, size=13):
        """Small uppercase section tag."""
        return self.pill(x, y, s, fam=fam, size=size, mono=False, bold=True, h=24, pad=10)

    def block(self, x, y, w, h, title, rows=(), fam=SLATE, name=None, title_size=16, row_size=14, tag=None,
              mono_rows=False, rx=10, sw=1.4, title_color=None):
        name = name or title
        self.rect(x, y, w, h, fill=fam[0], stroke=fam[1], rx=rx, sw=sw, name=name)
        ty = y + 26
        tx = x + 14
        if tag:
            tw = self.pill(tx, y + 10, tag, fam=fam, size=13, mono=False, bold=True, h=22, pad=8,
                           fill="#FFFFFF")
            ty = y + 54
        self.text(tx, ty, title, size=title_size, bold=True, fill=title_color or INK, box=name,
                  mono=False)
        yy = ty + round(row_size * 1.55)
        for r in rows:
            self.text(tx, yy, r, size=row_size, fill=MUTED, box=name, mono=mono_rows)
            yy += round(row_size * 1.45)
        return (x, y, w, h)

    # ------------------------------------------------------------ checks
    def check(self, margin=6):
        out = list(self.issues)
        for t in self.texts:
            if t["x0"] < margin or t["x1"] > self.w - margin or t["y0"] < margin or t["y1"] > self.h - margin:
                out.append(f"off-canvas: {t['s']!r} ({t['x0']:.0f},{t['y0']:.0f})-({t['x1']:.0f},{t['y1']:.0f})")
            if t["box"] and t["box"] in self.boxes:
                bx, by, bw, bh = self.boxes[t["box"]]
                if t["x0"] < bx + 4 or t["x1"] > bx + bw - 10 or t["y0"] < by + 2 or t["y1"] > by + bh - 2:
                    out.append(f"overflows box {t['box']!r}: {t['s']!r} x1={t['x1']:.0f} box_right={bx + bw}")
        ts = self.texts
        for i in range(len(ts)):
            a = ts[i]
            for j in range(i + 1, len(ts)):
                b = ts[j]
                if a["x0"] < b["x1"] - 1 and b["x0"] < a["x1"] - 1 and a["y0"] < b["y1"] - 1 and b["y0"] < a["y1"] - 1:
                    out.append(f"overlap: {a['s']!r} <> {b['s']!r}")
        for pts in self.wires:
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                n = max(2, int(max(abs(x2 - x1), abs(y2 - y1)) / 2))
                for t in ts:
                    hit = False
                    for k in range(n + 1):
                        px = x1 + (x2 - x1) * k / n
                        py = y1 + (y2 - y1) * k / n
                        if t["x0"] - 2 < px < t["x1"] + 2 and t["y0"] - 2 < py < t["y1"] + 2:
                            hit = True
                            break
                    if hit:
                        out.append(f"wire crosses text: {t['s']!r} on segment ({x1},{y1})-({x2},{y2})")
        return out

    # ------------------------------------------------------------ output
    def svg(self):
        body = "\n".join(self.els)
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
                f'viewBox="0 0 {self.w} {self.h}" font-family="{SANS}">'
                f'<rect width="{self.w}" height="{self.h}" fill="{self.bg}"/>\n{body}\n</svg>')

    def save(self, stem, outdir, scale=2.0, max_bytes=450_000, strict=True):
        outdir = pathlib.Path(outdir)
        issues = self.check()
        if issues:
            msg = f"[{stem}] layout issues:\n  " + "\n  ".join(issues)
            if strict:
                raise SystemExit(msg)
            print(msg)
        build = pathlib.Path(__file__).resolve().parent / "build"
        build.mkdir(parents=True, exist_ok=True)
        svg_path = build / f"{stem}.svg"
        svg_path.write_text(self.svg(), encoding="utf-8")
        page = build / f"{stem}.html"
        page.write_text(
            "<!doctype html><html><head><meta charset='utf-8'><style>html,body{margin:0;padding:0;"
            f"background:{self.bg};overflow:hidden}}svg{{display:block}}</style></head><body>"
            + self.svg() + "</body></html>", encoding="utf-8")
        png = outdir / f"{stem}.png"
        render(page, png, self.w, self.h, scale)
        optimize(png, max_bytes)
        return png


def find_browser():
    env = os.environ.get("SLIDE_FIG_BROWSER")
    if env:
        return env
    cands = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for c in cands:
        if os.path.exists(c):
            return c
    for n in ("chrome", "msedge", "chromium", "google-chrome"):
        p = shutil.which(n)
        if p:
            return p
    raise SystemExit("no Chrome/Edge found; set SLIDE_FIG_BROWSER")


def render(page, png, w, h, scale):
    browser = find_browser()
    with tempfile.TemporaryDirectory() as prof:
        tmp_png = pathlib.Path(prof) / "shot.png"
        cmd = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
               "--no-default-browser-check", "--disable-extensions", f"--user-data-dir={prof}\\p",
               f"--force-device-scale-factor={scale}", f"--window-size={w},{h}",
               "--virtual-time-budget=3000", f"--screenshot={tmp_png}", pathlib.Path(page).resolve().as_uri()]
        subprocess.run(cmd, check=True, capture_output=True, timeout=120)
        img = Image.open(tmp_png).convert("RGB")
        W, H = round(w * scale), round(h * scale)
        if img.size != (W, H):
            img = img.crop((0, 0, W, H))
        img.save(png)


def optimize(png, max_bytes):
    img = Image.open(png).convert("RGB")
    for colors in (256, 192, 128):
        q = img.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        q.save(png, optimize=True)
        if os.path.getsize(png) <= max_bytes:
            return
    raise SystemExit(f"{png} still {os.path.getsize(png)} bytes > {max_bytes}")
