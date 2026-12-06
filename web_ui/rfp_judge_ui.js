/* Phase 2a: Tab 6 로컬 1차 판단 엔진 연동 (AI 없이 결정론적 1차 매핑 + 4중 근거 + 모호항목 AI 보완 프롬프트) */
let _lastLocalJudgeResult = null;

async function runLocalRfpJudgment() {
  const box = document.getElementById('localJudgeSummaryBar');
  if (box) {
    box.style.display = 'block';
    box.innerHTML = '⚡ 로컬 1차 판단 엔진 실행 중 (동의어·독소조항 룰북 + 기능/컴플라이언스/인증/실적 4중 대조)...';
  }
  try {
    const res = await fetch('/api/rfp/judge-project', { method: 'POST' });
    const out = await res.json();
    if (!res.ok) {
      if (box) box.innerHTML = `<span style="color:#E03131;">[실행 실패] ${out.detail || '오류'}</span>`;
      return;
    }
    _lastLocalJudgeResult = out;
    const s = out.summary || {};
    if (!s.total) {
      if (box) box.innerHTML = '현재 작업 사업에 등록된 [RFP_요구사항]이 없습니다. 7번 탭에서 요구사항을 먼저 등록하거나 1단계 AI 프롬프트를 사용해 주세요.';
      return;
    }

    if (box) {
      box.innerHTML = `
        <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
          <div>
            <strong>⚡ 로컬 1차 판단 완료 (${out.project_code} · 총 ${s.total}건)</strong> —
            수용 <b>${s['수용'] || 0}</b> · 부분수용 <b>${s['부분수용'] || 0}</b> · 협의필요 <b style="color:#D9480F;">${s['협의필요'] || 0}</b> · 미지원 <b style="color:#C92A2A;">${s['미지원'] || 0}</b>
            | 위험 <b style="color:#E03131;">${s.risk_high || 0}</b> · 주의 <b>${s.risk_warn || 0}</b>
            | AI 보완 대상 <b style="color:#1971C2;">${s.needs_ai_review || 0}건</b>
          </div>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            <button type="button" class="btn-outline" style="padding:4px 10px; font-size:11.5px;" onclick="toggleLocalEvidencePanel()">🔎 4중 근거 상세</button>
            <button type="button" class="btn-run" style="padding:4px 10px; font-size:11.5px;" onclick="copyLocalAiFollowupPrompt()">📋 모호·위험 ${s.needs_ai_review || 0}건만 AI 보완 복사</button>
          </div>
        </div>`;
    }

    // 기존 6번 탭 2단계 매칭 테이블에 10열 TSV 즉시 주입
    const rawInp = document.getElementById('rfiRawInput');
    if (rawInp && out.rfi_tsv) {
      rawInp.value = out.rfi_tsv;
      if (typeof parseAndRenderRfiInput === 'function') {
        parseAndRenderRfiInput();
      }
    }
    renderLocalEvidenceTable();
    if (typeof logMessage === 'function') {
      logMessage(`[로컬 1차 판단] ${out.project_code} 총 ${s.total}건 완료 (AI 보완 대상 ${s.needs_ai_review || 0}건)`);
    }
  } catch (e) {
    if (box) box.innerHTML = `<span style="color:#E03131;">[오류] ${e.message}</span>`;
  }
}

function toggleLocalEvidencePanel() {
  const el = document.getElementById('localJudgeEvidencePanel');
  if (!el) return;
  el.style.display = el.style.display === 'none' ? 'block' : 'none';
}

function renderLocalEvidenceTable() {
  const tbody = document.getElementById('localJudgeEvidenceTbody');
  if (!tbody || !_lastLocalJudgeResult) return;
  const items = _lastLocalJudgeResult.items || [];
  tbody.innerHTML = items.map(it => {
    const c1 = it.candidates?.[0] ? `${it.candidates[0].code} (${it.candidates[0].score})` : '-';
    const comps = (it.compliance_refs || []).map(c => `${c.control_code}`).join(', ') || '-';
    const certs = (it.cert_refs || []).map(c => `${c.code}[${c.expiry_status}]`).join(', ') || '-';
    const refTxt = it.ref_evidence ? `${(it.ref_evidence.sectors || []).join('/')} ${it.ref_evidence.matched_count}건` : '-';
    const aiTag = it.needs_ai_review ? '<span style="color:#1971C2; font-weight:700;">AI보완</span>' : '로컬확정';
    return `<tr>
      <td><code>${it.req_code}</code></td>
      <td>${it.req_name}</td>
      <td><b>${it.final_decision || it.local_decision}</b> <small>(${it.confidence})</small></td>
      <td>${it.risk_level}</td>
      <td><code>${c1}</code></td>
      <td style="font-size:11.5px;">${comps}</td>
      <td style="font-size:11.5px;">${certs}</td>
      <td style="font-size:11.5px;">${refTxt}</td>
      <td>${aiTag}</td>
    </tr>`;
  }).join('');
}

async function copyLocalAiFollowupPrompt() {
  if (!_lastLocalJudgeResult?.ai_followup_prompt) return alert('먼저 [로컬 1차 판단 실행]을 눌러 주세요.');
  const txt = _lastLocalJudgeResult.ai_followup_prompt;
  if (typeof copyTextWithToast === 'function') {
    copyTextWithToast(txt, '모호·위험 항목 전용 AI 보완 프롬프트가 복사되었습니다!');
  } else {
    await navigator.clipboard.writeText(txt);
    alert('모호·위험 항목 전용 AI 보완 프롬프트가 복사되었습니다!');
  }
}
