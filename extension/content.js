// 다시보기 페이지 오른쪽 아래에 타임라인 편집 패널을 띄운다.
// 분석은 analyzer.js(CZT)가 하고, 영상은 페이지의 플레이어를 그대로 쓴다.
// 편집 동작과 단축키는 웹 편집기(song_timeline_web.py)와 같게 맞춘다.
(() => {
  const STYLE = `
    :host { all: initial; position: fixed; right: 16px; bottom: 16px; z-index: 2147483000;
            font: 13px/1.5 system-ui, "Noto Sans KR", sans-serif; color: #e7e9ec; }
    .box { width: 460px; max-width: calc(100vw - 32px); max-height: 82vh; display: flex; flex-direction: column;
           background: #1e2125; border: 1px solid #30353c; border-radius: 10px;
           box-shadow: 0 6px 24px rgba(0,0,0,.45); overflow: hidden; }
    .box.folded { width: auto; }
    .head { display: flex; align-items: center; gap: 6px; padding: 8px 10px; border-bottom: 1px solid #30353c; }
    .head b { flex: 1; font-size: 14px; white-space: nowrap; }
    .folded .head { border-bottom: 0; }
    .folded .body { display: none; }
    button { font: inherit; color: inherit; background: #2a2e34; border: 1px solid #3a4048; border-radius: 6px;
             padding: 3px 9px; cursor: pointer; white-space: nowrap; }
    button:hover { border-color: #2bb38a; }
    button.primary { background: #2bb38a; border-color: #2bb38a; color: #08130f; font-weight: 600; }
    button:disabled { opacity: .5; cursor: default; }
    .body { display: flex; flex-direction: column; min-height: 0; padding: 8px 10px; gap: 6px; }
    .bar { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    .grow { flex: 1; }
    #status { color: #9aa1ab; min-height: 1.5em; overflow-wrap: anywhere; }
    #status.error { color: #f0a94b; }
    progress { width: 100%; height: 6px; accent-color: #2bb38a; }
    [hidden] { display: none !important; }
    .muted { color: #9aa1ab; font-size: 12px; }
    label { cursor: pointer; }
    input[type=checkbox] { width: 14px; height: 14px; accent-color: #2bb38a; cursor: pointer; vertical-align: middle; margin: 0; }
    .scroll { overflow: auto; min-height: 0; border: 1px solid #30353c; border-radius: 8px; }
    table { width: 100%; border-collapse: collapse; }
    td { padding: 1px 4px; border-bottom: 1px solid #2a2e34; }
    tr:last-child td { border-bottom: 0; }
    tbody tr { cursor: pointer; }
    tr.selected td { background: #22332d; }
    td.num, td.len { color: #9aa1ab; font-variant-numeric: tabular-nums; width: 1%; white-space: nowrap; padding: 1px 6px; }
    td.chk { width: 1%; padding: 1px 6px; }
    td.start { width: 70px; }
    td input:not([type]) { width: 100%; box-sizing: border-box; padding: 3px 4px; border: 1px solid transparent;
             border-radius: 5px; background: transparent; color: inherit; font: inherit; }
    td.start input { font-variant-numeric: tabular-nums; }
    td input:not([type]):hover { border-color: #3a4048; }
    td input:not([type]):focus { border-color: #2bb38a; outline: none; background: #15171a; }
    td input.flag { color: #f0a94b; }
    td.act { width: 1%; }
    td.act button { padding: 0 6px; border-color: transparent; background: transparent; color: #9aa1ab; }
    tr.done td.num, tr.done td.len, tr.done td input { color: #7a828c; }
    #empty { text-align: center; color: #9aa1ab; padding: 16px 8px; }
    .keys { color: #9aa1ab; font-size: 12px; line-height: 1.8; }
    kbd { border: 1px solid #3a4048; border-bottom-width: 2px; border-radius: 4px; padding: 0 4px;
          background: #2a2e34; font: 11px ui-monospace, monospace; color: #e7e9ec; }
  `;
  const HTML = `
    <div class="box" id="box">
      <div class="head"><b>노래 타임라인</b>
        <button id="run" class="primary" title="이 브라우저에서 곡 시작 시각을 자동으로 찾습니다">자동 분석</button>
        <button id="fold" title="접기/펴기">–</button></div>
      <div class="body">
        <div id="status"></div>
        <progress id="progress" value="0" max="1" hidden></progress>
        <div class="bar">
          <button id="add" title="지금 보는 위치를 새 타임스탬프로 찍습니다 (A)">현재 위치에 추가</button>
          <button id="set" title="선택한 행의 시작 시각을 지금 보는 위치로 바꿉니다 (T)">선택 행을 현재 위치로</button>
          <button id="undo" title="마지막 편집을 되돌립니다 (Ctrl+Z)" disabled>되돌리기</button>
          <button id="sort">시간순 정렬</button>
        </div>
        <div class="bar muted">
          <span id="tally"></span><span class="grow"></span>
          <label><input type="checkbox" id="flagOnly"> '?' 행만</label>
          <label title="끄면 치지직 플레이어의 원래 단축키가 그대로 동작합니다"><input type="checkbox" id="keysOn" checked> 단축키</label>
        </div>
        <div class="scroll">
          <table><tbody id="rows"></tbody></table>
          <div id="empty">아직 타임스탬프가 없습니다.<br>[자동 분석]을 누르거나 [현재 위치에 추가]로 직접 찍으세요.</div>
        </div>
        <div class="bar">
          <button id="copy" title="타임라인 텍스트를 클립보드에 복사합니다">복사</button>
          <button id="load">불러오기</button>
          <button id="save" title="txt 파일로 저장합니다 (Ctrl+S)">저장</button>
          <span class="grow"></span>
          <button id="dump" hidden title="파이썬판과 비교할 수 있도록 0.5초 단위 레벨을 JSON으로 저장">레벨</button>
          <button id="help" title="단축키 보기">?</button>
          <input type="file" id="file" accept=".txt,text/plain" hidden>
        </div>
        <div class="keys" id="keys" hidden>
          <div><kbd>←</kbd> <kbd>→</kbd> 5초 · <kbd>Shift</kbd> 1초 · <kbd>Ctrl</kbd> 30초 · <kbd>↑</kbd> <kbd>↓</kbd> 이전/다음 행</div>
          <div><kbd>Space</kbd> 재생/정지 · <kbd>R</kbd> 선택 행 처음부터 · <kbd>[</kbd> <kbd>]</kbd> 속도 <span id="rate"></span></div>
          <div><kbd>T</kbd> 선택 행을 현재 위치로 · <kbd>A</kbd> 추가 · <kbd>Enter</kbd> 제목 입력 · <kbd>Delete</kbd> 삭제</div>
          <div><kbd>C</kbd> 확인하고 다음 행 · <kbd>N</kbd> 다음 '?' 행 (<kbd>Shift</kbd>+<kbd>N</kbd> 이전)</div>
          <div><kbd>Ctrl</kbd>+<kbd>Z</kbd> 되돌리기 · <kbd>Ctrl</kbd>+<kbd>S</kbd> 저장 · 글자를 입력하는 중에는 꺼집니다</div>
        </div>
      </div>
    </div>`;

  let host = null, root = null;
  let videoNo = null, title = '';
  let entries = [];           // {start, length, note, done}
  let selected = -1;
  let undoStack = [];
  let dirty = false;          // 파일로 저장하지 않은 변경이 있음
  let abort = null, levels = null;
  let draftTimer = null;
  const $ = id => root.getElementById(id);
  const isFlagged = e => e.note.startsWith('?');
  const fmtLen = s => s ? Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0') : '';

  function setStatus(text, isError) { $('status').textContent = text; $('status').className = isError ? 'error' : ''; }

  // ---- 페이지의 플레이어 ----
  function player() {
    // 광고가 따로 재생될 때가 있어, 가장 긴 영상을 본편으로 본다.
    let best = null;
    for (const v of document.querySelectorAll('video'))
      if (!best || (v.duration || 0) > (best.duration || 0)) best = v;
    return best;
  }
  function positionSec() { const v = player(); return v ? Math.floor(v.currentTime) : 0; }
  function seekTo(sec) {
    const v = player();
    if (!v) { setStatus('페이지에서 영상 플레이어를 찾지 못했습니다.', true); return; }
    v.currentTime = Math.max(0, v.duration ? Math.min(sec, v.duration - 0.5) : sec);
  }
  function seekBy(delta) { const v = player(); if (v) seekTo(v.currentTime + delta); }
  function togglePlay() { const v = player(); if (v) { if (v.paused) v.play().catch(() => {}); else v.pause(); } }
  function changeRate(step) {
    const v = player();
    if (!v) return;
    const rates = [0.5, 0.75, 1, 1.25, 1.5, 2, 3];
    let i = rates.indexOf(v.playbackRate);
    if (i < 0) i = 2;
    v.playbackRate = rates[Math.max(0, Math.min(rates.length - 1, i + step))];
    $('rate').textContent = v.playbackRate === 1 ? '' : '(지금 ' + v.playbackRate + '배속)';
    setStatus('재생 속도 ' + v.playbackRate + '배');
  }

  // ---- 임시 저장 ----
  // 목록을 바꿀 때마다 확장 프로그램 저장소에 영상별로 넣어 두어, 페이지를 닫아도 이어서 할 수 있다.
  const draftKey = no => 'draft:' + no;
  function writeDraft() {
    clearTimeout(draftTimer); draftTimer = null;
    if (!videoNo) return;
    try {
      if (entries.length) chrome.storage.local.set({[draftKey(videoNo)]: {entries, title, savedAt: Date.now()}});
      else chrome.storage.local.remove(draftKey(videoNo));
    } catch (e) { /* 확장 프로그램을 다시 불러온 뒤의 낡은 페이지에서는 저장소를 쓸 수 없다 */ }
  }
  function changed() {                     // 목록이 바뀔 때마다 부른다
    dirty = true;
    updateTally();
    clearTimeout(draftTimer);
    draftTimer = setTimeout(writeDraft, 400);
  }
  function updateTally() {
    if (!entries.length) { $('tally').textContent = ''; return; }
    const done = entries.filter(e => e.done).length, flagged = entries.filter(isFlagged).length;
    $('tally').textContent = '확인 ' + done + '/' + entries.length + (flagged ? " · '?' " + flagged + '개 남음' : '');
  }

  // ---- 분석 ----
  async function run() {
    if (abort) { abort.abort(); return; }
    if (entries.length && !confirm('지금 목록을 지우고 새로 분석할까요? (Ctrl+Z로 되돌릴 수 있습니다)')) return;
    const no = videoNo;
    abort = new AbortController();
    $('run').textContent = '취소';
    $('progress').hidden = false; $('progress').value = 0;
    setStatus('다시보기 정보를 가져오는 중...');
    const began = performance.now();
    try {
      const result = await CZT.analyzeVideo(no, {
        signal: abort.signal,
        onProgress: ({seconds, duration, bytes}) => {
          $('progress').max = duration; $('progress').value = seconds;
          setStatus('오디오 분석 중... ' + CZT.fmt(seconds) + ' / ' + CZT.fmt(duration) +
                    ' (' + (bytes / 1048576).toFixed(0) + ' MB 받음, 그동안 영상은 볼 수 있습니다)');
        },
      });
      if (no !== videoNo) return;          // 그 사이에 다른 영상으로 넘어갔다
      const elapsed = (performance.now() - began) / 1000;
      levels = {videoNo: no, threshold: result.threshold, elapsed, bytes: result.bytes, db: result.db};
      title = result.title || title;
      if (entries.length) remember();
      entries = result.entries; selected = -1; changed(); render();
      $('dump').hidden = false;
      const flagged = entries.filter(isFlagged).length;
      setStatus('구간 ' + entries.length + '개를 찾았습니다 (기준 ' + result.threshold.toFixed(1) + ' dB, ' +
                elapsed.toFixed(0) + '초 걸림).' + (flagged ? " '?' 표시 " + flagged + '개는 보고 확인하세요.' : ''));
    } catch (e) {
      if (e.name === 'AbortError') setStatus('분석을 취소했습니다.');
      else setStatus(e instanceof CZT.TimelineError ? e.message : '예상하지 못한 오류: ' + (e && e.message), true);
    } finally {
      abort = null;
      if (root) { $('run').textContent = '자동 분석'; $('progress').hidden = true; }
    }
  }

  // ---- 목록 ----
  function remember() {                    // 목록을 바꾸기 직전에 부른다
    undoStack.push(JSON.stringify({entries, selected}));
    if (undoStack.length > 100) undoStack.shift();
    $('undo').disabled = false;
  }
  function undo() {
    if (!undoStack.length) { setStatus('되돌릴 편집이 없습니다.'); return; }
    ({entries, selected} = JSON.parse(undoStack.pop()));
    $('undo').disabled = !undoStack.length;
    changed(); render();
    setStatus('마지막 편집을 되돌렸습니다.');
  }
  function needRow() {
    if (selected >= 0 && selected < entries.length) return true;
    setStatus('먼저 행을 선택하세요.', true);
    return false;
  }
  function deleteRow(i) {
    if (i < 0 || i >= entries.length) return;
    remember();
    entries.splice(i, 1);
    // 연달아 지우기 쉽도록 같은 자리의 다음 행을 선택해 둔다
    if (selected === i) selected = Math.min(i, entries.length - 1); else if (selected > i) selected--;
    changed(); render();
  }
  function noteInput(i) { return $('rows').children[i].querySelectorAll('input')[2]; }
  function editNote() {
    if (!needRow()) return;
    const input = noteInput(selected);
    input.focus(); input.select();
  }
  function replaySelected() {
    if (!needRow()) return;
    seekTo(entries[selected].start);
    const v = player();
    if (v) v.play().catch(() => {});
  }
  function toggleDone(i, advance) {
    if (i < 0 || i >= entries.length) { setStatus('먼저 행을 선택하세요.', true); return; }
    const e = entries[i];
    remember();
    e.done = !e.done;
    if (e.done && isFlagged(e)) e.note = '';   // 확인했으니 자동으로 붙은 의심 표시는 지운다
    changed(); render();
    if (e.done && advance) selectStep(1);
  }
  function nextFlagged(step) {
    const n = entries.length;
    for (let k = 1; k <= n; k++) {
      const i = (((selected < 0 ? (step > 0 ? -1 : 0) : selected) + step * k) % n + n) % n;
      if (isFlagged(entries[i])) { goTo(i); return; }
    }
    setStatus("'?' 표시가 남은 행이 없습니다.");
  }
  function goTo(i) {
    select(i); seekTo(entries[i].start);
    $('rows').children[i].scrollIntoView({block: 'nearest'});
  }
  function render() {
    const body = $('rows'), flagOnly = $('flagOnly').checked;
    body.textContent = '';
    entries.forEach((e, i) => {
      const tr = document.createElement('tr');
      tr.className = (i === selected ? 'selected ' : '') + (e.done ? 'done' : '');
      tr.hidden = flagOnly && !isFlagged(e) && i !== selected;
      tr.innerHTML = '<td class="chk"><input type="checkbox" title="확인함 (C)"></td><td class="num"></td>' +
                     '<td class="start"><input></td><td class="len"></td><td><input></td>' +
                     '<td class="act"><button title="이 행 삭제">×</button></td>';
      tr.children[1].textContent = i + 1;
      tr.children[3].textContent = fmtLen(e.length);
      const [doneInput, startInput, note] = tr.querySelectorAll('input');
      doneInput.checked = !!e.done;
      doneInput.onclick = ev => ev.stopPropagation();
      doneInput.onchange = () => toggleDone(i, false);
      startInput.value = CZT.fmt(e.start);
      note.value = e.note;
      note.placeholder = '곡 제목';
      if (isFlagged(e)) note.className = 'flag';
      startInput.onchange = () => {
        const sec = CZT.parseTime(startInput.value);
        if (sec === null) { startInput.value = CZT.fmt(e.start); setStatus('시작 시각은 1:23:45 형식으로 적어 주세요.', true); return; }
        if (sec === e.start) { startInput.value = CZT.fmt(e.start); return; }
        remember();
        e.start = sec; e.length = 0; changed(); render();   // 손으로 바꾸면 자동으로 잰 길이는 맞지 않는다
      };
      let noteBefore = e.note;
      note.onchange = () => {              // 제목 입력도 한 번에 되돌릴 수 있게
        if (e.note === noteBefore) return;
        const now = e.note; e.note = noteBefore; remember(); e.note = now; noteBefore = now;
      };
      note.oninput = () => { e.note = note.value; changed(); note.className = isFlagged(e) ? 'flag' : ''; };
      tr.querySelector('button').onclick = ev => { ev.stopPropagation(); deleteRow(i); };
      tr.onclick = () => { if (selected !== i) { select(i); seekTo(e.start); } };
      body.appendChild(tr);
    });
    $('empty').hidden = entries.length > 0;
    updateTally();
  }
  function select(i) {                     // 표를 다시 그리지 않는다 (누른 입력칸의 포커스를 지키려고)
    selected = i;
    const flagOnly = $('flagOnly').checked;
    [...$('rows').children].forEach((tr, n) => {
      tr.classList.toggle('selected', n === i);
      tr.hidden = flagOnly && !isFlagged(entries[n]) && n !== i;
    });
  }
  function selectStep(step) {              // 위/아래 방향키: 이전/다음 행으로 가서 그 시각을 본다
    const flagOnly = $('flagOnly').checked;
    let i = selected < 0 ? (step > 0 ? -1 : entries.length) : selected;
    do { i += step; } while (i >= 0 && i < entries.length && flagOnly && !isFlagged(entries[i]));
    if (i >= 0 && i < entries.length) goTo(i);
  }
  function addAtPosition() {
    const sec = positionSec();
    remember();
    let i = 0;
    while (i < entries.length && entries[i].start <= sec) i++;
    entries.splice(i, 0, {start: sec, length: 0, note: ''});
    selected = i; changed(); render();
    const input = noteInput(i);
    input.focus(); input.scrollIntoView({block: 'nearest'});
  }
  function setSelectedToPosition() {
    if (!needRow()) return;
    remember();
    entries[selected].start = positionSec(); entries[selected].length = 0; changed(); render();
    setStatus((selected + 1) + '번 행의 시작을 ' + CZT.fmt(entries[selected].start) + '(으)로 바꿨습니다.');
  }
  function sortRows() {
    remember();
    const current = entries[selected];
    entries.sort((a, b) => a.start - b.start);
    selected = entries.indexOf(current); changed(); render();
  }

  // ---- 파일 ----
  function download(name, text, type) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], {type}));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  }
  function save() {
    if (!entries.length) { setStatus('저장할 타임스탬프가 없습니다.', true); return; }
    const name = (title || 'chzzk-' + videoNo).replace(/[\\/:*?"<>|\n]/g, '');
    download(name + ' 타임라인.txt', CZT.formatEntries(entries), 'text/plain;charset=utf-8');
    dirty = false;
    setStatus('타임라인 파일을 내려받았습니다.');
  }
  function load(file) {
    if (!file) return;
    if (entries.length && dirty && !confirm('저장하지 않은 목록을 버리고 불러올까요?')) return;
    file.text().then(text => {
      const loaded = CZT.parseEntries(text);
      if (!loaded.length) { setStatus('타임스탬프 줄을 찾지 못했습니다.', true); return; }
      if (entries.length) remember();
      entries = loaded; selected = -1; changed(); dirty = false; render();
      setStatus(loaded.length + '개를 불러왔습니다: ' + file.name);
    });
  }
  function copy() {
    if (!entries.length) { setStatus('복사할 타임스탬프가 없습니다.', true); return; }
    navigator.clipboard.writeText(CZT.formatEntries(entries))
      .then(() => setStatus('타임라인을 복사했습니다.'), () => setStatus('복사하지 못했습니다.', true));
  }

  // ---- 키보드 ----
  // 페이지(치지직 플레이어)보다 먼저 받아서 처리한다. 패널 안에서 글자를 입력할 때는
  // 누른 키가 플레이어 단축키로 새지 않게 막기만 한다.
  function isTyping(el) {
    return !!el && ((el.tagName === 'INPUT' && !['checkbox', 'radio', 'button', 'range', 'file'].includes(el.type)) ||
                    el.tagName === 'TEXTAREA' || el.tagName === 'SELECT' || el.isContentEditable);
  }
  function onKey(e) {
    if (!host) return;
    const path = e.composedPath(), el = path[0], inPanel = path.includes(host);
    if (e.type !== 'keydown') { if (inPanel) e.stopPropagation(); return; }
    const typing = isTyping(el);
    if (typing && !inPanel) return;                       // 채팅 입력 등 페이지의 입력칸
    if (!inPanel && !$('keysOn').checked) return;
    const handled = () => { e.preventDefault(); e.stopImmediatePropagation(); };
    if (e.ctrlKey && e.code === 'KeyS') { handled(); save(); return; }
    if (e.ctrlKey && e.code === 'KeyZ' && !typing) { handled(); undo(); return; }
    if (typing) {
      if ((e.key === 'Escape' || e.key === 'Enter') && el.closest('#rows')) el.blur();
      e.stopPropagation();
      return;
    }
    if (e.altKey || e.metaKey) return;
    const onButton = el.tagName === 'BUTTON' || (el.tagName === 'INPUT' && el.type === 'checkbox');
    const step = e.ctrlKey ? 30 : e.shiftKey ? 1 : 5;
    if (e.key === 'ArrowLeft') seekBy(-step);
    else if (e.key === 'ArrowRight') seekBy(step);
    else if (e.key === 'ArrowUp') selectStep(-1);
    else if (e.key === 'ArrowDown') selectStep(1);
    else if (e.key === ' ' && !onButton) togglePlay();
    else if (e.ctrlKey) return;
    // 글자 키는 한글 입력 상태에서도 되도록 자판 위치(code)로 본다
    else if (e.code === 'KeyT') setSelectedToPosition();
    else if (e.code === 'KeyC') toggleDone(selected, true);
    else if (e.code === 'KeyN') nextFlagged(e.shiftKey ? -1 : 1);
    else if (e.code === 'KeyA') addAtPosition();
    else if (e.code === 'KeyR') replaySelected();
    else if (e.key === 'Delete') deleteRow(selected);
    else if (e.key === 'Enter' && !onButton) editNote();
    else if (e.code === 'BracketLeft') changeRate(-1);
    else if (e.code === 'BracketRight') changeRate(1);
    else { if (inPanel) e.stopPropagation(); return; }
    handled();
  }
  for (const type of ['keydown', 'keyup', 'keypress']) window.addEventListener(type, onKey, true);
  window.addEventListener('pagehide', writeDraft);
  window.addEventListener('beforeunload', e => { if (abort) { e.preventDefault(); e.returnValue = ''; } });

  // ---- 패널 ----
  function mount(no) {
    videoNo = no; title = ''; entries = []; selected = -1; undoStack = []; dirty = false; levels = null;
    host = document.createElement('div');
    host.id = 'czt-panel';
    root = host.attachShadow({mode: 'open'});
    root.innerHTML = '<style>' + STYLE + '</style>' + HTML;
    $('run').onclick = run;
    $('fold').onclick = () => $('box').classList.toggle('folded');
    $('add').onclick = addAtPosition;
    $('set').onclick = setSelectedToPosition;
    $('undo').onclick = undo;
    $('sort').onclick = sortRows;
    $('flagOnly').onchange = render;
    $('copy').onclick = copy;
    $('save').onclick = save;
    $('load').onclick = () => $('file').click();
    $('file').onchange = e => { load(e.target.files[0]); e.target.value = ''; };
    $('help').onclick = () => { $('keys').hidden = !$('keys').hidden; };
    $('dump').onclick = () => download('czt-' + levels.videoNo + '.json', JSON.stringify({
      ...levels, entries, db: Array.from(levels.db, v => Math.round(v * 1000) / 1000)}), 'application/json');
    $('keysOn').onchange = () => chrome.storage.local.set({keysOn: $('keysOn').checked});
    document.documentElement.appendChild(host);
    render();
    setStatus('[자동 분석]을 누르면 이 브라우저에서 곡 시작 시각을 찾습니다.');
    chrome.storage.local.get([draftKey(no), 'keysOn'], saved => {
      if (no !== videoNo || !root) return;
      if (saved.keysOn === false) $('keysOn').checked = false;
      const draft = saved[draftKey(no)];
      if (draft && Array.isArray(draft.entries) && draft.entries.length && !entries.length) {
        entries = draft.entries; title = draft.title || title; render();
        setStatus('임시 저장된 목록 ' + entries.length + '개를 불러왔습니다. 이어서 작업하세요.');
      }
    });
    CZT.videoInfo(no).then(info => { if (no === videoNo && !title) title = info.title; }, () => {});
  }
  function unmount() {
    writeDraft();
    if (abort) abort.abort();
    if (host) host.remove();
    host = root = null; videoNo = null;
  }

  // 치지직은 페이지를 새로 받지 않고 주소만 바꾸므로(SPA) 주기적으로 주소를 본다.
  function sync() {
    const no = CZT.parseVideoNo(location.href);
    if (no === videoNo) return;
    unmount();
    if (no) mount(no);
  }
  sync();
  setInterval(sync, 1000);
})();
