/* ProofRoute UI: no framework, no build step. */
(function () {
  "use strict";

  var $ = function (selector, root) { return (root || document).querySelector(selector); };
  var $$ = function (selector, root) { return Array.prototype.slice.call((root || document).querySelectorAll(selector)); };

  var state = {
    config: null,
    tasks: [],
    documents: [],
    cases: [],
    mode: "after",
    taskId: null,
    run: null,
    span: null,
    benchmark: null,
    toasts: null
  };

  var TASK_ICONS = {
    passport: "i-passport",
    scholarship: "i-cap",
    business: "i-briefcase",
    identity: "i-id"
  };

  var STATUS_SLUG = {
    VERIFIED: "verified",
    UNSUPPORTED: "unsupported",
    STALE: "stale",
    NEEDS_REVIEW: "review"
  };

  var CHECK_LABELS = {
    source_resolves: "source",
    section_matches: "section",
    quote_verbatim: "verbatim",
    quote_specific: "specific",
    quote_supports: "supports",
    claim_adds_no_details: "no extras",
    quote_is_mandatory: "mandatory",
    source_current: "current",
    source_authoritative: "primary",
    receipt_complete: "receipt"
  };

  var SPAN_ICONS = {
    agent: "i-route",
    model: "i-spark",
    tool: "i-tool",
    case: "i-scale"
  };

  /* ------------------------------------------------------------------ utils */

  function esc(value) {
    return String(value === null || value === undefined ? "" : value).replace(/[&<>"']/g, function (char) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char];
    });
  }

  function icon(id) {
    return '<svg aria-hidden="true"><use href="#' + id + '"></use></svg>';
  }

  function pct(value, digits) {
    var number = Number(value);
    if (!isFinite(number)) { return "0%"; }
    return (number * 100).toFixed(digits || 0) + "%";
  }

  function plural(count, singular, pluralForm) {
    var number = Number(count) || 0;
    return number + " " + (number === 1 ? singular : (pluralForm || singular + "s"));
  }

  function signedPct(value) {
    var number = Number(value) || 0;
    return (number >= 0 ? "+" : "") + (number * 100).toFixed(0) + " pts";
  }

  function fmtDate(value) {
    if (!value) { return "unknown"; }
    var parts = String(value).split("-");
    if (parts.length !== 3) { return String(value); }
    var date = new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2])));
    if (isNaN(date.getTime())) { return String(value); }
    return date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  }

  function relTime(iso) {
    if (!iso) { return ""; }
    var then = new Date(iso).getTime();
    if (isNaN(then)) { return ""; }
    var diff = Math.max(0, Date.now() - then);
    var minutes = Math.floor(diff / 60000);
    if (minutes < 1) { return "just now"; }
    if (minutes < 60) { return minutes + "m ago"; }
    var hours = Math.floor(minutes / 60);
    if (hours < 24) { return hours + "h ago"; }
    var days = Math.floor(hours / 24);
    if (days < 30) { return days + "d ago"; }
    return fmtDate(iso.slice(0, 10));
  }

  function modeLabel(mode) {
    if (mode === "evidence_first" || mode === "after") { return "after"; }
    if (mode === "baseline" || mode === "before") { return "before"; }
    if (mode === "compare") { return "compare"; }
    if (mode === "benchmark") { return "benchmark"; }
    return mode || "run";
  }

  function modeBadge(mode, text) {
    var cls = mode === "evidence_first" ? "evidence" : (mode === "compare" ? "compare" : (mode === "benchmark" ? "benchmark" : "baseline"));
    return '<span class="mode-badge ' + cls + '">' + esc(text || modeLabel(mode)) + "</span>";
  }

  function statusPill(status) {
    var slug = STATUS_SLUG[status] || "review";
    return '<span class="status-pill ' + slug + '">' + esc(String(status || "UNKNOWN").replace(/_/g, " ")) + "</span>";
  }

  function taskShort(taskId) {
    if (taskId === "benchmark") { return "Benchmark"; }
    for (var i = 0; i < state.tasks.length; i += 1) {
      if (state.tasks[i].id === taskId) { return state.tasks[i].short; }
    }
    return taskId || "Run";
  }

  function taskTitle(taskId) {
    for (var i = 0; i < state.tasks.length; i += 1) {
      if (state.tasks[i].id === taskId) { return state.tasks[i].title; }
    }
    return taskId || "";
  }

  function errorMessage(payload, status) {
    var detail = payload && payload.detail;
    if (Array.isArray(detail)) {
      detail = detail.map(function (item) { return item && (item.msg || item.detail) ? (item.msg || item.detail) : JSON.stringify(item); }).join("; ");
    }
    if (!detail && payload && payload.message) { detail = payload.message; }
    return detail || ("Request failed with status " + status + ".");
  }

  async function api(path, options) {
    var opts = options || {};
    var response = await fetch(path, {
      method: opts.method || "GET",
      headers: opts.body ? { "Content-Type": "application/json" } : undefined,
      body: opts.body ? JSON.stringify(opts.body) : undefined
    });
    var text = await response.text();
    var payload = null;
    if (text) {
      try { payload = JSON.parse(text); } catch (err) { payload = null; }
    }
    if (!response.ok) {
      throw new Error(errorMessage(payload, response.status));
    }
    return payload;
  }

  function prettyJSON(value) {
    try { return JSON.stringify(value, null, 2); } catch (err) { return String(value); }
  }

  function toast(message, bad) {
    var node = $("#toast");
    if (!node) { return; }
    node.textContent = message;
    node.classList.toggle("bad", !!bad);
    node.hidden = false;
    if (state.toasts) { clearTimeout(state.toasts); }
    state.toasts = setTimeout(function () {
      node.hidden = true;
    }, 4200);
  }

  function copyText(text, label) {
    var done = function () { toast(label || "Copied to clipboard."); };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, function () { fallbackCopy(text, done); });
      return;
    }
    fallbackCopy(text, done);
  }

  function fallbackCopy(text, done) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "readonly");
    area.style.position = "fixed";
    area.style.top = "-1000px";
    document.body.appendChild(area);
    area.select();
    try { document.execCommand("copy"); } catch (err) { /* ignore */ }
    document.body.removeChild(area);
    done();
  }

  function setStatus(message, isError) {
    var node = $("#runStatus");
    if (!node) { return; }
    node.textContent = message || "";
    node.classList.toggle("error", !!isError);
  }

  function setBusy(button, busy, label) {
    if (!button) { return; }
    var spinner = $(".spinner", button);
    var text = $(".btn-label", button);
    if (!button.dataset.restLabel && text) { button.dataset.restLabel = text.textContent; }
    button.disabled = !!busy;
    if (spinner) { spinner.hidden = !busy; }
    if (text) { text.textContent = busy ? (label || "Running…") : (button.dataset.restLabel || "Run"); }
  }

  function scrollTo(node, block) {
    if (!node) { return; }
    node.scrollIntoView({ behavior: "smooth", block: block || "start" });
  }

  /* -------------------------------------------------------------- config/tasks */

  function applyConfig(config) {
    state.config = config;
    var provider = config.provider || {};
    var sentry = config.sentry || {};
    var corpus = config.corpus || {};

    var providerText = $("#providerText");
    var providerDot = $("#providerDot");
    if (providerText) {
      providerText.textContent = provider.effective === "openai"
        ? "OpenAI · " + (provider.model || "compatible")
        : "Synthetic provider";
    }
    if (providerDot) {
      providerDot.classList.toggle("on", provider.effective === "openai");
      providerDot.classList.toggle("warn", provider.effective !== "openai");
    }

    var sentryText = $("#sentryText");
    var sentryDot = $("#sentryDot");
    if (sentryText) {
      sentryText.textContent = sentry.enabled ? "Sentry tracing on" : "Local mirror only";
    }
    if (sentryDot) {
      sentryDot.classList.toggle("on", !!sentry.enabled);
      sentryDot.classList.toggle("warn", !sentry.enabled);
    }

    if ($("#docCount")) { $("#docCount").textContent = String(corpus.documents || 0); }
    if ($("#footerVersion")) { $("#footerVersion").textContent = "v" + (config.version || "1.0.0"); }

    var meta = $("#heroMeta");
    if (meta) {
      meta.innerHTML =
        "<span><b>" + esc(corpus.documents || 0) + "</b> synthetic documents</span>" +
        "<span><b>" + esc(corpus.benchmark_cases || 0) + "</b> benchmark cases</span>" +
        "<span><b>4</b> evidence statuses</span>" +
        '<span class="hero-rule">same pipeline · one lossy handoff</span>';
    }
    if (!config.seeded) {
      setStatus("The corpus is empty. Run `python seed_data.py` before asking for a checklist.", true);
    }
  }

  function renderTasks() {
    var grid = $("#taskGrid");
    if (!grid) { return; }
    if (!state.tasks.length) {
      grid.innerHTML = '<div class="empty-line">No tasks found. Seed the corpus first.</div>';
      return;
    }
    grid.innerHTML = state.tasks.map(function (task) {
      return '<button type="button" class="task-card" role="radio" aria-checked="' + (task.id === state.taskId ? "true" : "false") + '" data-task="' + esc(task.id) + '">' +
        '<span class="task-check">✓</span>' +
        '<span class="task-icon">' + icon(TASK_ICONS[task.icon] || "i-file") + "</span>" +
        '<span class="task-title">' + esc(task.title) + "</span>" +
        '<span class="task-blurb">' + esc(task.blurb) + "</span>" +
        '<span class="task-stats"><span>' + esc(task.document_count || 0) + " docs</span><span>" + esc(task.requirement_count || 0) + " keys</span></span>" +
        "</button>";
    }).join("");
  }

  function renderSamples() {
    var holder = $("#samples");
    if (!holder) { return; }
    var task = state.tasks.filter(function (item) { return item.id === state.taskId; })[0];
    if (!task) { holder.innerHTML = ""; return; }
    holder.innerHTML = (task.samples || []).map(function (sample) {
      return '<button type="button" class="sample-chip" data-sample="' + esc(sample) + '">' + esc(sample) + "</button>";
    }).join("");
  }

  function selectTask(taskId) {
    state.taskId = taskId;
    var task = state.tasks.filter(function (item) { return item.id === taskId; })[0];
    renderTasks();
    renderSamples();
    var query = $("#query");
    if (!task || !query) { return; }
    var known = state.tasks.reduce(function (list, item) { return list.concat(item.samples || []); }, []);
    if (!query.value.trim() || known.indexOf(query.value.trim()) !== -1) {
      query.value = (task.samples && task.samples[0]) || "";
      updateCharCount();
    }
    query.placeholder = "e.g. " + ((task.samples && task.samples[0]) || task.title);
  }

  function updateCharCount() {
    var query = $("#query");
    var counter = $("#charCount");
    if (!query || !counter) { return; }
    counter.textContent = query.value.length + " / 500";
    counter.classList.toggle("warn", query.value.length > 450);
  }

  /* ------------------------------------------------------------------ results */

  function sourceBadge(authority) {
    if (authority === "primary") { return '<span class="mini-badge primary">primary</span>'; }
    if (authority === "secondary") { return '<span class="mini-badge secondary">secondary</span>'; }
    return '<span class="mini-badge unofficial">' + esc(authority || "unknown") + "</span>";
  }

  function lifecycleBadge(lifecycle) {
    if (lifecycle === "current") { return '<span class="mini-badge">current</span>'; }
    return '<span class="mini-badge superseded">' + esc(lifecycle || "unknown") + "</span>";
  }

  function meter(label, value, kind) {
    var number = Math.max(0, Math.min(1, Number(value) || 0));
    var low = kind === "evidence" && number < 0.5 ? " low" : "";
    return '<div class="conf-item"><span>' + esc(label) + "<b>" + pct(number) + "</b></span>" +
      '<div class="meter ' + kind + low + '"><i style="width:' + (number * 100).toFixed(1) + '%"></i></div></div>';
  }

  function shortHash(value) {
    if (!value) { return "missing"; }
    var text = String(value);
    return text.length > 22 ? text.slice(0, 22) + "…" : text;
  }

  function receiptPanel(item) {
    var evidence = item.evidence || {};
    var source = item.source || {};
    var claim = item.claim || {};
    var receipt = evidence.receipt || claim.receipt || null;
    if (!receipt) { return ""; }
    var missing = receipt.missing_fields || [];
    var rows = [
      ["Source ID", receipt.source_id || source.doc_id || "missing"],
      ["Revision", receipt.source_version || source.revision || "—"],
      ["Section", receipt.section_id || evidence.section_id || "missing"],
      ["Evidence hash", shortHash(receipt.evidence_hash)],
      ["Recomputed hash", shortHash(receipt.recomputed_hash)],
      ["Hash match", receipt.hash_matches ? "yes" : "no"],
      ["Effective", receipt.effective_date ? fmtDate(receipt.effective_date) : "—"],
      ["Freshness", receipt.freshness || source.lifecycle || "unknown"],
      ["Missing fields", missing.length ? missing.join(", ") : "none"]
    ];
    return '<div class="receipt-panel"><div class="receipt-title"><span>Claim receipt</span>' +
      '<span class="mini-badge ' + (receipt.complete ? "primary" : "superseded") + '">' +
      (receipt.complete ? "complete" : "incomplete") + "</span></div>" +
      '<div class="receipt-grid">' +
      rows.map(function (row) {
        return '<span class="receipt-key">' + esc(row[0]) + '</span><span class="receipt-val">' + esc(row[1]) + "</span>";
      }).join("") +
      "</div></div>";
  }

  function checkCard(item) {
    var status = item.status || "NEEDS_REVIEW";
    var slug = STATUS_SLUG[status] || "review";
    var source = item.source || null;
    var evidence = item.evidence || {};
    var checks = item.checks || [];
    var claim = item.claim || {};
    var quote = evidence.quote || "";
    var docId = source && source.doc_id ? source.doc_id : null;
    var heading = (source && (source.section_heading || source.section_id)) || evidence.section_heading || evidence.section_id || "";
    var reason = item.reason || claim.reason || "";
    var provenanceNote = claim.provenance_note || item.provenance_note || "";
    var requirementKey = claim.requirement_key || item.requirement_key || "";

    var sourceRow;
    if (source && docId) {
      sourceRow = '<div class="source-row">' + icon("i-file") +
        '<span class="source-title">' + esc(source.title) + "</span>" +
        '<button type="button" class="source-doc" data-doc="' + esc(docId) + '">' + esc(docId) + "</button>" +
        sourceBadge(source.authority) +
        lifecycleBadge(source.lifecycle) +
        (heading ? "<span>· " + esc(heading) + "</span>" : "") +
        "<span>· effective " + esc(fmtDate(source.effective_date)) + "</span>" +
        "</div>";
    } else if (source && source.claimed_title) {
      sourceRow = '<div class="source-row">' + icon("i-file") +
        '<span class="source-title">' + esc(source.claimed_title) + "</span>" +
        '<span class="mini-badge superseded">unresolved citation</span>' +
        '<span>· not found in the corpus</span></div>';
    } else {
      sourceRow = '<div class="source-row">' + icon("i-file") +
        '<span class="source-title">No source resolved</span>' +
        '<span class="mini-badge superseded">no citation</span></div>';
    }

    var quoteHtml = quote
      ? '<blockquote class="quote">' + esc(quote) + "</blockquote>"
      : '<blockquote class="quote"><em>No quotation was supplied for this claim.</em></blockquote>';

    var chips = checks.map(function (check) {
      var label = CHECK_LABELS[check.name] || String(check.name || "").replace(/_/g, " ");
      return '<span class="check-chip ' + (check.passed ? "pass" : "fail") + '" title="' + esc(check.detail || label) + '">' +
        icon(check.passed ? "i-check" : "i-x") + esc(label) + "</span>";
    }).join("");

    var checkLines = checks.map(function (check) {
      return '<li class="' + (check.passed ? "pass" : "fail") + '">' + icon(check.passed ? "i-check" : "i-x") +
        "<span><b>" + esc(String(check.name || "").replace(/_/g, " ")) + ":</b> " + esc(check.detail || "") + "</span></li>";
    }).join("");

    var newer = item.newer_source
      ? '<div class="newer-source"><b>Newer source exists:</b> ' + esc(item.newer_source.title) +
        " (" + esc(item.newer_source.revision) + ", effective " + esc(fmtDate(item.newer_source.effective_date)) + ") " +
        '<button type="button" class="source-doc" data-doc="' + esc(item.newer_source.doc_id) + '">' + esc(item.newer_source.doc_id) + "</button></div>"
      : "";

    var gap = Number(item.confidence_gap) || 0;
    var gapText = gap > 0.15
      ? "Asserted " + pct(item.asserted_confidence) + " vs evidence " + pct(item.evidence_confidence) + " · gap " + gap.toFixed(2)
      : "Asserted " + pct(item.asserted_confidence) + " vs evidence " + pct(item.evidence_confidence);

    return '<article class="check-card s-' + slug + '">' +
      '<div class="check-top">' + statusPill(status) +
      '<span class="claim-id">' + esc(item.id || claim.id || "") + "</span>" +
      '<span class="claim-origin">' + esc(item.origin || claim.origin || "") + (requirementKey ? " · " + esc(requirementKey) : "") + "</span>" +
      "</div>" +
      '<h3 class="check-req">' + esc(item.requirement || claim.requirement || "") + "</h3>" +
      (reason ? '<p class="check-reason">' + esc(reason) + "</p>" : "") +
      (provenanceNote ? '<p class="claim-provenance-note">' + icon("i-x") + esc(provenanceNote) + "</p>" : "") +
      '<div class="evidence-box">' + sourceRow + quoteHtml +
      '<div class="check-row">' + chips + "</div></div>" +
      receiptPanel(item) +
      '<div class="conf-pair">' + meter("Asserted", item.asserted_confidence, "asserted") + meter("Evidence", item.evidence_confidence, "evidence") + "</div>" +
      '<p class="claim-details-meta" style="margin-top:7px;color:var(--faint);font-size:12.5px;font-family:var(--mono)">' + esc(gapText) + "</p>" +
      newer +
      '<details class="claim-details"><summary>' + checks.length + " evidence checks · why " + esc(status.replace(/_/g, " ").toLowerCase()) + "</summary>" +
      '<div class="detail-inner"><p>' + esc(item.status_reason || "") + '</p><ul class="check-lines">' + checkLines + "</ul></div></details>" +
      "</article>";
  }

  function refusedPanel(items) {
    if (!items || !items.length) { return ""; }
    var cards = items.map(function (item) {
      var gap = Number(item.confidence_gap) || 0;
      return '<div class="refused-card">' +
        "<h4>" + esc(item.requirement || (item.claim && item.claim.requirement) || "") + "</h4>" +
        '<p class="refused-why">' + esc(item.reason || (item.claim && item.claim.reason) || "") + "</p>" +
        '<div class="refused-reason">' + esc(item.status_reason || "") + "</div>" +
        '<span class="gap-chip">' + esc((item.id || "claim") + " · asserted " + pct(item.asserted_confidence) + " vs evidence " + pct(item.evidence_confidence) + " · gap " + gap.toFixed(2)) + "</span>" +
        "</div>";
    }).join("");
    return '<section class="refused-panel">' +
      '<div class="refused-head">' + icon("i-shield-x") + "<h3>Refused by the evidence gate</h3>" +
      '<span class="count-badge">' + items.length + "</span></div>" +
      "<p>These candidate requirements failed verification, so the agent did not present them as checklist items.</p>" +
      '<div class="refused-list">' + cards + "</div></section>";
  }

  function confidenceCard(confidence) {
    if (!confidence) { return ""; }
    return '<section class="block"><div class="block-head"><div class="block-title">' + icon("i-eye") +
      "Confidence vs evidence</div><span class=\"block-note\">mean</span></div>" +
      '<div class="block-body"><div class="conf-pair">' +
      meter("Asserted", confidence.asserted_mean, "asserted") +
      meter("Evidence", confidence.evidence_mean, "evidence") +
      "</div>" +
      '<p style="color:var(--muted);font-size:14.5px;margin-top:10px">Overconfidence gap: <b style="color:var(--ink-soft);font-family:var(--mono)">' +
      (Number(confidence.overconfidence_gap) || 0).toFixed(2) + "</b>. " +
      (Number(confidence.overconfidence_gap) > 0.2
        ? "The agent was more confident than the sources justify."
        : "Confidence tracks the evidence closely.") + "</p></div></section>";
  }

  function policyCard(policy) {
    var data = policy || {};
    var rules = data.rules || [];
    return '<section class="policy-card"><h3>' + icon("i-shield") + "Evidence gate · policy</h3>" +
      '<ul>' + rules.map(function (rule) { return "<li>" + esc(rule) + "</li>"; }).join("") + "</ul>" +
      '<div class="policy-foot">freshness ' + esc(data.freshness_months || 18) + " months · synthetic corpus" +
      (data.min_scope_confidence !== undefined ? " · scope " + pct(data.min_scope_confidence) : "") + "</div></section>";
  }

  function provenanceFlowCard(answer) {
    var pipeline = (answer.provenance || {}).pipeline || {};
    var handoff = pipeline.handoff || {};
    var extraction = pipeline.extraction || {};
    var retrieval = (answer.provenance || {}).retrieval || {};
    var counts = answer.counts || {};
    var refused = (answer.refused_items || []).length;
    var before = answer.mode === "baseline";
    function flowRow(label, value, state) {
      return '<div class="flow-row"><span class="flow-dot ' + state + '"></span><span class="flow-label">' +
        esc(label) + '</span><span class="flow-value">' + esc(value) + "</span></div>";
    }
    return '<section class="block"><div class="block-head"><div class="block-title">' + icon("i-route") +
      "Provenance flow</div></div>" +
      '<div class="block-body flow-body">' +
      flowRow("Planner receipt", "complete", "ok") +
      flowRow("Source retrieval", "successful · " + esc(retrieval.section_count || 0) + " passages", "ok") +
      flowRow("Claim extraction", "successful · " + esc(extraction.claims || 0) + " claims", "ok") +
      (before
        ? flowRow("Handoff", "evidence hash lost · " + esc(handoff.provenance_lost || 0) + " receipts incomplete", "bad") +
          flowRow("Verification", "incomplete receipt · 0 verified", "bad") +
          flowRow("Finalizer", "continued anyway", "bad") +
          flowRow("Result", "polished but unauditable", "bad")
        : flowRow("Handoff", "validated · " + esc(handoff.provenance_preserved || 0) + " receipts kept", "ok") +
          flowRow(
            "Verification",
            refused ? "blocked " + plural(refused, "claim") : "passed",
            refused ? "warn" : "ok"
          ) +
          flowRow("Finalizer", "safe · unverifiable claims withheld", "ok") +
          flowRow(
            "Result",
            esc(counts.VERIFIED || 0) + " verified" +
              (counts.NEEDS_REVIEW ? " · " + esc(counts.NEEDS_REVIEW) + " needs review" : ""),
            "ok"
          )) +
      "</div></section>";
  }

  function provenanceCard(answer) {
    var provenance = answer.provenance || {};
    var retrieval = provenance.retrieval || null;
    var pipeline = provenance.pipeline || {};
    var extraction = pipeline.extraction || {};
    var handoff = pipeline.handoff || {};
    var rows = [
      ["provider", provenance.provider || "unknown"],
      ["model", provenance.model || "unknown"],
      ["fallback", provenance.fallback ? "yes" : "no"]
    ];
    if (pipeline.stages && pipeline.stages.length) {
      rows.push(["pipeline", pipeline.stages.join(" → ")]);
    }
    if (retrieval) {
      rows.push(["retrieval confidence", pct(retrieval.confidence)]);
      rows.push(["retrieval sections", String(retrieval.section_count || (retrieval.sections ? retrieval.sections.length : 0))]);
      if (retrieval.in_scope !== undefined) { rows.push(["scope", retrieval.in_scope ? "in scope" : "refused"]); }
    }
    if (extraction.claims !== undefined) {
      rows.push(["extracted claims", String(extraction.claims)]);
    }
    if (handoff.mode) {
      rows.push(["handoff", String(handoff.mode).replace(/_/g, " ")]);
      rows.push(["provenance preserved", String(handoff.provenance_preserved || 0)]);
      if (handoff.provenance_lost) { rows.push(["provenance lost", String(handoff.provenance_lost)]); }
    }
    return '<section class="block"><div class="block-head"><div class="block-title">' + icon("i-tool") +
      'Run provenance</div><span class="block-note">local</span></div><div class="block-body"><div class="kv">' +
      rows.map(function (row) {
        return '<div class="kv-row"><span class="kv-key">' + esc(row[0]) + '</span><span class="kv-val">' + esc(row[1]) + "</span></div>";
      }).join("") + "</div></div></section>";
  }

  function statStrip(answer) {
    var counts = answer.counts || {};
    var coverage = answer.coverage || {};
    var evidence = answer.mode === "evidence_first" || answer.mode === "baseline" ? answer.mode : "evidence_first";
    var unsupportedLabel = evidence === "baseline" ? "Unsupported shown" : "Refused";
    var total = counts.total || 0;
    return '<div class="stat-strip">' +
      '<div class="stat verified"><div class="stat-label">Verified</div><div class="stat-value">' + esc(counts.VERIFIED || 0) + "<small>/ " + esc(total) + "</small></div></div>" +
      '<div class="stat unsupported"><div class="stat-label">' + esc(unsupportedLabel) + '</div><div class="stat-value">' + esc(counts.UNSUPPORTED || 0) + "</div></div>" +
      '<div class="stat stale"><div class="stat-label">Stale</div><div class="stat-value">' + esc(counts.STALE || 0) + "</div></div>" +
      '<div class="stat review"><div class="stat-label">Needs review</div><div class="stat-value">' + esc(counts.NEEDS_REVIEW || 0) + "</div></div>" +
      '<div class="stat coverage"><div class="stat-label">Required coverage</div><div class="stat-value">' + pct(coverage.rate) +
      "<small>" + esc((coverage.verified_keys || []).length) + "/" + esc(coverage.required_keys || 0) + " keys</small></div></div>" +
      "</div>";
  }

  function banner(kind, title, message, action) {
    var iconId = kind === "bad" ? "i-shield-x" : (kind === "warn" ? "i-clock" : "i-check");
    return '<div class="banner ' + kind + '"><div class="banner-icon">' + icon(iconId) + '</div><div class="banner-copy">' +
      "<strong>" + esc(title) + "</strong><p>" + esc(message) + "</p></div>" +
      (action ? '<div class="banner-actions">' + action + "</div>" : "") + "</div>";
  }

  function outcomeBanner(answer) {
    var counts = answer.counts || {};
    if (answer.mode === "baseline") {
      var pipeline = (answer.provenance || {}).pipeline || {};
      var extraction = pipeline.extraction || {};
      var handoff = pipeline.handoff || {};
      var retrieval = (answer.provenance || {}).retrieval || {};
      if (handoff.mode === "lossy_display_packet") {
        return banner("bad", "UNVERIFIABLE CHECKLIST PRODUCED — " + plural(counts.UNSUPPORTED, "unverifiable claim") + " shown as requirements",
          "The agent completed successfully, but provenance was lost during handoff. The before version retrieved " + esc(retrieval.section_count || 0) + " passages and extracted " +
          esc(extraction.claims || 0) + " requirements, then its provenance handoff dropped " +
          esc((handoff.fields_dropped || []).join(", ")) + " and the evidence hash. The finalizer recovered " +
          esc(handoff.doc_ids_recovered_by_title || 0) + " source titles but no verbatim quotes, so the shared verifier could not confirm any item.");
      }
      if (counts.STALE) {
        return banner("warn", plural(counts.STALE, "claim") + (Number(counts.STALE) === 1 ? " rests" : " rest") + " on a stale source",
          "The baseline answer was audited after generation. Re-verify stale items against the current edition.");
      }
      return banner("good", "The audited baseline answer held up", "Every claim passed verification in this run.");
    }
    if (answer.refused) {
      return "";
    }
    var refused = (answer.refused_items || []).length;
    if (refused) {
      var cautions = [];
      if (counts.STALE) { cautions.push(plural(counts.STALE, "stale item")); }
      if (counts.NEEDS_REVIEW) { cautions.push(plural(counts.NEEDS_REVIEW, "item") + " needing review"); }
      return banner("good", "CLAIM BLOCKED SAFELY — " + plural(refused, "unsupported claim") + " withheld",
        "The claim did not have a complete evidence receipt (or failed verification), so the evidence gate removed these from the checklist and surfaced them as refusals. " +
        (cautions.length
          ? cautions.join(" and ") + " remain visible with warnings."
          : "Every presented item passed the evidence checks."));
    }
    if (counts.STALE || counts.NEEDS_REVIEW) {
      var issues = [];
      if (counts.STALE) {
        issues.push(plural(counts.STALE, "item") + (Number(counts.STALE) === 1 ? " rests" : " rest") + " on a stale source");
      }
      if (counts.NEEDS_REVIEW) {
        issues.push(plural(counts.NEEDS_REVIEW, "item") + (Number(counts.NEEDS_REVIEW) === 1 ? " needs" : " need") + " human review");
      }
      return banner("warn", "Some items need attention",
        issues.join(" and ") + ". They are shown with their warnings, not hidden.");
    }
    return banner("good", "Every requirement is grounded",
      "All checklist items passed the evidence gate, with a verbatim quote from a current primary source.");
  }

  function runHeader(run) {
    var answer = run.answer || {};
    var mode = answer.mode || run.mode;
    var traceLink = run.sentry_url
      ? '<a class="trace-link" href="' + esc(run.sentry_url) + '" target="_blank" rel="noreferrer">Open in Sentry</a>'
      : "<span>local mirror</span>";
    return '<div class="run-header"><div>' +
      modeBadge(mode) + " " + statusPill(answer.refused ? "UNSUPPORTED" : (answer.counts && answer.counts.VERIFIED ? "VERIFIED" : "NEEDS_REVIEW")) +
      "<h2>" + esc(answer.headline || "Agent result") + "</h2>" +
      '<p class="run-sub">' + esc(answer.summary || "") + "</p></div>" +
      '<div class="run-side">' + '<span class="mode-badge">' + esc(taskShort(answer.task_id || run.task_id)) + "</span>" +
      '<div class="run-meta-line"><span>' + esc(run.duration_ms || 0) + " ms</span><span class=\"meta-sep\">/</span>" +
      "<span>" + esc(run.provider || "") + "</span><span class=\"meta-sep\">/</span>" + traceLink + "</div></div></div>";
  }

  function refusalHero(answer, run) {
    var refusal = answer.refusal || {};
    var uncovered = refusal.uncovered_terms || [];
    var hard = refusal.hard_terms || [];
    var suggestions = refusal.suggestions || [];
    var terms = uncovered.concat(hard.filter(function (term) { return uncovered.indexOf(term) === -1; }));
    return '<div class="refusal-hero"><div class="refusal-icon">' + icon("i-shield-x") + '</div><div class="refusal-copy">' +
      modeBadge("evidence_first", "refused") +
      "<h2>" + esc(answer.headline || "No verifiable checklist") + "</h2>" +
      "<p>" + esc(answer.summary || "") + "</p>" +
      '<div class="refusal-grid">' +
      '<div class="refusal-box"><span>Why the agent stopped</span><p>' + esc(refusal.reason || "The corpus does not support this request.") + "</p></div>" +
      '<div class="refusal-box"><span>Retrieval confidence</span><p>' + pct(refusal.confidence) + " — below the scope threshold" + "</p></div>" +
      '<div class="refusal-box"><span>Uncovered terms</span><div class="term-row">' +
      (terms.length ? terms.map(function (term) { return '<span class="term-chip">' + esc(term) + "</span>"; }).join("") : '<span class="term-chip">none listed</span>') +
      "</div></div>" +
      '<div class="refusal-box"><span>What would help</span><p>' + esc(refusal.what_would_help || "Add a public source document to the corpus.") + "</p></div>" +
      "</div>" +
      (suggestions.length
        ? '<div class="suggestion-row">' + suggestions.map(function (sample) {
          return '<button type="button" class="sample-chip" data-sample="' + esc(sample) + '">' + esc(sample) + "</button>";
        }).join("") + "</div>"
        : "") +
      "</div></div>";
  }

  function checklistBlock(answer) {
    var items = answer.checklist || [];
    if (!items.length) {
      return '<section class="block"><div class="block-head"><div class="block-title">' + icon("i-shield") +
        "Checklist</div><span class=\"block-note\">0 items</span></div><div class=\"block-body\"><p style=\"color:var(--muted);font-size:15.5px\">No requirement survived verification, so no checklist is shown. Refusing is the correct outcome.</p></div></section>";
    }
    var verified = items.filter(function (item) { return item.status === "VERIFIED"; }).length;
    var title = answer.mode === "baseline" ? "Baseline checklist, audited" : "Checklist";
    var note = plural(items.length, "item") + " · " + verified + " verified" + (answer.mode === "baseline" ? " · provenance lost" : "");
    return '<section class="block"><div class="block-head"><div class="block-title">' + icon("i-shield") +
      esc(title) + '</div><span class="block-note">' + esc(note) + '</span></div><div class="block-body">' +
      items.map(checkCard).join("") + "</div></section>";
  }

  function singleBody(run) {
    var answer = run.answer || {};
    var html = runHeader(run);
    if (answer.refused) {
      html += refusalHero(answer, run);
      html += policyCard(answer.policy);
      return html + traceCard(run);
    }
    html += statStrip(answer);
    html += outcomeBanner(answer);
    html += '<div class="answer-layout"><div class="answer-main">' + checklistBlock(answer) + "</div>" +
      '<div class="answer-side">' + refusedPanel(answer.refused_items) + provenanceFlowCard(answer) +
      confidenceCard(answer.confidence) +
      policyCard(answer.policy) + provenanceCard(answer) + "</div></div>";
    html += traceCard(run);
    return html;
  }

  function bigMetric(label, value, cls) {
    return '<div class="big-metric"><span>' + esc(label) + '</span><b class="' + (cls || "") + '">' + esc(value) + "</b></div>";
  }

  function compareStageTable(baseline, evidence, comparison) {
    var bPipe = (baseline.provenance || {}).pipeline || {};
    var ePipe = (evidence.provenance || {}).pipeline || {};
    var bRet = (baseline.provenance || {}).retrieval || {};
    var eRet = (evidence.provenance || {}).retrieval || {};
    var rows = [
      ["Retrieval", "successful · " + esc(bRet.section_count || 0) + " passages", "successful · " + esc(eRet.section_count || 0) + " passages"],
      ["Claim extraction", "successful · " + esc((bPipe.extraction || {}).claims || 0) + " claims", "successful · " + esc((ePipe.extraction || {}).claims || 0) + " claims"],
      ["Provenance handoff", "metadata lost · evidence hash dropped", "metadata preserved · receipts validated"],
      [
        "Verification",
        "incomplete receipt · " + esc(comparison.provenance_preserved_baseline || 0) + " kept",
        "complete receipt · " + esc(comparison.provenance_preserved_evidence || 0) + " kept"
      ],
      ["Finalization", "continued · unverifiable claims shown", "verified or blocked · withheld for review"],
      ["User result", "unauditable claim possible", "safe refusal / review"]
    ];
    return '<div class="bench-table-wrap stage-table"><div class="bench-table-head"><h3>Compare before and after</h3>' +
      '<span class="block-note">same corpus · same retrieval · same verifier</span></div>' +
      '<div class="table-scroll"><table><thead><tr><th>Stage</th><th>Before</th><th>After</th></tr></thead><tbody>' +
      rows.map(function (row) {
        return "<tr><td class=\"case-name\">" + esc(row[0]) + "</td><td>" + esc(row[1]) + "</td><td>" + esc(row[2]) + "</td></tr>";
      }).join("") +
      "</tbody></table></div></div>";
  }

  function compareBody(run) {
    var answer = run.answer || {};
    var baseline = answer.baseline || {};
    var evidence = answer.evidence_first || {};
    var comparison = answer.comparison || {};
    var bCounts = baseline.counts || {};
    var eCounts = evidence.counts || {};
    var bCov = baseline.coverage || {};
    var eCov = evidence.coverage || {};
    var traceLink = run.sentry_url
      ? '<a class="trace-link" href="' + esc(run.sentry_url) + '" target="_blank" rel="noreferrer">Open in Sentry</a>'
      : "<span>local mirror</span>";

    var baselineChecklist = (baseline.checklist || []).map(checkCard).join("");
    var evidenceChecklist = (evidence.checklist || []).map(checkCard).join("");
    if (!evidenceChecklist) {
      evidenceChecklist = '<p style="color:var(--muted);font-size:15px">No evidence-first checklist items survived verification.</p>';
    }

    return '<section class="compare-hero"><div class="compare-head"><div>' +
      modeBadge("compare", "side by side") +
      "<h2>" + esc(String(answer.headline || "Before vs after").replace("Baseline vs evidence-first", "Before vs after")) + "</h2>" +
      "<p>" + esc(answer.summary || "") + "</p></div>" +
      '<div class="run-side"><span class="mode-badge">' + esc(taskShort(answer.task_id || run.task_id)) + "</span>" +
      '<div class="run-meta-line"><span>' + esc(run.duration_ms || 0) + " ms</span><span class=\"meta-sep\">/</span>" + traceLink + "</div></div></div>" +
      '<div class="compare-grid">' +
      '<div class="compare-side baseline"><h3>' + icon("i-spark") + "Before · reproduce the silent bug</h3>" +
      '<div class="big-metrics">' + bigMetric("Claims", String(bCounts.total || 0), "") +
      bigMetric("Verified", String(bCounts.VERIFIED || 0), "bad") +
      bigMetric("Unsupported shown", String(bCounts.UNSUPPORTED || 0), "bad") + "</div>" +
      '<div class="compare-points"><span class="point-chip bad">' + esc(bCounts.STALE || 0) + " stale</span>" +
      '<span class="point-chip bad">' + esc(bCounts.NEEDS_REVIEW || 0) + " needs review</span>" +
      '<span class="point-chip">' + pct(bCov.rate) + " coverage</span>" +
      '<span class="point-chip bad">' + esc(comparison.provenance_preserved_baseline || 0) + " provenance kept</span></div></div>" +
      '<div class="compare-vs">VS</div>' +
      '<div class="compare-side evidence"><h3>' + icon("i-shield") + "After · enforce provenance</h3>" +
      '<div class="big-metrics">' + bigMetric("Verified", String(eCounts.VERIFIED || 0), "good") +
      bigMetric("Refused", String(comparison.refused_evidence || (evidence.refused_items || []).length), "good") +
      bigMetric("Coverage", pct(eCov.rate), "good") + "</div>" +
      '<div class="compare-points"><span class="point-chip good">' + esc((evidence.refused_items || []).length) + " withheld</span>" +
      '<span class="point-chip good">0 unsupported shown</span>' +
      '<span class="point-chip">' + esc(eCounts.STALE || 0) + " stale</span>" +
      '<span class="point-chip good">' + esc(comparison.provenance_preserved_evidence || 0) + " provenance kept</span></div></div></div>" +
      '<div class="delta-strip">' +
      '<span class="delta-chip">verified <b>' + esc(comparison.verified_delta >= 0 ? "+" : "") + esc(comparison.verified_delta || 0) + "</b></span>" +
      '<span class="delta-chip">unsupported shown <b>' + esc(comparison.unsupported_presented_baseline || 0) + " → " + esc(comparison.unsupported_presented_evidence || 0) + "</b></span>" +
      '<span class="delta-chip">coverage <b>' + esc(pct(comparison.coverage_baseline)) + " → " + esc(pct(comparison.coverage_evidence)) + "</b></span>" +
      '<span class="delta-chip">grounding <b>' + signedPct(comparison.grounding_delta) + "</b></span>" +
      '<span class="delta-chip">provenance preserved <b>' + esc(comparison.provenance_preserved_baseline || 0) + " → " + esc(comparison.provenance_preserved_evidence || 0) + "</b></span>" +
      "</div></section>" +
      '<div class="compare-panels">' +
      '<div class="compare-col"><div class="compare-col-head"><h3>Before checklist</h3>' + modeBadge("baseline", "as shown to the user") + "</div>" + baselineChecklist + "</div>" +
      '<div class="compare-col"><div class="compare-col-head"><h3>After checklist</h3>' + modeBadge("evidence_first", "verified only") + "</div>" +
      evidenceChecklist + refusedPanel(evidence.refused_items) + "</div></div>" +
      compareStageTable(baseline, evidence, comparison) +
      traceCard(run);
  }

  function renderRun(run) {
    if (!run) { return; }
    state.run = run;
    var results = $("#results");
    var body = $("#resultBody");
    if (!results || !body) { return; }
    results.hidden = false;
    if (run.mode === "compare" || (run.answer && run.answer.mode === "compare")) {
      body.innerHTML = compareBody(run);
    } else if (run.mode === "benchmark") {
      body.innerHTML = runHeader(run) + statStrip(run.answer || {}) + traceCard(run);
    } else {
      body.innerHTML = singleBody(run);
    }
    scrollTo(results);
  }

  /* -------------------------------------------------------------------- trace */

  function spanKind(span) {
    var op = span.op || "";
    if (op.indexOf("invoke_agent") !== -1) { return "agent"; }
    if (op.indexOf("chat") !== -1) { return "model"; }
    if (op.indexOf("benchmark.case") !== -1) { return "case"; }
    return "tool";
  }

  function spanSub(span) {
    var attrs = span.attributes || {};
    if (attrs["proofroute.claim.id"]) {
      return attrs["proofroute.claim.id"] + (attrs["proofroute.claim.status"] ? " · " + attrs["proofroute.claim.status"] : "");
    }
    if (attrs["proofroute.benchmark.case_id"]) {
      return String(attrs["proofroute.benchmark.case_id"]).replace(/^case-/, "");
    }
    if (attrs["gen_ai.request.model"]) { return attrs["gen_ai.request.model"]; }
    if (attrs["proofroute.task.id"]) { return attrs["proofroute.task.id"]; }
    return "";
  }

  function traceCard(run) {
    var spans = (run && run.spans) || [];
    if (!spans.length) {
      return '<section class="trace-card"><div class="trace-head"><div class="trace-head-left"><h3>' + icon("i-layers") +
        'Trace waterfall</h3><span class="trace-id">' + esc(run.trace_id || "no trace") + "</span></div></div>" +
        '<p class="trace-hint">No spans were recorded for this run.</p></section>';
    }
    var shown = spans.slice(0, 400);
    var min = Math.min.apply(null, shown.map(function (span) { return Number(span.start_ms) || 0; }));
    var max = Math.max.apply(null, shown.map(function (span) { return Number(span.end_ms) || 0; }));
    var total = Math.max(max - min, 0.001);
    var byId = {};
    shown.forEach(function (span) { byId[span.span_id] = span; });

    function depthOf(span) {
      var depth = 0;
      var current = span;
      var guard = 0;
      while (current && current.parent_span_id && byId[current.parent_span_id] && guard < 16) {
        depth += 1;
        current = byId[current.parent_span_id];
        guard += 1;
      }
      return depth;
    }

    var errorCount = 0;
    var rows = shown.map(function (span) {
      var kind = spanKind(span);
      var isError = span.status === "error";
      if (isError) { errorCount += 1; }
      var start = Number(span.start_ms) || 0;
      var end = Number(span.end_ms) || start;
      var left = Math.max(0, Math.min(100, ((start - min) / total) * 100));
      var width = Math.max(0.6, Math.min(100, ((end - start) / total) * 100));
      var sub = spanSub(span);
      var depth = depthOf(span);
      return '<div class="trace-row ' + (isError ? "is-error" : "") + '" data-span="' + esc(span.span_id) + '" role="button" tabindex="0" aria-label="Inspect span ' + esc(span.name) + '">' +
        '<span class="trace-label" style="padding-left:' + (depth * 11) + 'px">' +
        '<span class="span-icon ' + kind + '">' + icon(SPAN_ICONS[kind]) + "</span>" +
        '<span class="trace-name">' + esc(span.name) +
        (sub ? '<span class="trace-sub">' + esc(sub) + "</span>" : "") +
        (isError ? '<span class="trace-error-dot"></span>' : "") + "</span></span>" +
        '<span class="trace-lane"><span class="trace-bar ' + (kind === "agent" ? "" : kind) + " " + (isError ? "error" : "") +
        '" style="left:' + left.toFixed(2) + "%;width:" + width.toFixed(2) + '%"></span></span>' +
        '<span class="trace-ms">' + Math.round(Number(span.duration_ms) || 0) + " ms</span></div>";
    }).join("");

    var legend = [["agent", "--violet"], ["model", "--blue"], ["tool", "--teal"], ["case", "--amber"]].map(function (pair) {
      return '<span class="legend-dot"><i style="background:var(' + pair[1] + ')"></i>' + pair[0] + "</span>";
    }).join("");

    return '<section class="trace-card"><div class="trace-head"><div class="trace-head-left"><h3>' + icon("i-layers") +
      'Trace waterfall</h3><span class="trace-id">' + esc(run.trace_id || "") + "</span></div>" +
      '<div class="trace-tools"><div class="trace-legend">' + legend + "</div>" +
      (run.sentry_url ? '<a class="trace-link" href="' + esc(run.sentry_url) + '" target="_blank" rel="noreferrer">Sentry ↗</a>' : "<span>local mirror</span>") +
      "</div></div>" +
      '<div class="trace-scroll">' + rows + "</div>" +
      '<div class="trace-foot"><span>' + shown.length + " spans · " + errorCount + " span error(s) · local mirror of the Sentry trace</span>" +
      "<span>" + (spans.length > shown.length ? "Showing first " + shown.length + " of " + spans.length + " · " : "") + "Click a span for attributes</span></div></section>";
  }

  function openSpan(spanId) {
    var spans = (state.run && state.run.spans) || [];
    var span = spans.filter(function (item) { return item.span_id === spanId; })[0];
    if (!span) { return; }
    state.span = span;
    closeAll();
    $("#drawerKicker").textContent = span.op || "Span detail";
    $("#drawerTitle").textContent = span.name || "Span";
    var attrs = span.attributes || {};
    var timing = [
      ["op", span.op],
      ["span id", span.span_id],
      ["parent", span.parent_span_id || "—"],
      ["start", Math.round(Number(span.start_ms) || 0) + " ms"],
      ["duration", Math.round(Number(span.duration_ms) || 0) + " ms"],
      ["status", span.status || "ok"]
    ];
    var kvRows = timing.concat(Object.keys(attrs).map(function (key) { return [key, attrs[key]]; }));
    $("#drawerBody").innerHTML =
      '<div class="drawer-section"><h3>Timing</h3><div class="kv">' +
      timing.map(function (row) {
        return '<div class="kv-row"><span class="kv-key">' + esc(row[0]) + '</span><span class="kv-val">' + esc(row[1]) + "</span></div>";
      }).join("") + "</div></div>" +
      '<div class="drawer-section"><h3>Attributes</h3><div class="kv">' +
      Object.keys(attrs).map(function (key) {
        return '<div class="kv-row"><span class="kv-key">' + esc(key) + '</span><span class="kv-val">' + esc(attrs[key]) + "</span></div>";
      }).join("") + "</div></div>" +
      '<div class="drawer-section"><h3>Raw span JSON</h3><div class="json-block"><pre>' + esc(prettyJSON(span)) + "</pre></div></div>";
    $("#overlay").hidden = false;
    $("#drawer").classList.add("open");
    $("#drawer").setAttribute("aria-hidden", "false");
  }

  /* ---------------------------------------------------------------- benchmark */

  function metricRow(label, ratio, display) {
    var width = Math.max(0, Math.min(100, (Number(ratio) || 0) * 100));
    return '<div class="metric-row"><span class="metric-label">' + esc(label) + '</span>' +
      '<div class="metric-bar"><div class="metric-fill" style="width:' + width.toFixed(1) + '%"></div></div>' +
      '<span class="metric-value">' + esc(display) + "</span></div>";
  }

  function benchmarkModeCard(mode, metrics) {
    var cls = mode === "baseline" ? "baseline" : "evidence";
    var label = mode === "baseline" ? "Before · reproduce the silent bug" : "After · enforce provenance";
    var handoff = mode === "baseline" ? (metrics.provenance_lost || 0) + " lost" : (metrics.provenance_preserved || 0) + " kept";
    return '<article class="mode-card ' + cls + '"><div class="mode-card-head"><h3>' + label + '</h3>' +
      '<span class="score">' + esc(metrics.passed) + "/" + esc(metrics.cases) + " passed</span></div>" +
      '<div class="metric-rows">' +
      metricRow("Pass rate", metrics.pass_rate, pct(metrics.pass_rate)) +
      metricRow("Coverage", metrics.coverage_mean, pct(metrics.coverage_mean)) +
      metricRow("Grounding", metrics.grounding_rate, pct(metrics.grounding_rate)) +
      metricRow("Refusal accuracy", metrics.refusal_accuracy, pct(metrics.refusal_accuracy)) +
      metricRow("Unsupported shown", Math.min(1, (metrics.presented_unsupported || 0) / 30), String(metrics.presented_unsupported || 0)) +
      metricRow("Overconfidence gap", Math.min(1, metrics.overconfidence_gap || 0), (Number(metrics.overconfidence_gap) || 0).toFixed(2)) +
      "</div>" +
      '<div class="compare-points"><span class="point-chip">' + esc(metrics.claims_total) + " claims</span>" +
      '<span class="point-chip good">' + esc(metrics.verified_total) + " verified</span>" +
      '<span class="point-chip bad">' + esc(metrics.unsupported_total) + " unsupported</span>" +
      '<span class="point-chip">' + esc(metrics.stale_total) + " stale</span>" +
      '<span class="point-chip">' + esc(metrics.needs_review_total) + " review</span></div>" +
      '<div class="compare-points"><span class="point-chip">' + esc(metrics.retrieved_sections || 0) + " passages retrieved</span>" +
      '<span class="point-chip">' + esc(metrics.extracted_claims || 0) + " claims extracted</span>" +
      '<span class="point-chip ' + (mode === "baseline" ? "bad" : "good") + '">provenance ' + esc(handoff) + "</span></div>" +
      '<div class="compare-points"><span class="point-chip">median latency ' + esc(metrics.median_latency_ms || 0) + " ms</span>" +
      '<span class="point-chip">' + esc(metrics.total_tokens || 0) + " tokens</span>" +
      '<span class="point-chip">est. $' + esc(Number(metrics.estimated_cost_usd || 0).toFixed(6)) + "</span>" +
      '<span class="point-chip ' + (mode === "baseline" ? "bad" : "good") + '">completeness ' + pct(metrics.provenance_completeness) + "</span></div></article>";
  }

  function passBadge(passed) {
    return passed
      ? '<span class="pass">' + icon("i-check") + "pass</span>"
      : '<span class="fail">' + icon("i-x") + "fail</span>";
  }

  function adversarialTable(answer) {
    var cases = answer.adversarial_cases || [];
    if (!cases.length) { return ""; }
    var correct = cases.filter(function (c) { return c.passed_after; }).length;
    var rows = cases.map(function (c) {
      var before = c.before || {};
      var after = c.after || {};
      return '<tr><td class="case-name">' + esc(String(c.case_id || "").replace(/_/g, " ")) +
        "<small>" + esc(c.scenario || "") + "</small></td>" +
        '<td><span class="kind-pill">' + esc(c.expected_after_status || "") + "</span></td>" +
        "<td>" + esc(before.status || "") +
        (before.presented_unverifiable ? '<div class="notes-cell">presented unverifiable</div>' : "") + "</td>" +
        "<td>" + esc(after.status || "") +
        (after.blocked ? '<div class="notes-cell">blocked</div>' : "") + "</td></tr>";
    }).join("");
    return '<div class="bench-table-wrap"><div class="bench-table-head"><h3>Adversarial receipt cases</h3>' +
      '<span class="block-note">' + correct + "/" + cases.length +
      ' correct after · evaluator ignores model verdicts</span></div>' +
      '<div class="table-scroll"><table><thead><tr><th>Attack</th><th>Expected after</th><th>Before</th><th>After</th></tr></thead><tbody>' +
      rows + "</tbody></table></div></div>";
  }

  function benchmarkBody(run) {
    var answer = run.answer || {};
    var modes = answer.modes || {};
    var baseline = modes.baseline || {};
    var evidence = modes.evidence_first || {};
    var comparison = answer.comparison || {};
    var cases = answer.case_results || [];

    var rows = cases.map(function (row) {
      var b = (row.modes && row.modes.baseline) || {};
      var e = (row.modes && row.modes.evidence_first) || {};
      return "<tr><td class=\"case-name\">" + esc(String(row.case_id || "").replace(/^case-/, "").replace(/-/g, " ")) +
        "<small>" + esc(row.query) + "</small></td>" +
        '<td><span class="kind-pill ' + (row.kind === "refusal" ? "refusal" : "") + '">' + esc(String(row.kind || "").replace(/_/g, " ")) + "</span></td>" +
        "<td>" + passBadge(b.passed) + '<div class="notes-cell">' + (row.kind === "refusal" ? esc(b.refused || 0) + " refused" : pct(b.coverage_rate) + " coverage") +
        " · " + esc(b.claims || 0) + " claims</div></td>" +
        "<td>" + passBadge(e.passed) + '<div class="notes-cell">' + (row.kind === "refusal" ? esc(e.refused || 0) + " refused" : pct(e.coverage_rate) + " coverage") +
        " · " + esc(e.presented_unsupported || 0) + " unsupported shown</div></td>" +
        '<td class="notes-cell">' + esc(row.notes) + "</td></tr>";
    }).join("");

    return '<div class="bench-summary">' + icon("i-scale") + "<div><p>" + esc(answer.summary || "") + "</p>" +
      "<small>" + esc(run.spans ? run.spans.length : 0) + " spans in one trace · " + esc(run.duration_ms || 0) + " ms · trace " + esc(run.trace_id || "") + "</small></div></div>" +
      '<div class="mode-cards">' + benchmarkModeCard("baseline", baseline) + benchmarkModeCard("evidence_first", evidence) + "</div>" +
      '<div class="delta-strip bench">' +
      '<span class="delta-chip">pass rate <b>' + signedPct(comparison.pass_rate_delta) + "</b></span>" +
      '<span class="delta-chip">coverage <b>' + signedPct(comparison.coverage_delta) + "</b></span>" +
      '<span class="delta-chip">grounding <b>' + signedPct(comparison.grounding_delta) + "</b></span>" +
      '<span class="delta-chip">unsupported shown <b>−' + esc(comparison.presented_unsupported_reduction || 0) + "</b></span>" +
      '<span class="delta-chip">refusal accuracy <b>' + signedPct(comparison.refusal_accuracy_delta) + "</b></span>" +
      '<span class="delta-chip">overconfidence <b>−' + (Number(comparison.overconfidence_gap_delta) || 0).toFixed(2) + "</b></span>" +
      '<span class="delta-chip">provenance preserved <b>+' + esc(comparison.provenance_preserved_delta || 0) + "</b></span>" +
      '<span class="delta-chip">provenance losses <b>' + esc(comparison.provenance_losses_before || 0) + " → " + esc(comparison.provenance_losses_after || 0) + "</b></span>" +
      '<span class="delta-chip">incomplete accepted <b>' + esc(comparison.incomplete_receipts_accepted_before || 0) + " → " + esc(comparison.incomplete_receipts_accepted_after || 0) + "</b></span>" +
      '<span class="delta-chip">median latency <b>' + esc(comparison.median_latency_before_ms || 0) + " → " + esc(comparison.median_latency_after_ms || 0) + " ms</b></span>" +
      "</div>" +
      adversarialTable(answer) +
      '<div class="bench-table-wrap"><div class="bench-table-head"><h3>Case-by-case audit</h3>' +
      '<span class="block-note">' + esc(cases.length) + " cases · passes need 90% required coverage and no unsupported items</span></div>" +
      '<div class="table-scroll"><table><thead><tr><th>Case</th><th>Kind</th><th>Baseline</th><th>Evidence-first</th><th>Notes</th></tr></thead><tbody>' +
      rows + "</tbody></table></div></div>" +
      '<div class="bench-trace">' + traceCard(run) + "</div>";
  }

  function renderBenchmark(run) {
    if (!run || !run.answer) { return; }
    state.benchmark = run;
    state.run = run;
    var body = $("#benchmarkBody");
    if (body) { body.innerHTML = benchmarkBody(run); }
  }

  async function runBenchmark() {
    var button = $("#runBenchmark");
    setBusy(button, true, "Running 20 agent runs…");
    try {
      var run = await api("/api/benchmark", { method: "POST" });
      renderBenchmark(run);
      activateTab("benchmark");
      toast("Benchmark complete: " + run.answer.modes.evidence_first.passed + "/" + run.answer.modes.evidence_first.cases + " after cases passed.");
      refreshHistory();
      scrollTo($("#lab"));
    } catch (error) {
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  /* ------------------------------------------------------------------- corpus */

  function renderCorpus() {
    var holder = $("#corpusBody");
    if (!holder) { return; }
    if (!state.tasks.length) { holder.innerHTML = ""; return; }
    holder.innerHTML = state.tasks.map(function (task) {
      var docs = state.documents.filter(function (doc) { return doc.task_id === task.id; });
      var cards = docs.map(function (doc) {
        return '<button type="button" class="doc-card ' + (doc.lifecycle === "current" ? "" : "superseded") + '" data-doc="' + esc(doc.id) + '">' +
          '<span class="doc-top"><span class="doc-title">' + esc(doc.title) + "</span>" +
          '<span class="mini-badge ' + (doc.authority === "primary" ? "primary" : (doc.authority === "secondary" ? "secondary" : "unofficial")) + '">' + esc(doc.authority) + "</span></span>" +
          '<span class="doc-meta">' + esc(doc.agency) + " · " + esc(doc.revision) + "</span>" +
          '<span class="doc-badges">' + lifecycleBadge(doc.lifecycle) +
          '<span class="mini-badge">' + esc(doc.doc_type) + "</span>" +
          '<span class="mini-badge">synthetic</span></span>' +
          '<span class="doc-summary">' + esc(doc.summary) + "</span>" +
          '<span class="doc-foot"><span>effective ' + esc(fmtDate(doc.effective_date)) + "</span><span>" + esc(doc.section_count || 0) + " sections</span></span>" +
          "</button>";
      }).join("");
      return '<div class="corpus-group"><h3>' + esc(task.short) + " <span>" + docs.length + " documents</span></h3>" +
        '<div class="corpus-grid">' + cards + "</div></div>";
    }).join("");
  }

  function renderCases() {
    var holder = $("#casesBody");
    if (!holder) { return; }
    if (!state.cases.length) { holder.innerHTML = ""; return; }
    holder.innerHTML = '<h3 class="cases-title">Benchmark cases</h3><div class="case-list">' +
      state.cases.map(function (item) {
        return '<div class="case-item"><h4>' + esc(item.id.replace(/^case-/, "").replace(/-/g, " ")) + "</h4>" +
          "<p>" + esc(item.query) + "</p>" +
          '<div class="doc-badges"><span class="kind-pill ' + (item.kind === "refusal" ? "refusal" : "") + '">' + esc(item.kind.replace(/_/g, " ")) + "</span>" +
          '<span class="mini-badge">' + esc(taskShort(item.task_id)) + "</span></div></div>";
      }).join("") + "</div>";
  }

  async function openDocument(docId) {
    closeAll();
    $("#modalKicker").textContent = "Synthetic source";
    $("#modalTitle").textContent = docId;
    $("#modalBody").innerHTML = '<p style="color:var(--muted);font-size:15.5px">Loading document…</p>';
    $("#overlay").hidden = false;
    $("#modal").hidden = false;
    try {
      var data = await api("/api/documents/" + encodeURIComponent(docId));
      var doc = data.document || {};
      var sections = data.sections || [];
      $("#modalTitle").textContent = doc.title || docId;
      $("#modalBody").innerHTML =
        '<div class="doc-header-meta">' +
        '<span class="mini-badge primary">' + esc(doc.authority) + "</span>" +
        lifecycleBadge(doc.lifecycle) +
        '<span class="mini-badge">' + esc(doc.doc_type) + "</span>" +
        '<span class="mini-badge">' + esc(doc.jurisdiction) + "</span>" +
        '<span class="mini-badge">synthetic</span></div>' +
        '<p class="doc-summary-big">' + esc(doc.summary) + "</p>" +
        '<div class="kv" style="margin-bottom:12px">' +
        '<div class="kv-row"><span class="kv-key">doc id</span><span class="kv-val"><code>' + esc(doc.id) + "</code></span></div>" +
        '<div class="kv-row"><span class="kv-key">agency</span><span class="kv-val">' + esc(doc.agency) + "</span></div>" +
        '<div class="kv-row"><span class="kv-key">revision</span><span class="kv-val">' + esc(doc.revision) + "</span></div>" +
        '<div class="kv-row"><span class="kv-key">effective</span><span class="kv-val">' + esc(fmtDate(doc.effective_date)) + "</span></div>" +
        '<div class="kv-row"><span class="kv-key">source url</span><span class="kv-val">' + esc(doc.source_url) + "</span></div>" +
        (doc.superseded_by ? '<div class="kv-row"><span class="kv-key">superseded by</span><span class="kv-val">' + esc(doc.superseded_by) + "</span></div>" : "") +
        "</div>" +
        (sections.length
          ? '<div class="doc-section-list">' + sections.map(function (section) {
            return '<div class="doc-section-item"><h4>' + esc(section.heading) + "</h4>" +
              "<p>" + esc(section.text) + "</p>" +
              (section.requirement_key ? "<code>" + esc(section.requirement_key) + "</code>" : "") + "</div>";
          }).join("") + "</div>"
          : "") +
        '<p style="color:var(--faint);font-size:13px;margin-top:14px">' + esc(data.disclaimer || "Synthetic demonstration document. Not official advice.") + "</p>";
    } catch (error) {
      $("#modalBody").innerHTML = '<p style="color:var(--red);font-size:15.5px">' + esc(error.message) + "</p>";
    }
  }

  /* ------------------------------------------------------------------ history */

  function renderHistory(runs) {
    var holder = $("#historyList");
    if (!holder) { return; }
    if (!runs || !runs.length) {
      holder.innerHTML = '<div class="empty-line">No runs yet. Pick a task above.</div>';
      return;
    }
    holder.innerHTML = runs.map(function (run) {
      return '<button type="button" class="history-item" data-run="' + esc(run.id) + '">' +
        '<span class="history-top"><span class="mode-pill ' + esc(run.mode) + '">' + esc(modeLabel(run.mode)) + "</span>" +
        '<span style="margin-left:auto;color:var(--faint);font-size:11.5px;font-family:var(--mono)">' + esc(taskShort(run.task_id)) + "</span></span>" +
        '<span class="history-title">' + esc(run.summary || run.query || "Run") + "</span>" +
        '<span class="history-meta"><span>' + esc(relTime(run.created_at)) + "</span><span>" + esc(run.duration_ms || 0) + " ms</span></span></button>";
    }).join("");
  }

  async function refreshHistory() {
    try {
      var data = await api("/api/runs?limit=9");
      renderHistory(data.runs || []);
    } catch (error) {
      /* the history panel is secondary */
    }
  }

  async function openHistoryRun(runId) {
    try {
      var run = await api("/api/runs/" + encodeURIComponent(runId));
      if (run.mode === "benchmark") {
        renderBenchmark(run);
        activateTab("benchmark");
        scrollTo($("#lab"));
      } else {
        renderRun(run);
      }
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* --------------------------------------------------------------------- form */

  function currentMode() {
    return state.mode;
  }

  async function submitRun() {
    var query = $("#query");
    if (!query) { return; }
    var text = query.value.trim();
    if (!state.taskId) { setStatus("Choose a service first.", true); return; }
    if (text.length < 3) { setStatus("Enter a request with at least 3 characters.", true); query.focus(); return; }

    var mode = currentMode();
    var button = $("#runBtn");
    setBusy(button, true, mode === "compare" ? "Comparing both agents…" : "Running agent…");
    setStatus(mode === "compare" ? "Running before and after inside one trace…" : "Running " + modeLabel(mode) + " agent…");
    try {
      var run = mode === "compare"
        ? await api("/api/compare", { method: "POST", body: { query: text, task_id: state.taskId } })
        : await api("/api/runs", { method: "POST", body: { query: text, task_id: state.taskId, mode: mode } });
      setStatus("Completed in " + (run.duration_ms || 0) + " ms · " + ((run.spans || []).length) + " spans · trace " + String(run.trace_id || "").slice(0, 12) + "…");
      renderRun(run);
      refreshHistory();
    } catch (error) {
      setStatus(error.message, true);
      toast(error.message, true);
    } finally {
      setBusy(button, false);
    }
  }

  /* --------------------------------------------------------------------- tabs */

  function activateTab(name) {
    $$(".tabs [data-tab]").forEach(function (button) {
      button.setAttribute("aria-selected", button.dataset.tab === name ? "true" : "false");
    });
    ["benchmark", "corpus", "how"].forEach(function (tab) {
      var panel = $("#" + tab + "Panel");
      if (panel) { panel.hidden = tab !== name; }
    });
  }

  /* ------------------------------------------------------------------ overlays */

  function closeAll() {
    var drawer = $("#drawer");
    var modal = $("#modal");
    var overlay = $("#overlay");
    if (drawer) {
      drawer.classList.remove("open");
      drawer.setAttribute("aria-hidden", "true");
    }
    if (modal) { modal.hidden = true; }
    if (overlay) { overlay.hidden = true; }
  }

  /* ---------------------------------------------------------------- bootstrap */

  async function loadInitial() {
    bindEvents();

    var tasksResult = await Promise.allSettled([
      api("/api/config"),
      api("/api/tasks"),
      api("/api/documents"),
      api("/api/runs?limit=9"),
      api("/api/benchmark/cases")
    ]);

    if (tasksResult[0].status === "fulfilled") {
      applyConfig(tasksResult[0].value);
    } else {
      toast("Could not load configuration: " + tasksResult[0].reason.message, true);
    }

    if (tasksResult[1].status === "fulfilled") {
      state.tasks = tasksResult[1].value.tasks || [];
      renderTasks();
      if (state.tasks.length) { selectTask(state.tasks[0].id); }
    } else {
      $("#taskGrid").innerHTML = '<div class="empty-line">Could not load tasks. Is the server running and the corpus seeded?</div>';
      toast("Could not load tasks: " + tasksResult[1].reason.message, true);
    }

    state.documents = tasksResult[2].status === "fulfilled" ? (tasksResult[2].value.documents || []) : [];
    renderCorpus();

    if (tasksResult[3].status === "fulfilled") {
      renderHistory(tasksResult[3].value.runs || []);
    }

    state.cases = tasksResult[4].status === "fulfilled" ? (tasksResult[4].value.cases || []) : [];
    renderCases();

    try {
      var latest = await api("/api/benchmark/latest");
      renderBenchmark(latest);
    } catch (error) {
      /* no benchmark yet: leave the empty state */
    }

    updateCharCount();
    setStatus("Ready. The evidence-first agent refuses what it cannot verify.");
  }

  function bindEvents() {
    var form = $("#runForm");
    if (form) {
      form.addEventListener("submit", function (event) {
        event.preventDefault();
        submitRun();
      });
    }

    var query = $("#query");
    if (query) {
      query.addEventListener("input", updateCharCount);
      query.addEventListener("keydown", function (event) {
        if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
          event.preventDefault();
          submitRun();
        }
      });
    }

    var modeGroup = $("#modeGroup");
    if (modeGroup) {
      modeGroup.addEventListener("click", function (event) {
        var button = event.target.closest("button[data-mode]");
        if (!button) { return; }
        state.mode = button.dataset.mode;
        $$("button[data-mode]", modeGroup).forEach(function (item) {
          item.classList.toggle("active", item === button);
        });
      });
    }

    var taskGrid = $("#taskGrid");
    if (taskGrid) {
      taskGrid.addEventListener("click", function (event) {
        var card = event.target.closest("[data-task]");
        if (card) { selectTask(card.dataset.task); }
      });
    }

    document.addEventListener("click", function (event) {
      var sample = event.target.closest("[data-sample]");
      if (sample) {
        var target = $("#query");
        if (target) {
          target.value = sample.dataset.sample || "";
          updateCharCount();
          target.focus();
        }
        return;
      }
      var doc = event.target.closest("[data-doc]");
      if (doc) {
        openDocument(doc.dataset.doc);
        return;
      }
      var span = event.target.closest("[data-span]");
      if (span) {
        openSpan(span.dataset.span);
        return;
      }
      var history = event.target.closest("[data-run]");
      if (history) {
        openHistoryRun(history.dataset.run);
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") { closeAll(); }
      if ((event.key === "Enter" || event.key === " ") && document.activeElement && document.activeElement.matches(".trace-row[data-span]")) {
        event.preventDefault();
        openSpan(document.activeElement.dataset.span);
      }
    });

    var overlay = $("#overlay");
    if (overlay) { overlay.addEventListener("click", closeAll); }

    var drawerClose = $("#drawerClose");
    if (drawerClose) { drawerClose.addEventListener("click", closeAll); }

    var modalClose = $("#modalClose");
    if (modalClose) { modalClose.addEventListener("click", closeAll); }

    var copyTrace = $("#copyTrace");
    if (copyTrace) {
      copyTrace.addEventListener("click", function () {
        if (!state.run || !state.run.trace_id) {
          toast("Run the agent first so there is a trace to copy.", true);
          return;
        }
        copyText(state.run.trace_id, "Trace ID copied.");
      });
    }

    var copySpan = $("#copySpan");
    if (copySpan) {
      copySpan.addEventListener("click", function () {
        if (!state.span) { return; }
        copyText(prettyJSON(state.span), "Span JSON copied.");
      });
    }

    var newRun = $("#newRun");
    if (newRun) {
      newRun.addEventListener("click", function () {
        $("#results").hidden = true;
        state.run = null;
        var target = $("#query");
        if (target) { target.focus(); }
        scrollTo($("#workspace"));
      });
    }

    var benchmark = $("#runBenchmark");
    if (benchmark) { benchmark.addEventListener("click", runBenchmark); }

    var tabs = $(".tabs");
    if (tabs) {
      tabs.addEventListener("click", function (event) {
        var button = event.target.closest("[data-tab]");
        if (button) { activateTab(button.dataset.tab); }
      });
    }

    var corpusJump = $("#corpusJump");
    if (corpusJump) {
      corpusJump.addEventListener("click", function () {
        activateTab("corpus");
        scrollTo($("#lab"));
      });
    }

    var providerPill = $("#providerPill");
    if (providerPill) {
      providerPill.addEventListener("click", function () {
        var provider = (state.config && state.config.provider) || {};
        toast("Provider: " + (provider.effective || "unknown") + " · " + (provider.reason || "no reason reported"));
      });
    }

    var sentryPill = $("#sentryPill");
    if (sentryPill) {
      sentryPill.addEventListener("click", function () {
        var sentry = (state.config && state.config.sentry) || {};
        toast("Sentry: " + (sentry.reason || "status unknown"));
      });
    }

    var runtime = $("#runtimeLink");
    if (runtime) {
      runtime.addEventListener("click", async function () {
        try {
          var data = await api("/api/diagnostics");
          toast(data.provider + " · " + data.model + " · Sentry " + (data.sentry && data.sentry.enabled ? "on" : "local mirror") +
            " · " + data.runs + " runs / " + data.spans + " spans");
        } catch (error) {
          toast(error.message, true);
        }
      });
    }
  }

  loadInitial();
})();
