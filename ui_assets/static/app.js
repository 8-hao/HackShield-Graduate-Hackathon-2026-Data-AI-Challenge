/* VeriClaim — Single-Viewport 5-Step Demo Client (Vanilla JS, Zero innerHTML) */
(function () {
  "use strict";

  const TOTAL_STEPS = 5;
  const STEP_NAMES = {
    1: "Incoming Claim",
    2: "Specialists",
    3: "EvidenceStore",
    4: "Decision",
    5: "Fraud and Consistency",
  };

  const SPECIALIST_CATALOG = [
    {
      agent_name: "form_agent",
      stage: "specialist:form_agent",
      source_type: "form",
      title: "Form Specialist",
      role: "Reads structured claim JSON and policy data to emit typed form cards and the declared attachment inventory.",
    },
    {
      agent_name: "document_agent",
      stage: "specialist:document_agent",
      source_type: "pdf",
      title: "Document Specialist",
      role: "Parses repair estimate documents for labeled TTC totals, estimate dates, reference IDs, vendors, and line items.",
    },
    {
      agent_name: "image_agent",
      stage: "specialist:image_agent",
      source_type: "image",
      title: "Image Specialist",
      role: "Inspects synthetic SVG damage illustrations for labeled zones and damage-state markers (intact vs. damage detected).",
    },
  ];

  const CONFIDENCE_NOTE = "minimum confidence of the cited evidence, not a probability of being correct";
  const FRAUD_NOTE = "a review signal, not proof of fraud";
  const EV_TOKEN_RE = /(ev-[a-z0-9-]+)/g;

  const state = {
    activeView: "workflow",
    activeStep: 1,
    activeEvalDoc: "summary",
    evidenceFilter: "all",
    cases: [],
    currentPayload: null,
    evaluationData: null,
    isLoadingCase: false,
    highlightTimer: null,
  };

  /* -------------------- Safe DOM Helpers (No innerHTML) -------------------- */

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function makeSvgIcon(type) {
    const key = type === "image" ? "icon-tpl-image" : type === "pdf" ? "icon-tpl-pdf" : "icon-tpl-form";
    const tpl = document.getElementById(key);
    if (tpl && tpl.content) {
      return tpl.content.cloneNode(true);
    }
    return el("span", "", type || "file");
  }

  function formatStatusPillClass(status) {
    const s = String(status || "").toLowerCase();
    if (s === "decided" || s === "covered" || s === "automatic" || s === "consistent" || s === "ok" || s === "successful" || s === "accepted") {
      return "status-pill status-success";
    }
    if (s === "human_review" || s === "ambiguous" || s === "warning" || s === "watch" || s === "undetermined") {
      return "status-pill status-warning";
    }
    if (s === "fraud_review" || s === "rejected" || s === "failed_safe" || s === "failed" || s === "inconsistent" || s === "not_covered" || s === "error") {
      return "status-pill status-danger";
    }
    return "status-pill status-neutral";
  }

  function formatValue(val) {
    if (val === null || val === undefined || val === "") return "—";
    if (Array.isArray(val)) return val.length ? val.join(", ") : "none";
    if (typeof val === "object") return JSON.stringify(val);
    return String(val);
  }

  function formatCurrency(val) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    return Number(val).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " EUR";
  }

  function getEvidenceIndex(pr) {
    const map = {};
    const evs = pr && pr.evidence_store && Array.isArray(pr.evidence_store.evidences)
      ? pr.evidence_store.evidences
      : [];
    for (const ev of evs) {
      map[ev.evidence_id] = ev;
    }
    return map;
  }

  function makeEvidenceChip(evId, inlineMode) {
    const btn = el("button", inlineMode ? "inline-ev-btn" : "cite-chip cite-chip-ev", evId);
    btn.type = "button";
    btn.title = "Jump to " + evId + " in Step 3 — EvidenceStore";
    btn.addEventListener("click", function () {
      navigateToEvidenceCard(evId);
    });
    return btn;
  }

  function makeClauseChip(clauseId) {
    const btn = el("button", "cite-chip cite-chip-clause", clauseId);
    btn.type = "button";
    btn.title = "View contract clause " + clauseId;
    btn.addEventListener("click", function () {
      showClauseModal(clauseId);
    });
    return btn;
  }

  function appendTextWithEvidenceChips(container, text) {
    const str = String(text || "");
    const parts = str.split(EV_TOKEN_RE);
    for (let i = 0; i < parts.length; i += 1) {
      const part = parts[i];
      if (!part) continue;
      if (/^ev-[a-z0-9-]+$/.test(part)) {
        container.appendChild(makeEvidenceChip(part, true));
      } else {
        container.appendChild(document.createTextNode(part));
      }
    }
  }

  /* -------------------- Navigation & Cross-Step Jump -------------------- */

  function setActiveView(viewName) {
    state.activeView = viewName;
    const wfView = document.getElementById("view-workflow");
    const evalView = document.getElementById("view-evaluation");
    const wfTab = document.getElementById("tab-workflow");
    const evalTab = document.getElementById("tab-evaluation");

    if (viewName === "evaluation") {
      wfView.classList.add("is-hidden");
      evalView.classList.remove("is-hidden");
      wfTab.classList.remove("is-active");
      evalTab.classList.add("is-active");
      loadEvaluationIfNeeded();
    } else {
      evalView.classList.add("is-hidden");
      wfView.classList.remove("is-hidden");
      evalTab.classList.remove("is-active");
      wfTab.classList.add("is-active");
    }
  }

  function setActiveStep(stepNumber) {
    const bounded = Math.max(1, Math.min(TOTAL_STEPS, Number(stepNumber) || 1));
    state.activeStep = bounded;

    for (let s = 1; s <= TOTAL_STEPS; s += 1) {
      const pane = document.getElementById("step-panel-" + s);
      if (pane) {
        if (s === bounded) {
          pane.classList.add("is-active");
          pane.hidden = false;
        } else {
          pane.classList.remove("is-active");
          pane.hidden = true;
        }
      }
    }

    const segs = document.querySelectorAll(".progress-seg");
    segs.forEach(function (seg) {
      const segStep = Number(seg.getAttribute("data-step"));
      seg.classList.toggle("is-active", segStep === bounded);
      seg.classList.toggle("is-complete", segStep < bounded);
      seg.setAttribute("aria-selected", segStep === bounded ? "true" : "false");
    });

    const counter = document.getElementById("step-counter");
    const shortName = document.getElementById("step-short-name");
    counter.textContent = "STEP 0" + bounded + " / 0" + TOTAL_STEPS;
    shortName.textContent = STEP_NAMES[bounded] || "";

    document.getElementById("btn-prev").disabled = bounded <= 1;
    document.getElementById("btn-next").disabled = bounded >= TOTAL_STEPS;
  }

  function navigateToEvidenceCard(evidenceId) {
    setActiveView("workflow");
    if (state.evidenceFilter !== "all") {
      state.evidenceFilter = "all";
      updateEvidenceFilterButtons();
      if (state.currentPayload) {
        renderStep3(state.currentPayload);
      }
    }
    setActiveStep(3);

    window.requestAnimationFrame(function () {
      const target = document.getElementById("card-" + evidenceId);
      if (!target) return;
      target.scrollIntoView({ behavior: "smooth", block: "center" });

      document.querySelectorAll(".evidence-row.is-highlighted").forEach(function (row) {
        row.classList.remove("is-highlighted");
      });
      target.classList.add("is-highlighted");

      if (state.highlightTimer) {
        window.clearTimeout(state.highlightTimer);
      }
      state.highlightTimer = window.setTimeout(function () {
        target.classList.remove("is-highlighted");
      }, 2600);
    });
  }

  /* -------------------- Modal & Drawer Controls -------------------- */

  function showClauseModal(clauseId) {
    const clauses = (state.currentPayload && state.currentPayload.clauses) || {};
    const clause = clauses[clauseId];
    document.getElementById("clause-modal-id").textContent = clauseId;
    document.getElementById("clause-modal-title").textContent = clause ? clause.title : "Clause not found";
    document.getElementById("clause-modal-text").textContent = clause
      ? clause.text
      : "No clause text was returned for " + clauseId + ".";
    document.getElementById("clause-modal-source").textContent = clause && clause.source_ref
      ? "Source: " + clause.source_ref
      : "";

    const backdrop = document.getElementById("clause-backdrop");
    backdrop.classList.remove("is-hidden");
    backdrop.setAttribute("aria-hidden", "false");
    document.getElementById("clause-close-btn").focus();
  }

  function hideClauseModal() {
    const backdrop = document.getElementById("clause-backdrop");
    backdrop.classList.add("is-hidden");
    backdrop.setAttribute("aria-hidden", "true");
  }

  function showTraceDrawer() {
    const backdrop = document.getElementById("trace-backdrop");
    backdrop.classList.remove("is-hidden");
    backdrop.setAttribute("aria-hidden", "false");
    document.getElementById("trace-close-btn").focus();
  }

  function hideTraceDrawer() {
    const backdrop = document.getElementById("trace-backdrop");
    backdrop.classList.add("is-hidden");
    backdrop.setAttribute("aria-hidden", "true");
  }

  /* -------------------- Header & Banners -------------------- */

  function renderHeaderAndBanners(payload) {
    const pr = payload.pipeline_result;
    const claimId = pr.claim_id || payload.case_id;
    document.getElementById("header-claim-id").textContent = claimId;

    const statusPill = document.getElementById("header-status-pill");
    statusPill.textContent = pr.status || "unknown";
    statusPill.className = formatStatusPillClass(pr.status);

    const route = pr.decision ? pr.decision.route : null;
    const isQueue = route === "human_review" || route === "fraud_review";
    document.getElementById("header-queue-badge").classList.toggle("is-hidden", !isQueue);

    const manualBanner = document.getElementById("manual-banner");
    const showManual = pr.status === "rejected" || pr.status === "failed_safe";
    manualBanner.classList.toggle("is-hidden", !showManual);
    if (showManual) {
      const detail = Array.isArray(pr.messages) && pr.messages.length
        ? pr.messages.join(" | ")
        : "No automated decision was released.";
      document.getElementById("manual-banner-detail").textContent = detail;
    }

    const trace = Array.isArray(pr.trace) ? pr.trace : [];
    document.getElementById("trace-count-badge").textContent = String(trace.length);
    const totalMs = trace.reduce(function (acc, item) {
      return acc + (Number(item.duration_ms) || 0);
    }, 0);
    document.getElementById("footer-case-summary").textContent =
      payload.case_id + " · " + trace.length + " stages · " + totalMs.toFixed(2) + " ms";
  }

  /* -------------------- STEP 1: Incoming Claim -------------------- */

  function renderStep1(payload) {
    const container = document.getElementById("step1-body");
    clearNode(container);
    document.getElementById("step1-case-desc").textContent = payload.description || payload.label || "";

    const pr = payload.pipeline_result;
    const evMap = getEvidenceIndex(pr);
    const allEvs = (pr.evidence_store && pr.evidence_store.evidences) || [];
    const formEvs = allEvs.filter(function (ev) {
      return ev.source_type === "form";
    });

    if (!pr.evidence_store || formEvs.length === 0) {
      const box = el("div", "empty-state");
      box.appendChild(el("strong", "", "No EvidenceStore was created for this case."));
      const msgList = el("ul", "msg-list");
      const msgs = Array.isArray(pr.messages) && pr.messages.length
        ? pr.messages
        : ["Validation stopped before specialist extraction."];
      for (const m of msgs) {
        msgList.appendChild(el("li", "", m));
      }
      box.appendChild(msgList);
      container.appendChild(box);
      return;
    }

    const root = el("div", "stack-md");

    // Compact Claim Overview from ev-form-* attributes
    const overviewCard = el("div", "subcard");
    overviewCard.appendChild(el("h3", "subcard-title", "Claim & Policy Overview"));
    const kv = el("div", "kv-grid");

    const policyAttrs = (evMap["ev-form-policy-id"] && evMap["ev-form-policy-id"].attributes) || {};
    const periodStr = policyAttrs.effective_from || policyAttrs.effective_to
      ? (policyAttrs.effective_from || "?") + " -> " + (policyAttrs.effective_to || "?")
      : "Not specified";

    const fields = [
      ["Claim ID", pr.claim_id || payload.case_id, true],
      ["Policy ID", policyAttrs.policy_id, true],
      ["Policy Period", periodStr, true],
      ["Incident Date", evMap["ev-form-incident-date"] && evMap["ev-form-incident-date"].attributes.date, true],
      ["Incident Type", evMap["ev-form-incident-type"] && evMap["ev-form-incident-type"].attributes.incident_type, false],
      [
        "Declared Amount",
        evMap["ev-form-declared-amount"]
          ? formatCurrency(evMap["ev-form-declared-amount"].attributes.amount)
          : "—",
        true,
      ],
      [
        "Coverage",
        evMap["ev-form-policy-coverage"] && formatValue(evMap["ev-form-policy-coverage"].attributes.coverage),
        false,
      ],
      [
        "Deductible",
        evMap["ev-form-policy-deductible"]
          ? formatCurrency(evMap["ev-form-policy-deductible"].attributes.amount)
          : "—",
        true,
      ],
      ["Location", evMap["ev-form-incident-location"] && evMap["ev-form-incident-location"].attributes.location, false],
      ["Declared At", evMap["ev-form-declared-at"] && evMap["ev-form-declared-at"].attributes.declared_at, true],
    ];

    for (const entry of fields) {
      if (entry[1] === undefined || entry[1] === null || entry[1] === "") continue;
      const cell = el("div", "kv-item");
      cell.appendChild(el("span", "kv-label", entry[0]));
      cell.appendChild(el("span", entry[2] ? "kv-value kv-value-mono" : "kv-value", String(entry[1])));
      kv.appendChild(cell);
    }
    overviewCard.appendChild(kv);

    if (evMap["ev-form-incident-description"]) {
      const descWrap = el("div", "stack-sm");
      descWrap.style.marginTop = "12px";
      descWrap.appendChild(el("span", "kv-label", "Declared Incident Description"));
      descWrap.appendChild(el("div", "scroll-box", evMap["ev-form-incident-description"].claim));
      overviewCard.appendChild(descWrap);
    }
    root.appendChild(overviewCard);

    // Attachments Declared & Missing
    const attachCard = el("div", "subcard");
    const attEv = evMap["ev-form-attachments-declared"];
    const attAttrs = (attEv && attEv.attributes) || {};
    const paths = Array.isArray(attAttrs.declared_paths) ? attAttrs.declared_paths : [];
    const types = Array.isArray(attAttrs.declared_types) ? attAttrs.declared_types : [];
    const missingSet = new Set(Array.isArray(attAttrs.missing_files) ? attAttrs.missing_files : []);

    const titleRow = el("h3", "subcard-title");
    titleRow.appendChild(el("span", "", "Declared Attachments (" + paths.length + ")"));
    if (missingSet.size > 0) {
      titleRow.appendChild(el("span", "status-pill status-warning", missingSet.size + " missing on disk"));
    } else {
      titleRow.appendChild(el("span", "status-pill status-success", "All declared files present"));
    }
    attachCard.appendChild(titleRow);

    if (paths.length === 0) {
      attachCard.appendChild(el("div", "empty-state", "No attachments declared in this claim."));
    } else {
      const attGrid = el("div", "attachment-grid");
      for (let i = 0; i < paths.length; i += 1) {
        const p = paths[i];
        const t = types[i] || "file";
        const isMissing = missingSet.has(p);

        const card = el("div", isMissing ? "attachment-card is-missing" : "attachment-card");
        const iconBox = el("div", "attachment-icon");
        iconBox.appendChild(makeSvgIcon(t));
        card.appendChild(iconBox);

        const info = el("div", "attachment-info");
        info.appendChild(el("div", "attachment-path", p));
        const row = el("div", "attachment-meta-row");
        row.appendChild(el("span", "type-tag type-tag-" + t, t));
        row.appendChild(
          el("span", isMissing ? "status-pill status-warning" : "status-pill status-success", isMissing ? "Missing on disk" : "Available")
        );
        info.appendChild(row);
        card.appendChild(info);
        attGrid.appendChild(card);
      }
      attachCard.appendChild(attGrid);
    }

    if (attEv && attEv.claim) {
      const note = el("p", "kpi-note", attEv.claim);
      note.style.marginTop = "8px";
      attachCard.appendChild(note);
    }
    root.appendChild(attachCard);

    // Compact Form Evidence Cards Summary
    const summaryCard = el("div", "subcard");
    summaryCard.appendChild(el("h3", "subcard-title", "Declared Fact Cards (" + formEvs.length + ")"));
    const factList = el("div", "fact-list");
    for (const ev of formEvs) {
      const row = el("div", "fact-row");
      const top = el("div", "signal-top");
      top.appendChild(makeEvidenceChip(ev.evidence_id, false));
      top.appendChild(el("span", "conf-score", "score " + Number(ev.confidence).toFixed(2)));
      row.appendChild(top);
      row.appendChild(el("div", "fact-claim", ev.claim));
      factList.appendChild(row);
    }
    summaryCard.appendChild(factList);
    root.appendChild(summaryCard);

    container.appendChild(root);
  }

  /* -------------------- STEP 2: Specialists -------------------- */

  function extractSpecialistErrorState(traceRow) {
    if (!traceRow || traceRow.status === "skipped") return "skipped";
    const msgs = Array.isArray(traceRow.messages) ? traceRow.messages : [];
    for (const m of msgs) {
      const match = String(m).match(/^(invalid_input|low_quality|extraction_failed|citation_invalid|needs_human_review)\b/);
      if (match) return match[1];
    }
    if (traceRow.status === "failed" || traceRow.status === "degraded") {
      return traceRow.status;
    }
    return "none";
  }

  function renderStep2(payload) {
    const container = document.getElementById("step2-body");
    clearNode(container);

    const pr = payload.pipeline_result;
    const traceRows = Array.isArray(pr.trace) ? pr.trace : [];
    const traceByStage = {};
    for (const row of traceRows) {
      traceByStage[row.stage] = row;
    }

    const allEvs = (pr.evidence_store && Array.isArray(pr.evidence_store.evidences))
      ? pr.evidence_store.evidences
      : [];

    const grid = el("div", "section-grid-3");

    for (const spec of SPECIALIST_CATALOG) {
      const tr = traceByStage[spec.stage];
      const st = tr ? String(tr.status || "").toLowerCase() : "skipped";
      const errState = extractSpecialistErrorState(tr);
      const msgs = tr && Array.isArray(tr.messages) ? tr.messages : [];

      let stateClass = "state-skip";
      let statusLabel = "Skipped";
      let pillClass = "status-pill status-neutral";

      if (st === "ok") {
        if (msgs.length > 0 && Number(tr.items_produced || 0) === 0) {
          stateClass = "state-warn";
          statusLabel = "Warning";
          pillClass = "status-pill status-warning";
        } else {
          stateClass = "state-ok";
          statusLabel = "Successful";
          pillClass = "status-pill status-success";
        }
      } else if (st === "degraded") {
        stateClass = "state-warn";
        statusLabel = "Warning";
        pillClass = "status-pill status-warning";
      } else if (st === "failed") {
        stateClass = "state-fail";
        statusLabel = "Failed";
        pillClass = "status-pill status-danger";
      }

      const card = el("article", "specialist-card " + stateClass);
      const top = el("div", "specialist-top");
      const titleWrap = el("div", "specialist-title-wrap");
      const titleCol = el("div");
      titleCol.appendChild(el("h3", "specialist-name", spec.title));
      titleCol.appendChild(el("div", "specialist-agent-id", spec.agent_name));
      titleWrap.appendChild(titleCol);
      top.appendChild(titleWrap);
      top.appendChild(el("span", pillClass, statusLabel));
      card.appendChild(top);

      card.appendChild(el("p", "specialist-role", spec.role));

      const metrics = el("div", "specialist-metrics");
      const m1 = el("div", "mini-stat");
      m1.appendChild(el("div", "mini-stat-label", "Error State"));
      m1.appendChild(el("div", "mini-stat-val", errState));
      metrics.appendChild(m1);

      const m2 = el("div", "mini-stat");
      m2.appendChild(el("div", "mini-stat-label", "Cards Emitted"));
      m2.appendChild(el("div", "mini-stat-val", tr ? String(tr.items_produced || 0) : "0"));
      metrics.appendChild(m2);
      card.appendChild(metrics);

      const filesSet = new Set();
      for (const ev of allEvs) {
        if (ev.source_type === spec.source_type && ev.source_ref) {
          filesSet.add(ev.source_ref);
        }
      }
      const srcFiles = Array.from(filesSet);

      const filesWrap = el("div", "stack-sm");
      filesWrap.appendChild(el("span", "kv-label", "Source References"));
      const fileList = el("div", "source-files-list");
      if (srcFiles.length === 0) {
        fileList.appendChild(el("span", "kpi-note", st === "skipped" ? "Specialist did not run" : "No evidence cards emitted"));
      } else {
        for (const sf of srcFiles) {
          fileList.appendChild(el("span", "file-chip", sf));
        }
      }
      filesWrap.appendChild(fileList);
      card.appendChild(filesWrap);

      const msgWrap = el("div", "stack-sm");
      msgWrap.appendChild(el("span", "kv-label", "Messages"));
      if (msgs.length === 0) {
        msgWrap.appendChild(
          el(
            "span",
            "kpi-note",
            st === "skipped"
              ? "Skipped because input validation rejected the claim."
              : "Completed in " + Number((tr && tr.duration_ms) || 0).toFixed(2) + " ms with no warnings."
          )
        );
      } else {
        const ul = el("ul", "msg-list");
        for (const m of msgs) {
          ul.appendChild(el("li", "", m));
        }
        msgWrap.appendChild(ul);
      }
      card.appendChild(msgWrap);

      grid.appendChild(card);
    }

    container.appendChild(grid);
  }

  /* -------------------- STEP 3: EvidenceStore -------------------- */

  function updateEvidenceFilterButtons() {
    document.querySelectorAll("#evidence-filters .filter-pill").forEach(function (btn) {
      const src = btn.getAttribute("data-source");
      btn.classList.toggle("is-active", src === state.evidenceFilter);
    });
  }

  function renderStep3(payload) {
    const container = document.getElementById("step3-body");
    clearNode(container);

    const pr = payload.pipeline_result;
    const evs = pr.evidence_store && Array.isArray(pr.evidence_store.evidences)
      ? pr.evidence_store.evidences
      : [];

    if (evs.length === 0) {
      container.appendChild(el("div", "empty-state", "No EvidenceStore cards exist for this case."));
      return;
    }

    const filtered = state.evidenceFilter === "all"
      ? evs
      : evs.filter(function (ev) {
          return ev.source_type === state.evidenceFilter;
        });

    if (filtered.length === 0) {
      container.appendChild(el("div", "empty-state", "No evidence cards match the selected source filter."));
      return;
    }

    const table = el("table", "evidence-table");
    const thead = el("thead");
    const htr = el("tr");
    for (const col of ["Evidence ID", "Source", "Extracted Fact (Claim)", "Confidence", "Key Values"]) {
      htr.appendChild(el("th", "", col));
    }
    thead.appendChild(htr);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const ev of filtered) {
      const tr = el("tr", "evidence-row");
      tr.id = "card-" + ev.evidence_id;

      const tdId = el("td");
      tdId.appendChild(el("span", "ev-id-code", ev.evidence_id));
      if (ev.source_ref) {
        tdId.appendChild(el("span", "ev-source-ref", ev.source_ref));
      }
      tr.appendChild(tdId);

      const tdSrc = el("td");
      tdSrc.appendChild(el("span", "type-tag type-tag-" + ev.source_type, ev.source_type));
      tr.appendChild(tdSrc);

      tr.appendChild(el("td", "", ev.claim));

      const tdConf = el("td");
      tdConf.appendChild(el("span", "conf-score", Number(ev.confidence).toFixed(2)));
      tdConf.appendChild(el("span", "conf-sub", "score"));
      tr.appendChild(tdConf);

      const tdAttrs = el("td");
      const attrWrap = el("div", "attr-list");
      const attrs = ev.attributes || {};
      const keys = Object.keys(attrs);
      if (keys.length === 0) {
        attrWrap.appendChild(el("span", "kpi-note", "—"));
      } else {
        for (const k of keys) {
          attrWrap.appendChild(el("span", "attr-pill", k + ": " + formatValue(attrs[k])));
        }
      }
      tdAttrs.appendChild(attrWrap);
      tr.appendChild(tdAttrs);

      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    container.appendChild(table);
  }

  /* -------------------- STEP 4: Decision -------------------- */

  function renderStep4(payload) {
    const container = document.getElementById("step4-body");
    clearNode(container);

    const pr = payload.pipeline_result;
    const dec = pr.decision;
    const root = el("div", "stack-md");

    if (!dec) {
      const box = el("div", "empty-state");
      box.appendChild(el("strong", "", "No automated decision was released (status: " + pr.status + ")."));
      if (Array.isArray(pr.messages) && pr.messages.length) {
        const ul = el("ul", "msg-list");
        for (const m of pr.messages) ul.appendChild(el("li", "", m));
        box.appendChild(ul);
      }
      root.appendChild(box);
      container.appendChild(root);
      return;
    }

    // KPI Row
    const kpiRow = el("div", "decision-kpi-row");

    const kDec = el("div", "kpi-box");
    kDec.appendChild(el("div", "kpi-label", "Decision"));
    const decBadgeWrap = el("div", "kpi-value");
    decBadgeWrap.appendChild(el("span", formatStatusPillClass(dec.decision), dec.decision));
    kDec.appendChild(decBadgeWrap);
    kpiRow.appendChild(kDec);

    const kRoute = el("div", "kpi-box");
    kRoute.appendChild(el("div", "kpi-label", "Route"));
    const routeWrap = el("div", "kpi-value");
    routeWrap.appendChild(el("span", formatStatusPillClass(dec.route), dec.route));
    kRoute.appendChild(routeWrap);
    kpiRow.appendChild(kRoute);

    const kRule = el("div", "kpi-box");
    kRule.appendChild(el("div", "kpi-label", "Fired Rule"));
    kRule.appendChild(el("div", "kpi-value kv-value-mono", pr.fired_rule || "—"));
    kpiRow.appendChild(kRule);

    const kAmt = el("div", "kpi-box");
    kAmt.appendChild(el("div", "kpi-label", "Eligible Amount"));
    kAmt.appendChild(
      el("div", "kpi-value kv-value-mono", dec.eligible_amount_eur !== null && dec.eligible_amount_eur !== undefined ? formatCurrency(dec.eligible_amount_eur) : "—")
    );
    kpiRow.appendChild(kAmt);

    const kConf = el("div", "kpi-box");
    kConf.appendChild(el("div", "kpi-label", "Confidence"));
    kConf.appendChild(el("div", "kpi-value kv-value-mono", Number(dec.confidence).toFixed(2)));
    kConf.appendChild(el("div", "kpi-note", CONFIDENCE_NOTE));
    kpiRow.appendChild(kConf);

    root.appendChild(kpiRow);

    // 2-Column Details: Explanation + Citations | Citation Gate + Rejected Draft
    const grid = el("div", "section-grid-2");

    // Left: Explanation & Citations
    const leftCol = el("div", "stack-md");

    const expCard = el("div", "subcard");
    expCard.appendChild(el("h3", "subcard-title", "Arbiter Explanation"));
    expCard.appendChild(el("div", "scroll-box", dec.explanation || "No explanation recorded."));
    leftCol.appendChild(expCard);

    const citeCard = el("div", "subcard");
    const citations = Array.isArray(dec.citations) ? dec.citations : [];
    citeCard.appendChild(el("h3", "subcard-title", "Verified Citations (" + citations.length + ")"));
    if (citations.length === 0) {
      citeCard.appendChild(el("div", "kpi-note", "No citations recorded."));
    } else {
      const chipList = el("div", "chip-list");
      for (const cid of citations) {
        if (/^C-[0-9]{2}$/.test(cid)) {
          chipList.appendChild(makeClauseChip(cid));
        } else if (/^ev-[a-z0-9-]+$/.test(cid)) {
          chipList.appendChild(makeEvidenceChip(cid, false));
        } else {
          chipList.appendChild(el("span", "file-chip", cid));
        }
      }
      citeCard.appendChild(chipList);
      const hint = el("p", "kpi-note", "Click an ev-* chip to inspect that card in Step 3; click a C-* chip to read the contract clause.");
      hint.style.marginTop = "8px";
      citeCard.appendChild(hint);
    }
    leftCol.appendChild(citeCard);
    grid.appendChild(leftCol);

    // Right: Citation Gate & Rejected Draft
    const rightCol = el("div", "stack-md");

    const gateCard = el("div", "subcard");
    const gateTitle = el("h3", "subcard-title");
    gateTitle.appendChild(el("span", "", "Citation Gate"));
    gateTitle.appendChild(
      el("span", pr.accepted ? "status-pill status-success" : "status-pill status-danger", pr.accepted ? "Accepted" : "Rejected")
    );
    gateCard.appendChild(gateTitle);

    const gate = pr.citation_check;
    if (gate) {
      const gateText = pr.accepted
        ? "All cited evidence IDs exist in the EvidenceStore and all cited contract clauses exist in the retrieved candidate set."
        : "The draft failed citation verification and was replaced by a validated fail-safe decision.";
      gateCard.appendChild(el("p", "specialist-role", gateText));

      if (Array.isArray(gate.messages) && gate.messages.length > 0) {
        const ul = el("ul", "msg-list");
        for (const m of gate.messages) ul.appendChild(el("li", "", m));
        gateCard.appendChild(ul);
      }
    } else {
      gateCard.appendChild(el("p", "kpi-note", "No citation gate report attached."));
    }
    rightCol.appendChild(gateCard);

    if (pr.rejected_decision) {
      const rej = pr.rejected_decision;
      const rejPanel = el("div", "rejected-draft-panel");
      rejPanel.appendChild(el("h4", "", "Rejected Draft (NOT Released as Accepted Decision)"));
      rejPanel.appendChild(
        el("p", "kpi-note", "Draft attempted decision=" + rej.decision + ", route=" + rej.route + ", citations=[" + (rej.citations || []).join(", ") + "].")
      );
      if (rej.explanation) {
        rejPanel.appendChild(el("div", "scroll-box", rej.explanation));
      }
      rightCol.appendChild(rejPanel);
    }

    grid.appendChild(rightCol);
    root.appendChild(grid);
    container.appendChild(root);
  }

  /* -------------------- STEP 5: Fraud and Consistency -------------------- */

  function renderStep5(payload) {
    const container = document.getElementById("step5-body");
    clearNode(container);

    const pr = payload.pipeline_result;
    const store = pr.evidence_store;
    if (!store) {
      const empty = el("div", "empty-state", "Fraud scoring and consistency checks did not run because no EvidenceStore was created.");
      container.appendChild(empty);
      return;
    }

    const watchTh = Number(payload.watch_threshold || 0.2);
    const reviewTh = Number(payload.review_threshold || 0.5);
    const score = Number((store.fraud && store.fraud.score) || 0);
    const clampedPct = Math.max(0, Math.min(100, score * 100));

    let riskLabel = "Low risk";
    let riskPillClass = "status-pill status-success";
    if (score >= reviewTh) {
      riskLabel = "Fraud review";
      riskPillClass = "status-pill status-danger";
    } else if (score >= watchTh) {
      riskLabel = "Watch";
      riskPillClass = "status-pill status-warning";
    }

    const grid = el("div", "section-grid-2");

    // LEFT: Fraud Score & Signals
    const fraudCard = el("div", "subcard");
    const fraudTitle = el("h3", "subcard-title");
    fraudTitle.appendChild(el("span", "", "Fraud Review Score"));
    fraudTitle.appendChild(el("span", riskPillClass, riskLabel));
    fraudCard.appendChild(fraudTitle);

    const riskHead = el("div", "risk-header");
    riskHead.appendChild(el("span", "risk-score-big", score.toFixed(4)));
    riskHead.appendChild(el("span", "kpi-note", "Noisy-OR combination · bounded [0.00, 1.00]"));
    fraudCard.appendChild(riskHead);

    fraudCard.appendChild(el("div", "risk-note-box", "Interpretation: " + FRAUD_NOTE));

    // Horizontal Risk Bar with 0.20 and 0.50 markers
    const barWrap = el("div", "risk-bar-wrap");
    const track = el("div", "risk-bar-track");
    track.setAttribute("role", "img");
    track.setAttribute("aria-label", "Fraud score " + score.toFixed(4) + " out of 1.00");
    track.appendChild(el("div", "risk-zone-low"));
    track.appendChild(el("div", "risk-zone-watch"));
    track.appendChild(el("div", "risk-zone-review"));

    const watchLine = el("div", "risk-threshold-line");
    watchLine.style.left = (watchTh * 100) + "%";
    track.appendChild(watchLine);

    const reviewLine = el("div", "risk-threshold-line");
    reviewLine.style.left = (reviewTh * 100) + "%";
    track.appendChild(reviewLine);

    const pin = el("div", "risk-pin");
    pin.style.left = clampedPct + "%";
    pin.title = "Current score: " + score.toFixed(4);
    track.appendChild(pin);
    barWrap.appendChild(track);

    const axis = el("div", "risk-axis");
    axis.appendChild(el("span", "axis-start", "0.00"));
    const watchLbl = el("span", "", watchTh.toFixed(2) + " Watch");
    watchLbl.style.left = (watchTh * 100) + "%";
    axis.appendChild(watchLbl);
    const revLbl = el("span", "", reviewTh.toFixed(2) + " Review");
    revLbl.style.left = (reviewTh * 100) + "%";
    axis.appendChild(revLbl);
    axis.appendChild(el("span", "axis-end", "1.00"));
    barWrap.appendChild(axis);
    fraudCard.appendChild(barWrap);

    const signals = Array.isArray(payload.structured_fraud_signals) ? payload.structured_fraud_signals : [];
    fraudCard.appendChild(el("h4", "subcard-title", "Triggered Signals (" + signals.length + ")"));

    if (signals.length === 0) {
      fraudCard.appendChild(el("div", "empty-state", "No fraud anomaly signals triggered for this dossier."));
    } else {
      const sigList = el("div", "stack-sm");
      for (const sig of signals) {
        const scard = el("div", Number(sig.weight) >= reviewTh ? "signal-card signal-card-high" : "signal-card");
        const stop = el("div", "signal-top");
        stop.appendChild(el("span", "signal-code", sig.code));
        stop.appendChild(el("span", "weight-pill", "weight " + Number(sig.weight).toFixed(2)));
        scard.appendChild(stop);
        if (sig.description) {
          scard.appendChild(el("div", "fact-claim", sig.description));
        }
        if (Array.isArray(sig.evidence_ids) && sig.evidence_ids.length > 0) {
          const chips = el("div", "chip-list");
          for (const evId of sig.evidence_ids) {
            chips.appendChild(makeEvidenceChip(evId, false));
          }
          scard.appendChild(chips);
        }
        sigList.appendChild(scard);
      }
      fraudCard.appendChild(sigList);
    }

    const notEval = Array.isArray(payload.fraud_not_evaluated) ? payload.fraud_not_evaluated : [];
    if (notEval.length > 0) {
      const neWrap = el("div", "stack-sm");
      neWrap.style.marginTop = "12px";
      neWrap.appendChild(el("span", "kv-label", "Signals Not Evaluated"));
      const ul = el("ul", "msg-list");
      for (const line of notEval) ul.appendChild(el("li", "", line));
      neWrap.appendChild(ul);
      fraudCard.appendChild(neWrap);
    }

    grid.appendChild(fraudCard);

    // RIGHT: Consistency Audit & Review Status
    const consCard = el("div", "subcard");
    const cons = store.consistency || {};
    const consStatus = cons.status || "unavailable";

    const consTitle = el("h3", "subcard-title");
    consTitle.appendChild(el("span", "", "Consistency Audit"));
    consTitle.appendChild(el("span", formatStatusPillClass(consStatus), consStatus));
    consCard.appendChild(consTitle);

    const route = pr.decision ? pr.decision.route : null;
    if (route === "human_review" || route === "fraud_review") {
      const qBox = el("div", "risk-note-box");
      qBox.style.marginBottom = "10px";
      qBox.appendChild(el("span", "queue-badge", "HUMAN REVIEW QUEUE"));
      qBox.appendChild(document.createTextNode(" Routed to " + route + " — requires adjuster review."));
      consCard.appendChild(qBox);
    }

    const issues = Array.isArray(cons.issues) ? cons.issues : [];
    consCard.appendChild(el("h4", "subcard-title", "Detected Issues & Notes (" + issues.length + ")"));

    if (issues.length === 0) {
      consCard.appendChild(el("div", "empty-state", "No consistency issues or missing-evidence warnings detected."));
    } else {
      const issList = el("div", "stack-sm");
      for (const issue of issues) {
        const row = el("div", "issue-item");
        appendTextWithEvidenceChips(row, issue);
        issList.appendChild(row);
      }
      consCard.appendChild(issList);
    }

    grid.appendChild(consCard);
    container.appendChild(grid);
  }

  /* -------------------- STAGE TRACE DRAWER -------------------- */

  function renderTraceDrawer(payload) {
    const body = document.getElementById("trace-drawer-body");
    clearNode(body);

    const pr = payload.pipeline_result;
    const trace = Array.isArray(pr.trace) ? pr.trace : [];
    document.getElementById("trace-drawer-subtitle").textContent =
      (pr.claim_id || payload.case_id) + " · " + trace.length + " recorded stages";

    if (trace.length === 0) {
      body.appendChild(el("div", "empty-state", "No stage trace entries were returned."));
      return;
    }

    const table = el("table", "trace-table");
    const thead = el("thead");
    const htr = el("tr");
    for (const h of ["Stage", "Status", "Duration", "Items", "Details"]) {
      htr.appendChild(el("th", "", h));
    }
    thead.appendChild(htr);
    table.appendChild(thead);

    const tbody = el("tbody");
    for (const row of trace) {
      const tr = el("tr");
      tr.appendChild(el("td", "kv-value-mono", row.stage));

      const tdSt = el("td");
      tdSt.appendChild(el("span", formatStatusPillClass(row.status), row.status));
      tr.appendChild(tdSt);

      tr.appendChild(el("td", "kv-value-mono", Number(row.duration_ms || 0).toFixed(2) + " ms"));
      tr.appendChild(el("td", "kv-value-mono", String(row.items_produced != null ? row.items_produced : 0)));
      const detailText = Array.isArray(row.messages) && row.messages.length ? row.messages.join("; ") : "—";
      tr.appendChild(el("td", "", detailText));
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    body.appendChild(table);
  }

  /* -------------------- EVALUATION TAB (READ-ONLY) -------------------- */

  function renderMarkdownTableOrPre(container, mdText) {
    const lines = String(mdText || "").split(/\r?\n/);
    const tableLines = lines.filter(function (l) {
      return l.trim().startsWith("|") && l.trim().endsWith("|");
    });

    if (tableLines.length >= 3) {
      const headerCells = tableLines[0].trim().slice(1, -1).split("|").map(function (c) {
        return c.trim();
      });
      const bodyRows = tableLines.slice(2).map(function (line) {
        return line.trim().slice(1, -1).split("|").map(function (c) {
          return c.trim();
        });
      });

      const table = el("table", "eval-table");
      const thead = el("thead");
      const htr = el("tr");
      for (const h of headerCells) htr.appendChild(el("th", "", h));
      thead.appendChild(htr);
      table.appendChild(thead);

      const tbody = el("tbody");
      for (const row of bodyRows) {
        const tr = el("tr");
        for (const cell of row) {
          tr.appendChild(el("td", "", cell.replace(/`/g, "").replace(/\*\*/g, "")));
        }
        tbody.appendChild(tr);
      }
      table.appendChild(tbody);
      container.appendChild(table);

      const preWrap = el("div", "stack-sm");
      preWrap.style.marginTop = "14px";
      preWrap.appendChild(el("span", "kv-label", "Raw Markdown Source"));
      preWrap.appendChild(el("pre", "eval-pre", mdText));
      container.appendChild(preWrap);
      return;
    }

    container.appendChild(el("pre", "eval-pre", mdText));
  }

  function renderEvaluationView() {
    const container = document.getElementById("evaluation-body");
    clearNode(container);

    document.querySelectorAll(".subtab-btn").forEach(function (btn) {
      btn.classList.toggle("is-active", btn.getAttribute("data-doc") === state.activeEvalDoc);
    });

    if (!state.evaluationData) {
      container.appendChild(el("div", "empty-state", "Loading pre-computed results from results/…"));
      return;
    }

    const entry = state.activeEvalDoc === "summary"
      ? state.evaluationData.summary_md
      : state.evaluationData.evaluation_md;

    if (!entry || !entry.exists) {
      const box = el("div", "empty-state");
      box.appendChild(el("strong", "", "Report file not found."));
      box.appendChild(
        el("p", "", "Generate this pre-computed file locally with: " + ((entry && entry.command) || "make evaluate"))
      );
      container.appendChild(box);
      return;
    }

    if (state.activeEvalDoc === "summary") {
      renderMarkdownTableOrPre(container, entry.content);
    } else {
      container.appendChild(el("pre", "eval-pre", entry.content));
    }
  }

  async function loadEvaluationIfNeeded() {
    if (state.evaluationData) {
      renderEvaluationView();
      return;
    }
    try {
      const resp = await fetch("/api/evaluation");
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      state.evaluationData = await resp.json();
      renderEvaluationView();
    } catch (err) {
      const container = document.getElementById("evaluation-body");
      clearNode(container);
      container.appendChild(el("div", "empty-state", "Could not load evaluation reports: " + String(err.message || err)));
    }
  }

  /* -------------------- Backend Fetching & State -------------------- */

  function setRequestError(message) {
    const banner = document.getElementById("request-error-banner");
    const text = document.getElementById("request-error-text");
    if (!message) {
      banner.classList.add("is-hidden");
      text.textContent = "";
    } else {
      text.textContent = message;
      banner.classList.remove("is-hidden");
    }
  }

  function setLoading(loading) {
    state.isLoadingCase = loading;
    document.getElementById("case-select").disabled = loading;
    document.getElementById("loading-indicator").classList.toggle("is-hidden", !loading);
  }

  async function runSelectedCase(caseId) {
    if (!caseId || state.isLoadingCase) return;
    setRequestError("");
    setLoading(true);
    try {
      const resp = await fetch("/api/cases/" + encodeURIComponent(caseId));
      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data.error || "Request failed with HTTP " + resp.status);
      }
      state.currentPayload = data;
      state.evidenceFilter = "all";
      updateEvidenceFilterButtons();

      renderHeaderAndBanners(data);
      renderStep1(data);
      renderStep2(data);
      renderStep3(data);
      renderStep4(data);
      renderStep5(data);
      renderTraceDrawer(data);
      setActiveStep(1);
    } catch (err) {
      setRequestError(String(err.message || err));
    } finally {
      setLoading(false);
    }
  }

  async function initCatalog() {
    try {
      const resp = await fetch("/api/cases");
      if (!resp.ok) throw new Error("Failed to load case list (HTTP " + resp.status + ")");
      const data = await resp.json();
      state.cases = Array.isArray(data.cases) ? data.cases : [];

      const select = document.getElementById("case-select");
      clearNode(select);

      const groups = {};
      for (const item of state.cases) {
        const g = item.group || "Cases";
        if (!groups[g]) groups[g] = [];
        groups[g].push(item);
      }

      for (const groupName of Object.keys(groups)) {
        const og = document.createElement("optgroup");
        og.label = groupName;
        for (const item of groups[groupName]) {
          const opt = document.createElement("option");
          opt.value = item.case_id;
          opt.textContent = item.label || item.case_id;
          if (item.description) opt.title = item.description;
          og.appendChild(opt);
        }
        select.appendChild(og);
      }

      if (state.cases.length > 0) {
        select.value = state.cases[0].case_id;
        await runSelectedCase(state.cases[0].case_id);
      }
    } catch (err) {
      setRequestError(String(err.message || err));
    }
  }

  /* -------------------- Event Wiring -------------------- */

  function wireEvents() {
    document.getElementById("case-select").addEventListener("change", function (ev) {
      runSelectedCase(ev.target.value);
    });

    document.getElementById("btn-prev").addEventListener("click", function () {
      setActiveStep(state.activeStep - 1);
    });

    document.getElementById("btn-next").addEventListener("click", function () {
      setActiveStep(state.activeStep + 1);
    });

    document.querySelectorAll(".progress-seg").forEach(function (seg) {
      seg.addEventListener("click", function () {
        setActiveStep(Number(seg.getAttribute("data-step")));
      });
    });

    document.getElementById("tab-workflow").addEventListener("click", function () {
      setActiveView("workflow");
    });

    document.getElementById("tab-evaluation").addEventListener("click", function () {
      setActiveView("evaluation");
    });

    document.querySelectorAll(".subtab-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.activeEvalDoc = btn.getAttribute("data-doc") || "summary";
        renderEvaluationView();
      });
    });

    document.querySelectorAll("#evidence-filters .filter-pill").forEach(function (btn) {
      btn.addEventListener("click", function () {
        state.evidenceFilter = btn.getAttribute("data-source") || "all";
        updateEvidenceFilterButtons();
        if (state.currentPayload) renderStep3(state.currentPayload);
      });
    });

    document.getElementById("btn-trace").addEventListener("click", showTraceDrawer);
    document.getElementById("footer-trace-link").addEventListener("click", showTraceDrawer);
    document.getElementById("trace-close-btn").addEventListener("click", hideTraceDrawer);
    document.getElementById("trace-backdrop").addEventListener("click", function (ev) {
      if (ev.target === ev.currentTarget) hideTraceDrawer();
    });

    document.getElementById("clause-close-btn").addEventListener("click", hideClauseModal);
    document.getElementById("clause-backdrop").addEventListener("click", function (ev) {
      if (ev.target === ev.currentTarget) hideClauseModal();
    });

    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        hideClauseModal();
        hideTraceDrawer();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    wireEvents();
    setActiveStep(1);
    initCatalog();
  });
})();
