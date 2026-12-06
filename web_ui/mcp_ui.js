/* Phase 2c: 상단바 통합 [🛠️ 도구 ▾] 드롭다운 + 선택형 로컬 MCP 자가 설정 & 초안 검수함 UI */
let _mcpConfigCache = null;
let _mcpPendingCount = 0;

function _escMcp(v) {
  return String(v ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/* 상단바 [🛠️ 도구 ▾] 드롭다운 토글 & 합산 배지 */
function toggleToolsDropdown(ev) {
  if (ev) ev.stopPropagation();
  const menu = document.getElementById('toolsDropdownMenu');
  if (!menu) return;
  menu.style.display = menu.style.display === 'block' ? 'none' : 'block';
}

function closeToolsDropdown() {
  const menu = document.getElementById('toolsDropdownMenu');
  if (menu) menu.style.display = 'none';
}

document.addEventListener('click', (e) => {
  const wrap = document.getElementById('toolsDropdownWrap');
  if (wrap && !wrap.contains(e.target)) closeToolsDropdown();
});

function updateToolsMenuBadge() {
  const healthCnt = Number(document.getElementById('healthTopBadge')?.textContent || 0) || 0;
  const mcpBadge = document.getElementById('mcpStagingBadge');
  if (mcpBadge) {
    mcpBadge.textContent = String(_mcpPendingCount);
    mcpBadge.style.display = _mcpPendingCount > 0 ? 'inline-flex' : 'none';
  }
  const total = healthCnt + _mcpPendingCount;
  const totalEl = document.getElementById('toolsTotalBadge');
  if (totalEl) {
    totalEl.textContent = String(total);
    totalEl.style.display = total > 0 ? 'inline-flex' : 'none';
  }
}

/* AI·MCP 모달 열기/닫기 및 서브뷰 전환 */
function openMcpModal(initialView = 'setup') {
  closeToolsDropdown();
  const m = document.getElementById('mcpModal');
  if (m) m.style.display = 'flex';
  switchMcpView(initialView);
  loadMcpConfig(true);
}

function closeMcpModal() {
  const m = document.getElementById('mcpModal');
  if (m) m.style.display = 'none';
}

function switchMcpView(view) {
  const sv = document.getElementById('mcpSetupView');
  const iv = document.getElementById('mcpStagingView');
  const bs = document.getElementById('mcpTabSetupBtn');
  const bi = document.getElementById('mcpTabStagingBtn');
  if (sv) sv.style.display = view === 'setup' ? 'block' : 'none';
  if (iv) iv.style.display = view === 'staging' ? 'block' : 'none';
  if (bs) bs.className = view === 'setup' ? 'btn-run' : 'btn-outline';
  if (bi) bi.className = view === 'staging' ? 'btn-run' : 'btn-outline';
  if (view === 'staging') loadMcpStagingList();
}

async function loadMcpConfig(renderModal = false) {
  try {
    const res = await fetch('/api/mcp/config');
    if (!res.ok) return;
    _mcpConfigCache = await res.json();
    _mcpPendingCount = Number(_mcpConfigCache.pending_staging_count || 0);
    updateToolsMenuBadge();
    if (!renderModal) return;

    const mode = _mcpConfigCache.mode || 'chat_only';
    const r1 = document.getElementById('mcpModeChat');
    const r2 = document.getElementById('mcpModeLocal');
    if (r1) r1.checked = mode === 'chat_only';
    if (r2) r2.checked = mode === 'local_mcp';

    const modeBadge = document.getElementById('mcpCurrentModeBadge');
    if (modeBadge) {
      modeBadge.textContent = mode === 'local_mcp' ? '루트 2: 로컬 MCP 연동 활성' : '루트 1: 채팅창 복사·붙여넣기 (기본)';
      modeBadge.style.background = mode === 'local_mcp' ? '#E7F5FF' : '#F1F3F5';
      modeBadge.style.color = mode === 'local_mcp' ? '#1971C2' : '#495057';
    }

    const jsonBox = document.getElementById('mcpStandardJsonBox');
    if (jsonBox) jsonBox.value = _mcpConfigCache.snippets?.standard_json || '';
    const cliBox = document.getElementById('mcpCliCmdBox');
    if (cliBox) cliBox.value = _mcpConfigCache.snippets?.cli_command || '';

    const toolsTbody = document.getElementById('mcpToolsTbody');
    if (toolsTbody) {
      toolsTbody.innerHTML = (_mcpConfigCache.tools || []).map(t => {
        const clr = t.access === '초안 격리' ? '#D9480F' : '#1971C2';
        return `<tr>
          <td><code>${_escMcp(t.name)}</code></td>
          <td><span style="color:${clr}; font-weight:700; font-size:11px;">${_escMcp(t.access)}</span></td>
          <td>${_escMcp(t.desc)}</td>
        </tr>`;
      }).join('');
    }
  } catch (e) {
    console.warn('[MCP] 설정 로드 실패:', e);
  }
}

async function saveMcpMode(mode) {
  const res = await fetch('/api/mcp/mode', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode }),
  });
  if (!res.ok) return alert('연동 모드 저장 실패');
  await loadMcpConfig(true);
}

async function copyMcpJsonSnippet() {
  const txt = document.getElementById('mcpStandardJsonBox')?.value || '';
  if (!txt) return;
  await navigator.clipboard.writeText(txt);
  alert('로컬 MCP 설정 JSON을 복사했습니다.\nLM Studio · Claude Desktop · Cursor · Antigravity의 MCP 설정 파일에 붙여넣으세요.');
}

async function runMcpSelfTestUi() {
  const box = document.getElementById('mcpSelfTestResult');
  if (box) {
    box.style.display = 'block';
    box.innerHTML = '로컬 <code>mcp_server.py</code> 핸드셰이크 점검 중...';
  }
  const res = await fetch('/api/mcp/self-test', { method: 'POST' });
  const out = await res.json();
  if (!box) return;
  if (out.ok) {
    box.style.background = '#EBFBEE';
    box.style.borderColor = '#8CE99A';
    box.style.color = '#2B8A3E';
    box.innerHTML = `✅ <b>정상 동작 확인!</b> (${_escMcp(out.server_info?.name || 'oxh-studio-mcp')} · 프로토콜 ${_escMcp(out.protocol_version)} · 도구 <b>${out.tool_count}종</b> 준비 완료)`;
  } else {
    box.style.background = '#FFF5F5';
    box.style.borderColor = '#FFA8A8';
    box.style.color = '#C92A2A';
    box.innerHTML = `❌ <b>점검 실패:</b> ${_escMcp(out.error || '알 수 없는 오류')}`;
  }
}

async function loadMcpStagingList() {
  const box = document.getElementById('mcpStagingListBox');
  if (!box) return;
  box.innerHTML = '<div style="padding:14px; color:#64748B; font-size:12px;">불러오는 중...</div>';
  const res = await fetch('/api/mcp/staging?status=pending');
  if (!res.ok) return;
  const out = await res.json();
  const items = out.items || [];
  _mcpPendingCount = items.length;
  updateToolsMenuBadge();

  if (!items.length) {
    box.innerHTML = '<div style="padding:20px; text-align:center; color:#0CA678; font-size:12.5px; font-weight:600;">✅ 승인 대기 중인 AI·MCP 초안이 없습니다.</div>';
    return;
  }
  box.innerHTML = items.map(it => {
    const typeLabel = it.entity_type === 'competitor_point' ? '경쟁사 비교 포인트' : '기능 DB 초안';
    const preview = JSON.stringify(it.payload || {}, null, 2);
    return `<div style="border:1px solid #E5E8EB; border-radius:8px; padding:10px 12px; margin-bottom:8px; background:#fff;">
      <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
        <div>
          <span style="background:#FFF4E6; color:#D9480F; font-size:11px; font-weight:700; padding:1px 6px; border-radius:4px;">${typeLabel}</span>
          <strong style="margin-left:6px; font-size:12.5px;">${_escMcp(it.title)}</strong>
          <span style="font-size:11px; color:#64748B; margin-left:6px;">${_escMcp(it.created_at)}</span>
        </div>
        <div style="display:flex; gap:6px;">
          <button type="button" class="btn-run" style="padding:3px 9px; font-size:11.5px;" onclick="approveMcpStaging(${it.id})">✅ 승인 반영</button>
          <button type="button" class="btn-danger" style="padding:3px 9px; font-size:11.5px;" onclick="rejectMcpStaging(${it.id})">✕ 거절</button>
        </div>
      </div>
      <pre style="margin:6px 0 0; background:#F8FAFC; border:1px solid #E2E8F0; border-radius:6px; padding:6px 8px; font-size:11px; max-height:120px; overflow:auto;">${_escMcp(preview)}</pre>
    </div>`;
  }).join('');
}

async function approveMcpStaging(id) {
  const res = await fetch(`/api/mcp/staging/${id}/approve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reviewer_note: '' }),
  });
  const out = await res.json();
  if (!res.ok) return alert(out.detail || '승인 반영 실패');
  alert('검수 승인되어 마스터 DB에 안전하게 반영되었습니다.');
  await loadMcpStagingList();
  if (typeof loadAssetHealth === 'function') loadAssetHealth(false);
}

async function rejectMcpStaging(id) {
  if (!confirm('이 초안을 거절(폐기)하시겠습니까?')) return;
  const res = await fetch(`/api/mcp/staging/${id}/reject`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ reviewer_note: '실무자 거절' }),
  });
  if (!res.ok) return alert('거절 처리 실패');
  await loadMcpStagingList();
}

document.addEventListener('DOMContentLoaded', () => {
  loadMcpConfig(false);
});
