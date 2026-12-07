/* Phase 3a: 빌드 전 스토리보드 설계 검증 · 미니 와이어프레임 · 추천 레이아웃 적용 UI (8번 탭 통합) */
function _escDes(v) {
  return String(v ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function _renderMiniWireframe(layoutCode) {
  const box = (n) => `<div style="display:grid; grid-template-columns:repeat(${n},1fr); gap:2px; width:46px; height:26px; background:#F1F3F5; border:1px solid #CED4DA; border-radius:3px; padding:2px;">` +
    Array.from({ length: n === 3 && layoutCode === 'BENTO-6-GRID' ? 6 : n }).map(() =>
      '<div style="background:#74C0FC; border-radius:2px;"></div>'
    ).join('') + '</div>';
  if (layoutCode === 'BENTO-1-ARCH' || layoutCode === 'BENTO-1-DETAIL') return box(1);
  if (layoutCode === 'BENTO-2-SPLIT') return box(2);
  if (layoutCode === 'BENTO-3-SPLIT') return box(3);
  if (layoutCode === 'BENTO-6-GRID') return box(3);
  return '<div style="width:46px; height:26px; background:#EDF2FF; border:1px solid #91A7FF; border-radius:3px; display:flex; align-items:center; justify-content:center; font-size:9px; font-weight:700; color:#3B5BDB;">TABLE</div>';
}

async function runPreBuildDesignCheck() {
  const wrap = document.getElementById('designCheckPanel');
  const body = document.getElementById('designCheckBody');
  if (!wrap || !body) return;
  wrap.style.display = 'block';
  body.innerHTML = '<div style="padding:12px; font-size:12px; color:#64748B;">스토리보드 설계·레이아웃 정합성을 점검하는 중...</div>';

  const res = await fetch('/api/storyboard/design-check');
  const out = await res.json();
  if (!res.ok) {
    body.innerHTML = `<div style="color:#E03131; font-size:12px;">점검 실패: ${_escDes(out.detail || '')}</div>`;
    return;
  }

  const s = out.summary || {};
  const covColor = s.coverage_pct >= 90 ? '#0CA678' : (s.coverage_pct >= 70 ? '#E67700' : '#E03131');
  const kpiHtml = `<div style="display:flex; gap:12px; flex-wrap:wrap; align-items:center; background:#F8FAFC; border:1px solid #E2E8F0; border-radius:8px; padding:9px 12px; margin-bottom:10px; font-size:12px;">
    <span>대상 사업: <b>${_escDes(out.project_code)}</b></span>
    <span>전체 장표: <b>${s.total_slides}</b>장 (정상 <b style="color:#0CA678;">${s.ok_slides}</b> · 주의 <b style="color:#E67700;">${s.warn_slides}</b> · 오류 <b style="color:#E03131;">${s.error_slides}</b>)</span>
    <span>RFP 커버리지: <b style="color:${covColor};">${s.coverage_pct}%</b> (${s.covered_reqs}/${s.total_reqs})</span>
    <span>레이아웃 변경 추천: <b style="color:#1971C2;">${s.recommended_changes}</b>건</span>
  </div>`;

  let unmappedHtml = '';
  if (out.unmapped_requirements && out.unmapped_requirements.length) {
    const chips = out.unmapped_requirements.slice(0, 12).map(r =>
      `<span style="background:#FFF5F5; color:#C92A2A; border:1px solid #FFC9C9; border-radius:4px; padding:1px 6px; font-size:11px;">${_escDes(r.req_code)} ${_escDes(r.req_name)}</span>`
    ).join(' ');
    unmappedHtml = `<div style="background:#FFF9DB; border:1px solid #FFE066; border-radius:8px; padding:8px 10px; margin-bottom:10px; font-size:11.5px;">
      <b>⚠️ 스토리보드 미반영 RFP 요구사항 (${out.unmapped_requirements.length}건):</b>
      <div style="display:flex; gap:5px; flex-wrap:wrap; margin-top:5px;">${chips}</div>
    </div>`;
  }

  const cardsHtml = (out.slides || []).map(sl => {
    const stColor = sl.status === 'error' ? '#E03131' : (sl.status === 'warn' ? '#E67700' : '#0CA678');
    const stLabel = sl.status === 'error' ? '오류' : (sl.status === 'warn' ? '주의' : '정상');
    const issueHtml = (sl.issues || []).length
      ? sl.issues.map(i => `<div style="font-size:11px; color:${i.level === 'error' ? '#C92A2A' : '#D9480F'};">• ${_escDes(i.msg)}</div>`).join('')
      : '<div style="font-size:11px; color:#0CA678;">• 설계 이상 없음</div>';
    const recBtn = sl.needs_layout_change
      ? `<button type="button" class="btn-outline" style="padding:2px 8px; font-size:11px; border-color:#1971C2; color:#1971C2;"
           onclick="applyRecommendedSlideLayout('${_escDes(sl.slide_no)}', '${_escDes(sl.recommended_layout)}')"
           title="${_escDes(sl.recommend_reason)}">✨ ${_escDes(sl.recommended_layout)} 적용</button>`
      : '';
    return `<div style="display:flex; gap:10px; align-items:flex-start; border:1px solid #E5E8EB; border-left:3px solid ${stColor}; border-radius:7px; padding:8px 10px; background:#fff;">
      <div style="flex-shrink:0; padding-top:2px;">${_renderMiniWireframe(sl.layout_code)}</div>
      <div style="flex:1; min-width:0;">
        <div style="display:flex; justify-content:space-between; align-items:center; gap:6px; flex-wrap:wrap;">
          <div>
            <strong style="font-size:12px;">${_escDes(sl.slide_no)}</strong>
            <span style="font-size:11.5px; color:#334155; margin-left:4px;">${_escDes(sl.slide_title)}</span>
            <span style="font-size:10.5px; color:#64748B; margin-left:4px;">[${_escDes(sl.layout_code)} · ${sl.mapped_count}건]</span>
          </div>
          <div style="display:flex; gap:6px; align-items:center;">
            ${recBtn}
            <span style="background:${stColor}; color:#fff; border-radius:4px; padding:1px 6px; font-size:10.5px; font-weight:700;">${stLabel}</span>
          </div>
        </div>
        <div style="margin-top:4px;">${issueHtml}</div>
      </div>
    </div>`;
  }).join('');

  body.innerHTML = kpiHtml + unmappedHtml +
    `<div style="display:grid; grid-template-columns:repeat(auto-fill, minmax(390px, 1fr)); gap:8px; max-height:360px; overflow:auto;">${cardsHtml}</div>`;
}

async function applyRecommendedSlideLayout(slideNo, layoutCode) {
  const res = await fetch('/api/storyboard/apply-layout', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ slide_no: slideNo, layout_code: layoutCode }),
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '레이아웃 변경 실패');
  if (typeof loadDbTable === 'function') await loadDbTable('storyboard');
  await runPreBuildDesignCheck();
}
