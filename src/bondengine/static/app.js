(() => {
  "use strict";

  const form = document.getElementById("pricing-form");
  const sampleSelect = document.getElementById("sample-select");
  const modeInputs = document.querySelectorAll('input[name="calc_mode"]');
  const yieldGroup = document.getElementById("yield-group");
  const cleanPriceGroup = document.getElementById("clean-price-group");
  const yieldInput = document.getElementById("yield-pct");
  const cleanPriceInput = document.getElementById("clean-price-in");
  const couponInput = document.getElementById("coupon-pct");
  const issueInput = document.getElementById("issue-date");
  const maturityInput = document.getElementById("maturity-date");
  const settlementInput = document.getElementById("settlement-date");
  const faceInput = document.getElementById("face-value");
  const freqSelect = document.getElementById("frequency");
  const dayCountSelect = document.getElementById("day-count");
  const bdcSelect = document.getElementById("bdc");
  const firstCouponInput = document.getElementById("first-coupon-date");
  const eomCheckbox = document.getElementById("eom-rule");
  const simpleLastCheckbox = document.getElementById("simple-last");
  const amortNote = document.getElementById("amort-note");
  const errorBanner = document.getElementById("error-banner");
  const calculateBtn = document.getElementById("calculate-btn");

  const emptyState = document.getElementById("empty-state");
  const resultsContent = document.getElementById("results-content");
  const summaryMeta = document.getElementById("summary-meta");
  const scheduleCount = document.getElementById("schedule-count");
  const cfTbody = document.getElementById("cf-tbody");
  const cfTfoot = document.getElementById("cf-tfoot");
  const curveSvg = document.getElementById("price-yield-svg");
  const engineVersionEl = document.getElementById("engine-version");

  let samplesCache = null;
  let activeAmortization = null;
  let activeBondId = "";

  const freqLabelToNum = {
    annual: "1",
    annually: "1",
    "1": "1",
    "semi-annual": "2",
    semiannual: "2",
    "2": "2",
    quarterly: "4",
    "4": "4",
    monthly: "12",
    "12": "12",
  };

  function getMode() {
    const checked = document.querySelector('input[name="calc_mode"]:checked');
    return checked ? checked.value : "price_from_yield";
  }

  function updateModeVisibility() {
    const mode = getMode();
    if (mode === "price_from_yield") {
      yieldGroup.classList.remove("hidden");
      cleanPriceGroup.classList.add("hidden");
      yieldInput.required = true;
      cleanPriceInput.required = false;
    } else {
      yieldGroup.classList.add("hidden");
      cleanPriceGroup.classList.remove("hidden");
      yieldInput.required = false;
      cleanPriceInput.required = true;
    }
    clearErrors();
  }

  function formatNumber(val, decimals) {
    const num = Number(val);
    if (!Number.isFinite(num)) {
      return String(val);
    }
    return num.toLocaleString("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }

  function formatPercentFromDecimal(val, decimals) {
    const num = Number(val) * 100;
    if (!Number.isFinite(num)) {
      return String(val);
    }
    return num.toLocaleString("en-US", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }

  function setFieldError(inputEl, errId, message) {
    const errEl = document.getElementById(errId);
    if (message) {
      inputEl.classList.add("invalid");
      if (errEl) errEl.textContent = message;
    } else {
      inputEl.classList.remove("invalid");
      if (errEl) errEl.textContent = "";
    }
  }

  function clearErrors() {
    errorBanner.classList.add("hidden");
    errorBanner.textContent = "";
    const pairs = [
      [yieldInput, "err-yield-pct"],
      [cleanPriceInput, "err-clean-price-in"],
      [couponInput, "err-coupon-pct"],
      [issueInput, "err-issue-date"],
      [maturityInput, "err-maturity-date"],
      [settlementInput, "err-settlement-date"],
      [faceInput, "err-face-value"],
      [firstCouponInput, "err-first-coupon-date"],
    ];
    for (const [el, errId] of pairs) {
      setFieldError(el, errId, "");
    }
  }

  function showBannerError(message) {
    errorBanner.textContent = message;
    errorBanner.classList.remove("hidden");
  }

  function validateForm() {
    clearErrors();
    let valid = true;

    const issue = issueInput.value;
    const maturity = maturityInput.value;
    const settlement = settlementInput.value;
    const firstCpn = firstCouponInput.value;

    if (!issue) {
      setFieldError(issueInput, "err-issue-date", "Required");
      valid = false;
    }
    if (!maturity) {
      setFieldError(maturityInput, "err-maturity-date", "Required");
      valid = false;
    }
    if (!settlement) {
      setFieldError(settlementInput, "err-settlement-date", "Required");
      valid = false;
    }
    if (issue && maturity && maturity <= issue) {
      setFieldError(maturityInput, "err-maturity-date", "Must be after issue date");
      valid = false;
    }
    if (issue && settlement && settlement < issue) {
      setFieldError(settlementInput, "err-settlement-date", "Cannot precede issue date");
      valid = false;
    }
    if (maturity && settlement && maturity <= settlement) {
      setFieldError(maturityInput, "err-maturity-date", "Must be after settlement date");
      valid = false;
    }
    if (firstCpn) {
      if (issue && firstCpn <= issue) {
        setFieldError(firstCouponInput, "err-first-coupon-date", "Must be after issue date");
        valid = false;
      } else if (maturity && firstCpn > maturity) {
        setFieldError(firstCouponInput, "err-first-coupon-date", "Cannot exceed maturity");
        valid = false;
      }
    }

    const couponPct = Number(couponInput.value);
    if (couponInput.value === "" || !Number.isFinite(couponPct) || couponPct < 0) {
      setFieldError(couponInput, "err-coupon-pct", "Must be >= 0");
      valid = false;
    }

    const faceVal = Number(faceInput.value);
    if (faceInput.value === "" || !Number.isFinite(faceVal) || faceVal <= 0) {
      setFieldError(faceInput, "err-face-value", "Must be > 0");
      valid = false;
    }

    if (getMode() === "price_from_yield") {
      const yPct = Number(yieldInput.value);
      const freq = Number(freqSelect.value);
      if (yieldInput.value === "" || !Number.isFinite(yPct)) {
        setFieldError(yieldInput, "err-yield-pct", "Enter a valid yield");
        valid = false;
      } else if (yPct / 100 <= -freq) {
        setFieldError(yieldInput, "err-yield-pct", `Must be > -${freq * 100}%`);
        valid = false;
      }
    } else {
      const cpx = Number(cleanPriceInput.value);
      if (cleanPriceInput.value === "" || !Number.isFinite(cpx) || cpx <= 0) {
        setFieldError(cleanPriceInput, "err-clean-price-in", "Must be > 0");
        valid = false;
      }
    }

    if (!valid) {
      showBannerError("Fix the highlighted input fields before calculating.");
    }
    return valid;
  }

  function renderPriceYieldChart(points, currentYieldDec, currentCleanStr) {
    while (curveSvg.firstChild) {
      curveSvg.removeChild(curveSvg.firstChild);
    }
    if (!points || points.length < 2) return;

    const ns = "http://www.w3.org/2000/svg";
    const W = 640;
    const H = 220;
    const padL = 58;
    const padR = 18;
    const padT = 16;
    const padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    const xs = points.map((p) => Number(p.yield) * 100);
    const ys = points.map((p) => Number(p.clean_price));
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    let minY = Math.min(...ys);
    let maxY = Math.max(...ys);
    if (Math.abs(maxY - minY) < 1e-6) {
      minY -= 1;
      maxY += 1;
    } else {
      const margin = (maxY - minY) * 0.08;
      minY -= margin;
      maxY += margin;
    }

    const scaleX = (x) => padL + ((x - minX) / (maxX - minX || 1)) * plotW;
    const scaleY = (y) => padT + plotH - ((y - minY) / (maxY - minY || 1)) * plotH;

    function addEl(tag, attrs, text) {
      const el = document.createElementNS(ns, tag);
      for (const [k, v] of Object.entries(attrs)) {
        el.setAttribute(k, String(v));
      }
      if (text !== undefined) el.textContent = text;
      curveSvg.appendChild(el);
      return el;
    }

    // Horizontal grid lines and Y labels
    const yTicks = 4;
    for (let i = 0; i <= yTicks; i++) {
      const yVal = minY + ((maxY - minY) * i) / yTicks;
      const py = scaleY(yVal);
      addEl("line", {
        x1: padL,
        y1: py.toFixed(1),
        x2: W - padR,
        y2: py.toFixed(1),
        stroke: "#e6e6e0",
        "stroke-width": 1,
      });
      addEl(
        "text",
        {
          x: padL - 6,
          y: (py + 3.5).toFixed(1),
          "text-anchor": "end",
          fill: "#595954",
          "font-size": 10,
          "font-family": "ui-monospace, Consolas, monospace",
        },
        yVal.toFixed(2)
      );
    }

    // Vertical grid lines and X labels
    const xTicks = 4;
    for (let i = 0; i <= xTicks; i++) {
      const xVal = minX + ((maxX - minX) * i) / xTicks;
      const px = scaleX(xVal);
      addEl("line", {
        x1: px.toFixed(1),
        y1: padT,
        x2: px.toFixed(1),
        y2: H - padB,
        stroke: "#e6e6e0",
        "stroke-width": 1,
      });
      addEl(
        "text",
        {
          x: px.toFixed(1),
          y: H - padB + 14,
          "text-anchor": "middle",
          fill: "#595954",
          "font-size": 10,
          "font-family": "ui-monospace, Consolas, monospace",
        },
        `${xVal.toFixed(2)}%`
      );
    }

    // Axes
    addEl("line", {
      x1: padL,
      y1: padT,
      x2: padL,
      y2: H - padB,
      stroke: "#b8b8b0",
      "stroke-width": 1,
    });
    addEl("line", {
      x1: padL,
      y1: H - padB,
      x2: W - padR,
      y2: H - padB,
      stroke: "#b8b8b0",
      "stroke-width": 1,
    });

    // Axis title
    addEl(
      "text",
      {
        x: (padL + W - padR) / 2,
        y: H - 4,
        "text-anchor": "middle",
        fill: "#595954",
        "font-size": 11,
        "font-family": "system-ui, sans-serif",
      },
      "Yield (% p.a.)"
    );

    // Convex price-yield curve
    const polyPts = points
      .map((p) => `${scaleX(Number(p.yield) * 100).toFixed(2)},${scaleY(Number(p.clean_price)).toFixed(2)}`)
      .join(" ");
    addEl("polyline", {
      fill: "none",
      stroke: "#0f5c5c",
      "stroke-width": 2,
      points: polyPts,
    });

    // Current operating point marker
    const curX = scaleX(Number(currentYieldDec) * 100);
    const curY = scaleY(Number(currentCleanStr));
    addEl("circle", {
      cx: curX.toFixed(2),
      cy: curY.toFixed(2),
      r: 4,
      fill: "#0f5c5c",
      stroke: "#ffffff",
      "stroke-width": 1.5,
    });
  }

  function renderResults(data) {
    emptyState.classList.add("hidden");
    resultsContent.classList.remove("hidden");

    summaryMeta.textContent = `Settlement ${data.settlement_date}`;
    document.getElementById("out-clean").textContent = formatNumber(data.clean_price, 6);
    document.getElementById("out-dirty").textContent = formatNumber(data.dirty_price, 6);
    document.getElementById("out-accrued").textContent = formatNumber(data.accrued_interest, 6);
    document.getElementById("out-ytm").textContent = formatPercentFromDecimal(data.ytm, 6);
    document.getElementById("out-mac-dur").textContent = formatNumber(data.macaulay_duration, 6);
    document.getElementById("out-mod-dur").textContent = formatNumber(data.modified_duration, 6);
    document.getElementById("out-convexity").textContent = formatNumber(data.convexity, 6);
    document.getElementById("out-dv01").textContent = formatNumber(data.dv01, 6);

    if (data.engine_version) {
      engineVersionEl.textContent = `bondengine ${data.engine_version} · Decimal(28) ROUND_HALF_UP · stdlib http.server`;
    }

    cfTbody.innerHTML = "";
    for (const row of data.cash_flows) {
      const tr = document.createElement("tr");
      const cells = [
        { text: row.date, cls: "" },
        { text: formatNumber(row.coupon, 6), cls: "num" },
        { text: formatNumber(row.principal, 6), cls: "num" },
        { text: formatNumber(row.total, 6), cls: "num" },
        { text: formatNumber(row.year_fraction, 6), cls: "num" },
        { text: formatNumber(row.discount_factor, 6), cls: "num" },
        { text: formatNumber(row.present_value, 6), cls: "num" },
      ];
      for (const c of cells) {
        const td = document.createElement("td");
        td.textContent = c.text;
        if (c.cls) td.className = c.cls;
        tr.appendChild(td);
      }
      cfTbody.appendChild(tr);
    }

    cfTfoot.innerHTML = "";
    const totalRow = document.createElement("tr");
    const totals = [
      { text: "Total", cls: "" },
      { text: formatNumber(data.totals.coupon, 6), cls: "num" },
      { text: formatNumber(data.totals.principal, 6), cls: "num" },
      { text: formatNumber(data.totals.total, 6), cls: "num" },
      { text: "-", cls: "num" },
      { text: "-", cls: "num" },
      { text: formatNumber(data.totals.present_value, 6), cls: "num" },
    ];
    for (const t of totals) {
      const td = document.createElement("td");
      td.textContent = t.text;
      if (t.cls) td.className = t.cls;
      totalRow.appendChild(td);
    }
    cfTfoot.appendChild(totalRow);

    scheduleCount.textContent = `${data.cash_flows.length} cash flow(s)`;
    renderPriceYieldChart(data.price_yield_curve, data.ytm, data.clean_price);
  }

  async function submitCalculation(event) {
    event.preventDefault();
    if (!validateForm()) return;

    const payload = {
      bond_id: activeBondId,
      issue_date: issueInput.value,
      maturity_date: maturityInput.value,
      settlement_date: settlementInput.value,
      coupon_rate: String(Number(couponInput.value) / 100),
      frequency: Number(freqSelect.value),
      day_count: dayCountSelect.value,
      business_day_convention: bdcSelect.value,
      face_value: faceInput.value,
      end_of_month: eomCheckbox.checked,
      simple_yield_last_period: simpleLastCheckbox.checked,
    };

    if (firstCouponInput.value) {
      payload.first_coupon_date = firstCouponInput.value;
    }
    if (activeAmortization) {
      payload.amortization_schedule = activeAmortization;
    }

    if (getMode() === "price_from_yield") {
      payload.yield = String(Number(yieldInput.value) / 100);
    } else {
      payload.clean_price = cleanPriceInput.value;
    }

    calculateBtn.disabled = true;
    try {
      const resp = await fetch("/api/price", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (!resp.ok) {
        showBannerError(data.error || `Request failed with HTTP ${resp.status}`);
        return;
      }
      renderResults(data);
    } catch (err) {
      showBannerError(`Network error: ${err.message}`);
    } finally {
      calculateBtn.disabled = false;
    }
  }

  function applySampleBond(bond) {
    clearErrors();
    activeBondId = bond.bond_id || "";
    issueInput.value = bond.issue_date || "";
    maturityInput.value = bond.maturity_date || "";
    settlementInput.value = (samplesCache && samplesCache.settlement_date) || "2025-04-15";
    couponInput.value = (Number(bond.coupon_rate) * 100).toFixed(6);
    faceInput.value = bond.face_value || "100";

    const freqKey = String(bond.frequency ?? "2").toLowerCase();
    freqSelect.value = freqLabelToNum[freqKey] || "2";
    dayCountSelect.value = bond.day_count || "30/360 US";
    bdcSelect.value = bond.business_day_convention || "Unadjusted";
    firstCouponInput.value = bond.first_coupon_date || "";
    eomCheckbox.checked = Boolean(bond.end_of_month);

    if (Array.isArray(bond.amortization_schedule) && bond.amortization_schedule.length > 0) {
      activeAmortization = bond.amortization_schedule;
      amortNote.textContent = `Amortizing schedule attached (${bond.amortization_schedule.length} principal repayments). Editing dates resets amortization.`;
      amortNote.classList.remove("hidden");
    } else {
      activeAmortization = null;
      amortNote.classList.add("hidden");
      amortNote.textContent = "";
    }

    const sampleYield =
      samplesCache &&
      samplesCache.bond_yields &&
      samplesCache.bond_yields[bond.bond_id];
    if (sampleYield !== undefined) {
      yieldInput.value = (Number(sampleYield) * 100).toFixed(6);
    }
  }

  function resetAmortizationOnEdit() {
    if (activeAmortization) {
      activeAmortization = null;
      amortNote.classList.add("hidden");
      amortNote.textContent = "";
    }
  }

  async function loadSamplesDropdown() {
    try {
      const resp = await fetch("/api/samples");
      if (!resp.ok) return;
      samplesCache = await resp.json();
      for (const bond of samplesCache.bonds || []) {
        const opt = document.createElement("option");
        opt.value = bond.bond_id;
        opt.textContent = `${bond.bond_id} (${(Number(bond.coupon_rate) * 100).toFixed(2)}%, ${bond.day_count})`;
        sampleSelect.appendChild(opt);
      }
    } catch (_) {
      // Offline/custom mode remains usable if samples fail to load
    }
  }

  for (const radio of modeInputs) {
    radio.addEventListener("change", updateModeVisibility);
  }
  sampleSelect.addEventListener("change", () => {
    if (!samplesCache || !sampleSelect.value) {
      activeAmortization = null;
      activeBondId = "";
      amortNote.classList.add("hidden");
      return;
    }
    const found = (samplesCache.bonds || []).find((b) => b.bond_id === sampleSelect.value);
    if (found) applySampleBond(found);
  });
  issueInput.addEventListener("change", resetAmortizationOnEdit);
  maturityInput.addEventListener("change", resetAmortizationOnEdit);
  freqSelect.addEventListener("change", resetAmortizationOnEdit);
  form.addEventListener("submit", submitCalculation);

  updateModeVisibility();
  loadSamplesDropdown();
})();
