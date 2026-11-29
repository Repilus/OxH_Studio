/* ================= [STEP 2] 우측 전용 도킹 스마트 가이드 & 규격 치트시트 엔진 (텍스트 외부 분리 v0.2) ================= */
let LH_CTX_MAP = {
  main: {
    name: '0. 제안 스튜디오 홈',
    tip: '전체 표준 코드 명명 규칙과 PPT 템플릿 개체 이름 유지 원칙을 아래 고정 카드에서 바로 확인하세요.',
    chips: ['코드 명명 규칙표', '개체 이름 유지 원칙', '엑셀 잠금 오류']
  }
};
let LH_QA_LIST = [];

/* 외부 분리된 가이드 JSON 및 프롬프트(.md/.tsv) 비동기 로더 */
let EXTERNAL_TEXT_CACHE = {
  rfiTemplate: '[역할 및 목적]\n고객사 RFI/RFP 문서와 당사 마스터DB(기능_DB)를 대조해 {{PROD_LINE}} 기준 기능 수용 여부 및 독소조항을 분석해 줘.\n{{RISK_LINES}}\n{{EXTRA_BLOCK}}\n첫 줄 헤더(10열): Req_No\tCategory\tReq_Title\tReq_Summary\tRisk_Level\tRisk_Reason\tAI_Decision\tCand_1\tCand_2\tCand_3',
  rfiSampleTsv: ''
};

async function fetchTextSafe(url, fallback = '') {
  try {
    const res = await fetch(`${url}?v=0.2`);
    if (res.ok) return await res.text();
  } catch (e) {
    console.warn(`[TextLoader] ${url} 로드 실패:`, e);
  }
  return fallback;
}

async function initExternalWebTexts() {
  try {
    const qaRes = await fetch('/static/texts/smart_guide_qa.json?v=0.2');
    if (qaRes.ok) {
      const qaData = await qaRes.json();
      if (qaData.ctx_map) LH_CTX_MAP = qaData.ctx_map;
      if (Array.isArray(qaData.qa_list)) LH_QA_LIST = qaData.qa_list;
      syncHelperContext();
    }
  } catch (e) {
    console.warn('[TextLoader] smart_guide_qa.json 로드 실패:', e);
  }

  try {
    const mfRes = await fetch('/static/texts/prompt_manifest.json?v=0.2');
    if (mfRes.ok) {
      const mf = await mfRes.json();
      const [s1, s2, s3, s1x, rfiTpl, rfiDemo] = await Promise.all([
        fetchTextSafe(mf['1']?.file || '/static/texts/prompts/rfp_step1_mapping.md'),
        fetchTextSafe(mf['2']?.file || '/static/texts/prompts/rfp_step2_requirements_tsv.md'),
        fetchTextSafe(mf['3']?.file || '/static/texts/prompts/rfp_step3_storyboard_tsv.md'),
        fetchTextSafe(mf.step1_excel_followup_file || '/static/texts/prompts/rfp_step1_excel_followup.md'),
        fetchTextSafe(mf.rfi_step1_template_file || '/static/texts/prompts/rfi_step1_risk_review.md'),
        fetchTextSafe(mf.rfi_sample_tsv_file || '/static/texts/rfi_sample_demo.tsv')
      ]);

      [1, 2, 3].forEach((n, idx) => {
        const meta = mf[String(n)];
        const loadedPrompt = [s1, s2, s3][idx];
        if (meta) {
          RFP_STEP_PROMPTS[n] = {
            badge: meta.badge || RFP_STEP_PROMPTS[n]?.badge || `STEP ${n}`,
            title: meta.title || RFP_STEP_PROMPTS[n]?.title || '',
            guide: meta.guide || RFP_STEP_PROMPTS[n]?.guide || '',
            prompt: loadedPrompt || RFP_STEP_PROMPTS[n]?.prompt || ''
          };
        } else if (loadedPrompt && RFP_STEP_PROMPTS[n]) {
          RFP_STEP_PROMPTS[n].prompt = loadedPrompt;
        }
      });

      if (s1x) STEP1_EXCEL_FOLLOWUP_PROMPT = s1x;
      if (rfiTpl) EXTERNAL_TEXT_CACHE.rfiTemplate = rfiTpl;
      if (rfiDemo) EXTERNAL_TEXT_CACHE.rfiSampleTsv = rfiDemo;

      selectRfpPromptStep(currentRfpStep || 1);
      buildRfiPromptText();
    }
  } catch (e) {
    console.warn('[TextLoader] prompt_manifest.json 로드 실패:', e);
  }
}

    function getActiveTabKey() {
      const activeNav = document.querySelector('#menuList .nav-item.active');
      return activeNav ? activeNav.dataset.tab : 'main';
    }

    function toggleLocalHelper(forceState) {
      const dock = document.getElementById('lhPanel');
      const btn = document.getElementById('lhToggleBtn');
      if (!dock) return;

      const isCurrentlyOpen = !dock.classList.contains('collapsed');
      const nextOpen = typeof forceState === 'boolean' ? forceState : !isCurrentlyOpen;

      if (nextOpen) {
        const outDock = document.getElementById('outDockPanel');
        const outBtn = document.getElementById('outDockToggleBtn');
        if (outDock && !outDock.classList.contains('collapsed')) {
          outDock.classList.add('collapsed');
          if (outBtn) outBtn.classList.remove('active');
        }
      }
      dock.classList.toggle('collapsed', !nextOpen);
      if (btn) btn.classList.toggle('active', nextOpen);
      localStorage.setItem('odt_lh_dock_open', nextOpen ? '1' : '0');

      if (nextOpen) {
        syncHelperContext();
        setTimeout(() => document.getElementById('lhSearchInput')?.focus(), 50);
      }
    }

    function syncHelperContext() {
      const tabKey = getActiveTabKey();
      const ctx = LH_CTX_MAP[tabKey] || LH_CTX_MAP.main;

      document.getElementById('lhCtxName').textContent = `현재 화면: ${ctx.name}`;
      document.getElementById('lhCtxTip').textContent = ctx.tip;

      const chipsBox = document.getElementById('lhChipsBox');
      chipsBox.innerHTML = (ctx.chips || [])
        .map(chip => `<button type="button" class="lh-chip" onclick="applyLhChip('${chip.replace(/'/g, "\\'")}')"># ${chip}</button>`)
        .join('');

      handleLhSearch();
    }

    function applyLhChip(keyword) {
      const input = document.getElementById('lhSearchInput');
      input.value = keyword;
      handleLhSearch();
    }

    function clearLhSearch() {
      const input = document.getElementById('lhSearchInput');
      input.value = '';
      handleLhSearch();
      input.focus();
    }

    function scoreQaItem(item, tokens, currentTab) {
      let score = 0;
      const qLower = item.q.toLowerCase();
      const aLower = ((item.a || '') + ' ' + (item.html || '')).toLowerCase();
      const kwJoined = (item.keywords || []).join(' ').toLowerCase();

      tokens.forEach(tk => {
        if (qLower.includes(tk)) score += 6;
        if (kwJoined.includes(tk)) score += 5;
        if ((item.tag || '').toLowerCase().includes(tk)) score += 3;
        if (aLower.includes(tk)) score += 2;
      });

      if (score > 0 && item.tab === currentTab) score += 2;
      return score;
    }

    function handleLhSearch() {
      const input = document.getElementById('lhSearchInput');
      const clearBtn = document.getElementById('lhClearBtn');
      const body = document.getElementById('lhResultBody');
      const rawQuery = (input?.value || '').trim().toLowerCase();
      const currentTab = getActiveTabKey();

      clearBtn.style.display = rawQuery ? 'block' : 'none';

      let results = [];
      let headerLabel = '';

      if (!rawQuery) {
        // 현재 탭 전용 항목 + 필수 규격 고정 카드(명명 규칙표·개체 이름 원칙) 항상 노출
        const tabItems = LH_QA_LIST.filter(item => item.tab === currentTab);
        const pinnedSpecs = LH_QA_LIST.filter(item => item.pinned && item.tab !== currentTab);
        const extraCommon = LH_QA_LIST.filter(item => !item.pinned && item.tab !== currentTab).slice(0, 1);
        results = [...tabItems, ...pinnedSpecs, ...extraCommon];
        headerLabel = `📌 현재 탭 가이드 & 필수 규격 치트시트`;
      } else {
        const tokens = rawQuery.split(/\s+/).filter(Boolean);
        results = LH_QA_LIST
          .map(item => ({ item, score: scoreQaItem(item, tokens, currentTab) }))
          .filter(entry => entry.score > 0)
          .sort((a, b) => b.score - a.score)
          .map(entry => entry.item);
        headerLabel = `🔍 '${input.value.trim()}' 검색 결과 (${results.length}건)`;
      }

      if (!results.length) {
        body.innerHTML = `<div class="lh-empty">일치하는 가이드가 없습니다.<br/><strong>'명명 규칙'</strong>, <strong>'개체 이름'</strong>, <strong>'6분할'</strong>, <strong>'정합성'</strong> 같은 단어로 검색해 보세요.</div>`;
        return;
      }

      const formatAnswer = text =>
        (text || '')
          .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
          .replace(/`([^`]+)`/g, '<code>$1</code>');

      body.innerHTML = `<div class="lh-section-label">${headerLabel}</div>` + results.map(item => {
        const showJump = item.jumpTab && item.jumpTab !== currentTab;
        const contentHtml = item.html ? item.html : formatAnswer(item.a);
        return `
          <div class="lh-card ${item.pinned ? 'spec-pin' : ''}">
            <div class="lh-card-q">
              <span>${item.pinned ? '📌' : 'Q.'} ${item.q}</span>
              <span class="lh-card-tag">${item.tag || 'GUIDE'}</span>
            </div>
            <div class="lh-card-a">${contentHtml}</div>
            ${showJump ? `<button type="button" class="lh-jump" onclick="jumpFromHelper('${item.jumpTab}')">해당 작업 화면으로 이동 ▶</button>` : ''}
          </div>
        `;
      }).join('');
    }

    function jumpFromHelper(tabName) {
      if (typeof switchTab === 'function') {
        switchTab(tabName);
        setTimeout(syncHelperContext, 50);
      }
    }

    document.addEventListener('keydown', e => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        toggleLocalHelper();
      }
    });

    document.addEventListener('DOMContentLoaded', () => {
      const saved = localStorage.getItem('odt_lh_dock_open');
      const startOpen = saved === null ? true : saved === '1';
      toggleLocalHelper(startOpen);
      syncHelperContext();

      const menuEl = document.getElementById('menuList');
      if (menuEl) {
        const observer = new MutationObserver(() => {
          syncHelperContext();
        });
        observer.observe(menuEl, { subtree: true, attributes: true, attributeFilter: ['class'] });
      }
    });


/* ================= [STEP 3] Toss Micro-Interaction & Smart Toast Engine ================= */
(function initTossExperience() {
  const toastStack = document.createElement('div');
  toastStack.className = 'toss-toast-stack';
  document.body.appendChild(toastStack);

  window.showTossToast = function (msg, type = 'info') {
    if (!msg) return;
    const item = document.createElement('div');
    item.className = `toss-toast ${type}`;
    item.innerHTML = `<span class="t-dot"></span><span>${msg}</span>`;
    toastStack.appendChild(item);
    setTimeout(() => {
      item.style.opacity = '0';
      item.style.transform = 'translateY(-10px) scale(0.96)';
      item.style.transition = '0.22s ease';
      setTimeout(() => item.remove(), 230);
    }, 2600);
  };

  document.addEventListener('DOMContentLoaded', () => {
    const consoleHeader = document.querySelector('.console-header');
    const consoleDock = document.querySelector('.console-dock');
    if (consoleHeader && consoleDock) {
      const btnWrap = document.createElement('div');
      btnWrap.style.cssText = 'display:flex; gap:6px; align-items:center;';
      const clearBtn = consoleHeader.querySelector('.console-clear');

      const minBtn = document.createElement('button');
      minBtn.className = 'console-clear';
      minBtn.textContent = '접기 ▾';
      minBtn.onclick = () => {
        const isMin = consoleDock.classList.toggle('minimized');
        minBtn.textContent = isMin ? '로그 펼치기 ▴' : '접기 ▾';
      };

      if (clearBtn) {
        clearBtn.parentNode.insertBefore(btnWrap, clearBtn);
        btnWrap.appendChild(minBtn);
        btnWrap.appendChild(clearBtn);
      }
    }

    const consoleOut = document.getElementById('consoleOutput');
    if (consoleOut) {
      let lastLine = consoleOut.textContent.trim();
      const logObserver = new MutationObserver(() => {
        const lines = consoleOut.textContent.trim().split('\n').map(s => s.trim()).filter(Boolean);
        const newest = lines[lines.length - 1] || '';
        if (!newest || newest === lastLine) return;
        lastLine = newest;

        if (/오류|실패|Error|Exception|잠금/i.test(newest)) {
          showTossToast(newest.slice(0, 58), 'err');
        } else if (/완료|성공|저장|반영|생성됨/i.test(newest)) {
          showTossToast(newest.slice(0, 58), 'ok');
        }
      });
      logObserver.observe(consoleOut, { childList: true, characterData: true, subtree: true });
    }

    const viewport = document.querySelector('.tab-viewport');
    document.querySelectorAll('#menuList .nav-item').forEach(nav => {
      nav.addEventListener('click', () => {
        if (viewport) viewport.scrollTo({ top: 0, behavior: 'smooth' });
      });
    });
  });
})();


/* ================= [STEP 4] 7번 탭 멈춤 방지 1·2·3단계 프롬프트 & TSV 브릿지 엔진 (외부 .md 연동) ================= */
let RFP_STEP_PROMPTS = {
  1: { badge: 'STEP 1 지시문', title: '요구사항 매핑 점검 및 진짜 신규기능만 분리', guide: '프롬프트 템플릿(.md)을 불러오는 중입니다...', prompt: '' },
  2: { badge: 'STEP 2 지시문', title: '[RFP_요구사항] 조견표 화면 코드블록(TSV) 출력', guide: '프롬프트 템플릿(.md)을 불러오는 중입니다...', prompt: '' },
  3: { badge: 'STEP 3 지시문', title: '[스토리보드_생성] 장표 매핑표 화면 코드블록(TSV) 출력', guide: '프롬프트 템플릿(.md)을 불러오는 중입니다...', prompt: '' }
};
let STEP1_EXCEL_FOLLOWUP_PROMPT = '';

let currentRfpStep = 1;
let step1NewFuncRows = []; // Parsed rows (AOA without header) from optional Step 1 xlsx

function selectRfpPromptStep(stepNo) {
  const info = RFP_STEP_PROMPTS[stepNo];
  if (!info) return;
  currentRfpStep = stepNo;

  [1, 2, 3].forEach(n => {
    document.getElementById('rfpTabBtn' + n)?.classList.toggle('active', n === stepNo);
    document.getElementById('rfpBannerStep' + n)?.classList.toggle('active', n === stepNo);
  });

  const badgeEl = document.getElementById('rfpPromptStepBadge');
  const titleEl = document.getElementById('rfpPromptStepTitle');
  const guideEl = document.getElementById('rfpPromptStepGuide');
  const previewEl = document.getElementById('sampleAiPromptText');
  const subBox = document.getElementById('rfpStep1SubBox');

  if (badgeEl) badgeEl.textContent = info.badge;
  if (titleEl) titleEl.textContent = info.title;
  if (guideEl) guideEl.textContent = info.guide;
  if (previewEl) previewEl.textContent = info.prompt;
  if (subBox) subBox.style.display = stepNo === 1 ? 'flex' : 'none';
}

function copyTextWithToast(text, labelMsg) {
  navigator.clipboard.writeText(text).then(() => {
    if (window.showTossToast) window.showTossToast(labelMsg, 'ok');
  }).catch(() => {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
    if (window.showTossToast) window.showTossToast(labelMsg, 'ok');
  });
}

function copyCurrentRfpStepPrompt() {
  const info = RFP_STEP_PROMPTS[currentRfpStep];
  if (!info) return;
  copyTextWithToast(info.prompt, `${currentRfpStep}단계 프롬프트가 복사되었습니다!`);
}

function copyStep1ExcelFollowup() {
  copyTextWithToast(STEP1_EXCEL_FOLLOWUP_PROMPT, '신규기능 전용 엑셀(.xlsx) 요청 멘트가 복사되었습니다!');
}

/* 탭(TSV) 및 마크다운 표(|) 겸용 스마트 파서 */
function parseSmartTableText(rawText, expectedCols, headerFirstColRegex) {
  if (!rawText || !rawText.trim()) return [];
  const rawLines = rawText
    .replace(/\r\n/g, '\n')
    .replace(/\r/g, '\n')
    .split('\n')
    .map(l => l.trimEnd())
    .filter(l => {
      const t = l.trim();
      if (!t) return false;
      if (/^```/.test(t)) return false; // 코드블록 백틱 자동 제거
      if (/^\|?[\s:\-|]+\|?$/.test(t) && t.includes('-')) return false; // 마크다운 구분선(|---|---|) 제거
      return true;
    });

  const rows = [];
  for (let line of rawLines) {
    let cells;
    if (line.includes('\t')) {
      cells = line.split('\t').map(c => c.trim());
    } else if (line.includes('|')) {
      let trimmed = line.trim();
      if (trimmed.startsWith('|')) trimmed = trimmed.slice(1);
      if (trimmed.endsWith('|')) trimmed = trimmed.slice(0, -1);
      cells = trimmed.split('|').map(c => c.trim());
    } else {
      continue;
    }

    if (!cells.some(Boolean)) continue;

    // 첫 줄이 헤더면 스킵 (정규 헤더를 나중에 일괄 부착)
    if (rows.length === 0 && headerFirstColRegex.test(cells[0])) {
      continue;
    }

    // 열 개수 보정 (모자라면 빈칸 패딩, 넘치면 마지막 열로 안전 병합)
    if (cells.length < expectedCols) {
      while (cells.length < expectedCols) cells.push('');
    } else if (cells.length > expectedCols) {
      const head = cells.slice(0, expectedCols - 1);
      const tail = cells.slice(expectedCols - 1).join(' ');
      cells = [...head, tail];
    }
    rows.push(cells);
  }
  return rows;
}

function checkSbLayoutMismatch(sbRows) {
  const ruleMap = {
    'BENTO-1-ARCH': 1,
    'BENTO-1-DETAIL': 1,
    'BENTO-2-SPLIT': 2,
    'BENTO-3-SPLIT': 3,
    'BENTO-6-GRID': 6
  };
  const badSlides = [];
  sbRows.forEach(r => {
    const slideNo = r[0] || '?';
    const layout = (r[5] || '').trim().toUpperCase();
    const mapped = (r[6] || '').trim();
    if (ruleMap[layout] !== undefined) {
      const cnt = mapped ? mapped.split(',').map(s => s.trim()).filter(Boolean).length : 0;
      if (cnt !== ruleMap[layout]) {
        badSlides.push(`${slideNo}(${cnt}/${ruleMap[layout]}개)`);
      }
    }
  });
  return badSlides;
}

function previewStep2And3Counts() {
  const rfpRaw = document.getElementById('step2RfpTsvInput')?.value || '';
  const sbRaw = document.getElementById('step3SbTsvInput')?.value || '';

  const rfpRows = parseSmartTableText(rfpRaw, 6, /^(req_id|요구번호|요구사항)/i);
  const sbRows = parseSmartTableText(sbRaw, 7, /^(slide_no|장표|슬라이드)/i);

  const b2 = document.getElementById('step2CountBadge');
  if (b2) {
    if (!rfpRows.length) {
      b2.className = 'status-wait';
      b2.textContent = '대기중';
    } else {
      b2.className = 'status-ok';
      b2.textContent = `✓ ${rfpRows.length}건 인식됨`;
    }
  }

  const b3 = document.getElementById('step3CountBadge');
  if (b3) {
    if (!sbRows.length) {
      b3.className = 'status-wait';
      b3.textContent = '대기중';
    } else {
      const bad = checkSbLayoutMismatch(sbRows);
      if (bad.length > 0) {
        b3.className = 'status-err';
        b3.textContent = `⚠️ ${sbRows.length}장 (분할불일치: ${bad.slice(0, 2).join(', ')})`;
      } else {
        b3.className = 'status-ok';
        b3.textContent = `✓ ${sbRows.length}장 인식됨 · 분할수 정상`;
      }
    }
  }
}

function handleStep1NewFuncSelect(files) {
  if (!files || !files.length) return;
  const file = files[0];
  if (typeof XLSX === 'undefined') {
    alert('SheetJS(XLSX) 라이브러리가 로드되지 않았습니다.');
    return;
  }
  const reader = new FileReader();
  reader.onload = e => {
    try {
      const data = new Uint8Array(e.target.result);
      const wb = XLSX.read(data, { type: 'array' });
      const targetSheetName = wb.SheetNames.find(n => n.includes('신규기능')) || wb.SheetNames[0];
      const ws = wb.Sheets[targetSheetName];
      const aoa = XLSX.utils.sheet_to_json(ws, { header: 1, defval: '' });
      const dataRows = aoa.filter((r, idx) => {
        const first = String(r[0] || '').trim();
        if (!first) return false;
        if (idx === 0 && /^(func_id|기능코드|기능_id)/i.test(first)) return false;
        return true;
      }).map(r => {
        const row8 = r.slice(0, 8);
        while (row8.length < 8) row8.push('');
        return row8;
      });

      step1NewFuncRows = dataRows;
      const badge = document.getElementById('step1FileBadge');
      const clr = document.getElementById('step1ClearBtn');
      if (badge) {
        badge.className = dataRows.length ? 'status-ok' : 'status-wait';
        badge.textContent = dataRows.length ? `✓ 신규기능 ${dataRows.length}건 로드됨` : '0건 (빈 파일)';
      }
      if (clr) clr.style.display = 'inline-flex';
      if (window.showTossToast) window.showTossToast(`1단계 신규기능 ${dataRows.length}건 준비 완료!`, 'ok');
    } catch (err) {
      if (window.showTossToast) window.showTossToast('엑셀 파싱 실패: ' + err.message, 'err');
    }
  };
  reader.readAsArrayBuffer(file);
}

function clearStep1NewFuncFile() {
  step1NewFuncRows = [];
  const inp = document.getElementById('step1NewFuncInput');
  if (inp) inp.value = '';
  const badge = document.getElementById('step1FileBadge');
  if (badge) {
    badge.className = 'status-wait';
    badge.textContent = '신규 없음 (0건)';
  }
  const clr = document.getElementById('step1ClearBtn');
  if (clr) clr.style.display = 'none';
}

function clearAllRfpStepInputs() {
  clearStep1NewFuncFile();
  const s2 = document.getElementById('step2RfpTsvInput');
  const s3 = document.getElementById('step3SbTsvInput');
  if (s2) s2.value = '';
  if (s3) s3.value = '';
  previewStep2And3Counts();
}

function buildWorkbookFromRfpSteps() {
  const rfpRaw = document.getElementById('step2RfpTsvInput')?.value || '';
  const sbRaw = document.getElementById('step3SbTsvInput')?.value || '';

  const rfpRows = parseSmartTableText(rfpRaw, 6, /^(req_id|요구번호|요구사항)/i);
  const sbRows = parseSmartTableText(sbRaw, 7, /^(slide_no|장표|슬라이드)/i);

  const wb = XLSX.utils.book_new();

  const header1 = ['Func_ID', 'Product', 'Category_L', 'Category_M', 'RFP_Keywords', 'Key_Message', 'Detail_Body', 'Asset_Type'];
  const ws1 = XLSX.utils.aoa_to_sheet([header1, ...step1NewFuncRows]);
  XLSX.utils.book_append_sheet(wb, ws1, '신규기능_등록');

  const header2 = ['Req_ID', 'Category', 'Req_Name', 'Req_Detail', 'Compliance', 'Note'];
  const ws2 = XLSX.utils.aoa_to_sheet([header2, ...rfpRows]);
  XLSX.utils.book_append_sheet(wb, ws2, 'RFP_요구사항');

  const header3 = ['Slide_No', 'Section_Path', 'RFP_Req_ID', 'RFP_Req_Summary', 'Slide_Title', 'Layout_Code', 'Mapped_IDs'];
  const ws3 = XLSX.utils.aoa_to_sheet([header3, ...sbRows]);
  XLSX.utils.book_append_sheet(wb, ws3, '스토리보드_생성');

  return { wb, newCnt: step1NewFuncRows.length, rfpCnt: rfpRows.length, sbCnt: sbRows.length };
}

function exportCombinedRfpStepsExcel() {
  if (typeof XLSX === 'undefined') {
    alert('SheetJS(XLSX) 라이브러리를 불러오지 못했습니다.');
    return;
  }
  const { wb, newCnt, rfpCnt, sbCnt } = buildWorkbookFromRfpSteps();
  if (newCnt === 0 && rfpCnt === 0 && sbCnt === 0) {
    if (window.showTossToast) window.showTossToast('먼저 1~3단계 데이터를 입력해 주세요.', 'err');
    return;
  }
  XLSX.writeFile(wb, 'RFP_분석결과_통합본.xlsx');
  if (window.showTossToast) window.showTossToast(`통합 엑셀 다운로드 완료 (신규 ${newCnt}·조견표 ${rfpCnt}·장표 ${sbCnt})`, 'ok');
}

function applyRfpStepsToMasterDb() {
  if (typeof XLSX === 'undefined') {
    alert('SheetJS(XLSX) 라이브러리를 불러오지 못했습니다.');
    return;
  }
  const { wb, newCnt, rfpCnt, sbCnt } = buildWorkbookFromRfpSteps();
  if (newCnt === 0 && rfpCnt === 0 && sbCnt === 0) {
    if (window.showTossToast) window.showTossToast('반영할 데이터가 없습니다. 2·3단계 코드블록을 붙여넣어 주세요.', 'err');
    return;
  }

  const replaceChk = document.getElementById('aiExcelReplaceAll');
  if (replaceChk && replaceChk.checked && (rfpCnt === 0 || sbCnt === 0)) {
    const ok = confirm(
      `현재 [새 사업으로 교체]가 켜져 있는데 ${rfpCnt === 0 ? '[2단계 요구사항]' : '[3단계 스토리보드]'} 칸이 비어 있습니다.\n비어 있는 시트도 초기화될 수 있습니다. 계속 진행할까요?\n(신규기능만 추가하려면 우측 상단 체크박스를 끄고 실행하세요)`
    );
    if (!ok) return;
  }

  if (typeof window.handleAiResultExcelUpload !== 'function') {
    alert('app.js의 handleAiResultExcelUpload 함수를 찾을 수 없습니다.');
    return;
  }

  const wbArray = XLSX.write(wb, { bookType: 'xlsx', type: 'array' });
  const virtualFile = new File(
    [wbArray],
    'RFP_분석결과_통합본.xlsx',
    { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }
  );

  // DataTransfer로 순정 FileList 객체 생성 후 기존 app.js 파이프라인 직결!
  if (typeof DataTransfer !== 'undefined') {
    const dt = new DataTransfer();
    dt.items.add(virtualFile);
    window.handleAiResultExcelUpload(dt.files);
  } else {
    window.handleAiResultExcelUpload([virtualFile]);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  selectRfpPromptStep(1);
});


/* ================= [STEP 5] 6번 탭 RFI · 사전규격 3단계 검토 전용 엔진 ================= */
let rfiRowsState = [];
let rfiActiveFilter = 'all';

function focusRfiStage(stageNo) {
  [1, 2, 3].forEach(n => {
    document.getElementById('rfiBannerStep' + n)?.classList.toggle('active', n === stageNo);
  });
  const panel = document.getElementById('rfiStagePanel' + stageNo);
  if (panel) {
    panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
}

async function refreshRfiFuncDb() {
  if (typeof loadDbTable === 'function') {
    await loadDbTable('func');
  }
  syncRfiFuncDbPool();
  if (window.showTossToast) {
    const cnt = ((typeof dbCache !== 'undefined' && dbCache?.func) ? dbCache.func : (window.dbCache?.func || [])).length;
    window.showTossToast(`마스터 [기능_DB] ${cnt}건 동기화 완료!`, 'ok');
  }
}

function syncRfiFuncDbPool() {
  const list = (typeof dbCache !== 'undefined' && Array.isArray(dbCache?.func)) ? dbCache.func : (window.dbCache?.func || []);
  const cntEl = document.getElementById('rfiDbSyncCount');
  if (cntEl) cntEl.textContent = list.length;

  const dl = document.getElementById('rfiMasterFuncDatalist');
  if (dl) {
    dl.innerHTML = list.map(r => {
      const fid = String(r.Func_ID || '').trim();
      const name = String(r.Category_M || '').trim();
      const prod = String(r.Product || '').trim();
      return `<option value="${fid}">${name} (${prod})</option>`;
    }).join('');
  }
  if (rfiRowsState.length > 0) {
    renderRfiMatchTable();
  }
}

function lookupMasterFunc(funcId) {
  if (!funcId || funcId === 'NONE') return null;
  const clean = String(funcId).trim().toUpperCase();
  const list = (typeof dbCache !== 'undefined' && Array.isArray(dbCache?.func)) ? dbCache.func : (window.dbCache?.func || []);
  return list.find(r => String(r.Func_ID || '').trim().toUpperCase() === clean) || null;
}


function buildRfiPromptText() {
  const prods = Array.from(document.querySelectorAll('.rfi-prod-chk:checked')).map(el => el.value);
  const risks = Array.from(document.querySelectorAll('.rfi-risk-chk:checked')).map(el => el.value);
  const extra = (document.getElementById('rfiExtraRuleInput')?.value || '').trim();

  const prodLine = prods.length ? prods.join(', ') : '당사 보안·연계 솔루션 전반';
  const riskLines = risks.length
    ? risks.map((r, i) => `  ${i + 1}) ${r}`).join('\n')
    : '  1) 미보유 인증, 과도한 스펙, 무상 커스터마이징 등 독소조항 전반';
  const extraBlock = extra ? `\n[추가 중점 검토 요청]\n- ${extra}\n\n` : '\n';

  // .format() 대신 안전한 .replace() 치환 적용 (중괄호/JSON 충돌 원천 차단)
  const tpl = EXTERNAL_TEXT_CACHE.rfiTemplate || '';
  const prompt = tpl
    .replace('{{PROD_LINE}}', prodLine)
    .replace('{{RISK_LINES}}', riskLines)
    .replace('{{EXTRA_BLOCK}}', extraBlock);

  const preview = document.getElementById('rfiBuiltPromptPreview');
  if (preview) preview.textContent = prompt;
  return prompt;
}

function copyRfiBuiltPrompt() {
  const txt = buildRfiPromptText();
  copyTextWithToast(txt, '1단계 RFI 사전검토 프롬프트가 클립보드에 복사되었습니다!');
}

function parseCandidateToken(rawToken) {
  const t = String(rawToken || '').trim();
  if (!t || /^(없음|none|-|n\/a|해당없음)$/i.test(t)) return null;

  const sepMatch = t.match(/^([A-Za-z]{2,5}-[A-Za-z0-9_-]+)\s*(?:::|\||:|-|\()\s*(.+)$/);
  if (sepMatch) {
    const code = sepMatch[1].trim().toUpperCase();
    let label = sepMatch[2].replace(/\)$/, '').trim();
    const dbHit = lookupMasterFunc(code);
    if (dbHit && !label) label = dbHit.Category_M || '';
    return { code, label: label || code };
  }

  const codeOnly = t.match(/^([A-Za-z]{2,5}-[A-Za-z0-9_-]+)$/);
  if (codeOnly) {
    const code = codeOnly[1].trim().toUpperCase();
    const dbHit = lookupMasterFunc(code);
    return { code, label: dbHit ? (dbHit.Category_M || code) : code };
  }

  return { code: t.slice(0, 24), label: t };
}

function normalizeRiskLevel(raw) {
  const s = String(raw || '').trim();
  if (/위험|불가|독소|high|상/i.test(s)) return '위험';
  if (/주의|경고|검토|중|warn|medium/i.test(s)) return '주의';
  return '안전';
}

function normalizeDecision(raw) {
  const s = String(raw || '').trim();
  if (/미지원|불가|불수용|제외/i.test(s)) return '미지원';
  if (/부분/i.test(s)) return '부분수용';
  if (/협의|검토|확인/i.test(s)) return '협의필요';
  return '수용';
}

function parseAndRenderRfiInput() {
  const raw = document.getElementById('rfiRawInput')?.value || '';
  if (!raw.trim()) {
    if (window.showTossToast) window.showTossToast('먼저 AI가 출력한 코드블록 내용을 붙여넣어 주세요.', 'err');
    return;
  }

  const parsedRows = parseSmartTableText(raw, 10, /^(req_no|req_id|요구번호|번호|항목번호)/i);
  if (!parsedRows.length) {
    if (window.showTossToast) window.showTossToast('유효한 표 행을 인식하지 못했습니다. 탭(TSV) 또는 마크다운 표인지 확인해 주세요.', 'err');
    return;
  }

  rfiRowsState = parsedRows.map((cols, idx) => {
    const reqNo = cols[0] || `RFI-${String(idx + 1).padStart(3, '0')}`;
    const category = cols[1] || '일반요구';
    const title = cols[2] || `요구사항 ${idx + 1}`;
    const summary = cols[3] || '';
    const riskLevel = normalizeRiskLevel(cols[4]);
    const riskReason = (cols[5] && cols[5] !== '-') ? cols[5] : '';
    const decision = normalizeDecision(cols[6]);

    const cands = [cols[7], cols[8], cols[9]]
      .map(parseCandidateToken)
      .filter(Boolean);

    const defaultCode = (decision === '미지원' || !cands.length) ? 'NONE' : cands[0].code;
    const defaultLabel = (defaultCode !== 'NONE' && cands[0]) ? cands[0].label : '';

    return {
      uid: 'rfi_' + Date.now() + '_' + idx,
      reqNo,
      category,
      title,
      summary,
      riskLevel,
      riskReason,
      decision,
      candidates: cands,
      selectedCode: defaultCode,
      selectedLabel: defaultLabel,
      replyNote: riskReason && riskLevel !== '안전' ? `[검토메모] ${riskReason}` : ''
    };
  });

  rfiActiveFilter = 'all';
  renderRfiMatchTable();
  focusRfiStage(2);
  if (window.showTossToast) window.showTossToast(`RFI 요구사항 총 ${rfiRowsState.length}건을 불러왔습니다!`, 'ok');
}

function toggleRfiPasteBox(forceOpen) {
  const wrap = document.getElementById('rfiPasteBoxWrap');
  const btn = document.getElementById('rfiTogglePasteBtn');
  if (!wrap) return;
  const nextShow = typeof forceOpen === 'boolean' ? forceOpen : wrap.style.display === 'none';
  wrap.style.display = nextShow ? 'flex' : 'none';
  if (btn) btn.textContent = nextShow ? '입력창 접기 ▴' : '입력창 펼치기 ▾';
}

function setRfiFilter(filterKey) {
  rfiActiveFilter = filterKey;
  document.querySelectorAll('.rfi-filter-btn').forEach(b => {
    b.classList.toggle('active', b.dataset.filter === filterKey);
  });
  renderRfiMatchTable();
}

function updateRfiKpiCounts() {
  const total = rfiRowsState.length;
  const high = rfiRowsState.filter(r => r.riskLevel === '위험').length;
  const warn = rfiRowsState.filter(r => r.riskLevel === '주의').length;
  const ok = rfiRowsState.filter(r => r.decision === '수용').length;
  const part = rfiRowsState.filter(r => r.decision === '부분수용' || r.decision === '협의필요').length;
  const no = rfiRowsState.filter(r => r.decision === '미지원').length;

  const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
  setTxt('rfiCntAll', total);
  setTxt('rfiCntHigh', high);
  setTxt('rfiCntWarn', warn);
  setTxt('rfiCntOk', ok);
  setTxt('rfiCntPart', part);
  setTxt('rfiCntNo', no);

  const badge = document.getElementById('rfiLoadedBadge');
  if (badge) {
    if (!total) {
      badge.className = 'status-wait';
      badge.textContent = '대기중 (0건)';
    } else if (high > 0) {
      badge.className = 'status-err';
      badge.textContent = `검토중 ${total}건 (🚨위험 ${high}건 · ⚠️주의 ${warn}건)`;
    } else {
      badge.className = 'status-ok';
      badge.textContent = `✓ 총 ${total}건 검토중 (주의 ${warn}건)`;
    }
  }
}

function escapeHtmlAttr(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/"/g, '&quot;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function renderRfiMatchTable() {
  updateRfiKpiCounts();
  const tbody = document.getElementById('rfiMatchTableBody');
  if (!tbody) return;

  if (!rfiRowsState.length) {
    tbody.innerHTML = `
      <tr>
        <td colspan="5" style="text-align:center; padding:38px 16px; color:#8B95A1;">
          위 입력창에 AI 분석 결과를 붙여넣고 <strong>[매칭 테이블로 불러오기 ⚡]</strong>를 누르거나, 우측 상단 <strong>[샘플 데이터 체험 🧪]</strong>을 눌러 확인해 보세요.
        </td>
      </tr>`;
    return;
  }

  const filtered = rfiRowsState.filter(r => {
    if (rfiActiveFilter === 'risk_high') return r.riskLevel === '위험';
    if (rfiActiveFilter === 'risk_warn') return r.riskLevel === '주의' || r.riskLevel === '위험';
    if (rfiActiveFilter === 'dec_ok') return r.decision === '수용';
    if (rfiActiveFilter === 'dec_part') return r.decision === '부분수용' || r.decision === '협의필요';
    if (rfiActiveFilter === 'dec_no') return r.decision === '미지원';
    return true;
  });

  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; padding:28px; color:#8B95A1;">선택한 필터 조건에 해당하는 항목이 없습니다.</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered.map(row => {
    const rowCls = row.riskLevel === '위험' ? 'rfi-row-high' : (row.riskLevel === '주의' ? 'rfi-row-warn' : '');
    const riskSelCls = row.riskLevel === '위험' ? 'lv-high' : (row.riskLevel === '주의' ? 'lv-warn' : 'lv-safe');

    const dbHit = lookupMasterFunc(row.selectedCode);
    const candButtonsHtml = row.candidates.map((c, cIdx) => {
      const isSel = row.selectedCode === c.code;
      return `
        <button type="button" class="rfi-cand-btn ${isSel ? 'selected' : ''}" onclick="selectRfiCandidate('${row.uid}', '${escapeHtmlAttr(c.code)}', '${escapeHtmlAttr(c.label)}')">
          <span class="rfi-cand-code">${escapeHtmlAttr(c.code)}</span>
          <span class="rfi-cand-name">${escapeHtmlAttr(c.label)}</span>
          <span class="rfi-cand-rank">${isSel ? '✓ 확정' : `${cIdx + 1}순위`}</span>
        </button>`;
    }).join('');

    const noneSel = !row.selectedCode || row.selectedCode === 'NONE';
    const pickedInfoHtml = dbHit
      ? `<div class="rfi-db-picked-info"><strong>[DB 연동됨 · ${escapeHtmlAttr(dbHit.Product || '표준')}]</strong> ${escapeHtmlAttr(dbHit.Category_M || '')}<br/><span style="color:#4E5968;">${escapeHtmlAttr(dbHit.Key_Message || '')}</span></div>`
      : (!noneSel
          ? `<div class="rfi-db-picked-info" style="background:#F8F9FA; border-left-color:#8B95A1;">선택 코드: <strong>${escapeHtmlAttr(row.selectedCode)}</strong> ${escapeHtmlAttr(row.selectedLabel || '')} <span style="color:#8B95A1;">(현재 로컬 기능_DB 미조회 또는 신규)</span></div>`
          : '');

    return `
      <tr class="${rowCls}">
        <td>
          <input type="text" class="input-text" style="font-weight:800; font-family:Consolas,monospace; font-size:12px; padding:6px 8px; margin-bottom:5px;" value="${escapeHtmlAttr(row.reqNo)}" onchange="updateRfiField('${row.uid}', 'reqNo', this.value)" />
          <input type="text" class="input-text" style="font-size:11.5px; padding:5px 8px;" value="${escapeHtmlAttr(row.category)}" placeholder="분류" onchange="updateRfiField('${row.uid}', 'category', this.value)" />
        </td>
        <td>
          <input type="text" class="input-text" style="font-weight:800; margin-bottom:6px; padding:7px 9px;" value="${escapeHtmlAttr(row.title)}" placeholder="요구사항 명칭" onchange="updateRfiField('${row.uid}', 'title', this.value)" />
          <textarea class="input-area" style="min-height:58px; font-size:12px; padding:7px 9px;" placeholder="고객사 요구 핵심 요약" onchange="updateRfiField('${row.uid}', 'summary', this.value)">${escapeHtmlAttr(row.summary)}</textarea>
        </td>
        <td>
          <select class="input-select rfi-risk-select ${riskSelCls}" onchange="updateRfiField('${row.uid}', 'riskLevel', this.value, true)">
            <option value="안전" ${row.riskLevel === '안전' ? 'selected' : ''}>🟢 안전 (표준수용)</option>
            <option value="주의" ${row.riskLevel === '주의' ? 'selected' : ''}>⚠️ 주의 (사전확인)</option>
            <option value="위험" ${row.riskLevel === '위험' ? 'selected' : ''}>🚨 위험 (독소조항)</option>
          </select>
          <textarea class="input-area" style="min-height:54px; font-size:12px; padding:7px 9px;" placeholder="위험·독소 사유 또는 조건 메모" onchange="updateRfiField('${row.uid}', 'riskReason', this.value)">${escapeHtmlAttr(row.riskReason)}</textarea>
        </td>
        <td>
          <div class="rfi-cand-list">
            ${candButtonsHtml}
            <div style="display:flex; gap:5px; align-items:center;">
              <button type="button" class="rfi-cand-btn ${noneSel ? 'selected' : ''}" style="width:auto; padding:6px 10px; flex-shrink:0;" onclick="selectRfiCandidate('${row.uid}', 'NONE', '')">
                <span>미매핑(해당없음)</span>
              </button>
              <input type="text" list="rfiMasterFuncDatalist" class="input-text" style="padding:6px 9px; font-size:12px;" value="${noneSel ? '' : escapeHtmlAttr(row.selectedCode)}" placeholder="기능_DB 직접검색 (예: SG-...)" onchange="selectRfiManualCode('${row.uid}', this.value)" />
            </div>
          </div>
          ${pickedInfoHtml}
        </td>
        <td>
          <div style="display:flex; gap:5px; margin-bottom:6px;">
            <select class="input-select" style="font-weight:800; padding:6px 9px; font-size:12px;" onchange="updateRfiField('${row.uid}', 'decision', this.value, true)">
              <option value="수용" ${row.decision === '수용' ? 'selected' : ''}>✅ 수용</option>
              <option value="부분수용" ${row.decision === '부분수용' ? 'selected' : ''}>🟡 부분수용</option>
              <option value="협의필요" ${row.decision === '협의필요' ? 'selected' : ''}>💬 협의필요</option>
              <option value="미지원" ${row.decision === '미지원' ? 'selected' : ''}>❌ 미지원</option>
            </select>
            <button type="button" class="btn-danger" style="padding:5px 9px;" title="행 삭제" onclick="removeRfiRow('${row.uid}')">✕</button>
          </div>
          <textarea class="input-area" style="min-height:54px; font-size:12px; padding:7px 9px;" placeholder="고객사 회신 비고 / 대안 제시 문구" onchange="updateRfiField('${row.uid}', 'replyNote', this.value)">${escapeHtmlAttr(row.replyNote)}</textarea>
        </td>
      </tr>`;
  }).join('');
}

function updateRfiField(uid, field, val, rerender = false) {
  const row = rfiRowsState.find(r => r.uid === uid);
  if (!row) return;
  row[field] = val;
  if (rerender) renderRfiMatchTable();
  else updateRfiKpiCounts();
}

function selectRfiCandidate(uid, code, label) {
  const row = rfiRowsState.find(r => r.uid === uid);
  if (!row) return;
  row.selectedCode = code || 'NONE';
  const dbHit = lookupMasterFunc(code);
  row.selectedLabel = dbHit ? (dbHit.Category_M || label) : (label || '');
  if (code === 'NONE' && row.decision === '수용') {
    row.decision = '협의필요';
  } else if (code !== 'NONE' && row.decision === '미지원') {
    row.decision = '부분수용';
  }
  renderRfiMatchTable();
}

function selectRfiManualCode(uid, rawVal) {
  const clean = String(rawVal || '').trim().toUpperCase();
  if (!clean) {
    selectRfiCandidate(uid, 'NONE', '');
    return;
  }
  const dbHit = lookupMasterFunc(clean);
  selectRfiCandidate(uid, clean, dbHit ? dbHit.Category_M : clean);
}

function applyAllTop1Candidates() {
  if (!rfiRowsState.length) return;
  rfiRowsState.forEach(r => {
    if (r.candidates && r.candidates.length > 0 && r.decision !== '미지원') {
      r.selectedCode = r.candidates[0].code;
      r.selectedLabel = r.candidates[0].label;
    }
  });
  renderRfiMatchTable();
  if (window.showTossToast) window.showTossToast('미지원 제외 전 항목에 1순위 추천 후보를 일괄 적용했습니다.', 'ok');
}

function addManualRfiRow() {
  const nextIdx = rfiRowsState.length + 1;
  rfiRowsState.push({
    uid: 'rfi_manual_' + Date.now(),
    reqNo: `RFI-${String(nextIdx).padStart(3, '0')}`,
    category: '추가검토',
    title: '',
    summary: '',
    riskLevel: '주의',
    riskReason: '',
    decision: '협의필요',
    candidates: [],
    selectedCode: 'NONE',
    selectedLabel: '',
    replyNote: ''
  });
  rfiActiveFilter = 'all';
  renderRfiMatchTable();
}

function removeRfiRow(uid) {
  rfiRowsState = rfiRowsState.filter(r => r.uid !== uid);
  renderRfiMatchTable();
}

function clearRfiWorkspace() {
  if (rfiRowsState.length > 0 && !confirm('현재 작업 중인 RFI 매칭 목록을 모두 비울까요?')) return;
  rfiRowsState = [];
  const inp = document.getElementById('rfiRawInput');
  if (inp) inp.value = '';
  toggleRfiPasteBox(true);
  renderRfiMatchTable();
}


async function loadSampleRfiData() {
  let sampleTsv = EXTERNAL_TEXT_CACHE.rfiSampleTsv;
  if (!sampleTsv) {
    sampleTsv = await fetchTextSafe('/static/texts/rfi_sample_demo.tsv', '');
    EXTERNAL_TEXT_CACHE.rfiSampleTsv = sampleTsv;
  }
  const inp = document.getElementById('rfiRawInput');
  if (inp && sampleTsv) {
    inp.value = sampleTsv;
    parseAndRenderRfiInput();
  }
}


function buildFinalSupportDescription(row, joinDetail) {
  if (!row.selectedCode || row.selectedCode === 'NONE') {
    return row.decision === '미지원'
      ? '표준 제품 기본 스펙 외 항목 (규격 조정 또는 별도 협의 필요)'
      : (row.replyNote || '별도 기술 협의 후 지원 방안 확정');
  }
  const dbHit = lookupMasterFunc(row.selectedCode);
  if (!dbHit) {
    return `[${row.selectedCode}] ${row.selectedLabel || '당사 관련 기능 매칭'}`;
  }
  if (!joinDetail) {
    return `[${dbHit.Func_ID}] ${dbHit.Category_M} — ${dbHit.Key_Message || ''}`.trim();
  }
  const detailClean = String(dbHit.Detail_Body || '').trim();
  return `[${dbHit.Product || 'SecureGate'} · ${dbHit.Category_M}] ${dbHit.Key_Message || ''}${detailClean ? '\n' + detailClean : ''}`.trim();
}

function exportFinalRfiExcel() {
  if (typeof XLSX === 'undefined') {
    alert('SheetJS(XLSX) 라이브러리가 로드되지 않았습니다.');
    return;
  }
  if (!rfiRowsState.length) {
    if (window.showTossToast) window.showTossToast('출력할 검토 항목이 없습니다. 먼저 2단계 매칭 테이블을 불러오세요.', 'err');
    return;
  }

  const client = (document.getElementById('rfiMetaClient')?.value || '고객사').trim();
  const project = (document.getElementById('rfiMetaProject')?.value || 'RFI_사전규격_검토').trim();
  const dateStr = (document.getElementById('rfiMetaDate')?.value || new Date().toISOString().slice(0, 10)).trim();
  const author = (document.getElementById('rfiMetaAuthor')?.value || '전략기획팀').trim();
  const joinDetail = document.getElementById('rfiOptJoinDbDetail')?.checked !== false;

  const total = rfiRowsState.length;
  const cntOk = rfiRowsState.filter(r => r.decision === '수용').length;
  const cntPart = rfiRowsState.filter(r => r.decision === '부분수용' || r.decision === '협의필요').length;
  const cntNo = rfiRowsState.filter(r => r.decision === '미지원').length;
  const cntHigh = rfiRowsState.filter(r => r.riskLevel === '위험').length;
  const cntWarn = rfiRowsState.filter(r => r.riskLevel === '주의').length;

  const wb = XLSX.utils.book_new();

  // 시트 1: 내부 보고용 리스크 요약 및 주의·위험 필터링 시트
  const riskRows = rfiRowsState
    .filter(r => r.riskLevel === '위험' || r.riskLevel === '주의' || r.decision === '미지원' || r.decision === '협의필요')
    .map(r => [
      r.reqNo,
      r.category,
      r.riskLevel,
      r.decision,
      r.title,
      r.summary,
      r.riskReason || '-',
      r.selectedCode === 'NONE' ? '미매핑' : `${r.selectedCode} (${r.selectedLabel || ''})`,
      r.replyNote || '-'
    ]);

  const sheet1Aoa = [
    ['[내부 보고용] RFI / 사전규격 기술검토 및 독소조항 필터링 요약서'],
    ['발주처(고객사)', client, '대상 사업/문서명', project, '검토일자', dateStr, '검토담당', author],
    [],
    ['전체 요구사항 수', '수용 가능', '부분수용/협의필요', '미지원(불가)', '위험(독소조항)', '주의(확인필요)', '단순 수용률(%)'],
    [total, cntOk, cntPart, cntNo, cntHigh, cntWarn, total ? `${Math.round(((cntOk + cntPart) / total) * 100)}%` : '0%'],
    [],
    ['[중점 체크] 위험(독소조항) · 주의 · 미지원 · 협의필요 필터링 목록'],
    ['요구번호', '구분', '위험등급', '수용판정', '요구사항명', '고객사 요구 요약', '독소조항 / 리스크 상세 사유', '검토된 유사 기능_DB', '대응 방향 및 회신 메모'],
    ...(riskRows.length ? riskRows : [['-', '-', '안전', '-', '특이 위험·독소조항 항목 없음', '-', '-', '-', '-']])
  ];
  const ws1 = XLSX.utils.aoa_to_sheet(sheet1Aoa);
  ws1['!cols'] = [{ wch: 13 }, { wch: 14 }, { wch: 11 }, { wch: 13 }, { wch: 28 }, { wch: 38 }, { wch: 38 }, { wch: 24 }, { wch: 34 }];
  XLSX.utils.book_append_sheet(wb, ws1, '01_리스크요약_내부보고');

  // 시트 2: 고객사 회신용 규격 대비표 (깔끔한 제출용)
  const replyRows = rfiRowsState.map(r => {
    const dbHit = lookupMasterFunc(r.selectedCode);
    const funcCodeDisp = (!r.selectedCode || r.selectedCode === 'NONE') ? '-' : r.selectedCode;
    const funcNameDisp = dbHit ? dbHit.Category_M : (r.selectedLabel || '-');
    const supportDesc = buildFinalSupportDescription(r, joinDetail);
    return [
      r.reqNo,
      r.category,
      r.title,
      r.summary,
      r.decision,
      funcCodeDisp,
      funcNameDisp,
      supportDesc,
      r.replyNote || ''
    ];
  });

  const sheet2Aoa = [
    [`[${client}] ${project} — 요구규격 수용 여부 및 지원방안 회신서`],
    ['제출사', '㈜한싹 (OxH Studio · Engineered by odt.)', '검토기준일', dateStr, '담당부서', author],
    [],
    ['요구번호', '구분', '요구사항 명칭', '요구사항 내용 요약', '지원여부', '당사 기능코드', '매칭 표준 기능명', '당사 지원 방안 및 기능 상세 설명', '비고 / 대안'],
    ...replyRows
  ];
  const ws2 = XLSX.utils.aoa_to_sheet(sheet2Aoa);
  ws2['!cols'] = [{ wch: 13 }, { wch: 14 }, { wch: 26 }, { wch: 36 }, { wch: 12 }, { wch: 15 }, { wch: 24 }, { wch: 52 }, { wch: 28 }];
  XLSX.utils.book_append_sheet(wb, ws2, '02_고객사회신_규격대비표');

  // 시트 3: AI 후보 1~3순위 & 매칭 확정 원본 백업 시트
  const rawBackupRows = rfiRowsState.map(r => [
    r.reqNo,
    r.category,
    r.title,
    r.summary,
    r.riskLevel,
    r.riskReason,
    r.decision,
    r.selectedCode,
    r.selectedLabel,
    r.candidates[0] ? `${r.candidates[0].code}::${r.candidates[0].label}` : '',
    r.candidates[1] ? `${r.candidates[1].code}::${r.candidates[1].label}` : '',
    r.candidates[2] ? `${r.candidates[2].code}::${r.candidates[2].label}` : '',
    r.replyNote
  ]);
  const ws3 = XLSX.utils.aoa_to_sheet([
    ['Req_No', 'Category', 'Req_Title', 'Req_Summary', 'Risk_Level', 'Risk_Reason', 'Final_Decision', 'Selected_Func_ID', 'Selected_Func_Name', 'Cand_1', 'Cand_2', 'Cand_3', 'Reply_Note'],
    ...rawBackupRows
  ]);
  ws3['!cols'] = [{ wch: 12 }, { wch: 14 }, { wch: 24 }, { wch: 34 }, { wch: 10 }, { wch: 32 }, { wch: 12 }, { wch: 16 }, { wch: 22 }, { wch: 24 }, { wch: 24 }, { wch: 24 }, { wch: 28 }];
  XLSX.utils.book_append_sheet(wb, ws3, '03_기능매칭_전체원본');

  const safeClient = client.replace(/[\\/:*?"<>|]/g, '_');
  const fileName = `RFI_사전규격_검토결과_${safeClient}_${dateStr}.xlsx`;
  XLSX.writeFile(wb, fileName);

  if (typeof logMessage === 'function') {
    logMessage(`[RFI 엑셀 생성 완료] ${fileName} (전체 ${total}건 / 위험 ${cntHigh}건 / 주의 ${cntWarn}건)`);
  }
  if (window.showTossToast) {
    window.showTossToast(`${fileName} 다운로드 완료!`, 'ok');
  }
}

function copyRfiRiskSummaryText() {
  if (!rfiRowsState.length) {
    if (window.showTossToast) window.showTossToast('먼저 2단계 데이터를 불러와 주세요.', 'err');
    return;
  }
  const client = (document.getElementById('rfiMetaClient')?.value || '고객사').trim();
  const project = (document.getElementById('rfiMetaProject')?.value || 'RFI/사전규격').trim();
  const total = rfiRowsState.length;
  const ok = rfiRowsState.filter(r => r.decision === '수용').length;
  const part = rfiRowsState.filter(r => r.decision === '부분수용' || r.decision === '협의필요').length;
  const no = rfiRowsState.filter(r => r.decision === '미지원').length;
  const issues = rfiRowsState.filter(r => r.riskLevel !== '안전' || r.decision === '미지원' || r.decision === '협의필요');

  const lines = [
    `[RFI / 사전규격 1차 기술검토 요약 — ${client} (${project})]`,
    `• 전체 ${total}건 중: 수용 ${ok}건 / 부분·협의 ${part}건 / 미지원 ${no}건`,
    `• 주요 위험(독소조항) 및 사전 협의 필요 항목 (${issues.length}건):`
  ];

  if (!issues.length) {
    lines.push('  - 특이 독소조항 없이 전 항목 표준 기능으로 대응 가능합니다.');
  } else {
    issues.forEach(r => {
      lines.push(`  - [${r.riskLevel}/${r.decision}] ${r.reqNo} ${r.title}: ${r.riskReason || r.summary}${r.replyNote ? ' → ' + r.replyNote : ''}`);
    });
  }

  copyTextWithToast(lines.join('\n'), '메신저·메일 공유용 리스크 요약본이 복사되었습니다!');
}

function bridgeRfiToRfpTab() {
  if (!rfiRowsState.length) {
    if (window.showTossToast) window.showTossToast('이관할 RFI 검토 항목이 없습니다.', 'err');
    return;
  }
  const header = 'Req_ID\tCategory\tReq_Name\tReq_Detail\tCompliance\tNote';
  const bodyLines = rfiRowsState.map(r => {
    const clean = s => String(s || '').replace(/[\r\n\t]+/g, ' ').trim();
    const noteParts = [];
    if (r.selectedCode && r.selectedCode !== 'NONE') noteParts.push(`매핑:${r.selectedCode}(${r.selectedLabel || ''})`);
    if (r.replyNote) noteParts.push(clean(r.replyNote));
    return [
      clean(r.reqNo),
      clean(r.category),
      clean(r.title),
      clean(r.summary),
      clean(r.decision),
      noteParts.join(' / ')
    ].join('\t');
  });

  const step2Box = document.getElementById('step2RfpTsvInput');
  if (step2Box) {
    step2Box.value = [header, ...bodyLines].join('\n');
    if (typeof previewStep2And3Counts === 'function') previewStep2And3Counts();
  }
  if (typeof switchTab === 'function') switchTab('rfp_ai');
  if (window.showTossToast) window.showTossToast(`검토 완료 ${rfiRowsState.length}건을 7번 탭 [2단계 요구사항] 칸으로 이관했습니다!`, 'ok');
}

document.addEventListener('DOMContentLoaded', () => {
  const dateInput = document.getElementById('rfiMetaDate');
  if (dateInput && !dateInput.value) {
    dateInput.value = new Date().toISOString().slice(0, 10);
  }
  buildRfiPromptText();
});


/* ================= [STEP 6] 우측 도킹 [생성 결과물 보관함] & 미리보기 확대 라이트박스 ================= */
let currentOutFilter = 'all';
let cachedOutputEntries = [];

function classifyOutputFile(name) {
  const lower = (name || '').toLowerCase();
  if (/검증|보고서|report|check|qa/.test(lower)) return { cat: 'report', label: 'QA 리포트', cls: 'report' };
  if (lower.endsWith('.pptx') || lower.endsWith('.ppt')) return { cat: 'pptx', label: 'PPTX', cls: 'pptx' };
  if (lower.endsWith('.xlsx') || lower.endsWith('.xls') || lower.endsWith('.csv') || /추출|extract/.test(lower)) {
    return { cat: 'extract', label: 'XLSX·추출본', cls: 'xlsx' };
  }
  const ext = lower.includes('.') ? lower.split('.').pop().toUpperCase() : 'FILE';
  return { cat: 'extract', label: ext, cls: '' };
}

function harvestDomOutputItems() {
  const map = new Map();
  ['finalCheckFileList', 'buildOutputList'].forEach(boxId => {
    const box = document.getElementById(boxId);
    if (!box) return;
    box.querySelectorAll('.file-item').forEach(el => {
      const link = el.querySelector('a[href]');
      const clone = el.cloneNode(true);
      clone.querySelectorAll('a, button').forEach(x => x.remove());
      const rawText = clone.textContent.replace(/\s+/g, ' ').trim();
      let href = link ? link.getAttribute('href') : '';
      let fname = '';
      if (href && href.includes('rel_path=')) {
        try {
          fname = decodeURIComponent(href.split('rel_path=')[1].split('&')[0]);
        } catch (_) {}
      }
      if (!fname) {
        const m = rawText.match(/[^\s/\\]+\.(pptx|xlsx|txt|md|json|csv|pdf|html)/i);
        fname = m ? m[0] : rawText.split(' ')[0];
      }
      if (!fname || /비어|없습니다|불러오는/.test(fname)) return;
      if (!href) {
        href = `/api/download/output?rel_path=${encodeURIComponent(fname)}`;
      }
      const metaRest = rawText.replace(fname, '').trim();
      if (!map.has(fname)) {
        map.set(fname, { name: fname, href, meta: metaRest });
      }
    });
  });

  const sel = document.getElementById('finalCheckTarget');
  if (sel) {
    Array.from(sel.options).forEach(opt => {
      const val = (opt.value || '').trim();
      if (val && val.toLowerCase().endsWith('.pptx') && !map.has(val)) {
        map.set(val, {
          name: val,
          href: `/api/download/output?rel_path=${encodeURIComponent(val)}`,
          meta: '생성 제안서'
        });
      }
    });
  }

  return Array.from(map.values());
}

async function refreshOutputDock() {
  try {
    if (typeof loadFinalCheckTab === 'function') {
      await loadFinalCheckTab();
    }
  } catch (_) {}

  let items = harvestDomOutputItems();

  if (!items.length) {
    try {
      const res = await fetch('/api/files/output');
      if (res.ok) {
        const data = await res.json();
        const arr = Array.isArray(data) ? data : (data.files || data.items || []);
        arr.forEach(f => {
          const name = typeof f === 'string' ? f : (f.rel_path || f.name || f.filename || '');
          if (name) {
            items.push({
              name,
              href: f.download_url || `/api/download/output?rel_path=${encodeURIComponent(name)}`,
              meta: f.size_kb ? `(${f.size_kb} KB)` : (f.mtime || '')
            });
          }
        });
      }
    } catch (_) {}
  }

  cachedOutputEntries = items;
  renderOutputDockList();
}

function renderOutputDockList() {
  const countBadge = document.getElementById('outTopCount');
  if (countBadge) countBadge.textContent = String(cachedOutputEntries.length);

  const body = document.getElementById('outDockBody');
  if (!body) return;

  const filtered = cachedOutputEntries.filter(it => {
    if (currentOutFilter === 'all') return true;
    return classifyOutputFile(it.name).cat === currentOutFilter;
  });

  if (!filtered.length) {
    body.innerHTML = `<div class="lh-empty">표시할 결과물 파일이 없습니다.<br/><strong>6·7번 AI 추출본 생성</strong> 또는 <strong>8번 제안서 생성</strong>을 실행하면 이곳에 바로 나타납니다.</div>`;
    return;
  }

  body.innerHTML = filtered.map((it, idx) => {
    const info = classifyOutputFile(it.name);
    const isLatest = idx === 0;
    return `
      <div class="out-dock-item ${isLatest ? 'is-latest' : ''}">
        <div class="out-item-top">
          <span class="out-ext-tag ${info.cls}">${info.label}</span>
          ${isLatest ? '<span class="out-new-pill">LATEST</span>' : ''}
        </div>
        <div class="out-item-name">${it.name}</div>
        <div class="out-item-actions">
          <span class="out-item-meta">${it.meta || 'Output_생성결과물'}</span>
          <a class="out-dl-btn" href="${it.href}" download>다운로드 ↓</a>
        </div>
      </div>
    `;
  }).join('');
}

function setOutputDockFilter(filterKey) {
  currentOutFilter = filterKey;
  document.querySelectorAll('#outFilterChips .lh-chip').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.filter === filterKey);
  });
  renderOutputDockList();
}

function toggleOutputDock(forceState) {
  const outDock = document.getElementById('outDockPanel');
  const outBtn = document.getElementById('outDockToggleBtn');
  if (!outDock) return;

  const isOpen = !outDock.classList.contains('collapsed');
  const nextOpen = typeof forceState === 'boolean' ? forceState : !isOpen;

  if (nextOpen) {
    const lhDock = document.getElementById('lhPanel');
    const lhBtn = document.getElementById('lhToggleBtn');
    if (lhDock && !lhDock.classList.contains('collapsed')) {
      lhDock.classList.add('collapsed');
      if (lhBtn) lhBtn.classList.remove('active');
    }
    refreshOutputDock();
  }

  outDock.classList.toggle('collapsed', !nextOpen);
  if (outBtn) outBtn.classList.toggle('active', nextOpen);
}

function openImgLightbox(src, captionText) {
  const modal = document.getElementById('imgLightboxModal');
  const img = document.getElementById('imgLightboxTarget');
  const cap = document.getElementById('imgLightboxCaption');
  if (!modal || !img || !src) return;
  img.src = src;
  if (cap) cap.textContent = captionText || '원본 해상도 미리보기';
  modal.classList.add('open');
}

function closeImgLightbox() {
  const modal = document.getElementById('imgLightboxModal');
  if (modal) modal.classList.remove('open');
}

document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'j') {
    e.preventDefault();
    toggleOutputDock();
  } else if (e.key === 'Escape') {
    closeImgLightbox();
  }
});

document.addEventListener('DOMContentLoaded', () => {
  setTimeout(refreshOutputDock, 400);

  ['buildOutputList', 'finalCheckFileList'].forEach(id => {
    const target = document.getElementById(id);
    if (target) {
      const obs = new MutationObserver(() => {
        cachedOutputEntries = harvestDomOutputItems();
        renderOutputDockList();
      });
      obs.observe(target, { childList: true, subtree: true });
    }
  });

  const consoleOut = document.getElementById('consoleOutput');
  if (consoleOut) {
    let prevTxt = consoleOut.textContent;
    const buildObs = new MutationObserver(() => {
      const curTxt = consoleOut.textContent;
      if (curTxt === prevTxt) return;
      const diff = curTxt.slice(prevTxt.length);
      prevTxt = curTxt;
      if (/(export_ai_extract|build_proposal|추출본|제안서).*?(완료|성공|생성됨)/i.test(diff) || /Output_생성결과물.*?(저장|생성)/i.test(diff)) {
        setTimeout(() => toggleOutputDock(true), 300);
      }
    });
    buildObs.observe(consoleOut, { childList: true, characterData: true, subtree: true });
  }

  ['uiSinglePreviewBox', 'diagSinglePreviewBox'].forEach(stageId => {
    const stage = document.getElementById(stageId);
    if (stage) {
      stage.addEventListener('click', e => {
        const img = e.target.closest('img');
        if (!img) return;
        const metaBar = stage.querySelector('.preview-meta-bar');
        openImgLightbox(img.src, metaBar ? metaBar.textContent : '이미지 원본 확대 보기');
      });
    }
  });
});


/* ================= [STEP 7] 분리된 데이터 워크스페이스(OxH_Studio_Data) 연결 상태 표시 (v0.1) ================= */
document.addEventListener('DOMContentLoaded', async () => {
  try {
    const res = await fetch('/api/status');
    if (!res.ok) return;
    const data = await res.json();
    const wsDir = data.workspace_dir || data.base_dir || '';
    const codeDir = data.code_dir || '';
    const badge = document.getElementById('wsConnectedPathBadge');
    if (badge && wsDir) {
      badge.textContent = `📂 데이터 폴더: ${wsDir} ↗`;
    }
    const consoleEl = document.getElementById('consoleOutput');
    if (consoleEl && wsDir && !consoleEl.textContent.includes(wsDir)) {
      consoleEl.textContent += `\n[분리구조 v0.1 연결됨] SW: ${codeDir}  ⇄  DATA: ${wsDir}`;
    }
  } catch (_) {}
});

document.addEventListener('DOMContentLoaded', () => {
  initExternalWebTexts();
});
