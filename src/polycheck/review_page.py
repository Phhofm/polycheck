"""The LLM Review UI (review.html): the dedicated review lane view.

Local-first config (Qwen4 keyless on loopback by default, remote
endpoints via toggle), deep-dive default, live progress, prioritized
history cards. One view per analysis lane — the findings dashboard
stays lean. The shared System card comes from
:mod:`polycheck.dashboard`; review runs and scores live in
:mod:`polycheck.review`.
"""
from __future__ import annotations

import json
from pathlib import Path

from .dashboard import (
    _FAVICON,
    _SYSCARD_HTML,
    _SYSTEM_CSS,
    _SYSTEM_JS,
    _esc,
)
from .history import rescan_possible

_REVIEW_CATEGORIES = {"architecture", "structure", "consolidation", "docs",
                      "api", "ux", "workflow"}

LOCAL_REVIEW_DEFAULTS = {
    "base_url": "http://127.0.0.1:8138/v1",
    "model": "qwen4-local",
}


def _review_item(s: dict, verified: bool = False) -> str:
    """One suggestion's rendered card item — one markup, three call
    sites used to carry three drifted copies of the same f-string."""
    prio = _esc(str(s.get("priority", "low"))).lower()
    ok_chip = ('<span class="chip ok">verified</span>' if verified else "")
    cls = "rvitem rvok" if verified else "rvitem"
    return (
        f'<div class="{cls}">{ok_chip}'
        f'<span class="chip {prio}">{prio}</span> '
        f'<span class="rcat">{_esc(str(s.get("category", "")))}</span> '
        f'<b>{_esc(str(s.get("title", "")))}</b>'
        f'<div class="msg">{_esc(str(s.get("detail", ""))[:400])}</div></div>')


def _sorted_suggestions(doc: dict) -> list[dict]:
    """The review's suggestions, worst priority first."""
    return sorted(
        doc.get("suggestions") or [],
        key=lambda s: {"high": 0, "medium": 1, "low": 2}.get(
            str(s.get("priority", "low")), 3))


def _review_items(doc: dict) -> str:
    """The card's suggestion items: a validated review shows its
    confirmed items verified-flagged and names the uncertain remainder;
    an unvalidated one caps the plain list at 12. Unparseable raw model
    output is kept instead of silently showing nothing (D1)."""
    validation = doc.get("validation") or {}
    if validation.get("validated"):
        return _validated_items(doc)
    items = "".join(_review_item(s) for s in _sorted_suggestions(doc)[:12])
    if not items and doc.get("raw"):
        items = ('<div class="rvitem dim">model output could not be '
                 'parsed as JSON — raw text kept below</div>'
                 f'<pre class="rvraw">{_esc(str(doc["raw"])[:2000])}</pre>')
    return items


def _validated_items(doc: dict) -> str:
    """A validated review's items: confirmed ones verified-flagged, the
    uncertain remainder named so silence can never read as agreement."""
    suggestions = _sorted_suggestions(doc)
    validation = doc.get("validation") or {}
    confirmed = [s for s in suggestions if s.get("verified") is True]
    uncertain = [s for s in suggestions if s.get("verified") is not True]
    return (
        f'<div class="dim">validated: {validation.get("confirmed", 0)}'
        f' confirmed · {validation.get("rejected", 0)} rejected'
        f' · score {_esc(str((doc.get("review_score") or {}).get("score", "?")))}/100</div>'
        + "".join(_review_item(s, verified=True) for s in confirmed)
        + (f'<div class="dim" style="margin-top:8px">unverified '
           f'({len(uncertain)}) — the validator could not confirm '
           f'these</div>' if uncertain else "")
        + "".join(_review_item(s) for s in uncertain))


def _review_head(entry: dict, doc: dict, ts: str) -> str:
    """The card's header line: timestamp, model, mode, score, validation."""
    score = doc.get("review_score") or {}
    score_html = (f' · score {_esc(str(score.get("score", "?")))}/100'
                  f' ({_esc(str(score.get("n", 0)))} verified-checked)'
                  if score else "")
    validation = doc.get("validation") or {}
    val_html = (f' · {validation.get("confirmed", 0)} confirmed · '
                f'{validation.get("rejected", 0)} rejected'
                if validation.get("validated") else "")
    return (f'<b>{_esc(str(entry.get("ts_display", ts)))}</b> '
            f'<span class="dim">{_esc(str(entry.get("model", "?")))}'
            + (f' · {_esc(str(doc.get("mode")))}' if doc.get("mode") else "")
            + (f' · {_esc(str(doc.get("files_read", 0)))} files read'
               if doc.get("mode") == "dive" else "")
            + score_html + val_html + '</span>')


def _review_export(entry: dict, doc: dict, ts: str) -> str:
    """The copy/download bar with the review's full payload as embedded
    JSON — the LLM-context handoff for the next agent."""
    if not _sorted_suggestions(doc):
        return ""
    payload = json.dumps(
        {"ts": ts, "ts_display": entry.get("ts_display", ts),
         "model": entry.get("model"), "mode": doc.get("mode"),
         "validation": doc.get("validation"),
         "review_score": doc.get("review_score"),
         "suggestions": _sorted_suggestions(doc)},
        ensure_ascii=False).replace("</", "<\\/")
    return (
        '<div class="copybar">'
        f'<button type="button" class="rvcopy" data-ts="{_esc(ts)}">'
        'Copy as LLM context</button>'
        f'<button type="button" class="rvdl" data-ts="{_esc(ts)}">'
        'Download .md</button></div>'
        f'<script type="application/json" data-review="{_esc(ts)}">'
        f'{payload}</script>')


def _review_card(entry: dict, doc: dict) -> str:
    """One review-history card: head, suggestion items, export bar."""
    ts = entry.get("ts", "")
    return (f'<div class="rtcard">{_review_head(entry, doc, ts)}'
            f'{_review_items(doc)}{_review_export(entry, doc, ts)}</div>')


def _review_history_cards(report_dir: Path, newest_first: bool = True,
                          limit: int | None = None) -> str:
    """Rendered review-history cards, priority-sorted — shared by the
    dashboard teaser and the dedicated review view."""
    from .review import load_review, load_reviews

    index = load_reviews(report_dir)
    if newest_first:
        index = list(reversed(index))
    if limit:
        index = index[:limit]
    cards = [_review_card(entry, load_review(report_dir, entry.get("ts", ""))
                          or {}) for entry in index]
    return "".join(cards) or (
        '<div class="dim">no reviews yet — judgment calls the static '
        'analyzers cannot make</div>')


def _review_teaser(report_dir: Path, run_enabled: bool) -> str:
    """Compact LLM Review card on the findings dashboard: the latest
    review's state plus the link into the dedicated review view. The
    full form, live view, and history live on review.html — the lanes
    pattern: one view per analysis type."""
    from .review import load_review, load_reviews

    index = load_reviews(report_dir)
    body: str
    if index:
        latest = index[-1]
        doc = load_review(report_dir, latest.get("ts", "")) or {}
        n = len(doc.get("suggestions") or [])
        top = sorted(
            doc.get("suggestions") or [],
            key=lambda s: {"high": 0, "medium": 1, "low": 2}.get(
                str(s.get("priority", "low")), 3))[:3]
        top_html = "".join(
            '<div class="rvitem"><span class="chip '
            f'{_esc(str(s.get("priority", "low"))).lower()}">'
            f'{_esc(str(s.get("priority", "low")))}</span> '
            f'<b>{_esc(str(s.get("title", "")))}</b></div>' for s in top)
        body = (f'<div class="dim">{_esc(str(latest.get("ts_display", "")))}'
                f' · {_esc(str(latest.get("model", "?")))} · {n} suggestions</div>'
                + top_html)
    else:
        body = ('<div class="dim">no reviews yet — judgment calls the '
                'static analyzers cannot make</div>')
    run_hint = ('<div class="dim">Run reviews from the LLM Review view.'
                '</div>' if run_enabled else "")
    return (
        '<div class="runtime" id="reviewsection"><h2>LLM Review</h2>'
        f'<div class="rtcard">{body}</div>{run_hint}'
        '<a class="lane" href="review.html" style="display:inline-block;'
        'margin-top:8px">Open LLM Review →</a></div>')


REVIEW_PAGE_TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LLM Review — __TITLE__</title>
<meta name="description" content="polycheck LLM review — judgment-based findings beyond static analysis">
<style>
:root{--bg:#141416;--card:#1b1b1e;--text:#e8e6e1;--muted:#a5a1a0;--dim:#6f6c6a;--line:#2c2c2f;--line-soft:#232326;--amber:#f5a623;--mono:ui-monospace,SFMono-Regular,Menlo,monospace;--sans:system-ui,sans-serif;--radius:10px}
*{box-sizing:border-box}body{margin:0 auto;background:var(--bg);color:var(--text);font-family:var(--sans);padding:0 28px 60px;max-width:1180px}
header{display:flex;align-items:baseline;gap:14px;padding:26px 0 18px;border-bottom:1px solid var(--line)}
.wordmark{font-weight:800;font-size:20px}
.lanes{display:flex;gap:4px;margin-left:auto}
.lane{font-size:12px;padding:4px 12px;border:1px solid var(--line);color:var(--muted);text-decoration:none}
.lane.active{background:var(--amber);border-color:var(--amber);color:#0c0c0e;font-weight:700}
h1{font-size:22px;margin:24px 0 6px}
h2{font-size:16px;margin:26px 0 10px}
a{color:var(--amber)}
.rtcard{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;margin-bottom:12px}
.rvin{background:var(--bg);border:1px solid var(--line);color:var(--text);font-family:var(--mono);font-size:12px;padding:6px 8px;margin:0 6px 6px 0;width:270px}
button{background:var(--amber);border:none;color:#0c0c0e;font-weight:700;font-family:var(--sans);font-size:12px;padding:6px 14px;cursor:pointer}
button:disabled{opacity:.5;cursor:default}
.dim,.rvfact{color:var(--muted);font-size:12px}
.mono{font-family:var(--mono);font-size:11px}
.rvfact{margin-bottom:6px}
.hidden{display:none}
.chip{font-family:var(--mono);font-size:10px;padding:1px 6px;border:1px solid var(--line)}
.chip.high{color:#ff6b6b;border-color:#ff6b6b}
.chip.medium{color:var(--amber);border-color:var(--amber)}
.chip.low{color:var(--muted)}
.chip.ok{color:#7dd87d;border-color:#7dd87d}
.rvitem{padding:8px 0;border-top:1px solid var(--line-soft)}
.rvitem .rcat{font-family:var(--mono);font-size:10px;letter-spacing:.08em;color:var(--dim);margin:0 6px}
.rvitem .msg{color:var(--muted);font-size:12.5px;margin-top:2px}
.rvbar{height:6px;background:var(--line);margin:8px 0 4px}
.rvbarfill{height:6px;background:var(--amber);transition:width .6s}
.rvfiles{font-size:10.5px;color:var(--dim);word-break:break-all}
label{font-size:12.5px}
.rvseg{display:flex;gap:18px;margin-bottom:10px}
__SYSTEM_CSS__
</style></head>
<body>
<header>
  <a class="lane" href="dashboard.html">← Findings</a>
  <span class="wordmark">polycheck</span>
  <span class="lanes">
    <a class="lane" href="dashboard.html">Findings</a>
    <a class="lane active" href="review.html">LLM Review</a>
    <a class="lane" href="runtime.html">Runtime</a>
  </span>
</header>
<main>
<h1>LLM Review — __TITLE__</h1>
__SYSCARD__
<div class="dim">Judgment-based improvements the static analyzers cannot express — structure, docs, architecture, workflows, UX. Prioritized high → low. Results never enter the baseline or the score.</div>
__FORM__
<div class="rtcard" id="rvlive" hidden><button type="button" id="rvstop">Stop review</button></div>
<h2>Review history</h2>
__CARDS__
__STATIC_NOTE__
</main>
<script>
var PC = {project: __PROJECT__, local: __LOCAL__};
var rvrun = document.getElementById("rvrun");
var rvlocal = document.getElementById("rvlocal");
var rvremote = document.getElementById("rvremote");
function syncMode() {
  if (!rvlocal) return;
  document.getElementById("rvlocalbox").className = rvlocal.checked ? "" : "hidden";
  document.getElementById("rvremotebox").className = rvlocal.checked ? "hidden" : "";
}
if (rvlocal) { rvlocal.addEventListener("change", syncMode);
  rvremote.addEventListener("change", syncMode); syncMode(); }
var rvload = document.getElementById("rvload");
if (rvload) rvload.addEventListener("click", function() {
  rvload.disabled = true;
  fetch("/api/review/models", {method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({base_url: document.getElementById("rvbase").value.trim(),
      api_key: document.getElementById("rvkey").value})})
  .then(function(r){ return r.json(); }).then(function(d){
    rvload.disabled = false;
    var list = document.getElementById("rvmodels");
    list.innerHTML = "";
    if (!d.ok) { document.getElementById("rvstatus").textContent = "Models: " + (d.error || "failed"); return; }
    (d.models || []).forEach(function(m){
      var opt = document.createElement("option");
      opt.value = m; list.appendChild(opt);
    });
    document.getElementById("rvstatus").textContent = (d.models || []).length + " models loaded";
  }).catch(function(){ rvload.disabled = false;
    document.getElementById("rvstatus").textContent = "GUI server not running"; });
});
function pollReview(jobId) {
  var st = document.getElementById("rvstatus");
  var live = document.getElementById("rvlive");
  var stopBtn = document.getElementById("rvstop");
  if (stopBtn) {
    stopBtn.hidden = false;
    stopBtn.onclick = function() {
      stopBtn.disabled = true;
      st.textContent = "Stopping — freeing VRAM/RAM…";
      fetch("/api/stop", {method:"POST", headers:{"Content-Type":"application/json"},
        body: JSON.stringify({job_id: jobId})});
    };
  }
  var poll = setInterval(function(){
    fetch("/api/jobs").then(function(r){ return r.json(); }).then(function(jd){
      var job = (jd.jobs || []).filter(function(x){ return x.id === jobId; })[0];
      {
        fetch("/api/review/progress?project=" + encodeURIComponent(PC.project))
          .then(function(r){ return r.json(); }).then(function(pd){
          if (!pd.ok || !pd.active) return;
          live.hidden = false;
          var pct = Math.min(100, Math.round(100 * (pd.files_read || 0) / Math.max(pd.files_estimate || 30, 1)));
          var el = pd.started ? Math.max(0, Math.floor(Date.now() / 1000 - pd.started)) : 0;
          var eltxt = Math.floor(el / 60) + ":" + ("0" + (el % 60)).slice(-2);
          live.innerHTML = "<b>Live</b> <div class=dim>" + (pd.phase || "") + " · " + (pd.current || "") + " · " + eltxt + " elapsed</div>"
            + '<div class=rvbar><div class=rvbarfill style="width:' + pct + '%"></div></div>'
            + "<div class=dim>" + (pd.files_read || 0) + " files read · " + (pd.chars_read || 0).toLocaleString() + " chars · " + pct + "% est. coverage</div>"
            + '<div class="mono rvfiles">' + ((pd.files_read_list || []).slice(-6).join(" · ")) + "</div>";
        });
      }
      if (job && job.status === "running") return;
      clearInterval(poll);
      location.reload();
    });
  }, 2000);
}
var diveJobActive = false;
(function resumePolling() {
  if (!rvrun) return;
  fetch("/api/jobs").then(function(r){ return r.json(); }).then(function(jd){
    var jobs = (jd.jobs || []).filter(function(x){
      return x.profile === "review" && x.project === PC.project; });
    var job = jobs.filter(function(x){ return x.status === "running"; })[0];
    if (job) {
      diveJobActive = true;
      var st = document.getElementById("rvstatus");
      if (st) st.textContent = "A review is running — live progress below.";
      rvrun.disabled = true;
      rvrun.textContent = "A review is currently running";
      pollReview(job.id);
      return;
    }
    var failed = jobs.filter(function(x){
      return x.status === "failed" || x.status === "stopped"; })[0];
    if (failed) {
      var st = document.getElementById("rvstatus");
      if (st) st.textContent = "Last review " + failed.status +
        (failed.exit_code != null ? " (exit " + failed.exit_code + ")" : "") +
        (failed.log_tail ? " — " + failed.log_tail : "");
    }
  });
})();
if (rvrun) rvrun.addEventListener("click", function() {
  var st = document.getElementById("rvstatus");
  var isLocal = rvlocal.checked;
  rvrun.disabled = true;
  st.textContent = isLocal ? "Starting the local reviewer (loads Qwen4 on demand)…" : "Reviewing…";
  fetch("/api/review", {method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({project: PC.project,
      base_url: isLocal ? PC.local.base_url : document.getElementById("rvbase").value.trim(),
      model: isLocal ? PC.local.model : document.getElementById("rvmodel").value.trim(),
      api_key: isLocal ? "" : document.getElementById("rvkey").value,
      mode: document.getElementById("rvbundle").checked ? "bundle" : "dive"})})
  .then(function(r){ return r.json(); }).then(function(d){
    if (!d.ok) { st.textContent = "Error: " + (d.error || "failed"); rvrun.disabled = false; return; }
    pollReview(d.job.id);
  }).catch(function(){ rvrun.disabled = false;
    st.textContent = "GUI server not running — polycheck dashboard --serve"; });
});
function reviewMd(ts) {
  var el = document.querySelector('script[data-review="' + ts + '"]');
  if (!el) return "";
  var d = JSON.parse(el.textContent);
  var out = ["# polycheck LLM review — " + (d.ts_display || d.ts) +
             " · model " + (d.model || "?")];
  var v = d.validation || {};
  if (v.validated) out.push("validated: " + (v.confirmed || 0) +
    " confirmed · " + (v.rejected || 0) + " rejected" +
    (d.review_score ? " · score " + d.review_score.score + "/100" : ""));
  (d.suggestions || []).forEach(function(s) {
    out.push("", "## [" + (s.priority || "low") + " · " +
      (s.category || "") + "] " + (s.title || ""));
    if (s.detail) out.push(s.detail);
    if (s.evidence) out.push("evidence: " + s.evidence);
    out.push("verified: " + (s.verified === true ? "confirmed" :
      (s.verified === false ? "rejected" : "uncertain")));
  });
  return out.join("\\n");
}
document.querySelectorAll(".rvcopy").forEach(function(b) {
  b.addEventListener("click", function() {
    navigator.clipboard.writeText(reviewMd(b.dataset.ts)).then(function() {
      b.textContent = "Copied ✓";
    });
  });
});
document.querySelectorAll(".rvdl").forEach(function(b) {
  b.addEventListener("click", function() {
    var blob = new Blob([reviewMd(b.dataset.ts)], {type: "text/markdown"});
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "polycheck-review-" + b.dataset.ts + ".md";
    a.click();
    URL.revokeObjectURL(a.href);
  });
});
__SYSTEM_JS__
</script>
</body></html>
"""


def generate_review_page(report_dir: Path, project: str = "") -> Path:
    """Generate the dedicated LLM Review view (review.html): local-first
    config (Qwen4 keyless on loopback by default, remote endpoints via
    toggle), deep-dive default, live progress, prioritized history.
    One view per analysis lane — the findings dashboard stays lean."""
    report_dir = Path(report_dir)
    local = LOCAL_REVIEW_DEFAULTS
    run_enabled = rescan_possible(report_dir)
    cards = _review_history_cards(report_dir)
    form = ""
    if run_enabled:
        local_facts = (
            '<div class="rvfact mono">endpoint '
            f'{_esc(local["base_url"])} · model {_esc(local["model"])}</div>'
            '<div class="dim">Runs on this machine: the 36 GB model streams '
            'from the SSD. The GPU holds attention + quantized KV cache '
            '(~7.5 of 12 GB VRAM during a review), the MoE experts compute '
            'on CPU — that split is what makes ~25 tokens/s possible on a '
            '12 GB card at all. The server starts on demand and STAYS WARM '
            'after a review — the next one is fast. Unload it from any '
            'System card to free VRAM and RAM. Nothing is uploaded '
            'anywhere.</div>')
        form = (
            '<div class="rtcard" id="rvform">'
            '<div class="rvseg">'
            '<label><input type="radio" name="rvwhere" id="rvlocal" checked>'
            ' <b>Local (default)</b> — Qwen4-35B-A3B, keyless, code never '
            'leaves this machine</label>'
            '<label><input type="radio" name="rvwhere" id="rvremote"> '
            '<b>Remote</b> — any OpenAI-compatible endpoint</label>'
            '</div>'
            '<div id="rvlocalbox">' + local_facts + '</div>'
            '<div id="rvremotebox" class="hidden">'
            '<input id="rvbase" class="rvin" '
            'placeholder="https://openrouter.ai/api/v1" autocomplete="off">'
            '<input id="rvmodel" class="rvin" list="rvmodels" '
            'placeholder="model id (or pick below)" autocomplete="off">'
            '<datalist id="rvmodels"></datalist>'
            '<button type="button" id="rvload">Load models</button>'
            '<input id="rvkey" class="rvin" type="password" '
            'placeholder="API key" autocomplete="off">'
            '</div>'
            '<label class="dim"><input type="radio" name="rvmode" '
            'id="rvdive" checked> '
            'deep dive (default — the model explores the repo itself, '
            'live progress below)</label> · '
            '<label class="dim"><input type="radio" name="rvmode" '
            'id="rvbundle"> '
            'bundle mode (single-shot, curated bundle)</label>'
            '<br><button type="button" id="rvrun">Run review</button>'
            '<span id="rvstatus" class="dim"></span>'
            '<div class="dim">A credential guard refuses the run if the '
            'material matches a secret pattern. Suggestions never enter '
            'the baseline, the diff, or the score.</div>'
            '</div>')
    static_note = "" if run_enabled else (
        '<div class="dim">Static page — run reviews from the GUI '
        '(polycheck dashboard --serve).</div>')
    doc = (REVIEW_PAGE_TEMPLATE
           .replace('<meta charset="utf-8">',
                    '<meta charset="utf-8">' + _FAVICON)
           .replace("__TITLE__", _esc(project or "project"))
           .replace("__SYSCARD__", _SYSCARD_HTML if run_enabled else "")
           .replace("__SYSTEM_JS__", _SYSTEM_JS if run_enabled else "")
           .replace("__SYSTEM_CSS__", _SYSTEM_CSS if run_enabled else "")
           .replace("__FORM__", form)
           .replace("__CARDS__", cards)
           .replace("__STATIC_NOTE__", static_note)
           .replace("__PROJECT__", json.dumps(project, ensure_ascii=False))
           .replace("__LOCAL__", json.dumps(local, ensure_ascii=False)))
    out = report_dir / "review.html"
    out.write_text(doc, encoding="utf-8")
    return out
