/* Phase 2b: 경쟁사 분석 및 차별화 비교 매트릭스 UI */
let _compState = {
  competitors: [],
  recommendedAxes: [],
  sourceTypes: [],
  confidences: [],
  advantages: [],
  selectedCodes: [],
  lastMatrix: null,
  points: [],
  editingPointId: null,
};

function _escComp(v) {
  return String(v ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function _todayIso() {
  const d = new Date();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

function openCompetitorModal(initialView = 'matrix') {
  const m = document.getElementById('competitorModal');
  if (m) m.style.display = 'flex';
  switchCompetitorView(initialView);
  loadCompetitorWorkspace();
}

function closeCompetitorModal() {
  const m = document.getElementById('competitorModal');
  if (m) m.style.display = 'none';
}

function switchCompetitorView(view) {
  const mv = document.getElementById('compMatrixView');
  const gv = document.getElementById('compManageView');
  const bm = document.getElementById('compTabMatrixBtn');
  const bg = document.getElementById('compTabManageBtn');
  if (mv) mv.style.display = view === 'matrix' ? 'block' : 'none';
  if (gv) gv.style.display = view === 'manage' ? 'block' : 'none';
  if (bm) bm.className = view === 'matrix' ? 'btn-run' : 'btn-outline';
  if (bg) bg.className = view === 'manage' ? 'btn-run' : 'btn-outline';
}

async function loadCompetitorWorkspace() {
  try {
    const [cRes, pRes] = await Promise.all([
      fetch('/api/competitors'),
      fetch('/api/competitors/points'),
    ]);
    if (!cRes.ok || !pRes.ok) throw new Error('경쟁사 데이터 로드 실패');
    const cData = await cRes.json();
    const pData = await pRes.json();

    _compState.competitors = cData.items || [];
    _compState.recommendedAxes = cData.recommended_axes || [];
    _compState.sourceTypes = cData.source_types || [];
    _compState.confidences = cData.confidences || [];
    _compState.advantages = cData.advantages || [];
    _compState.points = pData.items || [];

    const validSet = new Set(_compState.competitors.map(c => c.code));
    _compState.selectedCodes = _compState.selectedCodes.filter(c => validSet.has(c));
    if (!_compState.selectedCodes.length && _compState.competitors.length) {
      _compState.selectedCodes = _compState.competitors.slice(0, 3).map(c => c.code);
    }

    _populateCompetitorSelectors();
    _renderCompetitorChecklist();
    _renderManageLists();
    await refreshCompetitorMatrix();
  } catch (e) {
    console.warn('[Competitor] 로드 오류:', e);
  }
}

function _populateCompetitorSelectors() {
  const axisList = document.getElementById('compAxisDatalist');
  if (axisList) {
    const axes = new Set(_compState.recommendedAxes);
    _compState.points.forEach(p => { if (p.capability_axis) axes.add(p.capability_axis); });
    axisList.innerHTML = Array.from(axes).map(a => `<option value="${_escComp(a)}"></option>`).join('');
  }
  const compSel = document.getElementById('cp_competitor_code');
  if (compSel) {
    const prev = compSel.value;
    compSel.innerHTML = _compState.competitors.length
      ? _compState.competitors.map(c => `<option value="${_escComp(c.code)}">${_escComp(c.code)} · ${_escComp(c.name)}${c.product_name ? ` (${_escComp(c.product_name)})` : ''}</option>`).join('')
      : '<option value="">먼저 아래에서 경쟁사를 등록해 주세요</option>';
    if (prev && _compState.competitors.some(c => c.code === prev)) compSel.value = prev;
  }
  const verEl = document.getElementById('cp_verified_at');
  if (verEl && !verEl.value) verEl.value = _todayIso();
}

function _renderCompetitorChecklist() {
  const wrap = document.getElementById('compCheckList');
  if (!wrap) return;
  if (!_compState.competitors.length) {
    wrap.innerHTML = '<span style="font-size:12px; color:#64748B;">등록된 경쟁사가 아직 없습니다. <b>[경쟁사 · 비교항목 관리]</b>에서 첫 경쟁사를 등록해 보세요.</span>';
    return;
  }
  wrap.innerHTML = _compState.competitors.map(c => {
    const checked = _compState.selectedCodes.includes(c.code) ? 'checked' : '';
    const staleTag = c.stale_count > 0 ? ` <span style="color:#C2255C; font-weight:700;">(재확인 ${c.stale_count})</span>` : '';
    return `<label style="display:inline-flex; align-items:center; gap:5px; background:#F8F9FA; border:1px solid #D1D6DB; border-radius:6px; padding:4px 9px; font-size:12px; cursor:pointer;">
      <input type="checkbox" value="${_escComp(c.code)}" ${checked} onchange="toggleCompetitorSelection(this.value, this.checked)" />
      <strong>${_escComp(c.name)}</strong>
      <span style="color:#64748B;">${_escComp(c.product_name || c.code)} · ${c.point_count}건${staleTag}</span>
    </label>`;
  }).join('');
}

function toggleCompetitorSelection(code, isChecked) {
  if (isChecked) {
    if (!_compState.selectedCodes.includes(code)) _compState.selectedCodes.push(code);
  } else {
    _compState.selectedCodes = _compState.selectedCodes.filter(c => c !== code);
  }
  refreshCompetitorMatrix();
}

async function refreshCompetitorMatrix() {
  const box = document.getElementById('compMatrixContainer');
  const kpi = document.getElementById('compMatrixKpi');
  if (!box) return;
  if (!_compState.selectedCodes.length) {
    _compState.lastMatrix = null;
    if (kpi) kpi.textContent = '비교할 경쟁사를 1개 이상 선택해 주세요.';
    box.innerHTML = '<div style="padding:24px; text-align:center; color:#64748B; font-size:12.5px;">선택된 경쟁사가 없습니다.</div>';
    return;
  }
  const res = await fetch('/api/competitors/matrix', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ competitor_codes: _compState.selectedCodes }),
  });
  if (!res.ok) return;
  const data = await res.json();
  _compState.lastMatrix = data;

  const s = data.summary || {};
  const adv = s.advantage_counts || {};
  if (kpi) {
    kpi.innerHTML = `선택 경쟁사 <b>${s.competitor_count || 0}</b>곳 · 비교 항목 <b>${s.row_count || 0}</b>건 ` +
      `(우위 <b style="color:#0CA678;">${adv['우위'] || 0}</b> / 동등 <b>${adv['동등'] || 0}</b> / 열위 <b style="color:#E03131;">${adv['열위'] || 0}</b>)` +
      (s.stale_count > 0 ? ` · <span style="color:#C2255C; font-weight:700;">⚠️ 6개월 경과 재확인 필요 ${s.stale_count}건</span>` : '');
  }

  if (!data.rows || !data.rows.length) {
    box.innerHTML = '<div style="padding:24px; text-align:center; color:#64748B; font-size:12.5px;">등록된 비교 포인트가 없습니다. [경쟁사 · 비교항목 관리]에서 역량 축별 비교 포인트를 추가해 주세요.</div>';
    return;
  }

  const comps = data.competitors || [];
  const advColor = { '우위': '#0CA678', '동등': '#495057', '열위': '#E03131' };
  const thead = `<thead><tr>
    <th style="width:120px;">역량 축</th>
    <th style="width:130px;">비교 항목</th>
    <th style="width:190px;">당사 강점 · 근거 기능</th>
    ${comps.map(c => `<th>${_escComp(c.name)}${c.product_name ? `<br><span style="font-weight:400; color:#64748B;">${_escComp(c.product_name)}</span>` : ''}</th>`).join('')}
  </tr></thead>`;

  const tbody = `<tbody>${data.rows.map(r => {
    const feats = (r.linked_feature_codes || []).length
      ? `<div style="margin-top:4px; font-size:11px; color:#1971C2;">🔗 ${_escComp(r.linked_feature_codes.join(', '))}</div>`
      : '';
    const compCells = comps.map(c => {
      const cell = r.cells && r.cells[c.code];
      if (!cell) return '<td style="color:#94A3B8; text-align:center;">-</td>';
      const clr = advColor[cell.advantage] || '#495057';
      const staleBadge = cell.is_stale
        ? `<span style="background:#FFF0F6; color:#C2255C; border:1px solid #FCC2D7; border-radius:4px; padding:1px 5px; font-size:10.5px; font-weight:700;">⚠️ 재확인 필요 (${cell.days_since_verified}일)</span>`
        : '';
      return `<td>
        <div style="display:flex; align-items:center; gap:5px; flex-wrap:wrap; margin-bottom:4px;">
          <span style="background:${clr}; color:#fff; border-radius:4px; padding:1px 6px; font-size:10.5px; font-weight:700;">${_escComp(cell.advantage)}</span>
          <span style="font-size:10.5px; color:#64748B;">${_escComp(cell.confidence)} · ${_escComp(cell.source_type)} (${_escComp(cell.verified_at)})</span>
          ${staleBadge}
        </div>
        <div style="font-size:12px; color:#191F28;">${_escComp(cell.comp_position || '-')}</div>
        ${cell.diff_logic ? `<div style="margin-top:4px; font-size:11.5px; color:#1864AB;"><b>차별화:</b> ${_escComp(cell.diff_logic)}</div>` : ''}
        ${cell.counter_script ? `<div style="margin-top:2px; font-size:11px; color:#5C5F66;"><b>방어멘트:</b> ${_escComp(cell.counter_script)}</div>` : ''}
      </td>`;
    }).join('');
    return `<tr>
      <td><strong>${_escComp(r.capability_axis)}</strong></td>
      <td>${_escComp(r.topic)}</td>
      <td>${_escComp(r.our_position || '-')}${feats}</td>
      ${compCells}
    </tr>`;
  }).join('')}</tbody>`;

  box.innerHTML = `<table class="db-table">${thead}${tbody}</table>`;
}

async function copyCompetitorTsv() {
  if (!_compState.lastMatrix || !_compState.lastMatrix.tsv) return alert('복사할 비교 매트릭스가 없습니다.');
  await navigator.clipboard.writeText(_compState.lastMatrix.tsv);
  alert('제안서/엑셀용 비교표(TSV)를 클립보드에 복사했습니다. 엑셀이나 PPT 표에 바로 붙여넣기(Ctrl+V) 하세요.');
}

async function copyCompetitorAiPrompt() {
  if (!_compState.lastMatrix || !_compState.lastMatrix.ai_prompt) return alert('복사할 비교 매트릭스가 없습니다.');
  await navigator.clipboard.writeText(_compState.lastMatrix.ai_prompt);
  alert('AI 차별화 전략 보완 프롬프트를 복사했습니다. 사용 중인 AI 채팅창에 바로 붙여넣어 활용하세요.');
}

async function loadProjectCompetitorRecommendations() {
  const box = document.getElementById('compRecommendBox');
  if (!box) return;
  box.style.display = 'block';
  box.innerHTML = '<div style="font-size:12px; color:#64748B;">현재 사업의 RFP 요구사항과 매칭되는 차별화 포인트를 찾는 중...</div>';
  const qs = _compState.selectedCodes.length ? `?competitor_codes=${encodeURIComponent(_compState.selectedCodes.join(','))}` : '';
  const res = await fetch(`/api/competitors/recommend${qs}`);
  const out = await res.json();
  if (!res.ok) {
    box.innerHTML = `<div style="color:#E03131; font-size:12px;">${_escComp(out.detail || '추천 조회 실패')}</div>`;
    return;
  }
  const items = out.items || [];
  if (!items.length) {
    box.innerHTML = `<div style="font-size:12px; color:#64748B;"><strong>${_escComp(out.project_code)}</strong> 요구사항과 직접 연결된 비교 포인트가 아직 없습니다. 비교 항목에 당사 기능 ID(예: SG-FILE-001)를 연결하면 추천 정확도가 높아집니다.</div>`;
    return;
  }
  box.innerHTML = `<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
      <strong style="font-size:12.5px; color:#1864AB;">🎯 ${_escComp(out.project_code)} (${_escComp(out.project_name)}) 추천 차별화 포인트 Top ${items.length}</strong>
      <button type="button" class="btn-outline" style="padding:1px 7px; font-size:11px;" onclick="document.getElementById('compRecommendBox').style.display='none'">닫기</button>
    </div>` +
    items.map(it => `<div style="background:#fff; border:1px solid #D0EBFF; border-radius:6px; padding:7px 10px; margin-bottom:6px; font-size:12px;">
      <div><strong>[${_escComp(it.capability_axis)}] ${_escComp(it.topic)}</strong> · vs ${_escComp(it.competitor_name)} <span style="color:#0CA678; font-weight:700;">(${_escComp(it.advantage)})</span>
      <span style="float:right; font-size:11px; color:#495057;">연관도 ${it.recommend_score}</span></div>
      <div style="color:#1864AB; margin-top:2px;">차별화: ${_escComp(it.diff_logic || it.our_position || '-')}</div>
      <div style="font-size:11px; color:#64748B; margin-top:2px;">근거: ${_escComp(it.recommend_reason)}${it.matched_req_codes?.length ? ` · 관련 RFP: ${_escComp(it.matched_req_codes.join(', '))}` : ''}</div>
    </div>`).join('');
}

/* 관리 서브뷰 렌더링 & CRUD */
function _renderManageLists() {
  const cTbody = document.getElementById('compListTbody');
  if (cTbody) {
    cTbody.innerHTML = _compState.competitors.length
      ? _compState.competitors.map(c => `<tr>
          <td><strong>${_escComp(c.code)}</strong></td>
          <td>${_escComp(c.name)}</td>
          <td>${_escComp(c.product_name || '-')}</td>
          <td>${_escComp(c.segment || '-')}</td>
          <td>${c.point_count}건${c.stale_count ? ` <span style="color:#C2255C;">(노후 ${c.stale_count})</span>` : ''}</td>
          <td>
            <button type="button" class="btn-outline" style="padding:2px 6px; font-size:11px;" onclick="fillCompetitorForm('${_escComp(c.code)}')">수정</button>
            <button type="button" class="btn-danger" style="padding:2px 6px; font-size:11px;" onclick="removeCompetitor('${_escComp(c.code)}')">삭제</button>
          </td>
        </tr>`).join('')
      : '<tr><td colspan="6" style="text-align:center; color:#64748B;">등록된 경쟁사가 없습니다.</td></tr>';
  }

  const pTbody = document.getElementById('compPointListTbody');
  if (pTbody) {
    pTbody.innerHTML = _compState.points.length
      ? _compState.points.map(p => `<tr>
          <td>${_escComp(p.competitor_name)}</td>
          <td>${_escComp(p.capability_axis)}</td>
          <td><strong>${_escComp(p.topic)}</strong></td>
          <td>${_escComp(p.advantage)}</td>
          <td>${_escComp(p.verified_at)}${p.is_stale ? ' <span style="color:#C2255C; font-weight:700;">⚠️</span>' : ''}<br><span style="font-size:10.5px; color:#64748B;">${_escComp(p.source_type)} · ${_escComp(p.confidence)}</span></td>
          <td>
            <button type="button" class="btn-outline" style="padding:2px 6px; font-size:11px;" onclick="fillPointForm(${p.id})">수정</button>
            <button type="button" class="btn-danger" style="padding:2px 6px; font-size:11px;" onclick="removeCompetitorPoint(${p.id})">삭제</button>
          </td>
        </tr>`).join('')
      : '<tr><td colspan="6" style="text-align:center; color:#64748B;">등록된 비교 포인트가 없습니다.</td></tr>';
  }
}

function fillCompetitorForm(code) {
  const c = _compState.competitors.find(x => x.code === code);
  if (!c) return;
  document.getElementById('cf_code').value = c.code;
  document.getElementById('cf_name').value = c.name;
  document.getElementById('cf_product').value = c.product_name || '';
  document.getElementById('cf_segment').value = c.segment || '';
  document.getElementById('cf_summary').value = c.summary || '';
}

function resetCompetitorForm() {
  ['cf_code', 'cf_name', 'cf_product', 'cf_segment', 'cf_summary'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = '';
  });
}

async function saveCompetitorForm() {
  const payload = {
    code: document.getElementById('cf_code').value.trim() || null,
    name: document.getElementById('cf_name').value.trim(),
    product_name: document.getElementById('cf_product').value.trim(),
    segment: document.getElementById('cf_segment').value.trim(),
    summary: document.getElementById('cf_summary').value.trim(),
  };
  if (!payload.name) return alert('경쟁사명을 입력해 주세요.');
  const res = await fetch('/api/competitors', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '저장 실패');
  resetCompetitorForm();
  await loadCompetitorWorkspace();
  if (typeof loadAssetHealth === 'function') loadAssetHealth(false);
}

async function removeCompetitor(code) {
  if (!confirm(`경쟁사 ${code}를 비활성화(삭제)하시겠습니까?`)) return;
  const res = await fetch(`/api/competitors/${encodeURIComponent(code)}`, { method: 'DELETE' });
  if (!res.ok) return alert('삭제 실패');
  await loadCompetitorWorkspace();
  if (typeof loadAssetHealth === 'function') loadAssetHealth(false);
}

function fillPointForm(id) {
  const p = _compState.points.find(x => x.id === id);
  if (!p) return;
  _compState.editingPointId = p.id;
  document.getElementById('cp_competitor_code').value = p.competitor_code;
  document.getElementById('cp_axis').value = p.capability_axis;
  document.getElementById('cp_topic').value = p.topic;
  document.getElementById('cp_advantage').value = p.advantage;
  document.getElementById('cp_our_position').value = p.our_position;
  document.getElementById('cp_comp_position').value = p.comp_position;
  document.getElementById('cp_diff_logic').value = p.diff_logic;
  document.getElementById('cp_counter_script').value = p.counter_script;
  document.getElementById('cp_linked_features').value = p.linked_feature_codes_raw || '';
  document.getElementById('cp_verified_at').value = p.verified_at;
  document.getElementById('cp_source_type').value = p.source_type;
  document.getElementById('cp_confidence').value = p.confidence;
  document.getElementById('cp_source_detail').value = p.source_detail || '';
}

function resetPointForm() {
  _compState.editingPointId = null;
  ['cp_axis', 'cp_topic', 'cp_our_position', 'cp_comp_position', 'cp_diff_logic', 'cp_counter_script', 'cp_linked_features', 'cp_source_detail'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.value = '';
  });
  const ver = document.getElementById('cp_verified_at');
  if (ver) ver.value = _todayIso();
}

async function saveCompetitorPointForm() {
  const payload = {
    point_id: _compState.editingPointId,
    competitor_code: document.getElementById('cp_competitor_code').value.trim(),
    capability_axis: document.getElementById('cp_axis').value.trim(),
    topic: document.getElementById('cp_topic').value.trim(),
    advantage: document.getElementById('cp_advantage').value,
    our_position: document.getElementById('cp_our_position').value.trim(),
    comp_position: document.getElementById('cp_comp_position').value.trim(),
    diff_logic: document.getElementById('cp_diff_logic').value.trim(),
    counter_script: document.getElementById('cp_counter_script').value.trim(),
    linked_feature_codes: document.getElementById('cp_linked_features').value.trim(),
    verified_at: document.getElementById('cp_verified_at').value.trim(),
    source_type: document.getElementById('cp_source_type').value,
    confidence: document.getElementById('cp_confidence').value,
    source_detail: document.getElementById('cp_source_detail').value.trim(),
  };
  if (!payload.competitor_code) return alert('경쟁사를 먼저 등록·선택해 주세요.');
  if (!payload.capability_axis || !payload.topic) return alert('역량 축과 비교 항목을 입력해 주세요.');
  if (!payload.verified_at) return alert('확인일(YYYY-MM-DD)은 필수입니다.');

  const res = await fetch('/api/competitors/points', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '저장 실패');
  if (out.warnings && out.warnings.length) {
    alert(`저장 완료 (참고 경고):\n- ${out.warnings.join('\n- ')}`);
  }
  resetPointForm();
  await loadCompetitorWorkspace();
  if (typeof loadAssetHealth === 'function') loadAssetHealth(false);
}

async function removeCompetitorPoint(id) {
  if (!confirm('이 비교 포인트를 삭제하시겠습니까?')) return;
  const res = await fetch(`/api/competitors/points/${id}`, { method: 'DELETE' });
  if (!res.ok) return alert('삭제 실패');
  await loadCompetitorWorkspace();
  if (typeof loadAssetHealth === 'function') loadAssetHealth(false);
}

/* 로컬 AI(Gemma 등) / 엑셀 일괄 추출 & 붙여넣기 */
async function copyCompetitorExtractPrompt() {
  const code = document.getElementById('cp_competitor_code')?.value || '';
  const comp = _compState.competitors.find(c => c.code === code);
  const qs = comp
    ? `?competitor_name=${encodeURIComponent(comp.name)}&product_name=${encodeURIComponent(comp.product_name || '')}`
    : '';
  const res = await fetch(`/api/competitors/extract-prompt${qs}`);
  if (!res.ok) return alert('프롬프트 생성 실패');
  const out = await res.json();
  await navigator.clipboard.writeText(out.prompt || '');
  alert('규격서·BMT 추출 프롬프트를 복사했습니다.\n로컬 Gemma나 사용 중인 AI 채팅창에 붙여넣고, 하단에 경쟁사 자료를 이어 붙여 실행하세요.');
}

async function previewCompetitorBulkImport() {
  const code = document.getElementById('cp_competitor_code')?.value?.trim();
  const raw = document.getElementById('cp_bulk_raw')?.value || '';
  const box = document.getElementById('compBulkPreviewBox');
  const saveBtn = document.getElementById('compBulkSaveBtn');
  if (!code) return alert('먼저 위에서 대상 경쟁사를 선택해 주세요.');
  if (!raw.trim()) return alert('붙여넣은 표 내용이 비어 있습니다.');

  const res = await fetch('/api/competitors/points/bulk-import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      competitor_code: code,
      raw_text: raw,
      dry_run: true,
      verified_at: document.getElementById('cp_verified_at')?.value || _todayIso(),
      source_type: document.getElementById('cp_source_type')?.value || '공개규격서',
      confidence: document.getElementById('cp_confidence')?.value || '추정',
      source_detail: document.getElementById('cp_source_detail')?.value || '',
    }),
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '미리보기 검증 실패');

  if (saveBtn) {
    saveBtn.style.display = out.valid_count > 0 ? 'inline-block' : 'none';
    saveBtn.textContent = `✅ 검증 통과 ${out.valid_count}건 일괄 저장`;
  }
  if (!box) return;
  if (!out.rows || !out.rows.length) {
    box.innerHTML = '<div style="color:#E03131;">인식된 데이터 행이 없습니다. 마크다운 표(|...|) 또는 탭 구분(TSV)인지 확인해 주세요.</div>';
    return;
  }
  const summary = `<div style="margin-bottom:4px;">총 <b>${out.total}</b>건 인식 — 정상 <b style="color:#0CA678;">${out.valid_count}</b>건 / 오류 <b style="color:#E03131;">${out.error_count}</b>건</div>`;
  const rowsHtml = out.rows.map(r => {
    const bg = r.valid ? '#FFFFFF' : '#FFF5F5';
    const note = r.valid
      ? (r.warnings?.length ? `<span style="color:#D9480F;">보정: ${_escComp(r.warnings.join(', '))}</span>` : '<span style="color:#0CA678;">정상</span>')
      : `<span style="color:#E03131; font-weight:700;">오류: ${_escComp(r.errors.join(', '))}</span>`;
    return `<tr style="background:${bg};">
      <td>${r.line_no}</td>
      <td>${_escComp(r.capability_axis)}</td>
      <td>${_escComp(r.topic)}</td>
      <td>${_escComp(r.advantage)}</td>
      <td>${_escComp(r.source_type)}/${_escComp(r.confidence)}</td>
      <td>${note}</td>
    </tr>`;
  }).join('');
  box.innerHTML = summary + `<table class="db-table"><thead><tr><th>줄</th><th>역량축</th><th>비교항목</th><th>우열</th><th>출처/확정</th><th>검증</th></tr></thead><tbody>${rowsHtml}</tbody></table>`;
}

async function commitCompetitorBulkImport() {
  const code = document.getElementById('cp_competitor_code')?.value?.trim();
  const raw = document.getElementById('cp_bulk_raw')?.value || '';
  if (!code || !raw.trim()) return;
  const res = await fetch('/api/competitors/points/bulk-import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      competitor_code: code,
      raw_text: raw,
      dry_run: false,
      verified_at: document.getElementById('cp_verified_at')?.value || _todayIso(),
      source_type: document.getElementById('cp_source_type')?.value || '공개규격서',
      confidence: document.getElementById('cp_confidence')?.value || '추정',
      source_detail: document.getElementById('cp_source_detail')?.value || '',
    }),
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '일괄 저장 실패');
  alert(`일괄 저장 완료: ${out.saved_count}건 반영` + (out.skipped_error_count ? ` (오류 ${out.skipped_error_count}건 제외)` : ''));
  const ta = document.getElementById('cp_bulk_raw');
  if (ta) ta.value = '';
  const box = document.getElementById('compBulkPreviewBox');
  if (box) box.innerHTML = '';
  const saveBtn = document.getElementById('compBulkSaveBtn');
  if (saveBtn) saveBtn.style.display = 'none';
  await loadCompetitorWorkspace();
  if (typeof loadAssetHealth === 'function') loadAssetHealth(false);
}
