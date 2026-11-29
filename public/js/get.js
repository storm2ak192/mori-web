import { separateVideoAudioFile } from "./modules/tools/spleeterWeb.js";
const $ = (id) => document.getElementById(id);
const NM_MAX_SEC = 600, NM_MAX_BYTES = 100 * 1024 * 1024;
let info = null, url = "", mode = "video", height = 0, busy = false;

const show = (el, on = true) => (el.hidden = !on);
const fail = (id, m) => { $(id).textContent = m; show($(id)); };
const api = async (path, opt) => {
  const r = await fetch(path, opt); let j = null;
  try { j = await r.json(); } catch {}
  if (!r.ok) throw new Error((j && j.error) || "حصل خطأ، حاول تاني.");
  return j;
};
function setProg(text, pct) { show($("prog")); $("ptext").textContent = text; $("pbar").style.width = (pct || 0) + "%"; }
function lock(on) { busy = on; $("watch").disabled = on; $("dl").disabled = on; $("check").disabled = on; }

$("check").onclick = async () => {
  url = $("url").value.trim(); show($("err1"), false); show($("opts"), false); show($("out"), false);
  if (!/^https?:\/\//i.test(url)) return fail("err1", "اكتب رابط صحيح يبدأ بـ http أو https.");
  $("check").disabled = true; $("check").textContent = "جاري التحليل...";
  try {
    info = await api("/api/info?url=" + encodeURIComponent(url));
    $("title").textContent = info.title;
    $("thumb").src = info.thumbnail || ""; $("thumb").style.visibility = info.thumbnail ? "visible" : "hidden";
    const d = info.duration ? Math.round(info.duration) : 0;
    $("meta").textContent = d ? Math.floor(d / 60) + ":" + String(d % 60).padStart(2, "0") + " دقيقة" : "";
    const tooLong = info.duration && info.duration > NM_MAX_SEC;
    document.querySelectorAll("#modes .chip").forEach((c) => {
      const m = c.dataset.mode; let off = false;
      if (m.startsWith("video") && !info.hasVideo) off = true;
      if (m.endsWith("nomusic") && tooLong) off = true;
      c.classList.toggle("off", off);
    });
    show($("nmnote"), !!tooLong);
    $("nmnote").textContent = tooLong ? "خيارات «بدون موسيقى» متاحة للمقاطع حتى 10 دقائق فقط." : "";
    renderQuals(); setMode(info.hasVideo ? "video" : "audio"); show($("opts"));
  } catch (e) { fail("err1", e.message); }
  $("check").disabled = false; $("check").textContent = "تحليل الرابط";
};
function renderQuals() {
  const q = $("quals"); q.innerHTML = "";
  const list = info.qualities.length ? info.qualities : [0];
  height = list[list.length - 1];
  list.forEach((h) => {
    const c = document.createElement("div"); c.className = "chip" + (h === height ? " on" : "");
    c.textContent = h ? h + "p" : "أفضل جودة متاحة"; c.onclick = () => { height = h; renderQuals2(); };
    c.dataset.h = h; q.appendChild(c);
  });
}
function renderQuals2() { document.querySelectorAll("#quals .chip").forEach((c) => c.classList.toggle("on", +c.dataset.h === height)); }
function setMode(m) {
  mode = m;
  document.querySelectorAll("#modes .chip").forEach((c) => c.classList.toggle("on", c.dataset.mode === m));
  show($("qwrap"), m.startsWith("video"));
}
$("modes").onclick = (e) => { const c = e.target.closest(".chip"); if (c && !c.classList.contains("off") && !busy) setMode(c.dataset.mode); };

async function pollJob(id, label) {
  for (;;) {
    const j = await api("/api/job?id=" + id);
    if (j.status === "error") throw new Error(j.error || "فشل التحميل.");
    if (j.status === "ready") return j;
    setProg(label + " " + Math.round(j.percent || 0) + "%", j.percent || 0);
    await new Promise((r) => setTimeout(r, 1200));
  }
}
async function run(action) {
  if (busy) return;
  lock(true); show($("err2"), false); show($("out"), false); $("player").innerHTML = ""; show($("save"), false);
  try {
    const wantVideo = mode.startsWith("video"), nomusic = mode.endsWith("nomusic");
    setProg("جاري التحميل من المصدر...", 0);
    const { id } = await api("/api/start", { method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ url, kind: wantVideo ? "video" : "audio", height: wantVideo ? height : 0, title: info.title }) });
    const job = await pollJob(id, "جاري التحميل من المصدر");
    let fileUrl = "/api/file?id=" + id, dlUrl = fileUrl + "&download=1", dlName = null, isVideo = wantVideo;
    if (nomusic) {
      if (job.size > NM_MAX_BYTES) throw new Error("الملف أكبر من 100MB، مش هينفع نشيل الموسيقى منه. جرّب جودة أقل.");
      setProg("جاري تجهيز الملف...", 0);
      const blob = await (await fetch(fileUrl)).blob();
      const res = await separateVideoAudioFile(blob, (p) => setProg(p.message || "جاري فصل الموسيقى عن الكلام...", p.percent || 0));
      if (wantVideo) {
        setProg("جاري دمج الصوت مع الفيديو...", 100);
        const m = await api("/api/mux?id=" + id, { method: "POST", body: res.blob });
        fileUrl = "/api/file?id=" + m.id; dlUrl = fileUrl + "&download=1";
      } else {
        fileUrl = dlUrl = URL.createObjectURL(res.blob); dlName = (info.title || "audio") + " (بدون موسيقى).wav";
      }
    }
    show($("prog"), false); show($("out"));
    const el = document.createElement(isVideo ? "video" : "audio"); el.controls = true; el.src = fileUrl; el.preload = "metadata";
    if (action === "watch") { $("player").appendChild(el); el.play().catch(() => {}); }
    const a = $("save"); a.href = dlUrl; if (dlName) a.download = dlName; else a.removeAttribute("download");
    show(a);
    if (action === "download") a.click();
  } catch (e) { show($("prog"), false); fail("err2", e.message); }
  lock(false);
}
$("watch").onclick = () => run("watch");
$("dl").onclick = () => run("download");
