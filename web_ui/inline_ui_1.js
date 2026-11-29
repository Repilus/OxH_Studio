/* ================= [STEP 1] 인터랙티브 블루프린트 제어 (FLOW 1 ~ 9 · 텍스트 외부 분리 v0.2) ================= */
let BP_FLOW_DATA = {
  1: { tab: 'feature_db', badge: 'FLOW 1', title: '기능 ID DB 관리', engine: '', input: '', proc: '', output: '', rule: '' }
};

async function loadBpFlowTextData() {
  try {
    const res = await fetch('/static/texts/bp_flow_guide.json?v=0.2');
    if (res.ok) {
      BP_FLOW_DATA = await res.json();
    }
  } catch (err) {
    console.warn('[TextLoader] bp_flow_guide.json 로드 실패(기본 폴백 유지):', err);
  }
}

function selectBpNode(flowNo) {
  const data = BP_FLOW_DATA[flowNo] || BP_FLOW_DATA[String(flowNo)];
  if (!data) return;

  document.querySelectorAll('.bp-node').forEach(el => {
    el.classList.toggle('active', Number(el.dataset.flow) === Number(flowNo));
  });

  const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v || ''; };
  setTxt('bpInspBadge', data.badge);
  setTxt('bpInspTitle', data.title);
  setTxt('bpInspEngine', data.engine);
  setTxt('bpInspIn', data.input);
  setTxt('bpInspProc', data.proc);
  setTxt('bpInspOut', data.output);
  setTxt('bpInspRule', data.rule);

  const jumpBtn = document.getElementById('bpJumpBtn');
  if (jumpBtn) {
    jumpBtn.textContent = `${flowNo}번 작업 화면으로 바로 이동 ▶`;
    jumpBtn.onclick = () => switchTab(data.tab);
  }
}

function toggleBpDrawer(drawerId) {
  const target = document.getElementById(drawerId);
  if (!target) return;
  const isOpen = target.classList.contains('open');
  ['bpOnboardingBox', 'bpBentoBox'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.classList.remove('open');
  });
  if (!isOpen) target.classList.add('open');
}

function toggleBpCheck(idx) {
  const key = 'odt_bp_check_' + idx;
  const nextState = localStorage.getItem(key) !== '1';
  localStorage.setItem(key, nextState ? '1' : '0');
  renderBpChecks();
}

function renderBpChecks() {
  [1, 2, 3].forEach(idx => {
    const el = document.getElementById('bpChk' + idx);
    if (el) el.classList.toggle('done', localStorage.getItem('odt_bp_check_' + idx) === '1');
  });
}

document.addEventListener('DOMContentLoaded', () => {
  renderBpChecks();
  loadBpFlowTextData();
});
