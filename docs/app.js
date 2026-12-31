(function () {
  "use strict";

  // 언어/지역(docs/i18n.js): 날짜·시간 표기에 사용. i18n.js 가 없으면 한국어.
  const LOCALE = (window.I18N && window.I18N.locale) || "ko-KR";
  const IS_EN = !!(window.I18N && window.I18N.lang === "en");
  const t = (window.I18N && window.I18N.t) || ((s, v) => (v ? s.replace(/\{(\w+)\}/g, (m, k) => (v[k] !== undefined ? v[k] : m)) : s));

  const cfg = window.DATASET_REVIEW_CONFIG || {};
  const { owner, repo, template, label } = cfg;
  const repoUrl = `https://github.com/${owner}/${repo}`;

  const $ = (sel) => document.querySelector(sel);
  const fieldIds = [
    "dataset-name",
    "related-datasets",
    "paper-urls",
    "dataset-repo-url",
    "code-repo-url",
    "litigation-url",
    "extra-notes",
  ];

  // ---- 낮/밤 테마 토글 ----
  const root = document.documentElement;
  const themeToggle = $("#theme-toggle");
  if (themeToggle) {
    themeToggle.addEventListener("click", () => {
      const next = root.getAttribute("data-theme") === "light" ? "dark" : "light";
      root.setAttribute("data-theme", next);
      try {
        localStorage.setItem("theme", next);
      } catch (e) {
        /* localStorage 사용 불가 시 무시 */
      }
    });
  }

  // ---- GitHub 토큰(선택): 비인증 60회/시간 → 인증 5,000회/시간 ----
  const TOKEN_KEY = "dr_github_token";
  function getToken() {
    try {
      return localStorage.getItem(TOKEN_KEY) || "";
    } catch (e) {
      return "";
    }
  }
  function setToken(v) {
    try {
      if (v) localStorage.setItem(TOKEN_KEY, v);
      else localStorage.removeItem(TOKEN_KEY);
    } catch (e) {
      /* localStorage 사용 불가 시 무시 */
    }
  }
  function apiHeaders() {
    const h = { Accept: "application/vnd.github+json" };
    const t = getToken();
    if (t) h.Authorization = `Bearer ${t}`;
    return h;
  }

  function setAuthStatus(text, kind) {
    const el = $("#auth-status");
    if (!el) return;
    el.textContent = text || "";
    el.className = "dim" + (kind ? " " + kind : "");
  }
  function updateAuthUI() {
    const btn = $("#auth-btn");
    const authed = !!getToken();
    if (btn) btn.textContent = authed ? "🔑 인증됨" : "🔑 인증";
    const input = $("#gh-token");
    if (input && authed) input.placeholder = t("저장된 토큰 사용 중 (다시 입력하면 교체)");
    setAuthStatus(
      authed ? "인증 토큰이 저장되어 있습니다 (시간당 5,000회)." : "",
      authed ? "ok" : ""
    );
  }

  const authBtn = $("#auth-btn");
  const authPanel = $("#auth-panel");
  if (authBtn && authPanel) {
    authBtn.addEventListener("click", () => {
      authPanel.hidden = !authPanel.hidden;
    });
  }
  const authSave = $("#auth-save");
  if (authSave) {
    authSave.addEventListener("click", () => {
      const input = $("#gh-token");
      const val = input ? input.value.trim() : "";
      if (!val) {
        setAuthStatus("토큰을 입력하세요.", "err");
        return;
      }
      setToken(val);
      if (input) input.value = "";
      updateAuthUI();
      setAuthStatus("토큰을 저장했습니다. 목록을 다시 불러옵니다…", "ok");
      loadResults(true);
    });
  }
  const authClear = $("#auth-clear");
  if (authClear) {
    authClear.addEventListener("click", () => {
      setToken("");
      const input = $("#gh-token");
      if (input) {
        input.value = "";
        input.placeholder = t("github_pat_... 또는 ghp_...");
      }
      updateAuthUI();
      setAuthStatus("토큰을 삭제했습니다. 비인증 상태(시간당 60회)로 조회합니다.", "");
      loadResults(true);
    });
  }
  updateAuthUI();

  // ---- 저장소 링크 ----
  const repoLink = $("#repo-link");
  if (repoLink) repoLink.href = repoUrl;

  // ---- 탭 전환 (URL 해시 기반 딥링크: #request/#results/#dashboard/#how) ----
  const TAB_LABELS = {
    request: "📝 검토 요청",
    results: "📋 검토 결과",
    dashboard: "📊 대시보드",
    how: "ℹ️ 이용 안내",
    "paper-request": "📝 논문 검토 요청",
    "paper-results": "📋 논문 검토 결과",
    "paper-dashboard": "📊 논문 대시보드",
    "paper-how": "ℹ️ 논문 이용 안내",
  };
  const VALID_TABS = Object.keys(TAB_LABELS);

  // 검토 유형(모드) 판별: paper-* 탭이면 논문 모드, 그 외 데이터셋 모드.
  function deriveMode(tab) {
    return String(tab || "").indexOf("paper") === 0 ? "paper" : "dataset";
  }

  // 대시보드 세부 메뉴 딥링크: #dashboard/<section>
  //   #dashboard/stats, /litigation, /charts, /trend, /table, /lookup, /confidence
  const DASH_SECTION_LABELS = {
    stats: "🧭 검토 현황",
    litigation: "⚖️ 소송 현황",
    charts: "📈 시각화",
    trend: "🗓️ 검토 추이",
    table: "🗂️ 데이터셋별 결과",
    lookup: "📋 여러 개 한번에 조회",
    confidence: "💬 만족도",
  };
  const DASH_SECTIONS = Object.keys(DASH_SECTION_LABELS);

  // 해시를 { tab, sub } 로 분해. 예) "#dashboard/litigation" → { tab, sub }
  function parseHash() {
    // 표의 검색·필터·정렬은 "?" 뒤에 붙는다. 예) "#dashboard/table?q=mnist&verdict=사용 가능"
    const [path, query] = (location.hash || "").replace(/^#/, "").split(/\?(.*)/s);
    const parts = path.split("/");
    const tab = VALID_TABS.includes(parts[0]) ? parts[0] : "dashboard";
    return { tab, sub: parts[1] || "", query: query || "" };
  }
  function currentTab() {
    return parseHash().tab;
  }
  function tabUrl(tab, sub) {
    const frag = sub ? `${tab}/${sub}` : tab;
    return location.origin + location.pathname + "#" + frag;
  }
  // 지금 열린 메뉴를 화면(색)과 화면 낭독기(aria-current)에 함께 알린다.
  function markCurrent(btn, on, value) {
    btn.classList.toggle("active", on);
    if (on) btn.setAttribute("aria-current", value || "page"); else btn.removeAttribute("aria-current");
  }
  const SITE_TITLE = document.title;
  function applyTabFromHash() {
    const { tab: target, sub, query } = parseHash();
    const mode = deriveMode(target);
    // 검토 유형(모드) 반영: 해당 모드의 nav/패널만 노출
    root.setAttribute("data-mode", mode);
    document.querySelectorAll("[data-mode-btn]").forEach((b) =>
      markCurrent(b, b.getAttribute("data-mode-btn") === mode, "true")
    );
    document.querySelectorAll(".tab").forEach((b) => markCurrent(b, b.dataset.tab === target));
    document.title = `${t(TAB_LABELS[target]).replace(/^\S+ /, "")} · ${SITE_TITLE}`; // 방문 기록·즐겨찾기에서 메뉴를 구분한다
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${target}`);
    });
    if (target === "request" && query) prefillRequest(new URLSearchParams(query));
    if (target === "results") {
      if (query) restoreResultsQuery(new URLSearchParams(query)); else writeResultsQuery();
      loadResults();
    }
    if (target === "paper-results") loadPaperResults();
    if (target === "paper-dashboard") loadPaperDashboard();
    const linked = followedLink;
    followedLink = false;
    if (target === "dashboard") {
      const wantSub = sub && DASH_SECTIONS.includes(sub) ? sub : null;
      if (wantSub) dashState.section = wantSub; // 첫 렌더 시 이 섹션이 열리도록
      if (query && sub === "lookup") dashState.lookup = new URLSearchParams(query).get("names") || "";
      else if (query && sub === "litigation") Object.assign(dashState, { litSearch: new URLSearchParams(query).get("q") || "", litKind: "", litPage: 1 });
      else if (query) Object.assign(dashState, { page: 1 }, parseTableQuery(query), { jump: true }); // 공유 링크의 조건 적용
      const wasLoaded = dashState.loaded;
      // 세부 메뉴가 없는 주소는 지금 화면의 주소로 바꿔 적는다. 그대로 두면 뒤로가기로 돌아왔을 때 화면이 바뀌지 않는다.
      if (!wantSub) history.replaceState(null, "", `#dashboard/${DASH_SECTIONS.includes(dashState.section) ? dashState.section : DASH_SECTIONS[0]}`);
      loadDashboard();
      // 이미 렌더된 상태면(재방문/해시 변경) 해당 섹션으로 즉시 전환
      if (wasLoaded && wantSub) activateDashSection(wantSub);
      // 주소의 조건을 표에 반영하고, 조건을 둔 채 돌아왔으면 주소창에 다시 적는다.
      if (wasLoaded && dashState.section === "table") { syncTableControls(); renderDashTbody(); }
      if (wasLoaded && dashState.section === "lookup") runLookup(dashState.lookup);
      if (wasLoaded && query && dashState.section === "litigation" && $("#lit-search")) {
        $("#lit-search").value = dashState.litSearch;
        if ($("#lit-kind")) $("#lit-kind").value = "";
        renderLitList();
      }
      if (wantSub && linked) { if (wasLoaded) showDashSection(); else dashState.reveal = true; }
    }
  }
  // 링크를 눌렀거나 주소로 바로 들어왔을 때만 해당 메뉴가 보이게 옮긴다. 뒤로가기로 돌아온 자리는 건드리지 않는다.
  // 새로고침(언어 전환 포함)은 링크를 따라온 것이 아니다. 화면이 스스로 적어 둔 주소 때문에 맨 위에서 벗어나지 않게 한다.
  let followedLink = (performance.getEntriesByType("navigation")[0] || {}).type !== "reload";
  document.addEventListener("click", (e) => { if (e.target.closest('a[href^="#"]')) followedLink = true; });

  // 검토 유형(모드) 전환 버튼: 해당 모드의 기본 탭으로 이동.
  document.querySelectorAll("[data-mode-btn]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const m = btn.getAttribute("data-mode-btn");
      if (deriveMode(currentTab()) === m) return; // 이미 해당 모드면 무시
      location.hash = m === "paper" ? "paper-request" : "dashboard";
    });
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      if (target === currentTab()) applyTabFromHash(); // 같은 탭 재클릭 시에도 상태 보정
      else location.hash = target; // hashchange 이벤트가 applyTabFromHash 를 호출
    });
  });
  window.addEventListener("hashchange", applyTabFromHash);
  // 주소의 "#" 은 메뉴를 가리키므로, 건너뛰기는 링크 대신 버튼으로 본문에 초점을 옮긴다.
  $("#skip-link").addEventListener("click", () => $("#main").focus());

  // ---- 메뉴별 공유 링크 ----
  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (e) {
      /* 아래 폴백 사용 */
    }
    return false;
  }

  // 공유 대상 목록: 상위 탭 + 대시보드 세부 메뉴(딥링크)
  function shareTargets() {
    const list = [];
    VALID_TABS.forEach((t) => {
      list.push({ label: TAB_LABELS[t], url: tabUrl(t) });
      if (t === "dashboard") {
        DASH_SECTIONS.forEach((s) => {
          list.push({ label: "↳ " + DASH_SECTION_LABELS[s], url: tabUrl("dashboard", s) });
        });
      }
    });
    return list;
  }

  function buildShareMenu() {
    const menu = $("#share-menu");
    if (!menu) return;
    const rows = shareTargets().map((it) =>
      `<div class="share-row">` +
      `<span class="sr-label">${escapeHtml(t(it.label))}</span>` +
      `<input class="sr-url" type="text" readonly value="${escapeHtml(it.url)}" ` +
      `aria-label="${escapeHtml(t("{label} 링크", { label: t(it.label) }))}" />` +
      `<button class="btn primary small sr-copy" type="button">복사</button>` +
      `</div>`
    ).join("");
    menu.innerHTML =
      `<h3>🔗 메뉴별 공유 링크</h3>${rows}` +
      `<p id="share-copied" class="share-copied"></p>`;
  }

  const shareBtn = $("#share-btn");
  const shareMenu = $("#share-menu");
  if (shareBtn && shareMenu) {
    shareBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      if (shareMenu.hidden) {
        buildShareMenu();
        shareMenu.hidden = false;
      } else {
        shareMenu.hidden = true;
      }
    });
    shareMenu.addEventListener("click", async (e) => {
      const input = e.target.closest(".sr-url");
      if (input) { input.focus(); input.select(); return; }
      const btn = e.target.closest(".sr-copy");
      if (!btn) return;
      const row = btn.closest(".share-row");
      const inp = row && row.querySelector(".sr-url");
      const labelEl = row && row.querySelector(".sr-label");
      const url = inp ? inp.value : "";
      const label = labelEl ? labelEl.textContent.replace(/^↳\s*/, "") : "";
      const msg = $("#share-copied");
      const ok = await copyText(url);
      if (!ok && inp) { inp.focus(); inp.select(); } // 폴백: 직접 복사(Ctrl/⌘+C)
      if (msg) msg.textContent = ok
        ? t("복사되었습니다 — {label} 링크", { label })
        : t("링크가 선택되었습니다. Ctrl/⌘+C 로 복사하세요.");
    });
    // 바깥 클릭 시 닫기
    document.addEventListener("click", (e) => {
      if (shareMenu.hidden) return;
      if (!e.target.closest(".share-wrap")) shareMenu.hidden = true;
    });
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || shareMenu.hidden) return;
      const inside = shareMenu.contains(document.activeElement);
      shareMenu.hidden = true;
      if (inside) shareBtn.focus(); // 닫힌 메뉴 안에 있던 키보드 위치를 잃지 않게 한다
    });
  }

  // ---- 폼 값 수집 ----
  function collectValues() {
    const values = {};
    fieldIds.forEach((id) => {
      const el = document.getElementById(id);
      values[id] = el ? el.value.trim() : "";
    });
    return values;
  }

  // ---- 이슈 폼 prefill URL 생성 ----
  function buildIssueUrl(values) {
    const params = new URLSearchParams();
    params.set("template", IS_EN && cfg.templateEn ? cfg.templateEn : template);
    const name = values["dataset-name"] || "";
    params.set("title", `${t("[데이터셋검토]")} ${name}`.trim());
    fieldIds.forEach((id) => {
      if (values[id]) params.set(id, values[id]);
    });
    return issueFormUrl(params);
  }

  // GitHub 는 주소가 너무 길면 이슈 작성 화면 대신 오류를 보여준다(한글은 주소에서 한 글자가 9자). 가장 긴 칸부터 줄여서 맞추고,
  // 잘린 칸은 openIssueForm 이 전체 내용을 복사할 수 있게 보여준다.
  const MAX_ISSUE_URL = 5800;
  function issueFormUrl(params) {
    const url = () => `${repoUrl}/issues/new?${params.toString()}`;
    const full = new Map(params);
    const mark = "\n" + t("(이하 생략 — 전체 내용을 이 칸에 붙여 넣어 주세요)");
    const cut = new Set();
    while (url().length > MAX_ISSUE_URL) {
      const [id] = [...params].filter(([k]) => k !== "template").sort((a, b) => encodeURIComponent(b[1]).length - encodeURIComponent(a[1]).length)[0];
      const kept = [...(cut.has(id) ? params.get(id).slice(0, -mark.length) : params.get(id))];
      if (kept.length < 20) break;
      cut.add(id);
      params.set(id, kept.slice(0, Math.floor(kept.length * 0.9)).join("") + mark);
    }
    return { url: url(), cut: [...cut].map((id) => full.get(id)) };
  }

  // 이슈 작성 화면을 새 창으로 연다. 팝업이 막히면 아무 일도 없는 것처럼 보이므로 직접 여는 링크를 함께 남긴다.
  function openIssueForm({ url, cut }, noticeId, unchecked, warnings = []) {
    window.open(url, "_blank", "noopener");
    const el = $(noticeId);
    if (!el) return;
    el.dataset.stale = "1"; // 입력을 고치면 이 안내의 주소는 옛 내용이 되므로 지운다
    el.innerHTML =
      `<div class="dup-card">` +
      (unchecked ? `<p class="read-warn">⚠️ 이미 검토된 데이터셋인지 확인하지 못했습니다. 등록하기 전에 '검토 결과' 메뉴에서 이름을 검색해 보세요.</p>` : "") +
      warnings.map((text) => `<p class="read-warn">${escapeHtml(text)}</p>`).join("") +
      `<p>GitHub 이슈 작성 화면을 새 창으로 열었습니다. 내용을 확인하고 등록하면 검토가 시작됩니다.</p>` +
      `<p class="dim">보통 1~3분 뒤 그 이슈에 결과가 댓글로 등록되고 GitHub 알림이 옵니다.</p>` +
      (cut.length ? `<p class="read-warn">⚠️ 입력한 내용이 길어 작성 화면에는 앞부분만 들어갔습니다. 아래 전체 내용을 복사해 해당 칸에 붙여 넣어 주세요.</p>` +
        cut.map((v) => `<textarea class="full-text" rows="4" readonly aria-label="${escapeHtml(t("전체 내용"))}">${escapeHtml(v)}</textarea>` +
          `<button type="button" class="btn ghost small copy-full">복사</button>`).join("") : "") +
      `<div class="dup-actions"><a class="btn ghost small" href="${escapeHtml(url)}" target="_blank" rel="noopener">창이 열리지 않았다면 여기를 누르세요 →</a></div></div>`;
    el.hidden = false;
    el.querySelectorAll(".copy-full").forEach((btn) => btn.addEventListener("click", async () => {
      const box = btn.previousElementSibling;
      if (await copyText(box.value)) btn.textContent = t("✅ 복사됨");
      else { box.focus(); box.select(); }
    }));
  }

  // ---- 중복(이미 검토됨) 감지 ----
  // 데이터셋 명칭을 비교용으로 정규화(공백 정리 + 소문자화).
  function normalizeName(s) {
    return String(s || "").trim().toLowerCase().replace(/\s+/g, " ");
  }
  // 표기 차이(공백·밑줄·하이픈)를 무시한 비교용 이름. 예) "HH RLHF" = "hh-rlhf"
  function compactName(s) {
    return normalizeName(s).replace(/[\s_-]+/g, "");
  }
  // 널리 쓰는 다른 이름(비교용 이름 → 대표 이름)
  const NAME_ALIASES = { coco: "mscoco", microsoftcoco: "mscoco", commonobjectsincontext: "mscoco", microsoftcommonobjectsincontext: "mscoco" };
  // 같은 데이터셋을 가리키는 이름들. "MBPP (Mostly Basic Python Programming)" 은 약어와 풀이 어느 쪽으로도 찾는다.
  // 괄호 안이 풀이나 약어가 아니면("YODAS (subset #1)") 나누지 않는다. 일부만 검토한 것을 전체의 검토로 보지 않게 한다.
  function nameKeys(s) {
    const names = [String(s || "").trim()];
    const m = /^(.{3,}?)\s*\(([^()]{3,})\)$/.exec(names[0]);
    if (m) {
      const [base, inner] = [m[1].replace(/^the\s+/i, ""), m[2].replace(/^the\s+/i, "")];
      const spells = (short, long) => { // 약어의 글자가 풀이에 차례로 나오는가
        let i = 0;
        for (const c of long.toLowerCase()) if (c === short[i]) i += 1;
        return i === short.length && short[0] === long[0].toLowerCase();
      };
      const initials = base.split(/\s+/).map((w) => w[0]).join("").toLowerCase();
      if (/^[A-Za-z]{3,}$/.test(base.replace(/[\s_-]+/g, "")) && inner.length > base.length && spells(compactName(base), inner)) names.push(m[1], inner);
      else if (inner.length < base.length && initials === inner.toLowerCase()) names.push(m[1], inner);
    }
    return [...new Set(names.map(compactName).map((k) => (Object.prototype.hasOwnProperty.call(NAME_ALIASES, k) ? NAME_ALIASES[k] : k)).filter(Boolean))];
  }
  function sameName(a, b) {
    const keys = nameKeys(b);
    return nameKeys(a).some((k) => keys.includes(k));
  }
  // 나중에 작성된 검토가 먼저. 오래된 이슈를 재검토하면 번호가 작아도 그 결과가 최신이다.
  function newerFirst(a, b) {
    const at = (r) => String(r.reviewed_at || r.created_at || "");
    return (at(a) < at(b) ? 1 : at(a) > at(b) ? -1 : 0) || b.issue - a.issue;
  }

  // 입력한 이름과 비슷한, 이미 검토된 데이터셋(정확히 같은 이름 → 앞부분 일치 → 최신순).
  function similarReviews(rows, name, limit) {
    const q = compactName(name);
    if (q.length < 2) return [];
    const rank = (r) => {
      const key = compactName(r.dataset);
      if (key === q || sameName(r.dataset, name)) return 0;
      if (key.startsWith(q)) return 1;
      // 입력이 더 긴 경우(예: "Anthropic/hh-rlhf")는 짧은 이름이 우연히 걸리지 않게 4자 이상만 본다.
      return key.includes(q) || (key.length >= 4 && q.includes(key)) ? 2 : -1;
    };
    return rows.filter((r) => r.verdict && rank(r) >= 0)
      .sort((a, b) => rank(a) - rank(b) || newerFirst(a, b)).slice(0, limit);
  }

  // 자동 확인 기록(저장소 라이선스 대조 licenses.json, 출처 링크 확인 sources.json)을 행에 붙인다. 참고 정보라 없거나 늦으면 그냥 진행한다.
  function fetchChecks() {
    const late = new Promise((done) => setTimeout(() => done(null), 5000));
    return Promise.all(["licenses", "sources"].map((name) => Promise.race([late,
      fetch(`data/${name}.json`, { cache: "no-cache" }).then((res) => (res.ok ? res.json() : null)).catch(() => null)])));
  }
  const rowsOf = (data) => (data && Array.isArray(data.rows) ? data.rows.filter((r) => r && typeof r === "object") : []);
  function attachChecks(rows, [licenses, sources]) {
    attachLicenses(rows, licenses);
    const byIssue = new Map(rowsOf(sources).map((s) => [s.issue, s.problems]));
    rows.forEach((r) => {
      r.badSources = [].concat(byIssue.get(r.issue) || []).filter((p) => p && SOURCE_PROBLEMS[p.kind]);
      r.source_problems = r.badSources.map((p) => `${p.kind}: ${p.url}${p.title ? ` (${p.title})` : ""}`).join(" | ");
    });
    return rows;
  }
  function attachLicenses(rows, checks) {
    const byIssue = new Map(rowsOf(checks).map((c) => [c.issue, c]));
    rows.forEach((r) => {
      const c = byIssue.get(r.issue);
      if (!c || !LICENSE_CHECKS[c.result]) return;
      r.licenseCheck = c;
      r.license_live = c.license || "";
      r.license_match = c.result;
    });
    return rows;
  }

  // 집계 JSON({ rows, exportedAt }). 여러 화면이 함께 쓰므로 한 번만 받고, 실패하면 다음 호출 때 다시 시도한다.
  let reviewDataPromise = null;
  function loadReviewData(force) {
    if (!reviewDataPromise || force) {
      const checks = fetchChecks();
      reviewDataPromise = fetch("data/reviews.json", { cache: "no-cache" })
        .then((res) => {
          if (!res.ok) throw new Error("reviews.json " + res.status);
          return res.json();
        })
        // 구버전(JSON 배열)과 신버전({ exported_at, rows })을 모두 지원한다.
        .then((data) => checks.then((c) => ({
          rows: attachChecks(Array.isArray(data) ? data : (data && Array.isArray(data.rows) ? data.rows : []), c),
          exportedAt: (data && data.exported_at) || "",
        })))
        .catch((e) => { reviewDataPromise = null; throw e; });
    }
    return reviewDataPromise;
  }
  const loadReviewRows = (force) => loadReviewData(force).then((d) => d.rows);

  // 불러오지 못한 것을 '결과가 없음'으로 오해하지 않게, 실패했다고 알리고 다시 시도하게 한다.
  function loadFailed(box, retry, links) {
    box.innerHTML = `<p class="dim">집계 데이터를 불러오지 못했습니다. 잠시 후 다시 시도하세요.</p>` +
      `<p><button type="button" class="btn ghost small">다시 시도</button></p>${links}`;
    box.querySelector("button").addEventListener("click", retry);
  }

  function verdictBadge(verdict) {
    const vm = verdictMeta(verdict);
    return `<span class="vbadge ${vm.cls}">${vm.icon} ${vm.key}</span>`;
  }
  // '사용 가능' 이지만 소송 여부를 조사하지 못한 검토. 판정만 보고 안심하지 않도록 함께 표시한다.
  function litigationCaution(r) {
    return r.verdict === "사용 가능" && r.litigation === "확인 불가";
  }

  // 판정 옆에 붙이는 주의 표시. 검토 결과 목록과 '이미 검토된 데이터셋' 안내가 함께 쓴다.
  function cautionBadges(r) {
    return [
      r.evidence === "없음" && "⚠️ 근거 조회 없음",
      r.license_match === "더 엄격" && "⚠️ 라이선스 확인 필요",
      r.badSources && r.badSources.length && "⚠️ 출처 확인 필요",
      r.verdict_gap && "🔎 항목 판단이 더 엄격",
      r.previous_verdict && "🔁 재검토로 판정 변경",
      r.concerns && "🔎 내용 점검 필요",
      litigationCaution(r) && "⚖️ 소송 미확인",
      r.litigation === "있음" && { "소송": "⚖️ 소송 보고", "관련 소송": "⚖️ 관련 소송", "분쟁 이력": "⚖️ 분쟁 이력" }[litKindOf(r)],
    ].filter(Boolean).map((text) => `<span class="lit-caution">${text}</span>`).join("");
  }

  // 텍스트에 적힌 Hugging Face 데이터셋 저장소("owner/name", 소문자) 목록
  function hfRepos(text) {
    return [...String(text || "").matchAll(/huggingface\.co\/datasets\/([\w.-]+\/[\w.-]+)/gi)]
      .map((m) => m[1].toLowerCase().replace(/\.+$/, ""));
  }

  // 이슈 제목 "[데이터셋검토] {명칭}"(구: "[검토]")에서 데이터셋 명칭만 추출.
  function datasetFromTitle(title) {
    const m = /^\s*\[(?:데이터셋검토|검토|Dataset ?Review)\]\s*(.*)$/i.exec(String(title || ""));
    return (m ? m[1] : String(title || "")).trim();
  }

  // 같은 데이터셋이 이미 검토되어 GitHub 이슈로 등록되어 있으면 그 이슈 정보를 반환.
  // 우선순위: (1) 라이브 이슈 API(가장 최신) → (2) data/reviews.json(동일 출처·한도 무관 폴백).
  // 집계를 조회하지 못하면 "unknown" 을 반환해 신규 이슈 생성을 그대로 진행한다(조회 실패로
  // 사용자를 막지 않기 위함).
  // 이름이 달라도 같은 Hugging Face 저장소면 같은 데이터셋으로 본다(sameRepo).
  async function findExistingIssue(name, repoText) {
    // 명칭 칸에 "openai/gsm8k" 나 주소를 적은 경우에도 저장소와 이름을 알아본다.
    const [entry] = lookupEntries(name);
    const target = compactName(name);
    if (!target || !entry) return null;
    const isSame = (dataset) => sameName(dataset, name) || (!entry.repo && sameName(dataset, entry.name));

    // (1) 라이브 이슈 목록 (state=all: 열림/닫힘 모두 포함)
    try {
      const api = `https://api.github.com/repos/${owner}/${repo}/issues?labels=${encodeURIComponent(
        label
      )}&state=all&per_page=100&sort=created&direction=desc`;
      const res = await fetch(api, { headers: apiHeaders(), signal: AbortSignal.timeout(2500) });
      if (res.ok) {
        const issues = await res.json();
        const hits = (issues || [])
          .filter((i) => !i.pull_request && isSame(datasetFromTitle(i.title)));
        const hit = hits.find((i) => issueStatus(i.labels) === "reviewed") || hits[0]; // 결과가 있는 이슈를 먼저 안내
        if (hit) return { number: hit.number, title: hit.title, url: hit.html_url, status: issueStatus(hit.labels) };
      }
    } catch (e) {
      /* 아래 JSON 폴백 사용 */
    }

    // (2) 자동 집계 JSON 폴백 (라이브 API 실패·한도 초과·100건 초과 대비)
    try {
      const rows = await loadReviewRows();
      const repos = [...hfRepos(repoText), entry.repo].filter(Boolean);
      const named = rows.filter((r) => isSame(r.dataset) || (entry.repo && !r.hf_repo && sameName(r.dataset, entry.name))).sort(newerFirst);
      const byName = named.find((r) => r.verdict) || named[0];
      const hit = byName || rows.find((r) => r.verdict && r.hf_repo && repos.includes(r.hf_repo.toLowerCase()));
      if (hit) {
        return {
          number: hit.issue,
          title: hit.dataset ? `${t("[데이터셋검토]")} ${hit.dataset}` : `#${hit.issue}`,
          url: hit.url || `${repoUrl}/issues/${hit.issue}`,
          sameRepo: byName ? "" : hit.hf_repo,
          status: hit.verdict ? "reviewed" : hit.status || "pending",
        };
      }
    } catch (e) {
      return "unknown"; // 확인하지 못했다. 신규 생성은 막지 않되 그 사실을 알린다
    }

    return null;
  }

  function clearRequestNotice() {
    const el = $("#request-notice");
    if (el) {
      el.hidden = true;
      el.innerHTML = "";
      el.dataset.stale = "";
    }
  }

  // 이미 이슈가 있을 때의 안내. 아직 결과가 없는 이슈를 '검토됨'이라고 하지 않는다.
  const RETRY_GUIDE = `<p>다시 검토하려면 위 이슈로 이동해 <code>/재검토</code> 라고 댓글을 다세요. ` +
    `이슈를 등록한 사람과 저장소 구성원이 쓸 수 있으며, 바로 재검토가 시작됩니다.</p>`;
  const EXISTING = {
    reviewed: {
      title: "🐶 이미 검토된 데이터셋이에요", action: "이슈로 이동해 재검토 →", guide: RETRY_GUIDE,
      text: `이 데이터셋은 이미 검토되어 GitHub 이슈에 등록되어 있습니다. ` +
        `중복 검토(무료 쿼터 낭비)를 막기 위해 <strong>새 이슈를 생성하지 않았습니다.</strong>`,
    },
    "review-failed": {
      title: "⚠️ 이미 요청됐지만 검토를 마치지 못한 데이터셋이에요", action: "이슈로 이동해 재검토 →", guide: RETRY_GUIDE,
      text: `아직 검토 결과가 없습니다. 새 이슈를 만들지 말고 아래 이슈에서 다시 검토해 주세요.`,
    },
    reviewing: {
      title: "⏳ 지금 검토 중인 데이터셋이에요", action: "이슈로 이동 →", guide: "",
      text: `검토가 끝나면 아래 이슈에 결과가 댓글로 올라옵니다. <strong>새 이슈를 생성하지 않았습니다.</strong>`,
    },
    pending: {
      title: "🕒 이미 검토를 요청한 데이터셋이에요", action: "이슈로 이동 →", guide: RETRY_GUIDE,
      text: `아직 검토 결과가 없습니다. 새 이슈를 만들지 말고 아래 이슈에서 진행 상황을 확인해 주세요.`,
    },
  };

  // 이미 검토된 데이터셋일 때: 신규 이슈를 만들지 않고, 기존 이슈 주소와
  // 재검토 방법을 보여준다.
  function showDuplicateNotice(existing) {
    const el = $("#request-notice");
    if (!el) return;
    el.dataset.stale = "";
    const url = escapeHtml(existing.url || "#");
    const title = escapeHtml(existing.title || `#${existing.number}`);
    const say = EXISTING[existing.status] || EXISTING.reviewed;
    el.innerHTML =
      `<div class="dup-card">` +
      `<h3>${say.title}</h3>` +
      `<p>${say.text}</p>` +
      `<p class="dup-issue">📌 등록된 이슈: ` +
      `<a href="${url}" target="_blank" rel="noopener">#${existing.number} ${title}</a></p>` +
      (existing.sameRepo ? `<p><span>이름은 다르지만 같은 저장소를 검토한 결과입니다:</span> <code>${escapeHtml(existing.sameRepo)}</code></p>` : "") +
      `<div id="dup-verdict"></div>` +
      say.guide +
      `<div class="dup-actions">` +
      `<a class="btn primary small" href="${url}" target="_blank" rel="noopener">${say.action}</a>` +
      `<button type="button" id="dup-force" class="btn ghost small">그래도 새 이슈로 요청</button>` +
      `</div>` +
      `<p class="dim dup-hint">※ 동명의 다른 데이터셋이라면 ‘그래도 새 이슈로 요청’ 으로 새로 등록할 수 있습니다.</p>` +
      `</div>`;
    el.hidden = false;
    // 재검토 없이도 결론을 바로 볼 수 있게 기존 판정을 함께 보여준다(집계에 아직 없으면 생략).
    loadReviewRows().then((rows) => {
      const row = rows.find((r) => r.issue === existing.number && r.verdict);
      const box = $("#dup-verdict");
      if (row && box) box.innerHTML = suggestionHtml(row);
    }).catch(() => {});
    const force = $("#dup-force");
    if (force) {
      force.addEventListener("click", () => openIssueForm(buildIssueUrl(collectValues()), "#request-notice")); // 안내를 본 뒤 고친 내용도 넣는다
    }
    if (typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  // 이미 검토된 데이터셋 한 줄: 이름 · 판정 · 소송 주의 · 대시보드 링크
  function suggestionHtml(r) {
    const link = "#dashboard/table?" + new URLSearchParams({ q: "#" + r.issue });
    return (
      `<a class="suggest-row" href="${escapeHtml(link)}">` +
      `<span class="suggest-name">${escapeHtml(r.dataset)}</span>${verdictBadge(r.verdict)}` +
      cautionBadges(r) +
      `<span class="dim">${r.created_at ? new Date(r.created_at).toLocaleDateString(LOCALE) : ""}</span></a>`
    );
  }

  let suggestTimer = 0;
  function updateSuggestions() {
    const box = $("#name-suggest");
    const input = document.getElementById("dataset-name");
    if (!box || !input) return;
    const name = input.value;
    loadReviewRows().then((rows) => {
      if (input.value !== name) return; // 그사이 더 입력했으면 다음 호출이 그린다
      const hits = similarReviews(rows, name, 5);
      box.hidden = !hits.length;
      box.innerHTML = hits.length
        ? `<p class="dim">이미 검토된 비슷한 데이터셋입니다. 누르면 결과를 바로 볼 수 있습니다.</p>${hits.map(suggestionHtml).join("")}`
        : "";
    }).catch(() => { box.hidden = true; }); // 집계를 못 받아도 검토 요청은 그대로 가능
  }

  // ---- 대시보드 첫 화면의 빠른 조회: 이름이나 주소를 입력하면 판정을 바로 보여준다 ----
  const requestLink = (name, url) => "#request?" + new URLSearchParams({ name, repo: url });
  const quickInput = $("#quick-input");
  let quickTimer = 0;
  function runQuickFind(open) {
    clearTimeout(quickTimer);
    const box = $("#quick-result");
    const [entry] = lookupEntries(quickInput.value);
    if (!entry || compactName(entry.input).length < 2) { box.innerHTML = ""; return; }
    const term = quickInput.value;
    if (!box.innerHTML) box.innerHTML = '<p class="dim">불러오는 중…</p>';
    loadReviewRows().then((rows) => {
      if (quickInput.value !== term) return; // 그사이 더 입력했으면 다음 호출이 그린다
      const { hit, waiting } = lookupOne(rows, entry);
      const more = similarReviews(rows, entry.name, 6).filter((r) => r !== hit);
      box.innerHTML = (hit ? suggestionHtml(hit) : waiting
        ? `<p><span>🕒 요청했지만 아직 결과가 없습니다.</span> <a href="${escapeHtml(waiting.url || `${repoUrl}/issues/${waiting.issue}`)}" target="_blank" rel="noopener">#${waiting.issue}</a></p>`
        : `<p><span>${more.length ? "이름이 같은 검토는 없습니다." : "검토한 적이 없습니다."}</span> <a href="${escapeHtml(requestLink(entry.name === entry.url ? "" : entry.name, entry.url))}">검토 요청 →</a></p>`) +
        (more.length ? `<p class="dim">이름이 비슷한 검토입니다. 같은 데이터셋인지 확인하세요.</p>${more.slice(0, 5).map(suggestionHtml).join("")}` : "");
      if (open && hit) box.querySelector(".suggest-row").click(); // 비슷한 이름은 다른 데이터셋이므로 바로 열지 않는다
    }).catch(() => { box.innerHTML = '<p class="dim">집계 데이터를 불러오지 못했습니다. 잠시 후 다시 시도하세요.</p>'; });
  }
  if (quickInput) {
    quickInput.addEventListener("input", () => { clearTimeout(quickTimer); quickTimer = setTimeout(() => runQuickFind(), 150); });
    quickInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing && quickInput.value.trim()) runQuickFind(true);
    });
  }

  // #request?name=…&repo=… 로 열면 명칭·저장소 칸을 채운다(여러 개 조회의 '검토 요청' 링크, 사내 위키 링크 등).
  function prefillRequest(p) {
    if (!p.get("name") && !p.get("repo")) return;
    // 링크에 없는 칸은 비운다. 앞서 쓰던 다른 데이터셋의 주소·논문·설명이 남으면 서로 다른 데이터셋이 섞인 요청이 된다.
    const want = { "dataset-name": p.get("name") || "", "dataset-repo-url": p.get("repo") || "" };
    const now = collectValues();
    // 링크에 적힌 값이 이미 들어 있으면 같은 데이터셋이다. 이어서 적은 주소·설명을 지우지 않는다.
    if (Object.keys(want).every((id) => (!want[id] && now["dataset-name"]) || now[id] === want[id].trim())) { history.replaceState(null, "", "#request"); return; }
    fieldIds.forEach((id) => {
      const el = document.getElementById(id);
      if (!el || el.tagName === "SELECT") return;
      el.value = want[id] || "";
      el.dispatchEvent(new Event("input", { bubbles: true }));
    });
    history.replaceState(null, "", "#request"); // 새로고침할 때 고쳐 쓴 내용을 다시 덮지 않게 한다
  }

  // ---- 저장소 주소 확인 ----
  // 주소를 적으면 저장소가 있는지와 표시된 라이선스를 제출 전에 보여주고, 주소가 없으면 이름으로 찾아 채울 수 있게 한다.
  // 이름만 적었을 때는 버튼을 눌러야 조회한다(입력 중인 글을 외부로 보내지 않는다).
  const HUB = "https://huggingface.co";
  const repoBox = $("#dataset-repo-url"), repoCheck = $("#repo-check"), paperBox = $("#paper-urls");
  const hubGet = (path) => fetch(`${HUB}/api/${path}`, { signal: AbortSignal.timeout(6000) });
  let repoTimer = 0, repoTurn = 0;

  function sayRepo(kind, html) {
    repoCheck.innerHTML = html ? `<div class="url-check ${kind}">${html}</div>` : "";
    repoCheck.hidden = !html;
  }
  const fillButton = (target, value, label) =>
    `<button type="button" class="btn ghost small" data-fill="${target}" data-value="${escapeHtml(value)}">${escapeHtml(label)}</button>`;

  function hubLicenseText(licenses, gated) {
    const names = [].concat(licenses || []).map(String).filter(Boolean);
    const all = names.join(", ");
    return [
      !names.length ? t("저장소에 라이선스 표시가 없습니다. 공식 홈페이지나 논문 주소를 함께 적으면 검토가 정확해집니다.")
        : t("표시된 라이선스: {license}", { license: all }),
      /(^|[-\s,])nc([-\s,]|$)/i.test(all) && t("비상업 조건이 있습니다."),
      /(^|[-\s,])nd([-\s,]|$)/i.test(all) && t("변경 금지 조건이 있습니다."),
      /^(other|unknown)$/i.test(all) && t("별도 약관이므로 저장소에서 내용을 직접 확인하세요."),
      gated && t("이용 신청이 필요한 저장소입니다."),
    ].filter(Boolean).join(" ");
  }

  // 자주 쓰는 저장소 주소를 한두 글자 잘못 적은 것("hugginface.co")을 찾는다. 비슷하지만 실제로 있는 곳은 뺀다.
  const KNOWN_HOSTS = ["huggingface.co", "github.com", "kaggle.com", "zenodo.org", "arxiv.org"];
  function hostTypo(text) {
    const hosts = (text.match(/(?:https?:\/\/)?(?:[\w-]+\.)+[a-z]{2,}(?=[/\s?#]|$)/gi) || []).map((h) => h.replace(/^https?:\/\//i, "").replace(/^www\./i, "").toLowerCase());
    const distance = (a, b) => {
      let row = [...Array(b.length + 1).keys()];
      for (let i = 1; i <= a.length; i++) {
        const next = [i];
        for (let j = 1; j <= b.length; j++) next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
        row = next;
      }
      return row[b.length];
    };
    for (const host of hosts) {
      if (KNOWN_HOSTS.includes(host) || ["gitlab.com", "github.io"].includes(host)) continue;
      const want = KNOWN_HOSTS.find((k) => distance(host, k) <= 2);
      if (want) return { host, want };
    }
    return null;
  }

  async function checkRepoUrl() {
    const turn = ++repoTurn;
    const text = repoBox.value.trim();
    const [, id] = /huggingface\.co\/datasets\/([\w.-]+(?:\/[\w.-]+)?)/i.exec(text) || [];
    if (!text) {
      const name = document.getElementById("dataset-name").value.trim();
      sayRepo("info", compactName(name).length < 3 ? "" :
        `<span>저장소 주소가 있으면 검토가 정확해집니다.</span> <button type="button" class="btn ghost small" id="repo-search">🔎 이 이름으로 Hugging Face 에서 찾기</button>`);
      return;
    }
    const typo = hostTypo(text);
    if (typo) {
      sayRepo("warn", escapeHtml(t("⚠️ {host} 는 {want} 의 오타로 보입니다. 주소를 확인하세요.", typo)));
      return;
    }
    if (!/https?:\/\/\S|[\w-]\.[a-z]{2,}\/\S/i.test(text)) {
      sayRepo("warn", t("⚠️ 저장소 주소가 아닙니다. https:// 로 시작하는 주소를 적어 주세요."));
      return;
    }
    if (!id) {
      sayRepo("warn", /huggingface\.co\/(?!papers\/|datasets\/?$)[\w.-]+/i.test(text)
        ? t("⚠️ 데이터셋 주소가 아닙니다. Hugging Face 데이터셋은 https://huggingface.co/datasets/… 로 시작합니다.") : "");
      return;
    }
    let res, data;
    try {
      res = await hubGet(`datasets/${id}?expand[]=cardData&expand[]=gated&expand[]=tags`);
      data = res.ok ? await res.json() : null;
    } catch (e) { /* 확인하지 못해도 요청은 그대로 할 수 있다 */ }
    if (turn !== repoTurn) return; // 그사이 주소를 고쳤다
    if (data) {
      const papers = paperBox.value.trim() ? [] : (data.tags || []).map((tag) => (/^arxiv:(\d{4}\.\d{4,5})$/.exec(tag) || [])[1]).filter(Boolean).slice(0, 2);
      sayRepo("ok", escapeHtml(`✅ ${t("저장소를 찾았습니다.")} ${hubLicenseText((data.cardData || {}).license, data.gated)}`) +
        (papers.length ? `<div class="repo-more"><span>저장소에 적힌 논문입니다. 이 데이터셋의 논문이면 눌러서 추가하세요.</span> ` +
          papers.map((p) => fillButton("paper-urls", `https://arxiv.org/abs/${p}`, `📄 arXiv ${p}`)).join(" ") + `</div>` : ""));
    } else if (res && (res.status === 401 || res.status === 404)) { // Hugging Face 는 없는 저장소에도 401 을 준다
      sayRepo("warn", t("⚠️ Hugging Face 에서 이 저장소를 찾을 수 없습니다. 주소에 오타가 없는지 확인하세요(비공개 저장소일 수도 있습니다)."));
    } else sayRepo("", "");
  }

  async function searchRepo() {
    const turn = ++repoTurn;
    const name = document.getElementById("dataset-name").value.trim();
    sayRepo("info", "<span>찾는 중…</span>");
    let rows = null;
    try {
      const res = await hubGet("datasets?" + new URLSearchParams({ search: name, limit: 30, sort: "downloads", direction: -1 }));
      if (res.ok) rows = await res.json();
    } catch (e) { /* 아래에서 안내한다 */ }
    if (turn !== repoTurn) return;
    const want = compactName(name.split("/").pop());
    // 이름이 절반 넘게 겹치는 저장소만, 비슷한 순서로 보여준다. 나머지는 대개 파생 데이터셋이다.
    const near = (Array.isArray(rows) ? rows : []).filter((r) => r && /^[\w.-]+(\/[\w.-]+)?$/.test(r.id)).map((r) => {
      const key = compactName(r.id.split("/").pop());
      return { r, score: key.includes(want) || want.includes(key) ? Math.min(key.length, want.length) / Math.max(key.length, want.length) : 0 };
    }).filter((x) => x.score > 0.5).sort((a, b) => b.score - a.score || (b.r.downloads || 0) - (a.r.downloads || 0)).slice(0, 4);
    if (!rows) sayRepo("warn", t("⚠️ Hugging Face 를 조회하지 못했습니다. 주소를 직접 적어 주세요."));
    else if (!near.length) sayRepo("info", t("이름이 비슷한 저장소가 없습니다. 공식 홈페이지·GitHub·논문 주소를 적어 주세요."));
    else sayRepo("info", `<span>공식 배포처가 맞는 것을 누르면 주소가 채워집니다. 이름만 같은 다른 데이터셋일 수 있습니다.</span><div class="repo-more">` +
      near.map(({ r }) => `<span class="repo-hit">${fillButton("dataset-repo-url", `${HUB}/datasets/${r.id}`, r.id)} ` +
        `<a href="${HUB}/datasets/${escapeHtml(r.id)}" target="_blank" rel="noopener">열어 보기 ↗</a> ` +
        `<span class="dim">${escapeHtml(t("다운로드 {n}", { n: Number(r.downloads || 0).toLocaleString(LOCALE) }))}</span></span>`).join("") + `</div>`);
  }

  if (repoBox && repoCheck && paperBox) {
    const later = () => { clearTimeout(repoTimer); repoTimer = setTimeout(checkRepoUrl, 400); };
    repoBox.addEventListener("input", later);
    document.getElementById("dataset-name").addEventListener("input", () => { if (!repoBox.value.trim()) later(); });
    repoCheck.addEventListener("click", (e) => {
      const btn = e.target.closest("button");
      if (!btn) return;
      if (btn.id === "repo-search") { searchRepo(); return; }
      const field = document.getElementById(btn.dataset.fill);
      field.value = [field.value.trim(), btn.dataset.value].filter(Boolean).join("\n");
      btn.disabled = true;
      field.dispatchEvent(new Event("input", { bubbles: true }));
      if (field !== repoBox) checkRepoUrl(); // 이미 넣은 논문은 더 권하지 않는다
      field.focus();
    });
  }

  // 입력란 아래에 떠 있는 주의 문구. 제출한 뒤의 안내에서 한 번 더 보여준다.
  const shownWarning = (selector) => {
    const el = $(selector);
    return el && !el.hidden && el.textContent.trim() ? [el.textContent.trim()] : [];
  };

  // ---- 제출 ----
  const form = $("#review-form");
  if (form) {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const values = collectValues();
      const name = values["dataset-name"];
      if (!name) {
        alert(t("데이터셋 명칭을 입력해 주세요."));
        return;
      }
      clearRequestNotice();
      const submitBtn = form.querySelector('button[type="submit"]');
      const prevLabel = submitBtn ? submitBtn.textContent : "";
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "이미 검토됐는지 확인 중…";
      }
      let existing = null;
      try {
        // 확인이 늦어지면 브라우저가 새 창을 막으므로(클릭 후 약 5초) 그 전에 그냥 진행한다.
        const late = new Promise((done) => setTimeout(() => done("unknown"), 4000));
        existing = await Promise.race([findExistingIssue(name, values["dataset-repo-url"]), late]);
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = prevLabel;
        }
      }
      if (existing && existing !== "unknown") {
        // 이미 검토된 데이터셋 → 신규 이슈 생성 없이 재검토 안내
        showDuplicateNotice(existing);
        return;
      }
      openIssueForm(buildIssueUrl(collectValues()), "#request-notice", existing === "unknown", shownWarning("#repo-check .url-check.warn"));
    });
    // 저장소를 바꾸면 다른 데이터셋일 수 있으므로 중복 안내를 지운다(명칭은 아래에서 처리한다).
    form.addEventListener("input", (e) => {
      if (e.target.id === "dataset-repo-url" || $("#request-notice").dataset.stale) clearRequestNotice();
    });
  }

  // 데이터셋 명칭을 수정하면 이전 중복 안내를 지운다(다른 데이터셋일 수 있으므로).
  const datasetNameInput = document.getElementById("dataset-name");
  if (datasetNameInput) {
    datasetNameInput.addEventListener("input", () => {
      clearRequestNotice();
      clearTimeout(suggestTimer);
      suggestTimer = setTimeout(updateSuggestions, 200);
    });
  }

  // ---- 미리보기 ----
  // 펼쳐 둔 미리보기는 입력을 고치는 대로 따라 바뀐다.
  function bindPreview(button, box, form, lines) {
    if (!button || !box || !form) return;
    const draw = () => { if (box.open) box.querySelector("pre").textContent = lines().join("\n"); };
    button.addEventListener("click", () => { box.open = true; draw(); });
    box.addEventListener("toggle", draw);
    form.addEventListener("input", draw);
  }
  bindPreview($("#preview-btn"), $("#preview"), form, () => {
      const values = collectValues();
      return [
        `${t("제목")}: ${t("[데이터셋검토]")} ${values["dataset-name"] || ""}`,
        "",
        `${t("데이터셋 명칭")}: ${values["dataset-name"] || t("(미입력)")}`,
        `${t("설명 (Description)")}: ${values["extra-notes"] || "-"}`,
        `${t("데이터셋 저장소")}: ${values["dataset-repo-url"] || "-"}`,
        `${t("관련 / 원본 데이터셋")}: ${values["related-datasets"] || "-"}`,
        `${t("논문 주소")}: ${values["paper-urls"] || "-"}`,
        `${t("소스코드 저장소")}: ${values["code-repo-url"] || "-"}`,
        `${t("관련 소송 (CourtListener)")}: ${values["litigation-url"] || "-"}`,
      ];
  });

  // ---- Reset: 입력 내용을 비우고 해당 검토 요청 페이지(#request / #paper-request)로 새로 접속 ----
  document.querySelectorAll("[data-reset-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const form = document.getElementById(btn.dataset.resetForm);
      if (form) form.reset(); // 새로고침 시 브라우저의 입력값 복원 방지
      // 새로고침 후 이전 스크롤 위치가 복원되지 않고 페이지 맨 위에서 시작하도록 한다.
      if ("scrollRestoration" in history) history.scrollRestoration = "manual";
      window.scrollTo(0, 0);
      location.href = tabUrl(btn.dataset.resetTab);
      location.reload(); // 해시만 바뀌면 페이지가 다시 로드되지 않으므로 강제 새로고침
    });
  });

  // ═══════════════ 논문 리뷰 (paper) ═══════════════
  const paperTemplate = cfg.paperTemplate || "paper-review.yml";
  const paperLabel = cfg.paperLabel || "paper-review";

  function paperValues() {
    return {
      title: (document.getElementById("paper-title") || {}).value ?
        document.getElementById("paper-title").value.trim() : "",
      url: (document.getElementById("paper-url") || {}).value ?
        document.getElementById("paper-url").value.trim() : "",
      attach: !!($("#paper-attach") || {}).checked,
      notes: (document.getElementById("paper-extra-notes") || {}).value ?
        document.getElementById("paper-extra-notes").value.trim() : "",
    };
  }
  // 이슈 폼(paper-review.yml) prefill URL. 필드 id: paper-title / paper-url / extra-notes
  function buildPaperIssueUrl(v) {
    const params = new URLSearchParams();
    params.set("template", IS_EN && cfg.paperTemplateEn ? cfg.paperTemplateEn : paperTemplate);
    params.set("title", `${t("[논문검토]")} ${v.title || ""}`.trim());
    if (v.title) params.set("paper-title", v.title);
    if (v.url || v.attach) params.set("paper-url", v.url || t("(주소 없음 — 설명 칸에 PDF 첨부)"));
    if (v.notes) params.set("extra-notes", v.notes);
    return issueFormUrl(params);
  }

  const paperForm = $("#paper-form");
  if (paperForm) {
    paperForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const v = paperValues();
      if (!v.url && !v.attach) {
        alert(t("논문 PDF 또는 웹사이트 URL 을 입력해 주세요."));
        return;
      }
      openIssueForm(buildPaperIssueUrl(v), "#paper-notice", false, v.attach
        ? [t("📎 등록하기 전에 작성 화면의 설명 칸에 논문 PDF 파일을 끌어다 놓아 첨부해 주세요. 첨부하지 않으면 검토할 수 없습니다.")]
        : shownWarning("#paper-url-check.warn"));
    });
    const attach = $("#paper-attach");
    if (attach) attach.addEventListener("change", () => { $("#paper-url").required = !attach.checked; });
    paperForm.addEventListener("input", () => {
      const el = $("#paper-notice");
      if (el.dataset.stale) { el.hidden = true; el.innerHTML = el.dataset.stale = ""; }
    });
  }
  // 입력한 주소로 논문 전문을 읽을 수 있는지 제출 전에 알려준다(검토 스크립트 paper_source.py 의 규칙과 같다).
  const PAPER_BLOCKED = /(^|\.)(researchgate\.net|academia\.edu|sciencedirect\.com|ieeexplore\.ieee\.org)$/i;
  const PAPER_FULLTEXT = /^https?:\/\/(?:(?:www\.|export\.)?arxiv\.org\/(?:abs|pdf|html)\/|(?:www\.)?aclanthology\.org\/[\w.-]*\d|huggingface\.co\/papers\/\d|github\.com\/user-attachments\/)|\.pdf(?:[?#]|$)/i;
  const paperUrlBox = $("#paper-url");
  const paperUrlCheck = $("#paper-url-check");
  function checkPaperUrls() {
    const urls = paperUrlBox.value.match(/https?:\/\/[^\s<>"']+/g) || [];
    const host = (u) => { try { return new URL(u).hostname; } catch (_) { return ""; } };
    const blocked = urls.map(host).filter((h) => PAPER_BLOCKED.test(h));
    let kind = "", msg = "";
    if (urls.some((u) => PAPER_FULLTEXT.test(u) && !PAPER_BLOCKED.test(host(u)))) {
      kind = "ok";
      msg = t("✅ 논문 전문(PDF)을 직접 읽을 수 있는 주소입니다.");
    } else if (blocked.length) {
      kind = "warn";
      msg = t("⚠️ {host} 는 자동으로 읽을 수 없습니다. 다음 화면(GitHub 이슈 작성)의 설명 칸에 논문 PDF 를 첨부해 주세요.",
        { host: blocked[0] });
    } else if (urls.length) {
      kind = "info";
      msg = t("ℹ️ 페이지에 안내된 PDF 를 찾아 읽습니다. PDF 를 찾지 못하면 페이지에 보이는 내용만으로 검토합니다.");
    } else if (paperUrlBox.value.trim()) {
      const text = paperUrlBox.value.trim(), doi = /^(?:doi:\s*)?(10\.\d{4,9}\/\S+)$/i.exec(text), arxiv = /^(?:arxiv:\s*)?(\d{4}\.\d{4,5}(?:v\d+)?)$/i.exec(text);
      const guess = doi ? `https://doi.org/${doi[1]}` : arxiv ? `https://arxiv.org/abs/${arxiv[1]}` : /^(?:www\.)?[a-z\d-]+(?:\.[a-z\d-]+)*\.[a-z]{2,}\/\S+$/i.test(text) ? `https://${text}` : "";
      kind = "warn";
      msg = guess ? t("⚠️ https:// 로 시작하는 주소를 적어 주세요. 예: {url}", { url: guess })
        : t("⚠️ 논문 주소가 아닙니다. https:// 로 시작하는 주소를 적거나, 다음 화면(GitHub 이슈 작성)의 설명 칸에 논문 PDF 를 첨부해 주세요.");
    }
    const papers = new Set(urls.map((u) => (/(?:arxiv\.org\/(?:abs|pdf|html)|huggingface\.co\/papers)\/(\d{4}\.\d{4,5})/i.exec(u) || [])[1]).filter(Boolean));
    if (papers.size > 1) {
      kind = "warn";
      msg = t("⚠️ 서로 다른 논문 주소가 {n}개 있습니다. 요청 하나에는 논문 한 편만 검토하니 나머지는 따로 요청해 주세요.", { n: papers.size });
    }
    paperUrlCheck.className = "url-check " + kind;
    paperUrlCheck.textContent = msg;
    paperUrlCheck.hidden = !msg;
  }
  if (paperUrlBox && paperUrlCheck) paperUrlBox.addEventListener("input", checkPaperUrls);

  // 같은 제목의 논문을 이미 검토(또는 요청)했으면 알려준다. 참고 안내라 집계를 못 받으면 아무것도 하지 않는다.
  const titleKey = (s) => String(s || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
  const paperTitleBox = $("#paper-title");
  const paperSuggest = $("#paper-suggest");
  let paperRowsLoad = null;
  // 같은 논문을 가리키는 주소끼리 같아지는 값. arXiv 는 abs·pdf·버전을, OpenReview 는 forum·pdf 를 구분하지 않는다.
  function paperKey(url) {
    const s = String(url || "").trim();
    const id = /(?:arxiv\.org\/(?:abs|pdf|html)|alphaxiv\.org\/(?:abs|overview)|huggingface\.co\/papers)\/(\d{4}\.\d{4,5})|^(?:arxiv:\s*)?(\d{4}\.\d{4,5})(?:v\d+)?$|10\.48550\/arxiv\.(\d{4}\.\d{4,5})/i.exec(s);
    if (id) return "arxiv:" + (id[1] || id[2] || id[3]);
    const review = /openreview\.net\/(?:forum|pdf)\?(?:.*&)?id=([\w-]+)/i.exec(s);
    if (review) return "openreview:" + review[1];
    const doi = /\b(10\.\d{4,9}\/[^\s?#]+)/.exec(s);
    if (doi) return "doi:" + doi[1].toLowerCase().replace(/(?:\.pdf|[/.,;])+$/, "");
    return /^https?:\/\//i.test(s) ? s.replace(/^https?:\/\/(?:www\.)?/i, "").replace(/#.*$/, "").replace(/(?:\.pdf)?\/*$/i, "") : "";
  }
  function loadPaperRows() {
    paperRowsLoad = paperRowsLoad || fetch("data/papers.json", { cache: "no-cache" })
      .then((res) => { if (!res.ok) throw new Error("papers.json " + res.status); return res.json(); }).then(rowsOf);
    return paperRowsLoad;
  }
  const paperHits = (intro, hits) => (hits.length ? `<p class="dim">${intro}</p>` + hits.map((r) =>
    `<a class="suggest-row" href="${escapeHtml(r.url || `${repoUrl}/issues/${r.issue}`)}" target="_blank" rel="noopener">` +
    `<span class="suggest-name">📄 ${escapeHtml(r.title || `#${r.issue}`)}</span>` +
    (r.status === "reviewed" ? '<span class="pbadge ok">✅ 검토 완료</span>' : '<span class="pbadge warn">대기</span>') +
    `<span class="dim">#${escapeHtml(r.issue)}</span></a>`).join("") : "");
  function suggestSamePaper() {
    const box = $("#paper-url-suggest"), typed = paperUrlBox.value;
    const keys = typed.split(/\s+/).map(paperKey).filter(Boolean);
    if (!keys.length) { box.hidden = true; box.innerHTML = ""; return; }
    loadPaperRows().then((rows) => {
      if (paperUrlBox.value !== typed) return;
      const hits = rows.filter((r) => String(r.paper_url || "").split(/\s+/).some((u) => u && keys.includes(paperKey(u)))).slice(0, 3);
      box.innerHTML = paperHits("같은 주소의 논문이 이미 등록되어 있습니다. 새로 요청하기 전에 결과를 확인하세요.", hits);
      box.hidden = !hits.length;
    }).catch(() => { paperRowsLoad = null; box.hidden = true; });
  }
  if (paperUrlBox && $("#paper-url-suggest")) {
    let urlTimer = 0;
    paperUrlBox.addEventListener("input", () => { clearTimeout(urlTimer); urlTimer = setTimeout(suggestSamePaper, 200); });
  }
  function suggestPapers() {
    const typed = paperTitleBox.value, key = titleKey(typed);
    loadPaperRows().then((rows) => {
      if (paperTitleBox.value !== typed) return;
      // 제목 앞부분만 적어도 찾되, 짧은 낱말 하나에 엉뚱한 논문이 걸리지 않게 한다.
      const hits = key.length < 8 ? [] : rows.filter((r) => {
        const title = titleKey(r.title);
        return title && (title.startsWith(key) || (title.length >= 8 && key.startsWith(title)));
      }).slice(0, 3);
      paperSuggest.hidden = !hits.length;
      paperSuggest.innerHTML = paperHits("같은 제목의 논문이 이미 등록되어 있습니다. 새로 요청하기 전에 결과를 확인하세요.", hits);
    }).catch(() => { paperRowsLoad = null; paperSuggest.hidden = true; });
  }
  if (paperTitleBox && paperSuggest) {
    let paperTimer = 0;
    paperTitleBox.addEventListener("input", () => { clearTimeout(paperTimer); paperTimer = setTimeout(suggestPapers, 200); });
  }

  bindPreview($("#paper-preview-btn"), $("#paper-preview"), paperForm, () => {
      const v = paperValues();
      return [
        `${t("제목")}: ${t("[논문검토]")} ${v.title || ""}`,
        "",
        `${t("논문 제목")}: ${v.title || t("(미입력 — 원문에서 확인)")}`,
        `${t("논문 PDF / 웹사이트 URL")}: ${v.url || (v.attach ? t("(주소 없음 — 설명 칸에 PDF 첨부)") : t("(미입력)"))}`,
        `${t("설명 (Description)")}: ${v.notes || "-"}`,
      ];
  });

  // 논문 검토 결과 목록
  const paperIssuesUrl = `${repoUrl}/issues?q=is%3Aissue+label%3A${encodeURIComponent(paperLabel)}`;
  const paperGhLink =
    `<p><a class="btn ghost small" target="_blank" rel="noopener" href="${paperIssuesUrl}">` +
    `GitHub에서 이슈 보기 →</a></p>`;
  let paperLoaded = false;
  function loadPaperResults(force) {
    const box = $("#paper-results-list");
    if (!box) return;
    if (paperLoaded && !force) return;
    paperLoaded = true;
    box.innerHTML = '<p class="dim">불러오는 중…</p>';
    const api = `https://api.github.com/repos/${owner}/${repo}/issues?labels=${encodeURIComponent(
      paperLabel
    )}&state=all&per_page=100&sort=created&direction=desc`;
    let notice = "";
    fetch(api, { headers: apiHeaders() })
      .then((res) => {
        if (!res.ok) throw new Error("paper issues " + res.status);
        return res.json();
      })
      // API 가 막히면(공용 IP 요청 한도 등) 같은 사이트의 집계 데이터로 목록을 보여준다.
      .catch(() =>
        fetch("data/papers.json", { cache: "no-cache" })
          .then((res) => {
            if (!res.ok) throw new Error("papers.json " + res.status);
            return res.json();
          })
          .then((data) => {
            const when = data.exported_at ? new Date(data.exported_at).toLocaleString(LOCALE) : "";
            notice = `<p class="dim">${escapeHtml(
              when
                ? t("📁 GitHub API 대신 자동 집계 데이터로 표시합니다 ({when} 기준, 매일 갱신).", { when })
                : t("📁 GitHub API 대신 자동 집계 데이터로 표시합니다.")
            )}</p>`;
            return (data.rows || []).map((r) => ({
              number: r.issue, title: r.title, html_url: r.url, created_at: r.created_at, state: r.state,
              labels: [r.status],
            }));
          }))
      .then((issues) => {
        const rows = (issues || []).filter((i) => !i.pull_request);
        if (!rows.length) {
          box.innerHTML =
            '<p class="dim">아직 논문 검토 결과가 없습니다. 첫 논문을 검토 요청해 보세요.</p>' + paperGhLink;
          return;
        }
        box.innerHTML = notice + rows.map((i) => {
          const date = i.created_at ? new Date(i.created_at).toLocaleDateString(LOCALE) : "";
          const labels = (i.labels || []).map((l) => (typeof l === "string" ? l : l.name));
          let badge = '<span class="pbadge warn">대기</span>';
          if (labels.indexOf("reviewed") > -1) badge = '<span class="pbadge ok">✅ 검토 완료</span>';
          else if (labels.indexOf("review-failed") > -1) badge = '<span class="pbadge fail">⚠️ 실패</span>';
          else if (labels.indexOf("reviewing") > -1) badge = '<span class="pbadge warn">⏳ 검토 중</span>';
          const st = t(i.state === "closed" ? "닫힘" : "열림");
          const title = escapeHtml(String(i.title || "").replace(/^\s*\[(?:논문검토|Paper ?Review)\]\s*/i, "")) || ("#" + i.number);
          return (
            `<a class="paper-item" href="${escapeHtml(i.html_url || "#")}" target="_blank" rel="noopener">` +
            `<span class="pi-title">📄 ${title}</span>` +
            `<span class="pi-meta">${badge}<span class="dim">#${i.number} · ${date} · ${st}</span></span>` +
            `</a>`
          );
        }).join("");
      })
      .catch(() => {
        box.innerHTML =
          '<p class="dim">목록을 불러올 수 없습니다(공용 IP 레이트리밋일 수 있음). 잠시 후 다시 시도하세요.</p>' +
          paperGhLink;
      });
  }
  const paperRefresh = $("#paper-refresh-btn");
  if (paperRefresh) paperRefresh.addEventListener("click", () => loadPaperResults(true));

  // ═══════════════ 논문 대시보드 ═══════════════
  const paperDash = { rows: [], exportedAt: "", loaded: false, page: 1, pageSize: 10, search: "" };
  const PAPER_PAGE_SIZES = [5, 10, 15, 20, 30, 50];

  // 값별 배지 색상(ok=초록, warn=노랑, fail=빨강, none=회색, info=파랑)
  const PBADGE = {
    "예": "info", "아니오": "none",
    "외부 Dataset": "warn", "자체 생성": "ok", "혼합": "info", "미사용": "none",
    "포함": "fail", "미포함": "ok",
    "문제없음": "ok", "검토 필요": "warn",
    "확인 불가": "none", "": "none",
  };
  const DT_COLOR = {
    "외부 Dataset": "var(--warn)", "자체 생성": "var(--accent)", "혼합": "var(--primary)",
    "미사용": "var(--text-dim)", "확인 불가": "var(--border)",
  };
  const pbadge = (v) => `<span class="pbadge ${PBADGE[v] || "none"}">${escapeHtml(v || "-")}</span>`;

  function loadPaperDashboard(force) {
    const body = $("#paper-dash-body");
    if (!body) return;
    if (paperDash.loaded && !force) return;
    paperDash.loaded = true;
    body.innerHTML = '<p class="dim">불러오는 중…</p>';
    fetch("data/papers.json", { cache: "no-cache" })
      .then((res) => { if (!res.ok) throw new Error("papers.json " + res.status); return res.json(); })
      .then((data) => {
        paperDash.rows = Array.isArray(data) ? data : (Array.isArray(data.rows) ? data.rows : []);
        paperDash.exportedAt = Array.isArray(data) ? "" : (data.exported_at || "");
        renderPaperDashboard();
      })
      .catch(() => {
        paperDash.loaded = false;
        loadFailed(body, () => loadPaperDashboard(true), paperGhLink);
      });
  }

  function renderPaperDashboard() {
    const body = $("#paper-dash-body");
    if (!body) return;
    const rows = paperDash.rows;
    if (!rows.length) {
      body.innerHTML = '<p class="dim">아직 집계된 논문 검토 결과가 없습니다.</p>';
      return;
    }
    const total = rows.length;
    const n = (pred) => rows.filter(pred).length;
    const unread = n((r) => r.source_read === "미확인");
    const experiments = n((r) => r.experiment === "예");
    const external = n((r) => r.data_type === "외부 Dataset");
    const selfgen = n((r) => r.data_type === "자체 생성");
    const privacy = n((r) => r.privacy === "포함");
    const copyright = n((r) => r.copyright === "검토 필요");
    const latest = paperDash.exportedAt ? new Date(paperDash.exportedAt).toLocaleString(LOCALE) : "-";

    // 데이터 유형 구성 막대
    const DT_ORDER = ["외부 Dataset", "자체 생성", "혼합", "미사용", "확인 불가"];
    const dtCounts = {};
    DT_ORDER.forEach((k) => (dtCounts[k] = 0));
    rows.forEach((r) => { dtCounts[r.data_type || "확인 불가"] = (dtCounts[r.data_type || "확인 불가"] || 0) + 1; });
    const segs = DT_ORDER.filter((k) => dtCounts[k] > 0).map((k) => {
      const pct = (dtCounts[k] / total) * 100;
      const lbl = pct >= 10 ? `${Math.round(pct)}%` : "";
      return `<span class="st-seg" style="width:${pct.toFixed(2)}%;background:${DT_COLOR[k]}" ` +
        `title="${k} · ${dtCounts[k]}건 (${Math.round(pct)}%)">${lbl}</span>`;
    }).join("");
    const legend = DT_ORDER.filter((k) => dtCounts[k] > 0).map((k) =>
      `<span class="cf-lg"><span class="cf-dot" style="background:${DT_COLOR[k]}"></span>${k} <strong>${dtCounts[k]}</strong></span>`
    ).join("");

    const riskTile = (ico, num, label, hint) =>
      `<div class="st-risk"><span class="st-risk-ico" aria-hidden="true">${ico}</span>` +
      `<div><div class="st-risk-num">${num}</div>` +
      `<div class="st-risk-label">${label} <span class="dim">${hint}</span></div></div></div>`;

    // 검색/페이지 컨트롤 + 표
    const sizeOpts = PAPER_PAGE_SIZES.map((s) =>
      `<option value="${s}"${s === paperDash.pageSize ? " selected" : ""}>${s}</option>`).join("");

    body.innerHTML =
      `<p class="dash-updated dim">최근 집계: ${escapeHtml(latest)} · 총 <strong>${total}</strong>건</p>` +
      `<div class="dash-section"><h3>🧭 검토 현황</h3>` +
      (unread ? `<p class="read-warn">⚠️ 원문을 읽었는지 확인되지 않은 결과가 <strong>${unread}편</strong> 있습니다. ` +
        `아래 표의 ‘원문 미확인’ 표시를 확인하세요.</p>` : "") +
      `<p class="st-intro">지금까지 <strong>${total}편</strong>의 논문을 법무 검토했습니다. ` +
      `그중 <strong class="st-hl-ok">${experiments}편</strong>이 데이터셋을 이용한 실험 논문으로 판정되었습니다.</p>` +
      `<div class="st-risks">` +
      riskTile("🧪", `${experiments}편`, "실험 데이터셋 사용", "(예로 판정)") +
      riskTile("🌐", `${external}편`, "외부 Dataset 사용", "(제3자 공개 데이터셋)") +
      riskTile("🛠️", `${selfgen}편`, "자체 생성 데이터", "(연구자 실험 생성)") +
      riskTile("🔒", `${privacy}편`, "개인정보 포함", "(식별정보 사용)") +
      riskTile("©️", `${copyright}편`, "저작권 검토 필요", "(출처·라이선스 확인)") +
      `</div></div>` +
      `<div class="dash-section"><h3>📈 데이터 유형 분포</h3>` +
      `<div class="st-bar" role="img" aria-label="데이터 유형 분포">${segs}</div>` +
      `<div class="cf-bar-legend" style="margin-top:10px">${legend}</div></div>` +
      `<div class="dash-section"><h3>🗂️ 논문별 검토 결과</h3>` +
      `<div class="lit-controls">` +
      `<input type="search" id="paper-dash-search" class="results-search" ` +
      `placeholder="🔍 논문 제목으로 검색" aria-label="논문 제목으로 검색" value="${escapeHtml(paperDash.search || "")}" />` +
      `<label class="page-size">페이지당 <select id="paper-dash-size">${sizeOpts}</select> 편</label>` +
      `</div>` +
      `<div class="dash-table-wrap"><table class="dash-table"><thead><tr>` +
      `<th>논문</th><th>실험논문</th><th>데이터 유형</th><th>개인정보</th><th>저작권</th>` +
      `<th>모델</th><th>요청일</th></tr></thead><tbody id="paper-dash-tbody"></tbody></table></div>` +
      `<div id="paper-dash-pager" class="results-pager" hidden>` +
      `<button id="paper-dash-prev" class="btn ghost small" type="button">← 이전</button>` +
      `<span id="paper-dash-info" class="page-info"></span>` +
      `<button id="paper-dash-next" class="btn ghost small" type="button">다음 →</button></div>` +
      `<p class="dim" style="font-size:0.82rem;margin-top:10px">행을 클릭하면 요약과 GitHub 이슈 링크가 펼쳐집니다.</p>` +
      `</div>`;

    bindPaperDashControls();
    renderPaperTbody();
  }

  function paperFiltered() {
    const q = (paperDash.search || "").trim().toLowerCase();
    if (!q) return paperDash.rows;
    return paperDash.rows.filter((r) => String(r.title || "").toLowerCase().includes(q));
  }

  // 검토가 무엇을 읽고 작성됐는지(집계의 source_read). 원문을 읽지 않은 판정을 확정된 것으로 오해하지 않게 한다.
  const READ_NOTE = {
    "전문": `<p class="dim">📖 논문 전문(PDF)을 읽고 작성한 결과입니다.</p>`,
    "웹페이지": `<p class="dim">📖 논문 웹페이지에 공개된 내용(초록 등)만 읽고 작성한 결과입니다.</p>`,
    "미확인": `<p class="read-warn">⚠️ 논문 원문을 읽었는지 확인되지 않은 결과입니다. 이슈 본문에 논문 PDF 를 첨부한 뒤 ` +
      `<code>/재검토</code> 댓글을 달아 다시 검토하세요.</p>`,
  };

  function renderPaperTbody() {
    const tbody = $("#paper-dash-tbody");
    if (!tbody) return;
    const all = paperFiltered();
    const total = all.length;
    const pages = Math.max(1, Math.ceil(total / paperDash.pageSize));
    if (paperDash.page > pages) paperDash.page = pages;
    if (paperDash.page < 1) paperDash.page = 1;
    if (!total) {
      tbody.innerHTML = `<tr><td colspan="7" class="dim">조건에 맞는 논문이 없습니다.</td></tr>`;
      updatePaperPager(0, pages);
      return;
    }
    const start = (paperDash.page - 1) * paperDash.pageSize;
    const rows = all.slice(start, start + paperDash.pageSize);
    updatePaperPager(total, pages);
    tbody.innerHTML = rows.map((r, idx) => {
      const date = r.created_at ? new Date(r.created_at).toLocaleDateString(LOCALE) : "-";
      const main =
        `<tr class="ds-row" data-pidx="${idx}">` +
        `<td><button type="button" class="ds-link" aria-expanded="false">${escapeHtml(r.title || ("#" + r.issue))}</button>` +
        (r.source_read === "미확인" ? ` <span class="pbadge fail">⚠️ 원문 미확인</span>` : "") + `</td>` +
        `<td>${pbadge(r.experiment)}</td>` +
        `<td>${pbadge(r.data_type)}</td>` +
        `<td>${pbadge(r.privacy)}</td>` +
        `<td>${pbadge(r.copyright)}</td>` +
        `<td class="dim" style="white-space:nowrap">${escapeHtml(r.model || "-")}</td>` +
        `<td class="dim" style="white-space:nowrap">${date}</td></tr>`;
      const summary = r.summary ? `<p style="margin:0 0 8px">${escapeHtml(r.summary)}</p>` : "";
      const detail =
        `<tr class="detail-row" data-pdetail="${idx}" hidden><td colspan="7">` +
        `<div class="detail-inner">${summary}${READ_NOTE[r.source_read] || ""}` +
        `<p class="di-foot"><a class="btn ghost small" href="${escapeHtml(r.url || "#")}" ` +
        `target="_blank" rel="noopener">GitHub 이슈 #${r.issue} 상세 보기 →</a></p></div></td></tr>`;
      return main + detail;
    }).join("");
    labelCells(tbody);
  }

  function updatePaperPager(total, pages) {
    const pager = $("#paper-dash-pager");
    if (!pager) return;
    if (total <= 0) { pager.hidden = true; return; }
    pager.hidden = false;
    const info = $("#paper-dash-info");
    if (info) info.textContent = t("{p} / {n} 페이지 · 총 {total}편", { p: paperDash.page, n: pages, total });
    const prev = $("#paper-dash-prev");
    const next = $("#paper-dash-next");
    if (prev) prev.disabled = paperDash.page <= 1;
    if (next) next.disabled = paperDash.page >= pages;
  }

  function bindPaperDashControls() {
    const search = $("#paper-dash-search");
    if (search) search.addEventListener("input", () => { paperDash.search = search.value; paperDash.page = 1; renderPaperTbody(); });
    const size = $("#paper-dash-size");
    if (size) size.addEventListener("change", () => { paperDash.pageSize = parseInt(size.value, 10) || 10; paperDash.page = 1; renderPaperTbody(); });
    const prev = $("#paper-dash-prev");
    const next = $("#paper-dash-next");
    const turn = (d) => { paperDash.page += d; renderPaperTbody(); backToListTop($("#paper-dash-tbody")); };
    if (prev) prev.addEventListener("click", () => turn(-1));
    if (next) next.addEventListener("click", () => turn(1));
    const tbody = $("#paper-dash-tbody");
    if (tbody) bindRowToggle(tbody);
  }

  // 좁은 화면에서는 표를 카드로 보여주므로(style.css) 각 칸에 열 제목을 적어 둔다.
  function labelCells(tbody) {
    [tbody.closest("table"), ...tbody.querySelectorAll("table")].forEach((table) => {
      const heads = [...table.tHead.rows[0].cells].map((th) => t(th.textContent.trim()));
      [...table.tBodies[0].rows].forEach((row) => [...row.cells].forEach((td, i) => { if (td.colSpan === 1) td.setAttribute("data-label", heads[i]); }));
    });
  }

  // 표의 행(키보드로는 이름 버튼)을 누르면 바로 아래의 상세 행을 여닫는다(데이터셋·논문 표 공용).
  function bindRowToggle(tbody) {
    const toggle = (row) => {
      const detail = row.nextElementSibling;
      if (!detail || !detail.classList.contains("detail-row")) return;
      detail.hidden = !detail.hidden;
      row.classList.toggle("open", !detail.hidden);
      row.querySelector(".ds-link").setAttribute("aria-expanded", String(!detail.hidden));
    };
    tbody.addEventListener("click", (e) => {
      const row = e.target.closest("tr.ds-row");
      if (row) toggle(row);
    });
  }

  const paperDashRefresh = $("#paper-dash-refresh");
  if (paperDashRefresh) paperDashRefresh.addEventListener("click", () => loadPaperDashboard(true));

  // ---- 검토 결과 목록 ----
  const CACHE_KEY = `dr_results_${owner}_${repo}`;
  const issuesUrl = `${repoUrl}/issues?q=is%3Aissue+label%3A${encodeURIComponent(label)}`;
  const ghLinkHtml =
    `<p><a class="btn ghost small" target="_blank" rel="noopener" href="${issuesUrl}">` +
    `GitHub에서 이슈 보기 →</a></p>`;

  let resultsLoaded = false;
  function loadResults(force) {
    const listEl = $("#results-list");
    if (!listEl) return;
    if (resultsLoaded && !force) return;
    resultsLoaded = true;
    listEl.innerHTML = '<p class="dim">불러오는 중…</p>';

    const api = `https://api.github.com/repos/${owner}/${repo}/issues?labels=${encodeURIComponent(
      label
    )}&state=all&per_page=100&sort=created&direction=desc`;

    let status = 0;
    let rateRemaining = null;
    let rateReset = 0;
    fetch(api, { headers: apiHeaders() })
      .then((res) => {
        status = res.status;
        rateRemaining = res.headers.get("X-RateLimit-Remaining");
        rateReset = parseInt(res.headers.get("X-RateLimit-Reset") || "0", 10);
        if (!res.ok) throw new Error(`GitHub API ${res.status}`);
        return res.json();
      })
      .then((issues) => {
        try {
          localStorage.setItem(CACHE_KEY, JSON.stringify({ t: Date.now(), issues }));
        } catch (e) {
          /* localStorage 사용 불가 시 무시 */
        }
        if (getToken()) setAuthStatus("인증됨 (시간당 5,000회). 목록을 정상적으로 불러왔습니다.", "ok");
        setNotice("");
        setIssues(issues);
        loadVerdicts(force);
        // 라이브 API 는 최신 100건만 준다. 꽉 찼으면 그보다 오래된 이슈를 집계 JSON 으로 이어 붙인다.
        if (issues.length >= 100) appendOlderIssues(allIssues);
      })
      .catch(() => renderError(listEl, status, rateRemaining, rateReset));
  }

  function setNotice(html) {
    const el = $("#results-notice");
    if (el) el.innerHTML = html || "";
  }

  function fmtTime(epochSeconds) {
    if (!epochSeconds) return "";
    try {
      return new Date(epochSeconds * 1000).toLocaleTimeString(LOCALE);
    } catch (e) {
      return "";
    }
  }

  function renderError(listEl, status, rateRemaining, rateReset) {
    const hasToken = !!getToken();
    let msg;
    let openAuth = false;
    if (status === 401) {
      // 잘못되었거나 만료된 토큰
      msg = t("GitHub 토큰이 유효하지 않거나 만료되었습니다 (401). '🔑 인증'에서 토큰을 다시 입력하거나 삭제하세요.");
      openAuth = true;
      setAuthStatus("토큰이 유효하지 않습니다 (401). 다시 입력하거나 삭제하세요.", "err");
    } else if (status === 403 && rateRemaining === "0") {
      const resetTxt = rateReset ? t(" 약 {time}에 초기화됩니다.", { time: fmtTime(rateReset) }) : "";
      if (hasToken) {
        msg =
          t("인증 상태에서도 API 요청 한도(시간당 5,000회)를 초과했습니다.") +
          resetTxt +
          t(" 잠시 후 다시 시도하거나 아래 링크를 이용하세요.");
      } else {
        msg =
          t("GitHub 비인증 API 요청 한도(IP당 시간당 60회)를 초과했습니다.") +
          resetTxt +
          t(" 회사 공용 IP를 공유하는 환경에서는 한도가 빠르게 소진될 수 있습니다. ") +
          t("위 '🔑 인증'에서 본인의 GitHub 토큰을 입력하면 시간당 5,000회로 늘릴 수 있습니다. ") +
          t("또는 아래 링크에서 직접 확인하세요.");
        openAuth = true;
      }
    } else if (status === 403) {
      msg = t("GitHub API 접근이 거부되었습니다 (403). 잠시 후 다시 시도하거나 아래 링크를 이용하세요.");
    } else {
      msg = t("목록을 불러오지 못했습니다 (GitHub API {status}).", { status: status || t("오류") });
    }

    // 인증이 도움이 되는 상황이면 토큰 패널을 자동으로 펼친다
    if (openAuth) {
      const panel = $("#auth-panel");
      if (panel) panel.hidden = false;
    }

    const notice = `<p class="dim">${msg}</p>` + ghLinkHtml;

    // 폴백 순서: (1) 자동 집계 JSON(data/reviews.json) — 라벨 변경 시·매일 갱신되고
    // 인증/요청 한도와 무관한 동일 출처 파일이라 라이브 API 가 막혀도 최신 이슈까지 표시된다.
    // (2) 실패하면 이 브라우저에 마지막으로 성공한 라이브 응답(localStorage 캐시).
    fallbackFromJson(notice).catch(() => fallbackFromCache(listEl, notice));
  }

  // data/reviews.json 의 행을 목록 렌더러(rowsHtml/statusBadge)가 기대하는 이슈 형태로 변환.
  function issuesFromRows(rows) {
    return (rows || []).map((r) => {
      const labels = [];
      // status(reviewed/reviewing/review-failed)는 라벨명과 동일 → 상태 배지로 매핑된다.
      if (r.status && r.status !== "pending") labels.push({ name: r.status });
      return {
        number: r.issue,
        title: r.dataset ? `${t("[데이터셋검토]")} ${r.dataset}` : `#${r.issue}`,
        html_url: r.url,
        user: { login: r.author || "" },
        created_at: r.created_at,
        state: r.state, // 구버전 JSON 엔 없을 수 있음(그때는 상태·댓글 표기 생략)
        comments: r.comments,
        labels,
      };
    });
  }

  // 라이브 목록에 없는 '더 오래된' 집계 행만 뒤에 붙인다(라이브 쪽 상태가 더 최신이므로 우선).
  function mergeOlderIssues(live, older) {
    const oldest = Math.min(...live.map((i) => i.number));
    return live.concat(older.filter((i) => i.number < oldest).sort((a, b) => b.number - a.number));
  }

  // 추가 GitHub API 호출 없이(비인증 한도 절약) 동일 출처 JSON 으로 100건 이전 이슈를 채운다.
  function appendOlderIssues(live) {
    fetch("data/reviews.json", { cache: "no-cache" })
      .then((res) => {
        if (!res.ok) throw new Error("reviews.json " + res.status);
        return res.json();
      })
      .then((data) => {
        if (allIssues !== live) return; // 그사이 새로고침되어 다른 목록이 표시 중
        allIssues = mergeOlderIssues(live, issuesFromRows((data && data.rows) || []));
        applyView(); // 보던 페이지·검색어 유지
      })
      .catch(() => {
        if (allIssues !== live) return;
        setNotice(`<p class="dim">${t("최신 100건만 표시합니다. 이전 결과는 아래 링크에서 확인하세요.")}</p>` + ghLinkHtml);
      });
  }

  function fallbackFromJson(notice) {
    return fetch("data/reviews.json", { cache: "no-cache" })
      .then((res) => {
        if (!res.ok) throw new Error("reviews.json " + res.status);
        return res.json();
      })
      .then((data) => {
        const rows = (data && data.rows) || [];
        if (!rows.length) throw new Error("reviews.json empty");
        const when = data.exported_at
          ? new Date(data.exported_at).toLocaleString(LOCALE)
          : "";
        setNotice(
          notice +
            `<p class="dim" style="margin-top:14px">${escapeHtml(
              when
                ? t("📁 GitHub API 대신 자동 집계 데이터로 표시합니다 ({when} 기준, 매일 갱신).", { when })
                : t("📁 GitHub API 대신 자동 집계 데이터로 표시합니다.")
            )}</p>`
        );
        setIssues(issuesFromRows(rows));
        loadVerdicts(true);
      });
  }

  function fallbackFromCache(listEl, notice) {
    // 마지막으로 성공한 목록이 있으면 캐시를 (검색·페이지네이션 그대로) 표시
    let cachedIssues = null;
    try {
      const cached = JSON.parse(localStorage.getItem(CACHE_KEY) || "null");
      if (cached && Array.isArray(cached.issues) && cached.issues.length) {
        const when = new Date(cached.t).toLocaleString(LOCALE);
        notice += `<p class="dim" style="margin-top:14px">${escapeHtml(t("📁 아래는 마지막으로 불러온 캐시 목록입니다 ({when} 기준, 최신이 아닐 수 있음).", { when }))}</p>`;
        cachedIssues = cached.issues;
      }
    } catch (e) {
      /* 캐시 파싱 실패 무시 */
    }

    setNotice(notice);
    if (cachedIssues) {
      setIssues(cachedIssues);
    } else {
      setIssues([]);
      if (listEl) listEl.innerHTML = "";
    }
  }

  function statusBadge(labels) {
    const status = issueStatus(labels);
    if (status === "reviewed") return '<span class="badge done">검토 완료</span>';
    if (status === "review-failed") return '<span class="badge fail">검토 실패</span>';
    if (status === "reviewing") return '<span class="badge prog">검토 중</span>';
    return '<span class="badge wait">대기</span>';
  }

  // reviewed 와 review-failed 가 함께 있으면 유효한 결과가 있으므로 완료로, 실패한 이슈를 다시 검토하는 중이면 검토 중으로 본다(status_from_labels 와 같은 규칙).
  function issueStatus(labels) {
    const names = (labels || []).map((l) => l.name);
    return ["reviewed", "reviewing", "review-failed"].find((n) => names.includes(n)) || "pending";
  }

  // 목록에 판정을 덧붙인다(부가 정보라 실패해도 목록은 그대로 둔다).
  let listVerdicts = new Map();
  function loadVerdicts(force) {
    loadReviewRows(force).then((rows) => {
      listVerdicts = new Map(rows.filter((r) => r.verdict).map((r) => [r.issue, r]));
      applyView();
    }).catch(() => {});
  }

  function rowsHtml(issues, verdicts) {
    const items = (issues || []).filter((i) => !i.pull_request);
    if (!items.length) return "";
    return items
      .map((i) => {
        // 메타는 있는 값만 이어붙인다(JSON 폴백엔 state·comments 가 없을 수 있음).
        const meta = [new Date(i.created_at).toLocaleString(LOCALE)];
        if (i.state) meta.push(t(i.state === "closed" ? "닫힘" : "열림"));
        if (i.user && i.user.login) meta.push(`<span translate="no">@${escapeHtml(i.user.login)}</span>`);
        if (typeof i.comments === "number") meta.push(t("댓글 {n}", { n: i.comments }));
        const review = verdicts && issueStatus(i.labels) === "reviewed" ? verdicts.get(i.number) : null;
        // 제한이 있다는 판정은 그 자체로 조심하게 되므로, 그대로 믿고 쓰기 쉬운 '사용 가능'에만 주의를 붙인다.
        const verdict = review ? verdictBadge(review.verdict) + (review.verdict === "사용 가능" ? cautionBadges(review) : "") : "";
        return (
          `<a class="result-row" href="${escapeHtml(i.html_url || "#")}" target="_blank" rel="noopener">` +
          `<span class="result-title">#${i.number} ${escapeHtml(i.title)}</span>` +
          `<span class="result-meta"><span class="result-badges">${verdict}${statusBadge(i.labels)}</span>` +
          `<span class="dim">${meta.join(" · ")}</span></span>` +
          `</a>`
        );
      })
      .join("");
  }

  // ---- 검색 + 페이지네이션(게시판) ----
  let allIssues = []; // PR 제외 전체 목록
  let currentPage = 1;
  let pageSize = 10;
  let searchTerm = "";
  let statusFilter = "";

  let keptView = null; // 언어를 바꾸기 전에 보던 자리
  function setIssues(issues) {
    allIssues = (issues || []).filter((i) => !i.pull_request);
    currentPage = (keptView && keptView.results && keptView.results.page) || 1;
    if (keptView) keptView.results = null;
    const controls = $("#results-controls");
    if (controls) controls.hidden = allIssues.length === 0;
    applyView();
  }

  // 검색어: 이름 일부, "@요청자", "#번호". 이름으로 찾다가 요청자 계정을 그대로 적어도 찾는다.
  function matchesSearch(term, { name, author, number, repo }) {
    const q = term.trim().toLowerCase();
    const by = String(author || "").toLowerCase();
    if (/^#\d+$/.test(q)) return q === "#" + number;
    if (/^#\d+(?:[\s,]+#?\d+)+$/.test(q)) return q.match(/\d+/g).includes(String(number)); // 골라 놓은 여러 건: "#246, #31"
    if (/^@./.test(q)) return by.startsWith(q.slice(1));
    if (!q || by === q || String(name || "").toLowerCase().includes(q)) return true;
    // 띄어쓰기·하이픈이 다르거나("LAION 5B") 저장소 주소를 붙여 넣어도 찾는다.
    const key = compactName(name), short = compactName(q);
    if (short.length >= 2 && key.includes(short)) return true;
    if (!q.includes("/")) return false;
    const [entry] = lookupEntries(q);
    return !!entry && (key === compactName(entry.name) || (!!entry.repo && entry.repo === String(repo || "").toLowerCase()));
  }

  // 검색어·상태를 주소에 남긴다. "#results?q=@계정" 을 즐겨찾기하면 내가 요청한 검토만 바로 열 수 있다.
  function writeResultsQuery() {
    if (parseHash().tab !== "results") return;
    const p = new URLSearchParams();
    if (searchTerm.trim()) p.set("q", searchTerm.trim());
    if (statusFilter) p.set("status", statusFilter);
    const hash = "#results" + (p.toString() ? "?" + p : "");
    if (location.hash !== hash) history.replaceState(null, "", hash);
  }
  function restoreResultsQuery(p) {
    const search = $("#results-search"), status = $("#results-status");
    searchTerm = p.get("q") || "";
    if (search) search.value = searchTerm;
    if (status) { status.value = p.get("status") || ""; if (status.selectedIndex < 0) status.value = ""; statusFilter = status.value; }
    currentPage = 1;
    if (allIssues.length) applyView();
  }

  function getFiltered() {
    return allIssues.filter((i) =>
      matchesSearch(searchTerm, { name: datasetFromTitle(i.title) || i.title, author: i.user && i.user.login, number: i.number }) &&
      (!statusFilter || issueStatus(i.labels) === statusFilter));
  }

  function applyView() {
    const listEl = $("#results-list");
    if (!listEl) return;
    const filtered = getFiltered();
    const total = filtered.length;
    const pages = Math.max(1, Math.ceil(total / pageSize));
    if (currentPage > pages) currentPage = pages;
    if (currentPage < 1) currentPage = 1;

    if (!allIssues.length) {
      listEl.innerHTML = '<p class="dim">아직 검토 요청이 없습니다. 첫 검토를 요청해 보세요.</p>';
    } else if (!total && !searchTerm.trim()) {
      listEl.innerHTML = '<p class="dim">이 상태의 검토가 없습니다.</p>';
    } else if (!total) {
      listEl.innerHTML = `<p class="dim">${escapeHtml(t('"{q}" 에 대한 검색 결과가 없습니다.', { q: searchTerm }))}</p>`;
    } else {
      const start = (currentPage - 1) * pageSize;
      listEl.innerHTML = rowsHtml(filtered.slice(start, start + pageSize), listVerdicts);
    }

    const pager = $("#results-pager");
    if (pager) {
      if (total <= 0) {
        pager.hidden = true;
      } else {
        pager.hidden = false;
        const info = $("#page-info");
        const prev = $("#page-prev");
        const next = $("#page-next");
        if (info) info.textContent = t("{p} / {n} 페이지 · 총 {total}건", { p: currentPage, n: pages, total });
        if (prev) prev.disabled = currentPage <= 1;
        if (next) next.disabled = currentPage >= pages;
      }
    }
  }

  function escapeHtml(str) {
    return String(str).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[c]));
  }

  // 컨트롤 이벤트 바인딩
  const searchEl = $("#results-search");
  if (searchEl) {
    searchEl.addEventListener("input", () => {
      searchTerm = searchEl.value;
      currentPage = 1;
      writeResultsQuery();
      applyView();
    });
  }
  const statusEl = $("#results-status");
  if (statusEl) statusEl.addEventListener("change", () => {
    statusFilter = statusEl.value;
    currentPage = 1;
    writeResultsQuery();
    applyView();
  });
  const pageSizeEl = $("#page-size");
  if (pageSizeEl) {
    pageSizeEl.addEventListener("change", () => {
      pageSize = parseInt(pageSizeEl.value, 10) || 10;
      currentPage = 1;
      applyView();
    });
  }
  const pagePrev = $("#page-prev");
  const turnResults = (d) => { currentPage += d; applyView(); backToListTop($("#results-list")); };
  if (pagePrev) pagePrev.addEventListener("click", () => turnResults(-1));
  const pageNext = $("#page-next");
  if (pageNext) pageNext.addEventListener("click", () => turnResults(1));

  const refreshBtn = $("#refresh-btn");
  if (refreshBtn) refreshBtn.addEventListener("click", () => loadResults(true));

  // ==========================================================================
  //  대시보드 — 검토 현황 집계 · 시각화 · 데이터셋별 상세
  //  데이터 소스: docs/data/reviews.json (매일 자동 갱신, GitHub API 인증 불필요)
  // ==========================================================================
  const VERDICTS = [
    { key: "사용 가능", cls: "ok", color: "var(--accent)", icon: "✅" },
    { key: "추가 검토 필요", cls: "warn", color: "var(--warn)", icon: "⚠️" },
    { key: "사용 비권고", cls: "fail", color: "var(--fail)", icon: "⛔" },
    { key: "미판정", cls: "none", color: "var(--text-dim)", icon: "❔" },
  ];
  const ITEMS = [
    { key: "license", label: "라이선스" },
    { key: "collection", label: "데이터 생성·수집 방식" },
    { key: "privacy", label: "개인정보 포함 여부" },
  ];
  const RISK_META = {
    low: { label: "리스크 낮음", cls: "low" },
    mid: { label: "주의", cls: "mid" },
    high: { label: "리스크 있음", cls: "high" },
    unknown: { label: "확인 불가", cls: "unknown" },
    none: { label: "정보 없음", cls: "none" },
  };
  const CONFIDENCE = [
    { key: "high", label: "High", icon: "😊", cls: "high", color: "var(--accent)" },
    { key: "medium", label: "Medium", icon: "😐", cls: "medium", color: "var(--warn)" },
    { key: "low", label: "Low", icon: "😞", cls: "low", color: "var(--fail)" },
    { key: "bad", label: "Bad", icon: "😡", cls: "bad", color: "var(--bad)" },
    { key: "none", label: "미응답", icon: "❔", cls: "none", color: "var(--text-dim)" },
  ];

  function confidenceMeta(value) {
    return CONFIDENCE.find((x) => x.key === value) ||
      CONFIDENCE.find((x) => x.key === "none");
  }

  function verdictMeta(v) {
    return VERDICTS.find((x) => x.key === v) || VERDICTS[3];
  }

  // "침해 리스크 없음", "제한 요인 없음", "포함 가능성은 낮으나" 처럼 위험을 부정한 표현. 위험 단어로 세지 않도록 먼저 뺀다.
  const RISK_DENIED = /(?:(?:침해|위반|위험|제한|제약|잠재적|유출|노출)[^.,;있높으하]{0,10})?(?:리스크|위험|침해|위반|제한|제약|이슈|문제|우려|가능성|요인|요소|소지|사항|조항|식별\s*정보|개인정보)(?:은|는|이|가|도)?\s*(?:(?:매우|거의|상당히|비교적|크게)\s*)?(?:없[음다는으고어]|낮[음다으고은아])/g;

  // 확인 결과·내부 판단 텍스트를 리스크 수준으로 분류(키워드 휴리스틱)
  function classifyRisk(text) {
    const t = String(text || "").trim();
    if (!t) return "none";
    if (/확인\s*불가|확인\s*필요|확인이\s*필요|미확인|불명|불분명|알\s*수\s*없/.test(t)) return "unknown";
    const rest = t.replace(RISK_DENIED, "");
    if (/불가|제한|비상업|비권고|침해|위반|위험|높음|부재|리스크(?:가|는|도)?\s*(?:있음|존재)|잠재적|동의\s*범위/.test(rest)) return "high";
    // "사용 가능하나 추가 검토 필요", "리스크는 낮으나 제약이 상속됨" 은 뒤에 붙은 단서를 따른다.
    if (/검토\s*필요|검토가\s*필요|제약|상속|주의/.test(rest)) return "mid";
    if (rest !== t || /가능|낮음|문제\s*없음|문제없음|허용|무관|해당\s*없음|양호|안전함|우호적/.test(t)) return "low";
    return "mid";
  }
  // 항목 리스크: 내부 판단을 우선, 비면 확인 결과로 판단
  function itemRisk(row, key) {
    const j = row[key + "_judgment"];
    const c = row[key + "_check"];
    return classifyRisk(j && j.trim() ? j : c);
  }

  // 개인정보 '확인 결과'를 포함/미포함/확인 불가로 나눈다. 리스크 수준(classifyRisk)은 판단 문구라 포함 여부와 다르다.
  const PRIVACY_VALUES = ["포함", "미포함", "확인 불가"];
  function privacyOf(r) {
    const s = String(r.privacy_check || "").replace(/\[[^\]]*\]\([^)]*\)/g, "").trim();
    if (/^[^가-힣A-Za-z0-9]*포함(?!\s*(?:여부|되지|하지))/.test(s)) return "포함";
    if (/미포함|불포함|포함(?:되어|돼|하고)?\s*(?:있지|되지|하지)\s*않/.test(s)) return "미포함";
    if (/포함(?:될|할|되었을|됐을)?\s*(?:가능성|수)[이은]?\s*(?:매우\s*)?(?:높|있|존재)/.test(s)) return "포함";
    if (!s || /확인\s*(?:불가|되지|필요|할\s*수)|찾을\s*수\s*없|명시(?:되지|되어\s*있지)\s*않|미상|미확인|불명|불분명|알\s*수\s*없|(?:언급|명시|기재|정보)\S*\s*없/.test(s)) return "확인 불가";
    if (/포함/.test(s)) return "포함";
    if (/합성|가상|익명화|비식별|synthetic|없음/i.test(s)) return "미포함";
    return /얼굴|음성|목소리|신체|인물|개인|사람|실명|이름|이메일|전화|PII|생체|화자|사용자/.test(s) ? "포함" : "확인 불가";
  }

  // 같은 이름으로 다시 검토되어 판정이 달라진 이슈를 찾는다. 이슈 번호 → 비교 대상 검토(other).
  //  - 최신 검토: 판정이 다른 가장 최근의 이전 검토  - 이전 검토: 판정이 다른 최신 검토
  function verdictChanges(rows) {
    const groups = new Map();
    rows.forEach((r) => {
      const key = String(r.dataset || "").trim().toLowerCase().replace(/\s+/g, " ");
      if (!key || !r.verdict || r.status !== "reviewed") return;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(r);
    });
    const out = new Map();
    groups.forEach((list) => {
      list.sort(newerFirst);
      const latest = list[0];
      const previous = list.find((r) => r.verdict !== latest.verdict);
      if (!previous) return;
      out.set(latest.issue, { other: previous, isLatest: true });
      list.slice(1).forEach((r) => {
        if (r.verdict !== latest.verdict) out.set(r.issue, { other: latest, isLatest: false });
      });
    });
    return out;
  }
  // 판정이 바뀐 검토: 같은 이슈를 재검토했거나(집계의 previous_verdict) 같은 이름의 다른 이슈와 판정이 다르다.
  const verdictChanged = (r) => !!r.previous_verdict || dashState.changes.has(r.issue);
  const reReviewText = (r) => (r.verdict_since
    ? t("재검토 전 판정: {v} ({date} 변경)", { v: t(r.previous_verdict), date: new Date(r.verdict_since).toLocaleDateString(LOCALE) })
    : t("재검토 전 판정: {v}", { v: t(r.previous_verdict) }));
  function verdictChangeText(change) {
    const params = { v: t(change.other.verdict), n: change.other.issue };
    return change.isLatest ? t("이전 판정: {v} (#{n})", params) : t("최신 판정: {v} (#{n})", params);
  }

  // Gemini 그라운딩이 준 임시 리다이렉트 링크는 시간이 지나면 404 가 된다(2026-12 표본 확인: 57건 모두 만료).
  // 최근 검토의 링크는 아직 열릴 수 있으므로 30일이 지난 검토만 만료로 본다.
  const TEMP_LINK_DAYS = 30;
  // 이슈의 수정일은 댓글·라벨만 바뀌어도 새로워지므로 검토 댓글이 작성된 날짜(reviewed_at)로 판단한다. 없으면 이슈 수정일을 쓴다.
  function isExpiredLink(href, updatedAt, now) {
    if (!/^https:\/\/vertexaisearch\.(?:cloud\.)?google\.com\/grounding-api-redirect\//i.test(href)) return false;
    return now - Date.parse(updatedAt || "") > TEMP_LINK_DAYS * 86400000;
  }

  // ── 데이터셋별 결과 표: 정렬 · 공유 링크 · CSV ──
  const SORT_COLUMNS = {
    dataset: (r) => String(r.dataset || "").toLowerCase(),
    verdict: (r) => VERDICTS.findIndex((v) => v.key === verdictMeta(r.verdict).key),
    confidence: (r) => CONFIDENCE.findIndex((c) => c.key === confidenceMeta(r.review_confidence).key),
    litigation: (r) => LITIGATION_VALUES.indexOf(r.litigation),
    model: (r) => String(r.model || "").toLowerCase(),
    date: (r) => r.created_at || "",
  };
  const LITIGATION_VALUES = ["있음", "미발견", "해당 없음", "확인 불가"];
  function sortRows(rows, sort) {
    if (!sort || !SORT_COLUMNS[sort.key]) return rows;
    const value = SORT_COLUMNS[sort.key];
    return rows.slice().sort((a, b) => {
      const x = value(a), y = value(b);
      // 같은 값끼리는 항상 최신 이슈가 먼저 오게 한다.
      return (x < y ? -1 : x > y ? 1 : 0) * sort.dir || b.issue - a.issue;
    });
  }

  // 표의 조건 ↔ 공유 링크 쿼리. 알 수 없는 값은 무시한다(링크는 누구나 만들 수 있다).
  // 검토가 무엇을 보고 작성됐는지(집계의 evidence). '없음'은 AI 의 기억만으로 쓴 결과라 사실 확인이 되어 있지 않다.
  const EVIDENCE = [
    { key: "웹검색", icon: "🌐", note: "Google 검색으로 찾은 자료를 근거로 작성했습니다." },
    { key: "공개 자료", icon: "📄", note: "데이터셋 저장소·논문 등 공개 자료를 직접 열어 읽고 작성했습니다." },
    { key: "없음", icon: "⚠️", note: "자료를 조회하지 않고 AI 의 기억만으로 작성했습니다. 본문의 출처 링크도 열어 확인한 것이 아닙니다." },
  ];

  // 검토에 적힌 라이선스와 Hugging Face 저장소 표시를 대조한 결과(scripts/license_check.py). check: 사람이 확인해야 하는 결과
  const LICENSE_CHECKS = {
    "더 엄격": { icon: "⚠️", check: true, note: "저장소에 표시된 라이선스가 검토 내용보다 제한이 많습니다. 사용 전에 저장소에서 확인하세요." },
    "다름": { icon: "📜", check: true, note: "저장소에 표시된 라이선스가 검토 내용과 다릅니다. 공식 배포처의 라이선스를 확인하세요." },
    "별도 조건": { icon: "📜", check: true, note: "저장소가 별도 약관을 쓰고 있습니다. 저장소에 적힌 약관을 직접 확인하세요." },
    "새로 표시됨": { icon: "📜", check: true, note: "검토에서는 라이선스를 찾지 못했지만 저장소에는 표시돼 있습니다. 배포자가 공식 권리자인지 함께 확인하세요." },
    "열 수 없음": { icon: "🚫", check: true, note: "검토에 적힌 저장소를 열 수 없습니다(삭제·비공개·잘못된 주소)." },
    "미표시": { icon: "📜", check: false, note: "저장소에 라이선스 표시가 없습니다. 검토에 적힌 라이선스의 출처를 확인하세요." },
    "일치": { icon: "✅", check: false, note: "검토에 적힌 라이선스가 저장소 표시와 같습니다." },
  };
  const LICENSE_ANY = "확인 필요"; // 사람이 확인해야 하는 결과를 한꺼번에 고르는 필터 값
  const needsLicenseCheck = (r) => !!(r.licenseCheck && LICENSE_CHECKS[r.licenseCheck.result].check);

  // 검토에 적힌 출처 링크를 자동으로 열어 본 결과(scripts/source_check.py). 문제가 있는 링크만 기록된다.
  const SOURCE_PROBLEMS = { "열리지 않음": "주소가 없거나 비공개입니다.", "논문 확인 필요": "논문의 제목·초록에 데이터셋 이름이 없습니다." };
  const SOURCE_ANY = "링크 확인 필요"; // 근거 필터에서 출처 링크에 문제가 있는 검토를 고르는 값
  const hasBadSource = (r) => !!(r.badSources && r.badSources.length);
  function sourceNote(r) {
    if (!hasBadSource(r)) return "";
    const items = r.badSources.map((p) =>
      `<li><strong>${p.kind}</strong> · <a href="${escapeHtml(p.url)}" target="_blank" rel="noopener">${escapeHtml(p.url)}</a>` +
      (p.title ? `<br><span>실제 제목:</span> <span>${escapeHtml(p.title)}</span>` : "") + `</li>`).join("");
    return `<div class="read-warn source-check"><span>⚠️ 아래 출처는 그대로 믿지 말고 직접 확인하세요. AI 가 잘못 적은 주소일 수 있습니다.</span><ul>${items}</ul></div>`;
  }

  // 종합 판정보다 엄격하게 판단된 항목(집계의 verdict_gap: "개인정보: 추가 검토 필요 | …"). 판정은 그대로 두고 알리기만 한다.
  const GAP_ANY = "항목이 더 엄격"; // 예전 공유 링크(verdict=…)에 쓰이던 값. 지금은 판정과 함께 고를 수 있게 gap=1 로 적는다
  function gapNote(r) {
    if (!r.verdict_gap) return "";
    const items = r.verdict_gap.split(" | ").map((s) => {
      const [label, level] = s.split(": ");
      return `<li><strong>${escapeHtml(label)}</strong> · <span>${escapeHtml(level || "")}</span></li>`;
    }).join("");
    return `<div class="read-warn source-check"><span>⚠️ 종합 판정보다 엄격하게 판단된 항목이 있습니다. 사용 전에 해당 항목을 직접 확인하세요.</span><ul>${items}</ul></div>`;
  }

  // 확인할 점 목록. "이유: 이름(설명), #번호(판정)" 형태이며 #번호는 그 이슈로 연결한다.
  function concernNote(r) {
    if (!r.concerns) return "";
    const items = r.concerns.split(" | ").map((s) => {
      const at = s.indexOf(": ");
      const details = at < 0 ? [] : s.slice(at + 2).split(", ").map((d) => {
        const m = /^([^(]+)(?:\((.*)\))?$/.exec(d) || [d, d];
        const issue = /^#(\d+)$/.exec(m[1]);
        const name = issue ? `<a href="https://github.com/${owner}/${repo}/issues/${issue[1]}" target="_blank" rel="noopener">${m[1]}</a>` : `<strong>${escapeHtml(m[1])}</strong>`;
        return `${name}${m[2] ? ` · <span>${escapeHtml(m[2])}</span>` : ""}`;
      });
      return `<li><span>${escapeHtml(at < 0 ? s : s.slice(0, at))}</span>${details.length ? `: ${details.join(", ")}` : ""}</li>`;
    }).join("");
    return `<div class="read-warn source-check"><span>⚠️ 검토 내용에 서로 맞지 않거나 빠진 곳이 있습니다. 사용 전에 직접 확인하세요.</span><ul>${items}</ul></div>`;
  }

  // 사용 전에 사람이 확인해야 하는 이유. 급한 것부터이며 순서는 일괄 재검토(scripts/recheck_unsourced.py 의 SEVERITY)와 같다.
  const CONCERN = "내용 점검 필요"; // 집계의 concerns: 검토문 안에서 서로 맞지 않거나 빠진 곳(scripts/content_check.py)
  const CHECK_REASONS = [
    { text: "저장소 라이선스가 더 엄격", test: (r) => r.license_match === "더 엄격" },
    { text: "출처 링크 문제", test: hasBadSource },
    { text: CONCERN, test: (r) => !!r.concerns },
    { text: "근거 조회 없음", test: (r) => r.evidence === "없음" },
    { text: "항목 판단이 더 엄격", test: (r) => !!r.verdict_gap },
    { text: "라이선스 확인 필요", test: (r) => r.license_match !== "더 엄격" && needsLicenseCheck(r) },
  ];
  const checkReasons = (r) => CHECK_REASONS.filter((c) => c.test(r)).map((c) => c.text);
  // 급한 순서: '사용 가능' 판정(잘못되면 가장 위험하다) → 더 급한 이유 → 이유가 많은 것 → 최신
  function byUrgency(rows) {
    const rank = (r) => {
      const hits = CHECK_REASONS.map((c, i) => (c.test(r) ? i : -1)).filter((i) => i >= 0);
      return [r.verdict === "사용 가능" ? 0 : 1, hits.length ? hits[0] : CHECK_REASONS.length, -hits.length, -r.issue];
    };
    return rows.map((r) => ({ r, k: rank(r) }))
      .sort((a, b) => a.k.reduce((d, v, i) => d || v - b.k[i], 0)).map((x) => x.r);
  }

  // 표의 라이선스 칸: 검토 내용과 어긋나는 경우에만 저장소의 표시를 함께 보여준다.
  function licenseBadge(r) {
    if (!needsLicenseCheck(r)) return "";
    const c = r.licenseCheck, meta = LICENSE_CHECKS[c.result];
    const text = c.result === "열 수 없음" ? "<span>저장소를 열 수 없음</span>" : `<span>저장소 표시:</span> ${escapeHtml(c.license)}`;
    return `<div class="${c.result === "더 엄격" ? "lit-caution" : "lic-live dim"}" title="${meta.note}">${meta.icon} ${text}</div>`;
  }
  function licenseNote(r) {
    const c = r.licenseCheck;
    if (!c) return "";
    const meta = LICENSE_CHECKS[c.result];
    const repo = escapeHtml(c.repo);
    return `<p class="${c.result === "더 엄격" ? "read-warn" : "di-change dim"}">${meta.icon} <span>${meta.note}</span> ` +
      `<a href="https://huggingface.co/datasets/${repo}" target="_blank" rel="noopener">${repo}</a>` +
      (c.license ? ` · <code>${escapeHtml(c.license)}</code>` : "") +
      (c.previous ? ` <span>${escapeHtml(t("라이선스 표시가 {date}에 {before} 에서 바뀌었습니다.", {
        date: new Date(c.changed_at).toLocaleDateString(LOCALE), before: c.previous }))}</span>` : "") + `</p>`;
  }

  function tableQuery(s) {
    const p = new URLSearchParams();
    if (s.search.trim()) p.set("q", s.search.trim());
    if (s.filter) p.set("verdict", s.filter);
    if (s.gap) p.set("gap", "1");
    if (s.changed) p.set("changed", "1");
    if (s.check) p.set("check", s.check === true ? "1" : s.check);
    if (s.confidence) p.set("confidence", s.confidence);
    if (s.litigation) p.set("litigation", s.litigation);
    if (s.evidence) p.set("evidence", s.evidence);
    if (s.license) p.set("license", s.license);
    if (s.privacy) p.set("privacy", s.privacy);
    if (s.when) p.set("when", s.when);
    if (s.sort) p.set("sort", (s.sort.dir < 0 ? "-" : "") + s.sort.key);
    return p.toString();
  }
  // 보고 있는 쪽까지 담은 주소. 조건이 없어도 쪽만 적을 수 있어 tableQuery(조건이 있는지 판단하는 데도 쓴다)와 나눈다.
  function viewQuery(s) {
    const p = new URLSearchParams(tableQuery(s));
    if (s.page > 1) { p.set("page", s.page); p.set("size", s.pageSize); }
    return p.toString();
  }
  function parseTableQuery(query) {
    const p = new URLSearchParams(query);
    const known = (value, list) => (list.includes(value) ? value : null);
    const sort = p.get("sort") || "";
    const key = sort.replace(/^-/, "");
    const page = Number(p.get("page")), size = Number(p.get("size"));
    return {
      ...(Number.isInteger(page) && page > 1 ? { page } : {}),
      ...(DASH_PAGE_SIZES.includes(size) ? { pageSize: size } : {}),
      search: p.get("q") || "",
      filter: known(p.get("verdict"), VERDICTS.map((v) => v.key)),
      gap: p.get("gap") === "1" || p.get("verdict") === GAP_ANY,
      changed: p.get("changed") === "1",
      check: p.get("check") === "1" || known(p.get("check"), [CONCERN]) || false, // true: 이유 전체
      confidence: known(p.get("confidence"), CONFIDENCE.map((c) => c.key)),
      litigation: known(p.get("litigation"), LITIGATION_VALUES),
      evidence: known(p.get("evidence"), [SOURCE_ANY, ...EVIDENCE.map((e) => e.key)]),
      license: known(p.get("license"), [LICENSE_ANY, ...Object.keys(LICENSE_CHECKS)]),
      privacy: known(p.get("privacy"), PRIVACY_VALUES),
      when: (/^\d{4}(?:-\d{2}){0,2}$/.exec(p.get("when") || "") || [null])[0], // 요청한 해·달·날(추이 막대에서 연다)
      sort: Object.keys(SORT_COLUMNS).includes(key) ? { key, dir: sort[0] === "-" ? -1 : 1 } : null,
    };
  }

  const TABLE_CSV_FIELDS = [
    "issue", "dataset", "verdict", "model", "review_confidence", "litigation", "evidence",
    "license_check", "license_judgment", "license_basis",
    "collection_check", "collection_judgment", "collection_basis",
    "privacy_check", "privacy_judgment", "privacy_basis", "created_at", "url", "license_live", "license_match", "source_problems", "verdict_gap", "concerns", "check_reasons", "previous_verdict",
    "litigation_kind", "litigation_case",
  ];
  function csvText(lines) {
    const cell = (v) => {
      let s = String(v === undefined || v === null ? "" : v);
      if (/^[=+\-@\t\r]./.test(s)) s = "'" + s; // 엑셀이 외부 입력을 수식으로 실행하지 않게 한다
      return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
    };
    return lines.map((line) => line.map(cell).join(",")).join("\r\n") + "\r\n";
  }
  const csvField = (r, f) => (f === "check_reasons" ? checkReasons(r).concat(litigationCaution(r) ? "소송 미확인" : []).join(" | ") : r[f]);
  function rowsToCsv(rows) {
    return csvText([TABLE_CSV_FIELDS].concat(rows.map((r) => TABLE_CSV_FIELDS.map((f) => csvField(r, f)))));
  }
  function downloadCsv(name, text) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob(["\ufeff" + text], { type: "text/csv;charset=utf-8" }));
    a.download = `${name}-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  // 링크를 복사하고 버튼에 잠시 알린다. 복사할 수 없는 환경이면 직접 복사할 수 있게 보여준다.
  async function copyLink(btn, url) {
    if (!(await copyText(url))) { window.prompt(t("아래 링크를 복사하세요."), url); return; }
    if (!btn.dataset.label) btn.dataset.label = btn.textContent; // 표시가 남아 있을 때 또 눌러도 원래 이름으로 돌아온다
    btn.textContent = t("✅ 복사됨");
    clearTimeout(btn.copyTimer);
    btn.copyTimer = setTimeout(() => { btn.textContent = btn.dataset.label; }, 2000);
  }

  // 집계는 매일 갱신된다. 이틀 넘게 멈춰 있으면 지난 일수를 돌려준다(정상이면 0).
  function staleDays(exportedAt, now) {
    const days = Math.floor((now - Date.parse(exportedAt || "")) / 86400000);
    return days >= 2 ? days : 0;
  }

  const dashState = {
    evidence: null, license: null, litigation: null, privacy: null, when: null, gap: false, changed: false, check: false, sort: null, // sort: { key, dir } (dir: 1 오름차순, -1 내림차순), null 이면 최신 요청순
    changes: new Map(), // 재검토로 판정이 달라진 이슈(verdictChanges)
    rows: [], exportedAt: "", filter: null, confidence: null, search: "", loaded: false, page: 1, pageSize: 5,
    section: null, // 대시보드 세부 메뉴(선택된 섹션 key)
    litSearch: "", litKind: "", // 소송 현황 검색어·종류
    litPage: 1, litPageSize: 5, // 소송 현황 게시판 페이지네이션
    jump: false, // 주소로 들어와 처음 그릴 때만 해당 검토로 스크롤한다
    lookup: "", // 여러 개 한번에 조회에 입력한 목록
    trendUnit: "day", // 검토 추이 단위(day/month/year)
  };
  const DASH_PAGE_SIZES = [5, 10, 15, 30, 50, 70, 100];

  function loadDashboard(force) {
    const body = $("#dash-body");
    if (!body) return;
    if (dashState.loaded && !force) return;
    dashState.loaded = true;
    body.innerHTML = '<p class="dim">불러오는 중…</p>';
    loadReviewData(force)
      .then(({ rows, exportedAt }) => {
        dashState.rows = rows;
        dashState.changes = verdictChanges(rows);
        dashState.exportedAt = exportedAt;
        renderDashboard();
      })
      .catch(() => {
        dashState.loaded = false; // 다시 들어오면 새로 받아 본다
        loadFailed(body, () => loadDashboard(true), ghLinkHtml);
      });
  }

  function renderDashboard() {
    const body = $("#dash-body");
    if (!body) return;
    const rows = dashState.rows;
    if (!rows.length) {
      body.innerHTML = '<p class="dim">아직 집계된 검토 결과가 없습니다.</p>';
      return;
    }
    // 실제 집계 완료 시각. 구버전 데이터는 이슈 updated_at 최댓값을 폴백으로 사용한다.
    let latest = dashState.exportedAt;
    if (!latest) {
      rows.forEach((r) => { if ((r.updated_at || "") > latest) latest = r.updated_at; });
    }
    const stale = staleDays(dashState.exportedAt, Date.now());
    const latestTxt = latest ? new Date(latest).toLocaleString(LOCALE) : "-";

    // 세부 메뉴(섹션) 목록. html 이 빈 문자열이면(예: 소송 이력 없음) 메뉴에서 제외한다.
    const sections = [
      { key: "stats",      label: "🧭 검토 현황",        html: statsSection(rows) },
      { key: "litigation", label: "⚖️ 소송 현황",        html: litigationSection(rows) },
      { key: "charts",     label: "📈 시각화",           html: chartsSection(rows) },
      { key: "trend",      label: "🗓️ 검토 추이",        html: trendSection(rows) },
      { key: "table",      label: "🗂️ 데이터셋별 결과",  html: tableSection() },
      { key: "lookup",     label: "📋 여러 개 한번에 조회", html: lookupSection() },
      { key: "confidence", label: "💬 만족도",           html: confidenceSection(rows) },
    ].filter((s) => s.html && s.html.trim());

    // 선택된 섹션이 없거나 더 이상 존재하지 않으면 첫 번째 섹션을 기본값으로.
    if (!dashState.section || !sections.some((s) => s.key === dashState.section)) {
      dashState.section = sections.length ? sections[0].key : "";
    }

    const nav = sections.map((s) =>
      `<button class="dash-navbtn${s.key === dashState.section ? " active" : ""}" ` +
      `type="button" data-section="${s.key}"` +
      `${s.key === dashState.section ? ' aria-current="page"' : ""}>${s.label}</button>`
    ).join("");

    const panels = sections.map((s) =>
      `<div class="dash-panel" data-section-panel="${s.key}"${s.key === dashState.section ? "" : " hidden"}>` +
      `${s.html}</div>`
    ).join("");

    body.innerHTML =
      `<p class="dash-updated dim">최근 집계: ${escapeHtml(latestTxt)} · 총 <strong>${rows.length}</strong>건</p>` +
      (stale ? `<p class="dash-stale" role="status">${escapeHtml(t("⚠️ 집계가 {n}일째 갱신되지 않았습니다. 최근 검토는 '검토 결과' 메뉴에서 확인하세요.", { n: stale }))}</p>` : "") +
      `<nav class="dash-subnav" aria-label="대시보드 세부 메뉴">${nav}</nav>` +
      `<div class="dash-panels">${panels}</div>`;

    bindDashSubnav();
    revealDashMenu();
    const jump = dashState.jump;
    bindDashTable();
    bindLitTable();
    if (dashState.reveal && !(jump && /^\s*#\d+\s*$/.test(dashState.search))) showDashSection(); // 검토 하나의 주소는 그 행으로 옮긴다
    dashState.reveal = false;
    bindTrend();
    bindLookup();
  }

  // 열린 메뉴의 첫머리가 화면 밖(또는 한참 아래)이면 보이게 옮긴다.
  function showDashSection() {
    const body = $("#dash-body"), panel = body && body.querySelector(".dash-panels");
    if (!panel) return;
    const top = panel.getBoundingClientRect().top;
    if (top < 0 || top > window.innerHeight * 0.6) body.scrollIntoView({ block: "start" });
  }
  // 다음 쪽으로 넘겼을 때 새 목록의 첫 줄이 화면 위로 지나가 있으면 그 자리로 되돌린다.
  function backToListTop(list) {
    if (!list) return;
    const nav = list.closest("#dash-body") && $(".dash-subnav");
    const top = list.getBoundingClientRect().top - (nav ? nav.offsetHeight : 0) - 8;
    if (top < 0) window.scrollBy(0, top);
  }

  // 좁은 화면에서 한 줄로 밀어 보는 세부 메뉴를, 지금 열린 메뉴가 보이는 자리까지 옮긴다.
  function revealDashMenu() {
    const nav = $(".dash-subnav"), btn = nav && nav.querySelector(".active");
    if (btn) nav.scrollLeft = btn.offsetLeft - (nav.clientWidth - btn.offsetWidth) / 2;
  }

  // 지정한 섹션만 보이고 나머지는 숨긴다(세부 메뉴/딥링크 공통).
  // 모든 패널을 DOM 에 렌더한 뒤 표시만 토글하므로 표/차트 바인딩이 유지된다.
  // 현재 데이터에 없는 섹션이면 false 를 반환하고 아무것도 바꾸지 않는다.
  function activateDashSection(key) {
    const nav = $(".dash-subnav");
    if (!nav) return false;
    const btns = Array.prototype.slice.call(nav.querySelectorAll(".dash-navbtn"));
    if (!btns.some((b) => b.getAttribute("data-section") === key)) return false;
    btns.forEach((b) => {
      markCurrent(b, b.getAttribute("data-section") === key);
    });
    document.querySelectorAll("#dash-body .dash-panel").forEach((p) => {
      p.hidden = p.getAttribute("data-section-panel") !== key;
    });
    dashState.section = key;
    revealDashMenu();
    return true;
  }

  // 세부 메뉴 클릭 → URL 해시(#dashboard/<section>)를 갱신해 딥링크·뒤로가기 지원.
  function bindDashSubnav() {
    const nav = $(".dash-subnav");
    if (!nav) return;
    const btns = Array.prototype.slice.call(nav.querySelectorAll(".dash-navbtn"));
    btns.forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.getAttribute("data-section");
        const frag = "dashboard/" + key;
        if ("#" + frag === location.hash) activateDashSection(key); // 같은 링크 재클릭 보정
        else location.hash = frag; // hashchange → applyTabFromHash → activateDashSection
        // 섹션 전환 시 대시보드 상단이 보이도록 스크롤(긴 표에서 편의).
        const body = $("#dash-body");
        if (body && typeof body.scrollIntoView === "function") {
          body.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      });
    });
  }

  // ── ⚖️ 소송·분쟁이 보고된 데이터셋 현황 ─────────────────────────────
  // 소송/법적 분쟁 이력이 확인된('litigation === 있음') 데이터셋을,
  // 사건명·사건번호·원고·피고·근거 강도와 함께 표로 보여주고,
  // 행을 펼치면 침해 주장 요지·원고의 입증 방법(판단 기준)·소장 인용 등을 열람한다.
  const LIT_STRENGTH = {
    "강": { label: "강 · 직접 자인", cls: "high", order: 0 },
    "중": { label: "중 · 간접 자인", cls: "mid", order: 1 },
    "약": { label: "약 · 정황 근거", cls: "low", order: 2 },
  };
  function litStrengthMeta(s) {
    return LIT_STRENGTH[s] || { label: "확인 불가", cls: "none", order: 3 };
  }
  // 값이 있으면 이스케이프해 반환, 없으면 '—'(dim). undefined(구버전 JSON)도 안전 처리.
  function litCell(v) {
    return v && String(v).trim() ? escapeHtml(v) : '<span class="dim">—</span>';
  }
  // 당사자(원고/피고) 인라인 표기: 값이 없으면 '미상'.
  function litParty(v) {
    return v && String(v).trim() ? escapeHtml(v) : '<span class="dim">미상</span>';
  }

  // 소송 현황 게시판: 페이지당 개수 옵션
  const LIT_PAGE_SIZES = [5, 10, 15, 20, 30, 50, 70, 100];

  // 보고된 내용의 종류(집계 litigation_kind). 경고장·삭제 요청이나 원본 데이터의 소송을 이 데이터셋의 소송으로 오해하지 않게 구분한다.
  const LIT_KINDS = {
    "소송": { label: "소송", cls: "suit", hint: "이 데이터셋의 이용이 문제된 소송이 보고되었습니다." },
    "관련 소송": { label: "관련 소송", cls: "related", hint: "이 데이터셋의 직접 소송은 확인되지 않았고, 원본·유사 데이터나 모델의 소송이 보고되었습니다." },
    "분쟁 이력": { label: "소송 없음 · 분쟁 이력", cls: "dispute", hint: "소송은 확인되지 않았고, 경고장·삭제 요청·배포 중단 같은 분쟁이 보고되었습니다." },
  };
  const litKindOf = (r) => (Object.prototype.hasOwnProperty.call(LIT_KINDS, r.litigation_kind) ? r.litigation_kind : "소송");

  // 소송·분쟁이 보고된 검토의 상세와 인쇄본에 넣는 안내. 표의 '있음'만으로는 이 데이터셋의 소송인지 알 수 없다.
  function litigationNote(r) {
    if (r.litigation !== "있음") return "";
    const key = litKindOf(r), kind = LIT_KINDS[key];
    const cell = (v) => basisCell(v, r.reviewed_at || r.updated_at, r.badSources);
    const line = (label, v) => (String(v || "").trim() ? `<li><span>${label}</span> ${cell(v)}</li>` : "");
    return `<div class="${key === "소송" ? "read-warn" : "di-change"} lit-note"><p>⚖️ <strong>${kind.label}</strong> <span>${kind.hint}</span>` +
      (r.web_search === "아니오" ? " <span>웹검색으로 확인되지 않은 내용입니다.</span>" : "") + `</p>` +
      `<ul>${line("사건:", r.litigation_case)}${line("진행 상태:", r.litigation_status)}${line("내부 판단:", r.litigation_judgment)}</ul>` +
      `<p class="no-print"><a href="#dashboard/litigation?${new URLSearchParams({ q: r.dataset || "" })}">소송 현황에서 자세히 보기 →</a></p></div>`;
  }

  let litRows = [];

  // 카드 1개(컴팩트): 데이터셋명+강도 배지 / 사건명 / 원고 v. 피고 · 사건번호.
  // 침해 주장 요지(teaser)는 세로 공간 절약을 위해 카드에서 빼고 상세(펼침)에서 표시한다.
  function litCardHtml(r, idx) {
    const sm = litStrengthMeta(r.litigation_strength);
    const dsName = r.dataset || ("#" + r.issue);
    const kind = LIT_KINDS[litKindOf(r)];
    const caseText = String(r.litigation_case || r.litigation_overview || "").trim();
    const caseName = caseText ? escapeHtml(plainLinks(caseText)) : '<span class="dim">사건명 확인 불가</span>';
    const hasParties = [r.litigation_plaintiff, r.litigation_defendant].some((v) => String(v || "").trim());
    const docket = r.litigation_docket && String(r.litigation_docket).trim()
      ? `<span class="lit-dot" aria-hidden="true">·</span>` +
        `<span class="lit-docket">📁 <span>${escapeHtml(r.litigation_docket)}</span></span>`
      : "";
    return (
      `<div class="lit-card sev-${sm.cls}" data-lit="${idx}" role="button" tabindex="0" aria-expanded="false">` +
      `<div class="lit-card-head">` +
      `<span class="lit-card-ds"><span class="chev" aria-hidden="true">▸</span>${escapeHtml(dsName)}</span>` +
      `<span class="lbadge ${sm.cls}">${sm.label}</span></div>` +
      `<div class="lit-tags"><span class="lit-kind ${kind.cls}" title="${kind.hint}">${kind.label}</span>` +
      (r.web_search === "아니오" ? '<span class="lit-kind unverified" title="웹검색 없이 AI 의 지식으로 작성된 내용입니다. 사건이 실제로 있는지, 이 데이터셋과 관련 있는지 직접 확인하세요.">⚠️ 웹검색으로 확인되지 않음</span>' : "") +
      `</div>` +
      `<div class="lit-card-case">⚖️ ${caseName}</div>` +
      (hasParties || docket
        ? `<div class="lit-parties">` +
          (hasParties
            ? `<span class="lit-party plaintiff"><span class="role">원고</span>${litParty(plainLinks(r.litigation_plaintiff))}</span>` +
              `<span class="lit-vs">v.</span>` +
              `<span class="lit-party defendant"><span class="role">피고</span>${litParty(plainLinks(r.litigation_defendant))}</span>`
            : "") +
          docket +
          `</div>`
        : "") +
      `<div class="lit-card-detail" data-lit-detail="${idx}" hidden>${litDetailHtml(r)}</div>` +
      `</div>`
    );
  }

  // 검색어를 적용한 {r, i} 목록.
  // 검색 대상: 데이터셋 명칭 · 소송 원고 · 소송 피고 · 소송번호(도켓) · 사건명.
  // (원고/피고가 '미상'인 건도 당사자명이 사건명에 담기는 경우가 많아 사건명도 포함한다.
  //  예: 피고 필드가 비어도 사건명 "Nassif et al v. Samsung Electronics ..." 로 검색 가능)
  function litFiltered() {
    const q = (dashState.litSearch || "").trim().toLowerCase();
    const all = litRows.map((r, i) => ({ r, i })).filter(({ r }) => !dashState.litKind || litKindOf(r) === dashState.litKind);
    if (!q) return all;
    return all.filter(({ r }) => {
      const haystack = [
        r.dataset || ("#" + r.issue), // 데이터셋 명칭
        r.litigation_plaintiff,       // 소송 원고 명칭
        r.litigation_defendant,       // 소송 피고 명칭
        r.litigation_docket,          // 소송번호 명칭(도켓)
        r.litigation_case,            // 사건명(당사자명이 포함되는 경우 대비)
        r.litigation_overview,        // 소송 개요(사건명을 따로 적지 않은 경우)
      ]
        .map((v) => String(v || "").toLowerCase())
        .join(" ");
      return haystack.includes(q);
    });
  }

  // 현재 페이지/검색어 기준으로 카드 목록을 다시 그린다(게시판 페이지네이션).
  function renderLitList() {
    const list = $("#lit-list");
    if (!list) return;
    const items = litFiltered();
    const total = items.length;
    const size = dashState.litPageSize;
    const pages = Math.max(1, Math.ceil(total / size));
    if (dashState.litPage > pages) dashState.litPage = pages;
    if (dashState.litPage < 1) dashState.litPage = 1;
    const start = (dashState.litPage - 1) * size;
    const pageItems = items.slice(start, start + size);

    list.innerHTML = pageItems.map(({ r, i }) => litCardHtml(r, i)).join("");

    const empty = $("#lit-empty");
    if (empty) empty.hidden = total > 0;
    const countEl = $("#lit-search-count");
    if (countEl) {
      const q = (dashState.litSearch || "").trim();
      countEl.textContent = q || dashState.litKind ? t("{total}건 검색됨 / 전체 {all}건", { total, all: litRows.length }) : t("총 {all}건", { all: litRows.length });
    }
    updateLitPager(total, pages);
  }

  function updateLitPager(total, pages) {
    const pager = $("#lit-pager");
    if (!pager) return;
    if (total <= 0) { pager.hidden = true; return; }
    pager.hidden = false;
    const info = $("#lit-page-info");
    const prev = $("#lit-prev");
    const next = $("#lit-next");
    if (info) info.textContent = t("{p} / {n} 페이지 · 총 {total}건", { p: dashState.litPage, n: pages, total });
    if (prev) prev.disabled = dashState.litPage <= 1;
    if (next) next.disabled = dashState.litPage >= pages;
  }

  function litigationSection(rows) {
    const kindOrder = Object.keys(LIT_KINDS);
    litRows = (rows || [])
      .filter((r) => r.litigation === "있음")
      .sort((a, b) =>
        kindOrder.indexOf(litKindOf(a)) - kindOrder.indexOf(litKindOf(b)) ||
        litStrengthMeta(a.litigation_strength).order - litStrengthMeta(b.litigation_strength).order ||
        String(a.dataset || "").localeCompare(String(b.dataset || ""))
      );
    if (!litRows.length) return "";
    if (dashState.litPage < 1) dashState.litPage = 1;

    const sizeOpts = LIT_PAGE_SIZES.map((n) =>
      `<option value="${n}"${n === dashState.litPageSize ? " selected" : ""}>${n}</option>`
    ).join("");

    const kindOpts = [`<option value="">모든 종류</option>`].concat(kindOrder.map((k) =>
      `<option value="${k}"${k === dashState.litKind ? " selected" : ""}>${t(LIT_KINDS[k].label)} (${litRows.filter((r) => litKindOf(r) === k).length})</option>`
    )).join("");

    return (
      `<div class="dash-section"><h3>⚖️ 소송·분쟁이 보고된 데이터셋 현황 ` +
      `<span class="dim" style="font-size:0.8rem">(${litRows.length}건)</span></h3>` +
      `<div class="lit-intro"><span class="lit-intro-icon" aria-hidden="true">🚨</span>` +
      `<p>AI 검토에서 <strong>소송이나 저작권 분쟁이 보고된</strong> 데이터셋입니다. 아래 데이터셋을 AI 모델 학습에 사용하면 ` +
      `같은 <strong>법적 리스크</strong>에 노출될 수 있으니 주의가 필요합니다. ` +
      `이 데이터셋의 소송인지, 원본 데이터의 소송인지, 소송 전 분쟁인지 <strong>종류 표시</strong>를 함께 확인하세요. ` +
      `카드를 클릭하면 <strong>침해 주장 요지 · 원고의 입증 방법 · 소장 원문 인용 · 내부 판단</strong> 등 상세 정보가 펼쳐집니다.</p></div>` +
      `<div class="lit-controls">` +
      `<input type="search" id="lit-search" class="results-search" ` +
      `placeholder="🔍 데이터셋 명칭 · 원고 · 피고 · 소송번호로 검색" aria-label="소송 현황 검색 (데이터셋명·원고·피고·소송번호)" ` +
      `value="${escapeHtml(dashState.litSearch || "")}" />` +
      `<select id="lit-kind" class="dash-select" aria-label="소송·분쟁 종류">${kindOpts}</select>` +
      `<label class="page-size">페이지당 <select id="lit-page-size">${sizeOpts}</select> 개</label>` +
      `<span id="lit-search-count" class="lit-search-count dim"></span>` +
      `</div>` +
      `<div class="lit-list" id="lit-list"></div>` +
      `<p id="lit-empty" class="dim lit-empty" hidden>🐶 조건과 일치하는 데이터셋이 없습니다.</p>` +
      `<div id="lit-pager" class="results-pager" hidden>` +
      `<button id="lit-prev" class="btn ghost small" type="button">← 이전</button>` +
      `<span id="lit-page-info" class="page-info"></span>` +
      `<button id="lit-next" class="btn ghost small" type="button">다음 →</button></div>` +
      `<p class="lit-legend dim">침해 입증 근거 강도 &nbsp; ` +
      `<span class="lbadge high">강 · 직접 자인</span> 피고 자인·법원 인정 &nbsp; ` +
      `<span class="lbadge mid">중 · 간접 자인</span> 논증적 추론 &nbsp; ` +
      `<span class="lbadge low">약 · 정황 근거</span> 명칭만 언급</p>` +
      `</div>`
    );
  }

  function litDetailHtml(r) {
    const field = (label, val, wide) =>
      `<div class="lit-field${wide ? " wide" : ""}"><dt>${label}</dt>` +
      `<dd>${val && String(val).trim() ? basisCell(val, r.updated_at) : '<span class="dim">—</span>'}</dd></div>`;
    const quote = r.litigation_quote && String(r.litigation_quote).trim()
      ? `<blockquote class="lit-quote">${basisCell(r.litigation_quote, r.updated_at)}</blockquote>`
      : '<span class="dim">—</span>';
    return (
      `<div class="lit-detail"><dl class="lit-grid">` +
      (r.litigation_case && r.litigation_overview ? field("개요", r.litigation_overview, true) : "") +
      field("법원", r.litigation_court) +
      field("사건 상태", r.litigation_status, true) +
      field("침해 주장 요지", r.litigation_claim, true) +
      field("원고가 어떻게 알아냈는가 (판단 기준)", r.litigation_how, true) +
      field("소장 항 번호", r.litigation_paragraph) +
      `<div class="lit-field wide"><dt>소장 원문 인용</dt><dd>${quote}</dd></div>` +
      field("요약", r.litigation_summary, true) +
      field("내부 판단", r.litigation_judgment, true) +
      field("판단 근거", r.litigation_basis, true) +
      `</dl>` +
      `<p class="lit-foot"><a class="btn ghost small" href="${escapeHtml(r.url || "#")}" ` +
      `target="_blank" rel="noopener">GitHub 이슈 #${r.issue} 원문 보기 →</a></p></div>`
    );
  }

  function bindLitTable() {
    const list = $("#lit-list");
    if (!list) return;
    const toggle = (card) => {
      const detail = card.querySelector(".lit-card-detail");
      if (!detail) return;
      detail.hidden = !detail.hidden;
      card.classList.toggle("open", !detail.hidden);
      card.setAttribute("aria-expanded", detail.hidden ? "false" : "true");
    };
    // 카드가 재렌더돼도 유지되도록 컨테이너(#lit-list)에 이벤트 위임.
    list.addEventListener("click", (e) => {
      if (e.target.closest("a")) return;                // 링크 클릭은 통과(새 탭 열기)
      if (e.target.closest(".lit-card-detail")) return; // 펼쳐진 상세 내부 클릭은 접힘 방지
      const card = e.target.closest(".lit-card");
      if (card) toggle(card);
    });
    list.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      const card = e.target.closest(".lit-card");
      if (card && e.target === card) { e.preventDefault(); toggle(card); }
    });

    const scrollTop = () => {
      const sec = list.closest(".dash-section");
      if (sec && typeof sec.scrollIntoView === "function") {
        sec.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    };

    // ── 데이터셋 명칭 검색 ──
    const search = $("#lit-search");
    if (search) {
      search.addEventListener("input", () => {
        dashState.litSearch = search.value;
        dashState.litPage = 1;
        renderLitList();
      });
    }
    const kindSel = $("#lit-kind");
    if (kindSel) {
      kindSel.addEventListener("change", () => {
        dashState.litKind = kindSel.value;
        dashState.litPage = 1;
        renderLitList();
      });
    }
    // ── 페이지당 개수 변경 ──
    const sizeSel = $("#lit-page-size");
    if (sizeSel) {
      sizeSel.addEventListener("change", () => {
        dashState.litPageSize = parseInt(sizeSel.value, 10) || 5;
        dashState.litPage = 1;
        renderLitList();
      });
    }
    // ── 페이지 이동 ──
    const prev = $("#lit-prev");
    const next = $("#lit-next");
    if (prev) prev.addEventListener("click", () => { dashState.litPage -= 1; renderLitList(); scrollTop(); });
    if (next) next.addEventListener("click", () => { dashState.litPage += 1; renderLitList(); scrollTop(); });

    renderLitList();
  }

  // ── ① 요약 통계 카드 ────────────────────────────────────────
  // 판정 4분류가 무엇을 뜻하는지 처음 보는 사람도 알 수 있게 한 줄 설명.
  const VERDICT_MEANING = {
    "사용 가능": "확인된 문제 없음 — 사용 가능",
    "추가 검토 필요": "일부 확인·조건 필요 — 검토 후 사용",
    "사용 비권고": "법적 리스크 큼 — 사용 지양",
    "미판정": "정보 부족 — 추가 확인 필요",
  };

  function statsSection(rows) {
    const total = rows.length;
    const counts = { "사용 가능": 0, "추가 검토 필요": 0, "사용 비권고": 0, "미판정": 0 };
    rows.forEach((r) => { counts[verdictMeta(r.verdict).key]++; });
    const privacyIn = rows.filter((r) => r.verdict && privacyOf(r) === "포함").length;
    const litig = rows.filter((r) => r.litigation === "있음").length;
    const litigUnknown = rows.filter((r) => r.litigation === "확인 불가").length;
    const reviewed = rows.filter((r) => r.status === "reviewed").length;
    const usable = counts["사용 가능"];
    const usablePct = total ? Math.round((usable / total) * 100) : 0;

    // ① 판정 분포를 한 줄로 보여주는 구성 막대(사용 가능 여부 비율을 한눈에)
    const segs = VERDICTS.filter((v) => counts[v.key] > 0).map((v) => {
      const pct = total ? (counts[v.key] / total) * 100 : 0;
      const label = pct >= 9 ? `${v.icon} ${Math.round(pct)}%` : "";
      return `<span class="st-seg ${v.cls}" style="width:${pct.toFixed(2)}%" ` +
        `title="${v.icon} ${v.key} · ${counts[v.key]}건 (${Math.round(pct)}%)">${label}</span>`;
    }).join("");

    // ② 판정별 카드(큰 숫자 + 뜻풀이)
    const cards = VERDICTS.map((v) => {
      const c = counts[v.key];
      const pct = total ? Math.round((c / total) * 100) : 0;
      return `<a class="st-card ${v.cls}" href="#dashboard/table?${tableQuery({ search: "", filter: v.key })}">` +
        `<div class="st-card-top"><span class="st-emoji">${v.icon}</span>` +
        `<span class="st-count">${c}<span class="st-unit">건</span></span>` +
        `<span class="st-pct">${pct}%</span></div>` +
        `<div class="st-name">${v.key}</div>` +
        `<div class="st-mean">${VERDICT_MEANING[v.key]}</div>` +
        `</a>`;
    }).join("");

    const unsourced = rows.filter((r) => r.evidence === "없음");
    const unsourcedUsable = unsourced.filter((r) => r.verdict === "사용 가능").length;

    const licenseCheck = rows.filter(needsLicenseCheck).length;
    const stricterUsable = rows.filter((r) => r.verdict === "사용 가능" && r.licenseCheck && r.licenseCheck.result === "더 엄격").length;

    const gapUsable = rows.filter((r) => r.verdict === "사용 가능" && r.verdict_gap).length;
    const badSource = rows.filter(hasBadSource);
    const badSourceUsable = badSource.filter((r) => r.verdict === "사용 가능").length;

    // '사용 가능' 판정이라도 사용 전에 확인할 것이 있는 검토: 한 줄 요약 + 이유별 목록
    const litigUsable = rows.filter(litigationCaution).length;
    const usableCheck = rows.filter((r) => r.verdict === "사용 가능" && checkReasons(r).length).length;
    const warnItem = (n, text, where) => (n ? `<li><strong>${n}건</strong>은 ${text} ` +
      `<a href="#dashboard/table?${tableQuery({ search: "", filter: "사용 가능", ...where })}">목록 보기</a></li>` : "");

    // ③ 세부 리스크 지표(뜻풀이 포함)
    // where: 숫자를 눌렀을 때 열 목록의 조건. 없으면 숫자만 보여준다.
    const riskTile = (ico, num, label, hint, where) =>
      `<div class="st-risk"><span class="st-risk-ico" aria-hidden="true">${ico}</span>` +
      `<div><div class="st-risk-num">${where ? `<a href="#dashboard/table?${tableQuery({ search: "", ...where })}">${num}</a>` : num}</div>` +
      `<div class="st-risk-label">${label} <span class="dim">${hint}</span></div></div></div>`;

    return (
      `<div class="dash-section"><h3>🧭 검토 현황</h3>` +
      `<p class="st-intro">지금까지 <strong>${total}개</strong> 데이터셋의 법적 리스크를 검토했습니다. ` +
      `각 데이터셋은 <strong>사용 가능 여부</strong>에 따라 아래 4가지로 분류되며, 이 중 ‘사용 가능’으로 판정된 ` +
      `데이터셋은 <strong class="st-hl-ok">${usable}개 · ${usablePct}%</strong>입니다.</p>` +
      (usableCheck ? `<div class="read-warn"><p>⚠️ ‘사용 가능’ 판정 ${usable}건 중 <strong>${usableCheck}건</strong>은 사용 전에 확인이 필요합니다. ` +
        `<a href="#dashboard/table?${tableQuery({ search: "", filter: "사용 가능", check: true })}">급한 것부터 보기</a></p><ul>` +
        warnItem(stricterUsable, "저장소에 표시된 라이선스의 제한이 검토 내용보다 많습니다.", { license: "더 엄격" }) +
        warnItem(badSourceUsable, "열리지 않거나 다른 논문일 수 있는 출처를 근거로 들었습니다.", { evidence: SOURCE_ANY }) +
        warnItem(rows.filter((r) => r.verdict === "사용 가능" && r.concerns).length, "검토 내용에 서로 맞지 않거나 빠진 곳이 있습니다.", { check: CONCERN }) +
        warnItem(unsourcedUsable, "자료를 조회하지 않은 결과입니다.", { evidence: "없음" }) +
        warnItem(gapUsable, "일부 항목이 더 엄격하게 판단됐습니다.", { gap: true }) +
        `</ul></div>` : "") +
      (litigUsable ? `<p class="dim">⚖️ 이와 별도로 ‘사용 가능’ 판정 중 <strong>${litigUsable}건</strong>은 관련 소송이 있는지 조사하지 못했습니다. ` +
        `<a href="#dashboard/table?${tableQuery({ search: "", filter: "사용 가능", litigation: "확인 불가" })}">목록 보기</a></p>` : "") +
      `<div class="st-bar" role="img" aria-label="판정 분포: 사용 가능 ${counts["사용 가능"]}건, 추가 검토 필요 ${counts["추가 검토 필요"]}건, 사용 비권고 ${counts["사용 비권고"]}건, 미판정 ${counts["미판정"]}건">${segs}</div>` +
      `<div class="st-cards">${cards}</div>` +
      `<div class="st-risks">` +
      riskTile("🔒", `${privacyIn}건`, "개인정보 포함", "(얼굴·음성 등, 포함 가능성이 높은 것도 셈)", { privacy: "포함" }) +
      riskTile("⚖️", `${litig}건`, "소송·분쟁 보고", "(관련 소송·분쟁 이력 포함)", { litigation: "있음" }) +
      riskTile("❔", `${litigUnknown}건`, "소송 여부 확인 불가", "(웹검색 없이 검토됨)", { litigation: "확인 불가" }) +
      riskTile("⚠️", `${unsourced.length}건`, "근거 조회 없음", "(AI 의 기억만으로 작성됨)", { evidence: "없음" }) +
      (rows.some((r) => r.licenseCheck) ? riskTile("📜", `${licenseCheck}건`, "라이선스 확인 필요", "(저장소 표시와 다르거나 열 수 없음)", { license: LICENSE_ANY }) : "") +
      (badSource.length ? riskTile("🔗", `${badSource.length}건`, "출처 확인 필요", "(열리지 않거나 다른 논문일 수 있음)", { evidence: SOURCE_ANY }) : "") +
      (rows.some(verdictChanged) ? riskTile("🔁", `${rows.filter(verdictChanged).length}건`, "판정이 바뀜", "(재검토했거나 같은 이름의 검토와 다름)", { changed: true }) : "") +
      riskTile("📄", `${reviewed}/${total}`, "검토 완료", "(전체 대비 완료 건수)") +
      `</div>` +
      `</div>`
    );
  }

  // ── ② AI 자동리뷰 결과 만족도 ───────────────────────────────
  function confidenceSection(rows) {
    const counts = { high: 0, medium: 0, low: 0, bad: 0, none: 0 };
    rows.forEach((r) => { counts[confidenceMeta(r.review_confidence).key]++; });
    const total = rows.length;
    const responses = total - counts.none;
    const responseRate = total ? Math.round((responses / total) * 100) : 0;
    // 응답(미응답 제외) 중 긍정(High) 비율 — 한눈에 보는 만족 지표
    const posRate = responses ? Math.round((counts.high / responses) * 100) : 0;

    // ① 상단 구성 막대: 전체 분포를 한 줄로 한눈에.
    const segs = CONFIDENCE.filter((m) => counts[m.key] > 0).map((m) => {
      const pct = total ? (counts[m.key] / total) * 100 : 0;
      const label = pct >= 9 ? `${m.icon} ${Math.round(pct)}%` : "";
      return `<span class="cf-seg ${m.cls}" style="width:${pct.toFixed(2)}%" ` +
        `title="${m.icon} ${m.label} · ${counts[m.key]}건 (${Math.round(pct)}%)">${label}</span>`;
    }).join("");

    // ② 레벨별 카드: 큰 숫자 + 색상 강조로 가독성 확보.
    const cards = CONFIDENCE.map((m) => {
      const count = counts[m.key];
      const pct = total ? Math.round((count / total) * 100) : 0;
      return `<div class="cf-card ${m.cls}">` +
        `<div class="cf-emoji">${m.icon}</div>` +
        `<div class="cf-label">${m.label}</div>` +
        `<div class="cf-count">${count}<span class="cf-unit">건</span></div>` +
        `<div class="cf-pct">${pct}%</div>` +
        `</div>`;
    }).join("");

    return (
      `<div class="dash-section"><h3>💬 AI 자동리뷰 결과 만족도</h3>` +
      `<div class="cf-summary">` +
      `<div class="cf-score"><div class="cf-score-num">${posRate}<span class="cf-score-unit">%</span></div>` +
      `<div class="cf-score-label">😊 High 만족 비율<br><span class="dim">(응답 ${responses}건 기준)</span></div></div>` +
      `<div class="cf-bar-wrap"><div class="cf-bar" role="img" ` +
      `aria-label="만족도 구성: High ${counts.high}건, Medium ${counts.medium}건, Low ${counts.low}건, Bad ${counts.bad}건, 미응답 ${counts.none}건">${segs}</div>` +
      `<div class="cf-bar-legend">` +
      CONFIDENCE.map((m) => `<span class="cf-lg"><span class="cf-dot ${m.cls}"></span>${m.icon} ${m.label} <strong>${counts[m.key]}</strong></span>`).join("") +
      `</div></div></div>` +
      `<div class="cf-cards">${cards}</div>` +
      `<p class="dash-meta-line"><span>응답 <strong>${responses}</strong>/${total}건</span>` +
      `<span>응답률 <strong>${responseRate}%</strong></span></p></div>`
    );
  }

  // ── ③ 시각화: 판정 분포(도넛) + 항목별 리스크(스택 막대) ──────
  function chartsSection(rows) {
    const counts = {};
    VERDICTS.forEach((v) => { counts[v.key] = 0; });
    rows.forEach((r) => { counts[verdictMeta(r.verdict).key]++; });
    const total = rows.length;
    const segs = VERDICTS.filter((v) => counts[v.key] > 0)
      .map((v) => ({ value: counts[v.key], color: v.color, label: v.key }));

    const legend = VERDICTS.map((v) => {
      const c = counts[v.key];
      const pct = total ? Math.round((c / total) * 100) : 0;
      return (
        `<div class="lg"><span class="sw" style="background:${v.color}"></span>` +
        `<span>${v.icon} ${v.key}</span>` +
        `<span class="lg-count">${c}건 · ${pct}%</span></div>`
      );
    }).join("");

    // 항목별 리스크 스택
    const levels = ["low", "mid", "high", "unknown", "none"];
    const riskBars = ITEMS.map((it) => {
      const c = { low: 0, mid: 0, high: 0, unknown: 0, none: 0 };
      rows.forEach((r) => { c[itemRisk(r, it.key)]++; });
      const segsHtml = levels
        .filter((lv) => c[lv] > 0)
        .map((lv) => {
          const pct = (c[lv] / total) * 100;
          return `<span class="stack-seg seg-${lv}" style="width:${pct.toFixed(1)}%" ` +
            `title="${RISK_META[lv].label}: ${c[lv]}건"></span>`;
        }).join("");
      const risky = c.mid + c.high + c.unknown;
      return (
        `<div class="risk-item">` +
        `<div class="ri-label"><span>${it.label}</span>` +
        `<span class="dim">주의 이상 ${risky}건</span></div>` +
        `<div class="stack-bar">${segsHtml}</div></div>`
      );
    }).join("");

    const riskLegend =
      `<div class="risk-legend">` +
      `<span class="lg"><span class="sw seg-low"></span>리스크 낮음</span>` +
      `<span class="lg"><span class="sw seg-mid"></span>주의</span>` +
      `<span class="lg"><span class="sw seg-high"></span>리스크 있음</span>` +
      `<span class="lg"><span class="sw seg-unknown"></span>확인 불가</span>` +
      `</div>`;

    return (
      `<div class="dash-section"><h3>📈 시각화</h3><div class="dash-charts">` +
      `<div class="chart-box"><h4>내부 판단 분포</h4>` +
      `<div class="donut-wrap">${donutSvg(segs, total)}<div class="donut-legend">${legend}</div></div></div>` +
      `<div class="chart-box"><h4>검토 항목별 리스크</h4>${riskBars}${riskLegend}</div>` +
      `</div></div>`
    );
  }

  function donutSvg(segs, total) {
    const r = 48, cx = 60, cy = 60, C = 2 * Math.PI * r;
    let offset = 0, arcs = "";
    if (total > 0) {
      segs.forEach((s) => {
        if (!s.value) return;
        const len = (s.value / total) * C;
        arcs +=
          `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${s.color}" stroke-width="16" ` +
          `stroke-dasharray="${len.toFixed(2)} ${(C - len).toFixed(2)}" ` +
          `stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 ${cx} ${cy})"></circle>`;
        offset += len;
      });
    } else {
      arcs = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="var(--border)" stroke-width="16"></circle>`;
    }
    return (
      `<svg viewBox="0 0 120 120" width="128" height="128" role="img" aria-label="판정 분포">` +
      arcs +
      `<text x="60" y="58" text-anchor="middle" style="font-size:22px;font-weight:700;fill:var(--text)">${total}</text>` +
      `<text x="60" y="74" text-anchor="middle" style="font-size:9px;fill:var(--text-dim)">건 검토</text>` +
      `</svg>`
    );
  }

  // ── ④ 검토 추이 (요청일 기준, 일/월/연 단위 전환) ──────────────
  const TREND_UNITS = [
    { key: "day", label: "일별", max: 14, note: "일" },
    { key: "month", label: "월별", max: 12, note: "개월" },
    { key: "year", label: "연도별", max: 20, note: "년" },
  ];
  function trendBucketKey(dateStr, unit) {
    if (unit === "year") return dateStr.slice(0, 4);   // YYYY
    if (unit === "month") return dateStr.slice(0, 7);  // YYYY-MM
    return dateStr.slice(0, 10);                        // YYYY-MM-DD
  }
  // 표의 요청일과 같은 날짜가 되도록, UTC 로 적힌 시각을 보는 사람의 날짜(YYYY-MM-DD)로 바꾼다.
  function localDay(iso) {
    const d = new Date(iso || "");
    if (isNaN(d)) return "";
    return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, "0"), String(d.getDate()).padStart(2, "0")].join("-");
  }
  function trendBucketLabel(key, unit) {
    if (unit === "year") return key;                   // 2026
    if (unit === "month") return key.slice(2);         // YY-MM
    return key.slice(5);                               // MM-DD
  }

  function trendSection(rows) {
    const has = rows.some((r) => (r.created_at || "").slice(0, 10));
    if (!has) return "";
    const toggle = TREND_UNITS.map((u) =>
      `<button class="trend-unit-btn${(dashState.trendUnit || "day") === u.key ? " active" : ""}" ` +
      `type="button" data-unit="${u.key}">${u.label}</button>`
    ).join("");
    return (
      `<div class="dash-section"><h3>🗓️ 검토 추이 ` +
      `<span class="dim" id="trend-range" style="font-size:0.8rem"></span></h3>` +
      `<div class="trend-toolbar" id="trend-unit" role="group" aria-label="검토 추이 단위">${toggle}</div>` +
      `<div class="chart-box"><div class="trend" id="trend-chart"></div></div>` +
      `<p class="trend-legend">${VERDICTS.map((v) => `<span><i class="st-seg ${v.cls}"></i><span>${v.key}</span></span>`).join("")}</p>` +
      `<p class="dim">막대를 누르면 그 기간에 요청된 검토 목록이 열립니다.</p></div>`
    );
  }

  function renderTrend() {
    const box = $("#trend-chart");
    if (!box) return;
    const unit = dashState.trendUnit || "day";
    const meta = TREND_UNITS.find((u) => u.key === unit) || TREND_UNITS[0];
    const map = new Map(), split = new Map(); // 기간별 건수, 기간별 판정 건수
    dashState.rows.forEach((r) => {
      const d = localDay(r.created_at);
      if (d) {
        const k = trendBucketKey(d, unit), v = verdictMeta(r.verdict).key;
        map.set(k, (map.get(k) || 0) + 1);
        if (!split.has(k)) split.set(k, {});
        split.get(k)[v] = (split.get(k)[v] || 0) + 1;
      }
    });
    const keys = Array.from(map.keys()).sort().slice(-meta.max);
    // 활성 토글 반영
    document.querySelectorAll("#trend-unit .trend-unit-btn").forEach((b) => {
      const on = b.getAttribute("data-unit") === unit;
      b.classList.toggle("active", on);
      b.setAttribute("aria-pressed", String(on));
    });
    const range = $("#trend-range");
    if (range) range.textContent = keys.length ? `(검토가 있던 최근 ${keys.length}${meta.note})` : "";
    if (!keys.length) { box.innerHTML = '<p class="dim">표시할 데이터가 없습니다.</p>'; return; }
    const max = Math.max(...keys.map((k) => map.get(k)));
    box.classList.toggle("many", keys.length > 8); // 좁은 화면에서 날짜가 겹치지 않게 하나 걸러 표시(CSS)
    box.innerHTML = keys.map((k) => {
      const cnt = map.get(k);
      const h = max ? Math.round((cnt / max) * 100) : 0;
      const parts = VERDICTS.map((v) => ({ v, n: split.get(k)[v.key] || 0 })).filter((x) => x.n);
      const label = `${k}: ${t("{n}건", { n: cnt })} (${parts.map(({ v, n }) => `${t(v.key)} ${n}`).join(", ")})`;
      return (
        `<a class="trend-col" href="#dashboard/table?when=${k}" title="${escapeHtml(label)}" aria-label="${escapeHtml(label)}">` +
        `<span class="trend-cnt">${cnt}</span>` +
        `<span class="trend-bar" style="height:${h}%">${parts.map(({ v, n }) => `<span class="st-seg ${v.cls}" style="flex-grow:${n}"></span>`).join("")}</span>` +
        `<span class="trend-date">${trendBucketLabel(k, unit)}</span></a>`
      );
    }).join("");
  }

  function bindTrend() {
    const nav = $("#trend-unit");
    if (!nav) return;
    nav.querySelectorAll(".trend-unit-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        dashState.trendUnit = btn.getAttribute("data-unit");
        renderTrend();
      });
    });
    renderTrend();
  }

  // ── ⑤ 데이터셋별 상세 (필터 + 드릴다운 테이블) ───────────────
  function tableSection() {
    const chips = [{ key: null, label: "전체" }]
      .concat(VERDICTS.map((v) => ({ key: v.key, label: `${v.icon} ${v.key}` })))
      .map((c) => {
        const active = dashState.filter === c.key ? " active" : "";
        const val = c.key === null ? "" : c.key;
        return `<button class="chip${active}" type="button" aria-pressed="${!!active}" data-verdict="${escapeHtml(val)}">${c.label}</button>`;
      }).join("") + (dashState.rows.some((r) => r.verdict_gap)
        ? `<button id="dash-gap" class="chip${dashState.gap ? " active" : ""}" type="button" aria-pressed="${!!dashState.gap}">🔎 항목 판단이 더 엄격</button>` : "") + (dashState.rows.some(verdictChanged)
        ? `<button id="dash-changed" class="chip${dashState.changed ? " active" : ""}" type="button" aria-pressed="${!!dashState.changed}" ` +
          `title="재검토했거나 같은 이름으로 다시 검토해 판정이 달라진 결과입니다.">🔁 판정이 바뀜</button>` : "") + (dashState.rows.some((r) => checkReasons(r).length)
        ? `<button id="dash-check" class="chip${dashState.check ? " active" : ""}" type="button" aria-pressed="${!!dashState.check}" ` +
          `title="근거·출처·라이선스·항목 판단 중 사람이 확인할 것이 있는 검토를 급한 순서로 보여줍니다.">🚩 사용 전 확인 필요</button>` : "");

    const sizeOpts = DASH_PAGE_SIZES.map((n) =>
      `<option value="${n}"${n === dashState.pageSize ? " selected" : ""}>${n}</option>`
    ).join("");
    const confidenceOpts = CONFIDENCE.map((m) =>
      `<option value="${m.key}">${m.icon} 만족도 ${m.label}</option>`
    ).join("");

    const evidenceOpts = `<option value="${SOURCE_ANY}">🔗 출처 링크 확인 필요</option>` + EVIDENCE.map((e) => `<option value="${e.key}">${e.icon} 근거 ${e.key}</option>`).join("");
    const licenseOpts = [`<option value="${LICENSE_ANY}">📜 라이선스 확인 필요</option>`]
      .concat(Object.keys(LICENSE_CHECKS).map((k) => `<option value="${k}">${LICENSE_CHECKS[k].icon} 라이선스 ${k}</option>`)).join("");
    const litigationOpts = LITIGATION_VALUES.map((v) => `<option value="${v}">소송 ${v}</option>`).join("");
    const th = (label, key) =>
      `<th aria-sort="none" data-sort-col="${key}"><button class="th-sort" type="button" data-sort="${key}">${label}</button></th>`;

    return (
      `<div class="dash-section"><h3>🗂️ 데이터셋별 검토 결과</h3>` +
      `<div class="dash-filter"><div class="chip-row" role="group" aria-label="판정으로 거르기">${chips}</div>` +
      `<button type="button" id="dash-when" class="btn ghost small" translate="no" hidden></button>` +
      `<input type="search" id="dash-search" class="results-search" placeholder="🔍 이름, @요청자, #번호" title="여러 건을 골라 보려면 번호를 쉼표로 이어 적으세요. 예) #246, #31" ` +
      `value="${escapeHtml(dashState.search)}" aria-label="데이터셋 검색" />` +
      `<select id="dash-confidence" class="dash-select" aria-label="AI 자동리뷰 만족도 필터">` +
      `<option value="">만족도 전체</option>${confidenceOpts}</select>` +
      `<select id="dash-litigation" class="dash-select" aria-label="소송 여부 필터">` +
      `<option value="">소송 전체</option>${litigationOpts}</select>` +
      `<select id="dash-privacy" class="dash-select" aria-label="개인정보 포함 여부 필터">` +
      `<option value="">개인정보 전체</option>${PRIVACY_VALUES.map((v) => `<option value="${v}">개인정보 ${v}</option>`).join("")}</select>` +
      `<select id="dash-evidence" class="dash-select" aria-label="근거 자료 필터">` +
      `<option value="">근거 전체</option>${evidenceOpts}</select>` +
      `<select id="dash-license" class="dash-select" aria-label="라이선스 대조 필터">` +
      `<option value="">라이선스 대조 전체</option>${licenseOpts}</select>` +
      `<label class="page-size">페이지당 <select id="dash-page-size">${sizeOpts}</select> 개</label>` +
      `</div>` +
      `<div class="dash-tools"><span id="dash-count" class="dim" aria-live="polite"></span>` +
      `<button id="dash-reset" class="btn ghost small" type="button" hidden>조건 초기화</button>` +
      `<button id="dash-link" class="btn ghost small" type="button">🔗 이 화면 링크 복사</button>` +
      `<button id="dash-csv" class="btn ghost small" type="button">⬇️ 이 목록 CSV</button>` +
      `<button id="dash-print" class="btn ghost small" type="button">🖨️ 보고서 인쇄·PDF</button></div>` +
      `<div class="dash-table-wrap"><table class="dash-table">` +
      `<thead><tr>${th("데이터셋", "dataset")}${th("판정", "verdict")}<th>라이선스</th><th>수집·생성</th>` +
      `<th>개인정보</th>${th("만족도", "confidence")}${th("소송", "litigation")}${th("모델", "model")}${th("요청일", "date")}</tr></thead>` +
      `<tbody id="dash-tbody"></tbody></table></div>` +
      `<div id="dash-pager" class="results-pager" hidden>` +
      `<button id="dash-prev" class="btn ghost small" type="button">← 이전</button>` +
      `<span id="dash-page-info" class="page-info"></span>` +
      `<button id="dash-next" class="btn ghost small" type="button">다음 →</button>` +
      `</div>` +
      `<p class="dim" style="font-size:0.82rem;margin-top:10px">행을 클릭하면 종합의견(확인 결과 · 내부 판단 · 판단 근거)이 펼쳐집니다.</p>` +
      `</div>`
    );
  }

  function filteredRows() {
    const rows = dashState.rows.filter((r) => {
      if (dashState.litigation && r.litigation !== dashState.litigation) return false;
      if (dashState.when && !localDay(r.created_at).startsWith(dashState.when)) return false;
      if (dashState.privacy && (!r.verdict || privacyOf(r) !== dashState.privacy)) return false;
      if (dashState.evidence === SOURCE_ANY ? !hasBadSource(r) : dashState.evidence && r.evidence !== dashState.evidence) return false;
      if (dashState.license === LICENSE_ANY ? !needsLicenseCheck(r) : dashState.license && r.license_match !== dashState.license) return false;
      if (dashState.gap && !r.verdict_gap) return false;
      if (dashState.changed && !verdictChanged(r)) return false;
      if (dashState.check === true ? !checkReasons(r).length : dashState.check && !checkReasons(r).includes(dashState.check)) return false;
      if (dashState.filter && verdictMeta(r.verdict).key !== dashState.filter) return false;
      if (dashState.confidence && confidenceMeta(r.review_confidence).key !== dashState.confidence) return false;
      return matchesSearch(dashState.search, { name: r.dataset, author: r.author, number: r.issue, repo: r.hf_repo });
    });
    return dashState.check && !dashState.sort ? byUrgency(rows) : sortRows(rows, dashState.sort);
  }

  // 검색창·선택 상자·정렬 표시를 현재 조건에 맞춘다(공유 링크로 들어왔을 때와 초기화할 때).
  function syncTableControls() {
    const set = (id, value) => { const el = $(id); if (el) el.value = value; };
    set("#dash-search", dashState.search);
    set("#dash-confidence", dashState.confidence || "");
    set("#dash-litigation", dashState.litigation || "");
    set("#dash-evidence", dashState.evidence || "");
    set("#dash-privacy", dashState.privacy || "");
    set("#dash-page-size", dashState.pageSize);
    set("#dash-license", dashState.license || "");
    document.querySelectorAll("#dash-body .chip").forEach((c) => {
      const on = c.id === "dash-gap" ? !!dashState.gap : c.id === "dash-changed" ? dashState.changed : c.id === "dash-check" ? !!dashState.check : (c.getAttribute("data-verdict") || "") === (dashState.filter || "");
      c.classList.toggle("active", on);
      c.setAttribute("aria-pressed", String(on));
    });
  }

  // 조건이 바뀔 때마다 건수·정렬 표시·주소창을 갱신한다. 주소는 replaceState 로 바꿔 뒤로가기 기록을 늘리지 않는다.
  function updateTableTools(total) {
    const query = tableQuery(dashState);
    const count = $("#dash-count");
    if (count) count.textContent = query
      ? t("{total}건 검색됨 / 전체 {all}건", { total, all: dashState.rows.length })
      : t("총 {all}건", { all: total });
    const reset = $("#dash-reset");
    if (reset) reset.hidden = !query;
    const when = $("#dash-when");
    if (when) {
      when.hidden = !dashState.when;
      when.textContent = `📅 ${dashState.when || ""} ✕`;
      when.setAttribute("aria-label", t("요청 기간 {when} 조건 빼기", { when: dashState.when || "" }));
    }
    const csv = $("#dash-csv");
    if (csv) csv.disabled = !total;
    const print = $("#dash-print");
    if (print) print.disabled = !total;
    document.querySelectorAll("#dash-body [data-sort-col]").forEach((th) => {
      const on = dashState.sort && dashState.sort.key === th.getAttribute("data-sort-col");
      th.setAttribute("aria-sort", !on ? "none" : dashState.sort.dir > 0 ? "ascending" : "descending");
    });
    const { tab, sub } = parseHash();
    if (tab === "dashboard" && sub === "table") {
      const view = viewQuery(dashState);
      const hash = "#dashboard/table" + (view ? "?" + view : "");
      if (location.hash !== hash) history.replaceState(null, "", hash);
    }
  }

  // 좁은 칸·툴팁·카드 제목에서는 링크 주소를 빼고 라벨만 보여준다(링크는 펼친 상세에서 연다).
  function plainLinks(v) {
    return String(v || "").replace(/\[([^\]]+)\]\(https?:[^)]*\)/g, "[$1]");
  }

  // 좁은 표 칸에는 출처 표시를 빼고 내용만 보인다(출처는 말풍선과 펼친 행에 있다).
  // 이어진 출처는 사이의 쉼표까지 한 덩어리로 뺀다.
  const CITE = String.raw`(?:\[[^\]]*\]\(https?:[^)]*\)|\[(?:출처\s*)?\d+\])`;
  const CITE_RUN = `${CITE}(?:[\\s,;·]*${CITE})*`;
  const CITES_RE = new RegExp(`\\s*\\(${CITE_RUN}\\)|\\s*${CITE_RUN}`, "g");
  function withoutCites(v) {
    return String(v || "").replace(CITES_RE, "").trim();
  }

  function riskCell(row, key) {
    const lv = itemRisk(row, key);
    const raw = row[key + "_check"] || row[key + "_judgment"];
    const txt = (withoutCites(raw) || plainLinks(raw)).replace(/`/g, "");
    const full = [row[key + "_check"], row[key + "_judgment"]].filter(Boolean).map(plainLinks).join(" · ");
    const inner = escapeHtml(txt) || "<span class='dim'>-</span>";
    const dataFull = full ? ` data-full="${escapeHtml(full)}"` : "";
    return (
      `<div class="cell-risk"><span class="risk-dot ${lv}" title="${RISK_META[lv].label}"></span>${lv === "none" ? "" : `<span class="sr-only">${RISK_META[lv].label}</span> `}` +
      `<span class="cell-text"${dataFull}>${inner}</span></div>`
    );
  }

  function updateDashPager(total, pages) {
    const pager = $("#dash-pager");
    if (!pager) return;
    if (total <= 0) { pager.hidden = true; return; }
    pager.hidden = false;
    const info = $("#dash-page-info");
    const prev = $("#dash-prev");
    const next = $("#dash-next");
    if (info) info.textContent = t("{p} / {n} 페이지 · 총 {total}건", { p: dashState.page, n: pages, total });
    if (prev) prev.disabled = dashState.page <= 1;
    if (next) next.disabled = dashState.page >= pages;
  }

  function renderDashTbody() {
    const tbody = $("#dash-tbody");
    if (!tbody) return;
    const all = filteredRows();
    const total = all.length;
    const pages = Math.max(1, Math.ceil(total / dashState.pageSize));
    if (dashState.page > pages) dashState.page = pages;
    if (dashState.page < 1) dashState.page = 1;

    updateTableTools(total);

    if (!total) {
      tbody.innerHTML = `<tr><td colspan="9" class="dim">조건에 맞는 데이터셋이 없습니다.</td></tr>`;
      dashState.jump = false; // 남겨 두면 검색어를 고쳐 쓰는 중에 화면이 움직인다
      updateDashPager(0, pages);
      return;
    }

    const start = (dashState.page - 1) * dashState.pageSize;
    const rows = all.slice(start, start + dashState.pageSize);
    updateDashPager(total, pages);
    const single = total === 1 && /^\s*#\d+\s*$/.test(dashState.search); // 검토 하나의 주소(reviewLink)로 열었으면 바로 펼친다
    const isOpen = (r) => single || (keptView && keptView.open === String(r.issue));

    tbody.innerHTML = rows.map((r, idx) => {
      const vm = verdictMeta(r.verdict);
      const date = r.created_at ? new Date(r.created_at).toLocaleDateString(LOCALE) : "-";
      const litig = r.litigation === "있음"
        ? (litKindOf(r) === "소송" ? `<span class="vbadge fail">있음</span>` : `<span class="lit-kind ${LIT_KINDS[litKindOf(r)].cls}" title="${LIT_KINDS[litKindOf(r)].hint}">${litKindOf(r)}</span>`)
        : r.litigation === "확인 불가"
          ? `<span class="dim" title="웹검색 없이 검토되어 소송 여부를 조사하지 못했습니다">확인 불가</span>`
          : r.litigation === "미발견"
            ? `<span class="dim" title="미국 소송 기록(CourtListener)에서 찾지 못했습니다. 그 외 소송은 별도 확인이 필요합니다">미발견</span>`
            : `<span class="dim">-</span>`;
      const cm = confidenceMeta(r.review_confidence);
      const change = dashState.changes.get(r.issue);
      const main =
        `<tr class="ds-row${isOpen(r) ? " open" : ""}" data-idx="${idx}" data-issue="${Number(r.issue)}">` +
        `<td><button type="button" class="ds-link" aria-expanded="${!!isOpen(r)}">${escapeHtml(r.dataset || ("#" + r.issue))}</button></td>` +
        `<td><span class="vbadge ${vm.cls}">${vm.icon} ${escapeHtml(r.verdict || "미판정")}</span>` +
        `${r.previous_verdict ? `<div class="verdict-change dim">🔁 <span>${escapeHtml(reReviewText(r))}</span></div>` : ""}` +
        `${change ? `<div class="verdict-change dim">🔁 <span>${escapeHtml(verdictChangeText(change))}</span></div>` : ""}` +
        `${r.evidence === "없음" ? `<div class="lit-caution" title="${EVIDENCE[2].note}">⚠️ 근거 조회 없음</div>` : ""}` +
        `${r.verdict_gap ? '<div class="lit-caution" title="종합 판정보다 엄격하게 판단된 항목이 있습니다. 행을 펼쳐 확인하세요.">🔎 항목 판단이 더 엄격</div>' : ""}` +
        `${r.concerns ? '<div class="lit-caution" title="검토 내용에 서로 맞지 않거나 빠진 곳이 있습니다. 행을 펼쳐 확인하세요.">🔎 내용 점검 필요</div>' : ""}` +
        `${hasBadSource(r) ? '<div class="lit-caution" title="열리지 않거나 다른 논문일 수 있는 출처가 있습니다. 행을 펼쳐 확인하세요.">⚠️ 출처 확인 필요</div>' : ""}` +
        `${litigationCaution(r) ? `<div class="lit-caution" title="${LIT_CAUTION}">⚖️ 소송 미확인</div>` : ""}</td>` +
        `<td>${riskCell(r, "license")}${licenseBadge(r)}</td>` +
        `<td>${riskCell(r, "collection")}</td>` +
        `<td>${riskCell(r, "privacy")}</td>` +
        `<td><span class="cbadge ${cm.cls}">${cm.icon} ${cm.label}</span></td>` +
        `<td>${litig}</td>` +
        `<td class="dim" style="white-space:nowrap">${escapeHtml(r.model || "-")}</td>` +
        `<td class="dim" style="white-space:nowrap">${date}</td></tr>`;
      const detail =
        `<tr class="detail-row" data-detail="${idx}"${isOpen(r) ? "" : " hidden"}><td colspan="9">${detailHtml(r)}</td></tr>`;
      return main + detail;
    }).join("");
    labelCells(tbody);
    // 검토 하나의 주소로 열었을 때는 검색 조건을 지나 그 검토가 바로 보이게 한다.
    // 위에 붙어 있는 세부 메뉴(좁은 화면에서는 여러 줄)에 이름과 판정이 가려지지 않도록 그만큼 덜 내린다.
    if (single && dashState.jump) requestAnimationFrame(() => {
      const row = tbody.firstElementChild, nav = $(".dash-subnav");
      if (!row) return;
      window.scrollBy(0, row.getBoundingClientRect().top - (nav ? nav.offsetHeight : 0) - 8);
      const name = row.querySelector(".ds-link");
      if (name) name.focus({ preventScroll: true }); // 키보드로 이어서 상세를 읽을 수 있게 한다
    });
    dashState.jump = false;
    if (keptView) keptView.open = null;
  }

  // 판단 근거의 `[출처 N](url)` 마크다운 링크를 짧은 클릭형 링크로 변환한다.
  // 원문의 초장문 Vertex AI 리다이렉트 URL이 그대로 노출돼 표가 우측으로 잘리던 문제를 해결.
  function basisCell(v, updatedAt, bad) {
    if (!v || !String(v).trim()) return '<span class="dim">-</span>';
    const s = String(v);
    const re = /\[([^\]]+)\]\(([^)]+)\)/g;
    let out = "", last = 0, m;
    while ((m = re.exec(s)) !== null) {
      out += escapeHtml(s.slice(last, m.index));
      const label = escapeHtml(m[1].trim());
      const href = m[2].trim();
      if (isExpiredLink(href, updatedAt, Date.now())) {
        out += `<span class="src-link expired" title="검색 도구의 임시 링크라 더 이상 열리지 않습니다. 재검토하면 새 출처로 갱신됩니다">` +
          `${label} · <span>출처 링크 만료</span></span>`;
      } else if (/^https?:\/\//i.test(href)) {
        out += `<a class="src-link" href="${escapeHtml(href)}" target="_blank" rel="noopener">🔗 ${label}</a>`;
        const p = (bad || []).find((b) => b.url === href.replace(/[.,;:!?]+$/, ""));
        if (p) out += ` <span class="src-bad" title="${SOURCE_PROBLEMS[p.kind]}">⚠️ ${p.kind}</span>`;
      } else {
        out += escapeHtml(m[0]);
      }
      last = re.lastIndex;
    }
    out += escapeHtml(s.slice(last));
    return out;
  }

  const LIT_CAUTION = "이 판정에는 소송 조사가 포함되지 않았습니다. 사용 전에 관련 소송을 따로 확인하세요.";

  function evidenceNote(r) {
    const e = EVIDENCE.find((x) => x.key === r.evidence);
    if (!e) return "";
    return `<p class="${e.key === "없음" ? "read-warn" : "di-change dim"}">${e.icon} <span>${e.note}</span>` +
      (e.key === "없음" ? ` <span>이슈에 <code>/재검토</code> 댓글을 달면 공개 자료를 조회해 다시 작성합니다.</span>` : "") + `</p>`;
  }

  // 검토 하나만 펼쳐서 여는 주소
  const reviewLink = (issue) => tabUrl("dashboard", "table") + "?" + new URLSearchParams({ q: "#" + issue });

  // 인쇄·PDF 보고서: 요약 표와 검토별 상세를 별도 영역에 그린 뒤 인쇄 창을 연다(화면에는 보이지 않는다).
  const PRINT_MAX = 100;
  function printReport(rows, missing) {
    const list = rows.slice(0, PRINT_MAX);
    let sheet = $("#print-sheet");
    if (!sheet) {
      sheet = document.createElement("div");
      sheet.id = "print-sheet";
      document.body.appendChild(sheet);
    }
    const day = (value) => new Date(value).toLocaleDateString(LOCALE);
    const summary = list.length > 1
      ? `<table class="detail-table print-summary"><thead><tr><th>데이터셋</th><th>판정</th><th>사용 전 확인할 점</th><th>이슈</th></tr></thead><tbody>` +
        list.map((r) => `<tr><td translate="no">${escapeHtml(r.dataset)}</td><td>${verdictBadge(r.verdict)}</td><td>${cautionBadges(r) || "-"}</td><td>#${r.issue}</td></tr>`).join("") +
        `</tbody></table>`
      : "";
    sheet.innerHTML =
      `<h1>데이터셋 법적 리스크 검토 보고서</h1>` +
      `<p>${escapeHtml(t("출력일: {date}", { date: day(Date.now()) }))}` +
      (dashState.exportedAt ? ` · ${escapeHtml(t("집계 기준일: {date}", { date: day(dashState.exportedAt) }))}` : "") +
      ` · ${escapeHtml(t("검토 {n}건", { n: list.length }))}</p>` +
      (rows.length > PRINT_MAX ? `<p>${escapeHtml(t("전체 {n}건 중 앞의 {max}건만 실었습니다.", { n: rows.length, max: PRINT_MAX }))}</p>` : "") +
      `<p>회사 내부 사전 리스크 검토용 참고 자료이며, 법률 자문이나 법적 판단을 대체하지 않습니다.</p>` +
      summary +
      (missing && missing.length ? `<p><strong>검토한 적이 없는 데이터셋</strong></p><ul translate="no">${missing.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ul>` : "") +
      list.map((r) => `<section><h2 translate="no">${escapeHtml(r.dataset)} (#${r.issue})</h2>${detailHtml(r)}<p class="print-url" translate="no">${escapeHtml(r.url || "")}</p></section>`).join("");
    document.body.classList.add("print-report");
    setTimeout(() => window.print(), 100); // 영어 화면이면 그사이 번역된다
  }
  // 인쇄할 때는 화면 테마와 관계없이 밝은 색으로 바꾸고, 끝나면 되돌린다.
  let themeBeforePrint = null;
  window.addEventListener("beforeprint", () => {
    if (themeBeforePrint === null) themeBeforePrint = root.getAttribute("data-theme") || "";
    root.setAttribute("data-theme", "light");
  });
  window.addEventListener("afterprint", () => {
    if (themeBeforePrint !== null) root.setAttribute("data-theme", themeBeforePrint);
    themeBeforePrint = null;
    document.body.classList.remove("print-report");
  });

  function detailHtml(r) {
    const vm = verdictMeta(r.verdict);
    const cm = confidenceMeta(r.review_confidence);
    const cell = (v) => basisCell(v, r.reviewed_at || r.updated_at, r.badSources);
    const change = dashState.changes.get(r.issue);
    const changeHtml = change
      ? `<p class="di-change">🔁 <a href="${escapeHtml(change.other.url || "#")}" target="_blank" rel="noopener">` +
        `${escapeHtml(verdictChangeText(change))}</a> ` +
        `<span class="dim">같은 이름의 다른 검토와 판정이 다릅니다. 두 검토의 근거를 비교하세요.</span></p>`
      : "";
    const reReview = r.previous_verdict
      ? `<p class="di-change">🔁 <span>${escapeHtml(reReviewText(r))}</span> ` +
        `<span class="dim">같은 이슈를 재검토해 판정이 바뀌었습니다. 이전 검토는 이슈의 댓글에 남아 있습니다.</span></p>`
      : "";
    const rowsHtml = ITEMS.map((it) =>
      `<tr><td>${it.label}</td>` +
      `<td>${cell(r[it.key + "_check"])}</td>` +
      `<td>${cell(r[it.key + "_judgment"])}</td>` +
      `<td class="basis-cell">${cell(r[it.key + "_basis"])}</td></tr>`
    ).join("");
    return (
      `<div class="detail-inner">` +
      `<p class="di-verdict">종합 판정: <span class="vbadge ${vm.cls}">${vm.icon} ${escapeHtml(r.verdict || "미판정")}</span></p>` +
      reReview +
      changeHtml +
      gapNote(r) +
      concernNote(r) +
      evidenceNote(r) +
      sourceNote(r) +
      licenseNote(r) +
      litigationNote(r) +
      (litigationCaution(r) ? `<p class="di-change">⚖️ <span>${LIT_CAUTION}</span></p>` : "") +
      `<p class="di-confidence">AI 자동리뷰 결과 만족도: <span class="cbadge ${cm.cls}">${cm.icon} ${cm.label}</span></p>` +
      (IS_EN ? `<p class="dim">The findings below are kept in Korean, the language the review was written in. Your browser's translate feature can show them in English.</p>` : "") +
      `<table class="detail-table"><thead><tr><th>검토 항목</th><th>확인 결과</th>` +
      `<th>내부 판단</th><th>판단 근거</th></tr></thead><tbody>${rowsHtml}</tbody></table>` +
      `<p class="di-foot"><a class="btn ghost small" href="${escapeHtml(r.url || "#")}" target="_blank" rel="noopener">GitHub 이슈 #${r.issue} 상세 보기 →</a> ` +
      `<button class="btn ghost small" type="button" data-review-link="${r.issue}">🔗 이 검토 링크 복사</button> ` +
      `<button class="btn ghost small" type="button" data-review-print="${r.issue}">🖨️ 인쇄·PDF</button>` +
      (r.reviewed_at ? ` <span class="dim">${escapeHtml(t("검토 작성일: {date}", { date: new Date(r.reviewed_at).toLocaleDateString(LOCALE) }))}</span>` : "") + `</p>` +
      `</div>`
    );
  }

  function bindDashTable() {
    renderDashTbody();
    document.querySelectorAll("#dash-body .chip").forEach((chip) => {
      chip.addEventListener("click", () => {
        if (chip.id === "dash-gap") dashState.gap = !dashState.gap;
        else if (chip.id === "dash-changed") dashState.changed = !dashState.changed;
        else if (chip.id === "dash-check") dashState.check = !dashState.check;
        else dashState.filter = chip.getAttribute("data-verdict") || null;
        dashState.page = 1;
        syncTableControls();
        renderDashTbody();
      });
    });
    const search = $("#dash-search");
    if (search) {
      search.addEventListener("input", () => {
        dashState.search = search.value;
        dashState.page = 1;
        renderDashTbody();
      });
    }
    const sizeSel = $("#dash-page-size");
    if (sizeSel) {
      sizeSel.addEventListener("change", () => {
        dashState.pageSize = parseInt(sizeSel.value, 10) || 15;
        dashState.page = 1;
        renderDashTbody();
      });
    }
    const confidenceSel = $("#dash-confidence");
    if (confidenceSel) {
      confidenceSel.value = dashState.confidence || "";
      confidenceSel.addEventListener("change", () => {
        dashState.confidence = confidenceSel.value || null;
        dashState.page = 1;
        renderDashTbody();
      });
    }
    const prev = $("#dash-prev");
    const turn = (d) => { dashState.page += d; renderDashTbody(); backToListTop($("#dash-tbody")); };
    if (prev) prev.addEventListener("click", () => turn(-1));
    const next = $("#dash-next");
    if (next) next.addEventListener("click", () => turn(1));
    const tbody = $("#dash-tbody");
    if (tbody) bindRowToggle(tbody);
    const evidenceSel = $("#dash-evidence");
    if (evidenceSel) {
      evidenceSel.addEventListener("change", () => {
        dashState.evidence = evidenceSel.value || null;
        dashState.page = 1;
        renderDashTbody();
      });
    }
    const whenBtn = $("#dash-when");
    if (whenBtn) whenBtn.addEventListener("click", () => {
      Object.assign(dashState, { when: null, page: 1 });
      renderDashTbody();
      if (search) search.focus();
    });
    const privacySel = $("#dash-privacy");
    if (privacySel) privacySel.addEventListener("change", () => {
      dashState.privacy = privacySel.value || null;
      dashState.page = 1;
      renderDashTbody();
    });
    const licenseSel = $("#dash-license");
    if (licenseSel) {
      licenseSel.addEventListener("change", () => {
        dashState.license = licenseSel.value || null;
        dashState.page = 1;
        renderDashTbody();
      });
    }
    const litigationSel = $("#dash-litigation");
    if (litigationSel) {
      litigationSel.addEventListener("change", () => {
        dashState.litigation = litigationSel.value || null;
        dashState.page = 1;
        renderDashTbody();
      });
    }
    document.querySelectorAll("#dash-body .th-sort").forEach((btn) => {
      btn.addEventListener("click", () => {
        // 오름차순 → 내림차순 → 기본(최신 요청순)
        const key = btn.getAttribute("data-sort");
        const now = dashState.sort && dashState.sort.key === key ? dashState.sort.dir : 0;
        dashState.sort = now === 0 ? { key, dir: 1 } : now === 1 ? { key, dir: -1 } : null;
        dashState.page = 1;
        renderDashTbody();
      });
    });
    const reset = $("#dash-reset");
    if (reset) reset.addEventListener("click", () => {
      Object.assign(dashState, parseTableQuery(""), { page: 1 });
      syncTableControls();
      renderDashTbody();
      if (search) search.focus(); // 이 버튼은 숨으므로 초점을 넘긴다
    });
    const link = $("#dash-link");
    if (link) link.addEventListener("click", () => {
      const query = viewQuery(dashState);
      copyLink(link, tabUrl("dashboard", "table") + (query ? "?" + query : ""));
    });
    const csv = $("#dash-csv");
    if (csv) csv.addEventListener("click", () => downloadCsv("dataset-reviews", rowsToCsv(filteredRows())));
    const print = $("#dash-print");
    if (print) print.addEventListener("click", () => printReport(filteredRows()));
    if (tbody) tbody.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-review-link], [data-review-print]");
      if (!btn) return;
      const link = btn.getAttribute("data-review-link"), issue = link || btn.getAttribute("data-review-print");
      if (link) copyLink(btn, reviewLink(link));
      else printReport(dashState.rows.filter((r) => String(r.issue) === issue));
    });
    syncTableControls();
  }

  // ── ⑥ 여러 개 한번에 조회: 붙여 넣은 목록을 이미 있는 검토와 비교한다 ───────────
  // 집계 파일을 받아 브라우저 안에서만 비교한다. 목록은 주소의 # 뒤에만 적으므로 서버로 전송되지 않는다.
  const LOOKUP_MAX = 300;
  // 한 줄 → { input, name, repo }. 표에서 복사한 줄은 첫 칸만, 주소는 저장소 이름만 쓴다.
  function lookupEntries(text) {
    const seen = new Set();
    return String(text || "").split(/\r?\n/).map((line) => line.split("\t")[0].replace(/^\s*(?:[-*•]|\d+[.)])\s+/, "").trim()).filter((s) => {
      const key = s.toLowerCase();
      return s && !seen.has(key) && seen.add(key);
    }).map((input) => {
      const path = input.replace(/^https?:\/\/[^/]+\//i, "").replace(/[?#].*$/, "").replace(/^datasets\//i, "").replace(/\/+$/, "");
      const isUrl = /^https?:\/\//i.test(input);
      const pair = !isUrl && /^[\w.-]+\/[\w.-]+$/.test(path); // "소유자/이름"
      const [owner1, name1] = path.split("/");
      const name = isUrl || pair ? name1 || owner1 : input;
      return { input, name: /^[\d.]*$/.test(name) ? input : name, // zenodo·arXiv 처럼 번호뿐인 주소는 이름을 알 수 없다
               repo: hfRepos(input)[0] || (pair ? path.toLowerCase() : ""),
               url: isUrl ? input : pair ? `https://huggingface.co/datasets/${path}` : "" };
    });
  }
  // 저장소가 같거나 이름이 같으면 그 검토. 둘 다 저장소를 아는데 서로 다르면 이름만 같은 다른 데이터로 보고 후보로만 보여준다.
  function lookupOne(rows, e) {
    const repoOf = (r) => String(r.hf_repo || "").toLowerCase();
    const same = rows.filter((r) => (e.repo && repoOf(r) === e.repo) ||
      ((sameName(r.dataset, e.input) || sameName(r.dataset, e.name)) && !(e.repo && repoOf(r))));
    const done = same.filter((r) => r.verdict).sort(newerFirst);
    const hit = done[0] || null;
    return { ...e, hit, waiting: hit ? null : same[0] || null,
             others: done.slice(1).filter((r) => r.verdict !== hit.verdict),
             similar: hit ? [] : similarReviews(rows, e.name, 3) };
  }

  function lookupSection() {
    return (
      `<div class="dash-section" id="dash-lookup"><h3>📋 여러 개 한번에 조회</h3>` +
      `<p class="dim">데이터셋 이름이나 Hugging Face 주소를 한 줄에 하나씩 붙여 넣으면 이미 검토된 결과를 한 번에 보여줍니다. ` +
      `입력한 목록은 이 브라우저 안에서만 비교하며 다른 곳으로 전송하지 않습니다.</p>` +
      `<label class="field"><span class="field-label">데이터셋 목록</span>` +
      `<textarea id="lookup-input" rows="6" placeholder="GSM8K&#10;https://huggingface.co/datasets/openai/gsm8k&#10;Anthropic/hh-rlhf"></textarea></label>` +
      `<div class="actions"><button id="lookup-run" class="btn primary" type="button">조회</button></div>` +
      `<div id="lookup-result" aria-live="polite"></div></div>`
    );
  }

  let lookupResults = [];
  function lookupRowHtml(x) {
    const ask = requestLink(x.name === x.url ? "" : x.name, x.url);
    const issue = (r) => `<a href="${escapeHtml(r.url || `${repoUrl}/issues/${r.issue}`)}" target="_blank" rel="noopener">#${r.issue}</a>`;
    const body = x.hit
      ? suggestionHtml(x.hit) + (x.others.length
        ? `<p class="lookup-note"><span>⚠️ 같은 데이터셋의 다른 검토는 판정이 다릅니다:</span> ${x.others.map((r) => `${issue(r)} ${verdictBadge(r.verdict)}`).join(" ")}</p>` : "")
      : (x.waiting
        ? `<p class="lookup-note"><span>🕒 요청했지만 아직 결과가 없습니다.</span> ${issue(x.waiting)}</p>`
        : `<p class="lookup-note"><span>${x.similar.length ? "이름이 같은 검토는 없습니다." : "검토한 적이 없습니다."}</span> <a href="${escapeHtml(ask)}">검토 요청 →</a></p>`) +
        (x.similar.length ? `<p class="lookup-note dim">이름이 비슷한 검토입니다. 같은 데이터셋인지 확인하세요.</p>${x.similar.map(suggestionHtml).join("")}` : "");
    return `<li class="lookup-row"><strong translate="no">${escapeHtml(x.input)}</strong>${body}</li>`;
  }

  // 목록을 조회해 그린다. 주소가 너무 길어지지 않는 목록은 주소에도 적어 링크로 공유할 수 있게 한다.
  function runLookup(text) {
    const box = $("#lookup-result"), input = $("#lookup-input");
    if (!box || !input) return;
    dashState.lookup = text;
    if (input.value !== text) input.value = text;
    const all = lookupEntries(text);
    lookupResults = all.slice(0, LOOKUP_MAX).map((e) => lookupOne(dashState.rows, e));
    const query = text.trim() ? "?" + new URLSearchParams({ names: all.map((e) => e.input).join("\n") }) : "";
    const { tab, sub } = parseHash();
    if (tab === "dashboard" && sub === "lookup") history.replaceState(null, "", "#dashboard/lookup" + (query.length <= 4000 ? query : ""));
    if (!all.length) { box.innerHTML = ""; return; }
    const count = (test) => lookupResults.filter(test).length;
    const chips = VERDICTS.map((v) => [`${v.icon} ${t(v.key)}`, count((x) => x.hit && verdictMeta(x.hit.verdict).key === v.key)])
      .concat([[t("🚩 사용 전 확인 필요"), count((x) => x.hit && checkReasons(x.hit).length)], [t("검토 없음"), count((x) => !x.hit)]])
      .filter(([, n]) => n).map(([label, n]) => `<span class="lookup-chip">${escapeHtml(label)} <strong>${n}</strong></span>`).join("");
    box.innerHTML =
      `<p>${escapeHtml(t("{n}개 중 {found}개는 검토 결과가 있습니다.", { n: lookupResults.length, found: count((x) => x.hit) }))}` +
      (all.length > LOOKUP_MAX ? ` ${escapeHtml(t("한 번에 {max}개까지 조회합니다. 나머지는 나눠서 조회하세요.", { max: LOOKUP_MAX }))}` : "") + `</p>` +
      `<div class="lookup-chips">${chips}</div>` +
      `<div class="dash-tools">` +
      (query.length <= 4000 ? `<button id="lookup-link" class="btn ghost small" type="button">🔗 이 화면 링크 복사</button>` : "") +
      `<button id="lookup-csv" class="btn ghost small" type="button">⬇️ 이 목록 CSV</button>` +
      `<button id="lookup-print" class="btn ghost small" type="button">🖨️ 보고서 인쇄·PDF</button></div>` +
      `<ol class="lookup-list">${lookupResults.map(lookupRowHtml).join("")}</ol>`;
    const link = $("#lookup-link");
    if (link) link.addEventListener("click", () => copyLink(link, tabUrl("dashboard", "lookup") + query));
    $("#lookup-print").addEventListener("click", () => printReport(
      [...new Set(lookupResults.filter((x) => x.hit).map((x) => x.hit))], lookupResults.filter((x) => !x.hit).map((x) => x.input)));
    $("#lookup-csv").addEventListener("click", () => downloadCsv("dataset-lookup", lookupCsv(lookupResults)));
  }
  const LOOKUP_CSV_FIELDS = ["issue", "dataset", "verdict", "check_reasons", "litigation", "license_check", "collection_check", "privacy_check", "url"];
  function lookupCsv(results) {
    return csvText([["input", ...LOOKUP_CSV_FIELDS, "similar"]].concat(results.map((x) => [x.input,
      ...LOOKUP_CSV_FIELDS.map((f) => (x.hit ? csvField(x.hit, f) : "")), x.similar.map((r) => `#${r.issue} ${r.dataset}`).join(" | ")])));
  }
  function bindLookup() {
    const run = $("#lookup-run"), input = $("#lookup-input");
    if (!run || !input) return;
    run.addEventListener("click", () => runLookup(input.value));
    input.addEventListener("input", () => { dashState.lookup = input.value; }); // 새로고침 버튼을 눌러도 입력이 남게 한다
    runLookup(dashState.lookup);
  }

  const dashRefresh = $("#dash-refresh");
  if (dashRefresh) dashRefresh.addEventListener("click", () => loadDashboard(true));

  // ---- 표 셀 호버 툴팁 ----
  // 대시보드 표의 라이선스·수집/생성·개인정보 셀은 2줄로 줄여 표시하고(공간 절약),
  // 마우스를 올리면 전체 내용(data-full)을 떠 있는 툴팁으로 보여준다. 표 래퍼가
  // overflow-x:auto 라 CSS ::after 툴팁은 잘리므로, body 에 붙는 단일 요소로 띄운다.
  function initCellTooltip() {
    let tip = null;
    const ensure = () => {
      if (!tip) {
        tip = document.createElement("div");
        tip.className = "cell-tip";
        tip.setAttribute("role", "tooltip");
        document.body.appendChild(tip);
      }
      return tip;
    };
    const hide = () => { if (tip) tip.style.display = "none"; };
    const place = (el) => {
      const full = el.getAttribute("data-full");
      if (!full) return;
      const box = ensure();
      // 말풍선의 내용은 속성에서 오므로 자동 번역을 거치지 않는다. 정해진 표현(확인됨·확인 불가 등)만 조각별로 번역한다.
      box.textContent = full.split(" · ").map((s) => t(s)).join(" · ");
      box.style.display = "block";
      const r = el.getBoundingClientRect();
      const doc = document.documentElement;
      const tw = box.offsetWidth, th = box.offsetHeight;
      let left = window.scrollX + r.left;
      const maxLeft = window.scrollX + doc.clientWidth - tw - 8;
      if (left > maxLeft) left = Math.max(window.scrollX + 8, maxLeft);
      let top = window.scrollY + r.bottom + 6;
      if (r.bottom + 6 + th > doc.clientHeight) top = window.scrollY + r.top - th - 6;
      box.style.left = left + "px";
      box.style.top = top + "px";
    };
    document.addEventListener("mouseover", (e) => {
      const el = e.target.closest && e.target.closest(".cell-text[data-full]");
      if (el) place(el);
    });
    document.addEventListener("mouseout", (e) => {
      const el = e.target.closest && e.target.closest(".cell-text[data-full]");
      if (el) hide();
    });
    window.addEventListener("scroll", hide, true);
  }
  initCellTooltip();

  // 언어를 바꾸면 새로고침되므로 보던 쪽·펼친 검토·소송 검색어를 이어 간다(i18n.js 의 setLang 이 알려 준다).
  window.addEventListener("i18n:leave", () => {
    const open = document.querySelector("#dash-tbody .ds-row.open");
    const { page, pageSize: size, litSearch, litKind, litPage, litPageSize } = dashState;
    try {
      sessionStorage.setItem("i18n_view", JSON.stringify({
        dash: { page, pageSize: size, litSearch, litKind, litPage, litPageSize }, open: open && open.dataset.issue,
        results: { page: currentPage, size: pageSize },
      }));
    } catch (e) { /* 저장하지 못하면 첫 쪽부터 보여준다 */ }
  });
  try {
    keptView = JSON.parse(sessionStorage.getItem("i18n_view") || "null");
    sessionStorage.removeItem("i18n_view");
  } catch (e) { /* 무시 */ }

  // 최초 진입 시 해시가 가리키는 탭을 활성화(공유 링크로 바로 진입 지원).
  // 모든 상태 변수(dashState 등) 초기화 이후에 호출해야 TDZ 오류가 없다.
  applyTabFromHash();
  if (keptView) {
    Object.assign(dashState, keptView.dash);
    pageSize = keptView.results.size;
    if (pageSizeEl) pageSizeEl.value = String(pageSize);
  }
  // 새로고침·언어 전환으로 되살아난 입력에 맞춰 주소 확인·비슷한 검토 안내도 다시 보여준다.
  ["dataset-name", "dataset-repo-url", "paper-url", "quick-input"].forEach((id) => {
    const el = document.getElementById(id);
    if (el && el.value.trim()) el.dispatchEvent(new Event("input", { bubbles: true }));
  });

  // ---- 접근 암호 게이트 (약한 클라이언트 측 차단) ----
  async function sha256Hex(text) {
    const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
    return Array.from(new Uint8Array(buf))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  }

  function initAuthGate() {
    const overlay = $("#login-overlay");
    const form = $("#login-form");
    const pw = $("#login-pw");
    const msg = $("#login-msg");
    const hint = $("#login-hint");
    const expected = (cfg.authHash || "").toLowerCase();

    // 암호가 설정되지 않았으면 게이트를 열어 둔다
    if (!expected) {
      root.setAttribute("data-auth", "1");
      if (overlay) overlay.remove();
      return;
    }
    // 이미 인증됨(head 스크립트가 data-auth 설정)
    if (root.getAttribute("data-auth") === "1") {
      if (overlay) overlay.remove();
      return;
    }
    if (hint && cfg.authHint) hint.textContent = cfg.authHint;
    if (pw) pw.focus();
    if (form) {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const val = pw ? pw.value : "";
        if (!val) return;
        let ok = false;
        try {
          ok = (await sha256Hex(val)) === expected;
        } catch (err) {
          if (msg) msg.textContent = "이 브라우저에서 암호 확인을 지원하지 않습니다.";
          return;
        }
        if (ok) {
          try { localStorage.setItem("dr_auth", "1"); } catch (e2) {}
          root.setAttribute("data-auth", "1");
          if (overlay) overlay.remove();
        } else {
          if (msg) msg.textContent = "암호가 올바르지 않습니다.";
          if (pw) { pw.value = ""; pw.focus(); }
        }
      });
    }
  }
  initAuthGate();
})();
