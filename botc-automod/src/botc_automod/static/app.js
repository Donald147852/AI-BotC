"use strict";
// Clocktower Automod browser client. The server sends a personal view;
// this file only renders it and sends the player's actions back.

// 中文显示映射：原始枚举/ID 保持不变，仅用于前端展示。
const EDITION_ZH = { tb: "暗流涌动", bmr: "黯月初升", snv: "梦殒春宵" };
const TYPE_ZH = { townsfolk: "镇民", outsider: "外来者", minion: "爪牙", demon: "恶魔" };
const TEAM_ZH = { good: "善良", evil: "邪恶" };

const app = document.getElementById("app");
const toastEl = document.getElementById("toast");
let S = null;               // latest state from the server
let ws = null, wsTries = 0, wsOpen = false;
let almanac = null;
const ui = { modal: null, page: "town", settingsOpen: false, picks: [], taskId: null, nominate: null,
             form: {}, editions: null, narratorHistory: [], narratorTotal: 0, narratorLoading: false,
             grid: null, lastLog: 0, seenTask: null, pendingRender: false, voice: null, result: false };

// ---------- helpers ----------
const esc = s => String(s ?? "").replace(/[&<>"']/g, c =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const session = {
  get() { try { return JSON.parse(localStorage.getItem("botc") || "null"); } catch { return null; } },
  set(v) { try { localStorage.setItem("botc", JSON.stringify(v)); } catch {} tokens.add(v.token); },
  clear() { try { localStorage.removeItem("botc"); } catch {} },
};
// Every player token this browser has held. After a pause the server knows
// the player by it, so they go straight back to their seat.
const tokens = {
  all() { try { return JSON.parse(localStorage.getItem("botc-tokens") || "[]"); } catch { return []; } },
  add(t) { try { localStorage.setItem("botc-tokens", JSON.stringify([t, ...tokens.all().filter(x => x !== t)].slice(0, 30))); } catch {} },
};
const ICON = {
  trash: `<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>`,
  gear: `<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zm-2-5h4l.7 2.5 2.1 1.2 2.5-.7 2 3.4-1.8 1.9v2.4l1.8 1.9-2 3.4-2.5-.7-2.1 1.2L14 22h-4l-.7-2.5-2.1-1.2-2.5.7-2-3.4 1.8-1.9v-2.4L2.7 9.4l2-3.4 2.5.7 2.1-1.2z"/></svg>`,
  folder: `<svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2.5h8.5A1.5 1.5 0 0 1 21 9v9.5a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z"/></svg>`,
};
// A pop-up that asks a yes/no question. Resolves true for yes.
function ask(question, yes = "是", no = "否") {
  return new Promise(done => {
    const el = document.createElement("div");
    el.className = "modal";
    el.innerHTML = `<div class="box" role="dialog" aria-modal="true"><p>${esc(question)}</p>
      <div class="row"><button class="grow" data-a="0">${esc(no)}</button><button class="primary grow" data-a="1">${esc(yes)}</button></div></div>`;
    el.addEventListener("click", ev => {
      const b = ev.target.closest("[data-a]");
      if (!b && ev.target !== el) return;
      el.remove(); done(b?.dataset.a === "1");
    });
    document.body.appendChild(el);
    el.querySelector('[data-a="0"]').focus();
  });
}
// Save a response from the server as a file on this device.
async function download(r) {
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "下载失败");
  const name = /filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "")?.[1] || "game.md";
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob()); a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function toast(msg, kind = "") {
  toastEl.textContent = msg; toastEl.className = kind; toastEl.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (toastEl.hidden = true), 3500);
}
function send(msg) {
  if (ws && wsOpen) ws.send(JSON.stringify(msg));
  else toast("未连接，正在重连…");
}
async function api(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" },
                                       body: JSON.stringify(body) } : {});
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || "请求失败");
  return j;
}
const byId = id => S.players.find(p => p.id === id);
const nameOf = id => byId(id)?.name ?? "?";
const fv = (id, def = "") => ui.form[id] ?? def;
const opt = (id, value, label, def) => `<option value="${esc(value)}" ${fv(id, def) === value ? "selected" : ""}>${esc(label)}</option>`;
const playerSelect = (id, ids, blank = false) => `<select id="${id}">${blank ? opt(id, "", "—", "") : ""}${
  ids.map(x => opt(id, x, nameOf(x), blank ? "" : ids[0])).join("")}</select>`;
const roleSelect = (id, roles, blank = false) => `<select id="${id}">${blank ? opt(id, "", "—", "") : ""}${
  roles.map(r => opt(id, r.id, r.name, blank ? "" : roles[0]?.id)).join("")}</select>`;
const alivePlayers = () => S.players.filter(p => p.seat != null && p.alive).map(p => p.id);
const fmt = t => t == null ? "" : `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;

// ---------- sound and vibration ----------
// Short tones made in the browser (no audio files), and phone vibration.
// Only public moments make a sound: every phone hears the same thing at the
// same time. Night tasks only vibrate, and every player gets a night task.
const feel = {
  get() { const d = { sound: true, vibrate: true, popups: true, dmBuzz: false, voice: true, rate: "normal" };
          try { return { ...d, ...JSON.parse(localStorage.getItem("botc-feel") || "{}") }; } catch { return d; } },
  set(k, v) { try { localStorage.setItem("botc-feel", JSON.stringify({ ...feel.get(), [k]: v })); } catch {} },
};

// ---------- 配音：把该念的台词读出来 ----------
// The browser's own speech synthesis: no audio file, no server, no dependency, and it
// still works with the internet off - the same reason the tones below are made here.
// The voice is whatever the phone has installed, so the host's phone decides how the
// story sounds, and that is the one thing about this feature that cannot be tested
// without holding the phone.
const speech = {
  list: null,                 // voices; refetched on `voiceschanged`, see voices()
  q: [], at: 0, gen: 0,       // the lines left to read; ui.voice is the one being read
  supported: () => !!window.speechSynthesis && "SpeechSynthesisUtterance" in window,
  // What the buttons are drawn on: the browser can speak AND the player has not turned it
  // off. A button that does nothing when tapped is worse than no button at all. The
  // settings card asks supported() instead, or switching it off would hide the switch.
  enabled: () => !!window.speechSynthesis && "SpeechSynthesisUtterance" in window && !!feel.get().voice,
  voices() {
    if (this.list === null) {
      // iOS returns an empty list until its voices are loaded, and caching that empty
      // answer is how you end up with no voice at all. So the list is dropped whenever
      // the browser says it changed, and every entry point is a tap - by which time it
      // is usually populated.
      try { this.list = speechSynthesis.getVoices() || []; } catch { this.list = []; }
    }
    return this.list;
  },
  pick() {
    const zh = this.voices().map(v => ({ v, tag: (v.lang || "").toLowerCase().replace("_", "-") }))
                            .filter(x => x.tag.startsWith("zh"));
    if (!zh.length) return null;         // no Chinese voice: let the browser fall back on its own
    const rank = x => (x.tag.startsWith("zh-cn") ? 0 : 1) + (x.v.localService ? 0 : 2);
    return zh.sort((a, b) => rank(a) - rank(b))[0].v;
  },
  // Read one line. `onend` fires either way - finished, cut short or failed - so the
  // caller can always move on.
  say(text, onend) {
    if (!this.enabled()) { onend && onend(); return; }
    let u;
    try { u = new SpeechSynthesisUtterance(String(text)); } catch { onend && onend(); return; }
    u.lang = "zh-CN";                   // what is being read; `voice` below is who reads it
    const v = this.pick();
    if (v) u.voice = v;
    u.rate = { slow: .85, normal: 1, fast: 1.2 }[feel.get().rate] ?? 1;
    const done = () => { u.onend = u.onerror = null; onend && onend(); };
    u.onend = done;
    u.onerror = done;                   // a cancelled line must not stall the queue
    speechSynthesis.speak(u);
  },
  // Read a list of lines, oldest first. Each line is its own utterance rather than one
  // long one: iOS truncates long utterances, and a re-render in the middle would lose a
  // highlight, so anything that goes wrong still leaves the rest of the list readable.
  read(lines) {
    this.stop();
    const g = ++this.gen;               // every callback from here on carries g; a stale
    this.q = lines; this.at = 0;        // one (from the line stop() just cancelled) bails
    this.step(g);
  },
  step(g) {
    clearTimeout(this.wd);
    if (g !== this.gen) return;
    if (this.at >= this.q.length) { this.q = []; ui.voice = null; render(); return; }
    const line = this.q[this.at], i = this.at;
    ui.voice = line.id; render();
    // Some builds never fire the end event. A line still on the same index long after it
    // could possibly have finished is moved on from rather than left to stall the list.
    // Set before speaking and matched on the index, so a late one can never re-run a line
    // that has already been read.
    const len = String(line.text).length, rate = { slow: .85, normal: 1, fast: 1.2 }[feel.get().rate] ?? 1;
    this.wd = setTimeout(() => { if (g === this.gen && this.at === i) this.step(g); },
                         len / (5 * rate) * 1000 + 4000);
    this.say(line.text, () => { this.at++; this.step(g); });
  },
  stop() {
    this.gen++;                         // any in-flight callback is now stale
    this.q = []; this.at = 0;
    clearTimeout(this.wd);
    if (ui.voice != null) { ui.voice = null; render(); }
    try { if (this.supported()) speechSynthesis.cancel(); } catch {}
  },
  // A small button on one line: read just that line.
  one(what, id) {
    if (!this.enabled()) return "";
    return `<button class="say" data-act="voiceone" data-what="${what}" data-id="${id}" title="朗读这一句">🔊</button>`;
  },
};
if (speech.supported() && speechSynthesis.addEventListener)
  speechSynthesis.addEventListener("voiceschanged", () => { speech.list = null; });

// The line being read out, as a class. Drawn from state rather than toggled on a live
// element: render() rebuilds the whole page on every update from the server, so a class
// set on the old DOM would be lost the moment anything else changed.
const vcls = id => ui.voice === id ? "speaking" : "";

// Every readable line on a page, oldest first. The script is displayed newest first but
// read in the order things happened, so the two orders are built separately on purpose -
// and `slice(-8)` rather than `reverse().slice(0, 8)` is what keeps the reading order
// chronological while still covering the same eight lines the card shows.
function voiceLines(what) {
  if (what === "script" && S?.host) return S.host.script.slice(-8)
      .map(e => ({ id: String(e.n), text: e.text }));
  const n = S?.narration || {};
  if (what === "story") return (n.story || []).map((t, i) => ({ id: "s" + i, text: t }));
  if (what === "facts") return (n.facts || []).map((t, i) => ({ id: "f" + i, text: t }));
  return [];
}

// The one stop button, drawn once per page. While anything is being read the read
// buttons step aside: the host should never be one tap away from two voices at once.
function speechStop() {
  if (!speech.enabled() || ui.voice == null) return "";
  return `<button class="small" data-act="voicestop">■ 停止朗读</button>`;
}

// The button that reads a whole list of lines.
function speechButtons(what, label) {
  if (!speech.enabled() || ui.voice != null) return "";
  if (!voiceLines(what).length) return "";
  return `<button class="small" data-act="voiceread" data-what="${what}">🔊 ${label}</button>`;
}
let audio = null;
function unlockAudio() {   // browsers allow sound only after the player touches the page
  try {
    audio = audio || new (window.AudioContext || window.webkitAudioContext)();
    if (audio.state === "suspended") audio.resume();
  } catch {}
}
document.addEventListener("pointerdown", unlockAudio, { capture: true });
// Each sound: a list of [frequency Hz, start s, length s, wave, volume].
const SOUNDS = {
  night:       [[392, 0, .5, "sine", .25], [311, .35, .6, "sine", .25], [262, .8, 1.1, "sine", .25]],
  dawn:        [[523, 0, .35, "triangle", .2], [659, .2, .35, "triangle", .2], [784, .4, .7, "triangle", .2]],
  narrator:    [[784, 0, .15, "triangle", .25], [988, .15, .15, "triangle", .25], [1319, .3, .5, "triangle", .25]],
  day:         [[659, 0, .25, "sine", .2], [880, .18, .5, "sine", .2]],
  nominations: [[440, 0, .12, "square", .08], [554, .14, .12, "square", .08], [659, .28, .3, "square", .08]],
  nominated:   [[196, 0, .12, "square", .12], [196, .18, .12, "square", .12]],
  vote:        [[880, 0, .1, "square", .08], [880, .15, .1, "square", .08], [1175, .3, .3, "square", .08]],
  warn:        [[988, 0, .12, "sine", .2], [988, .2, .12, "sine", .2]],
  tick:        [[1400, 0, .05, "square", .06]],
  end:         [[523, 0, 1.2, "sine", .15], [659, .1, 1.1, "sine", .15], [784, .2, 1, "sine", .15]],
  chat:        [[1047, 0, .08, "sine", .12], [1319, .07, .12, "sine", .12]],
};
const BUZZ = { night: [300], dawn: [80, 60, 80], narrator: [120, 60, 120, 60, 400], nominations: [60],
               nominated: [150], vote: [80, 60, 80], warn: [200], tick: [30], end: [400], chat: [40], dm: [40, 40, 40] };
function cue(name) {
  const f = feel.get();
  if (f.vibrate && BUZZ[name] && navigator.vibrate) navigator.vibrate(BUZZ[name]);
  if (!f.sound || !audio || audio.state !== "running") return;
  const t0 = audio.currentTime + .02;
  for (const [hz, at, len, wave, vol] of SOUNDS[name] || []) {
    const o = audio.createOscillator(), g = audio.createGain();
    o.type = wave; o.frequency.value = hz;
    g.gain.setValueAtTime(0, t0 + at);
    g.gain.linearRampToValueAtTime(vol, t0 + at + .01);
    g.gain.exponentialRampToValueAtTime(.001, t0 + at + len);
    o.connect(g).connect(audio.destination);
    o.start(t0 + at); o.stop(t0 + at + len + .05);
  }
}
// ---------- jump scares (host options "scares" and "pipe", scares.py) ----------
// The server plans each scare at a random moment of the day. The phone shows it only
// when nothing needs the player, and each scare only once (botc-scared).
const SCARE_FACES = ["👁️", "💀", "👻", "🕷️", "🩸", "🤡", "🧟", "😱", "🦇", "🪦", "🧛", "👹"];
const SCARE_LINES = ["我能看见你。", "别回头看。", "你为什么让我进来？", "它已经在这栋房子里了。",
  "你忘了锁门。", "笑一个。我就站在你背后。", "坐在你旁边的是谁？",
  "你的朋友里有一个不是朋友。", "它知道你坐在哪儿。", "你听见了吗？",
  "昨晚你可不是一个人。", "再数一遍玩家。"];
const scared = {
  get() { try { return JSON.parse(localStorage.getItem("botc-scared") || "[]"); } catch { return []; } },
  add(id) { const k = `${S.game.code}:${id}`; scared.mem.add(k);
            try { localStorage.setItem("botc-scared", JSON.stringify([...scared.get(), k].slice(-50))); } catch {} },
  has(id) { const k = `${S.game.code}:${id}`; return scared.mem.has(k) || scared.get().includes(k); },
  mem: new Set(), due: new Map(),
};
// Night 1 shows the character before the night task (see nightView). Remembered
// per game and player, so a phone that reloads mid-night is not asked again.
const roleSeen = {
  get() { try { return JSON.parse(localStorage.getItem("botc-role") || "[]"); } catch { return []; } },
  add() { const k = `${S.game.code}:${S.me.id}`; roleSeen.mem.add(k);
          try { localStorage.setItem("botc-role", JSON.stringify([...roleSeen.get(), k].slice(-50))); } catch {} },
  has() { const k = `${S.game.code}:${S.me.id}`; return roleSeen.mem.has(k) || roleSeen.get().includes(k); },
  mem: new Set(),
};
function planScares() {
  const now = Date.now(), keep = new Set();
  for (const sc of S?.me.scares || []) {
    keep.add(sc.id);
    if (!scared.due.has(sc.id)) scared.due.set(sc.id, { ...sc, when: now + sc.in * 1000 });
  }
  for (const id of scared.due.keys()) if (!keep.has(id)) scared.due.delete(id);
}
const scareFree = () => S && ["day", "nominations", "defense"].includes(S.game.phase) && S.game.stage !== "narration"
  && !S.task && document.visibilityState === "visible" && !document.getElementById("scare");
setInterval(() => {
  if (!scareFree()) return;
  for (const [id, sc] of scared.due) {
    if (Date.now() < sc.when || scared.has(id)) continue;
    scared.add(id); scared.due.delete(id);
    (sc.kind === "pipe" ? pipeSound : scareScreen)();
    return;
  }
}, 1000);
function noise(len) {
  const b = audio.createBuffer(1, audio.sampleRate * len, audio.sampleRate), d = b.getChannelData(0);
  for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
  const n = audio.createBufferSource(); n.buffer = b; return n;
}
function scareScreen() {
  const f = feel.get(), pick = a => a[Math.floor(Math.random() * a.length)];
  const el = document.createElement("div");
  el.id = "scare"; el.className = "scare";
  el.innerHTML = `<div class="scare-in"><div class="scare-face">${pick(SCARE_FACES)}</div>
    ${Math.random() < .6 ? `<p>${esc(pick(SCARE_LINES))}</p>` : ""}</div>`;
  const close = () => { el.classList.add("out"); setTimeout(() => el.remove(), 400); };
  el.addEventListener("pointerdown", close);
  document.body.appendChild(el);
  setTimeout(close, 1800);
  if (f.vibrate && navigator.vibrate) navigator.vibrate([500, 80, 300]);
  if (!f.sound || !audio || audio.state !== "running") return;
  const t = audio.currentTime + .01, out = audio.createGain();
  out.gain.setValueAtTime(.55, t); out.gain.exponentialRampToValueAtTime(.001, t + 1.3);
  out.connect(audio.destination);
  const n = noise(1.3), bp = audio.createBiquadFilter();
  bp.type = "bandpass"; bp.frequency.setValueAtTime(2500, t); bp.frequency.exponentialRampToValueAtTime(400, t + 1.2);
  n.connect(bp).connect(out); n.start(t);
  for (const hz of [98, 104, 147, 207]) {           // a dissonant scream that falls
    const o = audio.createOscillator(); o.type = "sawtooth";
    o.frequency.setValueAtTime(hz * 4, t); o.frequency.exponentialRampToValueAtTime(hz, t + 1.2);
    const g = audio.createGain(); g.gain.value = .12; o.connect(g).connect(out); o.start(t); o.stop(t + 1.3);
  }
}
// A metal pipe falls on a hard floor: the modes of a free bar, struck again at each bounce.
function pipeSound() {
  const f = feel.get();
  if (f.vibrate && navigator.vibrate) navigator.vibrate([90, 330, 50, 200, 30]);
  if (!f.sound || !audio || audio.state !== "running") return;
  const t0 = audio.currentTime + .01, base = 460 + Math.random() * 80;
  [[0, 1], [.42, .5], [.7, .28], [.88, .15], [1.0, .07], [1.07, .03]].forEach(([at, v]) => {
    const t = t0 + at;
    [[1, 1, 1.8], [2.756, .6, 1.1], [5.404, .35, .6], [8.933, .2, .35]].forEach(([r, amp, len]) => {
      const o = audio.createOscillator(), g = audio.createGain();
      o.frequency.value = base * r * (1 + (Math.random() - .5) * .004);
      g.gain.setValueAtTime(.3 * v * amp, t); g.gain.exponentialRampToValueAtTime(.0005, t + len * (.4 + v * .6));
      o.connect(g).connect(audio.destination); o.start(t); o.stop(t + len + .05);
    });
    const n = noise(.03), g = audio.createGain(), hp = audio.createBiquadFilter();
    hp.type = "highpass"; hp.frequency.value = 3000; g.gain.value = .25 * v;
    n.connect(hp).connect(g).connect(audio.destination); n.start(t);
  });
}

// Warnings as a day timer runs out: 30 s, 10 s, then a tick each second of the last 5 of a vote.
function timerCue(prev, now) {
  if (!S || prev == null || now == null || now >= prev || S.game.paused) return;
  const ph = S.game.phase;
  if (!["day", "nominations", "defense", "vote"].includes(ph) || S.game.stage === "narration") return;
  if ((prev > 30 && now <= 30 && ph !== "vote" && ph !== "defense") || (prev > 10 && now <= 10)) cue("warn");
  else if (ph === "vote" && now <= 5 && now >= 1) cue("tick");
}
function feelCard() {
  const f = feel.get(), b = (k, on) => `<button class="${f[k] === on ? "sel" : ""}" data-act="feel" data-k="${k}" data-v="${on ? 1 : 0}">${on ? "开" : "关"}</button>`;
  const row = (k, label) => `<div class="row"><span class="grow">${label}</span><div class="seg">${b(k, true)}${b(k, false)}</div></div>`;
  const rate = (v, label) => `<button class="${f.rate === v ? "sel" : ""}" data-act="rate" data-v="${v}">${label}</button>`;
  return `<div class="card stack"><h3>本机设置</h3>
    ${row("sound", "提示音")}${row("vibrate", "震动")}${row("popups", "聊天弹窗")}${row("dmBuzz", "私聊震动")}
    ${speech.supported() ? `${row("voice", "配音（朗读台词）")}
    <div class="row"><span class="grow">配音语速</span><div class="seg">${rate("slow", "慢")}${rate("normal", "正常")}${rate("fast", "快")}</div></div>` : ""}
    <p class="small muted">提示音会标记夜晚、黎明、提名、投票和群消息，并在时间将尽时提醒。
      私聊只会在顶部弹出一个安静的「新消息」。配音用这台手机自己的语音，
      在主持页和清晨播报页点 🔊 就会念。iPhone 的浏览器无法触发震动，
      而且它们的静音开关会把提示音和配音一起静掉。</p></div>`;
}
// 打开右上角设置里的功能弹窗；草稿和聊天对象都留在 ui 中。
function openFeature(key) {
  ui.settingsOpen = false;
  ui.modal = key;
  if (key === "me") { ui.logBadge = false; ui.lastLog = S.me.log.length; }
  ui.focusFeature = true;
  render();
}
function closeFeature(restoreFocus = true) {
  const active = document.activeElement;
  if (active && app.contains(active) && /^(INPUT|SELECT|TEXTAREA)$/.test(active.tagName)) active.blur();
  ui.modal = null;
  ui.settingsOpen = false;
  render();
  if (restoreFocus) requestAnimationFrame(() => document.getElementById("settings-button")?.focus());
}
// 新消息提示：点击后直接打开对应聊天弹窗，夜晚也能看到。
function popup(text, thread) {
  let el = document.getElementById("popup");
  if (!el) {
    el = document.createElement("button"); el.id = "popup"; document.body.appendChild(el);
    el.addEventListener("click", () => { el.hidden = true; openFeature("chat"); ui.thread = el.dataset.thread || ""; render(); });
  }
  el.textContent = text; el.dataset.thread = thread; el.hidden = false;
  clearTimeout(popup.t); popup.t = setTimeout(() => (el.hidden = true), 4000);
}
// New messages since the last state: pop-ups, sound and vibration by this phone's settings.
function chatCues(prev) {
  const msgs = S.chat || [];
  const top = msgs.length ? msgs[msgs.length - 1].id : 0;
  if (!prev) {   // a fresh page: what is already there counts as read
    ui.chatTop = top; ui.read = {};
    for (const m of msgs) ui.read[threadOf(m)] = m.id;
    return;
  }
  const f = feel.get();
  for (const m of msgs.filter(m => m.id > (ui.chatTop || 0) && m.from !== S.me.id)) {
    const thread = threadOf(m);
    if (ui.modal === "chat" && (ui.thread || "") === thread) continue;   // 已经在这个聊天窗口里
    if (!m.to) {
      if (f.popups) popup(`${sender(m)}: ${m.text}`, "");
      cue("chat");
    } else {
      if (f.popups) popup("新的私聊", thread);
      if (f.dmBuzz && navigator.vibrate) navigator.vibrate(BUZZ.dm);
    }
  }
  ui.chatTop = top;
}

// ---------- connection ----------
function connect() {
  const s = session.get();
  if (!s) return render();
  const proto = location.protocol === "https:" ? "wss" : "ws";
  ws = new WebSocket(`${proto}://${location.host}/ws/${s.code}?token=${encodeURIComponent(s.token)}`);
  ws.onopen = () => { wsOpen = true; wsTries = 0; render(); };
  ws.onmessage = ev => {
    const m = JSON.parse(ev.data);
    if (m.type === "state") { ui.narratorBusy = false; onState(m.state); }
    else if (m.type === "timer") { if (S) { const was = S.game.timer; S.game.timer = m.timer; S.game.paused = m.paused; drawTimer(); timerCue(was, m.timer); } }
    else if (m.type === "error") { ui.artistBusy = false; ui.narratorBusy = false; toast(m.message); render(); }
    else if (m.type === "info") { toast(m.message, "info"); }
    else if (m.type === "artist_preview") { ui.artistBusy = false; ui.artistPreview = m; render(); }
    else if (m.type === "gone") { session.clear(); S = null; toast("这个对局已经不存在了。"); render(); }
    else if (m.type === "paused") { session.clear(); S = null; toast("主持人暂停了对局，它在「档案 · 暂停」里。", "info"); render(); }
    else if (m.type === "ended") { gameOver(); return; }
  };
  ws.onclose = ev => {
    wsOpen = false;
    // 4006：服务器已经把这局收掉了。S 里还有最后一帧（带完整魔典），拿它画结算屏。
    // 清掉 session，下次打开 App 落在首页，而不是又回到这间死房间。
    if (ev.code === 4006) { gameOver(); return; }
    if (ev.code === 4004 || ev.code === 4001 || ev.code === 4005) { session.clear(); S = null; render(); return; }
    render();
    setTimeout(connect, Math.min(8000, 500 * 2 ** wsTries++));
  };
}

// 对局结束：房间在服务器上已经不存在了，手机不该还挂在一间点什么都无效的房里。
// 最后一帧状态（S）带着完整魔典，留着画结算屏；session 清掉，重开 App 回首页。
function gameOver() {
  session.clear();
  ui.result = true;
  try { ws && ws.close(); } catch {}
  render();
}
setInterval(() => { if (ws && wsOpen) ws.send('{"type":"ping"}'); }, 25000);

function onState(state) {
  const prev = S;
  S = state;
  if (!almanac || almanac.id !== S.game.edition.id)
    api(`/api/editions/${S.game.edition.id}`).then(a => { almanac = a; render(); });
  const task = S.task;
  if (task && task.id !== ui.seenTask) {
    ui.seenTask = task.id; ui.picks = [];
    if (navigator.vibrate && feel.get().vibrate) navigator.vibrate(120);
  }
  if (prev && prev.game.phase !== S.game.phase) ui.nominate = null;
  if (prev) {
    const was = prev.game.phase + "/" + prev.game.stage, now = S.game.phase + "/" + S.game.stage;
    if (was !== now) {
      // The phase moved on, so whatever was being read out no longer applies: the story
      // is gone, and the script lines the host was reading have scrolled off. Note this
      // also covers leaving the game entirely, which is the one way voice could outlive
      // the screen it belongs to.
      speech.stop();
      const ph = S.game.phase;
      if (ph === "night" && prev.game.phase !== "night") cue("night");
      else if (ph === "day" && S.game.stage === "narration") cue(S.narration?.narrator === S.me.id ? "narrator" : "dawn");
      else if (ph === "day" && prev.game.phase !== "day") cue("dawn");
      else if (ph === "day") cue("day");
      else if (ph === "nominations" && prev.game.phase !== "nominations") cue("nominations");
      else if (ph === "defense") cue("nominated");
      else if (ph === "vote") cue("vote");
      else if (ph === "ended") cue("end");
    }
  }
  if (prev?.game.phase === "lobby" && S.game.phase !== "lobby") {
    ui.modal = null; ui.settingsOpen = false;
    ui.page = S.me.storyteller ? "grim" : "town";
    keepAwake();
  }
  if (!prev) {
    ui.page = S.me.storyteller ? "grim" : "town";
    syncNarratorHistory();
  }
  chatCues(prev);
  planScares();
  if (S.me.log.length > ui.lastLog && ui.modal !== "me") ui.logBadge = true;
  if (ui.modal === "me") ui.lastLog = S.me.log.length;
  render();
  scrollChatToBottom();
}

let wakeLock = null;
async function keepAwake() {
  try { if ("wakeLock" in navigator && !wakeLock) wakeLock = await navigator.wakeLock.request("screen");
        wakeLock?.addEventListener("release", () => (wakeLock = null)); } catch {}
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && S && S.game.phase !== "lobby") keepAwake();
});

function scrollChatToBottom() {
  // 发送和接收都走这里；延后到布局完成后执行，避免消息节点刚替换时高度还没算好。
  requestAnimationFrame(() => requestAnimationFrame(() => {
    const box = document.getElementById("msgs");
    if (box && ui.modal === "chat") box.scrollTop = box.scrollHeight;
  }));
}

// ---------- render ----------
function render() {
  // 聊天输入框特殊处理：新消息到达时仍然重绘消息列表并自动滚动，
  // 但保留草稿、焦点和光标位置，不能因为正在打字就让聊天停在上一条。
  const a = document.activeElement;
  const chatTyping = !!(a && app.contains(a) && a.id === "chat-text" && ui.modal === "chat");
  const caret = chatTyping ? [a.selectionStart, a.selectionEnd] : null;
  // 其他输入框仍保留原有保护，避免 WebSocket 重绘打断输入。
  if (a && app.contains(a) && (a.tagName === "INPUT" || a.tagName === "SELECT" || a.tagName === "TEXTAREA") && !chatTyping) {
    ui.pendingRender = true; return;
  }
  ui.pendingRender = false;
  if (!session.get()) {
    // 刚打完的一局：不是房间了，是一张结算屏。房间码失效、session 已清，
    // 但最后一帧状态还在，魔典要能看。
    if (S && ui.result) { app.innerHTML = resultView(); return; }
    if (ui.view === "archive") { app.innerHTML = archiveView(); return; }
    app.innerHTML = homeView(); loadGames(); return;
  }
  if (!S) { app.innerHTML = `<div class="card">正在连接…</div>`; return; }
  const g = S.game;
  const overlay = (g.phase === "night" && !S.me.storyteller) || g.stage === "narration";
  let html = topBar() + (overlay ? "" : rejoinBanner());
  if (g.phase === "lobby") html += lobbyView();
  else {
    if (g.phase === "ended") html += resultCard();
    const pages = { me: meView, grim: grimView, town: townView, almanac: almanacView,
                    log: logView, host: hostView, chat: chatView };
    html += (pages[ui.page] || townView)();
    if (g.phase === "night" && !S.me.storyteller) html += nightView();
    if (g.phase === "day" && g.stage === "narration" && S.narration) html += dawnView();
  }
  html += (ui.settingsOpen && !ui.modal ? '<button class="fan-backdrop" data-act="settings" aria-label="收起设置菜单" tabindex="-1"></button>' : "")
    + settingsFan() + featureModal();
  app.innerHTML = html;
  if (chatTyping) {
    requestAnimationFrame(() => {
      const input = document.getElementById("chat-text");
      if (!input) return;
      input.focus({ preventScroll: true });
      if (caret && input.value.length >= caret[1]) input.setSelectionRange(caret[0], caret[1]);
    });
  }
  if (ui.focusFeature) {
    ui.focusFeature = false;
    requestAnimationFrame(() => document.getElementById("feature-close")?.focus());
  }
  scrollChatToBottom();
  const talk = document.getElementById("narrator-log");
  if (talk) talk.scrollTop = talk.scrollHeight;
  drawTimer();
}
document.addEventListener("focusout", () => setTimeout(() => ui.pendingRender && render(), 0));


function topBar() {
  const g = S.game;
  let sub = "";
  if (g.phase === "night") sub = "夜晚行动";
  else if (g.phase === "day") sub = "天亮了";
  else if (g.phase === "nominations") sub = S.day.asking != null ? `轮到 ${nameOf(S.day.asking)} 提名` : "提问结束";
  else if (g.phase === "defense") sub = `${nameOf(S.day.current?.nominee)} 被提名`;
  else if (g.phase === "vote") sub = `投票给 ${nameOf(S.day.current?.nominee)}`;
  else if (g.phase === "lobby") sub = `${EDITION_ZH[g.edition.id] || g.edition.name} 大厅`;
  else if (g.phase === "setup") sub = "说书人正在准备";
  if (g.phase === "night" && g.stage.startsWith("review")) sub = "说书人正在结算夜晚";
  return `<div class="top"><div class="phase">${esc(g.label)} <span class="code">${esc(g.code)}</span>
    <small>${esc(sub)}${wsOpen ? "" : ' <span class="conn">已断线</span>'}</small></div>
    <div id="timer" class="timer"></div>
    <button id="settings-button" class="settings-button" data-act="settings" aria-label="打开设置菜单"
      aria-expanded="${ui.settingsOpen ? "true" : "false"}" aria-controls="settings-fan">${ICON.gear}<span>设置</span>${
      unread().total ? '<span class="badge"></span>' : ""}</button></div>`;
}
function drawTimer() {
  const el = document.getElementById("timer");
  if (!el || !S) return;
  if (S.game.phase === "night") {
    el.textContent = "等待完成";
    el.className = "timer waiting";
    return;
  }
  const t = S.game.timer;
  el.textContent = S.game.paused ? `${fmt(t)} ⏸` : fmt(t);
  el.className = "timer" + (S.game.paused ? " paused" : t != null && t <= 10 ? " low" : "");
}

// ---------- home ----------
function homeView() {
  return `<h1 style="margin-top:24px">钟楼 Automod</h1>
  <p class="muted">带自动说书人的《血染钟楼》。全员下场对局，其中一人担任主持。</p>
  <div class="card stack">
    <h3><label for="name">你的名字</label></h3>
    <input id="name" maxlength="24" autocomplete="nickname" placeholder="桌上其他人看到的名字" value="${esc(ui.name || "")}">
  </div>
  <div class="card stack">
    <h3>加入对局</h3>
    <p class="small muted">直接点击下面的一间房间，不用再输入房间码。</p>
    <div id="games" class="stack"></div>
  </div>
  <div class="home-actions">
    <button class="big" data-act="host">开一局新的</button>
    <div class="row home-links">
      <button class="linkish" data-act="archive">${ICON.folder}<span>档案</span></button></div>
  </div>`;
}
async function loadGames() {
  try {
    const list = await api("/api/games");
    const el = document.getElementById("games");
    if (!el) return;
    const players = g => `${g.players} 名玩家`;
    const open = list.filter(g => g.phase === "lobby"), playing = list.filter(g => g.phase !== "lobby");
    el.innerHTML = (open.length ? open.map(g => `<div class="gamerow">
      <button class="big grow" data-act="join" data-code="${esc(g.code)}">
        加入 ${esc(g.host)} 的对局 <span class="code">${esc(g.code)}</span>
        <span class="muted small">· ${players(g)}</span></button>
      <button class="icon" data-act="delgame" data-code="${esc(g.code)}" data-host="${esc(g.host)}"
        aria-label="删除 ${esc(g.host)} 的对局" title="删除这个对局">${ICON.trash}</button></div>`).join("")
      : `<p class="muted small">这台服务器上还没有等待中的对局。</p>`)
      + (playing.length ? `<p class="muted small">进行中的对局。用你当初的名字重新加入。</p>` + playing.map(g =>
      `<button class="big" data-act="join" data-code="${esc(g.code)}">
        重新加入 ${esc(g.host)} 的对局 <span class="code">${esc(g.code)}</span>
        <span class="muted small">· ${esc(g.where)} · ${players(g)}</span></button>`).join("") : "");
  } catch {}
}
setInterval(() => { if (!session.get() && !ui.view && !ui.result) loadGames(); }, 4000);

// ---------- archive ----------
async function openArchive() {
  ui.view = "archive"; ui.archive = null; render();
  try { ui.archive = await api("/api/archive"); } catch (e) { toast(e.message); ui.archive = { completed: [], paused: [], path: "" }; }
  if (!ui.editions) { try { ui.editions = await api("/api/editions"); } catch {} }
  render();
}
function archiveView() {
  const a = ui.archive, sub = ui.archiveTab || "completed";
  // 档案文件头里存的是英文剧本名（Trouble Brewing…），界面上别处都按 id 查
  // EDITION_ZH。这里用 /api/editions 的 id↔名对照反查，避免再抄一份剧本表。
  const edZh = n => { const e = (ui.editions || []).find(x => x.name === n); return (e && EDITION_ZH[e.id]) || n; };
  const winZh = w => w === "nobody" ? "无人获胜" : `${TEAM_ZH[w] || w || "?"}获胜`;
  const back = `<button data-act="home">← 返回</button>`;
  if (!a) return `<div class="archive-top">${back}<h1>档案</h1></div><div class="card">载入中…</div>`;
  const rows = a[sub];
  const row = f => `<div class="card stack">
      <div><b>${esc(edZh(f.edition))}</b> <span class="code">${esc(f.code)}</span></div>
      <div class="muted small">${esc(f.started)} · 主持 ${esc(f.host)} · ${esc(f.players)} 名玩家</div>
      <div>${sub === "completed" ? esc(winZh(f.winner))
                                 : `暂停于 ${esc(f.where)}`}</div>
      <div class="row">
        ${sub === "paused" ? `<button class="primary" data-act="resumegame" data-file="${esc(f.file)}" data-host="${esc(f.host)}">继续</button>` : ""}
        <button data-act="exportfile" data-file="${esc(f.file)}">导出为 Markdown</button></div></div>`;
  return `<div class="archive-top">${back}<h1>档案</h1></div>
    <div class="seg">
      <button class="${sub === "completed" ? "sel" : ""}" data-act="archivetab" data-v="completed">${ICON.folder} 已结束 (${a.completed.length})</button>
      <button class="${sub === "paused" ? "sel" : ""}" data-act="archivetab" data-v="paused">${ICON.folder} 已暂停 (${a.paused.length})</button></div>
    ${rows.length ? rows.map(row).join("") : `<p class="muted">没有${sub === "completed" ? "已结束" : "已暂停"}的对局。</p>`}
    <div class="card stack"><h3>导入对局</h3>
      <p class="small">从别的服务器或从导出结果里选一个对局文件（.md）。进行中的对局会进「已暂停」，已结束的会进「已结束」。</p>
      <input type="file" id="importfile" accept=".md,text/markdown,text/plain">
      ${a.path ? `<p class="small muted">这台服务器上的对局文件在 <span class="path">${esc(a.path)}</span>，
        分放在 running、paused 和 completed 三个文件夹里。要把对局搬到另一台服务器，
        就把 .md 文件复制到那边同样的文件夹。服务器启动时会读取 running/；
        paused/ 和 completed/ 会立刻显示在这里。</p>` : ""}
    </div>`;
}

async function waitForRejoin(code, rid) {
  app.innerHTML = `<div class="card stack" style="margin-top:24px"><h2>正在申请重新加入</h2>
    <p>对局已经开始，需要主持人放你回来。请他们看一眼自己的手机。</p></div>`;
  for (let i = 0; i < 150; i++) {
    await new Promise(r => setTimeout(r, 2000));
    try {
      const r = await api(`/api/games/${code}/rejoin/${rid}`);
      if (r.status === "approved") { session.set({ code, token: r.token }); toast("欢迎回来。", "info"); connect(); return; }
      if (r.status === "denied") { toast("主持人没有同意。"); render(); return; }
    } catch (e) { toast(e.message); render(); return; }
  }
  toast("主持人没有回应，再试一次。"); render();
}

function rejoinBanner() {
  return (S.rejoins || []).map(r => `<div class="card read row"><span class="grow"><b>${esc(r.name)}</b> 想用新设备重新加入。</span>
    <button class="primary" data-act="rejoin" data-id="${r.id}" data-v="1">让他们进来</button>
    <button data-act="rejoin" data-id="${r.id}" data-v="0">不行</button></div>`).join("");
}

// ---------- lobby ----------
// A live vote on the Town map and in the Grimoire (host option show_votes).
const voteMark = yes => `<span class="vmark" title="${yes ? "投票要求处决" : "弃权（不处决）"}">${yes ? "💀" : "➖"}</span>`;
function seatMap(opts = {}) {
  const room = S.room, layout = S.layout;
  const flat = room.shape !== "circle";
  const ratio = room.shape === "grid" && room.rows ? `aspect-ratio:${room.cols}/${room.rows}` : "";
  const bySeat = {}; S.players.forEach(p => { if (p.seat != null) bySeat[p.seat] = p; });
  const cur = S.day.current, block = S.day.block;
  const seats = layout.map(s => {
    const p = bySeat[s.index];
    const cls = ["seat"];
    if (!p) cls.push("empty");
    else {
      if (p.id === S.me.id) cls.push("me");
      if (!p.alive) cls.push("dead");
      if (p.agent) cls.push("agent");
      else if (!p.connected) cls.push("off");
      if (block && block.pid === p.id) cls.push("block");
      if (cur && cur.nominee === p.id) cls.push("nominee");
    }
    const label = p ? `${p.agent ? "🤖 " : ""}${esc(p.name)}${p.is_host ? " ★" : ""}${!p.alive && p.ghost_vote ? ' <span class="ghost">●</span>' : ""}`
                    : (opts.lobby ? "坐这里" : "");
    const vote = p && cur?.votes && p.id in cur.votes ? voteMark(cur.votes[p.id]) : "";
    const act = opts.act && (p ? opts.act !== "seat" : opts.act === "seat") ? `data-act="${opts.act}" data-seat="${s.index}" data-pid="${p?.id ?? ""}"` : "";
    const w = room.shape === "grid" && room.cols ? `width:${Math.min(22, 72 / room.cols).toFixed(1)}%;` : "";
    return `<button class="${cls.join(" ")}" style="left:${s.x * 100}%;top:${s.y * 100}%;${w}" ${act}>
      <span class="n">${s.index + 1}</span>${label}${vote}</button>`;
  }).join("");
  // One continuous path through the seats in order, with arrows for the direction.
  // In a game it joins occupied seats only; in the lobby it shows the whole order.
  const W = room.shape === "grid" && room.rows ? 100 * room.cols / room.rows : 100, H = 100;
  const pts = layout.filter(s => opts.lobby || bySeat[s.index]).map(s => [s.x * W, s.y * H]);
  let path = "";
  if (pts.length > 1) {
    const segs = pts.map((a, i) => [a, pts[(i + 1) % pts.length]]);
    const arrows = segs.map(([a, b]) => {
      const mx = (a[0] + b[0]) / 2, my = (a[1] + b[1]) / 2, ang = Math.atan2(b[1] - a[1], b[0] - a[0]) * 180 / Math.PI;
      return `<polygon points="-2.4,-2 2.4,0 -2.4,2" transform="translate(${mx.toFixed(1)} ${my.toFixed(1)}) rotate(${ang.toFixed(1)})"/>`;
    }).join("");
    path = `<svg class="path" viewBox="0 0 ${W.toFixed(1)} ${H}" aria-hidden="true">
      <polyline points="${[...pts, pts[0]].map(p => p.map(v => v.toFixed(1)).join(",")).join(" ")}"/>${arrows}</svg>`;
  }
  return `<div class="map ${flat ? "flat" : ""} ${layout.length > 12 ? "dense" : ""}" style="${ratio}">${path}${seats}</div>`;
}

function lobbyView() {
  const me = S.me, g = S.game;
  const seated = S.players.filter(p => p.seat != null).length;
  const local = ["localhost", "127.0.0.1", "::1", "[::1]"].includes(location.hostname);
  const joinUrl = local && ui.lanUrl ? ui.lanUrl : `${location.origin}/`;
  if (local && !ui.lanUrl) api("/api/info").then(r => { ui.lanUrl = r.join_url; render(); }).catch(() => {});
  let html = "";
  if (me.is_host) {
    html += `<div class="card row"><img class="qr" alt="加入对局用的二维码" src="/api/qr?url=${encodeURIComponent(joinUrl)}">
      <div class="grow"><h3>邀请玩家</h3><p>在同一个 Wi-Fi 下打开 <b>${esc(joinUrl)}</b>，
      在首页的房间里直接点击加入。</p></div></div>`;
  }
  if (me.is_host) {
    if (!ui.editions) api("/api/editions").then(e => { ui.editions = e; render(); }).catch(() => {});
    html += `<div class="card stack"><h3>剧本</h3>
      ${ui.editions ? seg("edition", ui.editions.map(e => [e.id, EDITION_ZH[e.id] || e.name]), g.edition.id) : ""}</div>
      <div class="card stack"><h3>主题</h3>
      ${seg("theme", [["default", "默认"], ["jojo", "Jo Jo 的中秋之夜"]], g.theme.id)}
      <p class="small muted">${g.theme.id === "jojo"
        ? "爱荷华州埃姆斯市 Jo Jo 的公寓，一个下雨的寒冷秋夜。清晨的故事都发生在这里。"
        : "渡鸦林悬崖，钟楼小镇的经典场景。清晨的故事都发生在这里。"}</p></div>`;
  } else html += `<div class="card"><p>剧本：<b>${esc(EDITION_ZH[g.edition.id] || g.edition.name)}</b></p>
      <p>主题：<b>${esc(g.theme.name)}</b></p></div>`;
  if (me.is_host && S.host) {
    const st = S.host.settings, on = k => st[k] ?? (["irl_tasks", "anon_chat"].includes(k) ? 0 : 1), tog = (k, label, help) => `<div class="stack"><p>${label}</p>
      <div class="seg"><button class="${on(k) ? "sel" : ""}" data-act="toggle" data-k="${k}" data-v="1">开</button>
      <button class="${on(k) ? "" : "sel"}" data-act="toggle" data-k="${k}" data-v="0">关</button></div>
      <p class="small muted">${help}</p></div>`;
    html += `<div class="card stack"><h3>选项</h3>
      ${tog("demon_bluffs", "小局恶魔伪装", "5或6人局也告诉恶魔3个可以安全伪装的善良角色。关闭只省略这些伪装，恶魔与爪牙仍然互相知道身份。")}
      ${tog("karma", "善恶值", "答对夜晚问题可以赚到善恶值。之后运气会稍稍偏向善恶值高的玩家。")}
      ${tog("show_votes", "在座位上显示投票", "投票期间每个座位会实时亮出自己的票：💀 表示要处决，😇 表示不要。关闭则票数一直藏到投票结束。")}
      ${tog("anon_chat", "匿名发言", "玩家可以发聊天消息——发到群里或发给某一个人——而不带自己的名字。没人知道是谁发的。")}
      ${tog("irl_tasks", "暗号任务", "每天每名玩家都会拿到一个秘密暗号，必须在线下找到另一名玩家才能拿到对方的。暗号对了：善恶值 +2。没拿到：−1。拿到别人的：你 +1，对方 −1。需要开着善恶值。")}
      ${tog("narrator", "清晨说书人", "黎明时随机一名玩家（生死皆可）念一段编的故事，讲夜晚的死者是怎么死的。他们点「完成」后，白天开始。")}</div>`
      + scareCard() + helperCard();
  }
  if (me.is_host) html += `<div class="card stack"><h3>说书人</h3>
    ${seg("mode", [["auto", "自动"], ["human", "真人（我）"]], g.mode)}
    <p class="small muted">${g.mode === "human"
      ? "你来主持这一局，自己不下场。你能看到魔典、核对牌面，并逐夜确认结算结果。"
      : "由服务器主持这一局。你和大家一样下场玩，只负责控制计时器。"}</p></div>`;
  else html += `<div class="card"><p>说书人：<b>${g.mode === "human" ? esc(S.players.find(p => p.is_host)?.name) : "自动"}</b></p></div>`;
  html += `<div class="card"><h3>座位</h3><p class="muted small">${me.storyteller ? "玩家点一个空位就能坐下。" : "点一个空位坐下。"}
    座位按顺时针排列：邻座很重要。</p>${seatMap({ lobby: true, act: me.storyteller ? "" : "seat" })}
    ${me.seat != null ? `<button data-act="unseat">离开我的座位</button>` : ""}</div>`;
  if (!me.storyteller) html += `<div class="card stack"><h3>你的偏好</h3>
    <p class="small muted">牌面是随机的，但会尽量照顾你的选择。</p>
    <p>你想加入哪一方？</p>${seg("team", [["good", "善良"], ["evil", "邪恶"], ["any", "无所谓"]], me.prefs.team)}
    <p>你想怎么玩？</p>${seg("style", [["chill", "休闲"], ["think", "硬核"], ["any", "无所谓"]], me.prefs.style)}
    <p class="small ${me.ready ? "" : "muted"}">${me.ready ? "✓ 已保存。" : "点你的选择即可保存。"}</p></div>`;
  html += `<div class="card"><h3>玩家（${S.players.length}）</h3><ul class="log">${S.players.map(p => `<li class="row">
    <span class="grow">${esc(p.name)}${p.is_host ? (g.mode === "human" ? " ★ 说书人" : " ★ 主持") : ""} ${p.seat != null ? `<span class="muted small">座位 ${p.seat + 1}</span>` : p.is_host && g.mode === "human" ? "" : '<span class="muted small">未入座</span>'}
    ${p.ready ? "✓" : ""} ${p.connected ? "" : '<span class="conn">已断线</span>'}</span>
    ${me.is_host && !p.is_host ? `<button class="danger" data-act="kick" data-pid="${p.id}">移出</button>` : ""}</li>`).join("")}</ul></div>`;
  if (me.is_host) html += hostLobby(seated);
  else html += `<p class="muted">等主持人开始对局。</p>`;
  html += `<button class="danger" data-act="leave">离开这个对局</button>`;
  return html;
}
// The host's jump scare controls: how often, and who hears the falling pipe.
function scareCard() {
  const h = S.host, lvl = h.settings.scares ?? 0, pipe = h.settings.pipe ?? 1;
  const b = (k, v, l, on) => `<button class="${on ? "sel" : ""}" data-act="toggle" data-k="${k}" data-v="${v}">${l}</button>`;
  const people = S.players.filter(p => p.seat != null && !p.agent);
  return `<div class="card stack"><h3>惊吓</h3>
    <div class="seg">${[["关", 0], ["偶尔", 1], ["有时", 2], ["经常", 3]].map(([l, v]) => b("scares", v, l, lvl === v)).join("")}</div>
    <p class="small muted">时不时会有一张吓人的画面在某一名玩家的手机上闪一下，从不会两个人同时中招。
      偶尔：每位玩家大约每局一次。经常：大约每天一次。只在白天出现，投票期间绝不。</p>
    <p>管道坠落音效</p>
    <div class="seg">${b("pipe", 1, "开", pipe)}${b("pipe", 0, "关", !pipe)}</div>
    <p class="small muted">大约每局一次，某一名玩家的手机会播放一根金属管掉在地板上的声音。</p>
    ${pipe ? `<p class="small">谁会听到：</p>${people.length ? `<div class="choice">${people.map(p =>
      `<button class="${h.pipe_target === p.id ? "sel" : ""}" data-act="pipetarget" data-pid="${p.id}">${esc(p.name)}</button>`).join("")}</div>`
      : `<p class="small muted">还没有人入座。</p>`}
      ${h.pipe_target ? "" : `<p class="small muted">不指定：没有「Tommy」在场。点一名玩家。</p>`}` : ""}</div>`;
}
// The host's helpful narrator controls: who may talk to the storyteller, and who is learning.
function helperCard() {
  const h = S.host, m = h.settings.helper ?? 0;
  const b = (v, l) => `<button class="${m === v ? "sel" : ""}" data-act="helper" data-v="${v}">${l}</button>`;
  const people = S.players.filter(p => p.seat != null || S.game.phase === "lobby");
  return `<div class="card stack"><h3>和说书人聊聊</h3>
    <div class="seg">${b(0, "关")}${b(1, "只给新手")}${b(2, "所有人")}</div>
    <p class="small muted">玩家在「设置 → 我」里和说书人闲聊，不限次数，说书人记得近期对话。
      它不知道任何秘密，也不会点名玩家，更不会告诉你谁是邪恶方。</p>
    ${m === 1 ? `<p>点选正在学习的玩家：</p><div class="choice">${people.map(p =>
      `<button class="${h.learners.includes(p.id) ? "sel" : ""}" data-act="learner" data-pid="${p.id}"
        data-v="${h.learners.includes(p.id) ? 0 : 1}">${esc(p.name)}</button>`).join("")}</div>` : ""}</div>`;
}
// Keyword task: meet a player in person and enter their keyword (keywords.py).
function keywordCard() {
  const k = S.me.irl;
  if (!k) return "";
  const day = ["day", "nominations", "defense", "vote"].includes(S.game.phase) && S.game.stage !== "narration";
  const others = k.players.filter(id => id !== k.target && !k.found.includes(id));
  return `<div class="card stack keyword"><h3>暗号任务</h3>
    <p>你的暗号：<b class="code">${esc(k.word.toUpperCase())}</b>。只能当面告诉 <b>${esc(nameOf(k.give_to))}</b>。</p>
    ${k.done ? `<p>✓ 你拿到了 ${esc(nameOf(k.target))} 的暗号。</p>`
      : `<p>你的任务：找到 <b>${esc(nameOf(k.target))}</b>，拿到ta的暗号。</p>`}
    ${!day ? "" : k.left <= 0 ? `<p class="muted">今天没有次数了。</p>` : k.done
      ? (others.length ? `<p class="small">知道别人的暗号？每找到一个你都能赚到善恶值，
          代价由暗号的主人、以及本该拿到它的人一起承担。</p>
          <div class="row"><select id="kw-p">${others.map(id => `<option value="${id}">${esc(nameOf(id))}</option>`).join("")}</select>
          <input id="kw-w" class="grow" maxlength="40" placeholder="对方的暗号"><button data-act="keyword" data-extra="1">试试</button></div>` : "")
      : `<div class="row"><input id="kw-w" class="grow" maxlength="40" placeholder="${esc(nameOf(k.target))} 的暗号">
          <button class="primary" data-act="keyword">提交</button></div>`}
    ${day && k.left > 0 ? `<p class="small muted">今天还剩 ${k.left} 次。</p>` : ""}</div>`;
}

// 和说书人聊聊：唯一的入口，不限次数。以前旁边还有一张每天一次的「提示说书人」
// （向说书人要一个提示），功能重叠，去掉了——只剩这一张聊天卡。
// Small talk with the narrator: not counted against anything, and it remembers the
// earlier turns, so a follow-up question works. It knows no secrets and never names anyone.
// 服务端只广播最近一页；本地把新消息追加到已加载的完整记录，不截断持久化历史。
function syncNarratorHistory() {
  const n = S?.me?.narrator;
  if (!n) { ui.narratorHistory = []; ui.narratorTotal = 0; ui.narratorGame = null; return; }
  const log = n.log || [], total = n.total ?? log.length;
  if (ui.narratorGame !== `${S.game.code}:${S.me.id}` || ui.narratorTotal == null || total < ui.narratorTotal || !ui.narratorHistory.length) {
    ui.narratorHistory = [...log]; ui.narratorGame = `${S.game.code}:${S.me.id}`;
  } else {
    const added = total - ui.narratorTotal;
    if (added > 0) ui.narratorHistory = [...ui.narratorHistory, ...log.slice(-added)].slice(-total);
  }
  ui.narratorTotal = total;
}
async function loadNarratorEarlier() {
  const s = session.get();
  if (!s || ui.narratorBusy || ui.narratorLoading) return;
  const offset = Math.max(0, ui.narratorTotal - ui.narratorHistory.length);
  if (!offset) return;
  ui.narratorLoading = true; render();
  try {
    const r = await api(`/api/games/${encodeURIComponent(s.code)}/narrator?token=${encodeURIComponent(s.token)}&offset=${Math.max(0, offset - 100)}&limit=100`);
    ui.narratorHistory = [...(r.log || []), ...ui.narratorHistory].slice(-ui.narratorTotal);
  } catch (e) { toast(e.message); }
  ui.narratorLoading = false; render();
}
function narratorCard() {
  const n = S.me.narrator;
  if (!n || !n.on) return "";
  syncNarratorHistory();
  const log = ui.narratorHistory, older = Math.max(0, ui.narratorTotal - log.length);
  return `<div class="card stack"><h3>和说书人聊聊</h3>
    <p class="small muted">不限次数，说书人记得近期对话。它不知道任何秘密，也不会点名玩家。</p>
    ${older ? `<button class="small" data-act="narrator-earlier" ${(ui.narratorBusy || ui.narratorLoading) ? "disabled" : ""}>${
      (ui.narratorBusy || ui.narratorLoading) ? "正在载入…" : `加载更早的 ${Math.min(100, older)} 条消息`}</button>` : ""}
    ${log.length ? `<div class="msgs narrator" id="narrator-log">${log.map(m =>
      `<div class="msg ${m.role === "user" ? "mine" : ""}">${esc(m.content)}</div>`).join("")}</div>` : ""}
    <div class="row"><input id="narrator-q" class="grow" maxlength="200" placeholder="想问什么？"
      value="${esc(fv("narrator-q"))}" ${ui.narratorBusy ? "disabled" : ""}>
    <button class="primary" data-act="narrator"${ui.narratorBusy ? " disabled" : ""}>${
      ui.narratorBusy ? "说书人正在想…" : "发送"}</button></div></div>`;
}

function seg(name, options, value) {
  return `<div class="seg">${options.map(([v, l]) =>
    `<button class="${v === value ? "sel" : ""}" data-act="pref" data-k="${name}" data-v="${v}">${l}</button>`).join("")}</div>`;
}

function hostLobby(seated) {
  const g = S.game, r = { ...S.room, shape: ui.shapeDraft || S.room.shape };
  const shapes = [["circle", "圆形"], ["horseshoe", "马蹄形"], ["square", "方桌"], ["grid", "方格"]];
  let html = `<div class="card stack"><h3>房间（主持）</h3>
    <div class="seg">${shapes.map(([v, l]) => `<button class="${r.shape === v ? "sel" : ""}" data-act="shape" data-v="${v}">${l}</button>`).join("")}</div>`;
  if (r.shape !== "grid") {
    html += `<div class="row"><span>座位数</span><button data-act="seats" data-d="-1">−</button>
      <b>${r.seats}</b><button data-act="seats" data-d="1">+</button>
      <span class="muted small">设成实际椅子的数量。</span></div>`;
  } else {
    if (!ui.grid) ui.grid = { rows: r.rows || 4, cols: r.cols || 5, cells: (r.cells || []).map(c => [...c]) };
    const G = ui.grid;
    const order = {}; G.cells.forEach(([y, x], i) => (order[`${y},${x}`] = i + 1));
    let cells = "";
    for (let y = 0; y < G.rows; y++) for (let x = 0; x < G.cols; x++) {
      const n = order[`${y},${x}`];
      cells += `<button class="${n ? "on" : ""}" data-act="cell" data-y="${y}" data-x="${x}">${n ?? ""}</button>`;
    }
    html += `<div class="row">行数 <button data-act="gdim" data-k="rows" data-d="-1">−</button><b>${G.rows}</b>
      <button data-act="gdim" data-k="rows" data-d="1">+</button>
      列数 <button data-act="gdim" data-k="cols" data-d="-1">−</button><b>${G.cols}</b>
      <button data-act="gdim" data-k="cols" data-d="1">+</button></div>
      <p class="small muted">按顺时针方向点出是座位的格子，再点一次取消。</p>
      <div class="grid" style="grid-template-columns:repeat(${G.cols},1fr)">${cells}</div>
      <div class="row"><button data-act="gclear">清空</button>
      <button class="primary" data-act="gapply" ${G.cells.length < g.min_players ? "disabled" : ""}>用这 ${G.cells.length} 个座位</button></div>`;
  }
  const ags = S.players.filter(p => p.agent), empty = S.layout.length - seated;
  html += `</div><div class="card stack"><h3>Agent</h3>
    <p class="small muted">Agent 是补位的电脑玩家：用来玩更大的局、填满人少的一桌，
      或者一个人试跑。它们会做夜晚行动、提名、投票和聊天。</p>
    <div class="row"><button data-act="addagent" ${empty ? "" : "disabled"}>加一个 Agent</button>
      <button data-act="fillagents" ${empty ? "" : "disabled"}>填满 ${empty} 个空位</button></div>
    ${ags.length ? `<div class="choice">${ags.map(p => `<button data-act="kick" data-pid="${p.id}">🤖 ${esc(p.name)} ✕</button>`).join("")}</div>
      <p class="small muted">点一个 Agent 即可移除。</p>` : ""}</div><div class="card stack">`;
  const n = S.players.length - (g.mode === "human" ? 1 : 0);
  const ok = n >= g.min_players && n <= g.max_players && seated === n;
  html += `<button class="primary big" data-act="start" ${ok ? "" : "disabled"}>开始对局</button>
    <p class="small muted">${n < g.min_players ? `至少需要 ${g.min_players} 名玩家。` :
      n > g.max_players ? `最多 ${g.max_players} 名玩家。` : seated < n ? "每个人都必须入座。" :
      g.mode === "human" ? "第一夜之前你要核对一遍角色。" : "一开始每个人都会拿到角色。"}</p></div>`;
  return html;
}

// ---------- 右上角设置：扇形菜单与功能弹窗 ----------
function settingsItems() {
  const items = S.me.storyteller
    ? [["grim", "魔典"], ["town", "城镇"], ["almanac", "角色"], ["log", "日志"]]
    : [["me", "我"], ["town", "城镇"], ["almanac", "角色"], ["log", "日志"]];
  items.push(["chat", "聊天"], ["settings", "本机设置"], ["priority", "技能优先级"]);
  if (S.me.is_host) items.push(["host", S.game.phase === "lobby" ? "主持大厅" : "主持游戏"]);
  return items;
}
function settingsFan() {
  if (!ui.settingsOpen || ui.modal) return "";
  const items = settingsItems();
  // 320px 屏幕上预先排好的扇形坐标：交替内外弧，任意两个按钮都不重叠。
  const layouts = {
    7: [[110, 134], [120, 100], [189, 107], [173, 56], [192, 24], [240, 74], [260, 20]],
    8: [[110, 134], [186, 131], [166, 99], [166, 66], [174, 34], [234, 99], [241, 66], [260, 20]],
  };
  const points = layouts[items.length] || layouts[8];
  const buttons = items.map(([key, label], i) => {
    const [x, y] = points[i];
    const badge = key === "chat" && unread().total ? '<span class="badge"></span>'
      : key === "me" && ui.logBadge ? '<span class="badge"></span>'
      : key === "town" && ["nominations", "defense", "vote"].includes(S.game.phase) ? '<span class="badge"></span>' : "";
    return `<button class="fan-item${key === "host" ? " fan-host" : ""}" data-act="feature" data-v="${key}"
      style="left:${x}px;top:${y}px" role="menuitem">${esc(label)}${badge}</button>`;
  }).join("");
  return `<div id="settings-fan" class="settings-fan" role="menu" aria-label="功能菜单">
    <button class="fan-center" data-act="settings" aria-label="收起设置菜单">${ICON.gear}</button>${buttons}</div>`;
}
function priorityView() {
  const p = S.priority;
  if (!p) return `<div class="card">正在载入角色技能优先级…</div>`;
  const column = (title, rows) => `<div class="priority-col"><h3>${title}</h3><ol>${(rows || []).map(r =>
    `<li><b>${esc(r.name)}</b> <span class="muted small">${esc(r.id)}</span></li>`).join("")}</ol></div>`;
  return `<div class="card stack"><h2>角色技能优先级</h2>
    <p class="muted small">${esc(EDITION_ZH[p.edition] || p.edition)} · 这是说书人结算夜晚能力的顺序，不代表玩家必须同时操作。</p>
    <div class="priority-grid">${column("首夜顺序", p.first)}${column("其他夜晚顺序", p.other)}</div>
    <div class="card stack priority-rules">
      <h3>死亡与顺序怎么理解</h3>
      <ul>
        <li><b>死亡通常立即失去能力。</b>角色只有在死亡触发或明确允许死亡后使用时，才会继续行动。</li>
        <li><b>在恶魔之前行动：</b>如果轮到该角色时仍然存活，可以先完成能力，之后才被恶魔杀死；但下一夜不会再行动。</li>
        <li><b>在恶魔之后行动：</b>该角色看到的是恶魔行动后的局面，例如共情者会按当时仍存活的邻座计算。</li>
        <li><b>守鸦人是死亡触发的例外：</b>在夜晚死亡后，仍会被唤醒一次并选择一名玩家得知角色。</li>
      </ul>
      <div class="priority-example">
        <h4>占卜师示例</h4>
        <p>第 2 夜占卜师先完成占卜，随后被恶魔杀死：占卜师仍能得到这次结果，并在第 3 天白天分享。
        但到第 3 夜，占卜师已经死亡，不会再被唤醒占卜。若在第 2 夜开始前就已经死亡，则第 2 夜也不能占卜。</p>
        <p class="small muted">占卜师可以选择死亡玩家作为查验目标；这里“不能继续”指的是占卜师本人死亡后不再获得新信息。</p>
      </div>
    </div></div>`;
}
function featureModal() {
  if (!ui.modal) return "";
  const labels = { me: "我", grim: "魔典", town: "城镇", almanac: "角色", log: "日志",
                   chat: "聊天", settings: "本机设置", priority: "角色技能优先级", host: "主持游戏" };
  const views = { me: meView, grim: grimView, town: townView, almanac: almanacView, log: logView,
                  chat: chatView, settings: feelCard, priority: priorityView };
  const body = ui.modal === "host" && S.game.phase === "lobby"
    ? hostLobby(S.players.filter(p => p.seat != null).length) + scareCard() + helperCard()
    : (views[ui.modal] || hostView)();
  return `<div class="feature-backdrop"><section class="feature-modal" role="dialog"
    aria-modal="true" aria-labelledby="feature-title"><header class="feature-head">
    <h2 id="feature-title">${esc(labels[ui.modal] || "功能")}</h2>
    <button id="feature-close" data-act="closefeature" aria-label="关闭功能弹窗">✕</button></header>
    <div class="feature-body">${body}</div></section></div>`;
}

function roleCard(r, team = r.team) {
  return `<div class="card role ${team}"><div class="type">${TYPE_ZH[r.type] || esc(r.type)} · 你是 <span class="tag-${team}">${TEAM_ZH[team] || team}</span></div>
    <h2>${esc(r.name)}</h2><p>${esc(r.ability)}</p>${r.tip ? `<p class="small muted">${esc(r.tip)}</p>` : ""}</div>`;
}

function wikiDetails(id, open = false) {
  const w = almanac?.roles.find(r => r.id === id)?.wiki;
  if (!w || !w.summary) return "";
  const list = (h, items) => items?.length ? `<h3>${h}</h3><ul>${items.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : "";
  return `<details ${open ? "open" : ""}><summary>关于这个角色的更多信息</summary>
    ${w.flavour ? `<p class="muted"><i>“${esc(w.flavour)}”</i></p>` : ""}${list("运作方式", w.summary)}
    ${list("示例", w.examples)}${list("建议", w.tips)}
    ${S.me.storyteller ? list("说书人怎么处理", w.how_to_run) : ""}
    <p class="small"><a href="${esc(w.source)}" target="_blank" rel="noopener">官方百科页面</a></p></details>`;
}

function meView() {
  const me = S.me;
  if (!me.role) return `<div class="card"><p>说书人正在准备对局，你的角色很快会出现在这里。</p></div>`;
  let html = forcedActions();
  html += roleCard(me.role, me.team || me.role.team).replace(/<\/div>$/, wikiDetails(me.role.id) + "</div>");
  if (me.bluffs && me.bluffs.length) html += `<div class="card"><h3>你的伪装</h3>
    <p>这些善良角色不在场，因此可以安全地伪装成它们：<b>${me.bluffs.map(esc).join("、")}</b>。</p></div>`;
  html += `<div class="card"><p>你<b>${me.alive ? "存活" : "已死亡"}</b>。
    ${me.karma != null ? `善恶值：<b>${me.karma > 0 ? "+" : ""}${me.karma}</b>。` : ""}
    ${me.alive ? "" : me.ghost_vote ? "你还有一票亡者票。" : "你已经用掉了亡者票。"}</p></div>`;
  html += keywordCard() + narratorCard();
  html += `<div class="card"><h3>你的笔记本</h3><p class="small muted">说书人私下告诉过你的一切。</p>
    <ul class="log">${[...me.log].reverse().map(e => `<li><span class="lbl">${esc(e.label)}</span>${esc(e.text)}</li>`).join("")}</ul></div>`;
  if (me.annoy) html += `<button class="big egg" data-act="annoy">逗逗 Tommy？</button>`;
  return html;
}

function townView() {
  const g = S.game, d = S.day, me = S.me;
  let html = `<div class="card">${seatMap({ act: "player" })}
    <p class="small muted">★ 主持 · ● 还剩一票亡者票 · 红圈：即将死亡${d.needed ? ` · 处决需要 ${d.needed} 票` : ""}${
      d.current?.votes ? " · 💀 投票处决 · ➖ 弃权（不处决）" : ""}</p>
    <p class="day-progress"><span class="${g.phase === "nominations" ? "now" : ""}">① 逐人询问</span> →
      <span class="${g.phase === "defense" ? "now" : ""}">② 全部辩护</span> →
      <span class="${g.phase === "vote" ? "now" : ""}">③ 按提名顺序投票</span></p></div>`;
  if (g.phase === "vote" && d.current && me.seat != null) html += voteCard();
  if (g.phase === "defense" && d.current)
    html += `<div class="card"><h2>${esc(nameOf(d.current.nominator))} 提名 ${esc(nameOf(d.current.nominee))}</h2>
      <p>先指控，再辩护。所有人都辩护完之后，才按提名顺序开始投票。</p></div>`;
  if (d.block) html += `<div class="card"><b>${esc(nameOf(d.block.pid))}</b> 将以 ${d.block.votes} 票被处决。</div>`;
  if (g.phase === "nominations") html += askCard();
  html += (me.day_actions || []).filter(a => !a.forced).map(dayActionCard).join("");
  if (d.history.length) html += `<div class="card"><h3>今天的投票</h3><ul class="log">${d.history.map(h =>
    `<li>${esc(nameOf(h.nominator))} → ${esc(nameOf(h.nominee))}：<b>${h.votes}</b>
     <span class="small muted">${h.yes.map(nameOf).map(esc).join("、")}</span></li>`).join("")}</ul></div>`;
  return html;
}

// 提名环节：从第一位开始一个个问过去，被问到的人才看得到「提名谁 / 不提名」。
// 没被问到的人只看到进度，点地图不会有反应（见 click 里的 "player"）。
function askCard() {
  const d = S.day, me = S.me, g = S.game;
  const myTurn = d.asking != null && d.asking === me.id;
  const queue = (d.queue || []).map(n => `${esc(nameOf(n.nominator))} → ${esc(nameOf(n.nominee))}`);
  let body;
  if (myTurn) {
    const mine = d.nominators.includes(me.id);
    body = mine ? `<p class="muted">你今天已经提名过了。</p>`
      : ui.nominate ? `<p>要提名 <b>${esc(nameOf(ui.nominate))}</b> 吗？</p>
        <div class="row"><button class="primary" data-act="nominate-ok">是，提名</button>
         <button data-act="nominate-cancel">取消</button></div>
        <div class="row"><button data-act="pass">不提名</button></div>`
      : `<p>现在轮到你了。在地图上点一名玩家来提名ta。</p>
        <div class="row"><button data-act="pass">不提名</button></div>`;
  } else if (d.asking != null) {
    body = `<p class="muted">现在轮到 <b>${esc(nameOf(d.asking))}</b> 决定要不要提名。</p>`;
  } else {
    body = `<p class="muted">提问结束。</p>`;
  }
  return `<div class="card stack"><h3>提名</h3>${body}
    ${queue.length ? `<p class="small muted">今天已被提名：${queue.join("、")}</p>` : ""}
    ${d.nominators.length ? `<p class="small muted">已问过：${d.nominators.map(nameOf).map(esc).join("、")}</p>` : ""}</div>`;
}

function forcedActions() {
  return (S.me.day_actions || []).filter(a => a.forced).map(dayActionCard).join("");
}

function dayActionCard(a) {
  const id = `da-${a.key}`;
  const roles = almanac?.roles || [];
  let form = "";
  if (a.kind === "question" && a.free_text) {
    const pv = ui.artistPreview;
    form = `<textarea id="${id}-text" rows="2" maxlength="300" placeholder="任何关于本局的是非题">${esc(fv(`${id}-text`))}</textarea>
      ${pv ? (pv.ok ? `<div class="read card"><p>我的理解是：<b>${esc(pv.reading)}</b>？</p>
          <div class="row"><button class="primary" data-act="artistask" data-id="${pv.id}">就问这个</button>
          <button data-act="artistclear">改一下</button></div></div>`
        : `<p class="small">说书人没法用是或否回答这个问题。换种说法；你的技能不会用掉。</p>`) : ""}`;
    if (S.game.mode === "auto") return `<div class="card stack"><h3>${esc(a.label)}</h3><p class="small muted">${esc(a.help || "")}
      回答之前，说书人会先让你看它怎么理解你的问题。</p><div class="stack">${form}</div>
      ${pv && pv.ok ? "" : `<button data-act="artistcheck" ${ui.artistBusy ? "disabled" : ""}>${ui.artistBusy ? "正在理解…" : "确认我的问题"}</button>`}</div>`;
  } else if (a.kind === "target") {
    form = playerSelect(`${id}-target`, a.candidates || alivePlayers());
  } else if (a.kind === "statement" || a.kind === "question") {
    const k = fv(`${id}-kind`, "is_evil");
    form = `<select id="${id}-kind">${opt(`${id}-kind`, "is_evil", "[玩家] 是邪恶的", "is_evil")}
        ${opt(`${id}-kind`, "is_role", "[玩家] 是 [角色]", "is_evil")}
        ${opt(`${id}-kind`, "is_type", "[玩家] 是 [类型]", "is_evil")}
        ${opt(`${id}-kind`, "in_play", "[角色] 在场", "is_evil")}
        ${a.key === "gossip" && S.game.mode === "auto" ? "" : opt(`${id}-kind`, "text", "其他（自由填写）", "is_evil")}</select>
      ${k !== "in_play" && k !== "text" ? playerSelect(`${id}-player`, S.players.filter(p => p.seat != null).map(p => p.id)) : ""}
      ${k === "is_role" || k === "in_play" ? roleSelect(`${id}-role`, roles) : ""}
      ${k === "is_type" ? `<select id="${id}-type">${["townsfolk", "outsider", "minion", "demon"].map(t => opt(`${id}-type`, t, TYPE_ZH[t], "demon")).join("")}</select>` : ""}
      ${k === "text" ? `<input id="${id}-text" maxlength="200" value="${esc(fv(`${id}-text`))}" placeholder="你的陈述">` : ""}`;
  } else if (a.kind === "guesses") {
    const ids = S.players.filter(p => p.seat != null).map(p => p.id);
    form = [0, 1, 2, 3, 4].map(i => `<div class="row">${playerSelect(`${id}-p${i}`, ids, true)}${roleSelect(`${id}-r${i}`, roles, true)}</div>`).join("");
  }
  return `<div class="card stack ${a.forced ? "read" : ""}"><h3>${esc(a.label)}</h3><p class="small muted">${esc(a.help || "")}
    ${a.public ? "所有人都能看到这一项。" : "只有你能看到结果。"}</p><div class="stack">${form}</div>
    <button class="${a.forced ? "primary big" : ""}" data-act="dayact" data-key="${esc(a.key)}" data-kind="${esc(a.kind)}">${a.kind === "visit" ? "拜访" : "确认"}</button></div>`;
}

function dayPayload(key, kind) {
  const id = `da-${key}`, val = x => document.getElementById(`${id}-${x}`)?.value;
  if (kind === "target") return { target: val("target") };
  if (kind === "question" && document.getElementById(`${id}-text`) && !document.getElementById(`${id}-kind`))
    return { text: val("text") || "" };
  if (kind === "statement" || kind === "question") {
    const k = val("kind");
    return k === "text" ? { kind: "text", text: val("text") || "" } : { kind: k, player: val("player"), role: val("role"), type: val("type") };
  }
  if (kind === "guesses") return { guesses: [0, 1, 2, 3, 4].map(i => ({ player: val(`p${i}`), character: val(`r${i}`) })).filter(x => x.player && x.character) };
  return {};
}

function voteCard() {
  const d = S.day, me = S.me, cur = d.current;
  const canVote = (me.alive || me.ghost_vote) && !cur.auto;
  const voted = cur.voted.length,
        total = S.players.filter(p => p.seat != null && (p.alive || p.ghost_vote)).length;
  return `<div class="card stack"><h2>处决 ${esc(nameOf(cur.nominee))}？</h2>
    <p class="small muted">需要 ${d.needed} 票 · 已投 ${voted}/${total}${me.alive ? "" : " · 投「处决」会用掉你的亡者票"}</p>
    ${cur.auto ? `<p class="muted">是你提名ta的，这一票已经记成「处决」。</p>`
      : canVote ? `<div class="vote"><button class="yes ${cur.my_vote === true ? "sel" : ""}" data-act="vote" data-v="1">✋ 处决</button>
      <button class="no ${cur.my_vote === false ? "sel" : ""}" data-act="vote" data-v="0">不处决</button></div>`
      : `<p class="muted">你已经没有票了。</p>`}</div>`;
}

function almanacView() {
  if (!almanac) return `<div class="card">载入中…</div>`;
  const groups = ["townsfolk", "outsider", "minion", "demon"];
  return groups.map(t => `<div class="card"><h3>${{townsfolk: "镇民", outsider: "外来者", minion: "爪牙", demon: "恶魔"}[t]}</h3>
    ${almanac.roles.filter(r => r.type === t).map(r => `<div class="alm"><b class="tag-${r.team}">${esc(r.name)}</b>
    <span>${esc(r.ability)}</span>${wikiDetails(r.id)}</div>`).join("")}</div>`).join("");
}

function logView() {
  return `<div class="card"><h3>城镇日志</h3><ul class="log">${[...S.public_log].reverse().map(e =>
    `<li><span class="lbl">${esc(e.label)}</span>${esc(e.text)}</li>`).join("")}</ul></div>`;
}

function hostView() {
  const h = S.host, g = S.game;
  const next = { night: "现在就结束夜晚阶段", day: "开放提名",
                 nominations: "跳过当前提问", defense: "结束本次辩护", vote: "关闭投票" }[g.phase];
  const set = (k, l) => `<label class="row"><span class="grow">${l}</span>
    <input type="number" data-setting="${k}" value="${h.settings[k]}" step="${k === "misregister" || k === "mayor_bounce" ? 0.05 : 5}"></label>`;
  const lines = [...h.script].reverse().slice(0, 8);
  return `<div class="card read"><div class="row"><h3 class="grow">照读</h3>${
      speechStop()}${speechButtons("script", "朗读全部")}</div>
    <ul class="log script">${lines.map(e =>
      `<li class="${vcls(String(e.n))}" data-voice="${e.n}"><span class="lbl">${esc(e.label)}</span>${esc(e.text)}${
        speech.one("script", e.n)}</li>`).join("")}</ul>
    <p class="small muted">你知道的不比别的玩家多。这些台词只包含公开事实。
      ${speech.enabled() ? "🔊 可以整段念，也可以只念哪一句。" : ""}</p></div>
    <div class="card stack"><h3>计时器</h3>
      ${g.phase === "night" ? `<p class="small muted">夜晚不设倒计时。所有人完成后会自动进入下一阶段；如果有人卡住，可手动结束当前夜晚阶段。</p>`
        : `<div class="row">
          ${g.paused ? `<button class="primary" data-act="resume">继续计时</button>` : `<button data-act="pause">暂停计时</button>`}
          <button data-act="addtime" data-v="-30">−30 秒</button><button data-act="addtime" data-v="30">+30 秒</button>
          <button data-act="addtime" data-v="120">+2 分钟</button></div>`}
      ${next ? `<button class="big" data-act="advance">${next}</button>` : ""}</div>
    <div class="card stack"><h3>默认时长（秒）</h3>
      ${set("nom_ask", "每人的提名思考")}
      ${set("defense", "每人的指控与辩护")}${set("vote", "每人的投票")}
      <h3>说书人概率（0 到 1）</h3>${set("misregister", "间谍/隐士看错")}${set("mayor_bounce", "镇长转移一次击杀")}
      <p class="small muted">改动在离开输入框时保存。从下一次计时开始生效。</p></div>
    ${g.phase !== "ended" ? helperCard() : ""}
    ${g.phase !== "ended" ? `<div class="card stack"><h3>保存对局</h3>
      <p class="small muted">服务器每次变动后都会保存对局，所以崩溃也不会丢。
        导出会给你一份该文件的副本。暂停会让所有人都停下来；之后可以从「档案 · 已暂停」继续。</p>
      <div class="row"><button class="grow" data-act="exportgame">导出为 Markdown</button>
        <button class="grow" data-act="pausegame">暂停对局</button></div></div>
    <button class="danger" data-act="end">现在就结束对局</button>` : ""}`;
}

// 魔典名单：谁是谁、谁死了、谁以为自己是别人。结算屏和房间里那张结局卡共用。
function grimoireRows() {
  return (S.grimoire || []).map(x => `<li>
      <b class="tag-${x.role.team}">${esc(x.name)}</b>：${esc(x.role.name)}${x.shown ? ` <span class="muted small">（以为自己是 ${esc(x.shown)}）</span>` : ""}
      ${x.alive ? "" : '<span class="muted small">· 死亡</span>'}</li>`).join("");
}
function winnerLine() {
  const g = S.game;
  return `<div class="winner ${esc(g.winner)}">${esc(g.winner === "nobody" ? "无人获胜" : `${TEAM_ZH[g.winner] || g.winner}获胜！`)}</div>
      <p style="text-align:center">${esc(g.win_reason)}</p>`;
}

// 房间还没被收掉时，房间里的那张结局卡（resultView() 是房间收掉之后的整屏版本）。
function resultCard() {
  return `<div class="card">${winnerLine()}</div>
    <div class="card"><h3>魔典</h3><ul class="log">${grimoireRows()}</ul>
    <button data-act="leave">离开并回到首页</button></div>`;
}

// 结算屏：一局打完之后的落点。以前这里是房间里的一个卡片，下面还挂着菜单和计时器，
// 「离开这个对局」——手机留在一间什么都没法做的房里，重开 App 也还是它。现在房间在
// 服务器上就收了（server.release → 4006），这一屏是独立的：看魔典，然后回首页，
// 或者（房主）直接开下一局。记录在「档案 · 已结束」里，随时能导出。
function resultView() {
  const town = [...(S.public_log || [])].reverse().map(e =>
    `<li><span class="lbl">${esc(e.label)}</span>${esc(e.text)}</li>`).join("");
  const notes = [...(S.me.log || [])].reverse().map(e =>
    `<li><span class="lbl">${esc(e.label)}</span>${esc(e.text)}</li>`).join("");
  return `<div style="margin-top:24px">
    <div class="card">${winnerLine()}</div>
    <div class="card"><h3>魔典</h3><ul class="log">${grimoireRows()}</ul>
      <p class="small muted">房间已经关闭，房间码不再有效。这局的记录在「档案 · 已结束」里。</p></div>
    ${notes ? `<div class="card"><h3>你的笔记本</h3>
      <p class="small muted">这一局说书人私下告诉过你的一切。</p>
      <ul class="log">${notes}</ul></div>` : ""}
    ${town ? `<div class="card"><h3>城镇日志</h3><ul class="log">${town}</ul></div>` : ""}
    <div class="card stack">
      ${S.me.is_host ? `<button class="primary big" data-act="again">再来一局</button>` : ""}
      <button class="big" data-act="home">回到首页</button></div></div>`;
}

// ---------- storyteller ----------
function roleOptions(sel, filter = () => true) {
  return (almanac?.roles || []).filter(filter).map(r =>
    `<option value="${r.id}" ${r.id === sel ? "selected" : ""}>${esc(r.name)}</option>`).join("");
}

function grimView() {
  const st = S.st, g = S.game;
  if (!st) return `<div class="card">载入中…</div>`;
  const rname = id => almanac?.roles.find(r => r.id === id)?.name ?? id;
  let html = "";
  if (g.phase === "setup") html += `<div class="card read stack"><h2>核对牌面</h2>
    <p>可以改任意角色、干扰位或伪装。开始之前玩家什么都看不到。</p>
    <button class="primary big" data-act="begin">开始第一夜</button></div>`;
  if (st.pending.length || g.stage.startsWith("review")) {
    html += `<div class="card read stack"><h2>第${g.night}夜：待发送的结果</h2>
      <p class="small muted">这是引擎的提议。消息可以随意改，清空即删除。今晚到目前为止的死亡：
      <b>${st.tonight_deaths.length ? st.tonight_deaths.map(esc).join("、") : "无人"}</b>。用下面的「杀死」或「救活」来改动。</p>
      ${st.night_choices.length ? `<p class="small">今晚的选择：${st.night_choices.map(c =>
        `<b>${esc(c.name)}</b>（${esc(c.key)}）→ ${esc(c.picks.join(" & "))}`).join(" · ")}</p>` : ""}
      ${st.pending.map(m => m.kind === "info" ? `<label class="stack"><span><b>${esc(m.name)}</b> · ${esc(m.title)}</span>
        <textarea data-pending="${m.pid}" data-index="${m.index}" rows="${Math.max(2, m.lines.length + 1)}">${esc(m.lines.join("\n"))}</textarea></label>`
        : `<p><b>${esc(m.name)}</b> · ${esc(m.title)}：<span class="muted">${esc(m.text)}</span></p>`).join("")}
      <div class="row"><select id="addto" class="grow">${st.grimoire.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select>
        <button data-act="addpending">添加一条消息</button></div>
      <button class="primary big" data-act="sendpending">${g.stage === "review" ? "发送给玩家" : "发送并进入白天"}</button></div>`;
  }
  if (st.requests.length) html += `<div class="card read stack"><h3>私下请求</h3>${st.requests.map(r => `<div class="stack">
    <p><b>${esc(r.name)}</b>（${esc(r.kind)}，${esc(r.label)}）${esc(r.text)}</p>
    <textarea id="req-${r.id}" rows="2" placeholder="你的私下回答"></textarea>
    <button data-act="stanswer" data-id="${r.id}">发送回答</button></div>`).join("")}</div>`;
  if (st.gossip_pending.length) html += `<div class="card read stack"><h3>造谣者声明待裁决</h3>${st.gossip_pending.map(r =>
    `<div class="stack"><p><b>${esc(nameOf(r.pid))}</b>：${esc(r.text)}</p>
      <div class="row"><button class="primary" data-act="stgossip" data-id="${esc(r.id)}" data-v="true">正确</button>
      <button data-act="stgossip" data-id="${esc(r.id)}" data-v="false">错误</button>
      <button data-act="stgossip" data-id="${esc(r.id)}" data-v="invalid">不作数</button></div></div>`).join("")}</div>`;
  if (g.phase === "night" && st.choices.length) {
    html += `<div class="card"><h3>第${g.night}夜 · 阶段 ${esc(g.stage)}</h3><ul class="log">${st.choices.map(c => `<li>
      <b>${esc(c.name)}</b> ${c.done ? "✓" : '<span class="muted">…</span>'}
      ${c.decoy ? '<span class="muted small">诱饵任务</span>' : c.tasks.map(t => `<div class="small">${esc(t.title)}：
        ${t.kind === "choose" ? (t.answer ? `<b>${esc(t.answer)}</b>` : '<span class="muted">选择中</span>') : esc(t.lines.join(" "))}</div>`).join("")}
      </li>`).join("")}</ul></div>`;
  }
  html += `<div class="card"><h3>魔典</h3><ul class="log">${st.grimoire.map(p => `<li class="stack">
    <div class="row"><b class="grow tag-${p.team}">${p.seat + 1}. ${esc(p.name)}${p.alive ? "" : " · 死亡"}${!p.alive && p.ghost_vote ? " ●" : ""}
      <span class="small muted">善恶值 ${p.karma}</span>${S.day.current?.votes && p.id in S.day.current.votes ? voteMark(S.day.current.votes[p.id]) : ""}</b>
      ${p.alive ? `<button class="danger" data-act="stkill" data-pid="${p.id}">杀死</button>` : `<button data-act="strevive" data-pid="${p.id}">救活</button>`}
      <button data-act="stmsg" data-pid="${p.id}">发消息</button></div>
    <div class="row"><select class="grow" data-char="${p.id}">${roleOptions(p.role)}</select>
      ${p.role === "drunk" ? `<select class="grow" data-shown="${p.id}">${roleOptions(p.shown, r => r.type === "townsfolk")}</select>` : ""}</div>
    ${p.role !== p.shown ? `<span class="small muted">以为自己是${esc(rname(p.shown))}</span>` : ""}
    ${p.notes.length ? `<span class="small">${p.notes.map(esc).join(" · ")}</span>` : ""}
    ${["day", "nominations", "defense", "vote"].includes(g.phase)
      ? `<button class="danger" data-act="stexec" data-pid="${p.id}">立即处决</button>`
      : g.phase === "night" ? `<button class="danger" data-act="stexec" data-night="1" data-pid="${p.id}">夜晚处决</button>` : ""}</li>`).join("")}</ul></div>`;
  html += `<div class="card"><h3>状态</h3><ul class="log">${st.status.map(x => `<li class="row"><span class="grow">${esc(x.label)}</span>
    ${x.key === "red_herring" ? `<select data-stset="red_herring">${st.grimoire.map(p => `<option value="${p.id}" ${p.name === x.value ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select>`
    : x.key === "bluffs" ? x.ids.map((b, i) => `<select data-bluff="${i}">${roleOptions(b, r => r.team === "good")}</select>`).join("")
    : `<b>${esc(x.value)}</b>`}</li>`).join("")}</ul></div>`;
  if (!["setup", "ended"].includes(g.phase)) html += `<div class="card row"><button data-act="stwin" data-v="good">宣布善良方获胜</button>
    <button data-act="stwin" data-v="evil">宣布邪恶方获胜</button></div>`;
  return html;
}

// ---------- night ----------
// 夜晚任务是全屏遮罩，但右上角设置和功能弹窗始终位于它之上。
// 首夜先展示角色卡，之后每夜保留一行身份提示；玩家也能随时从设置查看角色和聊天。
function nightRoleLine() {
  const me = S.me;
  if (!me.role) return "";
  const team = me.team || me.role.team;
  return `<div class="nightrole ${team}"><span class="type">${TYPE_ZH[me.role.type] || esc(me.role.type)}</span>
    <span class="tag-${team}">${TEAM_ZH[team] || team}</span><b>${esc(me.role.name)}</b><span class="small muted">${esc(me.role.ability)}</span></div>
    <div class="row night-shortcuts"><button data-act="feature" data-v="chat">聊天</button>
      <button data-act="feature" data-v="me">查看角色</button></div>`;
}

function nightIntro() {
  const me = S.me;
  return `<div class="inner nightintro">${rejoinBanner()}<h3>${esc(S.game.label)}</h3>
    <p>先看清你是谁。切勿向任何人展示你的屏幕。</p>
    ${roleCard(me.role, me.team || me.role.team)}
    <button class="primary big" data-act="roleseen">知道了，开始夜晚</button></div>`;
}

function nightView() {
  const t = S.task;
  if (S.game.night === 1 && S.me.role && !roleSeen.has()) return `<div class="night">${nightIntro()}</div>`;
  if (!t) {
    const me = S.me, res = me.last_answer;
    const k = me.karma != null && res ? `<p>${res === "right" ? "答对了：善恶值 +1。" : "答错了：善恶值 −1。"}
      你的善恶值：<b>${me.karma > 0 ? "+" : ""}${me.karma}</b></p>` : "";
    return `<div class="night"><div class="inner">${rejoinBanner()}${forcedActions()}${nightRoleLine()}<div class="done"><b>你完成了。</b>
      ${k}把手机翻过来放好，等天亮。</div></div></div>`;
  }
  let body = "";
  if (t.kind === "choose") {
    const chosen = ui.picks;
    body = `<p>${esc(t.text)}</p><div class="choice">${t.candidates.map(id => `<button class="${chosen.includes(id) ? "sel" : ""}"
      data-act="pick" data-pid="${id}">${esc(nameOf(id))}${id === S.me.id ? "（你）" : ""}</button>`).join("")}</div>
      <p class="small muted">已选 ${chosen.length}/${t.pick}</p>
      <button class="primary big" data-act="submit" ${chosen.length === t.pick ? "" : "disabled"}>确认</button>
      ${t.allow_none ? `<button class="big" data-act="none">谁都不选</button>` : ""}`;
  } else if (t.kind === "character") {
    body = `<p>${esc(t.text)}</p>${roleSelect(`nt-${t.id}-c`, t.options)}
      <button class="primary big" data-act="submitchar">确认</button>
      ${t.allow_none ? `<button class="big" data-act="none">谁都不选</button>` : ""}`;
  } else if (t.kind === "player_character") {
    body = `<p>${esc(t.text)}</p><div class="stack">${playerSelect(`nt-${t.id}-p`, t.candidates)}${roleSelect(`nt-${t.id}-c`, t.options)}</div>
      <button class="primary big" data-act="submitpc">确认</button>`;
  } else if (t.kind === "decoy") {
    body = `<p>${esc(t.text)}</p><div class="choice">${t.options.map(o =>
      `<button data-act="decoy" data-v="${esc(o)}">${esc(o)}</button>`).join("")}</div>`;
  } else {
    body = `<div class="lines">${t.lines.map(l => `<p>${esc(l)}</p>`).join("")}</div>
      <p class="small muted">这一条也会存进你的笔记本。</p>
      <button class="primary big" data-act="ack">知道了</button>`;
  }
  return `<div class="night"><div class="inner">${rejoinBanner()}${forcedActions()}${nightRoleLine()}<h3>${esc(S.game.label)}</h3><h2>${esc(t.title)}</h2>${body}</div></div>`;
}

// ---------- chat ----------
// ui.thread: "" for everyone, or the other player's id. ui.read: thread -> last message id read.
function threadOf(m) { return m.to ? (m.from === S.me.id ? m.to : m.from || "anon") : ""; }
const sender = m => m.from === S.me.id ? (m.anon ? "你（匿名）" : "你") : m.from ? nameOf(m.from) : "匿名";
function unread() {
  const read = ui.read || {}, out = { total: 0 };
  for (const m of S.chat || []) {
    if (m.from === S.me.id) continue;
    const t = threadOf(m);
    if (m.id > (read[t] || 0)) { out[t] = (out[t] || 0) + 1; out.total++; }
  }
  return out;
}
function chatView() {
  const t = ui.thread || "", msgs = (S.chat || []).filter(m => threadOf(m) === t);
  ui.read = { ...(ui.read || {}), [t]: msgs.length ? msgs[msgs.length - 1].id : (ui.read || {})[t] || 0 };
  const u = unread(), people = S.players.filter(p => p.id !== S.me.id);
  const anonIn = (S.chat || []).some(m => m.to && !m.from);
  const chip = (id, label) => `<button class="${t === id ? "sel" : ""}" data-act="thread" data-v="${id}">${esc(label)}${
    u[id] ? ` <span class="count">${u[id]}</span>` : ""}</button>`;
  return `<div class="card stack"><h3>聊天${S.game.phase === "night" ? " · 夜晚也可以沟通" : ""}</h3>
    <div class="threads">${chip("", "所有人")}${anonIn ? chip("anon", "匿名") : ""}${people.map(p => chip(p.id, p.name + (p.agent ? "（Agent）" : ""))).join("")}</div>
    <p class="small muted">${t === "anon" ? "有人匿名发给你的私聊。你无法回复。"
      : t ? `与 ${esc(nameOf(t))} 的私聊。别人看不到这些消息。` : "本局所有人都能看到这些消息。"}</p>
    <div class="msgs" id="msgs">${msgs.length ? msgs.map(m => `<div class="msg${m.from === S.me.id ? " mine" : ""}">
      <span class="lbl">${esc(sender(m))} · ${esc(m.label)}</span>${esc(m.text)}</div>`).join("")
      : `<p class="muted small">还没有消息。</p>`}</div>
    ${t === "anon" ? ""
      : `<div class="row"><input id="chat-text" class="grow" maxlength="300" placeholder="${t ? "私聊消息" : "发给大家"}"
          value="${esc(ui.form["chat-text"] || "")}"><button class="primary" data-act="sendchat">发送</button></div>
        ${S.game.anon_chat ? `<label class="row small"><input type="checkbox" id="chat-anon" ${ui.anon ? "checked" : ""}
          style="width:auto"> 不署我的名字发送</label>` : ""}`}</div>`;
}

// ---------- dawn: the narrator tells the story of the night ----------
function dawnView() {
  const n = S.narration, mine = n.narrator === S.me.id;
  let body;
  if (mine) {
    // The story and the deaths are read separately: the facts are the only true part, so
    // the host reads them after the tale and can stop between the two.
    body = `<h2>你是说书人</h2>
      <p>把这段故事念给全镇听，或者讲你自己的版本。只有死亡是真的。
        其余都是编的，人名随机挑选。</p>
      <div class="row">${speechStop()}${speechButtons("story", "朗读故事")}${speechButtons("facts", "念死亡公告")}</div>
      <div class="lines story">${n.story.map((l, i) =>
        `<p class="${vcls("s" + i)}" data-voice="s${i}">${esc(l)}${speech.one("story", "s" + i)}</p>`).join("")}</div>
      ${n.facts.length ? `<h3>然后宣布</h3><div class="lines">${n.facts.map((l, i) =>
        `<p class="${vcls("f" + i)}" data-voice="f${i}"><b>${esc(l)}</b>${speech.one("facts", "f" + i)}</p>`).join("")}</div>` : ""}
      <div class="stack"><button data-act="newstory">再给我一个故事</button>
        <button class="primary big" data-act="narrationdone">清晨播报完成</button></div>`;
  } else {
    body = `<div class="done"><b>${esc(nameOf(n.narrator))} 是说书人</b>
      放下手机，听今晚的故事。</div>
      ${S.me.is_host ? `<p class="small muted" style="text-align:center">如果 ${esc(nameOf(n.narrator))} 念不了，
        <button data-act="narrationdone">跳过故事直接开始白天</button></p>` : ""}`;
  }
  return `<div class="night dawn"><div class="inner">${rejoinBanner()}${forcedActions()}<h3>黎明，第${S.game.day}天</h3>${body}</div></div>`;
}

// ---------- actions ----------
app.addEventListener("click", async ev => {
  if (ev.target.classList.contains("feature-backdrop")) { closeFeature(); return; }
  const b = ev.target.closest("[data-act]");
  if (!b || b.disabled) return;
  const d = b.dataset, act = d.act;
  try {
    switch (act) {
      case "host": case "join": {
        const name = document.getElementById("name")?.value.trim();
        const back = act === "join" && tokens.all().length;   // 这个浏览器可能已经在这局里有座位
        if (!name && !back) { toast("先填一下你的名字。"); document.getElementById("name")?.focus(); return; }
        let r;
        if (act === "host") r = await api("/api/games", { name });
        else r = await api(`/api/games/${encodeURIComponent(d.code)}/join`, { name, tokens: tokens.all() });
        if (r.pending) { waitForRejoin(r.code, r.pending); return; }
        if (r.rejoined) toast("欢迎回来。", "info");
        session.set({ code: r.code, token: r.token });
        connect(); return;
      }
      case "delgame": {
        if (!await ask(`删除 ${d.host} 的对局 ${d.code}？大厅里的所有人都会回到起始页。`)) return;
        await api(`/api/games/${d.code}/delete`, {}); toast("对局已删除。", "info"); loadGames(); return;
      }
      case "archive": openArchive(); return;
      case "home": ui.view = null; ui.result = false; S = null; render(); return;
      // 房主在结算屏上直接开下一局：新房间码，别人在首页的列表里点进来。
      case "again": {
        const name = S.me.name, edition = S.game.edition.id;
        const r = await api("/api/games", { name, edition });
        session.set({ code: r.code, token: r.token });
        ui.result = false; S = null;
        connect(); return;
      }
      case "archivetab": ui.archiveTab = d.v; render(); return;
      case "exportfile": {
        const sub = ui.archiveTab || "completed";
        await download(await fetch(`/api/archive/${sub}/${encodeURIComponent(d.file)}`)); return;
      }
      case "resumegame": {
        if (!await ask(`继续 ${d.host} 的对局？它会重新开始，玩家可以回来。`)) return;
        const r = await api(`/api/archive/paused/${encodeURIComponent(d.file)}/resume`, { name: ui.name || "", tokens: tokens.all() });
        ui.view = null; session.set({ code: r.code, token: r.token }); toast("对局回来了。计时器在等你。", "info");
        connect(); return;
      }
      case "exportgame": {
        const s = session.get();
        await download(await fetch(`/api/games/${s.code}/export`, { method: "POST", headers: { "Content-Type": "application/json" },
                                                                    body: JSON.stringify({ token: s.token }) })); return;
      }
      case "narrationdone": speech.stop(); send({ type: "narration_done" }); return;
      case "addagent": send({ type: "add_agent" }); return;
      case "fillagents": send({ type: "fill_agents" }); return;
      case "thread": ui.thread = d.v; render(); return;
      case "keyword": {
        const k = S.me.irl, word = document.getElementById("kw-w")?.value.trim();
        if (!word) return toast("先输入暗号。");
        send({ type: "keyword", player: d.extra ? document.getElementById("kw-p").value : k.target, word }); return;
      }
      case "sendchat": {
        const el = document.getElementById("chat-text"), text = el?.value.trim();
        if (!text) return;
        send({ type: "chat", text, to: ui.thread || null, anon: !!(S.game.anon_chat && ui.anon) });
        ui.form["chat-text"] = ""; el.value = "";
        scrollChatToBottom();
        return;
      }
      case "newstory": speech.stop(); send({ type: "new_story" }); return;
      case "annoy": send({ type: "annoy" }); return;
      case "helper": send({ type: "setting", key: "helper", value: +d.v }); return;
      case "learner": send({ type: "learner", player: d.pid, on: d.v === "1" }); return;
      case "narrator": {
        const el = document.getElementById("narrator-q");
        const text = (el?.value || "").trim();
        if (!text) return;
        ui.narratorBusy = true; ui.form["narrator-q"] = ""; render();
        send({ type: "narrator", text });
        return;
      }
      case "narrator-earlier": await loadNarratorEarlier(); return;
      case "settings":
        ui.modal = null; ui.settingsOpen = !ui.settingsOpen; render();
        if (ui.settingsOpen) requestAnimationFrame(() => document.querySelector(".fan-item")?.focus());
        return;
      case "feature": if (settingsItems().some(([k]) => k === d.v)) openFeature(d.v); return;
      case "closefeature": closeFeature(); return;
      case "feel": feel.set(d.k, d.v === "1"); if (d.v === "1" && d.k === "sound") { unlockAudio(); setTimeout(() => cue("day"), 50); } render(); return;
      case "rate": feel.set("rate", d.v); render(); return;
      case "voiceread": speech.read(voiceLines(d.what)); return;
      case "voiceone": {
        const line = voiceLines(d.what).find(l => l.id === d.id);
        if (line) speech.read([line]);
        return;
      }
      case "voicestop": speech.stop(); return;
      case "pausegame":
        if (await ask("暂停对局？所有人都会回到起始页。可以从「档案 · 已暂停」继续。")) send({ type: "pause_game" });
        return;
      case "leave":
        if (!confirm(S?.game.phase === "lobby" ? "离开这个对局？你的座位会空出来。"
                     : "在这台设备上离开这个对局？用同一个名字重新加入就能回来。")) return;
        if (S?.game.phase === "lobby") send({ type: "leave" });
        setTimeout(() => { session.clear(); S = null; ws?.close(); render(); }, 150); return;
      case "toggle": send({ type: "setting", key: d.k, value: +d.v }); return;
      case "pipetarget": send({ type: "pipe_target", player: d.pid }); return;
      case "rejoin": send({ type: "rejoin_answer", request: d.id, allow: d.v === "1" }); return;
      case "seat": send({ type: "seat", seat: +d.seat }); return;
      case "unseat": send({ type: "seat", seat: null }); return;
      case "begin": if (confirm("揭晓角色并开始第一夜？")) send({ type: "begin" }); return;
      case "sendpending": send({ type: "send_pending" }); return;
      case "addpending": {
        const pid = document.getElementById("addto").value, text = prompt(`发给 ${nameOf(pid)} 的消息：`);
        if (text) send({ type: "add_pending", player: pid, text }); return;
      }
      case "stkill": if (confirm(`杀死 ${nameOf(d.pid)}？`)) send({ type: "st_kill", player: d.pid }); return;
      case "strevive": send({ type: "st_revive", player: d.pid }); return;
      case "stgossip": send({ type: "st_gossip", request: d.id, verdict: d.v }); return;
      case "stmsg": { const text = prompt(`发给 ${nameOf(d.pid)} 的私聊：`); if (text) send({ type: "st_message", player: d.pid, text }); return; }
      case "stwin": if (confirm(`宣布${d.v === "good" ? "善良" : "邪恶"}方获胜？`)) send({ type: "st_win", team: d.v }); return;
      case "pref": {
        if (d.k === "mode") { send({ type: "mode", mode: d.v }); return; }
        if (d.k === "edition") { send({ type: "edition", edition: d.v }); return; }
        if (d.k === "theme") { send({ type: "theme", theme: d.v }); return; }
        const p = { ...S.me.prefs, [d.k]: d.v };
        send({ type: "prefs", team: p.team, style: p.style }); return;
      }
      case "kick": if (confirm(`移出 ${nameOf(d.pid)}？`)) send({ type: "kick", player: d.pid }); return;
      case "shape":
        if (d.v === "grid") { ui.grid = null; ui.shapeDraft = "grid"; render(); return; }
        ui.shapeDraft = null;
        send({ type: "room", shape: d.v, seats: S.room.seats || Math.max(S.players.length, 8) }); return;
      case "seats": send({ type: "room", shape: S.room.shape, seats: S.room.seats + +d.d }); return;
      case "gdim": {
        const G = ui.grid; G[d.k] = Math.max(1, Math.min(12, G[d.k] + +d.d));
        G.cells = G.cells.filter(([y, x]) => y < G.rows && x < G.cols); render(); return;
      }
      case "cell": {
        const G = ui.grid, y = +d.y, x = +d.x;
        const i = G.cells.findIndex(c => c[0] === y && c[1] === x);
        if (i >= 0) G.cells.splice(i, 1); else G.cells.push([y, x]);
        render(); return;
      }
      case "gclear": ui.grid.cells = []; render(); return;
      case "gapply": ui.shapeDraft = null; send({ type: "room", shape: "grid", rows: ui.grid.rows, cols: ui.grid.cols, cells: ui.grid.cells }); return;
      case "start": if (confirm("现在就开局？之后就没人能加入了。")) send({ type: "start" }); return;
      case "player": {
        const pid = d.pid; if (!pid) return;
        // 提名是一个个问过去的：只有被问到的人（S.day.asking）能点地图选人。
        if (S.game.phase === "nominations" && S.day.asking === S.me.id && S.me.alive
            && !S.day.nominators.includes(S.me.id)) {
          if (S.day.nominees.includes(pid)) return toast(`${nameOf(pid)} 今天已经被提名过了。`);
          ui.nominate = pid; render();
        } else if (S.game.phase === "nominations") {
          toast(`现在轮到 ${nameOf(S.day.asking)} 决定要不要提名。`);
        }
        return;
      }
      case "nominate-ok": send({ type: "nominate", target: ui.nominate }); ui.nominate = null; return;
      case "nominate-cancel": ui.nominate = null; render(); return;
      case "pass": send({ type: "pass" }); ui.nominate = null; return;
      case "artistcheck": {
        const text = document.getElementById("da-artist-text")?.value.trim();
        if (!text) return toast("先写下你的问题。");
        ui.form["da-artist-text"] = text; ui.artistBusy = true; ui.artistPreview = null;
        send({ type: "artist_preview", text }); render(); return;
      }
      case "artistask": send({ type: "artist_confirm", preview: d.id }); ui.artistPreview = null; ui.form["da-artist-text"] = ""; return;
      case "artistclear": ui.artistPreview = null; render(); return;
      case "dayact": {
        const payload = dayPayload(d.key, d.kind);
        const a = (S.me.day_actions || []).find(x => x.key === d.key);
        if (a?.public && !confirm(`${a.label}：所有人都能看到这一项。继续吗？`)) return;
        send({ type: "day_action", key: d.key, payload }); return;
      }
      case "none": send({ type: "task", task: S.task.id, response: S.task.kind === "choose" ? [] : null }); return;
      case "roleseen": roleSeen.add(); render(); return;
      case "submitchar": send({ type: "task", task: S.task.id, response: document.getElementById(`nt-${S.task.id}-c`).value }); return;
      case "submitpc": send({ type: "task", task: S.task.id, response: {
        player: document.getElementById(`nt-${S.task.id}-p`).value, character: document.getElementById(`nt-${S.task.id}-c`).value } }); return;
      case "stexec": {
        const night = d.night === "1";
        if (confirm(night ? `现在在夜晚处决 ${nameOf(d.pid)}？夜晚会继续。` : `现在就处决 ${nameOf(d.pid)}？这就是今天的处决，白天随之结束。`))
          send({ type: "st_execute", player: d.pid, night });
        return;
      }
      case "stanswer": {
        const text = document.getElementById(`req-${d.id}`)?.value || "";
        send({ type: "st_answer", request: d.id, text }); return;
      }
      case "vote": send({ type: "vote", yes: d.v === "1" }); return;
      case "pick": {
        const t = S.task, i = ui.picks.indexOf(d.pid);
        if (i >= 0) ui.picks.splice(i, 1);
        else { if (ui.picks.length >= t.pick) ui.picks.shift(); ui.picks.push(d.pid); }
        render(); return;
      }
      case "submit": send({ type: "task", task: S.task.id, response: ui.picks }); return;
      case "decoy": send({ type: "task", task: S.task.id, response: d.v }); return;
      case "ack": send({ type: "task", task: S.task.id, response: true }); return;
      case "pause": send({ type: "pause" }); return;
      case "resume": send({ type: "resume" }); return;
      case "addtime": send({ type: "add_time", seconds: +d.v }); return;
      case "advance": if (confirm("现在就进入下一阶段？")) send({ type: "advance" }); return;
      case "end": if (confirm("为所有人结束对局？这会公开魔典。")) send({ type: "end" }); return;
    }
  } catch (e) { toast(e.message); }
});
app.addEventListener("input", ev => {
  if (ev.target.id === "name") ui.name = ev.target.value;
  if (ev.target.id === "chat-text") ui.form["chat-text"] = ev.target.value;
  if (ev.target.id === "narrator-q") ui.form["narrator-q"] = ev.target.value;
  if (ev.target.id === "chat-anon") ui.anon = ev.target.checked;
});
app.addEventListener("change", async ev => {
  const el = ev.target, d = el.dataset;
  if (el.id === "importfile" && el.files[0]) {
    // 读文件的失败抛的是 DOMException，消息是英文；不能让它流到下面那个
    // toast(e.message) 里去，所以单独兜一句中文。
    let text;
    try { text = await el.files[0].text(); }
    catch { toast("这个文件读不出来，换一个再试。"); el.value = ""; return; }
    try {
      const r = await api("/api/archive/import", { text });
      toast(`已导入到「${r.folder === "paused" ? "已暂停" : "已结束"}」。`, "info");
      ui.archiveTab = r.folder; openArchive();
    } catch (e) { toast(e.message); el.value = ""; }
    return;
  }
  if (el.id && (el.id.startsWith("da-") || el.id.startsWith("nt-"))) {
    ui.form[el.id] = el.value;
    if (el.tagName === "SELECT") render();  // a dropdown can change the form; text boxes must not redraw mid-click
  }
  if (d.setting) send({ type: "setting", key: d.setting, value: +el.value });
  if (d.char) {
    const p = S.st.grimoire.find(x => x.id === d.char);
    send({ type: "set_character", player: d.char, role: el.value, shown: el.value === "drunk" ? (p.role === "drunk" ? p.shown : "washerwoman") : null });
  }
  if (d.shown) send({ type: "set_character", player: d.shown, role: "drunk", shown: el.value });
  if (d.stset) send({ type: "st_set", key: d.stset, value: el.value });
  if (d.bluff != null) {
    const ids = [...S.st.status.find(x => x.key === "bluffs").ids]; ids[+d.bluff] = el.value;
    send({ type: "st_set", key: "bluffs", value: ids });
  }
  if (d.pending) send({ type: "edit_pending", player: d.pending, index: +d.index, lines: el.value.split("\n") });
});
document.addEventListener("keydown", ev => {
  if (ev.key === "Escape" && ui.modal) { ev.preventDefault(); closeFeature(); }
  else if (ev.key === "Escape" && ui.settingsOpen) { ev.preventDefault(); ui.settingsOpen = false; render(); document.getElementById("settings-button")?.focus(); }
  if (ev.key === "Enter" && ev.target.id === "chat-text") { ev.preventDefault(); document.querySelector('[data-act="sendchat"]')?.click(); }
  if (ev.key === "Enter" && ev.target.id === "narrator-q") { ev.preventDefault(); document.querySelector('[data-act="narrator"]')?.click(); }
});

connect();
render();
