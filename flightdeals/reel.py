"""Reels (pionowe wideo 1080×1920) z okazji: animowana karta Kapitana Okazji + podkład i efekty dźwiękowe.

Obraz: strona HTML z animacjami CSS; Playwright ustawia czas animacji klatka po klatce i robi zrzuty
(deterministycznie, bez nagrywania ekranu). Dźwięk: syntezowany tutaj (bez cudzej muzyki, bez praw autorskich).
Głos lektora (ElevenLabs) dochodzi osobno, gdy jest - wtedy muzyka jest ciszej.
"""
from __future__ import annotations

import array
import html
import math
import random
import subprocess
import wave
from pathlib import Path

from .public import flag
from .social import THEMES, _logo, _price

W, H, FPS = 1080, 1920, 30
RATE = 48000
LOUD = "loudnorm=I=-14:TP=-1.5:LRA=11"  # głośność jak w social media

# Oś czasu (sekundy) - wspólna dla obrazu i efektów dźwiękowych.
# Haczyk w pierwszej sekundzie: miasto widać już w 1. klatce (ujemne opóźnienie), cena wpada po pół sekundy.
T_CITY, T_PRICE, T_STICKER, T_PILLS, T_END = -0.25, 0.55, 1.3, 1.95, 7.0
MIN_LEN = 10.0


def duration(voice_seconds: float = 0) -> float:
    return max(MIN_LEN, voice_seconds + 1.6)


def _endbox(cfg: dict, ch: str) -> str:
    """Plansza końcowa: strona do wpisania (bez Telegrama też działa), mniejszym drukiem kanał."""
    e = html.escape
    url = (cfg.get("site", {}).get("public_url") or "").rstrip("/").split("://")[-1]
    if not url:
        return f"<div>Linki do biletów na Telegramie</div><b>t.me/{e(ch)}</b>"
    return f"<div>Bilety i aktualne ceny</div><b>{e(url)}</b><small>alerty na Telegramie: t.me/{e(ch)}</small>"


def reel_html(cfg: dict, p: dict, total: float = MIN_LEN, video: bool = False) -> str:
    """video=True: przezroczyste tło (pod spodem wideo z miasta) z barwnym, przyciemnionym filtrem."""
    bg, accent, badge = THEMES[p["kind"]]
    if p.get("error"):
        badge = "⚡ BŁĄD CENOWY"
    e = html.escape
    city = p["city"]
    size = 215 if len(city) <= 8 else 170 if len(city) <= 11 else 136 if len(city) <= 14 else 108
    price = _price(p["price"])
    psize = 290 if len(price) <= 3 else 205 if len(price) <= 5 else 175
    stk = 240 if len(price) <= 3 else 215
    ch = cfg.get("channel", {}).get("username", "kapitanokazja")
    end = T_END if total <= MIN_LEN else total - 3.0
    sticker = ""
    if p.get("usual"):
        pct = round((1 - p["price"] / p["usual"]) * 100)
        sticker = f'<div class="sticker"><b>-{pct}%</b><span>zwykle<br><s>{_price(p["usual"])} zł</s></span></div>'
    pills = "".join(f'<div class="pill" style="animation-delay:{T_PILLS + i * 0.4:.2f}s"><i>{ic}</i>{e(t)}</div>'
                    for i, (ic, t) in enumerate(p["pills"][:4]))
    if p.get("warn"):
        pills += (f'<div class="pill warn" style="animation-delay:{T_PILLS + len(p["pills"][:4]) * 0.4:.2f}s">'
                  f'<i>⚠️</i>{e(p["warn"])}</div>')
    sub = e(p["from"]) + (f' <span class="dot">•</span> {e(p["stops"])}' if p.get("stops") else "")
    icon, word = badge.split(" ", 1)
    route = "M -80 1800 C 320 1730, 700 1640, 1180 1420"
    video_css = ""
    if video:  # wideo prześwituje przez kolor marki; pod tekstem ciemniej; na końcu pełny kolor pod planszę
        video_css = f"""
.bg{{opacity:.4;animation:drift {total}s linear both,cover .6s ease-in {end}s both}}
@keyframes cover{{to{{opacity:.97}}}}
.shade{{position:absolute;inset:0;background:linear-gradient(180deg,rgba(10,8,30,.45) 0%,rgba(10,8,30,.2) 30%,
 rgba(10,8,30,.35) 60%,rgba(10,8,30,.6) 100%);animation:fade-out .6s ease-in {end}s both}}
@keyframes fade-out{{to{{opacity:0}}}}
.city,.price,.from,.rt{{text-shadow:0 4px 30px rgba(0,0,0,.45),0 2px 6px rgba(0,0,0,.35)}}
.pill{{background:rgba(20,16,50,.42);backdrop-filter:blur(6px)}}"""
    return f"""<!DOCTYPE html><html lang="pl"><head><meta charset="utf-8"><style>
*{{margin:0;padding:0;box-sizing:border-box}}
html,body{{width:{W}px;height:{H}px}}
body{{font-family:"Inter",sans-serif;color:#fff;overflow:hidden;background:{"transparent" if video else "#1d1b3a"}}}
i{{font-style:normal;font-family:"Noto Color Emoji"}}
.bg{{position:absolute;inset:-12%;background:{bg};animation:drift {total}s linear both}}{video_css}
@keyframes drift{{from{{transform:scale(1) rotate(0)}}to{{transform:scale(1.12) rotate(-3deg)}}}}
.route{{position:absolute;inset:0}}
.route path{{fill:none;stroke:rgba(255,255,255,.22);stroke-width:8;stroke-dasharray:2 28;stroke-linecap:round}}
.plane{{position:absolute;left:0;top:0;font-size:84px;offset-path:path("{route}");offset-rotate:auto 45deg;
 animation:fly 6.2s cubic-bezier(.45,.05,.55,.95) 0s both;filter:drop-shadow(0 8px 14px rgba(0,0,0,.25))}}
@keyframes fly{{from{{offset-distance:0%}}to{{offset-distance:100%}}}}
.main{{position:absolute;z-index:2;left:80px;right:80px;top:250px;animation:out .55s ease-in {end}s both}}
@keyframes out{{to{{opacity:0;transform:translateY(-60px) scale(.94)}}}}
.top{{display:flex;align-items:center;gap:22px;animation:down .6s cubic-bezier(.2,.9,.3,1.2) -.3s both}}
@keyframes down{{from{{opacity:0;transform:translateY(-70px)}}}}
.top img{{width:120px;height:120px;border-radius:50%;border:6px solid #fff;box-shadow:0 6px 18px rgba(0,0,0,.2)}}
.brand{{font-weight:900;font-size:42px;line-height:1.05;letter-spacing:-.5px}}
.brand small{{display:block;font-weight:600;font-size:29px;opacity:.9;letter-spacing:0;margin-top:4px}}
.badge{{margin-left:auto;background:#fff;color:{accent};font-weight:900;font-size:36px;padding:16px 28px;border-radius:999px;
 box-shadow:0 6px 18px rgba(0,0,0,.15);white-space:nowrap;animation:pop .5s cubic-bezier(.3,1.6,.5,1) .1s both}}
@keyframes pop{{from{{opacity:0;transform:scale(.3)}}}}
.dest{{margin-top:84px}}
.flag{{font-size:104px;line-height:1;animation:pop .5s cubic-bezier(.3,1.6,.5,1) {T_CITY}s both;transform-origin:left center}}
.city{{font-family:"Inter Display","Inter";font-weight:900;font-size:{size}px;line-height:.95;letter-spacing:-.03em;margin-top:16px;
 text-shadow:0 6px 24px rgba(0,0,0,.18);animation:rise .55s cubic-bezier(.2,.9,.3,1.15) {T_CITY + .1:.2f}s both}}
@keyframes rise{{from{{opacity:0;transform:translateY(80px)}}}}
.from{{font-size:54px;font-weight:700;margin-top:20px;opacity:.97;animation:fade .5s ease-out {T_CITY + .5:.2f}s both}}
@keyframes fade{{from{{opacity:0;transform:translateX(-30px)}}}}
.from .dot{{opacity:.6;margin:0 6px}}
.pricebox{{display:flex;align-items:center;gap:20px;margin-top:76px}}
.price{{font-family:"Inter Display","Inter";font-weight:900;font-size:{psize}px;line-height:.82;letter-spacing:-.045em;
 text-shadow:0 10px 34px rgba(0,0,0,.2);white-space:nowrap;transform-origin:left center;
 animation:slam .45s cubic-bezier(.2,.8,.3,1) {T_PRICE}s both,beat 1.6s ease-in-out {T_PRICE + 2.2:.2f}s 3}}
@keyframes slam{{0%{{opacity:0;transform:scale(2.3)}}70%{{opacity:1;transform:scale(.95)}}100%{{transform:scale(1)}}}}
@keyframes beat{{50%{{transform:scale(1.05)}}}}
.price .sp{{display:inline-block;width:.2em}}
.price small{{font-size:{psize // 2}px;letter-spacing:-.02em;margin-left:12px}}
.rt{{font-size:52px;font-weight:800;margin-top:22px;opacity:.97;animation:fade .4s ease-out {T_PRICE + .45:.2f}s both}}
.sticker{{flex:none;margin-left:auto;width:{stk}px;height:{stk}px;border-radius:50%;background:#ffe14d;color:#1d1b3a;
 display:flex;flex-direction:column;align-items:center;justify-content:center;transform:rotate(10deg);
 box-shadow:0 10px 26px rgba(0,0,0,.25);border:7px solid #fff;animation:stick .55s cubic-bezier(.3,1.7,.5,1) {T_STICKER}s both}}
@keyframes stick{{from{{opacity:0;transform:rotate(-200deg) scale(0)}}}}
.sticker b{{font-family:"Inter Display","Inter";font-weight:900;font-size:{stk * 68 // 240}px;letter-spacing:-.04em;line-height:1}}
.sticker span{{font-size:{stk * 29 // 240}px;font-weight:700;text-align:center;line-height:1.15;margin-top:4px}}
.pills{{display:flex;flex-direction:column;align-items:flex-start;gap:20px;margin-top:76px}}
.pill{{background:rgba(255,255,255,.17);border:2px solid rgba(255,255,255,.33);border-radius:999px;
 padding:17px 34px 17px 26px;font-size:42px;font-weight:650;display:flex;align-items:center;gap:16px;
 animation:slide .5s cubic-bezier(.2,.9,.3,1.1) both}}
@keyframes slide{{from{{opacity:0;transform:translateX(-120%)}}}}
.pill i{{font-size:40px}}
.pill.warn{{background:rgba(255,225,77,.22);border-color:rgba(255,225,77,.6)}}
.endcard{{position:absolute;left:70px;right:70px;top:360px;display:flex;flex-direction:column;align-items:center;text-align:center}}
.endcard img{{width:380px;height:380px;border-radius:50%;border:10px solid #fff;box-shadow:0 14px 40px rgba(0,0,0,.25);
 animation:pop .6s cubic-bezier(.3,1.6,.5,1) {end + .35:.2f}s both}}
.endcard h2{{font-family:"Inter Display","Inter";font-weight:900;font-size:104px;letter-spacing:-.02em;margin-top:50px;
 animation:rise .5s cubic-bezier(.2,.9,.3,1.15) {end + .55:.2f}s both}}
.endcard .deal{{font-size:58px;font-weight:800;margin-top:18px;animation:rise .5s cubic-bezier(.2,.9,.3,1.15) {end + .65:.2f}s both}}
.endcard .box{{margin-top:56px;background:#fff;color:#1d1b3a;border-radius:36px;padding:40px 54px;
 box-shadow:0 12px 34px rgba(0,0,0,.2);animation:rise .5s cubic-bezier(.2,.9,.3,1.15) {end + .75:.2f}s both}}
.endcard .box div{{font-size:46px;font-weight:650;line-height:1.3}}
.endcard .box b{{display:block;font-size:66px;font-weight:900;color:{accent};margin-top:6px}}
.endcard .box small{{display:block;font-size:36px;font-weight:650;margin-top:14px;opacity:.75}}
.endcard p{{font-size:52px;font-weight:800;margin-top:56px;animation:fade .5s ease-out {end + 1.1:.2f}s both}}
</style></head><body>
<div class="bg"></div>{'<div class="shade"></div>' if video else ''}
<svg class="route" viewBox="0 0 {W} {H}"><path d="{route}"/></svg>
<div class="plane"><i>✈️</i></div>
<div class="main">
 <div class="top"><img src="{_logo()}"><div class="brand">Kapitan Okazja<small>tanie loty z Polski</small></div>
  <div class="badge"><i>{icon}</i> {e(word)}</div></div>
 <div class="dest"><div class="flag"><i>{flag(p["country"])}</i></div>
  <div class="city">{e(city)}</div><div class="from">{sub}</div></div>
 <div class="pricebox"><div><div class="price">{price.replace(" ", '<span class="sp"></span>')}<small>zł</small></div>
  <div class="rt">w obie strony</div></div>{sticker}</div>
 <div class="pills">{pills}</div>
</div>
<div class="endcard"><img src="{_logo()}"><h2>Lecisz? <i>✈️</i></h2>
 <div class="deal">{e(city)} <i>{flag(p["country"])}</i> za {price} zł</div>
 <div class="box">{_endbox(cfg, ch)}</div>
 <p><i>📤</i> Wyślij temu, z kim lecisz</p></div>
</body></html>"""


# --- dźwięk ----------------------------------------------------------------------------------

def _env(t: float, a: float, d: float) -> float:
    return t / a if t < a else math.exp(-(t - a) / d)


def soundtrack(total: float, music: float = 0.5, seed: int = 7) -> array.array:
    """Wesoły podkład (112 BPM, akordy C-G-Am-F) + efekty zgrane z osią czasu. Mono, 48 kHz, float."""
    rnd = random.Random(seed)
    n = int(total * RATE)
    out = array.array("f", bytes(4 * n))
    beat = 60 / 112

    def add(start: float, length: float, fn, gain: float):
        i0 = int(start * RATE)
        for i in range(max(0, i0), min(n, i0 + int(length * RATE))):
            out[i] += gain * fn((i - i0) / RATE)

    chords = [(261.63, 329.63, 392.0), (196.0, 246.94, 293.66), (220.0, 261.63, 329.63), (174.61, 220.0, 261.63)]
    bars = int(total / (4 * beat)) + 1
    for b in range(bars):
        c = chords[b % 4]
        for k in range(4):  # stopa na każdą ćwierćnutę, akord na 1 i 3, hi-hat na „i”
            t0 = (b * 4 + k) * beat
            add(t0, 0.25, lambda t: math.sin(2 * math.pi * (55 + 90 * math.exp(-t * 30)) * t) * math.exp(-t * 14), .55 * music)
            add(t0 + beat / 2, 0.06, lambda t: (rnd.random() * 2 - 1) * math.exp(-t * 70), .10 * music)
            if k in (0, 2):
                for f in c:
                    add(t0, beat * 1.8, lambda t, f=f: (math.sin(2 * math.pi * f * t) + .3 * math.sin(4 * math.pi * f * t))
                        * _env(t, .01, .35), .07 * music)
            add(t0, beat * .9, lambda t, f=c[0] / 2: math.sin(2 * math.pi * f * t) * _env(t, .01, .18), .22 * music)

    def whoosh(t0: float, length: float = .5, gain: float = .35):
        state = [0.0]

        def fn(t):
            state[0] = .92 * state[0] + .08 * (rnd.random() * 2 - 1)  # szum filtrowany
            return state[0] * math.sin(math.pi * t / length) ** 2 * 3
        add(t0, length, fn, gain)

    def ding(t0: float, f: float = 1318.5, gain: float = .28):
        add(t0, 1.2, lambda t: (math.sin(2 * math.pi * f * t) + .5 * math.sin(2 * math.pi * f * 1.5 * t)) * _env(t, .003, .3), gain)

    def pop(t0: float, gain: float = .4):
        add(t0, .12, lambda t: math.sin(2 * math.pi * (900 - 5000 * t) * t) * math.exp(-t * 35), gain)

    end = T_END if total <= MIN_LEN else total - 3.0
    whoosh(0)
    ding(T_PRICE)
    ding(T_PRICE + .09, 1975.5, .16)
    pop(T_STICKER + .05)
    for i in range(4):
        pop(T_PILLS + .05 + i * .4, .18)
    whoosh(end - .05, .6)
    ding(end + .4, 1567.98, .22)

    fade_in, fade_out = int(.25 * RATE), int(.8 * RATE)
    peak = max(1e-6, max(abs(x) for x in out))
    for i in range(n):
        g = min(1.0, i / fade_in, (n - i) / fade_out) * (.9 / peak if peak > .9 else 1)
        out[i] *= g
    return out


def write_wav(samples: array.array, path: Path) -> None:
    pcm = array.array("h", (int(max(-1.0, min(1.0, x)) * 32767) for x in samples))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())


# --- składanie --------------------------------------------------------------------------------

def render(cfg: dict, p: dict, out: Path, voice: Path | None = None, voice_seconds: float = 0, page=None,
           background: Path | None = None) -> Path:
    """Gotowe MP4 (H.264 + AAC) w `out`. `page` = otwarta strona Playwright (albo startujemy własną).
    background = wideo z miasta pod spodem (klatki wtedy z przezroczystym tłem, składa je ffmpeg)."""
    total = duration(voice_seconds)
    work = out.with_suffix("")
    frames = work / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    own = None
    if page is None:
        from playwright.sync_api import sync_playwright
        own = sync_playwright().start()
        browser = own.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
    try:
        page.set_content(reel_html(cfg, p, total, video=background is not None), wait_until="load")
        page.wait_for_timeout(400)
        page.evaluate("document.getAnimations().forEach(a => a.pause())")
        for k in range(int(total * FPS)):
            page.evaluate(f"document.getAnimations().forEach(a => a.currentTime = {k * 1000 / FPS})")
            if background is not None:
                page.screenshot(path=str(frames / f"{k:04d}.png"), type="png", omit_background=True)
            else:
                page.screenshot(path=str(frames / f"{k:04d}.jpg"), type="jpeg", quality=92)
    finally:
        if own:
            own.stop()
    music = soundtrack(total, music=.22 if voice else .5)
    write_wav(music, work / "music.wav")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS),
           "-i", str(frames / ("%04d.png" if background is not None else "%04d.jpg")), "-i", str(work / "music.wav")]
    video = "0:v"
    graph = []
    if background is not None:  # wideo z miasta: kadr 9:16, 30 kl./s, zapętlone do długości reelsa, pod klatkami
        cmd += ["-stream_loop", "-1", "-i", str(background)]
        graph.append(f"[2:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps={FPS},"
                     f"trim=duration={total},setpts=PTS-STARTPTS[bg];[bg][0:v]overlay=0:0:format=auto,format=yuv420p[vo]")
        video = "[vo]"
    if voice:
        vi = 3 if background is not None else 2
        cmd += ["-i", str(voice)]
        graph.append(f"[{vi}:a]adelay=400|400,volume=1.6[v];[1:a][v]amix=inputs=2:normalize=0," + LOUD + "[a]")
        audio = "[a]"
    else:
        graph.append("[1:a]" + LOUD + "[a]")
        audio = "[a]"
    cmd += ["-filter_complex", ";".join(graph), "-map", video, "-map", audio, "-t", f"{total}"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-profile:v", "high",
            "-c:a", "aac", "-b:a", "128k", "-ar", str(RATE), "-ac", "2", "-shortest", "-movflags", "+faststart", str(out)]
    subprocess.run(cmd, check=True)
    return out
