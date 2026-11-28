// 다시보기 페이지 오른쪽 아래에 시험용 패널을 띄운다.
// 분석은 analyzer.js(CZT)가 하고, 여기서는 버튼과 결과 목록만 다룬다.
(() => {
  const STYLE = `
    :host { all: initial; position: fixed; right: 16px; bottom: 16px; z-index: 2147483000;
            font: 13px/1.5 system-ui, "Noto Sans KR", sans-serif; color: #e7e9ec; }
    .box { width: 340px; max-height: 70vh; display: flex; flex-direction: column; background: #1e2125;
           border: 1px solid #30353c; border-radius: 10px; box-shadow: 0 6px 24px rgba(0,0,0,.45); overflow: hidden; }
    .head { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-bottom: 1px solid #30353c; }
    .head b { flex: 1; font-size: 14px; }
    button { font: inherit; color: inherit; background: #2a2e34; border: 1px solid #3a4048; border-radius: 6px;
             padding: 4px 10px; cursor: pointer; }
    button:hover { border-color: #2bb38a; }
    button.primary { background: #2bb38a; border-color: #2bb38a; color: #08130f; font-weight: 600; }
    button:disabled { opacity: .5; cursor: default; }
    .body { padding: 8px 10px; overflow: auto; }
    .body[hidden] { display: none; }
    #status { color: #9aa1ab; min-height: 1.5em; overflow-wrap: anywhere; }
    #status.error { color: #f0a94b; }
    progress { width: 100%; height: 6px; accent-color: #2bb38a; }
    progress[hidden] { display: none; }
    ol { list-style: none; margin: 8px 0 0; padding: 0; }
    li { display: flex; gap: 8px; padding: 3px 6px; border-radius: 6px; cursor: pointer; font-variant-numeric: tabular-nums; }
    li:hover { background: #22332d; }
    li .n { color: #9aa1ab; min-width: 1.6em; text-align: right; }
    li .len { color: #9aa1ab; }
    li .note { color: #f0a94b; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .tools { display: flex; gap: 6px; margin-top: 8px; }
    .tools[hidden] { display: none; }
  `;
  const HTML = `
    <div class="box">
      <div class="head"><b>노래 타임라인 (테스트)</b>
        <button id="run" class="primary">분석</button><button id="fold" title="접기/펴기">–</button></div>
      <div class="body" id="body">
        <div id="status">[분석]을 누르면 이 브라우저에서 곡 시작 시각을 찾습니다.</div>
        <progress id="progress" value="0" max="1" hidden></progress>
        <ol id="list"></ol>
        <div class="tools" id="tools" hidden>
          <button id="copy">타임라인 복사</button><button id="dump" title="파이썬판과 비교할 수 있도록 0.5초 단위 레벨을 JSON으로 저장">레벨 내려받기</button>
        </div>
      </div>
    </div>`;

  let host = null, root = null, abort = null, result = null, shownFor = null;
  const $ = id => root.getElementById(id);

  function setStatus(text, isError) { $('status').textContent = text; $('status').className = isError ? 'error' : ''; }

  function seek(sec) {
    const video = document.querySelector('video');
    if (!video) { setStatus('페이지에서 영상 플레이어를 찾지 못했습니다.', true); return; }
    video.currentTime = sec;
    video.play().catch(() => {});
  }

  function showResult() {
    const list = $('list');
    list.textContent = '';
    result.entries.forEach((e, i) => {
      const li = document.createElement('li');
      for (const [cls, text] of [['n', i + 1], ['', CZT.fmt(e.start)],
                                 ['len', Math.floor(e.length / 60) + ':' + String(e.length % 60).padStart(2, '0')],
                                 ['note', e.note]]) {
        const span = document.createElement('span');
        span.className = cls; span.textContent = text;
        li.appendChild(span);
      }
      li.title = e.note;
      li.onclick = () => seek(e.start);
      list.appendChild(li);
    });
    $('tools').hidden = false;
  }

  async function run() {
    if (abort) { abort.abort(); return; }
    const videoNo = CZT.parseVideoNo(location.href);
    abort = new AbortController();
    result = null;
    $('run').textContent = '취소';
    $('list').textContent = ''; $('tools').hidden = true;
    $('progress').hidden = false; $('progress').value = 0;
    setStatus('다시보기 정보를 가져오는 중...');
    const began = performance.now();
    try {
      result = await CZT.analyzeVideo(videoNo, {
        signal: abort.signal,
        onProgress: ({seconds, duration, bytes}) => {
          $('progress').max = duration;
          $('progress').value = seconds;
          setStatus('오디오 분석 중... ' + CZT.fmt(seconds) + ' (' + (bytes / 1048576).toFixed(0) + ' MB 받음)');
        },
      });
      result.videoNo = videoNo;
      result.elapsed = (performance.now() - began) / 1000;
      const flagged = result.entries.filter(e => e.note.startsWith('?')).length;
      setStatus('구간 ' + result.entries.length + '개 (기준 ' + result.threshold.toFixed(1) + ' dB' +
                (flagged ? ", '?' " + flagged + '개' : '') + '). ' + CZT.fmt(result.duration) + ' 영상을 ' +
                result.elapsed.toFixed(0) + '초에 분석, ' + (result.bytes / 1048576).toFixed(0) + ' MB 받음.');
      showResult();
    } catch (e) {
      if (e.name === 'AbortError') setStatus('분석을 취소했습니다.');
      else setStatus(e instanceof CZT.TimelineError ? e.message : '예상하지 못한 오류: ' + (e && e.message), true);
    } finally {
      abort = null;
      $('run').textContent = '분석';
      $('progress').hidden = true;
    }
  }

  function download(name, text, type) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], {type}));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  }

  function mount() {
    host = document.createElement('div');
    host.id = 'czt-panel';
    root = host.attachShadow({mode: 'open'});
    root.innerHTML = '<style>' + STYLE + '</style>' + HTML;
    $('run').onclick = run;
    $('fold').onclick = () => { $('body').hidden = !$('body').hidden; };
    $('copy').onclick = () => navigator.clipboard.writeText(CZT.formatEntries(result.entries))
      .then(() => setStatus('타임라인을 복사했습니다.'), () => setStatus('복사하지 못했습니다.', true));
    $('dump').onclick = () => download('czt-' + result.videoNo + '.json', JSON.stringify({
      videoNo: result.videoNo, threshold: result.threshold, entries: result.entries,
      elapsed: result.elapsed, bytes: result.bytes, db: Array.from(result.db, v => Math.round(v * 1000) / 1000),
    }), 'application/json');
    document.documentElement.appendChild(host);
  }

  // 치지직은 페이지를 새로 받지 않고 주소만 바꾸므로(SPA) 주기적으로 주소를 본다.
  function sync() {
    const videoNo = CZT.parseVideoNo(location.href);
    if (videoNo === shownFor) return;
    shownFor = videoNo;
    if (abort) abort.abort();
    if (host) { host.remove(); host = root = null; }
    if (videoNo) mount();
  }
  sync();
  setInterval(sync, 1000);
})();
