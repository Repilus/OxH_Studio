let cachedAutoImages = [];
let dbCache = { func: [], hr: [], ref: [], rfp: [], storyboard: [] };
let selectedAssetFuncId = '';

const FUNC_FIELDS = [
  'Func_ID', 'Product', 'Category_L', 'Category_M', 'RFP_Keywords',
  'Key_Message', 'Detail_Body', 'Asset_Type', 'Asset_Code', 'Valid_Until',
  'Diagram_Guide', 'Cert_Ref', 'Title_Short', 'Body_Short', 'Short_Status', 'Reco_Layouts'
];
const HR_FIELDS = [
  'HR_ID', 'Role_Type', 'Grade', 'Exp_Years', 'Core_Career', 'Cert_List', 'Assigned_Task',
  'Person_Name', 'Affiliation', 'Department', 'Position', 'Age', 'Education',
  'Mission', 'Part_Period', 'Part_Rate', 'Input_MM'
];
const REF_FIELDS = ['Ref_ID', 'Sector', 'Client_Name', 'Project_Name', 'Period', 'Supplied_Product', 'Key_Message', 'Scope_Detail', 'Cert_Status'];
const RFP_FIELDS = ['Req_ID', 'Category', 'Req_Name', 'Req_Detail', 'Compliance', 'Note'];
const SB_EDIT_FIELDS = [
  'Slide_No', 'Section_Path', 'RFP_Req_ID', 'RFP_Req_Summary',
  'Slide_Title', 'Layout_Code', 'Mapped_IDs', 'Customized_Content',
  'Designer_Layout_Spec', 'Gov_Override'
];
const CFG_KEYS = [
  'Project_Name', 'Client_Name', 'Page_Format', 'Target_Product',
  'Strict_Precheck', 'Submission_Date', 'Total_Pages', 'Binding_Guide',
  'Build_Only', 'Font_Check'
];

function logMessage(msg) {
  const el = document.getElementById('consoleOutput');
  el.innerText += `\n${msg}`;
  el.scrollTop = el.scrollHeight;
}

function clearConsole() {
  document.getElementById('consoleOutput').innerText = '콘솔이 초기화되었습니다.';
}

async function openFolder(folderKey) {
  await fetch(`/api/open-folder?folder_key=${folderKey}`, { method: 'POST' });
}

function switchTab(tabKey) {
  const targetNav = document.querySelector(`.nav-item[data-tab="${tabKey}"]`);
  if (targetNav) targetNav.click();
}

async function toggleMainGuide() {
  const box = document.getElementById('mainReadmeBox');
  box.classList.toggle('open');
  if (box.classList.contains('open') && box.innerText.includes('불러오는 중')) {
    const res = await fetch('/api/readme');
    box.innerText = await res.text();
  }
}

async function loadStatus() {
  try {
    const res = await fetch('/api/status');
    const data = await res.json();
    const grid = document.getElementById('folderGrid');
    grid.innerHTML = '';
    ['master_db', 'design_src', 'auto_images', 'output', 'scripts'].forEach(key => {
      const info = data.directories[key];
      if (!info) return;
      const card = document.createElement('div');
      card.className = 'folder-card';
      card.onclick = () => openFolder(key);
      card.innerHTML = `
        <div class="folder-name">${info.name}</div>
        <div class="folder-meta">
          <span class="folder-count">${info.file_count}<small style="font-size:11px;font-weight:500;margin-left:3px;">files</small></span>
          <span class="folder-open-btn">폴더 열기 ↗</span>
        </div>`;
      grid.appendChild(card);
    });
  } catch {
    document.getElementById('serverStatus').innerText = 'DISCONNECTED';
  }
}

async function runScript(taskId, scriptName, extraArgs = null) {
  const consoleEl = document.getElementById('consoleOutput');
  consoleEl.innerText = '';
  const buttons = document.querySelectorAll('.btn-run');
  buttons.forEach(b => b.disabled = true);

  try {
    const res = await fetch('/api/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task_id: taskId, script_name: scriptName, extra_args: extraArgs })
    });
    if (!res.ok) {
      const err = await res.json();
      logMessage(`[실행 실패] ${err.detail}`);
      return;
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      consoleEl.innerText += decoder.decode(value, { stream: true });
      consoleEl.scrollTop = consoleEl.scrollHeight;
    }
    await loadStatus();
    if (taskId === 'diagram') await loadDiagramTab();
    if (taskId === 'asset') await loadUiAssetTab();
    if (taskId === 'generate') await loadBuildTab();
    if (taskId === 'validate') await loadFinalCheckTab();
  } catch (e) {
    logMessage(`[오류] ${e.message}`);
  } finally {
    buttons.forEach(b => b.disabled = false);
  }
}

// --- 브라우저 자체 자동 채번 (백엔드 API 의존성 없이 100% 동작) ---
function computeNextCode(existingIds, prefix) {
  let maxNum = 0;
  const regex = new RegExp(`^${prefix}-(\\d+)$`, 'i');
  existingIds.forEach(id => {
    const m = String(id || '').trim().match(regex);
    if (m) maxNum = Math.max(maxNum, parseInt(m[1], 10));
  });
  return `${prefix.toUpperCase()}-${String(maxNum + 1).padStart(3, '0')}`;
}

async function localAutoId(tableKey, onlyIfEmpty = false) {
  let targetId = '';
  let subType = '';
  if (tableKey === 'func') {
    targetId = 'f_Func_ID';
    subType = document.getElementById('f_Category_L')?.value || 'NEW';
  } else if (tableKey === 'hr') {
    targetId = 'h_HR_ID';
    subType = document.getElementById('hrRolePrefix')?.value || 'PE';
  } else if (tableKey === 'ref') {
    targetId = 'r_Ref_ID';
    subType = document.getElementById('r_Sector')?.value || '';
  } else {
    return;
  }

  const el = document.getElementById(targetId);
  if (!el || (onlyIfEmpty && el.value.trim())) return;

  try {
    const res = await fetch(`/api/db-next-id/${tableKey}?sub_type=${encodeURIComponent(subType)}`);
    if (res.ok) {
      const data = await res.json();
      if (data.next_id) {
        el.value = data.next_id;
        return;
      }
    }
  } catch (e) {
    console.warn('[AutoId] 서버 채번 폴백:', e);
  }

  // 서버 미응답 시 로컬 폴백
  if (tableKey === 'func') {
    el.value = computeNextCode(dbCache.func.map(r => r.Func_ID), 'SG-NEW');
  } else if (tableKey === 'hr') {
    el.value = computeNextCode(dbCache.hr.map(r => r.HR_ID), `HR-${subType}`);
  } else if (tableKey === 'ref') {
    const map = { '공공': 'PUB', '금융': 'FIN', '방산': 'DEF', '국방': 'DEF', '학교': 'EDU', '의료': 'MED', '기업': 'ENT' };
    let code = 'ENT';
    for (const [k, v] of Object.entries(map)) {
      if (subType.includes(k)) { code = v; break; }
    }
    el.value = computeNextCode(dbCache.ref.map(r => r.Ref_ID), `REF-${code}`);
  }
}

function makeShortBody(detailText) {
  const lines = String(detailText || '').split('\n').map(l => l.trim()).filter(Boolean);
  if (!lines.length) return '';
  const defLine = lines.find(l => l.startsWith('[핵심정의]')) || lines[0];
  const bulLine = lines.find(l => l.startsWith('•') || l.startsWith('*')) || lines[1] || '';
  const attLine = lines.find(l => l.startsWith('-')) || '';
  return [defLine, bulLine, attLine].filter(Boolean).join('\n');
}

// --- [6번 플로우 핵심] 빈 양식 엑셀 생성 & AI 결과 엑셀(.xlsx) 3개 시트 원클릭 일괄 임포트 ---
function downloadBlankAiTemplate() {
  if (typeof XLSX === 'undefined') return alert('엑셀 라이브러리를 불러오지 못했습니다. 인터넷 연결을 확인해 주세요.');
  const wb = XLSX.utils.book_new();

  const ws1 = XLSX.utils.aoa_to_sheet([
    ['Func_ID', 'Product', 'Category_L', 'Category_M', 'RFP_Keywords', 'Key_Message', 'Detail_Body', 'Asset_Type'],
    ['SG-NEW-001', 'SecureGate V4.0', '09.규격서특화', '신규 요구기능 명칭 예시', 'RFP 요구번호, 키워드', '핵심 거버닝 한 줄 메시지', '[핵심정의] 기능 요약\n• 세부 스펙 1\n• 세부 스펙 2', 'UI']
  ]);
  const ws2 = XLSX.utils.aoa_to_sheet([
    ['Req_ID', 'Category', 'Req_Name', 'Req_Detail', 'Compliance', 'Note'],
    ['GEN-001', '제안개요', '제안 목적 및 범위', '사업 이해도 기반 추진전략 제시', '수용', '']
  ]);
  const ws3 = XLSX.utils.aoa_to_sheet([
    ['Slide_No', 'Section_Path', 'RFP_Req_ID', 'RFP_Req_Summary', 'Slide_Title', 'Layout_Code', 'Mapped_IDs'],
    ['P-002', '00.요구사항 조견표', 'GEN-001', '전 항목 수용 조견표', '제안요청서 요구사항 수용 조견표', 'TABLE-COMPLIANCE', ''],
    ['P-004', 'Ⅰ.제안 개요', 'GEN-001', '망연계 구축 배경 및 목적', '사업 추진 배경 및 목적', 'BENTO-3-SPLIT', 'SG-COM-001, SG-COM-004, SG-NEW-001']
  ]);

  XLSX.utils.book_append_sheet(wb, ws1, '신규기능_등록');
  XLSX.utils.book_append_sheet(wb, ws2, 'RFP_요구사항');
  XLSX.utils.book_append_sheet(wb, ws3, '스토리보드_생성');
  XLSX.writeFile(wb, 'RFP_분석결과_통합본_양식.xlsx');
}

function extractCleanSheetRows(ws) {
  const raw = XLSX.utils.sheet_to_json(ws, { header: 1, defval: '' });
  const headerKeywords = new Set([
    'func_id', 'req_id', 'slide_no', '기능 고유코드', '신규 기능코드',
    '요구사항 고유번호', '장표 번호', '장표 번호 (숫자 = 실제 쪽 번호)'
  ]);
  return raw.filter(row => {
    const first = String(row[0] ?? '').trim();
    if (!first) return false;
    if (first.startsWith('※') || first.startsWith('[')) return false;
    if (headerKeywords.has(first.toLowerCase())) return false;
    return true;
  });
}

async function handleAiResultExcelUpload(files) {
  if (!files?.length) return;
  if (typeof XLSX === 'undefined') {
    return alert('브라우저 엑셀 엔진(SheetJS) 로드에 실패했습니다. 네트워크 상태를 확인해 주세요.');
  }

  const file = files[0];
  const replaceAll = document.getElementById('aiExcelReplaceAll').checked;
  document.getElementById('aiResultExcelInput').value = '';

  try {
    const buf = await file.arrayBuffer();
    const wb = XLSX.read(buf, { type: 'array' });

    const sNames = wb.SheetNames;
    const funcSheetName = sNames.find(n => (n.includes('신규') || n.includes('기능')) && !n.includes('요약'));
    const rfpSheetName = sNames.find(n => n.toLowerCase().includes('rfp') || n.includes('요구'));
    const sbSheetName = sNames.find(n => n.includes('스토리보드') || n.includes('장표') || n.toLowerCase().includes('story'));

    const funcRows = funcSheetName ? extractCleanSheetRows(wb.Sheets[funcSheetName]) : [];
    const rfpRows = rfpSheetName ? extractCleanSheetRows(wb.Sheets[rfpSheetName]) : [];
    const sbRows = sbSheetName ? extractCleanSheetRows(wb.Sheets[sbSheetName]) : [];

    if (!funcRows.length && !rfpRows.length && !sbRows.length) {
      return alert(`엑셀에서 유효한 데이터 행을 찾지 못했습니다.\n감지된 시트명: ${sNames.join(', ')}\n권장 시트명: 신규기능_등록 / RFP_요구사항 / 스토리보드_생성`);
    }

    const ok = confirm(
      `[${file.name}] 분석 결과 아래 항목이 감지되었습니다.\n\n` +
      `• 1단계 [신규기능_등록]: ${funcRows.length}건 (기능_DB & 자산_대장 추가)\n` +
      `• 2단계 [RFP_요구사항]: ${rfpRows.length}건 (${replaceAll ? '전체 교체' : '병합'})\n` +
      `• 3단계 [스토리보드_생성]: ${sbRows.length}건 (${replaceAll ? '전체 교체' : '병합'})\n\n` +
      `마스터 DB 엑셀에 일괄 반영하시겠습니까? (마스터 엑셀 창이 닫혀 있어야 합니다)`
    );
    if (!ok) return;

    clearConsole();
    logMessage(`[엑셀 일괄 반영 시작] 파일명: ${file.name}`);

    // 1단계: 신규 기능_DB 단건 순차 정밀 등록 (셀 내 줄바꿈 100% 보존 + 자산_대장 자동 연동)
    let funcSaved = 0;
    for (const r of funcRows) {
      const fid = String(r[0] ?? '').trim();
      if (!fid) continue;
      const prod = String(r[1] ?? '').trim() || 'SecureGate V4.0';
      const catL = String(r[2] ?? '').trim() || '09.규격서특화';
      const catM = String(r[3] ?? '').trim() || fid;
      const kw = String(r[4] ?? '').trim();
      const keyMsg = String(r[5] ?? '').trim() || `${catM} 요구규격 완벽 충족`;
      const detailBody = String(r[6] ?? '').replace(/\s*\/\/\s*/g, '\n').trim() || `[핵심정의] ${keyMsg}`;
      let aType = String(r[7] ?? 'UI').trim().toUpperCase();
      if (!['UI', 'DIAG', 'CERT', 'NONE'].includes(aType)) aType = 'UI';
      const aCode = aType === 'NONE' ? 'NONE' : `${aType}_${fid.replace(/[^A-Za-z0-9]/g, '_')}`;

      const record = {
        Func_ID: fid,
        Product: prod,
        Category_L: catL,
        Category_M: catM,
        RFP_Keywords: kw,
        Key_Message: keyMsg,
        Detail_Body: detailBody,
        Asset_Type: aType,
        Asset_Code: aCode,
        Valid_Until: '',
        Diagram_Guide: `${catM} 화면 또는 개념도 배치`,
        Cert_Ref: '',
        Title_Short: catM.slice(0, 25),
        Body_Short: makeShortBody(detailBody),
        Short_Status: '자동초안(검수 필요)',
        Reco_Layouts: 'BENTO-3-SPLIT, BENTO-6-GRID'
      };

      const fRes = await fetch('/api/db/func', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ record, sync_asset: true })
      });
      if (!fRes.ok) {
        const err = await fRes.json();
        throw new Error(`신규기능(${fid}) 저장 실패: ${err.detail || fRes.statusText}`);
      }
      funcSaved++;
      logMessage(`  ✓ [기능_DB 등록] ${fid} (${catM}) → 자산코드 ${aCode}`);
    }

    // 2단계: RFP_요구사항 일괄 반영
    if (rfpRows.length > 0) {
      const rfpTsv = rfpRows.map(row =>
        [0, 1, 2, 3, 4, 5].map(i => String(row[i] ?? '').replace(/[\r\n\t]+/g, ' ').trim()).join('\t')
      ).join('\n');

      const rRes = await fetch('/api/db/rfp/bulk-tsv', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tsv_text: rfpTsv, replace_all: replaceAll })
      });
      if (!rRes.ok) {
        const err = await rRes.json();
        throw new Error(`RFP_요구사항 반영 실패: ${err.detail || rRes.statusText}`);
      }
      logMessage(`  ✓ [RFP_요구사항 반영 완료] 총 ${rfpRows.length}건`);
    }

    // 3단계: 스토리보드_생성 일괄 반영 (신규기능이 이미 등록되었으므로 VLOOKUP 즉시 매칭됨)
    if (sbRows.length > 0) {
      const sbTsv = sbRows.map(row =>
        [0, 1, 2, 3, 4, 5, 6].map(i => String(row[i] ?? '').replace(/[\r\n\t]+/g, ' ').trim()).join('\t')
      ).join('\n');

      const sRes = await fetch('/api/db/storyboard/bulk-tsv', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tsv_text: sbTsv, replace_all: replaceAll })
      });
      if (!sRes.ok) {
        const err = await sRes.json();
        throw new Error(`스토리보드 반영 실패: ${err.detail || sRes.statusText}`);
      }
      logMessage(`  ✓ [스토리보드_생성 반영 완료] 총 ${sbRows.length}장`);
    }

    logMessage(`[전체 완료] 신규기능 ${funcSaved}건 · RFP ${rfpRows.length}건 · 스토리보드 ${sbRows.length}장이 마스터 엑셀에 완벽히 저장되었습니다!`);
    await loadDbTable('rfp');
    await loadDbTable('func');
    alert(`일괄 반영 완료!\n• 신규 기능: ${funcSaved}건\n• RFP 요구사항: ${rfpRows.length}건\n• 스토리보드: ${sbRows.length}장\n\n이제 [8. 제안서 자동 생성] 탭에서 바로 PPTX를 빌드하실 수 있습니다.`);
  } catch (err) {
    logMessage(`[일괄 반영 오류] ${err.message}`);
    alert(err.message);
  }
}

// --- 단건 이미지 뷰어 & 2번 플로우 ---
function findImageByAssetCode(code) {
  if (!code) return null;
  const target = code.trim().toLowerCase();
  return cachedAutoImages.find(f => f.name.replace(/\.[^/.]+$/, '').toLowerCase() === target) || null;
}

function renderSingleImageBox(boxId, imgItem, emptyHtml) {
  const box = document.getElementById(boxId);
  if (!box) return;
  if (!imgItem) {
    box.innerHTML = `<div class="preview-empty-msg">${emptyHtml}</div>`;
    return;
  }
  box.innerHTML = `
    <div class="preview-meta-bar">${imgItem.rel_path} (${imgItem.size_kb} KB)</div>
    <img src="${imgItem.preview_url}?t=${imgItem.mtime}" alt="${imgItem.name}" />
  `;
}

function searchSingleAssetPreview(mode) {
  const inputId = mode === 'diag' ? 'diagSingleSearchInput' : 'uiSingleSearchInput';
  const boxId = mode === 'diag' ? 'diagSinglePreviewBox' : 'uiSinglePreviewBox';
  const kw = (document.getElementById(inputId)?.value || '').trim().toLowerCase();

  if (!kw) {
    renderSingleImageBox(
      boxId,
      null,
      mode === 'diag'
        ? '평상시에는 비워 둡니다.<br/>검색창에 <strong>도식 코드</strong>를 입력하면 1장만 표시됩니다.'
        : '평상시에는 비워 둡니다.<br/>좌측에서 <strong>기능 ID를 클릭</strong>하거나 검색어를 입력하면 1장이 표시됩니다.'
    );
    return;
  }

  const pool = mode === 'diag' ? cachedAutoImages.filter(f => f.rel_path.toUpperCase().includes('DIAG')) : cachedAutoImages;
  const exact = pool.find(f => f.name.replace(/\.[^/.]+$/, '').toLowerCase() === kw);
  const match = exact || pool.find(f => f.rel_path.toLowerCase().includes(kw));

  if (!match) {
    renderSingleImageBox(boxId, null, `<strong>'${kw}'</strong>와 일치하는 이미지 파일이 없습니다.`);
  } else {
    renderSingleImageBox(boxId, match, '');
  }
}

async function loadUiAssetTab() {
  const [funcRes, imgRes] = await Promise.all([fetch('/api/db/func'), fetch('/api/files/auto_images')]);
  if (funcRes.ok) dbCache.func = (await funcRes.json()).rows;
  if (imgRes.ok) cachedAutoImages = (await imgRes.json()).files.filter(f => f.is_image);
  renderAssetFuncSelector();
  if (selectedAssetFuncId) selectFuncForAsset(selectedAssetFuncId);
}

function renderAssetFuncSelector() {
  const kw = (document.getElementById('assetFuncSearch')?.value || '').toLowerCase();
  const list = dbCache.func.filter(r =>
    [r.Func_ID, r.Category_L, r.Category_M, r.Key_Message, r.Asset_Code].join(' ').toLowerCase().includes(kw)
  );
  document.getElementById('assetFuncCount').innerText = list.length;

  document.getElementById('assetFuncTableBody').innerHTML = list.map(r => {
    const code = (r.Asset_Code || '').trim();
    const matchedImg = findImageByAssetCode(code);
    const activeCls = r.Func_ID === selectedAssetFuncId ? 'active-row' : '';

    let statusBadge = `<span class="status-wait">코드 미지정</span>`;
    if (code && matchedImg) statusBadge = `<span class="status-ok">보유 (${r.Asset_Type || 'IMG'})</span>`;
    else if (code && !matchedImg) statusBadge = `<span class="status-err">파일 없음</span>`;

    return `
      <tr class="${activeCls}" onclick="selectFuncForAsset('${r.Func_ID}')">
        <td><span class="code-badge">${r.Func_ID}</span></td>
        <td>
          <div style="font-size:11px; color:#777;">${r.Category_L} ${code ? `· <code>${code}</code>` : ''}</div>
          <strong style="font-size:12.5px;">${r.Category_M}</strong>
          <div style="font-size:11.5px; color:#555; margin-top:2px;">${r.Key_Message || ''}</div>
        </td>
        <td>${statusBadge}</td>
      </tr>`;
  }).join('');
}

function selectFuncForAsset(funcId) {
  const row = dbCache.func.find(r => r.Func_ID === funcId);
  if (!row) return;
  selectedAssetFuncId = funcId;
  renderAssetFuncSelector();

  const aType = (row.Asset_Type && row.Asset_Type !== 'NONE') ? row.Asset_Type : 'UI';
  const suggestedCode = (row.Asset_Code && row.Asset_Code !== 'NONE')
    ? row.Asset_Code
    : `${aType}_${row.Func_ID.replace(/-/g, '_')}`;

  document.getElementById('sfIdText').innerText = `[${row.Func_ID}] ${row.Category_L}`;
  document.getElementById('sfTypeText').innerText = `현재 코드: ${row.Asset_Code || '자동 추천됨'}`;
  document.getElementById('sfTitleText').innerText = row.Category_M;
  document.getElementById('sfDescText').innerText = row.Key_Message || row.Diagram_Guide || '';

  document.getElementById('assetUsedByInput').value = row.Func_ID;
  document.getElementById('assetCodeInput').value = suggestedCode;
  document.getElementById('assetTypeInput').value = ['UI', 'CERT', 'DIAG'].includes(aType) ? aType : 'UI';
  document.getElementById('assetValidInput').value = row.Valid_Until || '';

  const existingImg = findImageByAssetCode(row.Asset_Code);
  if (existingImg) {
    renderSingleImageBox('uiSinglePreviewBox', existingImg, '');
  } else {
    renderSingleImageBox('uiSinglePreviewBox', null, `선택한 <strong>${row.Func_ID}</strong> 기능에 등록된 이미지가 없습니다.`);
  }
}

async function handleUiAssetUpload(files) {
  if (!files?.length) return;
  const usedBy = document.getElementById('assetUsedByInput').value.trim();
  const assetCode = document.getElementById('assetCodeInput').value.trim();
  const assetType = document.getElementById('assetTypeInput').value;
  const validUntil = document.getElementById('assetValidInput').value.trim();

  if (!assetCode) return alert('좌측에서 기능 ID를 선택하거나 Asset_Code를 입력해 주세요.');

  const fd = new FormData();
  fd.append('file', files[0]);
  fd.append('asset_code', assetCode);
  fd.append('asset_type', assetType);
  fd.append('used_by', usedBy);
  fd.append('valid_until', validUntil);

  const res = await fetch('/api/upload/auto_images', { method: 'POST', body: fd });
  const out = await res.json();

  if (usedBy) {
    const targetFunc = dbCache.func.find(r => r.Func_ID === usedBy);
    if (targetFunc && (targetFunc.Asset_Code !== assetCode || targetFunc.Asset_Type !== assetType)) {
      const updatedRec = { ...targetFunc, Asset_Code: assetCode, Asset_Type: assetType };
      if (validUntil) updatedRec.Valid_Until = validUntil;
      await fetch('/api/db/func', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ record: updatedRec, sync_asset: false })
      });
    }
  }
  logMessage(`[자산 매핑 완료] ${usedBy || '단독'} → ${out.saved_to}`);
  await loadStatus();
  await loadUiAssetTab();
}

// --- 3번 도식 추출 ---
async function loadDiagramTab() {
  const srcRes = await fetch('/api/files/design_src?ext_filter=.pptx,.ppt&root_only=true');
  const srcData = await srcRes.json();
  const pptxOnly = srcData.files.filter(f => f.ext === '.pptx' || f.ext === '.ppt');
  if (pptxOnly.length) {
    const masterFile = pptxOnly.find(f => f.name.includes('마스터')) || pptxOnly[0];
    document.getElementById('masterDiagramDownloadBtn').href = masterFile.download_url;
  }
  document.getElementById('designSrcList').innerHTML = pptxOnly.length
    ? pptxOnly.map(f => `
      <div class="file-item">
        <div><strong>${f.name}</strong> <span style="color:#777;">(${f.size_kb} KB)</span></div>
        <a class="btn-outline" href="${f.download_url}" download>다운로드 ↓</a>
      </div>`).join('')
    : '<div class="file-item" style="color:#888;">보관된 .pptx 원본 파일이 없습니다.</div>';

  const imgRes = await fetch('/api/files/auto_images');
  cachedAutoImages = (await imgRes.json()).files.filter(f => f.is_image);
  searchSingleAssetPreview('diag');
}

async function handleDiagramUpload(files) {
  if (!files?.length) return;
  for (const file of files) {
    const fd = new FormData();
    fd.append('file', file);
    const res = await fetch('/api/upload/design_src', { method: 'POST', body: fd });
    const out = await res.json();
    logMessage(`[PPTX 원본 저장 완료] ${out.saved_to}`);
  }
  await loadStatus();
  await loadDiagramTab();
}

// --- 마스터 DB 조회/편집 공통 ---
async function loadDbTable(tableKey) {
  const res = await fetch(`/api/db/${tableKey}`);
  if (!res.ok) return;
  const data = await res.json();
  dbCache[tableKey] = data.rows;
  if (tableKey === 'func') renderFuncTable();
  if (tableKey === 'hr') renderHrTable();
  if (tableKey === 'ref') renderRefTable();
  if (tableKey === 'rfp') renderRfpTable();
  if (tableKey === 'storyboard') renderSbTable();
}

function renderFuncTable() {
  const kw = (document.getElementById('funcSearch')?.value || '').toLowerCase();
  const list = dbCache.func.filter(r =>
    [r.Func_ID, r.Category_L, r.Category_M, r.RFP_Keywords, r.Asset_Code].join(' ').toLowerCase().includes(kw)
  );
  document.getElementById('funcCount').innerText = list.length;
  document.getElementById('funcTableBody').innerHTML = list.map(r => `
    <tr onclick="selectFuncRow('${r.Func_ID}')">
      <td><span class="code-badge">${r.Func_ID}</span></td>
      <td><div style="font-size:11px;color:#666;">${r.Category_L}</div><strong>${r.Category_M}</strong></td>
      <td><span class="code-badge">${r.Asset_Type || '-'}</span><div style="font-size:11px;margin-top:2px;">${r.Asset_Code || ''}</div></td>
      <td style="font-size:11px;">${r.Short_Status || ''}</td>
    </tr>`).join('');
}
function selectFuncRow(id) {
  const r = dbCache.func.find(x => x.Func_ID === id);
  if (r) FUNC_FIELDS.forEach(f => { const el = document.getElementById(`f_${f}`); if (el) el.value = r[f] || ''; });
}
function resetFuncForm() {
  FUNC_FIELDS.forEach(f => { const el = document.getElementById(`f_${f}`); if (el) el.value = ''; });
  document.getElementById('f_Product').value = 'SecureGate V4.0';
  document.getElementById('f_Asset_Type').value = 'UI';
  document.getElementById('f_Short_Status').value = '검수완료';
  document.getElementById('f_Reco_Layouts').value = 'BENTO-3-SPLIT, BENTO-6-GRID';
  localAutoId('func');
}
function autoDraftBodyShort() {
  document.getElementById('f_Body_Short').value = makeShortBody(document.getElementById('f_Detail_Body').value);
}
async function saveFuncRecord() {
  const rec = {}; FUNC_FIELDS.forEach(f => rec[f] = document.getElementById(`f_${f}`)?.value || '');
  await submitDbUpsert('func', rec, document.getElementById('syncAssetCheck').checked);
}

// 4번 인력_DB 표 편집기
function renderHrTable() {
  const kw = (document.getElementById('hrSearch')?.value || '').toLowerCase();
  const list = dbCache.hr.filter(r =>
    [r.HR_ID, r.Person_Name, r.Role_Type, r.Grade, r.Cert_List, r.Department].join(' ').toLowerCase().includes(kw)
  );
  document.getElementById('hrCount').innerText = list.length;
  document.getElementById('hrTableBody').innerHTML = list.map(r => `
    <tr onclick="selectHrRow('${r.HR_ID}')">
      <td><span class="code-badge">${r.HR_ID}</span></td>
      <td><strong>${r.Person_Name || r.Role_Type}</strong> <span style="font-size:11px;color:#666;">${r.Position || '프로'}</span></td>
      <td><div>${r.Grade}</div><div style="font-size:11px;color:#666;">${r.Exp_Years}</div></td>
    </tr>`).join('');
}
function renderHrCareerRows(rawStr) {
  const tbody = document.getElementById('hrCareerEditBody');
  const lines = (rawStr || '').split('\n').map(l => l.trim()).filter(Boolean);
  tbody.innerHTML = '';
  if (!lines.length) { addHrCareerRow(); return; }
  lines.forEach(line => {
    const c = line.split('|').map(x => x.trim());
    addHrCareerRow(c[0] || '', c[1] || '', c[2] || '', c[3] || '', c[4] || '');
  });
}
function addHrCareerRow(pName = '', period = '', task = '망연계 구축', client = '', note = '구축') {
  const tbody = document.getElementById('hrCareerEditBody');
  const tr = document.createElement('tr');
  tr.innerHTML = `
    <td><input type="text" class="input-text hc-proj" value="${pName}" /></td>
    <td><input type="text" class="input-text hc-period" value="${period}" /></td>
    <td><input type="text" class="input-text hc-task" value="${task}" /></td>
    <td><input type="text" class="input-text hc-client" value="${client}" /></td>
    <td><input type="text" class="input-text hc-note" value="${note}" /></td>
    <td><button type="button" class="btn-danger" style="padding:3px 7px;" onclick="this.closest('tr').remove()">✕</button></td>
  `;
  tbody.appendChild(tr);
}
function clearHrCareerRows() {
  document.getElementById('hrCareerEditBody').innerHTML = '';
  addHrCareerRow('', '', '', '', '');
}
function selectHrRow(id) {
  const r = dbCache.hr.find(x => x.HR_ID === id);
  if (!r) return;
  HR_FIELDS.forEach(f => { const el = document.getElementById(`h_${f}`); if (el) el.value = r[f] || ''; });
  if (!document.getElementById('h_Position').value) document.getElementById('h_Position').value = '프로';
  renderHrCareerRows(r.Career_Table_Rows || '');
}
function resetHrForm() {
  HR_FIELDS.forEach(f => { const el = document.getElementById(`h_${f}`); if (el) el.value = ''; });
  document.getElementById('h_Affiliation').value = '㈜한싹';
  document.getElementById('h_Department').value = '보안기술지원부';
  document.getElementById('h_Position').value = '프로';
  document.getElementById('h_Mission').value = '시스템 구축';
  document.getElementById('h_Part_Period').value = '2개월';
  document.getElementById('h_Part_Rate').value = '100%';
  document.getElementById('h_Input_MM').value = '2 M/M';
  clearHrCareerRows();
  localAutoId('hr');
}
async function saveHrRecord() {
  const rec = {};
  HR_FIELDS.forEach(f => rec[f] = document.getElementById(`h_${f}`)?.value || '');
  if (!rec.Position) rec.Position = '프로';
  if (!rec.Role_Type && rec.Person_Name) rec.Role_Type = `${rec.Mission || '시스템 구축'} (${rec.Person_Name} ${rec.Position})`;
  const cRows = [];
  document.querySelectorAll('#hrCareerEditBody tr').forEach(tr => {
    const vals = [
      tr.querySelector('.hc-proj')?.value.trim() || '',
      tr.querySelector('.hc-period')?.value.trim() || '',
      tr.querySelector('.hc-task')?.value.trim() || '',
      tr.querySelector('.hc-client')?.value.trim() || '',
      tr.querySelector('.hc-note')?.value.trim() || ''
    ];
    if (vals.some(Boolean)) cRows.push(vals.join(' | '));
  });
  rec.Career_Table_Rows = cRows.join('\n');
  if (!rec.Core_Career && cRows.length) rec.Core_Career = cRows.slice(0, 3).map(l => `• ${l.replace(/\s*\|\s*/g, ' / ')}`).join('\n');
  await submitDbUpsert('hr', rec, false);
}

// 5번 실적_DB (다중 조건 필터링 + ⭐상단강조 핀 고정 + 첨부양식 엑셀(.xlsx) 즉시 추출)
let refSelectedSectors = new Set(['ALL']);
let refPinnedIds = []; // 클릭한 순서대로 엑셀 상단 노란 박스에 배치
let refLastFilteredList = [];

const REF_SUFFIX_NOISE = new Set(['구축', '유지보수', '납품', '개발', '구매', '고도화', '교체', '증설', '제안서 작성', '기술지원']);
const REF_BUNDLE_IDS = new Set([
  'REF-HMG-005', 'REF-FIN-001', 'REF-FIN-002', 'REF-FIN-004',
  'REF-FIN-005', 'REF-FIN-006', 'REF-FIN-007', 'REF-PUB-001', 'REF-GLB-001'
]);

function cleanRefClientName(raw) {
  return String(raw || '').trim().replace(/^[:\-\s]+/, '');
}

function cleanRefProjectName(raw, useSlashClean = true) {
  const s = String(raw || '').trim();
  if (!useSlashClean) return s.replace(/\s{2,}/g, ' ');
  const parts = s.split('/').map(p => p.trim());
  if (parts.length >= 3 && REF_SUFFIX_NOISE.has(parts[parts.length - 1])) {
    let mid = parts.slice(1, -1).join(' / ').trim();
    if (mid.startsWith('(') && !mid.includes(')')) mid = mid.slice(1).trim();
    return mid.replace(/\s{2,}/g, ' ');
  }
  if (parts.length === 2 && REF_SUFFIX_NOISE.has(parts[1])) {
    return parts[0].replace(/\s{2,}/g, ' ');
  }
  return s.replace(/\s{2,}/g, ' ');
}

function parseRefPeriodMeta(periodStr) {
  const s = String(periodStr || '').trim();
  const ymMatches = [...s.matchAll(/(20\d{2})[.\-/](\d{1,2})(?:[.\-/](\d{1,2}))?/g)];
  if (ymMatches.length > 0) {
    const first = ymMatches[0];
    const last = ymMatches[ymMatches.length - 1];
    const sy = parseInt(first[1], 10), sm = parseInt(first[2], 10);
    const ey = parseInt(last[1], 10), em = parseInt(last[2], 10);
    const fmtOne = m => m[3]
      ? `${m[1]}-${String(m[2]).padStart(2, '0')}-${String(m[3]).padStart(2, '0')}`
      : `${m[1]}-${String(m[2]).padStart(2, '0')}`;
    const norm = ymMatches.length === 1 ? fmtOne(first) : `${fmtOne(first)} ~ ${fmtOne(last)}`;
    const sortKey = `${String(ey).padStart(4, '0')}${String(em).padStart(2, '0')}${String(sy).padStart(4, '0')}${String(sm).padStart(2, '0')}`;
    return { startYear: sy, endYear: ey, sortKey, norm };
  }
  const yMatches = [...s.matchAll(/(20\d{2})/g)];
  if (yMatches.length > 0) {
    const sy = parseInt(yMatches[0][1], 10);
    const ey = parseInt(yMatches[yMatches.length - 1][1], 10);
    return { startYear: sy, endYear: ey, sortKey: `${ey}00${sy}00`, norm: s };
  }
  return { startYear: null, endYear: null, sortKey: '000000000000', norm: s || '-' };
}

function parseRefAmountKrw(scopeStr) {
  const m = String(scopeStr || '').match(/계약\s*규모\s*:\s*([\d,]+)\s*원/);
  return m ? parseInt(m[1].replace(/,/g, ''), 10) : 0;
}

function parseRefUserScale(row) {
  const scope = String(row.Scope_Detail || '');
  const mExplicit = scope.match(/도입\s*규모\s*:\s*([\d,]+)\s*(?:User|user|USER|유저|명)?/);
  if (mExplicit) return parseInt(mExplicit[1].replace(/,/g, ''), 10);

  const combined = `${row.Supplied_Product || ''} | ${scope} | ${row.Key_Message || ''} | ${row.Project_Name || ''}`;
  const mMan = combined.match(/([\d.]+)\s*만\s*(?:User|user|USER|유저|명)/);
  if (mMan) return Math.round(parseFloat(mMan[1]) * 10000);

  const mUser = combined.match(/([\d,]+)\s*(?:User|user|USER|유저)/);
  if (mUser) return parseInt(mUser[1].replace(/,/g, ''), 10);
  return null;
}

function mapRefProjectLabel(row) {
  const prod = String(row.Supplied_Product || '');
  const proj = String(row.Project_Name || '');
  if (/PassGuard/i.test(prod) || proj.includes('패스워드')) return '패스워드관리';
  if (/CDS/i.test(prod) || /CDS|단방향/i.test(proj)) return '망연계(CDS)';
  if (/SecureGate/i.test(prod) || /망연계|자료전송|자료연계/.test(proj)) return '망연계';
  return prod || '-';
}

function isRefBundleRow(row) {
  const rid = String(row.Ref_ID || '').trim();
  const client = String(row.Client_Name || '');
  const proj = String(row.Project_Name || '');
  if (REF_BUNDLE_IDS.has(rid)) return true;
  if ((client.match(/\//g) || []).length >= 2 || proj.includes('외 1,')) return true;
  return false;
}

function matchRefSectorSingle(row, secCode) {
  const rid = String(row.Ref_ID || '').toUpperCase();
  const sec = String(row.Sector || '');
  if (secCode === 'PUB') return rid.startsWith('REF-PUB') || sec.includes('공공') || sec.includes('중앙부처');
  if (secCode === 'FIN') return rid.startsWith('REF-FIN') || sec.includes('금융');
  if (secCode === 'DEF_MIL') return sec.includes('국방') || (rid.startsWith('REF-DEF') && !sec.includes('방산'));
  if (secCode === 'DEF_IND') return sec.includes('방산');
  if (secCode === 'ENT') return rid.startsWith('REF-ENT') || rid.startsWith('REF-HMG') || sec.includes('기업');
  if (secCode === 'MED') return rid.startsWith('REF-MED') || sec.includes('의료');
  if (secCode === 'EDU') return rid.startsWith('REF-EDU') || sec.includes('학교') || sec.includes('교육');
  if (secCode === 'GLB') return rid.startsWith('REF-GLB') || sec.includes('해외') || sec.includes('글로벌');
  return true;
}

function populateRefRegionDropdown() {
  const sel = document.getElementById('refFilterRegion');
  if (!sel) return;
  const prev = sel.value || 'ALL';
  const regions = new Set();
  dbCache.ref.forEach(r => {
    const parts = String(r.Sector || '').split('/');
    if (parts.length >= 2) {
      const reg = parts[1].trim();
      if (reg && !reg.includes('(') && reg.length <= 8) regions.add(reg);
    }
  });
  const sorted = Array.from(regions).sort((a, b) => a.localeCompare(b, 'ko'));
  sel.innerHTML = `<option value="ALL">전국 (전체 지역)</option>` +
    sorted.map(reg => `<option value="${reg}">${reg}</option>`).join('');
  if (sorted.includes(prev)) sel.value = prev;
}

function toggleRefSectorChip(secCode) {
  if (secCode === 'ALL') {
    refSelectedSectors = new Set(['ALL']);
  } else {
    refSelectedSectors.delete('ALL');
    if (refSelectedSectors.has(secCode)) refSelectedSectors.delete(secCode);
    else refSelectedSectors.add(secCode);
    if (refSelectedSectors.size === 0) refSelectedSectors.add('ALL');
  }
  document.querySelectorAll('#refSectorChipGroup .ref-sec-chip').forEach(btn => {
    btn.classList.toggle('active', refSelectedSectors.has(btn.dataset.sec));
  });
  renderRefTable();
}

function onRefPeriodPresetChange() {
  const preset = document.getElementById('refFilterPeriodPreset')?.value || 'ALL';
  const yFrom = document.getElementById('refYearFrom');
  const yTo = document.getElementById('refYearTo');
  const curYear = new Date().getFullYear();

  if (preset === 'CUSTOM') {
    if (yFrom) { yFrom.style.display = 'block'; if (!yFrom.value) yFrom.value = curYear - 2; }
    if (yTo) { yTo.style.display = 'block'; if (!yTo.value) yTo.value = curYear; }
  } else {
    if (yFrom) yFrom.style.display = 'none';
    if (yTo) yTo.style.display = 'none';
  }
  renderRefTable();
}

function resetRefFilters() {
  refSelectedSectors = new Set(['ALL']);
  document.querySelectorAll('#refSectorChipGroup .ref-sec-chip').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.sec === 'ALL');
  });
  const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
  setVal('refFilterProduct', 'ALL');
  setVal('refFilterPeriodPreset', 'ALL');
  setVal('refFilterRegion', 'ALL');
  setVal('refFilterMinAmt', '0');
  setVal('refSearch', '');
  setVal('refSortMode', 'period_desc');
  const yFrom = document.getElementById('refYearFrom');
  const yTo = document.getElementById('refYearTo');
  if (yFrom) yFrom.style.display = 'none';
  if (yTo) yTo.style.display = 'none';
  const chkBundle = document.getElementById('refOptExcludeBundle');
  const chkMaint = document.getElementById('refOptExcludeMaint');
  const chkSlash = document.getElementById('refOptCleanSlash');
  if (chkBundle) chkBundle.checked = true;
  if (chkMaint) chkMaint.checked = false;
  if (chkSlash) chkSlash.checked = true;
  renderRefTable();
}

function togglePinRef(refId, ev) {
  if (ev) ev.stopPropagation();
  const idx = refPinnedIds.indexOf(refId);
  if (idx >= 0) refPinnedIds.splice(idx, 1);
  else refPinnedIds.push(refId);
  renderRefTable();
}

function clearPinnedRefs() {
  refPinnedIds = [];
  renderRefTable();
}

function formatAmountShort(krw) {
  if (!krw || krw <= 0) return '';
  if (krw >= 100000000) return `${(krw / 100000000).toFixed(1).replace(/\.0$/, '')}억`;
  return `${Math.round(krw / 10000).toLocaleString()}만`;
}

function getFilteredAndSortedRefs() {
  const prodFilter = document.getElementById('refFilterProduct')?.value || 'ALL';
  const periodPreset = document.getElementById('refFilterPeriodPreset')?.value || 'ALL';
  const regionFilter = document.getElementById('refFilterRegion')?.value || 'ALL';
  const minAmt = parseInt(document.getElementById('refFilterMinAmt')?.value || '0', 10);
  const rawKw = (document.getElementById('refSearch')?.value || '').trim().toLowerCase();
  const kwTokens = rawKw ? rawKw.split(',').map(s => s.trim()).filter(Boolean) : [];
  const exclBundle = document.getElementById('refOptExcludeBundle')?.checked !== false;
  const exclMaint = document.getElementById('refOptExcludeMaint')?.checked === true;
  const cleanSlash = document.getElementById('refOptCleanSlash')?.checked !== false;
  const sortMode = document.getElementById('refSortMode')?.value || 'period_desc';

  const curYear = new Date().getFullYear();
  let minYear = null, maxYear = null;
  if (periodPreset === 'CUSTOM') {
    minYear = parseInt(document.getElementById('refYearFrom')?.value || '0', 10) || null;
    maxYear = parseInt(document.getElementById('refYearTo')?.value || '9999', 10) || null;
  } else if (periodPreset !== 'ALL') {
    const nYears = parseInt(periodPreset, 10);
    // 예: 2026년 기준 '최근 3년' = 2024 ~ 2026 (진행 중 사업 포함)
    minYear = curYear - nYears + 1;
    maxYear = curYear + 1;
  }

  const enriched = dbCache.ref.map(r => {
    const pMeta = parseRefPeriodMeta(r.Period);
    const amt = parseRefAmountKrw(r.Scope_Detail);
    const userCnt = parseRefUserScale(r);
    const projLabel = mapRefProjectLabel(r);
    const cleanClient = cleanRefClientName(r.Client_Name);
    const cleanProj = cleanRefProjectName(r.Project_Name, cleanSlash);
    return {
      raw: r,
      Ref_ID: r.Ref_ID,
      Sector: r.Sector || '',
      cleanClient,
      cleanProj,
      projLabel,
      periodNorm: pMeta.norm,
      startYear: pMeta.startYear,
      endYear: pMeta.endYear,
      sortKey: pMeta.sortKey,
      amt,
      userCnt,
      Cert_Status: r.Cert_Status || '',
      isBundle: isRefBundleRow(r)
    };
  });

  const filtered = enriched.filter(item => {
    // 핀 고정된 항목이라도 현재 필터 조건을 보고 싶을 수 있으나, 직관성을 위해 조건 필터 그대로 수행
    if (exclBundle && item.isBundle) return false;

    if (!refSelectedSectors.has('ALL')) {
      let secMatched = false;
      for (const sc of refSelectedSectors) {
        if (matchRefSectorSingle(item.raw, sc)) { secMatched = true; break; }
      }
      if (!secMatched) return false;
    }

    if (prodFilter === '망연계' && !item.projLabel.startsWith('망연계')) return false;
    if (prodFilter === '망연계_일반' && item.projLabel !== '망연계') return false;
    if (prodFilter === 'CDS' && item.projLabel !== '망연계(CDS)') return false;
    if (prodFilter === '패스워드관리' && item.projLabel !== '패스워드관리') return false;

    if (minYear !== null && (!item.endYear || item.endYear < minYear)) return false;
    if (maxYear !== null && (!item.endYear || item.endYear > maxYear)) return false;

    if (regionFilter !== 'ALL' && !item.Sector.includes(regionFilter)) return false;
    if (minAmt > 0 && item.amt < minAmt) return false;

    if (exclMaint) {
      const pTxt = `${item.raw.Project_Name || ''}`;
      if (/유지보수|기술지원|단건퍼콜|메모리 교체|라이선스 추가|라이선스 증설|제안서 작성/.test(pTxt)) return false;
    }

    if (kwTokens.length > 0) {
      const hay = [item.Ref_ID, item.Sector, item.cleanClient, item.raw.Project_Name, item.raw.Supplied_Product, item.raw.Key_Message]
        .join(' ').toLowerCase();
      const anyHit = kwTokens.some(tk => hay.includes(tk));
      if (!anyHit) return false;
    }

    return true;
  });

  const compareFn = (a, b) => {
    if (sortMode === 'amt_desc') return (b.amt - a.amt) || b.sortKey.localeCompare(a.sortKey);
    if (sortMode === 'client_asc') return a.cleanClient.localeCompare(b.cleanClient, 'ko') || b.sortKey.localeCompare(a.sortKey);
    return b.sortKey.localeCompare(a.sortKey) || (b.amt - a.amt);
  };

  // 핀 고정 항목을 최상단에 클릭 순서대로 배치하고 나머지는 정렬 기준 적용
  const pinSet = new Set(refPinnedIds);
  const pinnedItems = refPinnedIds
    .map(pid => filtered.find(x => x.Ref_ID === pid))
    .filter(Boolean);
  const restItems = filtered.filter(x => !pinSet.has(x.Ref_ID)).sort(compareFn);

  return [...pinnedItems, ...restItems];
}

function renderRefTable() {
  const regionSel = document.getElementById('refFilterRegion');
  if (regionSel && regionSel.options.length <= 1 && dbCache.ref.length > 0) {
    populateRefRegionDropdown();
  }

  const list = getFilteredAndSortedRefs();
  refLastFilteredList = list;

  const cntEl = document.getElementById('refCount');
  if (cntEl) cntEl.innerText = list.length > 250 ? `${list.length} (상위 250건 표시 · 엑셀은 전체 출력)` : list.length;

  const btnCntEl = document.getElementById('refExportBtnCount');
  if (btnCntEl) btnCntEl.innerText = list.length;

  const pinCntEl = document.getElementById('refPinnedCount');
  if (pinCntEl) pinCntEl.innerText = refPinnedIds.length;

  const pinSet = new Set(refPinnedIds);
  const tbody = document.getElementById('refTableBody');
  if (!tbody) return;

  if (!list.length) {
    tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; padding:32px; color:#8B95A1;">조건에 일치하는 사업 실적이 없습니다. 필터 조건을 조정해 보세요.</td></tr>`;
    return;
  }

  tbody.innerHTML = list.slice(0, 250).map(item => {
    const isPinned = pinSet.has(item.Ref_ID);
    const scaleBadge = item.userCnt
      ? `<span class="status-ok">${item.userCnt.toLocaleString()} User</span>`
      : (item.amt > 0 ? `<span class="status-wait">${formatAmountShort(item.amt)}</span>` : '');

    return `
      <tr class="${isPinned ? 'ref-pinned-row' : ''}" onclick="selectRefRow('${item.Ref_ID}')">
        <td style="text-align:center;" onclick="togglePinRef('${item.Ref_ID}', event)">
          <button type="button" class="ref-pin-btn ${isPinned ? 'pinned' : ''}" title="클릭 시 엑셀 최상단 노란색 강조 박스에 고정">${isPinned ? '★' : '☆'}</button>
        </td>
        <td>
          <span class="code-badge">${item.Ref_ID}</span>
          <div style="font-size:10.5px; color:#8B95A1; margin-top:3px;">${item.projLabel}</div>
        </td>
        <td>
          <div style="font-size:11px;color:#666;">${item.Sector}</div>
          <strong>${item.cleanClient}</strong>
        </td>
        <td>
          <div style="font-weight:600;">${item.cleanProj}</div>
          <div style="font-size:11px;color:#666; margin-top:2px;">${item.periodNorm}</div>
        </td>
        <td style="font-size:11px;">
          ${scaleBadge}
          <div style="font-size:10.5px; color:#666; margin-top:3px;">${item.Cert_Status}</div>
        </td>
      </tr>`;
  }).join('');
}

function selectRefRow(id) {
  const r = dbCache.ref.find(x => x.Ref_ID === id);
  if (!r) return;
  REF_FIELDS.forEach(f => {
    const el = document.getElementById(`r_${f}`);
    if (el) el.value = r[f] || '';
  });
  const userHelper = document.getElementById('r_User_Scale_Helper');
  if (userHelper) {
    const u = parseRefUserScale(r);
    userHelper.value = u ? String(u) : '';
  }
}

function resetRefForm() {
  REF_FIELDS.forEach(f => { const el = document.getElementById(`r_${f}`); if (el) el.value = ''; });
  document.getElementById('r_Sector').value = '공공/서울특별시';
  document.getElementById('r_Supplied_Product').value = 'SecureGate V4.0';
  document.getElementById('r_Cert_Status').value = '발급가능 (실적보유)';
  const userHelper = document.getElementById('r_User_Scale_Helper');
  if (userHelper) userHelper.value = '';
  localAutoId('ref');
}

async function saveRefRecord() {
  const rec = {};
  REF_FIELDS.forEach(f => rec[f] = document.getElementById(`r_${f}`)?.value || '');
  const userVal = (document.getElementById('r_User_Scale_Helper')?.value || '').trim();
  let scope = String(rec.Scope_Detail || '').replace(/^•?\s*도입\s*규모\s*:.*$/gm, '').trim();
  if (userVal && !isNaN(Number(userVal)) && Number(userVal) > 0) {
    const uFmt = Number(userVal).toLocaleString();
    scope = `• 도입 규모: ${uFmt} User` + (scope ? `\n${scope}` : '');
  }
  rec.Scope_Detail = scope;
  const scopeEl = document.getElementById('r_Scope_Detail');
  if (scopeEl) scopeEl.value = scope;
  await submitDbUpsert('ref', rec, false);
}

async function exportFilteredRefsToExcel() {
  const list = getFilteredAndSortedRefs();
  if (!list.length) {
    alert('추출할 실적 데이터가 없습니다. 필터 조건을 확인해 주세요.');
    return;
  }

  const scaleMode = document.getElementById('refScaleColMode')?.value || 'user';
  const defaultHi = parseInt(document.getElementById('refHighlightMode')?.value || '3', 10);
  const pinnedInListCnt = list.filter(x => refPinnedIds.includes(x.Ref_ID)).length;
  const hiCount = pinnedInListCnt > 0 ? pinnedInListCnt : Math.min(defaultHi, list.length);

  const col6Title = scaleMode === 'amount' ? '계약규모 (원)' : '규모 (User)';
  const headers = ['No.', '고객사', '프로젝트 명', '프로젝트', '수행기간', col6Title];

  const secTag = refSelectedSectors.has('ALL') ? '전체분야' : Array.from(refSelectedSectors).join('_');
  const prodTag = document.getElementById('refFilterProduct')?.value || 'ALL';
  const perPreset = document.getElementById('refFilterPeriodPreset')?.value || 'ALL';
  const perTag = perPreset === 'ALL' ? '전체기간' : (perPreset === 'CUSTOM' ? '지정기간' : `최근${perPreset}년`);
  const dateStr = new Date().toISOString().slice(0, 10);
  const fileName = `레퍼런스_추출_${secTag}_${prodTag === 'ALL' ? '전제품' : prodTag}_${perTag}_${dateStr}.xlsx`;

  // 1순위: ExcelJS가 로드되어 있으면 첨부 이미지와 100% 동일한 셀 서식·노란 강조박스·테두리 적용
  if (typeof ExcelJS !== 'undefined') {
    const wb = new ExcelJS.Workbook();
    const ws = wb.addWorksheet('레퍼런스_추출결과', {
      views: [{ state: 'frozen', ySplit: 2, showGridLines: true }]
    });

    ws.columns = [
      { key: 'no', width: 8 },
      { key: 'client', width: 26 },
      { key: 'projName', width: 48 },
      { key: 'projType', width: 16 },
      { key: 'period', width: 25 },
      { key: 'scale', width: 18 }
    ];

    ws.getRow(1).height = 12;
    const hRow = ws.getRow(2);
    hRow.values = headers;
    hRow.height = 28;

    const thinGray = { style: 'thin', color: { argb: 'FFBFBFBF' } };
    const medOlive = { style: 'medium', color: { argb: 'FF7F6000' } };

    for (let c = 1; c <= 6; c++) {
      const cell = hRow.getCell(c);
      cell.font = { name: '맑은 고딕', size: 11, bold: true, color: { argb: 'FF000000' } };
      cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFFFF2CC' } };
      cell.alignment = { horizontal: 'center', vertical: 'middle' };
      cell.border = { top: thinGray, bottom: thinGray, left: thinGray, right: thinGray };
    }

    list.forEach((item, idx) => {
      const rNum = idx + 3;
      const isHi = idx < hiCount;
      const scaleVal = scaleMode === 'amount'
        ? (item.amt > 0 ? item.amt : '-')
        : (item.userCnt && item.userCnt > 0 ? item.userCnt : '-');

      const row = ws.getRow(rNum);
      row.values = [idx + 1, item.cleanClient, item.cleanProj, item.projLabel, item.periodNorm, scaleVal];
      row.height = 24;

      for (let c = 1; c <= 6; c++) {
        const cell = row.getCell(c);
        cell.alignment = { horizontal: 'center', vertical: 'middle' };
        if (c === 6 && typeof scaleVal === 'number') {
          cell.numFmt = '#,##0';
        }
        if (c === 1) {
          cell.fill = { type: 'pattern', pattern: 'solid', fgColor: { argb: 'FFD9D9D9' } };
          cell.font = { name: '맑은 고딕', size: 10, bold: isHi, color: { argb: 'FF000000' } };
        } else {
          cell.fill = {
            type: 'pattern',
            pattern: 'solid',
            fgColor: { argb: isHi ? 'FFFFE699' : 'FFFFFFFF' }
          };
          cell.font = { name: '맑은 고딕', size: 10, bold: isHi, color: { argb: 'FF000000' } };
        }

        cell.border = {
          top: (isHi && idx === 0) ? medOlive : thinGray,
          bottom: (isHi && idx === hiCount - 1) ? medOlive : thinGray,
          left: (isHi && c === 1) ? medOlive : thinGray,
          right: (isHi && c === 6) ? medOlive : thinGray
        };
      }
    });

    const buffer = await wb.xlsx.writeBuffer();
    const blob = new Blob([buffer], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = fileName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    logMessage(`[레퍼런스 엑셀 추출 완료] ${fileName} (총 ${list.length}건 / 상단 강조 ${hiCount}건)`);
    return;
  }

  // 2순위 폴백: 오프라인 환경에서 ExcelJS 미로드 시 기존 SheetJS(XLSX)로 즉시 저장
  if (typeof XLSX !== 'undefined') {
    const aoa = [
      headers,
      ...list.map((item, idx) => [
        idx + 1,
        item.cleanClient,
        item.cleanProj,
        item.projLabel,
        item.periodNorm,
        scaleMode === 'amount' ? (item.amt || '-') : (item.userCnt || '-')
      ])
    ];
    const wb = XLSX.utils.book_new();
    const ws = XLSX.utils.aoa_to_sheet(aoa);
    ws['!cols'] = [{ wch: 7 }, { wch: 24 }, { wch: 46 }, { wch: 15 }, { wch: 24 }, { wch: 16 }];
    XLSX.utils.book_append_sheet(wb, ws, '레퍼런스_추출결과');
    XLSX.writeFile(wb, fileName);
    logMessage(`[레퍼런스 엑셀 추출 완료 (기본모드)] ${fileName} (총 ${list.length}건)`);
  }
}

// 6번 RFP_요구사항 & 프롬프트 복사
function copySamplePrompt() {
  navigator.clipboard.writeText(document.getElementById('sampleAiPromptText').innerText);
  logMessage('[복사 완료] 단일 엑셀 출력 지시 프롬프트가 클립보드에 복사되었습니다.');
}
function renderRfpTable() {
  document.getElementById('rfpCount').innerText = dbCache.rfp.length;
  document.getElementById('rfpTableBody').innerHTML = dbCache.rfp.map(r => `
    <tr onclick="selectRfpRow('${r.Req_ID}')">
      <td><span class="code-badge">${r.Req_ID}</span></td>
      <td><div style="font-size:11px;color:#666;">${r.Category}</div><strong>${r.Req_Name}</strong></td>
      <td>${r.Compliance || '수용'}</td>
    </tr>`).join('');
}
function selectRfpRow(id) {
  const r = dbCache.rfp.find(x => x.Req_ID === id);
  if (r) RFP_FIELDS.forEach(f => { const el = document.getElementById(`q_${f}`); if (el) el.value = r[f] || ''; });
}
function resetRfpForm() {
  RFP_FIELDS.forEach(f => { const el = document.getElementById(`q_${f}`); if (el) el.value = ''; });
  document.getElementById('q_Compliance').value = '수용';
}
async function saveRfpRecord() {
  const rec = {}; RFP_FIELDS.forEach(f => rec[f] = document.getElementById(`q_${f}`)?.value || '');
  await submitDbUpsert('rfp', rec, false);
}

// 7번 제안서 빌드
async function loadBuildTab() {
  const cfgRes = await fetch('/api/config');
  if (cfgRes.ok) {
    const data = await cfgRes.json();
    CFG_KEYS.forEach(k => {
      const el = document.getElementById(`cfg_${k}`);
      if (el && data.config[k] !== undefined) el.value = data.config[k];
    });
  }
  await loadDbTable('storyboard');
  const outRes = await fetch('/api/files/output');
  const outData = await outRes.json();
  const pptxOnly = outData.files.filter(f => f.ext === '.pptx');
  document.getElementById('buildOutputList').innerHTML = pptxOnly.length
    ? pptxOnly.map(f => `
      <div class="file-item">
        <div><strong>${f.name}</strong> <span style="color:#777;">(${f.size_kb} KB)</span></div>
        <a class="btn-outline" href="${f.download_url}" download>PPTX 다운로드 ↓</a>
      </div>`).join('')
    : '<div class="file-item" style="color:#888;">생성된 제안서(.pptx)가 없습니다.</div>';
}

async function saveProjectConfig() {
  const config = {};
  CFG_KEYS.forEach(k => config[k] = document.getElementById(`cfg_${k}`)?.value || '');
  const res = await fetch('/api/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ config })
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '설정 저장 실패');
  logMessage('[설정 저장 완료] [사업_기본설정] C5:C14 반영됨');
  return true;
}

async function saveAndBuildProposal() {
  const ok = await saveProjectConfig();
  if (ok) await runScript('generate', 'build_proposal.py');
}

function renderSbTable() {
  document.getElementById('sbCount').innerText = dbCache.storyboard.length;
  document.getElementById('sbTableBody').innerHTML = dbCache.storyboard.map(r => {
    const st = r.Precheck_Status || '';
    const badgeClass = st.startsWith('오류') ? 'status-err' : 'status-ok';
    return `
      <tr onclick="selectSbRow('${r.Slide_No}')">
        <td><span class="code-badge">${r.Slide_No}</span></td>
        <td><div style="font-size:11px;color:#666;">${r.Section_Path}</div><strong>${r.Slide_Title}</strong></td>
        <td><span class="code-badge">${r.Layout_Code}</span><div style="font-size:11px;margin-top:2px;">${r.Mapped_IDs || '-'}</div></td>
        <td>${st ? `<span class="${badgeClass}">${st}</span>` : '-'}</td>
      </tr>`;
  }).join('');
}
function selectSbRow(slideNo) {
  const r = dbCache.storyboard.find(x => x.Slide_No === slideNo);
  if (r) SB_EDIT_FIELDS.forEach(f => { const el = document.getElementById(`s_${f}`); if (el) el.value = r[f] || ''; });
}
function resetSbForm() {
  SB_EDIT_FIELDS.forEach(f => { const el = document.getElementById(`s_${f}`); if (el) el.value = ''; });
  document.getElementById('s_Layout_Code').value = 'BENTO-3-SPLIT';
}
async function saveSbRecord() {
  const rec = {}; SB_EDIT_FIELDS.forEach(f => rec[f] = document.getElementById(`s_${f}`)?.value || '');
  await submitDbUpsert('storyboard', rec, false);
}

// 8번 최종검사
async function loadFinalCheckTab() {
  const res = await fetch('/api/files/output');
  const data = await res.json();
  const pptxFiles = data.files.filter(f => f.ext === '.pptx');
  document.getElementById('finalCheckTarget').innerHTML =
    `<option value="">최신 생성 PPTX 자동 선택</option>` +
    pptxFiles.map(f => `<option value="${f.rel_path}">${f.name}</option>`).join('');

  document.getElementById('finalCheckFileList').innerHTML = data.files.length
    ? data.files.map(f => `
      <div class="file-item">
        <div><span class="code-badge">${f.ext.replace('.', '').toUpperCase()}</span> <strong>${f.name}</strong> <span style="color:#777;">(${f.size_kb} KB)</span></div>
        <a class="btn-outline" href="${f.download_url}" download>다운로드 ↓</a>
      </div>`).join('')
    : '<div class="file-item" style="color:#888;">Output 폴더에 파일이 없습니다.</div>';
}

async function runFinalCheckSelected() {
  const target = document.getElementById('finalCheckTarget').value;
  await runScript('validate', 'check_final.py', target ? [target] : null);
}

async function uploadManualPptForCheck(files) {
  if (!files?.length) return;
  const fd = new FormData();
  fd.append('file', files[0]);
  const res = await fetch('/api/upload/output', { method: 'POST', body: fd });
  const out = await res.json();
  logMessage(`[최종검사용 PPTX 등록] ${out.filename} → 무결성 검사를 시작합니다.`);
  await loadFinalCheckTab();
  await runScript('validate', 'check_final.py', [out.filename]);
}

async function submitDbUpsert(tableKey, record, syncAsset) {
  const res = await fetch(`/api/db/${tableKey}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ record, sync_asset: syncAsset })
  });
  const out = await res.json();
  if (!res.ok) {
    alert(out.detail || '저장 오류');
    logMessage(`[저장 실패] ${out.detail}`);
    return;
  }
  logMessage(`[DB 저장 완료] [${out.sheet}] ${out.pk} (${out.mode === 'inserted' ? '신규 등록' : '수정'})`);
  if (Array.isArray(out.warnings) && out.warnings.length) {
    out.warnings.forEach(w => logMessage(`  [검증 경고] ${w}`));
  }
  await loadDbTable(tableKey);
}

async function deleteDbRecord(tableKey, inputId) {
  const pk = document.getElementById(inputId)?.value.trim();
  if (!pk) return alert('삭제할 항목을 먼저 선택해 주세요.');
  if (!confirm(`[${pk}] 항목을 삭제하시겠습니까?`)) return;

  const res = await fetch(`/api/db/${tableKey}/${encodeURIComponent(pk)}`, { method: 'DELETE' });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '삭제 실패');
  logMessage(`[DB 삭제 완료] [${out.sheet}] ${out.pk}`);
  await loadDbTable(tableKey);
}

function bindDropZone(zoneId, cb) {
  const z = document.getElementById(zoneId);
  if (!z) return;
  z.addEventListener('dragover', e => { e.preventDefault(); z.classList.add('dragover'); });
  z.addEventListener('dragleave', () => z.classList.remove('dragover'));
  z.addEventListener('drop', e => { e.preventDefault(); z.classList.remove('dragover'); if (e.dataTransfer.files.length) cb(e.dataTransfer.files); });
}

document.querySelectorAll('.nav-item').forEach(item => {
  item.addEventListener('click', () => {
    document.querySelectorAll('.nav-item').forEach(i => i.classList.remove('active'));
    item.classList.add('active');
    const tabKey = item.dataset.tab;
    document.getElementById('currentTabTitle').innerText = item.querySelector('span').innerText;

    document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
    const pane = document.getElementById(`tab-${tabKey}`);
    if (pane) {
      pane.classList.add('active');
      if (tabKey === 'main') loadStatus();
      if (tabKey === 'feature_db') loadDbTable('func');
      if (tabKey === 'ui_asset') loadUiAssetTab();
      if (tabKey === 'diagram') loadDiagramTab();
      if (tabKey === 'hr_db') loadDbTable('hr').then(() => localAutoId('hr'));
      if (tabKey === 'ref_db') loadDbTable('ref').then(() => localAutoId('ref', true));
      if (tabKey === 'rfi_review') loadDbTable('func').then(() => { if (typeof syncRfiFuncDbPool === 'function') syncRfiFuncDbPool(); });
      if (tabKey === 'rfp_ai') loadDbTable('rfp');
      if (tabKey === 'build_ppt') loadBuildTab();
      if (tabKey === 'final_check') loadFinalCheckTab();
      if (tabKey === 'compliance_db') loadComplianceTab();
    }
  });
});

bindDropZone('diagramDropZone', handleDiagramUpload);
bindDropZone('uiDropZone', handleUiAssetUpload);
bindDropZone('aiResultExcelDropZone', handleAiResultExcelUpload);
bindDropZone('finalCheckDropZone', uploadManualPptForCheck);
loadStatus();

// =========================================================================
// [10번 탭] 보안 컴플라이언스 DB 초고속 컨트롤러 (v0.2 - 1만~5만건 무렉 페이징 & O(1) 단건 로드)
// =========================================================================
let compMeta = { domains: [], product_tags: [], total_count: 0, direct_count: 0, similar_count: 0 };
let compActiveDomains = new Set();
let compActiveProducts = new Set();
let compItems = [];          // 현재 페이지 경량 항목들 (최대 50~200건만 유지하여 DOM 부하 원천 차단)
let compTotalMatched = 0;    // 검색 조건에 매칭된 전체 건수
let compPageOffset = 0;      // 현재 페이지 시작 오프셋
let compPageLimit = 100;     // 페이지당 표시 건수
let compCheckedIds = new Set();
let compSelectedItem = null; // 우측 뷰어에 로드된 단건 전체 데이터 (원문 포함)
let compSelectedId = '';
let compIsEditing = false;
let compSearchTimer = null;
let compSearchAbort = null;

function escCompHtml(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

async function loadComplianceTab() {
  try {
    const res = await fetch('/api/compliance/meta');
    if (!res.ok) throw new Error('컴플라이언스 API 응답 오류 (' + res.status + ')');
    compMeta = await res.json();

    const totalEl = document.getElementById('compTotalStat');
    const brkEl = document.getElementById('compBreakdownStat');
    if (totalEl) totalEl.innerText = Number(compMeta.total_count ?? 0).toLocaleString();
    if (brkEl) {
      brkEl.innerText = `직접근거 ${Number(compMeta.direct_count ?? 0).toLocaleString()} · (유사) ${Number(compMeta.similar_count ?? 0).toLocaleString()}`;
    }

    renderCompFilterChips();
    populateCompDomainSelect();
    await runCompSearch(true);
  } catch (err) {
    logMessage(`[컴플라이언스 DB 로드 실패] ${err.message}`);
    const tbody = document.getElementById('compTableBody');
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="4" style="text-align:center; padding:28px; color:#E03131;">백엔드 /api/compliance 연결 실패: app.py가 최신 통합본(v0.3)으로 교체되었고 서버가 재시작되었는지 확인해 주세요.</td></tr>`;
    }
  }
}

function populateCompDomainSelect() {
  const sel = document.getElementById('ce_domain');
  if (!sel) return;
  sel.innerHTML = (compMeta.domains || []).map(d => `<option value="${escCompHtml(d)}">${escCompHtml(d)}</option>`).join('');
}

function renderCompFilterChips() {
  const domBox = document.getElementById('compDomainChips');
  if (domBox) {
    domBox.innerHTML = '<span class="comp-chip-lbl">분야별</span>';
    (compMeta.domains || []).forEach(dom => {
      const span = document.createElement('span');
      span.className = 'comp-chip' + (compActiveDomains.has(dom) ? ' active' : '');
      span.innerText = dom;
      span.onclick = () => {
        compActiveDomains.has(dom) ? compActiveDomains.delete(dom) : compActiveDomains.add(dom);
        compPageOffset = 0;
        renderCompFilterChips();
        runCompSearch(true);
      };
      domBox.appendChild(span);
    });
  }

  const prodBox = document.getElementById('compProductChips');
  if (prodBox) {
    prodBox.innerHTML = '<span class="comp-chip-lbl">제품군</span>';
    (compMeta.product_tags || []).forEach(pt => {
      const span = document.createElement('span');
      span.className = 'comp-chip' + (compActiveProducts.has(pt) ? ' active' : '');
      span.innerText = pt;
      span.onclick = () => {
        compActiveProducts.has(pt) ? compActiveProducts.delete(pt) : compActiveProducts.add(pt);
        compPageOffset = 0;
        renderCompFilterChips();
        runCompSearch(true);
      };
      prodBox.appendChild(span);
    });
  }
}

function debouncedCompSearch() {
  clearTimeout(compSearchTimer);
  compSearchTimer = setTimeout(() => {
    compPageOffset = 0;
    runCompSearch(true);
  }, 200);
}

function resetCompFilters() {
  const inp = document.getElementById('compSearchInput');
  const chk = document.getElementById('compIncludeSimilarChk');
  if (inp) inp.value = '';
  if (chk) chk.checked = true;
  compActiveDomains.clear();
  compActiveProducts.clear();
  compPageOffset = 0;
  renderCompFilterChips();
  runCompSearch(true);
}

function changeCompPageSize(val) {
  compPageLimit = parseInt(val, 10) || 100;
  compPageOffset = 0;
  runCompSearch(true);
}

function moveCompPage(delta) {
  const nextOffset = compPageOffset + (delta * compPageLimit);
  if (nextOffset < 0 || nextOffset >= compTotalMatched) return;
  compPageOffset = nextOffset;
  runCompSearch(false);
  const wrap = document.getElementById('compTableScrollWrap');
  if (wrap) wrap.scrollTop = 0;
}

async function runCompSearch(resetSelection = false) {
  if (compSearchAbort) compSearchAbort.abort();
  compSearchAbort = new AbortController();

  const q = (document.getElementById('compSearchInput')?.value || '').trim();
  const incSim = document.getElementById('compIncludeSimilarChk')?.checked !== false;
  const params = new URLSearchParams({
    q,
    domains: Array.from(compActiveDomains).join(','),
    products: Array.from(compActiveProducts).join(','),
    include_similar: incSim,
    offset: compPageOffset,
    limit: compPageLimit,
    light: true
  });

  try {
    const res = await fetch(`/api/compliance/search?${params.toString()}`, {
      signal: compSearchAbort.signal
    });
    if (!res.ok) return;
    const data = await res.json();

    compItems = data.items || [];
    compTotalMatched = data.total_matched ?? data.count ?? compItems.length;

    const cntEl = document.getElementById('compResultCount');
    if (cntEl) cntEl.innerText = compTotalMatched.toLocaleString();

    const selAllChk = document.getElementById('compSelectAllChk');
    if (selAllChk) {
      selAllChk.checked = compItems.length > 0 && compItems.every(it => compCheckedIds.has(it.comp_id));
    }

    renderCompPaginationBar();
    renderCompTable();

    if (compItems.length > 0) {
      const stillVisible = !resetSelection && compSelectedId && compItems.some(x => x.comp_id === compSelectedId);
      if (!stillVisible) {
        await selectCompItem(compItems[0].comp_id);
      }
    } else if (!compIsEditing) {
      compSelectedId = '';
      compSelectedItem = null;
      renderCompDetailView();
    }
  } catch (err) {
    if (err.name === 'AbortError') return;
    logMessage(`[검색 오류] ${err.message}`);
  }
}

function renderCompPaginationBar() {
  const rangeEl = document.getElementById('compRangeInfo');
  const indEl = document.getElementById('compPageIndicator');
  const prevBtn = document.getElementById('compPrevPageBtn');
  const nextBtn = document.getElementById('compNextPageBtn');

  if (compTotalMatched === 0) {
    if (rangeEl) rangeEl.innerText = '0건 표시';
    if (indEl) indEl.innerText = '0 / 0 페이지';
    if (prevBtn) prevBtn.disabled = true;
    if (nextBtn) nextBtn.disabled = true;
    return;
  }

  const startNum = compPageOffset + 1;
  const endNum = Math.min(compPageOffset + compItems.length, compTotalMatched);
  const curPage = Math.floor(compPageOffset / compPageLimit) + 1;
  const totalPages = Math.max(1, Math.ceil(compTotalMatched / compPageLimit));

  if (rangeEl) {
    const chkTxt = compCheckedIds.size > 0 ? ` · 선택 ${compCheckedIds.size}건` : '';
    rangeEl.innerText = `${startNum.toLocaleString()} ~ ${endNum.toLocaleString()} / 총 ${compTotalMatched.toLocaleString()}건${chkTxt}`;
  }
  if (indEl) indEl.innerText = `${curPage.toLocaleString()} / ${totalPages.toLocaleString()} 페이지`;
  if (prevBtn) prevBtn.disabled = compPageOffset <= 0;
  if (nextBtn) nextBtn.disabled = (compPageOffset + compPageLimit) >= compTotalMatched;
}

function renderCompTable() {
  const tbody = document.getElementById('compTableBody');
  if (!tbody) return;

  if (!compItems.length) {
    tbody.innerHTML = `<tr><td colspan="4" style="text-align:center; padding:34px 14px; color:#8B95A1;">일치하는 조항이 없습니다. 검색어 또는 필터 칩을 조정해 보세요.</td></tr>`;
    return;
  }

  // 최대 100건만 DOM에 렌더링하므로 1만 건 이상에서도 3ms 이내 즉시 반영
  tbody.innerHTML = compItems.map(it => {
    const isSel = compSelectedId === it.comp_id;
    const isSim = it.match_type === '(유사)';
    const checked = compCheckedIds.has(it.comp_id) ? 'checked' : '';
    const badgeHtml = isSim
      ? `<span class="comp-badge-similar">(유사)</span>`
      : `<span class="comp-badge-direct">직접근거</span>`;

    return `
      <tr data-cid="${escCompHtml(it.comp_id)}" class="${isSel ? 'comp-active-row' : ''}" onclick="selectCompItem('${escCompHtml(it.comp_id)}')">
        <td style="text-align:center;" onclick="event.stopPropagation()">
          <input type="checkbox" class="comp-row-chk" data-cid="${escCompHtml(it.comp_id)}" ${checked} onchange="toggleCompCheck('${escCompHtml(it.comp_id)}', this.checked)" />
        </td>
        <td>
          ${badgeHtml}
          <div style="margin-top:4px;"><span class="code-badge">${escCompHtml(it.control_code || '-')}</span></div>
        </td>
        <td>
          <strong style="font-size:12.5px;">${escCompHtml(it.title || '')}</strong>
          <div style="font-size:11px; color:#6B7684; margin-top:3px;">${escCompHtml(it.source_line || '')}</div>
        </td>
        <td style="font-size:11px; color:#4E5968;">${escCompHtml((it.product_tags || []).join(', ') || '-')}</td>
      </tr>`;
  }).join('');
}

function toggleCompCheck(compId, checked) {
  if (checked) compCheckedIds.add(compId);
  else compCheckedIds.delete(compId);
  renderCompPaginationBar();
}

function toggleCompSelectAll(checked) {
  compItems.forEach(it => {
    if (checked) compCheckedIds.add(it.comp_id);
    else compCheckedIds.delete(it.comp_id);
  });
  // 전체 테이블 재렌더링 없이 체크박스 속성만 즉시 반영
  document.querySelectorAll('#compTableBody input.comp-row-chk').forEach(chk => {
    chk.checked = checked;
  });
  renderCompPaginationBar();
}

async function selectCompItem(compId) {
  compSelectedId = compId;
  compIsEditing = false;

  // 핵심 최적화: 행 클릭 시 테이블 전체를 다시 그리지 않고 활성 행 클래스만 0ms 토글!
  document.querySelectorAll('#compTableBody tr.comp-active-row').forEach(tr => tr.classList.remove('comp-active-row'));
  const targetRow = document.querySelector(`#compTableBody tr[data-cid="${CSS.escape(compId)}"]`);
  if (targetRow) targetRow.classList.add('comp-active-row');

  try {
    const res = await fetch(`/api/compliance/item/${encodeURIComponent(compId)}`);
    if (res.ok) {
      const data = await res.json();
      compSelectedItem = data.item;
    } else {
      // 구버전 API 폴백
      compSelectedItem = compItems.find(x => x.comp_id === compId) || null;
    }
  } catch {
    compSelectedItem = compItems.find(x => x.comp_id === compId) || null;
  }
  renderCompDetailView();
}

function renderCompDetailView() {
  const readBox = document.getElementById('compReadView');
  const editBox = document.getElementById('compEditView');
  if (!readBox || !editBox) return;

  if (compIsEditing) {
    readBox.style.display = 'none';
    editBox.style.display = 'flex';
    return;
  }

  readBox.style.display = 'flex';
  editBox.style.display = 'none';

  if (!compSelectedItem) {
    readBox.innerHTML = `<div style="text-align:center; padding:42px 16px; color:#8B95A1; font-size:13px;">좌측 목록에서 조항을 선택하거나 상단 <strong>[+ 신규 조항 수동등록]</strong> 버튼을 눌러 추가하세요.</div>`;
    return;
  }

  const it = compSelectedItem;
  const isSim = it.match_type === '(유사)';
  const badgeHtml = isSim
    ? `<span class="comp-badge-similar">(유사)</span>`
    : `<span class="comp-badge-direct">직접근거</span>`;

  readBox.innerHTML = `
    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
      ${badgeHtml}
      <span class="code-badge" style="font-size:12.5px;">${escCompHtml(it.control_code)}</span>
      <strong style="font-size:15px; color:#191F28;">${escCompHtml(it.title)}</strong>
    </div>
    <div style="font-size:12px; color:#4E5968;">
      분류: <strong>${escCompHtml(it.domain || '-')}</strong> &nbsp;|&nbsp;
      제품군: <strong>${escCompHtml((it.product_tags || []).join(', ') || '-')}</strong> &nbsp;|&nbsp;
      고유ID: <code>${escCompHtml(it.comp_id)}</code>
    </div>
    <div>
      <div style="font-size:11.5px; font-weight:700; color:#4E5968; margin-bottom:5px;">조항 원문 (요약·변형 없는 무수정 원문)</div>
      <div class="comp-verbatim-box">${escCompHtml(it.verbatim_text || '')}</div>
    </div>
    <div>
      <div style="font-size:11.5px; font-weight:700; color:#4E5968; margin-bottom:5px;">💡 실무 분석 및 대외 안내 포인트</div>
      <div class="comp-analysis-box">${escCompHtml(it.analysis_point || '등록된 실무 해석 의견이 없습니다. 우측 상단 [✏️ 편집]을 눌러 추가할 수 있습니다.')}</div>
    </div>
    <div>
      <div style="font-size:11.5px; font-weight:700; color:#4E5968; margin-bottom:5px;">단일 행 출처 (확장자 제외 규격)</div>
      <div class="comp-source-box">${escCompHtml(it.source_line || '')}</div>
    </div>
  `;
}

function fillCompEditForm(it) {
  populateCompDomainSelect();
  document.getElementById('ce_comp_id').value = it.comp_id || '';
  document.getElementById('ce_control_code').value = it.control_code || '';
  document.getElementById('ce_match_type').value = it.match_type === '(유사)' ? '(유사)' : '직접근거';
  document.getElementById('ce_title').value = it.title || '';
  document.getElementById('ce_domain').value = it.domain || (compMeta.domains[0] || '');
  document.getElementById('ce_product_tags').value = (it.product_tags || []).join(', ');
  document.getElementById('ce_verbatim_text').value = it.verbatim_text || '';
  document.getElementById('ce_analysis_point').value = it.analysis_point || '';
  document.getElementById('ce_doc_name').value = it.doc_name || '';
  document.getElementById('ce_pub_ym').value = it.pub_ym || '';
  document.getElementById('ce_page').value = it.page || '';
  document.getElementById('ce_section').value = it.section || '';
  document.getElementById('ce_source_line').value = it.source_line || '';
  const delBtn = document.getElementById('ceDeleteBtn');
  if (delBtn) delBtn.style.visibility = it.comp_id ? 'visible' : 'hidden';
}

function toggleCompEditMode() {
  if (!compSelectedItem) return openNewCompForm();
  compIsEditing = !compIsEditing;
  if (compIsEditing) fillCompEditForm(compSelectedItem);
  renderCompDetailView();
}

function openNewCompForm() {
  compIsEditing = true;
  fillCompEditForm({
    comp_id: '',
    control_code: '',
    match_type: '직접근거',
    title: '',
    domain: compMeta.domains[0] || '① 공공 망분리·N2SF',
    product_tags: ['망간자료전송'],
    verbatim_text: '',
    analysis_point: '',
    doc_name: '',
    pub_ym: '',
    page: '',
    section: '',
    source_line: ''
  });
  renderCompDetailView();
}

function cancelCompEdit() {
  compIsEditing = false;
  renderCompDetailView();
}

async function saveCompRecord() {
  const payload = {
    comp_id: document.getElementById('ce_comp_id').value.trim(),
    control_code: document.getElementById('ce_control_code').value.trim(),
    match_type: document.getElementById('ce_match_type').value,
    title: document.getElementById('ce_title').value.trim(),
    domain: document.getElementById('ce_domain').value,
    product_tags: document.getElementById('ce_product_tags').value.split(',').map(s => s.trim()).filter(Boolean),
    verbatim_text: document.getElementById('ce_verbatim_text').value,
    analysis_point: document.getElementById('ce_analysis_point').value,
    doc_name: document.getElementById('ce_doc_name').value.trim(),
    pub_ym: document.getElementById('ce_pub_ym').value.trim(),
    page: document.getElementById('ce_page').value.trim(),
    section: document.getElementById('ce_section').value.trim(),
    source_line: document.getElementById('ce_source_line').value.trim()
  };

  if (!payload.control_code || !payload.title || !payload.verbatim_text.trim()) {
    return alert('조항 코드, 제목, 조항 원문은 필수 입력 항목입니다.');
  }

  const res = await fetch('/api/compliance/item', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '컴플라이언스 저장 실패');

  compSelectedItem = out.item;
  compSelectedId = out.item.comp_id;
  compIsEditing = false;
  logMessage(`[컴플라이언스 저장 완료] [${out.item.control_code}] ${out.item.title}`);
  await loadComplianceTab();
}

async function deleteCompRecord() {
  const cid = document.getElementById('ce_comp_id').value.trim();
  if (!cid) return;
  if (!confirm(`[${cid}] 조항을 마스터 DB에서 삭제하시겠습니까?`)) return;

  const res = await fetch(`/api/compliance/item/${encodeURIComponent(cid)}`, { method: 'DELETE' });
  if (!res.ok) return alert('삭제 실패');

  compCheckedIds.delete(cid);
  logMessage(`[컴플라이언스 삭제 완료] ${cid}`);
  compSelectedItem = null;
  compSelectedId = '';
  compIsEditing = false;
  await loadComplianceTab();
}

async function copyCompClipboard(withAnalysis) {
  if (!compSelectedItem) return alert('먼저 복사할 조항을 선택해 주세요.');
  const it = compSelectedItem;
  const prefix = it.match_type === '(유사)' ? '(유사) ' : '';
  const lines = [
    `[${prefix}${it.control_code}] ${it.title}`,
    it.verbatim_text
  ];
  if (withAnalysis && it.analysis_point) {
    lines.push(`- 실무 해석: ${it.analysis_point}`);
  }
  lines.push(it.source_line);
  await navigator.clipboard.writeText(lines.join('\n'));
  logMessage(`[복사 완료] [${it.control_code}] 원문 및 한 줄 출처가 클립보드에 복사되었습니다.`);
}

async function downloadCompNotionMd() {
  const exportTargetCount = compCheckedIds.size > 0 ? compCheckedIds.size : compTotalMatched;
  if (exportTargetCount === 0) return alert('내보낼 조항이 없습니다.');
  if (exportTargetCount > 1000) {
    const ok = confirm(`현재 선택/필터링된 항목이 총 ${exportTargetCount.toLocaleString()}건입니다. 노션 임포트 시 용량이 매우 클 수 있습니다. 그대로 전체 다운로드할까요? (원하는 분야·제품군으로 먼저 필터링하거나 체크박스로 골라서 받는 것을 권장합니다)`);
    if (!ok) return;
  }

  const payload = {
    comp_ids: compCheckedIds.size > 0 ? Array.from(compCheckedIds) : null,
    keyword: (document.getElementById('compSearchInput')?.value || '').trim(),
    domains: compActiveDomains.size > 0 ? Array.from(compActiveDomains) : null,
    products: compActiveProducts.size > 0 ? Array.from(compActiveProducts) : null,
    include_similar: document.getElementById('compIncludeSimilarChk')?.checked !== false,
    doc_title: '보안 컴플라이언스 근거 정리',
    version: 'v0.2'
  };

  const res = await fetch('/api/compliance/export-md', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  if (!res.ok) return alert('마크다운 내보내기에 실패했습니다.');

  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'compliance_notion_export_v0.2.md';
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  logMessage(`[노션용 .md 다운로드 완료] 총 ${exportTargetCount.toLocaleString()}건 수록`);
}

async function runLocalCompReindex() {
  const consoleEl = document.getElementById('consoleOutput');
  consoleEl.innerText = '[SYSTEM] 로컬 보안 컴플라이언스 PDF 전수 색인(v0.4)을 시작합니다...\n';
  try {
    const res = await fetch('/api/compliance/reindex-stream', { method: 'POST' });
    if (!res.ok) {
      const err = await res.json();
      logMessage(`[색인 실행 실패] ${err.detail || res.statusText}`);
      return;
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder('utf-8');
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      consoleEl.innerText += decoder.decode(value, { stream: true });
      consoleEl.scrollTop = consoleEl.scrollHeight;
    }
    compPageOffset = 0;
    await loadComplianceTab();
  } catch (e) {
    logMessage(`[색인 오류] ${e.message}`);
  }
}
