(function () {
  const sampleCsv = `day,household_id,neighbourhood,peak_kwh,shoulder_kwh,offpeak_kwh,solar_export_kwh,grid_import_kwh,estimated_bill
2025-01-01,H-101,Northbank,7.2,5.8,3.4,6.1,13.8,5.42
2025-01-02,H-101,Northbank,6.9,5.6,3.1,5.8,13.2,5.19
2025-01-03,H-102,Northbank,8.4,6.3,4.2,0,18.9,6.81
2025-02-01,H-201,East Park,5.9,4.7,3.2,7.4,10.7,4.24
2025-02-02,H-201,East Park,6.1,4.8,3.3,7.2,11.1,4.36
2025-02-03,H-202,East Park,9.2,7,4.8,1.4,19,7.18
2025-03-01,H-301,Harbourview,4.8,4,2.8,5.3,9.4,3.73
2025-03-02,H-301,Harbourview,4.9,4.2,2.7,5,9.7,3.82
2025-03-03,H-302,Harbourview,7.4,5.8,3.9,2.2,16.2,5.88
2025-04-01,H-401,Westfield,5.6,4.9,3.7,3.8,13,4.94
2025-04-02,H-401,Westfield,5.4,4.8,3.6,3.5,12.9,4.89
2025-04-03,H-402,Westfield,8.8,6.6,4.3,0,19.7,7.05
2025-05-01,H-101,Northbank,6.4,5.4,3.9,3.6,15.3,5.62
2025-05-02,H-201,East Park,5.2,4.8,3.8,4.9,12.3,4.58
2025-05-03,H-301,Harbourview,5.8,4.9,3.4,3.1,13.9,5.03
2025-06-01,H-102,Northbank,9,6.8,5.4,0,21.2,7.61
2025-06-02,H-202,East Park,8.7,6.7,5.2,1,20.2,7.38
2025-06-03,H-402,Westfield,9.3,7.2,5.7,0,22.2,7.94`;

  const colors = {
    blue: "#7fe3d0",
    green: "#c6f35a",
    amber: "#d4a05a",
    red: "#e35d2a",
    violet: "#c9a6ff",
    ink: "#f4efe3",
    muted: "#a39b88",
    line: "rgba(212, 160, 90, 0.28)",
    copper: "#d4a05a",
    phosphor: "#c6f35a",
    cyan: "#7fe3d0",
    ember: "#e35d2a"
  };

  // Charts draw with these; syncColors() refreshes them from the active theme's
  // CSS variables so daylight charts use the daylight palette.
  const COLOR_VARS = {
    blue: "--cyan",
    cyan: "--cyan",
    green: "--phosphor",
    phosphor: "--phosphor",
    amber: "--copper",
    copper: "--copper",
    red: "--ember",
    ember: "--ember",
    violet: "--violet",
    ink: "--ink",
    muted: "--muted",
    line: "--line"
  };

  function syncColors() {
    if (typeof getComputedStyle !== "function" || !document.body) {
      return;
    }
    const styles = getComputedStyle(document.body);
    for (const [name, variable] of Object.entries(COLOR_VARS)) {
      const value = styles.getPropertyValue(variable).trim();
      if (value) {
        colors[name] = value;
      }
    }
  }

  const $ = (selector) => document.querySelector(selector);
  const GS = () => {
    if (!window.GridScope) {
      throw new Error("assets/analysis.js must load before studio.js");
    }
    return window.GridScope;
  };

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  const state = {
    primaryRows: null,
    primaryText: "",
    compareRows: null,
    compareText: "",
    label: "",
    compareLabel: "",
    household: "all",
    latestAnalysis: null,
    meta: null,
    compareMeta: null,
    plans: undefined,
    sampleText: null,
    refreshTimer: null,
    loadSeq: 0
  };

  // Every primary load (sample fetch, NEM12 fetch, file read) takes a ticket;
  // only the newest may apply, so a slow sample fetch that resolves after the
  // user has dropped their own file cannot overwrite it.
  function beginLoad() {
    state.loadSeq += 1;
    return state.loadSeq;
  }

  function isCurrentLoad(ticket) {
    return ticket === state.loadSeq;
  }

  const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function readDateOrder() {
    const el = document.getElementById("date-order");
    return el && el.value ? el.value : "dmy";
  }

  function readTou() {
    const el = document.getElementById("tou-toggle");
    return Boolean(el && el.checked);
  }

  function readDedupe() {
    const el = document.getElementById("dedupe-toggle");
    return Boolean(el && el.checked);
  }

  function readTariff() {
    const defaults = GS().DEFAULT_TARIFF;
    const num = (id, fallback) => {
      const el = document.getElementById(id);
      if (!el) {
        return fallback;
      }
      const parsed = Number(el.value);
      return Number.isFinite(parsed) && parsed >= 0 ? parsed : fallback;
    };
    return {
      peak: num("tariff-peak", defaults.peak),
      shoulder: num("tariff-shoulder", defaults.shoulder),
      offpeak: num("tariff-offpeak", defaults.offpeak),
      export_credit: num("tariff-export", defaults.export_credit),
      daily_supply: num("tariff-supply", defaults.daily_supply),
      gst: num("tariff-gst", defaults.gst),
      demand_rate: num("tariff-demand", defaults.demand_rate),
      demand_start: num("tariff-demand-start", defaults.demand_start),
      demand_end: num("tariff-demand-end", defaults.demand_end),
      peak_start: num("tariff-peak-start", defaults.peak_start),
      peak_end: num("tariff-peak-end", defaults.peak_end),
      shoulder_start: num("tariff-shoulder-start", defaults.shoulder_start),
      shoulder_end: num("tariff-shoulder-end", defaults.shoulder_end),
      weekend_tier: (document.getElementById("tariff-weekend") || {}).value || defaults.weekend_tier,
      controlled_supply: num("tariff-controlled-supply", defaults.controlled_supply),
      controlled_load: (() => {
        const el = document.getElementById("tariff-controlled");
        const raw = el ? String(el.value).trim() : "";
        const parsed = raw === "" ? NaN : Number(raw);
        return Number.isFinite(parsed) && parsed >= 0 ? parsed : null;
      })()
    };
  }

  function readEv() {
    const kmEl = document.getElementById("ev-km");
    const consumptionEl = document.getElementById("ev-consumption");
    const km = kmEl ? Number(kmEl.value) : GS().DEFAULT_EV.km_per_year;
    const consumption = consumptionEl ? Number(consumptionEl.value) : GS().DEFAULT_EV.kwh_per_100km;
    return {
      km_per_year: Number.isFinite(km) && km >= 0 ? km : GS().DEFAULT_EV.km_per_year,
      kwh_per_100km: Number.isFinite(consumption) && consumption > 0 ? consumption : GS().DEFAULT_EV.kwh_per_100km,
      charger_kw: GS().DEFAULT_EV.charger_kw
    };
  }

  function readState() {
    const el = document.getElementById("emissions-state");
    const value = el && el.value ? el.value : GS().DEFAULT_STATE;
    return Object.prototype.hasOwnProperty.call(GS().EMISSION_FACTORS, value) ? value : GS().DEFAULT_STATE;
  }

  function applyTariffToForm(tariff) {
    const rates = GS().coerceTariff(tariff);
    const mapping = {
      "tariff-peak": rates.peak,
      "tariff-shoulder": rates.shoulder,
      "tariff-offpeak": rates.offpeak,
      "tariff-export": rates.export_credit,
      "tariff-supply": rates.daily_supply,
      "tariff-gst": rates.gst,
      "tariff-demand": rates.demand_rate,
      "tariff-demand-start": rates.demand_start,
      "tariff-demand-end": rates.demand_end,
      "tariff-peak-start": rates.peak_start,
      "tariff-peak-end": rates.peak_end,
      "tariff-shoulder-start": rates.shoulder_start,
      "tariff-shoulder-end": rates.shoulder_end
    };
    const hourFields = /-(start|end)$/;
    for (const [id, value] of Object.entries(mapping)) {
      const el = document.getElementById(id);
      if (el && document.activeElement !== el) {
        el.value = hourFields.test(id) ? String(Math.trunc(Number(value))) : Number(value).toFixed(2);
      }
    }
    const weekendEl = document.getElementById("tariff-weekend");
    if (weekendEl && rates.weekend_tier) {
      weekendEl.value = rates.weekend_tier;
    }
    const controlledEl = document.getElementById("tariff-controlled");
    if (controlledEl && document.activeElement !== controlledEl) {
      controlledEl.value = rates.controlled_load === null || rates.controlled_load === undefined ? "" : Number(rates.controlled_load).toFixed(2);
    }
    const controlledSupplyEl = document.getElementById("tariff-controlled-supply");
    if (controlledSupplyEl && document.activeElement !== controlledSupplyEl) {
      controlledSupplyEl.value = Number(rates.controlled_supply || 0).toFixed(2);
    }
  }

  function readControlled() {
    const el = document.getElementById("controlled-toggle");
    return el ? Boolean(el.checked) : true;
  }

  function parseDetails(text) {
    return GS().parseEnergyTextDetails(text, { dateOrder: readDateOrder(), controlled: readControlled() ? "auto" : "none" });
  }

  function parseText(text) {
    return parseDetails(text).rows;
  }

  function readBattery() {
    const capacityEl = document.getElementById("battery-capacity");
    const costEl = document.getElementById("battery-cost");
    const capacity = capacityEl ? Number(capacityEl.value) : GS().DEFAULT_BATTERY.capacity_kwh;
    const costRaw = costEl ? String(costEl.value).trim() : "";
    const cost = costRaw === "" ? null : Number(costRaw);
    return {
      capacity_kwh: Number.isFinite(capacity) && capacity >= 0 ? capacity : GS().DEFAULT_BATTERY.capacity_kwh,
      efficiency: GS().DEFAULT_BATTERY.efficiency,
      cost_aud: Number.isFinite(cost) && cost > 0 ? cost : null
    };
  }

  function analysisOptions() {
    const options = { battery: readBattery(), ev: readEv(), state: readState() };
    if (Array.isArray(state.plans) && state.plans.length) {
      options.plans = state.plans;
    }
    return options;
  }

  function currentRows() {
    return GS().filterHousehold(state.primaryRows || [], state.household);
  }

  function currentCompareRows() {
    if (!state.compareRows) {
      return null;
    }
    if (state.household === "all") {
      return state.compareRows;
    }
    const filtered = GS().filterHousehold(state.compareRows, state.household);
    return filtered.length ? filtered : state.compareRows;
  }

  function metric(label, value, kind) {
    const attr = kind ? ` data-kind="${escapeHtml(kind)}"` : "";
    return `<div class="metric"${attr}><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`;
  }

  function deltaClass(value) {
    if (!Number.isFinite(value) || Math.abs(value) < 1e-9) {
      return "";
    }
    return value > 0 ? "delta-up" : "delta-down";
  }

  function deltaMetric(label, value, formatted) {
    return `<div class="metric"><span>${escapeHtml(label)}</span><strong class="${deltaClass(value)}">${escapeHtml(formatted)}</strong></div>`;
  }

  function renderMetrics(analysis) {
    const totals = analysis.totals;
    const target = $("#personal-metrics");
    if (!target) {
      return;
    }
    target.innerHTML = [
      metric("Records", GS().formatNumber(totals.records, 0), "count"),
      metric("Days covered", GS().formatNumber(totals.days, 0), "count"),
      metric("Households", GS().formatNumber(totals.households, 0), "count"),
      metric("Grid import", `${GS().formatNumber(totals.grid)} kWh`, "energy"),
      metric("Solar export", `${GS().formatNumber(totals.solar)} kWh`, "energy"),
      metric("Peak share", `${GS().formatNumber(totals.peak_share ?? totals.peakShare)}%`, "share"),
      metric("Solar share", `${GS().formatNumber(totals.solar_share ?? totals.solarShare)}%`, "share"),
      metric("CSV cost", GS().formatMoney(totals.bill), "money"),
      metric("Supply charge", GS().formatMoney(totals.supplyCharge ?? totals.supply_charge), "money"),
      metric("GST", GS().formatMoney(totals.gstAmount ?? totals.gst_amount), "money"),
      metric("Bill ex GST", GS().formatMoney(totals.tariffBillExGst ?? totals.tariff_bill_ex_gst), "money"),
      metric("Tariff bill", GS().formatMoney(totals.tariffBill ?? totals.tariff_bill), "money"),
      metric("Cost per kWh", GS().formatMoney(totals.cost_per_kwh ?? totals.costPerKwh), "money"),
      ...(analysis.source && analysis.source.controlled
        ? [
          metric("Controlled load", `${GS().formatNumber(totals.controlled || 0)} kWh`, "energy"),
          metric("Controlled load cost", GS().formatMoney(totals.controlled_charge || 0), "money")
        ]
        : [])
    ].join("");
  }

  function renderWeekend(weekend) {
    const target = $("#weekend-metrics");
    if (!target) {
      return;
    }
    if (!weekend) {
      target.innerHTML = "";
      return;
    }
    const weekdayKwh = weekend.weekday_kwh ?? weekend.weekdayKwh ?? 0;
    const weekendKwh = weekend.weekend_kwh ?? weekend.weekendKwh ?? 0;
    const weekdayBill = weekend.weekday_bill ?? weekend.weekdayBill ?? 0;
    const weekendBill = weekend.weekend_bill ?? weekend.weekendBill ?? 0;
    const weekdayDays = weekend.weekday_days ?? weekend.weekdayDays ?? 0;
    const weekendDays = weekend.weekend_days ?? weekend.weekendDays ?? 0;
    target.innerHTML = [
      metric("Weekday days", GS().formatNumber(weekdayDays, 0), "count"),
      metric("Weekend days", GS().formatNumber(weekendDays, 0), "count"),
      metric("Weekday kWh", `${GS().formatNumber(weekdayKwh)} kWh`, "energy"),
      metric("Weekend kWh", `${GS().formatNumber(weekendKwh)} kWh`, "energy"),
      metric("Weekday bill", GS().formatMoney(weekdayBill), "money"),
      metric("Weekend bill", GS().formatMoney(weekendBill), "money")
    ].join("");
  }

  function renderQuality(quality) {
    const target = $("#quality-callout");
    if (!target) {
      return;
    }
    if (!quality) {
      target.hidden = true;
      target.textContent = "";
      return;
    }
    const duplicates = quality.duplicate_keys ?? quality.duplicateKeys ?? 0;
    const negatives = quality.negative_energy ?? quality.negativeEnergy ?? 0;
    const estimated = quality.estimated_intervals ?? quality.estimatedIntervals ?? 0;
    const missing = quality.missing_intervals ?? quality.missingIntervals ?? 0;
    if (duplicates <= 0 && negatives <= 0 && estimated <= 0 && missing <= 0) {
      target.hidden = true;
      target.textContent = "";
      return;
    }
    const parts = [];
    if (duplicates > 0) {
      parts.push(`${GS().formatNumber(duplicates, 0)} duplicate household+day key${duplicates === 1 ? "" : "s"}`);
    }
    if (negatives > 0) {
      parts.push(`${GS().formatNumber(negatives, 0)} row${negatives === 1 ? "" : "s"} with negative energy`);
    }
    if (estimated > 0) {
      parts.push(`${GS().formatNumber(estimated, 0)} estimated or substituted interval${estimated === 1 ? "" : "s"}`);
    }
    if (missing > 0) {
      parts.push(`${GS().formatNumber(missing, 0)} missing interval${missing === 1 ? "" : "s"}`);
    }
    target.hidden = false;
    target.textContent = `Data quality: ${parts.join(", ")}. Readings are kept and flagged, not dropped.`;
  }

  function updatePeakShift(analysis) {
    const slider = $("#peak-shift");
    const label = $("#peak-shift-label");
    const saving = $("#peak-shift-saving");
    if (!slider || !analysis) {
      return;
    }
    const pct = Number(slider.value);
    const fraction = Number.isFinite(pct) ? pct / 100 : 0;
    if (label) {
      label.textContent = `${Number.isFinite(pct) ? pct : 0}%`;
    }
    const result = GS().whatIfPeakShift(analysis.rows || [], readTariff(), fraction);
    const amount = result.saving_aud ?? result.savingAud ?? 0;
    if (saving) {
      saving.textContent = fraction === 0
        ? "No peak shift applied."
        : `Estimated saving ${GS().formatMoney(amount)} on this tariff.`;
    }
  }

  function updateSolarShift(analysis) {
    const slider = $("#solar-shift");
    const label = $("#solar-shift-label");
    const saving = $("#solar-shift-saving");
    if (!slider || !analysis) {
      return;
    }
    const pct = Number(slider.value);
    const fraction = Number.isFinite(pct) ? pct / 100 : 0;
    if (label) {
      label.textContent = `${Number.isFinite(pct) ? pct : 0}%`;
    }
    const result = GS().whatIfSolarSelf(analysis.rows || [], readTariff(), fraction);
    const amount = result.saving_aud ?? result.savingAud ?? 0;
    if (saving) {
      saving.textContent = fraction === 0
        ? "No solar self-consumption applied."
        : `Estimated saving ${GS().formatMoney(amount)} on this tariff.`;
    }
  }

  function updateBattery(analysis) {
    const label = $("#battery-capacity-label");
    const output = $("#battery-saving");
    if (!analysis || !output) {
      return;
    }
    const battery = readBattery();
    const capacity = battery.capacity_kwh;
    if (label) {
      label.textContent = `${GS().formatNumber(capacity, capacity % 1 ? 1 : 0)} kWh`;
    }
    if (capacity <= 0) {
      output.textContent = "No battery.";
      return;
    }
    const result = GS().whatIfBattery(analysis.rows || [], readTariff(), capacity, battery.efficiency, battery.cost_aud);
    const saving = result.saving_aud ?? 0;
    if (saving <= 0.005) {
      output.textContent = "No saving: this usage leaves little exported solar to store.";
      return;
    }
    const days = result.days || 0;
    const annual = result.annual_saving_aud ?? 0;
    // A full year needs no annualising; anything else is scaled and says so.
    const span = `over ${GS().formatNumber(days, 0)} day${days === 1 ? "" : "s"}`;
    const parts = [
      days === 365
        ? `Saves ${GS().formatMoney(saving)} a year`
        : `Saves ${GS().formatMoney(saving)} ${span} (≈${GS().formatMoney(annual)}/yr annualised)`,
      `${GS().formatNumber(result.cycles || 0, 0)} cycles per battery`
    ];
    const payback = result.payback_years;
    if (payback !== null && payback !== undefined) {
      parts.push(`payback ${GS().formatNumber(payback)} yr${payback > 10 ? " (longer than a typical 10-year warranty)" : ""}`);
    }
    if ((result.batteries || 1) > 1) {
      parts.push(`one battery per household (${GS().formatNumber(result.batteries, 0)})`);
    }
    output.textContent = `${parts.join(" · ")}.`;
  }

  function renderPlanSwitch(plans) {
    const target = $("#plan-switch-note");
    if (!target) {
      return;
    }
    const current = plans ? (plans.current_bill ?? plans.currentBill) : null;
    if (!plans || !plans.cheapest || current === null || current === undefined) {
      target.hidden = true;
      target.textContent = "";
      return;
    }
    const saving = plans.switch_saving ?? plans.switchSaving ?? 0;
    target.hidden = false;
    target.textContent = saving > 0.005
      ? `Your tariff bills ${GS().formatMoney(current)} on this usage; ${plans.cheapest} would save ${GS().formatMoney(saving)}.`
      : `Your tariff (${GS().formatMoney(current)}) is already cheaper than these plans on this usage.`;
  }

  function renderSourceBadge(analysis) {
    const target = $("#source-badge");
    if (!target) {
      return;
    }
    const meta = state.meta;
    if (!meta || !analysis) {
      target.hidden = true;
      target.textContent = "";
      return;
    }
    const totals = analysis.totals || {};
    const quality = analysis.quality || {};
    const parts = [];
    if (meta.format === "nem12") {
      parts.push("NEM12");
      if (meta.interval_minutes) {
        parts.push(`${meta.interval_minutes}-min intervals`);
      }
      if (meta.nmis && meta.nmis.length) {
        parts.push(`NMI ${meta.nmis.join(", ")}`);
      }
    } else {
      parts.push("CSV");
      parts.push(analysis.source && analysis.source.hourly ? "hourly" : "daily");
      parts.push(`${GS().formatNumber(totals.households || 0, 0)} household${totals.households === 1 ? "" : "s"}`);
    }
    parts.push(`${GS().formatNumber(totals.days || 0, 0)} days`);
    const estimated = quality.estimated_intervals ?? 0;
    if (estimated > 0) {
      parts.push(`${GS().formatNumber(estimated, 0)} estimated intervals`);
    }
    if (meta.controlled_channels && meta.controlled_channels.length) {
      parts.push(`controlled load ${meta.controlled_channels.map((label) => label.split(":")[1]).join(", ")}`);
    }
    if (meta.skipped_channels && meta.skipped_channels.length) {
      parts.push(`skipped ${meta.skipped_channels.join(", ")}`);
    }
    target.hidden = false;
    target.textContent = parts.join(" · ");
  }

  function updateEv(analysis) {
    const label = $("#ev-km-label");
    const list = $("#ev-modes");
    if (!analysis || !list) {
      return;
    }
    const ev = readEv();
    if (label) {
      label.textContent = `${GS().formatNumber(ev.km_per_year, 0)} km`;
    }
    if (ev.km_per_year <= 0) {
      list.innerHTML = "<li>No EV.</li>";
      return;
    }
    const result = GS().whatIfEv(analysis.rows || [], readTariff(), ev.km_per_year, ev.kwh_per_100km, ev.charger_kw);
    const names = { overnight: "Overnight", solar: "Solar first", evening: "Evening" };
    const days = result.days || 0;
    list.innerHTML = ["overnight", "solar", "evening"].map((mode) => {
      const item = result.modes[mode];
      const best = mode === result.best_mode;
      const solarShare = item.from_solar_kwh + item.from_grid_kwh > 0
        ? (100 * item.from_solar_kwh) / (item.from_solar_kwh + item.from_grid_kwh)
        : 0;
      const extra = mode === "solar" ? ` · ${GS().formatNumber(solarShare, 0)}% from your solar` : "";
      return `<li${best ? ' class="best"' : ""}><strong>${escapeHtml(names[mode])}</strong> +${escapeHtml(GS().formatMoney(item.annual_aud))}/yr · ${escapeHtml(GS().formatMoney(item.per_100km_aud))} per 100 km${escapeHtml(extra)}${best ? ' <span class="plan-badge">Cheapest</span>' : ""}</li>`;
    }).join("") + (days && days !== 365 ? `<li class="chart-note">Annualised from ${escapeHtml(GS().formatNumber(days, 0))} days.</li>` : "");
  }

  function renderEmissions(analysis) {
    const target = $("#emissions-metrics");
    const note = $("#emissions-note");
    if (!target || !analysis) {
      return;
    }
    const result = GS().emissions(analysis.rows || [], readState());
    const days = result.days || 0;
    const suffix = days === 365 ? "" : " /yr";
    target.innerHTML = [
      metric(`Grid emissions${suffix}`, `${GS().formatNumber(result.annual_grid_t, 2)} t CO₂-e`, "energy"),
      metric(`Solar export offsets${suffix}`, `${GS().formatNumber(result.annual_offset_t, 2)} t CO₂-e`, "share"),
      metric(`Net${suffix}`, `${GS().formatNumber(result.annual_net_t, 2)} t CO₂-e`, "count")
    ].join("");
    if (note) {
      note.hidden = false;
      note.textContent = `${result.state} grid at ${GS().formatNumber(result.factor, 2)} kg CO₂-e/kWh (${result.source}).${days && days !== 365 ? ` Annualised from ${GS().formatNumber(days, 0)} days.` : ""}`;
    }
  }

  function renderDemand(analysis) {
    const target = $("#demand-callout");
    if (!target || !analysis) {
      return;
    }
    const demand = analysis.demand || {};
    if (!(Number(demand.rate) > 0)) {
      target.hidden = true;
      target.textContent = "";
      return;
    }
    target.hidden = false;
    if (!demand.hourly) {
      target.textContent = "Demand charge set, but this file has no time of day, so no demand can be billed. Load interval (NEM12) or hourly data.";
      return;
    }
    const top = (demand.months || []).reduce((best, item) => (!best || item.max_kw > best.max_kw ? item : best), null);
    const gst = 1 + (Number((analysis.tariff || {}).gst) || 0);
    const charge = (Number(demand.charge) || 0) * gst;
    target.textContent = top
      ? `Demand charges: ${GS().formatMoney(charge)} incl. GST. Highest peak ${GS().formatNumber(top.max_kw, 2)} kW on ${top.day} at ${String(top.hour).padStart(2, "0")}:00 (weekdays ${demand.start}:00–${demand.end}:00).`
      : `No weekday readings fall in the ${demand.start}:00–${demand.end}:00 demand window.`;
  }

  // Settings (never data) that a scenario link carries.
  const SCENARIO_FIELDS = {
    peak: "tariff-peak",
    shoulder: "tariff-shoulder",
    offpeak: "tariff-offpeak",
    export: "tariff-export",
    supply: "tariff-supply",
    gst: "tariff-gst",
    demand: "tariff-demand",
    ds: "tariff-demand-start",
    de: "tariff-demand-end",
    ps: "tariff-peak-start",
    pe: "tariff-peak-end",
    ss: "tariff-shoulder-start",
    se: "tariff-shoulder-end",
    wk: "tariff-weekend",
    battery: "battery-capacity",
    cost: "battery-cost",
    ev: "ev-km",
    evc: "ev-consumption",
    state: "emissions-state",
    order: "date-order",
    cl: "tariff-controlled",
    cls: "tariff-controlled-supply"
  };

  function scenarioLink() {
    const params = new URLSearchParams();
    for (const [key, id] of Object.entries(SCENARIO_FIELDS)) {
      const el = document.getElementById(id);
      if (el && String(el.value).trim() !== "") {
        params.set(key, String(el.value).trim());
      }
    }
    params.set("tou", readTou() ? "1" : "0");
    params.set("cl", (document.getElementById("tariff-controlled") || {}).value || "");
    params.set("ctl", readControlled() ? "1" : "0");
    params.set("dedupe", readDedupe() ? "1" : "0");
    const url = new URL(window.location.href);
    url.hash = params.toString();
    return url.toString();
  }

  function applyScenarioHash() {
    const hash = window.location.hash.replace(/^#/, "");
    if (!hash || !hash.includes("=")) {
      return false;
    }
    const params = new URLSearchParams(hash);
    let applied = false;
    for (const [key, id] of Object.entries(SCENARIO_FIELDS)) {
      const el = document.getElementById(id);
      const value = params.get(key);
      if (!el || value === null) {
        continue;
      }
      if (el.tagName === "SELECT") {
        if (Array.from(el.options).some((option) => option.value === value)) {
          el.value = value;
          applied = true;
        }
      } else if (/^-?\d*\.?\d*$/.test(value)) {
        el.value = value;
        applied = true;
      }
    }
    for (const [key, id] of [["tou", "tou-toggle"], ["dedupe", "dedupe-toggle"], ["ctl", "controlled-toggle"]]) {
      const el = document.getElementById(id);
      if (el && params.has(key)) {
        el.checked = params.get(key) === "1";
        applied = true;
      }
    }
    return applied;
  }

  function copyScenarioLink() {
    flushRefresh();
    const link = scenarioLink();
    try {
      window.history.replaceState(null, "", link);
    } catch (error) {
      // file:// pages may refuse history changes; the copied link still works.
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(link).then(
        () => setStatus("ok", "Copied a link to this scenario (settings only, not your data)."),
        () => setStatus("error", "Could not copy; the address bar now holds the scenario link.")
      );
      return;
    }
    setStatus("ok", "The address bar now holds the scenario link (settings only, not your data).");
  }

  function renderTariffFit(analysis) {
    const card = $("#tariff-fit");
    if (!card || !analysis) {
      return;
    }
    const fit = analysis.tariff_fit || analysis.tariffFit;
    const hasBills = (analysis.totals || {}).bill !== null && (analysis.totals || {}).bill !== undefined;
    if (!fit || (!fit.ok && !hasBills)) {
      card.hidden = true;
      return;
    }
    card.hidden = false;
    const summary = $("#tariff-fit-summary");
    const rates = $("#tariff-fit-rates");
    const warnings = $("#tariff-fit-warnings");
    const apply = $("#apply-fit");
    if (!fit.ok) {
      summary.textContent = `Your file has a bill column, but no tariff could be fitted: ${fit.reason}`;
      rates.innerHTML = "";
      warnings.innerHTML = "";
      if (apply) {
        apply.hidden = true;
      }
      return;
    }
    const tariff = fit.tariff;
    summary.textContent = `From ${GS().formatNumber(fit.days, 0)} billed days, your bills match these rates (R² ${GS().formatNumber(fit.r2, 3)}, typical error ${fit.rmse < 0.005 ? "under 1¢" : GS().formatMoney(fit.rmse)} a day). Confidence: ${fit.confidence}.`;
    const rate = (value) => `$${Number(value).toFixed(3)}`;
    const items = fit.method === "blended"
      ? [["Energy (blended)", `${rate(tariff.peak)}/kWh`]]
      : [["Peak", `${rate(tariff.peak)}/kWh`], ["Shoulder", `${rate(tariff.shoulder)}/kWh`], ["Off-peak", `${rate(tariff.offpeak)}/kWh`]];
    items.push(["Daily supply", `${rate(tariff.daily_supply)}/day`]);
    items.push(["Feed-in", fit.export_fitted ? `${rate(tariff.export_credit)}/kWh` : "not estimable (no export)"]);
    rates.innerHTML = items.map(([name, value]) => `<dt>${escapeHtml(name)}</dt><dd>${escapeHtml(value)}</dd>`).join("");
    warnings.innerHTML = (fit.warnings || []).map((text) => `<li>${escapeHtml(text)}</li>`).join("");
    if (apply) {
      apply.hidden = false;
    }
  }

  function applyFittedTariff() {
    const fit = state.latestAnalysis && (state.latestAnalysis.tariff_fit || state.latestAnalysis.tariffFit);
    if (!fit || !fit.ok) {
      return;
    }
    const current = readTariff();
    const next = { ...current, ...fit.tariff };
    if (!fit.export_fitted) {
      next.export_credit = current.export_credit;
    }
    const mapping = {
      "tariff-peak": next.peak,
      "tariff-shoulder": next.shoulder,
      "tariff-offpeak": next.offpeak,
      "tariff-supply": next.daily_supply,
      "tariff-export": next.export_credit
    };
    for (const [id, value] of Object.entries(mapping)) {
      const el = document.getElementById(id);
      if (el) {
        el.value = Number(value).toFixed(3);
      }
    }
    refreshView();
    setStatus("ok", "Applied the rates fitted from your bill column.");
  }

  function drawBillBreakdown(analysis) {
    const totals = analysis.totals || {};
    const rates = analysis.tariff || {};
    const gst = Number(rates.gst) || 0;
    const parts = [
      ["Peak", (Number(totals.peak) || 0) * (Number(rates.peak) || 0), colors.ember],
      ["Shoulder", (Number(totals.shoulder) || 0) * (Number(rates.shoulder) || 0), colors.copper],
      ["Off-peak", (Number(totals.offpeak) || 0) * (Number(rates.offpeak) || 0), colors.cyan],
      ["Supply", Number(totals.supply_charge ?? totals.supplyCharge) || 0, colors.violet],
      ["Demand", Number(totals.demand_charge ?? totals.demandCharge) || 0, colors.red],
      ["Feed-in credit", -(Number(totals.solar) || 0) * (Number(rates.export_credit) || 0), colors.phosphor]
    ].filter(([, value]) => Math.abs(value) > 0.005);
    const exGst = parts.reduce((total, [, value]) => total + value, 0);
    parts.push(["GST", exGst * gst, colors.muted]);
    const total = Number(totals.tariff_bill ?? totals.tariffBill) || 0;
    if (!parts.length || total === 0 && exGst === 0) {
      return emptyChart("No bill to break down.");
    }
    const width = 760;
    const rowHeight = 30;
    const pad = { top: 12, right: 120, bottom: 12, left: 120 };
    const steps = [];
    let running = 0;
    for (const [label, value, color] of parts) {
      steps.push({ label, value, color, from: running, to: running + value });
      running += value;
    }
    steps.push({ label: "Total", value: running, color: colors.ink, from: 0, to: running, total: true });
    const min = Math.min(0, ...steps.map((step) => Math.min(step.from, step.to)));
    const max = Math.max(1, ...steps.map((step) => Math.max(step.from, step.to)));
    const height = pad.top + pad.bottom + steps.length * rowHeight;
    const x = (value) => pad.left + ((value - min) / (max - min)) * (width - pad.left - pad.right);
    const bars = steps.map((step, index) => {
      const y = pad.top + index * rowHeight;
      const left = Math.min(x(step.from), x(step.to));
      const barWidth = Math.max(2, Math.abs(x(step.to) - x(step.from)));
      const amount = step.total ? GS().formatMoney(step.value) : `${step.value < 0 ? "−" : "+"}${GS().formatMoney(Math.abs(step.value))}`;
      return `<text x="${pad.left - 10}" y="${y + 19}" text-anchor="end" font-size="12" fill="${colors.muted}">${escapeHtml(step.label)}</text>
        <rect x="${left.toFixed(1)}" y="${y + 6}" width="${barWidth.toFixed(1)}" height="${rowHeight - 12}" rx="4" fill="${step.color}" fill-opacity="${step.total ? 0.9 : 0.85}" />
        <text x="${(Math.max(x(step.from), x(step.to)) + 8).toFixed(1)}" y="${y + 19}" font-size="12" fill="${colors.ink}">${escapeHtml(amount)}</text>`;
    }).join("");
    const label = `Bill breakdown: ${steps.map((step) => `${step.label} ${GS().formatMoney(step.value)}`).join(", ")}.`;
    return svgFrame(width, height, `<line x1="${x(0)}" x2="${x(0)}" y1="${pad.top}" y2="${height - pad.bottom}" stroke="${colors.line}" />${bars}`, label);
  }

  function setPlans(plans, label) {
    state.plans = plans;
    state.plansLabel = label;
    const note = $("#plans-note");
    const reset = $("#reset-plans");
    if (note) {
      if (Array.isArray(plans) && plans.length) {
        const noted = plans.filter((plan) => (plan.notes || []).length).length;
        note.textContent = `Comparing ${plans.length} plan${plans.length === 1 ? "" : "s"} from ${label}.${noted ? ` ${noted} carry notes on how they were read (open a card).` : ""}`;
      } else {
        note.textContent = "Comparing three built-in plans. Load real offers from Energy Made Easy / Consumer Data Right plan files.";
      }
    }
    if (reset) {
      reset.hidden = !(Array.isArray(plans) && plans.length);
    }
    if (state.primaryRows) {
      refreshView();
    }
  }

  function loadPlansText(text, label) {
    try {
      const plans = GS().parsePlansPayload(JSON.parse(text));
      setPlans(plans, label);
      setStatus("ok", `Loaded ${plans.length} plan${plans.length === 1 ? "" : "s"} from ${label}.`);
    } catch (error) {
      setStatus("error", `Could not read plans: ${error.message}`);
    }
  }

  function loadSamplePlans(button) {
    const href = button.getAttribute("data-href") || "";
    if (!href || window.location.protocol === "file:") {
      setStatus("error", "Sample plans can't be fetched from a file:// page. Load data/sample_cdr_plans.json with the plans picker, or use the live site.");
      return;
    }
    fetch(href)
      .then((response) => {
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }
        return response.text();
      })
      .then((text) => loadPlansText(text, "the sample retailer plans (fictional retailers)"))
      .catch((error) => setStatus("error", `Could not load the sample plans (${error.message}).`));
  }

  function renderCoverage(coverage) {
    const target = $("#coverage-callout");
    if (!target) {
      return;
    }
    if (!coverage) {
      target.hidden = true;
      target.textContent = "";
      return;
    }
    const recorded = coverage.recorded;
    const span = coverage.span_days ?? coverage.spanDays ?? 0;
    const densityPct = GS().formatNumber((Number(coverage.density) || 0) * 100, 0);
    let text = "";
    if (coverage.kind === "sparse") {
      text = `This looks like a sample across a long span (${GS().formatNumber(recorded, 0)} days recorded over ${GS().formatNumber(span, 0)} calendar days, ${densityPct}% density), not a wall of missing dates.`;
    } else if (coverage.kind === "short") {
      text = `Short window: ${GS().formatNumber(recorded, 0)} recorded day(s) from ${coverage.first || "—"} to ${coverage.last || "—"}.`;
    } else {
      const missing = coverage.missing_count ?? coverage.missingCount ?? 0;
      text = `Daily coverage from ${coverage.first || "—"} to ${coverage.last || "—"}: ${GS().formatNumber(recorded, 0)} of ${GS().formatNumber(span, 0)} days recorded`;
      text += missing ? ` (${GS().formatNumber(missing, 0)} missing).` : ".";
    }
    target.hidden = false;
    target.textContent = text;
  }

  function renderTouNote(analysis) {
    const target = $("#tou-note");
    if (!target) {
      return;
    }
    const note = analysis.tou_note || analysis.touNote || "";
    if (!readTou() || !note) {
      target.hidden = true;
      target.textContent = "";
      return;
    }
    target.hidden = false;
    target.textContent = note;
  }

  function renderHero(analysis) {
    const amount = $("#savings-hero-amount");
    const note = $("#savings-hero-note");
    if (!amount) {
      return;
    }
    const total = (analysis.recommendations || []).reduce((sum, item) => {
      const value = item.saving_aud ?? item.savingAud ?? 0;
      return sum + (Number(value) || 0);
    }, 0);
    amount.textContent = GS().formatMoney(total);
    if (note) {
      const count = (analysis.recommendations || []).filter((item) => (item.saving_aud ?? item.savingAud ?? 0) > 0).length;
      note.textContent = count
        ? `${count} quantified ${count === 1 ? "action" : "actions"} on this usage.`
        : "No dollar-saving actions were flagged for this dataset.";
    }
  }

  function renderPlans(analysis) {
    const target = $("#plan-cards");
    if (!target) {
      return;
    }
    const payload = analysis.plans || GS().comparePlans(analysis.rows || [], null, (analysis.tariff || {}).gst);
    const plans = payload.plans || [];
    if (!plans.length) {
      target.innerHTML = "";
      return;
    }
    target.innerHTML = plans.map((plan) => {
      const winner = Boolean(plan.winner);
      const delta = plan.delta_vs_cheapest ?? plan.deltaVsCheapest ?? 0;
      return `
        <article class="plan-card${winner ? " winner" : ""}">
          <span class="plan-kicker">${winner ? "Lowest on this usage" : "Named plan"}</span>
          <span class="plan-name">${escapeHtml(plan.name)}</span>
          <span class="plan-bill">${escapeHtml(GS().formatMoney(plan.bill))}</span>
          <span class="plan-delta">${winner ? "Cheapest plate for this tape" : `${escapeHtml(GS().formatMoney(delta))} vs cheapest`}</span>
          ${winner ? '<span class="plan-badge">Winner</span>' : ""}
          ${(plan.notes || []).length ? `<details class="plan-notes"><summary>${escapeHtml(String(plan.notes.length))} note${plan.notes.length === 1 ? "" : "s"} on how this plan was read</summary><ul>${plan.notes.map((note) => `<li>${escapeHtml(note)}</li>`).join("")}</ul></details>` : ""}
        </article>
      `;
    }).join("");
  }

  function renderCompare(comparison) {
    const target = $("#compare-metrics");
    if (!target) {
      return;
    }
    if (!comparison) {
      target.hidden = true;
      target.innerHTML = "";
      return;
    }
    target.hidden = false;
    const signedKwh = `${comparison.deltaKwh > 0 ? "+" : ""}${GS().formatNumber(comparison.deltaKwh)} kWh`;
    const signedBill = `${comparison.deltaBill > 0 ? "+" : ""}${GS().formatMoney(comparison.deltaBill)}`;
    target.innerHTML = [
      deltaMetric("Δ grid import", comparison.deltaKwh, signedKwh),
      deltaMetric("Δ tariff bill", comparison.deltaBill, signedBill),
      metric("Shared days", GS().formatNumber(comparison.sharedDays, 0)),
      deltaMetric("Shared-day Δ kWh", comparison.sharedDeltaKwh, `${comparison.sharedDeltaKwh > 0 ? "+" : ""}${GS().formatNumber(comparison.sharedDeltaKwh)} kWh`)
    ].join("");
  }

  function renderCompareMonthly(comparison) {
    const target = $("#compare-monthly");
    if (!target) {
      return;
    }
    const rows = comparison && (comparison.monthly_delta || comparison.monthlyDelta);
    if (!comparison || !rows || !rows.length) {
      target.hidden = true;
      target.innerHTML = "";
      return;
    }
    target.hidden = false;
    const host = document.createElement("div");
    renderTable(host, rows, [
      { key: "month", label: "Month", format: (value) => value },
      {
        key: "delta_kwh",
        label: "Δ kWh",
        format: (value, row) => {
          const delta = value ?? row.deltaKwh;
          return `${delta > 0 ? "+" : ""}${GS().formatNumber(delta)} kWh`;
        }
      },
      {
        key: "delta_bill",
        label: "Δ bill",
        format: (value, row) => {
          const delta = value ?? row.deltaBill;
          return `${delta > 0 ? "+" : ""}${GS().formatMoney(delta)}`;
        }
      }
    ]);
    target.innerHTML = `<h3>Compare by month</h3>${host.innerHTML}`;
  }

  function emptyChart(message) {
    return `<div class="chart-empty">${escapeHtml(message)}</div>`;
  }

  function svgFrame(width, height, content, label) {
    return `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHtml(label || "Generated energy chart")}">
      <style>text{font-family:"IBM Plex Sans",system-ui,sans-serif}</style>
      ${content}
    </svg>`;
  }

  function drawMonthlyChart(monthly) {
    if (monthly.length === 0) {
      return emptyChart("No monthly data.");
    }

    const width = 760;
    const height = 310;
    const pad = { top: 28, right: 24, bottom: 54, left: 58 };
    const maxValue = Math.max(...monthly.map((item) => Math.max(item.grid, item.solar)), 1);
    const xStep = monthly.length === 1 ? 0 : (width - pad.left - pad.right) / (monthly.length - 1);
    const y = (value) => height - pad.bottom - (value / maxValue) * (height - pad.top - pad.bottom);
    const x = (index) => pad.left + xStep * index;
    const gridPoints = monthly.map((item, index) => `${x(index)},${y(item.grid)}`).join(" ");
    const solarPoints = monthly.map((item, index) => `${x(index)},${y(item.solar)}`).join(" ");
    const labels = monthly.map((item, index) => {
      const lx = x(index);
      return `<text x="${lx}" y="${height - 22}" text-anchor="middle" font-size="12" fill="${colors.muted}">${escapeHtml(item.key)}</text>`;
    }).join("");
    const guides = [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
      const gy = pad.top + ratio * (height - pad.top - pad.bottom);
      return `<line x1="${pad.left}" x2="${width - pad.right}" y1="${gy}" y2="${gy}" stroke="${colors.line}" stroke-width="1" />`;
    }).join("");

    const lastX = x(monthly.length - 1);
    const baseY = height - pad.bottom;
    const gridArea = `M ${x(0)} ${baseY} L ${gridPoints} L ${lastX} ${baseY} Z`;
    const solarArea = `M ${x(0)} ${baseY} L ${solarPoints} L ${lastX} ${baseY} Z`;
    return svgFrame(width, height, `
      <defs>
        <linearGradient id="gs-grid-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="${colors.cyan}" stop-opacity="0.35"/>
          <stop offset="100%" stop-color="${colors.cyan}" stop-opacity="0"/>
        </linearGradient>
        <linearGradient id="gs-solar-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="${colors.phosphor}" stop-opacity="0.28"/>
          <stop offset="100%" stop-color="${colors.phosphor}" stop-opacity="0"/>
        </linearGradient>
      </defs>
      ${guides}
      <path d="${gridArea}" fill="url(#gs-grid-fill)" />
      <path d="${solarArea}" fill="url(#gs-solar-fill)" />
      <polyline points="${gridPoints}" fill="none" stroke="${colors.cyan}" stroke-width="7" stroke-opacity="0.22" stroke-linecap="round" stroke-linejoin="round" />
      <polyline points="${gridPoints}" fill="none" stroke="${colors.cyan}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
      <polyline points="${solarPoints}" fill="none" stroke="${colors.phosphor}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" />
      ${monthly.map((item, index) => `<circle cx="${x(index)}" cy="${y(item.grid)}" r="4.5" fill="${colors.cyan}" />`).join("")}
      ${monthly.map((item, index) => `<circle cx="${x(index)}" cy="${y(item.solar)}" r="4.5" fill="${colors.phosphor}" />`).join("")}
      ${labels}
      <text x="${pad.left}" y="18" font-size="13" fill="${colors.cyan}" font-weight="700">Grid import</text>
      <text x="${pad.left + 110}" y="18" font-size="13" fill="${colors.phosphor}" font-weight="700">Solar export</text>
    `);
  }

  function drawDailyChart(daily, anomalies) {
    if (!daily || daily.length === 0) {
      return emptyChart("No daily data.");
    }
    const flags = anomalies || [];
    const width = 760;
    const height = 300;
    const pad = { top: 24, right: 20, bottom: 46, left: 54 };
    const plotWidth = width - pad.left - pad.right;
    const plotHeight = height - pad.top - pad.bottom;
    const count = daily.length;
    const maxValue = Math.max(
      1,
      ...daily.map((item) => Math.max(Number(item.grid) || 0, Number(item.solar) || 0)),
      ...flags.map((item) => Number(item.grid) || 0)
    );
    const x = (index) => (count === 1 ? pad.left + plotWidth / 2 : pad.left + (plotWidth * index) / (count - 1));
    const y = (value) => pad.top + plotHeight - (Math.max(0, value) / maxValue) * plotHeight;
    const baseY = pad.top + plotHeight;
    const gridPoints = daily.map((item, index) => `${x(index).toFixed(1)},${y(item.grid).toFixed(1)}`).join(" ");
    const solarPoints = daily.map((item, index) => `${x(index).toFixed(1)},${y(item.solar).toFixed(1)}`).join(" ");
    const hasSolar = daily.some((item) => (Number(item.solar) || 0) > 0);
    const area = count > 1 ? `<path d="M ${x(0).toFixed(1)} ${baseY} L ${gridPoints} L ${x(count - 1).toFixed(1)} ${baseY} Z" fill="url(#gs-daily-fill)" />` : "";
    const guides = [0, 0.5, 1].map((ratio) => {
      const gy = pad.top + ratio * plotHeight;
      const value = maxValue * (1 - ratio);
      return `<line x1="${pad.left}" x2="${width - pad.right}" y1="${gy}" y2="${gy}" stroke="${colors.line}" stroke-width="1" />
        <text x="${pad.left - 8}" y="${gy + 4}" text-anchor="end" font-size="11" fill="${colors.muted}">${escapeHtml(GS().formatNumber(value, 0))}</text>`;
    }).join("");

    const monthStarts = [];
    daily.forEach((item, index) => {
      const month = String(item.day).slice(0, 7);
      if (!monthStarts.length || monthStarts[monthStarts.length - 1].month !== month) {
        monthStarts.push({ month, index });
      }
    });
    const spansYears = new Set(monthStarts.map((item) => item.month.slice(0, 4))).size > 1;
    const step = Math.max(1, Math.ceil(monthStarts.length / 12));
    const ticks = monthStarts.filter((_, position) => position % step === 0).map((item) => {
      const monthIndex = Number(item.month.slice(5, 7)) - 1;
      const label = `${MONTH_NAMES[monthIndex] || item.month}${spansYears ? ` ${item.month.slice(2, 4)}` : ""}`;
      return `<line x1="${x(item.index).toFixed(1)}" x2="${x(item.index).toFixed(1)}" y1="${baseY}" y2="${baseY + 5}" stroke="${colors.line}" />
        <text x="${x(item.index).toFixed(1)}" y="${height - 18}" text-anchor="middle" font-size="11" fill="${colors.muted}">${escapeHtml(label)}</text>`;
    }).join("");

    const dayIndex = new Map(daily.map((item, index) => [item.day, index]));
    const dots = flags.map((item) => {
      const index = dayIndex.get(item.day);
      if (index === undefined) {
        return "";
      }
      const kind = item.anomaly_type || item.anomalyType;
      const fill = kind === "high_spike" ? colors.ember : colors.cyan;
      const z = item.z_score ?? item.zScore;
      const baseline = item.baseline_kwh ?? item.baselineKwh;
      const score = z === null || z === undefined
        ? `${GS().formatNumber(item.pct_of_average ?? item.pctOfAverage)}% of baseline`
        : `z ${GS().formatNumber(z)}`;
      const title = `${item.household} · ${item.day} · ${GS().formatNumber(item.grid)} kWh vs ${GS().formatNumber(baseline)} kWh baseline · ${score}`;
      return `<circle cx="${x(index).toFixed(1)}" cy="${y(item.grid).toFixed(1)}" r="5.5" fill="${fill}" stroke="${colors.ink}" stroke-opacity="0.5" stroke-width="1"><title>${escapeHtml(title)}</title></circle>`;
    }).join("");

    const label = `Daily grid import over ${count} day${count === 1 ? "" : "s"}${hasSolar ? " with solar export" : ""}; ${flags.length} unusual day${flags.length === 1 ? "" : "s"} marked.`;
    return svgFrame(width, height, `
      <defs>
        <linearGradient id="gs-daily-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="${colors.cyan}" stop-opacity="0.32"/>
          <stop offset="100%" stop-color="${colors.cyan}" stop-opacity="0"/>
        </linearGradient>
      </defs>
      ${guides}
      ${area}
      ${hasSolar ? `<polyline points="${solarPoints}" fill="none" stroke="${colors.phosphor}" stroke-width="1.2" stroke-opacity="0.55" stroke-linejoin="round" />` : ""}
      <polyline points="${gridPoints}" fill="none" stroke="${colors.cyan}" stroke-width="1.8" stroke-linejoin="round" />
      ${count === 1 ? `<circle cx="${x(0)}" cy="${y(daily[0].grid)}" r="4" fill="${colors.cyan}" />` : ""}
      ${dots}
      ${ticks}
      <text x="${pad.left}" y="14" font-size="11" fill="${colors.cyan}">Grid import kWh</text>
      ${hasSolar ? `<text x="${pad.left + 120}" y="14" font-size="11" fill="${colors.phosphor}">Solar export kWh</text>` : ""}
    `, label);
  }

  function drawLoadMix(groups) {
    if (groups.length === 0) {
      return emptyChart("No grouped data.");
    }

    const width = 760;
    const rowHeight = 44;
    const height = 76 + groups.length * rowHeight;
    const labelWidth = 138;
    const barWidth = width - labelWidth - 42;
    const maxTotal = Math.max(...groups.map((group) => group.peak + group.shoulder + group.offpeak + group.solar), 1);
    const palette = [colors.red, colors.amber, colors.blue, colors.green];
    const rows = groups.slice(0, 8).map((group, index) => {
      const y = 52 + index * rowHeight;
      const values = [group.peak, group.shoulder, group.offpeak, group.solar];
      let offset = labelWidth;
      const rects = values.map((value, valueIndex) => {
        const widthValue = (value / maxTotal) * barWidth;
        const rect = `<rect x="${offset}" y="${y}" width="${Math.max(widthValue, 0)}" height="20" rx="4" fill="${palette[valueIndex]}" />`;
        offset += widthValue;
        return rect;
      }).join("");
      return `
        <text x="0" y="${y + 15}" font-size="13" fill="currentColor">${escapeHtml(group.key)}</text>
        ${rects}
      `;
    }).join("");

    return svgFrame(width, height, `
      <text x="${labelWidth}" y="20" font-size="13" fill="${colors.red}" font-weight="700">Peak</text>
      <text x="${labelWidth + 58}" y="20" font-size="13" fill="${colors.amber}" font-weight="700">Shoulder</text>
      <text x="${labelWidth + 142}" y="20" font-size="13" fill="${colors.blue}" font-weight="700">Off-peak</text>
      <text x="${labelWidth + 230}" y="20" font-size="13" fill="${colors.green}" font-weight="700">Solar export</text>
      ${rows}
    `);
  }

  function drawAnomalyChart(anomalies) {
    if (anomalies.length === 0) {
      return emptyChart("No unusual usage days detected.");
    }

    const width = 760;
    const height = 310;
    const pad = { top: 30, right: 18, bottom: 72, left: 58 };
    const maxValue = Math.max(...anomalies.map((item) => item.grid), 1);
    const gap = 10;
    const visible = anomalies.slice(0, 10);
    const barWidth = Math.min(72, Math.max(12, (width - pad.left - pad.right - gap * (visible.length - 1)) / visible.length));
    const bars = visible.map((item, index) => {
      const x = pad.left + index * (barWidth + gap);
      const barHeight = (item.grid / maxValue) * (height - pad.top - pad.bottom);
      const y = height - pad.bottom - barHeight;
      const kind = item.anomalyType || item.anomaly_type;
      const fill = kind === "high_spike" ? colors.red : colors.blue;
      return `
        <rect x="${x}" y="${y}" width="${barWidth}" height="${barHeight}" rx="4" fill="${fill}" />
        <text x="${x + barWidth / 2}" y="${height - 48}" text-anchor="middle" font-size="11" fill="${colors.muted}">${escapeHtml(item.day)}</text>
        <text x="${x + barWidth / 2}" y="${height - 28}" text-anchor="middle" font-size="11" fill="${colors.muted}">${escapeHtml(kind)}</text>
      `;
    }).join("");

    return svgFrame(width, height, bars);
  }

  function drawCostChart(monthly) {
    if (monthly.length === 0) {
      return emptyChart("No monthly data.");
    }

    const width = 760;
    const height = 310;
    const pad = { top: 30, right: 18, bottom: 54, left: 58 };
    const maxValue = Math.max(...monthly.map((item) => Math.abs(item.tariffBill || item.tariff_bill || 0)), 1);
    const gap = 12;
    const barWidth = Math.max(14, (width - pad.left - pad.right - gap * (monthly.length - 1)) / monthly.length);
    const bars = monthly.map((item, index) => {
      const x = pad.left + index * (barWidth + gap);
      const value = item.tariffBill || item.tariff_bill || 0;
      const barHeight = (Math.abs(value) / maxValue) * (height - pad.top - pad.bottom);
      const y = height - pad.bottom - barHeight;
      return `
        <rect x="${x}" y="${y}" width="${barWidth}" height="${barHeight}" rx="7" fill="${colors.copper}" />
        <text x="${x + barWidth / 2}" y="${height - 22}" text-anchor="middle" font-size="12" fill="${colors.muted}">${escapeHtml(item.key)}</text>
      `;
    }).join("");
    const guides = [0, 0.25, 0.5, 0.75, 1].map((ratio) => {
      const gy = pad.top + ratio * (height - pad.top - pad.bottom);
      return `<line x1="${pad.left}" x2="${width - pad.right}" y1="${gy}" y2="${gy}" stroke="${colors.line}" stroke-width="1" />`;
    }).join("");

    return svgFrame(width, height, `${guides}${bars}`);
  }

  function mixColor(t) {
    const clamp = Math.max(0, Math.min(1, t));
    const day = document.body.classList.contains("theme-day");
    const from = day ? [239, 228, 204] : [28, 34, 22];
    const mid = [212, 160, 90];
    const to = [227, 93, 42];
    const mix = (a, b, u) => a.map((value, index) => Math.round(value + (b[index] - value) * u));
    const rgb = clamp < 0.55 ? mix(from, mid, clamp / 0.55) : mix(mid, to, (clamp - 0.55) / 0.45);
    return `rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`;
  }

  function drawHeatmap(heatmap) {
    if (!heatmap || !heatmap.buckets.length) {
      return emptyChart("No heatmap data.");
    }

    const monthNames = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const shortBucket = (bucket) => {
      const text = String(bucket);
      const match = text.match(/^(\d{4})-(\d{2})$/);
      if (match) {
        return monthNames[Number(match[2]) - 1] || text;
      }
      return text;
    };
    const cellW = heatmap.axis === "hour" ? 32 : 54;
    const cellH = 30;
    const left = 52;
    const top = 36;
    const width = Math.max(760, left + heatmap.buckets.length * cellW + 24);
    const height = top + heatmap.weekdays.length * cellH + 36;
    const maxGrid = heatmap.maxGrid || heatmap.max_grid || 1;

    const header = heatmap.buckets.map((bucket, index) => (
      `<text x="${left + index * cellW + cellW / 2}" y="20" text-anchor="middle" font-size="11" fill="${colors.muted}">${escapeHtml(shortBucket(bucket))}</text>`
    )).join("");

    const body = heatmap.weekdays.map((weekday, rowIndex) => {
      const label = `<text x="4" y="${top + rowIndex * cellH + 18}" font-size="12" fill="currentColor">${escapeHtml(weekday)}</text>`;
      const cells = heatmap.buckets.map((bucket, colIndex) => {
        const cell = heatmap.cells.find((item) => item.weekday === weekday && item.bucket === bucket);
        const grid = cell ? cell.grid : 0;
        const fill = grid <= 0 ? "rgba(163, 155, 136, 0.16)" : mixColor(grid / maxGrid);
        return `<rect x="${left + colIndex * cellW + 2}" y="${top + rowIndex * cellH + 2}" width="${cellW - 4}" height="${cellH - 4}" rx="4" fill="${fill}"><title>${escapeHtml(weekday)} ${escapeHtml(String(bucket))}: ${GS().formatNumber(grid)} kWh</title></rect>`;
      }).join("");
      return label + cells;
    }).join("");

    return svgFrame(width, height, `${header}${body}`);
  }

  function makeInsights(analysis) {
    const monthly = analysis.monthly;
    const totals = analysis.totals;
    if (!monthly.length) {
      return ["No dated rows to summarise."];
    }
    const highest = monthly.reduce((best, item) => (item.grid > best.grid ? item : best), monthly[0]);
    const lowest = monthly.reduce((best, item) => (item.grid < best.grid ? item : best), monthly[0]);
    const solarOffset = totals.consumed > 0 ? (totals.solar / totals.consumed) * 100 : 0;
    const peakShare = totals.consumed > 0 ? (totals.peak / totals.consumed) * 100 : 0;
    const tariffBill = totals.tariffBill ?? totals.tariff_bill;
    const cheapest = analysis.plans && analysis.plans.cheapest;
    const billInsight = totals.bill === null
      ? `No bill column was supplied. Tariff bill is ${GS().formatMoney(tariffBill)}.`
      : `Estimated CSV spend is ${GS().formatMoney(totals.bill)}. Tariff bill is ${GS().formatMoney(tariffBill)}.`;

    // NEM12 meters record import and export, not total household consumption.
    const base = analysis.source && analysis.source.format === "nem12" ? "grid import" : "recorded consumption";
    const insights = [
      `Highest grid import month: ${highest.key} at ${GS().formatNumber(highest.grid)} kWh.`,
      `Lowest grid import month: ${lowest.key} at ${GS().formatNumber(lowest.grid)} kWh.`,
      `Solar exports equal ${GS().formatNumber(solarOffset)}% of ${base}.`,
      `Peak usage is ${GS().formatNumber(peakShare)}% of ${base}.`,
      billInsight
    ];
    if (cheapest) {
      insights.push(`Cheapest named plan on this usage: ${cheapest}.`);
    }
    const flags = analysis.anomalies || [];
    if (flags.length) {
      const top = flags[0];
      insights.push(`${flags.length} unusual day${flags.length === 1 ? "" : "s"}; the largest is ${top.household} on ${top.day} at ${GS().formatNumber(top.grid)} kWh against a ${GS().formatNumber(top.baseline_kwh ?? top.baselineKwh)} kWh baseline.`);
    }
    return insights;
  }

  function renderInsights(analysis) {
    const target = $("#personal-insights");
    if (!target) {
      return;
    }
    target.innerHTML = makeInsights(analysis)
      .map((item) => `<li>${escapeHtml(item)}</li>`)
      .join("");
  }

  function renderTable(container, rows, columns) {
    if (!container) {
      return;
    }
    if (rows.length === 0) {
      container.innerHTML = "";
      return;
    }

    const header = columns.map((column) => `<th>${escapeHtml(column.label)}</th>`).join("");
    const body = rows.map((row) => {
      const cells = columns.map((column) => `<td>${escapeHtml(column.format(row[column.key], row))}</td>`).join("");
      return `<tr>${cells}</tr>`;
    }).join("");

    container.innerHTML = `<div class="table-wrap"><table><thead><tr>${header}</tr></thead><tbody>${body}</tbody></table></div>`;
  }

  function renderRecommendations(recommendations) {
    const container = $("#recommendation-list");
    if (!container) {
      return;
    }

    if (recommendations.length === 0) {
      container.innerHTML = "<li>No major savings opportunities were flagged for this dataset.</li>";
      return;
    }

    container.innerHTML = recommendations.map((item) => {
      const saving = item.saving_aud ?? item.savingAud;
      const savingHtml = Number.isFinite(saving)
        ? `<span class="saving">${escapeHtml(GS().formatMoney(saving))}</span>`
        : "";
      return `
      <li>
        <strong>${escapeHtml(item.opportunity)}</strong>
        ${escapeHtml(item.detail)}
        ${savingHtml}
        <span class="impact impact-${escapeHtml(item.impact)}">${escapeHtml(item.impact)} impact</span>
      </li>
    `;
    }).join("");
  }

  function renderTables(analysis) {
    renderTable($("#monthly-table"), analysis.monthly, [
      { key: "key", label: "Month", format: (value) => value },
      { key: "grid", label: "Grid import", format: (value) => `${GS().formatNumber(value)} kWh` },
      { key: "solar", label: "Solar export", format: (value) => `${GS().formatNumber(value)} kWh` },
      { key: "consumed", label: "Consumed", format: (value) => `${GS().formatNumber(value)} kWh` },
      { key: "bill", label: "CSV cost", format: (value) => GS().formatMoney(value) },
      { key: "tariffBill", label: "Tariff bill", format: (value, row) => GS().formatMoney(value ?? row.tariff_bill) },
      {
        key: "mom_grid",
        label: "MoM grid",
        format: (value, row) => {
          const delta = value ?? row.momGrid;
          if (delta === null || delta === undefined) {
            return "—";
          }
          return `${delta > 0 ? "+" : ""}${GS().formatNumber(delta)} kWh`;
        }
      },
      {
        key: "mom_bill",
        label: "MoM bill",
        format: (value, row) => {
          const delta = value ?? row.momBill;
          if (delta === null || delta === undefined) {
            return "—";
          }
          return `${delta > 0 ? "+" : ""}${GS().formatMoney(delta)}`;
        }
      }
    ]);

    renderTable($("#group-table"), analysis.groups, [
      { key: "key", label: "Group", format: (value) => value },
      { key: "records", label: "Records", format: (value) => GS().formatNumber(value, 0) },
      { key: "households", label: "Households", format: (value) => GS().formatNumber(value, 0) },
      { key: "grid", label: "Grid import", format: (value) => `${GS().formatNumber(value)} kWh` },
      { key: "solar", label: "Solar export", format: (value) => `${GS().formatNumber(value)} kWh` },
      {
        key: "kwh_per_household",
        label: "kWh / household",
        format: (value, row) => {
          const per = value ?? row.kwhPerHousehold;
          if (per === null || per === undefined) {
            return "—";
          }
          return `${GS().formatNumber(per)} kWh`;
        }
      }
    ]);

    renderTable($("#anomaly-table"), analysis.anomalies, [
      { key: "day", label: "Day", format: (value) => value },
      { key: "household", label: "Household", format: (value) => value || "—" },
      { key: "grid", label: "Grid import", format: (value) => `${GS().formatNumber(value)} kWh` },
      { key: "baselineKwh", label: "Baseline", format: (value, row) => `${GS().formatNumber(value ?? row.baseline_kwh)} kWh` },
      { key: "pctOfAverage", label: "% of baseline", format: (value, row) => `${GS().formatNumber(value ?? row.pct_of_average)}%` },
      {
        key: "z_score",
        label: "z",
        format: (value, row) => {
          const z = value ?? row.zScore;
          return z === null || z === undefined ? "—" : GS().formatNumber(z);
        }
      },
      { key: "method", label: "Method", format: (value, row) => (value === "mad" ? "median/MAD" : `ratio (${row.baseline || "household"})`) },
      { key: "anomalyType", label: "Type", format: (value, row) => (value || row.anomaly_type) === "high_spike" ? "high spike" : "low dip" }
    ]);
  }

  function syncHouseholdFilter(allRows) {
    const wrap = $("#household-filter-wrap");
    const select = $("#household-filter");
    if (!wrap || !select) {
      return;
    }
    const households = GS().householdsOf(allRows);
    if (households.length <= 1) {
      wrap.hidden = true;
      state.household = "all";
      return;
    }
    wrap.hidden = false;
    const current = state.household;
    const options = ["<option value=\"all\">All households</option>"]
      .concat(households.map((id) => `<option value="${escapeHtml(id)}">${escapeHtml(id)}</option>`));
    select.innerHTML = options.join("");
    select.value = households.includes(current) ? current : "all";
    state.household = select.value;
  }

  function downloadText(filename, text, mime) {
    const blob = new Blob([text], { type: mime });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    URL.revokeObjectURL(url);
  }

  function exportAnalysis() {
    flushRefresh();
    if (!state.latestAnalysis) {
      return;
    }
    const payload = {
      generatedAt: new Date().toISOString(),
      household: state.household,
      tariff: state.latestAnalysis.tariff,
      totals: state.latestAnalysis.totals,
      monthly: state.latestAnalysis.monthly,
      groups: state.latestAnalysis.groups,
      anomalies: state.latestAnalysis.anomalies,
      recommendations: state.latestAnalysis.recommendations,
      heatmap: state.latestAnalysis.heatmap,
      plans: state.latestAnalysis.plans,
      coverage: state.latestAnalysis.coverage,
      tou_applied: state.latestAnalysis.tou_applied ?? state.latestAnalysis.touApplied,
      tou_note: state.latestAnalysis.tou_note ?? state.latestAnalysis.touNote,
      weekend: state.latestAnalysis.weekend,
      quality: state.latestAnalysis.quality,
      what_if: state.latestAnalysis.what_if ?? state.latestAnalysis.whatIf,
      what_if_solar: state.latestAnalysis.what_if_solar ?? state.latestAnalysis.whatIfSolar,
      what_if_battery: GS().whatIfBattery(state.latestAnalysis.rows || [], readTariff(), readBattery().capacity_kwh, readBattery().efficiency, readBattery().cost_aud),
      what_if_ev: state.latestAnalysis.what_if_ev,
      demand: state.latestAnalysis.demand,
      emissions: state.latestAnalysis.emissions,
      tariff_fit: state.latestAnalysis.tariff_fit,
      daily: state.latestAnalysis.daily,
      source: { ...(state.meta || {}), ...(state.latestAnalysis.source || {}) },
      version: GS().VERSION
    };
    downloadText("energy-analysis.json", JSON.stringify(payload, null, 2), "application/json");
  }

  function exportCsv() {
    flushRefresh();
    if (!state.latestAnalysis) {
      return;
    }
    const table = GS().analysisTable(state.latestAnalysis);
    const suffix = state.household === "all" ? "" : `-${state.household}`;
    downloadText(`energy-analysis${suffix}.csv`, GS().tableToCsv(table), "text/csv");
  }

  function copySummary() {
    flushRefresh();
    if (!state.latestAnalysis) {
      return;
    }
    const totals = state.latestAnalysis.totals || {};
    const plans = ((state.latestAnalysis.plans || {}).plans) || [];
    const winner = plans.find((plan) => plan.winner);
    const lines = [
      `GridScope bill for ${state.label || "this CSV"}`,
      `Tariff bill: ${GS().formatMoney(totals.tariffBill ?? totals.tariff_bill)}`,
      `Cost per kWh: ${GS().formatMoney(totals.cost_per_kwh ?? totals.costPerKwh)}`,
      `Grid import: ${GS().formatNumber(totals.grid)} kWh across ${GS().formatNumber(totals.days, 0)} days`,
      winner ? `Cheapest plan: ${winner.name} at ${GS().formatMoney(winner.bill)}` : "",
      (() => {
        const plansInfo = state.latestAnalysis.plans || {};
        const saving = plansInfo.switch_saving ?? 0;
        return saving > 0.005 ? `Switching saves: ${GS().formatMoney(saving)}` : "";
      })(),
      (() => {
        const battery = readBattery();
        if (battery.capacity_kwh <= 0) {
          return "";
        }
        const result = GS().whatIfBattery(state.latestAnalysis.rows || [], readTariff(), battery.capacity_kwh, battery.efficiency, battery.cost_aud);
        if ((result.saving_aud ?? 0) <= 0.005) {
          return "";
        }
        const payback = result.payback_years === null ? "" : `, payback ${GS().formatNumber(result.payback_years)} yr`;
        return `${GS().formatNumber(battery.capacity_kwh)} kWh battery: ${GS().formatMoney(result.annual_saving_aud)}/yr${payback}`;
      })(),
      (() => {
        const ev = state.latestAnalysis.what_if_ev;
        if (!ev || !ev.best_mode) {
          return "";
        }
        const best = ev.modes[ev.best_mode];
        return `EV (${GS().formatNumber(ev.km_per_year, 0)} km/yr): cheapest charging ${ev.best_mode}, +${GS().formatMoney(best.annual_aud)}/yr`;
      })(),
      (() => {
        const footprint = state.latestAnalysis.emissions;
        return footprint ? `Grid emissions: ${GS().formatNumber(footprint.annual_grid_t, 2)} t CO2-e/yr (${footprint.state})` : "";
      })()
    ].filter(Boolean);
    const text = lines.join("\n");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        () => setStatus("ok", "Copied a short bill summary."),
        () => setStatus("error", "Could not copy — select the numbers instead.")
      );
      return;
    }
    setStatus("error", "Clipboard is not available in this browser.");
  }

  function applyTheme(theme) {
    const isDay = theme === "light";
    document.body.classList.toggle("theme-day", isDay);
    document.body.classList.toggle("theme-dark", !isDay);
    document.querySelectorAll("[data-theme-toggle]").forEach((toggle) => {
      toggle.setAttribute("aria-pressed", String(isDay));
      toggle.textContent = isDay ? "Night grid" : "Daylight";
    });
    try {
      localStorage.setItem("gridscope-theme", theme);
    } catch (error) {
      // Private windows can refuse storage; the theme still applies.
    }
    syncColors();
    if (state.latestAnalysis) {
      refreshView();
    }
  }

  function setStatus(tone, message) {
    const status = $("#upload-status");
    if (!status) {
      return;
    }
    status.dataset.tone = tone;
    status.textContent = message;
  }

  function refreshView() {
    if (!state.primaryRows) {
      return;
    }
    const analysis = GS().getAnalysis(currentRows(), readTariff(), "all", readTou(), readDedupe(), analysisOptions());
    state.latestAnalysis = analysis;
    const results = $("#personal-results");
    if (results) {
      results.hidden = false;
    }
    document.body.classList.add("has-results");
    renderHero(analysis);
    renderSourceBadge(analysis);
    updatePeakShift(analysis);
    updateSolarShift(analysis);
    updateBattery(analysis);
    updateEv(analysis);
    renderPlans(analysis);
    renderPlanSwitch(analysis.plans);
    renderMetrics(analysis);
    renderWeekend(analysis.weekend);
    renderEmissions(analysis);
    renderDemand(analysis);
    renderTariffFit(analysis);
    const breakdown = $("#bill-breakdown");
    if (breakdown) {
      breakdown.innerHTML = drawBillBreakdown(analysis);
    }
    renderCoverage(analysis.coverage);
    renderQuality(analysis.quality);
    renderTouNote(analysis);
    renderInsights(analysis);
    const monthlyChart = $("#monthly-chart");
    const mixChart = $("#mix-chart");
    const costChart = $("#cost-chart");
    const anomalyChart = $("#anomaly-chart");
    const heatmapChart = $("#heatmap-chart");
    const heatmapNote = $("#heatmap-note");
    const dailyChart = $("#daily-chart");
    if (dailyChart) {
      dailyChart.innerHTML = drawDailyChart(analysis.daily, analysis.anomalies);
    }
    const dailyNote = $("#daily-note");
    if (dailyNote) {
      dailyNote.textContent = (analysis.totals.households || 0) > 1
        ? "Total grid import per day across households, with solar export. Dots mark unusual household-days at that household's own kWh."
        : "Grid import per day with solar export. Dots mark unusual days.";
    }
    if (monthlyChart) {
      monthlyChart.innerHTML = drawMonthlyChart(analysis.monthly);
    }
    if (mixChart) {
      mixChart.innerHTML = drawLoadMix(analysis.groups);
    }
    if (costChart) {
      costChart.innerHTML = drawCostChart(analysis.monthly);
    }
    if (anomalyChart) {
      anomalyChart.innerHTML = drawAnomalyChart(analysis.anomalies);
    }
    if (heatmapChart) {
      heatmapChart.innerHTML = drawHeatmap(analysis.heatmap);
    }
    if (heatmapNote) {
      heatmapNote.textContent = analysis.heatmap.axis === "hour"
        ? (analysis.source && analysis.source.format === "nem12"
          ? "Grid import by weekday and hour of day, from NEM12 intervals (market time, AEST)."
          : "Grid import by weekday and hour of day.")
        : "Grid import by weekday and month.";
    }
    renderTables(analysis);
    renderRecommendations(analysis.recommendations);

    const compareRows = currentCompareRows();
    if (compareRows) {
      try {
        let left = readTou() ? GS().applyTou(currentRows()) : currentRows();
        let right = readTou() ? GS().applyTou(compareRows) : compareRows;
        if (readDedupe()) {
          left = GS().dedupeRows(left);
          right = GS().dedupeRows(right);
        }
        const comparison = GS().compareDatasets(left, right, readTariff());
        renderCompare(comparison);
        renderCompareMonthly(comparison);
      } catch (error) {
        renderCompare(null);
        renderCompareMonthly(null);
        setStatus("error", error.message);
      }
    } else {
      renderCompare(null);
      renderCompareMonthly(null);
    }

    ["export-analysis", "export-csv", "copy-summary", "print-bill", "share-scenario"].forEach((id) => {
      const button = document.getElementById(id);
      if (button) {
        button.disabled = false;
      }
    });
  }

  function handlePrimaryText(text, label) {
    try {
      const parsed = parseDetails(text);
      const rows = parsed.rows;
      state.meta = parsed.meta;
      state.primaryText = text;
      state.primaryRows = rows;
      state.label = label;
      state.household = "all";
      syncHouseholdFilter(rows);
      const what = parsed.meta && parsed.meta.format === "nem12"
        ? `${GS().formatNumber(rows.length, 0)} hourly readings from NEM12 intervals`
        : `${GS().formatNumber(rows.length, 0)} records`;
      setStatus("ok", `${label}: ${what} analysed.`);
      refreshView();
    } catch (error) {
      const results = $("#personal-results");
      if (results) {
        results.hidden = true;
      }
      setStatus("error", error.message);
    }
  }

  function handleCompareText(text, label) {
    try {
      if (!state.primaryRows) {
        setStatus("error", "Load a primary CSV before comparing.");
        return;
      }
      state.compareText = text;
      const parsedCompare = parseDetails(text);
      state.compareRows = parsedCompare.rows;
      state.compareMeta = parsedCompare.meta;
      state.compareLabel = label;
      setStatus("ok", `${state.label} vs ${label}: compare ready.`);
      refreshView();
    } catch (error) {
      state.compareRows = null;
      state.compareText = "";
      renderCompare(null);
      renderCompareMonthly(null);
      setStatus("error", error.message);
    }
  }

  function reparseFromText() {
    if (!state.primaryText) {
      return;
    }
    try {
      const parsed = parseDetails(state.primaryText);
      state.primaryRows = parsed.rows;
      state.meta = parsed.meta;
      syncHouseholdFilter(state.primaryRows);
      if (state.compareText) {
        state.compareRows = parseText(state.compareText);
      }
      refreshView();
    } catch (error) {
      setStatus("error", error.message);
    }
  }

  function readFile(file, onText) {
    const reader = new FileReader();
    reader.onload = () => onText(String(reader.result || ""));
    reader.onerror = () => {
      setStatus("error", "The file could not be read.");
    };
    reader.readAsText(file);
  }

  function sampleHref() {
    const link = document.querySelector("#upload-studio .template-link");
    return link ? link.getAttribute("href") : "";
  }

  function getSampleText() {
    if (state.sampleText) {
      return Promise.resolve(state.sampleText);
    }
    const href = sampleHref();
    if (!href || window.location.protocol === "file:") {
      return Promise.resolve(sampleCsv);
    }
    return fetch(href)
      .then((response) => {
        if (!response.ok) {
          throw new Error("sample fetch failed");
        }
        return response.text();
      })
      .then((text) => {
        state.sampleText = text;
        return text;
      })
      .catch(() => sampleCsv);
  }

  function loadSampleCsv() {
    const ticket = beginLoad();
    setStatus("ok", "Loading the sample…");
    return getSampleText().then((text) => {
      if (isCurrentLoad(ticket)) {
        handlePrimaryText(text, "Sample data");
      }
    });
  }

  function loadNem12Sample(button) {
    const href = button.getAttribute("data-href") || "";
    if (!href || window.location.protocol === "file:") {
      setStatus("error", "The NEM12 sample can't be fetched from a file:// page. Choose data/sample_nem12.csv with Choose CSV, or use the live site.");
      return;
    }
    const ticket = beginLoad();
    setStatus("ok", "Loading the NEM12 sample…");
    fetch(href)
      .then((response) => {
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }
        return response.text();
      })
      .then((text) => {
        if (isCurrentLoad(ticket)) {
          handlePrimaryText(text, "NEM12 sample");
        }
      })
      .catch((error) => {
        if (isCurrentLoad(ticket)) {
          setStatus("error", `Could not load the NEM12 sample (${error.message}).`);
        }
      });
  }

  function scheduleRefresh() {
    // Rebilling a year of hourly NEM12 rows takes ~0.1 s; wait for a pause in typing.
    window.clearTimeout(state.refreshTimer);
    state.refreshTimer = window.setTimeout(() => {
      state.refreshTimer = null;
      refreshView();
    }, 150);
  }

  function flushRefresh() {
    // Export, copy and print must describe the tariff on screen, not the one
    // from before a still-pending debounced rebill.
    if (state.refreshTimer) {
      window.clearTimeout(state.refreshTimer);
      state.refreshTimer = null;
      refreshView();
    }
  }

  function init() {
    const input = $("#energy-csv");
    const sample = $("#load-sample");
    if (!input || !sample) {
      return;
    }

    let savedTheme = null;
    try {
      savedTheme = localStorage.getItem("gridscope-theme");
    } catch (error) {
      savedTheme = null;
    }
    applyTheme(savedTheme === "light" ? "light" : "dark");

    document.querySelectorAll("[data-theme-toggle]").forEach((toggle) => {
      toggle.addEventListener("click", () => {
        const nextTheme = document.body.classList.contains("theme-day") ? "dark" : "light";
        applyTheme(nextTheme);
      });
    });

    const clock = document.getElementById("grid-clock");
    if (clock) {
      const tick = () => {
        clock.textContent = new Date().toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
          hour12: false
        });
      };
      tick();
      window.setInterval(tick, 1000);
    }

    const exportButton = $("#export-analysis");
    if (exportButton) {
      exportButton.addEventListener("click", exportAnalysis);
    }
    const exportCsvButton = $("#export-csv");
    if (exportCsvButton) {
      exportCsvButton.addEventListener("click", exportCsv);
    }
    const copyButton = $("#copy-summary");
    if (copyButton) {
      copyButton.addEventListener("click", copySummary);
    }
    const printButton = $("#print-bill");
    if (printButton) {
      printButton.addEventListener("click", () => {
        flushRefresh();
        window.print();
      });
    }

    const dropRoot = document.getElementById("upload-studio") || document.body;
    ["dragenter", "dragover"].forEach((eventName) => {
      dropRoot.addEventListener(eventName, (event) => {
        event.preventDefault();
        dropRoot.classList.add("drop-active");
      });
    });
    dropRoot.addEventListener("dragleave", (event) => {
      if (!dropRoot.contains(event.relatedTarget)) {
        dropRoot.classList.remove("drop-active");
      }
    });
    dropRoot.addEventListener("drop", (event) => {
      event.preventDefault();
      dropRoot.classList.remove("drop-active");
      const files = Array.from((event.dataTransfer && event.dataTransfer.files) || []);
      if (files[0]) {
        const ticket = beginLoad();
        readFile(files[0], (text) => {
          if (isCurrentLoad(ticket)) {
            handlePrimaryText(text, files[0].name);
          }
        });
      }
      if (files[1]) {
        readFile(files[1], (text) => handleCompareText(text, files[1].name));
      }
    });

    input.addEventListener("change", () => {
      const file = input.files && input.files[0];
      if (!file) {
        return;
      }
      const ticket = beginLoad();
      readFile(file, (text) => {
        if (isCurrentLoad(ticket)) {
          handlePrimaryText(text, file.name);
        }
      });
    });

    sample.addEventListener("click", loadSampleCsv);
    const nem12Sample = $("#load-nem12-sample");
    if (nem12Sample) {
      nem12Sample.addEventListener("click", () => loadNem12Sample(nem12Sample));
    }

    const compareInput = $("#compare-csv");
    if (compareInput) {
      compareInput.addEventListener("change", () => {
        const file = compareInput.files && compareInput.files[0];
        if (!file) {
          return;
        }
        readFile(file, (text) => handleCompareText(text, file.name));
      });
    }

    const compareSample = $("#compare-sample");
    if (compareSample) {
      compareSample.addEventListener("click", () => {
        getSampleText().then((text) => handleCompareText(text, "Sample data"));
      });
    }

    const householdFilter = $("#household-filter");
    if (householdFilter) {
      householdFilter.addEventListener("change", () => {
        state.household = householdFilter.value || "all";
        refreshView();
      });
    }

    const dateOrder = $("#date-order");
    if (dateOrder) {
      dateOrder.addEventListener("change", reparseFromText);
    }

    const touToggle = $("#tou-toggle");
    if (touToggle) {
      touToggle.addEventListener("change", refreshView);
    }

    const controlledToggle = $("#controlled-toggle");
    if (controlledToggle) {
      controlledToggle.addEventListener("change", reparseFromText);
    }
    const plansFile = $("#plans-file");
    if (plansFile) {
      plansFile.addEventListener("change", () => {
        const file = plansFile.files && plansFile.files[0];
        if (file) {
          readFile(file, (text) => loadPlansText(text, file.name));
        }
      });
    }
    const samplePlans = $("#load-sample-plans");
    if (samplePlans) {
      samplePlans.addEventListener("click", () => loadSamplePlans(samplePlans));
    }
    const resetPlans = $("#reset-plans");
    if (resetPlans) {
      resetPlans.addEventListener("click", () => {
        setPlans(undefined, "");
        setStatus("ok", "Back to the three built-in plans.");
      });
    }
    const dedupeToggle = $("#dedupe-toggle");
    if (dedupeToggle) {
      dedupeToggle.addEventListener("change", refreshView);
    }

    ["tariff-peak", "tariff-shoulder", "tariff-offpeak", "tariff-export", "tariff-supply", "tariff-gst", "tariff-demand", "tariff-demand-start", "tariff-demand-end", "tariff-peak-start", "tariff-peak-end", "tariff-shoulder-start", "tariff-shoulder-end", "tariff-controlled", "tariff-controlled-supply"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) {
        el.addEventListener("input", scheduleRefresh);
      }
    });
    ["ev-km", "ev-consumption"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) {
        el.addEventListener("input", () => {
          if (state.latestAnalysis) {
            updateEv(state.latestAnalysis);
          }
        });
      }
    });
    const stateSelect = $("#emissions-state");
    if (stateSelect) {
      stateSelect.addEventListener("change", () => {
        if (state.latestAnalysis) {
          renderEmissions(state.latestAnalysis);
        }
      });
    }
    const weekendSelect = $("#tariff-weekend");
    if (weekendSelect) {
      weekendSelect.addEventListener("change", refreshView);
    }
    const applyFit = $("#apply-fit");
    if (applyFit) {
      applyFit.addEventListener("click", applyFittedTariff);
    }
    const shareButton = $("#share-scenario");
    if (shareButton) {
      shareButton.addEventListener("click", copyScenarioLink);
    }
    ["battery-capacity", "battery-cost"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) {
        el.addEventListener("input", () => {
          if (state.latestAnalysis) {
            updateBattery(state.latestAnalysis);
          }
        });
      }
    });

    const peakShift = $("#peak-shift");
    if (peakShift) {
      peakShift.addEventListener("input", () => {
        if (state.latestAnalysis) {
          updatePeakShift(state.latestAnalysis);
        }
      });
    }

    const solarShift = $("#solar-shift");
    if (solarShift) {
      solarShift.addEventListener("input", () => {
        if (state.latestAnalysis) {
          updateSolarShift(state.latestAnalysis);
        }
      });
    }

    const boot = window.GRIDSCOPE_BOOTSTRAP;
    if (boot && boot.date_order) {
      const orderEl = $("#date-order");
      if (orderEl) {
        orderEl.value = boot.date_order;
      }
    }
    if (boot && boot.tou) {
      const touEl = $("#tou-toggle");
      if (touEl) {
        touEl.checked = true;
      }
    }
    if (boot && boot.tariff) {
      applyTariffToForm(boot.tariff);
    }
    if (boot && Array.isArray(boot.plans) && boot.plans.length) {
      state.plans = boot.plans;
      const fromFile = boot.plans.some((plan) => plan.source === "cdr");
      if (fromFile) {
        setPlans(boot.plans, "the plans file given to the CLI");
      }
    }
    if (boot && boot.battery) {
      const capacityEl = $("#battery-capacity");
      const costEl = $("#battery-cost");
      if (capacityEl && Number.isFinite(Number(boot.battery.capacity_kwh)) && boot.battery.capacity_kwh !== null) {
        capacityEl.value = String(Math.min(20, Math.max(0, Number(boot.battery.capacity_kwh))));
      }
      if (costEl && boot.battery.cost_aud !== null && boot.battery.cost_aud !== undefined) {
        costEl.value = String(boot.battery.cost_aud);
      }
    }
    if (boot && boot.ev) {
      const kmEl = $("#ev-km");
      const consumptionEl = $("#ev-consumption");
      if (kmEl && boot.ev.km_per_year !== null && boot.ev.km_per_year !== undefined) {
        kmEl.value = String(Math.min(40000, Math.max(0, Number(boot.ev.km_per_year) || 0)));
      }
      if (consumptionEl && boot.ev.kwh_per_100km) {
        consumptionEl.value = String(boot.ev.kwh_per_100km);
      }
    }
    if (boot && boot.state) {
      const stateEl = $("#emissions-state");
      if (stateEl && Array.from(stateEl.options).some((option) => option.value === boot.state)) {
        stateEl.value = boot.state;
      }
    }
    applyScenarioHash();
    if (boot && boot.csv) {
      handlePrimaryText(boot.csv, boot.label || "Embedded data");
      if (boot.household && boot.household !== "all") {
        state.household = boot.household;
        syncHouseholdFilter(state.primaryRows || []);
        refreshView();
      }
    } else {
      const studio = document.getElementById("upload-studio");
      const wantSample = (studio && studio.dataset.autoload === "sample")
        || /(?:^|[?&])sample=1(?:&|$)/.test(window.location.search);
      if (wantSample) {
        loadSampleCsv();
      }
    }
  }

  document.addEventListener("DOMContentLoaded", init);
}());
