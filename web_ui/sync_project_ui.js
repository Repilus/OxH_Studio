/* Phase 1c: 상단바 프로젝트 전환 + 엑셀 왕복 동기화 모달 (바닐라 JS) */
let _lastSyncBackupFile = '';
let _pendingSyncRisks = [];
let _lastSyncProjectCode = null;

async function refreshProjectSelector() {
  const sel = document.getElementById('activeProjectSelect');
  if (!sel) return;
  try {
    const res = await fetch('/api/projects');
    if (!res.ok) return;
    const data = await res.json();
    sel.innerHTML = '';
    (data.projects || []).forEach(p => {
      const opt = document.createElement('option');
      opt.value = p.code;
      opt.textContent = `${p.code} · ${p.name} (${p.slide_count}장)`;
      if (p.is_active) opt.selected = true;
      sel.appendChild(opt);
    });
  } catch (e) {
    console.warn('[Projects] 목록 로드 실패:', e);
  }
}

async function handleProjectSwitch(projectCode) {
  if (!projectCode) return;
  const res = await fetch('/api/projects/active', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ project_code: projectCode })
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    return alert(err.detail || '프로젝트 전환 실패');
  }
  const data = await res.json();
  if (typeof logMessage === 'function') {
    logMessage(`[프로젝트 전환] ${data.active_project_code} (${data.project?.name || ''})`);
  }
  // 현재 열려 있는 탭과 프로젝트 관련 데이터 동기화
  if (typeof loadDbTable === 'function') {
    await Promise.allSettled([loadDbTable('rfp'), loadDbTable('storyboard')]);
  }
  if (typeof loadBuildTab === 'function') {
    await loadBuildTab().catch(() => {});
  }
}

function openNewProjectModal() {
  const m = document.getElementById('newProjectModal');
  if (m) m.style.display = 'flex';
}
function closeNewProjectModal() {
  const m = document.getElementById('newProjectModal');
  if (m) m.style.display = 'none';
}

async function submitNewProject() {
  const name = document.getElementById('np_name')?.value.trim();
  if (!name) return alert('사업명을 입력해 주세요.');
  const payload = {
    name,
    client_name: document.getElementById('np_client')?.value.trim() || '',
    target_product: document.getElementById('np_product')?.value.trim() || 'SecureGate V4.0',
    page_format: document.getElementById('np_format')?.value || '세로 A4'
  };
  const res = await fetch('/api/projects', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '프로젝트 생성 실패');
  closeNewProjectModal();
  document.getElementById('np_name').value = '';
  document.getElementById('np_client').value = '';
  if (typeof logMessage === 'function') {
    logMessage(`[새 프로젝트 생성] ${out.project_code} — ${name}`);
  }
  await refreshProjectSelector();
  if (typeof loadBuildTab === 'function') await loadBuildTab().catch(() => {});
  if (typeof loadDbTable === 'function') {
    await Promise.allSettled([loadDbTable('rfp'), loadDbTable('storyboard')]);
  }
}

function openSyncModal() {
  const m = document.getElementById('excelSyncModal');
  if (m) m.style.display = 'flex';
}
function closeSyncModal() {
  const m = document.getElementById('excelSyncModal');
  if (m) m.style.display = 'none';
}

async function runSyncExport(scope) {
  const statusEl = document.getElementById('syncStatusBox');
  if (statusEl) statusEl.textContent = '편집용 엑셀을 생성하고 있습니다...';
  const res = await fetch('/api/sync/export', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scope })
  });
  const out = await res.json();
  if (!res.ok) {
    if (statusEl) statusEl.textContent = `[오류] ${out.detail || '내보내기 실패'}`;
    return;
  }
  if (statusEl) {
    statusEl.innerHTML = `✅ 생성 완료: <strong>${out.filename}</strong> (${(out.sheets || []).join(', ')}) ` +
      `<a href="${out.download_url}" style="margin-left:8px; color:#2563EB; font-weight:700;">다운로드 ⬇</a>`;
  }
  if (typeof logMessage === 'function') logMessage(`[엑셀 내보내기] ${out.filename}`);
  window.location.href = out.download_url;
}

async function handleSyncImportFile(files) {
  if (!files || !files.length) return;
  const statusEl = document.getElementById('syncStatusBox');
  const riskBox = document.getElementById('syncRiskWrap');
  const rollbackBtn = document.getElementById('syncRollbackBtn');
  if (statusEl) statusEl.textContent = '엑셀을 분석하고 안전한 변경을 반영 중입니다...';

  const fd = new FormData();
  fd.append('file', files[0]);
  const res = await fetch('/api/sync/import', { method: 'POST', body: fd });
  const out = await res.json();
  if (!res.ok) {
    if (statusEl) statusEl.textContent = `[가져오기 실패] ${out.detail || '오류'}`;
    return;
  }

  _lastSyncBackupFile = out.backup_file || '';
  _pendingSyncRisks = out.pending_risks || [];
  _lastSyncProjectCode = out.project_code || null;

  const ins = out.applied?.inserted || 0;
  const upd = out.applied?.updated || 0;
  const risks = _pendingSyncRisks.length;
  if (statusEl) {
    statusEl.innerHTML = `✅ 즉시 반영 완료: <strong>추가 ${ins}건 · 변경 ${upd}건</strong>` +
      (risks ? ` | ⚠️ <strong style="color:#D9480F;">확인 필요 ${risks}건</strong>` : ' | 위험 변경 없음');
  }
  if (rollbackBtn) rollbackBtn.style.display = _lastSyncBackupFile ? 'inline-flex' : 'none';
  if (typeof logMessage === 'function') {
    logMessage(`[엑셀 가져오기] 추가 ${ins}건 / 변경 ${upd}건 / 확인 필요 ${risks}건`);
  }

  if (riskBox) {
    if (risks > 0) {
      riskBox.style.display = 'block';
      renderSyncRiskTable();
    } else {
      riskBox.style.display = 'none';
    }
  }
  // 화면 데이터 새로고침
  if (typeof loadDbTable === 'function') {
    await Promise.allSettled([loadDbTable('func'), loadDbTable('hr'), loadDbTable('ref'), loadDbTable('rfp'), loadDbTable('storyboard')]);
  }
  const inp = document.getElementById('syncImportFileInput');
  if (inp) inp.value = '';
}

function renderSyncRiskTable() {
  const tbody = document.getElementById('syncRiskTbody');
  if (!tbody) return;
  tbody.innerHTML = _pendingSyncRisks.map((r, idx) => {
    const reasonTxt = (r.reasons || []).map(x => `[${x.type}] ${x.msg}`).join('<br>');
    const diffTxt = Object.entries(r.diff_preview || {})
      .map(([k, v]) => `<b>${k}</b>: ${v.old || '(빈값)'} → ${v.new || '(빈값)'}`)
      .join('<br>');
    return `<tr>
      <td style="text-align:center;"><input type="checkbox" class="sync-risk-chk" data-idx="${idx}" /></td>
      <td>${r.sheet}</td>
      <td><code>${r.pk}</code></td>
      <td>${r.action}</td>
      <td style="font-size:11.5px; color:#C92A2A;">${reasonTxt}</td>
      <td style="font-size:11.5px;">${diffTxt || '-'}</td>
    </tr>`;
  }).join('');
}

async function applyCheckedSyncRisks() {
  const checked = [...document.querySelectorAll('.sync-risk-chk:checked')].map(el => _pendingSyncRisks[Number(el.dataset.idx)]);
  if (!checked.length) return alert('반영할 항목을 선택해 주세요.');
  const res = await fetch('/api/sync/apply-risks', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ items: checked, project_code: _lastSyncProjectCode })
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '위험 항목 반영 실패');
  if (out.backup_file) _lastSyncBackupFile = out.backup_file;
  const statusEl = document.getElementById('syncStatusBox');
  if (statusEl) {
    statusEl.innerHTML = `✅ 선택 항목 ${out.applied_count}건 추가 반영 완료` +
      (out.errors?.length ? ` (오류 ${out.errors.length}건)` : '');
  }
  const riskBox = document.getElementById('syncRiskWrap');
  if (riskBox) riskBox.style.display = 'none';
  _pendingSyncRisks = [];
  if (typeof loadDbTable === 'function') {
    await Promise.allSettled([loadDbTable('func'), loadDbTable('hr'), loadDbTable('ref'), loadDbTable('rfp'), loadDbTable('storyboard')]);
  }
}

async function rollbackLastSync() {
  if (!_lastSyncBackupFile) return;
  if (!confirm(`직전 백업(${_lastSyncBackupFile})으로 DB를 되돌리시겠습니까?`)) return;
  const res = await fetch('/api/sync/rollback', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ backup_file: _lastSyncBackupFile })
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '되돌리기 실패');
  const statusEl = document.getElementById('syncStatusBox');
  if (statusEl) statusEl.innerHTML = `↩ <strong>${out.restored_from}</strong> 시점으로 복구되었습니다.`;
  const rollbackBtn = document.getElementById('syncRollbackBtn');
  if (rollbackBtn) rollbackBtn.style.display = 'none';
  _lastSyncBackupFile = '';
  if (typeof logMessage === 'function') logMessage(`[엑셀 동기화 되돌리기] ${out.restored_from}`);
  if (typeof loadDbTable === 'function') {
    await Promise.allSettled([loadDbTable('func'), loadDbTable('hr'), loadDbTable('ref'), loadDbTable('rfp'), loadDbTable('storyboard')]);
  }
}

document.addEventListener('DOMContentLoaded', () => {
  refreshProjectSelector();
  loadAssetHealth(false);
});

/* Phase 1d: 자산 건강도 진단 모달 */
let _healthCache = null;

function openHealthModal() {
  const m = document.getElementById('assetHealthModal');
  if (m) m.style.display = 'flex';
  loadAssetHealth(true);
}
function closeHealthModal() {
  const m = document.getElementById('assetHealthModal');
  if (m) m.style.display = 'none';
}

async function loadAssetHealth(renderModal = false) {
  try {
    const res = await fetch('/api/health/assets');
    if (!res.ok) return;
    _healthCache = await res.json();
    const badge = document.getElementById('healthTopBadge');
    if (badge) badge.textContent = String(_healthCache.summary?.total_attention ?? 0);
    if (typeof updateToolsMenuBadge === 'function') updateToolsMenuBadge();
    if (!renderModal) return;

    const s = _healthCache.summary || {};
    const cards = [
      ['인증서 만료/누락', s.cert_issues, '#E03131'],
      ['누락 이미지', s.missing_images, '#D9480F'],
      ['축약본 미검수', s.short_text_gaps, '#E67700'],
      ['미검수 자산', s.unreviewed_assets, '#495057'],
      ['미연결(고아) 파일', s.orphan_images, '#495057'],
      ['제품 미연결 실적', s.unmapped_ref_products, '#1971C2'],
      ['재검증 주기 초과', s.stale_reviews, '#7048E8'],
      ['경쟁사 정보 재확인', s.stale_competitor_points, '#C2255C']
    ];
    const grid = document.getElementById('healthSummaryGrid');
    if (grid) {
      grid.innerHTML = cards.map(([lbl, val, clr]) =>
        `<div style="background:#F8F9FA; border:1px solid #E5E8EB; border-radius:8px; padding:10px 12px;">
           <div style="font-size:11.5px; color:#4E5968;">${lbl}</div>
           <div style="font-size:20px; font-weight:800; color:${val > 0 ? clr : '#0CA678'}; margin-top:2px;">${val ?? 0}</div>
         </div>`
      ).join('');
    }
    renderHealthDetail('cert_issues');
  } catch (e) {
    console.warn('[Health] 로드 실패:', e);
  }
}

function renderHealthDetail(key) {
  const box = document.getElementById('healthDetailBox');
  if (!box || !_healthCache) return;
  const rows = (_healthCache.details && _healthCache.details[key]) || [];
  if (!rows.length) {
    box.innerHTML = '<div style="padding:18px; text-align:center; color:#0CA678; font-weight:600;">✅ 해당 항목에 이상이 없습니다.</div>';
    return;
  }
  const cols = Object.keys(rows[0]);
  const thead = `<thead><tr>${cols.map(c => `<th>${c}</th>`).join('')}</tr></thead>`;
  const tbody = `<tbody>${rows.map(r => `<tr>${cols.map(c => `<td>${r[c] ?? ''}</td>`).join('')}</tr>`).join('')}</tbody>`;
  box.innerHTML = `<table class="db-table">${thead}${tbody}</table>`;
}

/* Phase 4: 자산 건강도 모달 빠른 정비 액션 */
async function exportMissingImagesExcelUi() {
  const res = await fetch('/api/cleanup/export-missing-excel', { method: 'POST' });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '제작요청표 추출 실패');
  alert(`누락 이미지 제작요청표를 생성했습니다.\n파일: Output_생성결과물/${out.file_name}\n(P0: ${out.counts?.P0 || 0}건 / P1: ${out.counts?.P1 || 0}건 / P2: ${out.counts?.P2 || 0}건)`);
  if (typeof refreshOutputDock === 'function') refreshOutputDock();
}

async function archiveDeprecatedOrphansUi() {
  const preRes = await fetch('/api/cleanup/archive-orphans', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ categories: ['deprecated_ref'], dry_run: true })
  });
  const pre = await preRes.json();
  if (!pre.target_count) return alert('격리할 구버전(deprecated/SG-NEW) 고아 이미지가 없습니다.');
  if (!confirm(`구버전 고아 이미지 ${pre.target_count}건을 삭제하지 않고 '99_구버전_백업/orphan_archive_*' 폴더로 안전 격리하시겠습니까?`)) return;
  const res = await fetch('/api/cleanup/archive-orphans', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ categories: ['deprecated_ref'], dry_run: false })
  });
  const out = await res.json();
  alert(`안전 격리 완료: ${out.moved_count}건 → 99_구버전_백업/${out.archive_name}`);
  await loadAssetHealth(true);
}

async function autoConfirmExistingAssetsUi() {
  const preRes = await fetch('/api/cleanup/confirm-existing-assets', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ dry_run: true })
  });
  const pre = await preRes.json();
  if (!pre.confirmable_count) return alert('자동 검수 가능한 실존 자산이 없습니다.');
  if (!confirm(`디스크에 실제 이미지가 존재하고 활성 기능에 연결된 미검수 자산 ${pre.confirmable_count}건을 '확인완료(자동)'로 일괄 처리하시겠습니까?`)) return;
  const res = await fetch('/api/cleanup/confirm-existing-assets', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ dry_run: false })
  });
  const out = await res.json();
  alert(`일괄 검수 완료: ${out.confirmed_count}건 확인완료 처리 (남은 미검수: ${out.remaining_count}건)`);
  await loadAssetHealth(true);
}
