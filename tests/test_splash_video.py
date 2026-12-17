"""Testes automatizados do vídeo de splash para visitantes do Google Ads na Landing Page (/)."""

import importlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
SPLASH_JS_PATH = REPO_ROOT / "static" / "splash.js"
VIDEO_PATH = REPO_ROOT / "static" / "media" / "splash-google-ads.mp4"
POSTER_PATH = REPO_ROOT / "static" / "media" / "splash-google-ads-poster.jpg"


def _load_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminSplash123!")
    monkeypatch.delenv("DATABASE_URL", raising=False)

    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    return TestClient(main.app)


def test_ativos_de_midia_existem_e_tem_tamanho_controlado():
    assert VIDEO_PATH.is_file(), f"Vídeo otimizado ausente em {VIDEO_PATH}"
    assert POSTER_PATH.is_file(), f"Poster ausente em {POSTER_PATH}"

    video_size = VIDEO_PATH.stat().st_size
    poster_size = POSTER_PATH.stat().st_size

    assert 100_000 < video_size < 15 * 1024 * 1024, f"Tamanho inesperado do vídeo: {video_size} bytes"
    assert 5_000 < poster_size < 500_000, f"Tamanho inesperado do poster: {poster_size} bytes"

    # Assinaturas básicas MP4 (ftyp) e JPEG (SOI)
    video_head = VIDEO_PATH.read_bytes()[:16]
    assert b"ftyp" in video_head
    poster_head = POSTER_PATH.read_bytes()[:3]
    assert poster_head == b"\xff\xd8\xff"


def test_http_video_range_cache_control_e_inclusao_na_landing(tmp_path, monkeypatch):
    client = _load_app(tmp_path, monkeypatch)

    # Landing inclui /static/splash.js e mantém no-cache
    r_root = client.get("/")
    assert r_root.status_code == 200
    assert r_root.headers.get("cache-control") == "no-cache"
    assert '/static/splash.js' in r_root.text

    # JS continua com no-cache
    r_js = client.get("/static/splash.js")
    assert r_js.status_code == 200
    assert r_js.headers.get("cache-control") == "no-cache"

    # Vídeo responde 200 com video/mp4 e cache público amigável
    r_vid = client.get("/static/media/splash-google-ads.mp4")
    assert r_vid.status_code == 200
    assert r_vid.headers.get("content-type", "").startswith("video/mp4")
    assert r_vid.headers.get("cache-control") == "public, max-age=86400"
    assert int(r_vid.headers.get("content-length", "0")) == VIDEO_PATH.stat().st_size

    # Suporte a Range (206 Partial Content) para seek/streaming imediato no navegador
    r_range = client.get(
        "/static/media/splash-google-ads.mp4",
        headers={"Range": "bytes=0-1023"},
    )
    assert r_range.status_code == 206
    assert r_range.headers.get("content-type", "").startswith("video/mp4")
    assert r_range.headers.get("cache-control") == "public, max-age=86400"
    assert r_range.headers.get("content-range", "").startswith("bytes 0-1023/")
    assert len(r_range.content) == 1024

    # Poster também usa cache público amigável
    r_poster = client.get("/static/media/splash-google-ads-poster.jpg")
    assert r_poster.status_code == 200
    assert r_poster.headers.get("content-type", "").startswith("image/jpeg")
    assert r_poster.headers.get("cache-control") == "public, max-age=86400"


def test_splash_js_sintaxe_deteccao_ads_session_som_e_fechamento():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    chk = subprocess.run(
        [node_bin, "--check", str(SPLASH_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert chk.returncode == 0, f"Erro de sintaxe em static/splash.js:\n{chk.stderr}"

    script = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.env.SPLASH_JS_PATH, "utf8");

function makeClassList(initial = []) {
  const s = new Set(initial);
  return {
    add(...c) { c.forEach((x) => s.add(x)); },
    remove(...c) { c.forEach((x) => s.delete(x)); },
    toggle(c, force) {
      if (force === undefined) {
        if (s.has(c)) { s.delete(c); return false; }
        s.add(c);
        return true;
      }
      if (force) s.add(c); else s.delete(c);
      return !!force;
    },
    contains(c) { return s.has(c); },
  };
}

function createDom({ withHero = true } = {}) {
  const byId = {};
  const docListeners = {};

  function makeEl(tagName) {
    const listeners = {};
    const el = {
      tagName: String(tagName || "div").toUpperCase(),
      _id: "",
      get id() { return this._id; },
      set id(v) {
        if (this._id && byId[this._id] === this) delete byId[this._id];
        this._id = String(v || "");
        if (this._id) byId[this._id] = this;
      },
      _className: "",
      get className() { return this._className; },
      set className(v) {
        this._className = String(v || "");
        this.classList = makeClassList(this._className.split(/\s+/).filter(Boolean));
      },
      classList: makeClassList(),
      style: {},
      children: [],
      parentElement: null,
      textContent: "",
      innerHTML: "",
      type: "",
      href: "",
      src: "",
      poster: "",
      autoplay: false,
      muted: false,
      volume: 1,
      playsInline: false,
      controls: false,
      preload: "",
      ended: false,
      currentTime: 0,
      playCount: 0,
      pauseCount: 0,
      _attrs: {},
      setAttribute(k, v) { this._attrs[k] = String(v); },
      getAttribute(k) { return this._attrs[k] ?? null; },
      addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
      dispatch(ev, payload = {}) {
        (listeners[ev] || []).forEach((fn) => fn(payload));
      },
      click() { this.dispatch("click", { target: this }); },
      appendChild(child) {
        child.parentElement = this;
        this.children.push(child);
        if (child.id) byId[child.id] = child;
        return child;
      },
      play() {
        this.playCount += 1;
        return Promise.resolve();
      },
      pause() {
        this.pauseCount += 1;
      },
      focus() {},
    };
    return el;
  }

  const head = makeEl("head");
  const body = makeEl("body");
  body.style.overflow = "auto";

  if (withHero) {
    const heroContainer = makeEl("div");
    const heroSignup = makeEl("a");
    heroSignup.id = "heroSignupCta";
    heroContainer.appendChild(heroSignup);
    body.appendChild(heroContainer);
  }

  const document = {
    readyState: "complete",
    head,
    body,
    activeElement: null,
    createElement: makeEl,
    getElementById(id) { return byId[id] || null; },
    addEventListener(ev, fn) { (docListeners[ev] ||= []).push(fn); },
    removeEventListener(ev, fn) {
      if (!docListeners[ev]) return;
      docListeners[ev] = docListeners[ev].filter((f) => f !== fn);
    },
    dispatchKeyDown(key) {
      (docListeners.keydown || []).slice().forEach((fn) => fn({ key }));
    },
  };

  return { document, byId };
}

function makeStorage(initial = {}) {
  const store = { ...initial };
  return {
    _store: store,
    getItem(k) { return Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null; },
    setItem(k, v) { store[k] = String(v); },
    removeItem(k) { delete store[k]; },
  };
}

function runScenario({ search = "", hash = "", initialSession = {}, withHero = true } = {}) {
  const { document, byId } = createDom({ withHero });
  const sessionStorage = makeStorage(initialSession);
  const windowObj = {
    location: { pathname: "/", search, hash },
  };
  const ctx = vm.createContext({
    window: windowObj,
    document,
    sessionStorage,
    URLSearchParams,
    Set,
    Boolean,
    String,
    Promise,
    console,
  });
  vm.runInContext(code, ctx, { filename: "static/splash.js" });
  return { windowObj, document, byId, sessionStorage };
}

// 1) Detecção de sinais de Google Ads e casos negativos
const base = runScenario();
const det = base.windowObj.__escalaSplash.detectSplashTrigger;
const detection = {
  gclid: det("?gclid=CjwKCAiA123"),
  gbraid: det("?gbraid=0AAAAAB_xyz"),
  wbraid: det("?wbraid=0AAAAAC_xyz"),
  utmGoogleCpc: det("?utm_source=Google&utm_medium=CPC"),
  utmGooglePaidSearch: det("?utm_source=google.com&utm_medium=paidsearch"),
  utmGoogleAds: det("?utm_source=google_ads"),
  utmGoogleAdsCompact: det("?utm_source=googleads"),
  utmGoogleOrganic: det("?utm_source=google&utm_medium=organic"),
  splashPreview: det("?splash=1"),
  plain: det(""),
};

// 2) Primeira visita Google Ads abre overlay muted, marca sessionStorage e trava scroll
const adsFirst = runScenario({ search: "?gclid=abc123" });
const overlay1 = adsFirst.byId.escalaSplashOverlay;
const video1 = adsFirst.byId.escalaSplashVideo;
const unmute1 = adsFirst.byId.escalaSplashUnmuteBtn;
const soundToggle1 = adsFirst.byId.escalaSplashSoundToggleBtn;
const skip1 = adsFirst.byId.escalaSplashSkipBtn;
const endedPanel1 = adsFirst.byId.escalaSplashEndedPanel;

const firstOpenSnap = {
  overlayVisible: Boolean(overlay1 && !overlay1.classList.contains("escala-splash-hidden")),
  bodyOverflowLocked: adsFirst.document.body.style.overflow,
  sessionMarked: adsFirst.sessionStorage.getItem("escala_ads_splash_seen"),
  videoSrc: video1 ? video1.src : null,
  videoPoster: video1 ? video1.poster : null,
  videoMuted: video1 ? video1.muted : null,
  videoPlaysInline: video1 ? video1.playsInline : null,
  videoControls: video1 ? video1.controls : null,
  videoPreload: video1 ? video1.preload : null,
  unmuteVisible: Boolean(unmute1 && !unmute1.classList.contains("escala-splash-hidden")),
  skipText: skip1 ? skip1.textContent : null,
  heroBtnInjected: Boolean(adsFirst.byId.heroWatchVideoBtn),
};

// 3) Clique em "Ativar som" liga áudio, chama play() e atualiza controles
unmute1.click();
const afterUnmuteSnap = {
  videoMuted: video1.muted,
  videoVolume: video1.volume,
  playCount: video1.playCount,
  unmuteHidden: unmute1.classList.contains("escala-splash-hidden"),
  toggleText: soundToggle1.textContent,
};

// 4) Evento ended mostra painel final com CTAs
video1.dispatch("ended");
const afterEndedSnap = {
  endedVisible: !endedPanel1.classList.contains("escala-splash-hidden"),
  endedSignupHref: adsFirst.byId.escalaSplashEndedSignupBtn.href,
  endedSiteText: adsFirst.byId.escalaSplashEndedSiteBtn.textContent,
};

// 5) Clique em "Pular e ir para o site" fecha, pausa vídeo e restaura overflow
skip1.click();
const afterSkipSnap = {
  overlayHidden: overlay1.classList.contains("escala-splash-hidden"),
  pauseCount: video1.pauseCount,
  bodyOverflowRestored: adsFirst.document.body.style.overflow,
};

// 6) Recarregamento na mesma sessão não repete o splash para gclid
const adsReload = runScenario({
  search: "?gclid=abc123",
  initialSession: { escala_ads_splash_seen: "1" },
});
const reloadBlocked = !adsReload.byId.escalaSplashOverlay;

// 7) ?splash=1 ignora sessionStorage e fecha com Esc
const preview = runScenario({
  search: "?splash=1",
  initialSession: { escala_ads_splash_seen: "1" },
});
const previewOpened = Boolean(
  preview.byId.escalaSplashOverlay &&
    !preview.byId.escalaSplashOverlay.classList.contains("escala-splash-hidden")
);
preview.document.dispatchKeyDown("Escape");
const previewClosedByEsc = preview.byId.escalaSplashOverlay.classList.contains("escala-splash-hidden");

// 8) Redirects legados não abrem splash nem marcam sessão
const legacyReset = runScenario({ search: "?gclid=abc", hash: "#reset-token=tok123" });
const legacyInvite = runScenario({ search: "?convite=BETA-1234&splash=1" });
const legacyBlocked = {
  resetBlocked: !legacyReset.byId.escalaSplashOverlay,
  inviteBlocked: !legacyInvite.byId.escalaSplashOverlay,
};

// 9) Visitante orgânico não abre auto, mas pode clicar no botão do Hero; sem container no Hero não quebra
const organic = runScenario();
const organicAutoOpened = Boolean(organic.byId.escalaSplashOverlay);
organic.byId.heroWatchVideoBtn.click();
const organicManualOpened = Boolean(
  organic.byId.escalaSplashOverlay &&
    !organic.byId.escalaSplashOverlay.classList.contains("escala-splash-hidden")
);
const noHero = runScenario({ withHero: false });
const noHeroSafe = !noHero.byId.heroWatchVideoBtn;

process.stdout.write(
  JSON.stringify({
    detection,
    firstOpenSnap,
    afterUnmuteSnap,
    afterEndedSnap,
    afterSkipSnap,
    reloadBlocked,
    previewOpened,
    previewClosedByEsc,
    legacyBlocked,
    organicAutoOpened,
    organicManualOpened,
    noHeroSafe,
  })
);
"""

    proc = subprocess.run(
        [node_bin, "-e", script],
        env={**os.environ, "SPLASH_JS_PATH": str(SPLASH_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node harness falhou:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    out = json.loads(proc.stdout)

    det = out["detection"]
    assert det["gclid"]["shouldOpen"] is True and det["gclid"]["force"] is False
    assert det["gbraid"]["shouldOpen"] is True and det["gbraid"]["force"] is False
    assert det["wbraid"]["shouldOpen"] is True and det["wbraid"]["force"] is False
    assert det["utmGoogleCpc"]["shouldOpen"] is True
    assert det["utmGooglePaidSearch"]["shouldOpen"] is True
    assert det["utmGoogleAds"]["shouldOpen"] is True
    assert det["utmGoogleAdsCompact"]["shouldOpen"] is True
    assert det["utmGoogleOrganic"]["shouldOpen"] is False
    assert det["splashPreview"]["shouldOpen"] is True and det["splashPreview"]["force"] is True
    assert det["plain"]["shouldOpen"] is False

    assert out["firstOpenSnap"] == {
        "overlayVisible": True,
        "bodyOverflowLocked": "hidden",
        "sessionMarked": "1",
        "videoSrc": "/static/media/splash-google-ads.mp4",
        "videoPoster": "/static/media/splash-google-ads-poster.jpg",
        "videoMuted": True,
        "videoPlaysInline": True,
        "videoControls": True,
        "videoPreload": "metadata",
        "unmuteVisible": True,
        "skipText": "Pular e ir para o site",
        "heroBtnInjected": True,
    }
    assert out["afterUnmuteSnap"] == {
        "videoMuted": False,
        "videoVolume": 1,
        "playCount": 2,
        "unmuteHidden": True,
        "toggleText": "Silenciar",
    }
    assert out["afterEndedSnap"] == {
        "endedVisible": True,
        "endedSignupHref": "/app#signup",
        "endedSiteText": "Ver o site",
    }
    assert out["afterSkipSnap"] == {
        "overlayHidden": True,
        "pauseCount": 1,
        "bodyOverflowRestored": "auto",
    }
    assert out["reloadBlocked"] is True
    assert out["previewOpened"] is True
    assert out["previewClosedByEsc"] is True
    assert out["legacyBlocked"] == {"resetBlocked": True, "inviteBlocked": True}
    assert out["organicAutoOpened"] is False
    assert out["organicManualOpened"] is True
    assert out["noHeroSafe"] is True
