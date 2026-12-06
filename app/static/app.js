/* 市图书馆年报重编工作台 —— 原生 JS，无构建依赖 */
(function () {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  let state = null;
  let dismissedNote = false;
  const newGroupSelected = new Set();
  const newGroupExtra = [];

  /* ------------------------------------------------------------ 工具 */
  function esc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function toast(message, type) {
    const stack = $("#toast-stack");
    const el = document.createElement("div");
    el.className = "toast " + (type || "");
    el.textContent = message;
    stack.appendChild(el);
    const ttl = type === "err" ? 11000 : (type === "warn" ? 9000 : 4200);
    setTimeout(() => { el.style.opacity = "0"; el.style.transition = "opacity .3s"; setTimeout(() => el.remove(), 320); }, ttl);
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options);
    if (opts.body && !(opts.body instanceof FormData) && typeof opts.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, opts);
    let payload = null;
    try { payload = await resp.json(); } catch (e) { payload = null; }
    if (!resp.ok || !payload || payload.ok === false) {
      const msg = (payload && payload.error) || ("请求失败（HTTP " + resp.status + "）");
      const err = new Error(msg);
      err.status = resp.status;
      err.payload = payload;
      throw err;
    }
    return payload;
  }

  function applyState(payload) {
    if (payload && payload.state) {
      state = payload.state;
      dismissedNote = false;
      render();
    }
  }

  async function refresh() {
    try {
      const payload = await api("/api/state");
      state = payload.state;
      setHealth(true);
      render();
    } catch (e) {
      setHealth(false);
      toast("无法连接服务：" + e.message, "err");
    }
  }

  function setHealth(ok) {
    const dot = $("#health-dot");
    dot.className = "dot " + (ok ? "dot-ok" : "dot-bad");
    dot.title = ok ? "服务在线" : "服务不可达";
  }

  /* ------------------------------------------------------------ 渲染 */
  function render() {
    if (!state) return;
    renderHeader();
    renderBanner();
    renderRecords();
    renderArchiveNotice();
    renderGroups();
    renderNewGroupPicker();
    renderCheckable();
    renderPlan();
    renderResults();
    renderEntries();
  }

  function renderHeader() {
    $("#branch-badge").textContent = `分馆 ${state.branch_count} / ${state.max_branches}`;
    const steps = $$(".flowbar li");
    const done = [
      state.old_records.length > 0,
      state.groups.length > 0,
      state.checkable.length > 0,
      state.analysis.total_group_count > 0,
      state.entries.length > 0,
    ];
    steps.forEach((li, i) => {
      li.classList.toggle("done", !!done[i]);
      li.classList.toggle("active", i === done.findIndex((d) => !d) && done.some(Boolean));
    });
  }

  function renderBanner() {
    const area = $("#banner-area");
    const html = [];
    (state.issues || []).forEach((iss) => {
      html.push(`<div class="banner banner-${iss.level === "error" ? "error" : "warn"}">
        <span>⚠️</span><div><b>数据一致性问题：</b>${esc(iss.message)}</div></div>`);
    });
    if (state.import_note && !dismissedNote) {
      html.push(`<div class="banner banner-info"><span>ℹ️</span><div>${esc(state.import_note)}</div>
        <button class="banner-x" data-action="dismiss-note" type="button" aria-label="关闭">×</button></div>`);
    }
    area.innerHTML = html.join("");
  }

  const RECORD_STATUS_META = {
    adopted: { text: "采用为依据", cls: "st-adopted" },
    duplicate: { text: "同值抄件", cls: "st-duplicate" },
    related: { text: "相关·核对一致", cls: "st-related" },
    conflict: { text: "冲突", cls: "st-conflict" },
  };

  function statusBadge(r) {
    if (r.conflict && r.conflict_codes && r.conflict_codes.length) {
      const titles = r.conflict_codes.map((c) => ({
        duplicate_value_mismatch: "同名单小计不一致",
        relation_mismatch: "不同名单有理关系矛盾",
        nonnegative_integer_conflict: "无非负整数分馆册次解",
      }[c] || c)).join("；");
      return `<span class="rec-status st-conflict" title="${esc(titles)}">⚠ 冲突</span>`;
    }
    const meta = RECORD_STATUS_META[r.status] || RECORD_STATUS_META.duplicate;
    return `<span class="rec-status ${meta.cls}" title="导入整理核对结论">${meta.text}</span>`;
  }

  function renderConflicts() {
    const conflicts = state.conflicts || [];
    if (!conflicts.length) return "";
    const items = conflicts.map((c) => `
      <li class="conflict-item">
        <div class="conflict-msg">⚠️ ${esc(c.message)}</div>
        <div class="conflict-refs">
          涉及原档（${c.record_count} 条${c.record_count > (c.record_ids || []).length ? "，下列为代表" : ""}）：
          ${(c.record_labels || []).map((lab, i) => {
            const rid = (c.record_ids || [])[i] || "";
            return `<span class="chip chip-missing" title="原档记录 ${esc(rid)}">${esc(lab)}</span>`;
          }).join("")}
        </div>
      </li>`).join("");
    return `<div class="conflict-panel" id="conflict-panel">
      <div class="conflict-head">发现 ${conflicts.length} 类旧档冲突 · 已全部载入查阅 · 旧档小计暂停出算</div>
      <ul class="conflict-list">${items}</ul>
    </div>`;
  }

  function renderCountStrip() {
    const raw = state.raw_record_count ?? state.old_records.length;
    const basis = state.basis_count ?? (state.basis || []).length;
    const n = state.branch_count || 0;
    const org = state.organization || {};
    const counts = org.counts || {};
    return `<div class="count-strip">
      <div class="count-tile count-raw">
        <div class="count-num">${raw.toLocaleString("zh-CN")}</div>
        <div class="count-label">原档条数（全部抄件可查）</div>
      </div>
      <div class="count-arrow">→ 整理 →</div>
      <div class="count-tile count-basis ${basis === 0 ? "count-empty" : ""}">
        <div class="count-num">${basis.toLocaleString("zh-CN")}<span class="count-cap">/ ≤${n || state.max_branches}</span></div>
        <div class="count-label">参算条数（核算依据，每条指向实际原记录）</div>
      </div>
      <div class="count-tile count-detail">
        <div class="count-mini"><b>${counts.adopted ?? basis}</b> 条采用依据 ·
          <b>${counts.duplicate || 0}</b> 条同值抄件 ·
          <b>${counts.related || 0}</b> 条相关一致${counts.conflict_records ? ` · <b class="conflict-num">${counts.conflict_records}</b> 条涉冲突` : ""}</div>
        <div class="count-label">整理计算结构只保留至多 ${n || state.max_branches} 条独立依据行，不随抄件数增长</div>
      </div>
    </div>`;
  }

  function renderBasisList() {
    const basis = state.basis || (state.organization && state.organization.basis) || [];
    if (!basis.length) return "";
    const rows = basis.map((b) => `
      <tr>
        <td style="white-space:nowrap"><span class="basis-seq">#${b.seq + 1}</span>
          <b>${esc(b.label)}</b><br><span style="color:var(--ink-faint);font-size:12px">${esc(b.record_id)}</span></td>
        <td class="volume-cell">${b.volume.toLocaleString("zh-CN")}</td>
        <td><div class="group-roster" style="margin:0">${b.branches.map((x) => `<span class="chip chip-old">${esc(x)}</span>`).join("")}</div></td>
      </tr>`).join("");
    return `<details class="basis-details" open>
      <summary>核算依据（参算 ${basis.length} 条 = 极大线性无关组，逐条对应下表中“采用为依据”的原记录；算小计/补查名单/回填校验均只使用这些等式）</summary>
      <div class="records-table-wrap" style="margin-top:8px"><table class="data">
        <thead><tr><th>采用的原记录</th><th style="text-align:right">旧小计册次</th><th>分馆名单</th></tr></thead>
        <tbody>${rows}</tbody></table></div>
    </details>`;
  }

  function renderArchiveNotice() {
    const area = $("#analysis-notice");
    if (!area) return;
    const a = state.analysis || {};
    if (a.subtotals_paused) {
      area.innerHTML = `<div class="plan-box plan-block pause-box">
        <p class="plan-title">⛔ 旧档冲突，暂停出小计，退回实查回填</p>
        <p class="plan-desc">${esc(a.pause_message || "旧档核对存在冲突，已暂停由旧小计推导新组小计。")}</p>
      </div>`;
    } else {
      area.innerHTML = "";
    }
  }

  function renderRecords() {
    const area = $("#records-area");
    if (!state.old_records.length) {
      area.innerHTML = `<div class="empty-note">尚未导入旧档。可点击右上角「载入补查样例」快速体验，或上传 CSV。</div>`;
      return;
    }
    const rows = state.old_records.map((r) => {
      const conflictCls = r.conflict ? " row-conflict" : "";
      return `
      <tr class="${conflictCls}">
        <td style="white-space:nowrap"><b>${esc(r.label)}</b><br><span style="color:var(--ink-faint);font-size:12px">${esc(r.id)}</span></td>
        <td class="volume-cell">${r.volume.toLocaleString("zh-CN")}</td>
        <td><div class="group-roster" style="margin:0">${r.branches.map((b) => `<span class="chip chip-old">${esc(b)}</span>`).join("")}</div></td>
        <td style="white-space:nowrap">${statusBadge(r)}</td>
      </tr>`;
    }).join("");
    area.innerHTML = `${renderCountStrip()}${renderConflicts()}${renderBasisList()}
      <div class="records-table-wrap" style="margin-top:12px"><table class="data records-full">
      <thead><tr><th>原档编号</th><th style="text-align:right">旧小计册次</th><th>所含分馆</th><th>导入核对</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <p class="hint" style="margin:8px 2px 0">原档共 <b>${state.old_records.length.toLocaleString("zh-CN")}</b> 条（抄件全量保留、均可查阅）；
      参算依据 <b>${state.basis_count ?? 0}</b> 条，涉及 ${state.branch_count} 个分馆（上限 ${state.max_branches}）。
      可在上方“核算依据”中查看实际参与计算的原记录。</p>`;
  }

  function branchChips(names, cls) {
    return names.map((b) => `<span class="chip ${cls || "chip-group"}">${esc(b)}</span>`).join("");
  }

  function pickerHtml(selectedSet, extraNames) {
    const all = state.branches;
    const selected = selectedSet;
    let html = all.map((b) => `
      <label class="pick ${selected.has(b) ? "on" : ""}">
        <input type="checkbox" ${selected.has(b) ? "checked" : ""} data-pick-branch="${esc(b)}">
        <span>${esc(b)}</span>
      </label>`).join("");
    (extraNames || []).forEach((b) => {
      html += `<label class="pick on"><input type="checkbox" checked data-pick-extra="${esc(b)}"><span>${esc(b)}</span></label>`;
    });
    if (!all.length && !(extraNames || []).length) {
      html = `<span class="hint" style="margin:0">尚无分馆：请先导入 CSV，或在下方输入新馆名。</span>`;
    }
    return html;
  }

  function renderGroups() {
    $("#group-count-hint").textContent = state.groups.length
      ? `已建 ${state.groups.length} 个新年报组；全表涉及 ${state.branch_count}/${state.max_branches} 馆`
      : `尚未填写分组；全表涉及 ${state.branch_count}/${state.max_branches} 馆`;
    const area = $("#groups-area");
    if (!state.groups.length) {
      area.innerHTML = `<div class="empty-note">还没有新年报组。在下方填写组名并勾选分馆后创建。</div>`;
      return;
    }
    area.innerHTML = state.groups.map((g) => {
      const picks = state.branches.map((b) => {
        const on = g.branches.includes(b);
        return `<label class="pick ${on ? "on" : ""}">
          <input type="checkbox" ${on ? "checked" : ""} data-action="toggle-group-branch"
            data-gid="${esc(g.id)}" data-branch="${esc(b)}">
          <span>${esc(b)}</span></label>`;
      }).join("");
      return `
      <div class="group-card" data-gid="${esc(g.id)}">
        <div class="group-card-head">
          <input class="input group-name-input" value="${esc(g.name)}" data-gname="${esc(g.id)}" maxlength="40" aria-label="组名">
          <span class="hint" style="margin:0">${g.branches.length} 馆</span>
          <button class="btn btn-danger btn-sm" data-action="delete-group" data-gid="${esc(g.id)}" type="button">删除组</button>
        </div>
        <div class="chip-picker">${picks}</div>
        <div class="add-branch-row">
          <input class="input input-sm" placeholder="补充名单外的新馆名（最多 14 馆）" data-new-branch-for="${esc(g.id)}" maxlength="30">
          <button class="btn btn-ghost btn-sm" data-action="add-group-branch" data-gid="${esc(g.id)}" type="button">＋ 添加馆名到本组</button>
        </div>
      </div>`;
    }).join("");
  }

  function renderNewGroupPicker() {
    $("#new-group-picker").innerHTML = pickerHtml(newGroupSelected, newGroupExtra);
  }

  function renderCheckable() {
    const area = $("#checkable-area");
    if (!state.branches.length) {
      area.innerHTML = `<div class="empty-note">导入旧档或建立分组后，这里会列出全部分馆供勾选。</div>`;
      return;
    }
    const ticked = new Set(state.checkable);
    area.innerHTML = state.branches.map((b) => {
      const on = ticked.has(b);
      const entered = state.entries.some((e) => e.branch === b);
      return `<label class="check-tile ${on ? "on" : ""}">
        <input type="checkbox" ${on ? "checked" : ""} data-checkable="${esc(b)}">
        <span>${esc(b)}</span>
        <span class="tile-sub">${entered ? "已录册次" : (on ? "可查账" : "暂无原账")}</span>
      </label>`;
    }).join("");
  }

  function renderPlan() {
    const area = $("#plan-area");
    const a = state.analysis;
    if (!state.groups.length) {
      area.innerHTML = `<div class="empty-note">填写新年报各组名单后，系统在此给出“需要补查的最少分馆名单”。</div>`;
      return;
    }
    const pa = a.plan_available;
    const pi = a.plan_ideal;
    let html = "";

    if (pa.feasible && pa.size === 0) {
      html += `<div class="plan-box plan-done">
        <p class="plan-title">✅ 无需补查：全部新年报组现在就能算出小计</p>
        <p class="plan-desc">现有旧小计与已收下的查回册次，已通过有理加减/倍数覆盖所有新组名单。</p>
      </div>`;
    } else if (pa.feasible) {
      html += `<div class="plan-box plan-go">
        <p class="plan-title">🎯 需要补查的最少分馆名单（${pa.size} 个，均来自你勾选的“能查账”馆）</p>
        <p class="plan-desc">按子集基数从 0 到 ${state.checkable.length} 枚举并做有理秩判定，这是使全部 ${a.total_group_count} 个新组都可计算的最小集合；查回这些馆的册次并录入后，各组小计即可算出。</p>
        <div class="plan-chips">${pa.branches.map((b) => `<span class="chip chip-plan">${esc(b)}</span>`).join("")}</div>
        <p class="plan-meta">尚缺依据的组：${a.unsupported_groups.map((g) => esc(g.name)).join("、") || "无"}</p>
      </div>`;
    } else {
      html += `<div class="plan-box plan-block">
        <p class="plan-title">⛔ 按当前勾选，无法凑齐最少补查方案</p>
        <p class="plan-desc">即使把已勾选的 ${state.checkable.length} 个馆全部查回，仍有新组不能由旧小计+馆册次算出。请补充勾选下列理想方案中尚未标记可查账的馆。</p>
        <div class="plan-chips">${(pi ? pi.branches : []).map((b) => `<span class="chip chip-missing">${esc(b)}</span>`).join("")}</div>
        ${a.missing_checkable.length ? `<p class="plan-meta">其中未勾选、需要开放查账的馆：<b>${a.missing_checkable.map(esc).join("、")}</b></p>` : ""}
      </div>`;
    }

    if (pi && (!pa.feasible || JSON.stringify(pi.branches) !== JSON.stringify(pa.branches))) {
      html += `<div class="plan-ideal">对照 · 不限勾选范围的理论最少方案（${pi.size} 馆）：
        ${pi.branches.map((b) => `<span class="chip">${esc(b)}</span>`).join("")}</div>`;
    }
    area.innerHTML = html;
  }

  function formulaTermsHtml(g) {
    if (!g.terms || !g.terms.length) return "";
    const parts = g.terms.map((t) => {
      const num = t.coefficient_num || 0;
      const den = t.coefficient_den || 1;
      const sign = num < 0 ? "−" : "＋";
      const absText = den === 1 ? String(Math.abs(num)) : `${Math.abs(num)}/${den}`;
      const coef = absText === "1" ? "" : `${absText}×`;
      const srcTitle = t.source_type === "checked_entry"
        ? `逐项来源：已收实查「${t.entry_branch || t.label}」＝${t.amount} 册次`
        : `逐项来源：实际采用的旧档原记录 ${t.record_id || ""}（编号 ${t.label}，旧小计 ${t.amount}）`;
      const cls = t.source_type === "checked_entry" ? "fterm fterm-entry" : "fterm fterm-old";
      const srcId = t.record_id || t.entry_branch || "";
      return `<span class="${cls}" title="${esc(srcTitle)}" data-source-type="${esc(t.source_type || "")}" data-source-id="${esc(srcId)}">`
        + `<span class="fcoef">${sign}${coef}</span><span class="flabel">${esc(t.label)}</span>`
        + `<span class="famt">${Number(t.amount).toLocaleString("zh-CN")}</span></span>`;
    });
    return `<div class="formula-terms">${parts.join("")}<span class="f-total">＝ ${esc(g.value_fraction || String(g.value))}</span></div>`;
  }

  function renderResults() {
    const summary = $("#result-summary");
    const a = state.analysis;
    const pct = a.total_group_count ? Math.round((a.computable_count / a.total_group_count) * 100) : 0;
    const pausedPct = a.subtotals_paused;
    summary.innerHTML = `
      <div><span class="big-num">${a.computable_count}</span><span class="sum-label"> / ${a.total_group_count} 组${pausedPct ? "已有实查/可算结果" : "已能算出小计"}</span></div>
      <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
      <div class="sum-label">${pct}%</div>`;

    const area = $("#group-results");
    if (!state.groups.length) {
      area.innerHTML = `<div class="empty-note" style="grid-column:1/-1">分组名单填写后，这里逐组显示小计与加减/有理倍数推导式；算不齐的组会明确标出“缺依据”。</div>`;
      return;
    }
    area.innerHTML = state.groups.map((g) => {
      const roster = `<div class="result-roster">${g.branches.map((b) => `<span class="chip chip-group">${esc(b)}</span>`).join("")}</div>`;
      if (g.mode === "conflict_paused" || g.paused) {
        const missing = (g.missing_branches || []).map((b) => `<span class="chip chip-missing">${esc(b)}</span>`).join("");
        return `<article class="result-card paused">
          <div class="result-top">
            <div class="result-name">${esc(g.name)}</div>
            <span class="status-tag status-paused">冲突暂停</span>
          </div>
          ${roster}
          <p class="lack-reason">${esc(g.pause_reason || "旧档存在冲突，已暂停该组旧档推导。")}</p>
          ${missing ? `<div class="plan-chips">待实查：${missing}</div>` : ""}
          <p class="hint" style="margin:0">请到第 3 步勾选这些馆，并在第 5 步录入查回册次；名单馆次全部查回后，本卡将直接给出实查合计。</p>
        </article>`;
      }
      if (g.computable && g.value !== null) {
        const tag = g.mode === "direct_check"
          ? `<span class="status-tag status-direct">实查直算</span>`
          : `<span class="status-tag status-ok">可算出</span>`;
        return `<article class="result-card ready ${g.mode === "direct_check" ? "direct" : ""}">
          <div class="result-top">
            <div class="result-name">${esc(g.name)}</div>${tag}
          </div>
          ${roster}
          <div class="result-value">${g.value.toLocaleString("zh-CN")}<span class="unit">册次</span></div>
          ${formulaTermsHtml(g)}
          <div class="formula">${esc(g.formula_text)}</div>
        </article>`;
      }
      if (g.computable && g.value === null) {
        return `<article class="result-card ready">
          <div class="result-top"><div class="result-name">${esc(g.name)}</div>
          <span class="status-tag status-ok">可算出（分数）</span></div>${roster}
          <div class="result-value" style="font-size:20px">${esc(g.value_fraction)}<span class="unit">册次（有理数）</span></div>
          ${formulaTermsHtml(g)}
          <div class="formula">${esc(g.formula_text)}</div></article>`;
      }
      return `<article class="result-card lack">
        <div class="result-top">
          <div class="result-name">${esc(g.name)}</div>
          <span class="status-tag status-lack">缺依据</span>
        </div>
        ${roster}
        <p class="lack-reason">该组分馆名单的线性向量不在现有整理依据与已录册次的有理组合空间内，暂不能唯一算出小计。请按上方最少补查名单查回对应馆册次。</p>
      </article>`;
    }).join("");
  }

  function renderEntries() {
    const area = $("#entries-area");
    const ticked = state.checkable;
    if (!ticked.length) {
      area.innerHTML = `<div class="empty-note">请先在第 3 步勾选“能查账”的分馆，勾选后这里会出现录入框。</div>`;
      return;
    }
    const entryMap = {};
    state.entries.forEach((e) => { entryMap[e.branch] = e.value; });
    const rows = ticked.map((b) => {
      const has = Object.prototype.hasOwnProperty.call(entryMap, b);
      return `<tr class="${has ? "accepted-row" : ""}">
        <td style="white-space:nowrap"><b>${esc(b)}</b></td>
        <td><input class="entry-input" type="number" min="0" step="1" inputmode="numeric"
          data-entry-input="${esc(b)}" value="${has ? entryMap[b] : ""}" placeholder="非负整数"></td>
        <td>
          <button class="btn btn-primary btn-sm" data-action="submit-entry" data-branch="${esc(b)}" type="button">
            ${has ? "校验并更新" : "录入并校验"}</button>
          ${has ? `<button class="btn btn-danger btn-sm" data-action="remove-entry" data-branch="${esc(b)}" type="button">撤销</button>` : ""}
        </td>
        <td class="entry-state ${has ? "accepted" : "not-tick"}">${has ? "✓ 已收下：" + entryMap[b].toLocaleString("zh-CN") + " 册次" : "待查回"}</td>
      </tr>`;
    }).join("");
    area.innerHTML = `<div class="entries-table-wrap"><table class="entries">
      <thead><tr><th>分馆</th><th>查回册次</th><th>操作</th><th>状态</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
  }

  /* ------------------------------------------------------------ 动作 */
  async function postAction(url, body, okMsg) {
    try {
      const payload = await api(url, { method: "POST", body: body || {} });
      applyState(payload);
      if (okMsg) toast(okMsg, "ok");
      return payload;
    } catch (e) {
      toast(e.message, "err");
      refresh();
      throw e;
    }
  }

  async function uploadCsv(file) {
    if (!file) return;
    const fd = new FormData();
    fd.append("csv", file);
    try {
      const payload = await api("/api/import", { method: "POST", body: fd });
      applyState(payload);
      const conflict = payload.state && payload.state.archive_status === "conflict";
      toast(payload.message || "CSV 导入成功", conflict ? "warn" : "ok");
      $("#csv-file").value = "";
    } catch (e) {
      toast(e.message, "err");
    }
  }

  async function submitEntry(branch) {
    const input = $(`[data-entry-input="${CSS.escape(branch)}"]`);
    const raw = input ? input.value.trim() : "";
    if (!/^\d+$/.test(raw)) {
      toast("请输入非负整数册次（不要小数或负号）", "err");
      return;
    }
    try {
      const payload = await api("/api/entries", { method: "POST", body: { branch, value: Number(raw) } });
      applyState(payload);
      toast(`「${branch}」${Number(raw).toLocaleString("zh-CN")} 册次已通过一致性校验并收下`, "ok");
    } catch (e) {
      // 409：服务端已退回，状态未变；刷新恢复输入框的已收值
      toast(e.message, "err");
      refresh();
    }
  }

  function saveGroupToggle(gid, branch) {
    const g = state.groups.find((x) => x.id === gid);
    if (!g) return;
    const branches = g.branches.includes(branch)
      ? g.branches.filter((b) => b !== branch)
      : g.branches.concat([branch]);
    if (!branches.length) { toast("每个组至少保留一个分馆；如需清空请删除该组", "err"); render(); return; }
    api(`/api/groups/${encodeURIComponent(gid)}`, { method: "PUT", body: { name: g.name, branches } })
      .then(applyState).catch((e) => { toast(e.message, "err"); refresh(); });
  }

  /* ------------------------------------------------------------ 事件绑定 */
  document.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    if (action === "dismiss-note") { dismissedNote = true; renderBanner(); return; }
    if (action === "submit-entry") { submitEntry(btn.dataset.branch); return; }
    if (action === "remove-entry") {
      const b = btn.dataset.branch;
      if (!confirm(`确认撤销「${b}」已收下的册次？`)) return;
      api(`/api/entries/${encodeURIComponent(b)}`, { method: "DELETE" })
        .then(applyState).then(() => toast(`已撤销「${b}」的录入`, "ok"))
        .catch((e) => toast(e.message, "err"));
      return;
    }
    if (action === "delete-group") {
      const gid = btn.dataset.gid;
      const g = state.groups.find((x) => x.id === gid);
      if (!confirm(`确认删除年报组「${g ? g.name : gid}」？`)) return;
      api(`/api/groups/${encodeURIComponent(gid)}`, { method: "DELETE" })
        .then(applyState).then(() => toast("年报组已删除", "ok"))
        .catch((e) => toast(e.message, "err"));
      return;
    }
    if (action === "toggle-group-branch") {
      saveGroupToggle(btn.dataset.gid, btn.dataset.branch);
      return;
    }
    if (action === "add-group-branch") {
      const gid = btn.dataset.gid;
      const row = btn.closest(".add-branch-row");
      const input = row.querySelector("input");
      const name = (input.value || "").trim();
      if (!name) { toast("请输入分馆名称", "err"); return; }
      const g = state.groups.find((x) => x.id === gid);
      if (!g) return;
      if (g.branches.includes(name)) { toast("该组已包含此分馆", "err"); return; }
      const branches = g.branches.concat([name]);
      api(`/api/groups/${encodeURIComponent(gid)}`, { method: "PUT", body: { name: g.name, branches } })
        .then(applyState).then(() => { input.value = ""; toast(`已把「${name}」加入组「${g.name}」`, "ok"); })
        .catch((e) => { toast(e.message, "err"); refresh(); });
      return;
    }
  });

  document.addEventListener("change", (ev) => {
    const t = ev.target;
    if (t.matches("[data-gname]")) {
      const gid = t.dataset.gname;
      const g = state.groups.find((x) => x.id === gid);
      const name = t.value.trim();
      if (!name) { toast("组名不能为空", "err"); t.value = g ? g.name : ""; return; }
      if (g && name === g.name) return;
      api(`/api/groups/${encodeURIComponent(gid)}`, { method: "PUT", body: { name, branches: g.branches } })
        .then(applyState).then(() => toast("组名已保存", "ok"))
        .catch((e) => { toast(e.message, "err"); refresh(); });
      return;
    }
    if (t.matches("[data-checkable]")) {
      const names = $$("[data-checkable]:checked").map((c) => c.dataset.checkable);
      api("/api/checkable", { method: "POST", body: { branches: names } })
        .then(applyState)
        .catch((e) => { toast(e.message, "err"); refresh(); });
      return;
    }
    if (t.matches("#csv-file")) {
      uploadCsv(t.files[0]);
      return;
    }
  });

  // 新组选择器（不触发服务端，仅本地草稿）
  $("#new-group-picker").addEventListener("change", (ev) => {
    const cb = ev.target;
    if (cb.matches("[data-pick-branch]")) {
      const b = cb.dataset.pickBranch;
      if (cb.checked) newGroupSelected.add(b); else newGroupSelected.delete(b);
      renderNewGroupPicker();
    }
  });

  $("#btn-add-branch-to-new").addEventListener("click", () => {
    const input = $("#new-branch-name");
    const name = input.value.trim();
    if (!name) { toast("请输入新分馆名称", "err"); return; }
    if (state.branches.includes(name)) {
      newGroupSelected.add(name);
    } else if (!newGroupExtra.includes(name)) {
      newGroupExtra.push(name);
    }
    input.value = "";
    renderNewGroupPicker();
  });

  $("#btn-add-group").addEventListener("click", async () => {
    const name = $("#new-group-name").value.trim();
    const branches = Array.from(newGroupSelected).concat(newGroupExtra);
    if (!name) { toast("请填写新组名称", "err"); return; }
    if (!branches.length) { toast("请至少勾选一个分馆，或添加一个新馆名", "err"); return; }
    try {
      const payload = await api("/api/groups", { method: "POST", body: { name, branches } });
      applyState(payload);
      newGroupSelected.clear();
      newGroupExtra.length = 0;
      $("#new-group-name").value = "";
      renderNewGroupPicker();
      toast(`年报组「${name}」已创建`, "ok");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btn-sample").addEventListener("click", async () => {
    try {
      const payload = await api("/api/sample", { method: "POST" });
      applyState(payload);
      newGroupSelected.clear(); newGroupExtra.length = 0;
      toast("补查样例已载入：可先试录冲突数 开发区馆=999（会被退回），再按名单录入 320/180/240", "ok");
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btn-import-paste").addEventListener("click", async () => {
    const text = $("#csv-paste").value;
    if (!text.trim()) { toast("请先粘贴 CSV 文本", "err"); return; }
    try {
      const payload = await api("/api/import", { method: "POST", body: { csv_text: text, filename: "粘贴CSV" } });
      applyState(payload);
      const conflict = payload.state && payload.state.archive_status === "conflict";
      toast(payload.message || "CSV 导入成功", conflict ? "warn" : "ok");
      $("#csv-paste").value = "";
    } catch (e) { toast(e.message, "err"); }
  });

  $("#btn-check-all").addEventListener("click", () => {
    const names = state.branches.map((b) => b);
    api("/api/checkable", { method: "POST", body: { branches: names } })
      .then(applyState).catch((e) => toast(e.message, "err"));
  });
  $("#btn-check-none").addEventListener("click", () => {
    api("/api/checkable", { method: "POST", body: { branches: [] } })
      .then(applyState).catch((e) => toast(e.message, "err"));
  });

  $("#btn-refresh").addEventListener("click", refresh);
  $("#btn-reset-top").addEventListener("click", async () => {
    if (!confirm("确认清空全部旧档、分组、勾选与录入？此操作不可撤销。")) return;
    try {
      const payload = await api("/api/reset", { method: "POST" });
      applyState(payload);
      newGroupSelected.clear(); newGroupExtra.length = 0;
      toast("已清空重置", "ok");
    } catch (e) { toast(e.message, "err"); }
  });

  // 拖拽上传
  const dz = $("#dropzone");
  ["dragenter", "dragover"].forEach((evt) => dz.addEventListener(evt, (e) => {
    e.preventDefault(); dz.classList.add("dragover");
  }));
  ["dragleave", "drop"].forEach((evt) => dz.addEventListener(evt, (e) => {
    e.preventDefault(); dz.classList.remove("dragover");
  }));
  dz.addEventListener("drop", (e) => {
    const file = e.dataTransfer.files && e.dataTransfer.files[0];
    uploadCsv(file);
  });

  // 录入框回车提交
  document.addEventListener("keydown", (ev) => {
    if (ev.target.matches("[data-entry-input]") && ev.key === "Enter") {
      submitEntry(ev.target.dataset.entryInput);
    }
  });

  refresh();
})();
