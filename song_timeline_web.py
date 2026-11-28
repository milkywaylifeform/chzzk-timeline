#!/usr/bin/env python3
"""노래방송 타임라인 편집기 - 웹 버전.

작은 웹 서버를 띄우고, 브라우저에서 다시보기 주소를 넣어 곡 시작 시각을
자동으로 찾고, 페이지 안에서 영상을 보면서 고친다. 다시보기 정보 조회와
오디오 분석은 이 서버가 하고, 영상 재생과 목록 편집은 브라우저가 한다.

실행:
    python song_timeline_web.py            # http://127.0.0.1:8765
    python song_timeline_web.py --host 0.0.0.0 --port 9000

--host 를 바깥에 열면 같은 네트워크의 누구나 쓸 수 있고 로그인은 없다.
그때는 서버의 파일을 읽지 못하도록 치지직 주소만 받는다.
"""
import argparse
import json
import mimetypes
import os
import re
import sys
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import song_timeline as st

MAX_SESSIONS = 8
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class Session:
    """연 영상 하나. 분석 진행 상황과 결과를 들고 있다."""

    def __init__(self, media):
        self.id = uuid.uuid4().hex[:12]
        self.source, self.title = media["source"], media["title"]
        self.duration, self.video = media["duration"], dict(media["video"])
        if self.video["type"] == "file":
            self.video["url"] = "/api/file?id=" + self.id
        self.state = "idle"         # idle | running | done | cancelled | error
        self.progress = 0
        self.entries, self.threshold, self.error = [], None, ""
        self.stop = False

    def start_analysis(self):
        self.state = "running"
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            self.entries, self.threshold = st.analyze(
                self.source, progress=self._on_progress, should_stop=lambda: self.stop)
            self.state = "done"
        except st.Cancelled:
            self.state = "cancelled"
        except st.TimelineError as e:
            self.error, self.state = str(e), "error"
        except Exception as e:
            self.error, self.state = "예상하지 못한 오류: %s" % e, "error"

    def _on_progress(self, sec):
        self.progress = int(sec)

    def status(self):
        data = {"state": self.state, "progress": self.progress, "duration": self.duration}
        if self.state == "done":
            data.update(entries=self.entries, threshold=self.threshold)
        if self.state == "error":
            data["error"] = self.error
        return data


class App:
    def __init__(self, allow_files):
        self.allow_files = allow_files
        self.sessions = {}
        self.lock = threading.Lock()

    def open(self, target, analyze):
        target = (target or "").strip()
        if not target:
            raise st.TimelineError("주소를 넣어 주세요.")
        if not st.is_url(target) and not self.allow_files:
            raise st.TimelineError("이 서버는 치지직 다시보기 주소만 받습니다.")
        session = Session(st.resolve_media(target))
        with self.lock:
            self.sessions[session.id] = session
            while len(self.sessions) > MAX_SESSIONS:
                old = self.sessions.pop(next(iter(self.sessions)))
                old.stop = True
        if analyze:
            session.start_analysis()
        return session

    def get(self, session_id):
        session = self.sessions.get(session_id)
        if session is None:
            raise st.TimelineError("세션이 만료되었습니다. 주소를 다시 열어 주세요.")
        return session

    def file_path(self, session_id):
        session = self.get(session_id)
        if session.video["type"] != "file":
            raise st.TimelineError("파일로 연 영상이 아닙니다.")
        return session.source


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_bytes(self, body, content_type, code=200):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, data, code=200):
            self.send_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"),
                            "application/json; charset=utf-8", code)

        def send_file(self, path):
            """브라우저가 영상 안에서 이동할 수 있도록 Range 요청을 지원한다."""
            size = os.path.getsize(path)
            start, end = 0, size - 1
            match = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range") or "")
            if match and (match.group(1) or match.group(2)):
                if match.group(1):
                    start = int(match.group(1))
                    end = min(int(match.group(2)), end) if match.group(2) else end
                else:
                    start = max(0, size - int(match.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.end_headers()
                return
            self.send_response(206 if match else 200)
            self.send_header("Content-Type", mimetypes.guess_type(path)[0] or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if match:
                self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

        def handle_api(self, work):
            try:
                work()
            except st.TimelineError as e:
                self.send_json({"error": str(e)}, 400)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:
                self.send_json({"error": "서버 오류: %s" % e}, 500)

        def do_GET(self):
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/":
                self.send_bytes(PAGE.encode("utf-8"), "text/html; charset=utf-8")
            elif url.path == "/api/status":
                self.handle_api(lambda: self.send_json(app.get(query.get("id", "")).status()))
            elif url.path == "/api/file":
                self.handle_api(lambda: self.send_file(app.file_path(query.get("id", ""))))
            else:
                self.send_json({"error": "없는 주소입니다."}, 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                body = {}
            if self.path == "/api/open":
                def work():
                    session = app.open(body.get("target"), bool(body.get("analyze")))
                    self.send_json({"id": session.id, "title": session.title,
                                    "duration": session.duration, "video": session.video})
                self.handle_api(work)
            elif self.path == "/api/cancel":
                def work():
                    app.get(body.get("id", "")).stop = True
                    self.send_json({})
                self.handle_api(work)
            else:
                self.send_json({"error": "없는 주소입니다."}, 404)

    return Handler


PAGE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>노래 타임라인 편집기</title>
<script src="https://cdn.jsdelivr.net/npm/hls.js@1.5.17/dist/hls.min.js"></script>
<style>
  :root { --bg:#f6f7f9; --panel:#fff; --text:#1c1f24; --muted:#6b7280; --line:#dfe3e8;
          --accent:#0a7d5a; --accent-text:#fff; --warn:#b45309; --row:#e6f2ee; }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#15171a; --panel:#1e2125; --text:#e7e9ec; --muted:#9aa1ab; --line:#30353c;
            --accent:#2bb38a; --accent-text:#08130f; --warn:#f0a94b; --row:#22332d; }
  }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font:15px/1.5 system-ui, "Noto Sans KR", sans-serif; }
  main { max-width:1400px; margin:0 auto; padding:16px; }
  h1 { font-size:19px; margin:0 0 12px; overflow-wrap:anywhere; }
  .bar { display:flex; gap:8px; flex-wrap:wrap; align-items:center; }
  input[type=text] { flex:1; min-width:200px; padding:8px 10px; border:1px solid var(--line);
         border-radius:8px; background:var(--panel); color:var(--text); font:inherit; }
  button, select { padding:8px 12px; border:1px solid var(--line); border-radius:8px; background:var(--panel);
         color:var(--text); font:inherit; cursor:pointer; white-space:nowrap; }
  button:hover, select:hover { border-color:var(--accent); }
  button.primary { background:var(--accent); color:var(--accent-text); border-color:var(--accent); font-weight:600; }
  button:disabled { opacity:.5; cursor:default; }
  #status { margin:10px 0 6px; color:var(--muted); min-height:1.5em; }
  #status.error { color:var(--warn); }
  progress { width:100%; height:8px; display:none; accent-color:var(--accent); }

  /* 넓은 화면: 왼쪽에 영상(고정), 오른쪽에 목록. 좁은 화면: 영상이 위에 붙어 있음 */
  .layout { display:grid; grid-template-columns:minmax(0,1fr); gap:16px; margin-top:12px; }
  .watch { position:sticky; top:0; z-index:5; background:var(--bg); padding-bottom:8px; }
  video { width:100%; aspect-ratio:16/9; max-height:42vh; background:#000; border-radius:10px; display:block; }
  @media (min-width: 1000px) {
    .layout { grid-template-columns:minmax(0,1.15fr) minmax(0,1fr); align-items:start; }
    .watch { top:12px; }
    video { max-height:none; }
  }
  #clock { font-variant-numeric:tabular-nums; font-weight:600; font-size:17px; }
  .keys { color:var(--muted); font-size:13px; margin-top:8px; line-height:1.9; }
  .keys b { color:var(--text); font-weight:600; margin-right:4px; }
  kbd { border:1px solid var(--line); border-bottom-width:2px; border-radius:5px; padding:0 5px;
        background:var(--panel); font:12px ui-monospace, monospace; }

  table { width:100%; border-collapse:collapse; background:var(--panel); border:1px solid var(--line);
         border-radius:10px; overflow:hidden; margin-top:10px; }
  th { text-align:left; font-size:13px; color:var(--muted); font-weight:600; padding:8px 10px; border-bottom:1px solid var(--line); }
  td { padding:3px 6px; border-bottom:1px solid var(--line); }
  tr:last-child td { border-bottom:0; }
  tbody tr { cursor:pointer; }
  tr.selected td { background:var(--row); }
  td.num, td.len { color:var(--muted); font-variant-numeric:tabular-nums; width:1%; white-space:nowrap; padding:3px 10px; }
  td.start { width:104px; }
  td input { width:100%; padding:5px 6px; border:1px solid transparent; border-radius:6px;
         background:transparent; color:inherit; font:inherit; }
  td.start input { font-variant-numeric:tabular-nums; }
  td input:hover { border-color:var(--line); }
  td input:focus { border-color:var(--accent); outline:none; background:var(--bg); }
  td input.flag { color:var(--warn); }
  td.act { width:1%; white-space:nowrap; }
  td.act button { padding:3px 8px; border-color:transparent; background:transparent; }
  td.chk { width:1%; text-align:center; padding:3px 10px; }
  td.chk input, .tally input { width:16px; height:16px; accent-color:var(--accent); cursor:pointer; vertical-align:middle; }
  tr.done td.num, tr.done td.len, tr.done td input { color:var(--muted); }
  .tally { margin-top:10px; color:var(--muted); font-size:13px; min-height:1.6em; }
  .tally label { cursor:pointer; }
  #empty { text-align:center; color:var(--muted); padding:28px 10px; }
</style>
</head>
<body>
<main>
  <h1 id="heading">노래 타임라인 편집기</h1>
  <div class="bar">
    <input type="text" id="target" placeholder="치지직 다시보기 주소 (https://chzzk.naver.com/video/...)">
    <button class="primary" id="analyze">자동 분석</button>
    <button id="open" title="분석 없이 영상만 엽니다. 타임스탬프를 직접 찍을 때 씁니다.">분석 없이 열기</button>
  </div>
  <div id="status">주소를 넣고 [자동 분석]을 누르세요.</div>
  <progress id="progress" value="0" max="1"></progress>

  <div class="layout">
    <section class="watch">
      <video id="video" controls playsinline preload="metadata"></video>
      <div class="bar" style="margin-top:8px">
        <span id="clock">0:00:00</span>
        <span style="flex:1"></span>
        <label for="quality" style="color:var(--muted);font-size:13px">화질</label>
        <select id="quality" disabled><option>-</option></select>
      </div>
      <div class="keys">
        <div><b>이동</b> <kbd>←</kbd> <kbd>→</kbd> 5초 · <kbd>Shift</kbd>+<kbd>←</kbd> <kbd>→</kbd> 1초 · <kbd>Ctrl</kbd>+<kbd>←</kbd> <kbd>→</kbd> 30초 · <kbd>↑</kbd> <kbd>↓</kbd> 이전/다음 행</div>
        <div><b>재생</b> <kbd>Space</kbd> 재생/정지 · <kbd>R</kbd> 선택 행 처음부터 다시 · <kbd>[</kbd> <kbd>]</kbd> 느리게/빠르게 <span id="rate"></span></div>
        <div><b>편집</b> <kbd>T</kbd> 선택 행을 현재 위치로 · <kbd>A</kbd> 현재 위치에 추가 · <kbd>Enter</kbd> 제목 입력 · <kbd>Delete</kbd> 행 삭제 · <kbd>Ctrl</kbd>+<kbd>Z</kbd> 되돌리기 · <kbd>Ctrl</kbd>+<kbd>S</kbd> 저장</div>
        <div><b>확인</b> <kbd>C</kbd> 확인 표시하고 다음 행으로 · <kbd>N</kbd> 다음 '?' 행으로 (<kbd>Shift</kbd>+<kbd>N</kbd> 이전)</div>
        <div>글자를 입력하는 중에는 단축키가 꺼집니다. <kbd>Esc</kbd>나 <kbd>Enter</kbd>로 입력을 마치면 다시 켜집니다.</div>
      </div>
    </section>

    <section>
      <div class="bar">
        <button id="add" title="지금 보는 위치를 새 타임스탬프로 찍습니다 (A)">현재 위치에 추가</button>
        <button id="set" title="선택한 행의 시작 시각을 지금 보는 위치로 바꿉니다 (T)">선택 행을 현재 위치로</button>
        <button id="undo" title="마지막 편집을 되돌립니다 (Ctrl+Z)" disabled>되돌리기</button>
        <button id="sort">시간순 정렬</button>
        <span style="flex:1"></span>
        <button id="load">불러오기</button>
        <button id="save">저장</button>
        <input type="file" id="file" accept=".txt,text/plain" hidden>
      </div>
      <div class="bar tally">
        <span id="tally"></span>
        <span style="flex:1"></span>
        <label><input type="checkbox" id="flagOnly"> '?' 행만 보기</label>
      </div>
      <table>
        <thead><tr><th title="확인함 (C)">확인</th><th>#</th><th>시작</th><th>길이</th><th>곡 제목 / 메모</th><th></th></tr></thead>
        <tbody id="rows"></tbody>
      </table>
      <div id="empty">아직 타임스탬프가 없습니다.</div>
    </section>
  </div>
</main>

<script>
const $ = id => document.getElementById(id);
const video = $('video');
let session = null;         // {id, title, duration, video}
let entries = [];           // {start, length, note}
let selected = -1;
let hls = null;
let seekWhenReady = null;   // 영상이 열리기 전에 요청된 이동 위치
let dirty = false;
let polling = null;
const undoStack = [];       // 편집 직전의 목록 상태들
let draftKey = null;        // 지금 영상의 임시 저장 이름
let draftTimer = null;

const fmt = s => { s = Math.max(0, Math.floor(s));
  return Math.floor(s/3600) + ':' + String(Math.floor(s%3600/60)).padStart(2,'0') + ':' + String(s%60).padStart(2,'0'); };
const fmtLen = s => s ? Math.floor(s/60) + ':' + String(s%60).padStart(2,'0') : '';
function parseTime(text) {
  const parts = text.trim().split(':');
  if (parts.length < 2 || parts.length > 3 || !parts.every(p => /^\d+$/.test(p))) return null;
  return parts.reduce((sec, p) => sec*60 + Number(p), 0);
}
function setStatus(text, isError) { $('status').textContent = text; $('status').className = isError ? 'error' : ''; }

async function api(path, body) {
  const res = await fetch(path, body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : undefined);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || '요청에 실패했습니다.');
  return data;
}

// ---- 임시 저장 ----
// 목록을 바꿀 때마다 이 브라우저에 영상별로 저장해 두어, 새로고침하거나 닫아도 이어서 할 수 있다.
function draftKeyFor(target) {
  const m = target.match(/chzzk\.naver\.com\/video\/(\w+)/);
  return 'songTimeline:' + (m ? 'video/' + m[1] : target);
}
function readDraft(key) {
  try {
    const draft = JSON.parse(localStorage.getItem(key));
    return draft && Array.isArray(draft.entries) && draft.entries.length ? draft : null;
  } catch (e) { return null; }
}
function writeDraft() {
  clearTimeout(draftTimer); draftTimer = null;
  if (!draftKey) return;
  try {
    if (entries.length) localStorage.setItem(draftKey, JSON.stringify({entries, savedAt: Date.now()}));
    else localStorage.removeItem(draftKey);
  } catch (e) { /* 저장 공간이 막혀 있으면 임시 저장 없이 계속 쓴다 */ }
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

// ---- 열기 / 분석 ----
async function openTarget(analyze) {
  if (polling) {                       // 분석 중이면 이 버튼은 취소
    await api('/api/cancel', {id: session.id}).catch(() => {});
    return;
  }
  const target = $('target').value.trim();
  if (!target) return;
  const key = draftKeyFor(target);
  let draft = key === draftKey ? null : readDraft(key);     // 이미 열어 둔 영상이면 지금 목록이 최신
  if (draft) {
    const info = '이 영상의 임시 저장된 목록이 있습니다 (' + draft.entries.length + '개, 확인 ' + draft.entries.filter(e => e.done).length + '개).\n';
    if (analyze) {
      if (confirm(info + '이어서 작업할까요?\n[취소]를 누르면 새로 분석합니다.')) analyze = false; else draft = null;
    } else if (!draftKey && entries.length && !confirm(info + '지금 목록 대신 불러올까요?')) draft = null;
  }
  if (analyze && entries.length && !confirm('지금 목록을 지우고 새로 분석할까요?')) return;
  setStatus('다시보기 정보를 가져오는 중...');
  $('analyze').disabled = $('open').disabled = true;
  try {
    session = await api('/api/open', {target, analyze});
  } catch (e) {
    setStatus(e.message, true);
    return;
  } finally {
    $('analyze').disabled = $('open').disabled = false;
  }
  $('heading').textContent = session.title;
  document.title = session.title + ' - 노래 타임라인';
  loadVideo();
  writeDraft();                          // 이전 영상의 목록을 마저 저장하고 넘어간다
  if (draftKey && draftKey !== key && entries.length) {
    remember();                          // 다른 영상의 목록이므로 비운다 (저장돼 있고, Ctrl+Z로도 돌아온다)
    entries = []; selected = -1; dirty = false; render();
  }
  draftKey = key;
  if (draft) {
    entries = draft.entries; selected = -1; dirty = false; render();
    setStatus('임시 저장된 목록 ' + entries.length + '개를 불러왔습니다. 이어서 작업하세요.');
    return;
  }
  if (entries.length) writeDraft();      // 먼저 불러온 목록이 있으면 이 영상의 목록으로 삼는다
  if (!analyze) { setStatus('영상을 보면서 [현재 위치에 추가]로 타임스탬프를 찍으세요.'); return; }
  $('analyze').textContent = '취소';
  $('open').disabled = true;
  $('progress').style.display = 'block';
  polling = setInterval(poll, 1000);
  poll();
}

async function poll() {
  let s;
  try { s = await api('/api/status?id=' + session.id); }
  catch (e) { finishPolling(); setStatus(e.message, true); return; }
  if (s.state === 'running') {
    $('progress').max = s.duration || 1; $('progress').value = s.progress;
    setStatus('오디오 분석 중... ' + fmt(s.progress) + (s.duration ? ' / ' + fmt(s.duration) : '') + ' (그동안 영상은 볼 수 있습니다)');
    return;
  }
  finishPolling();
  if (s.state === 'done') {
    if (entries.length) remember();
    entries = s.entries; selected = -1; changed(); render();
    const flagged = entries.filter(e => e.note.startsWith('?')).length;
    setStatus('구간 ' + entries.length + '개를 찾았습니다 (기준 ' + s.threshold.toFixed(1) + ' dB).' +
              (flagged ? " '?' 표시 " + flagged + '개는 보고 확인하세요.' : ''));
  } else if (s.state === 'cancelled') setStatus('분석을 취소했습니다.');
  else setStatus(s.error || '분석에 실패했습니다.', true);
}
function finishPolling() {
  clearInterval(polling); polling = null;
  $('analyze').textContent = '자동 분석'; $('open').disabled = false;
  $('progress').style.display = 'none';
}

// ---- 영상 ----
function setQualityOptions(options, current) {
  const select = $('quality');
  select.textContent = '';
  for (const [value, label] of options) {
    const option = document.createElement('option');
    option.value = value; option.textContent = label;
    select.appendChild(option);
  }
  select.value = current;
  select.disabled = options.length < 2;
}
function loadVideo() {
  if (hls) { hls.destroy(); hls = null; }
  seekWhenReady = null;
  const info = session.video;
  if (info.type === 'hls') {
    if (window.Hls && Hls.isSupported()) {
      hls = new Hls({startLevel: -1});
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        const levels = hls.levels.map((level, i) => [String(i), level.height + 'p']).sort((a, b) => parseInt(b[1]) - parseInt(a[1]));
        setQualityOptions([['-1', '자동'], ...levels], '-1');
      });
      hls.on(Hls.Events.ERROR, (_event, data) => {
        if (!data.fatal) return;
        if (data.type === Hls.ErrorTypes.NETWORK_ERROR) hls.startLoad();
        else if (data.type === Hls.ErrorTypes.MEDIA_ERROR) hls.recoverMediaError();
        else setStatus('영상을 재생할 수 없습니다: ' + data.details, true);
      });
      hls.loadSource(info.url);
      hls.attachMedia(video);
    } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = info.url;             // 사파리 등 HLS를 직접 재생하는 브라우저
      setQualityOptions([['', '자동']], '');
    } else {
      setStatus('영상 재생 모듈(hls.js)을 불러오지 못했습니다. 인터넷 연결을 확인하세요. 분석과 편집은 계속 쓸 수 있습니다.', true);
    }
  } else if (info.type === 'mp4') {
    const sorted = [...info.qualities].sort((a, b) => b.height - a.height);
    const preferred = sorted.find(q => q.height <= 720) || sorted[sorted.length - 1];
    setQualityOptions(sorted.map(q => [q.url, q.height + 'p']), preferred.url);
    video.src = preferred.url;
  } else {
    setQualityOptions([['', '원본']], '');
    video.src = info.url;
  }
}
function changeQuality() {
  const value = $('quality').value;
  if (hls) { hls.currentLevel = Number(value); return; }
  const at = video.currentTime, wasPlaying = !video.paused;
  video.src = value;                    // mp4: 다른 화질 파일로 바꾸고 보던 자리로
  seekWhenReady = at;
  if (wasPlaying) video.play().catch(() => {});
}
function positionSec() { return Math.floor(seekWhenReady !== null ? seekWhenReady : video.currentTime); }
function totalSec() { return (session && session.duration) || video.duration || 0; }
function showClock() { $('clock').textContent = fmt(positionSec()) + ' / ' + fmt(totalSec()); }
function seekTo(sec) {
  if (!session) return;
  sec = Math.max(0, totalSec() ? Math.min(sec, totalSec() - 0.5) : sec);
  if (video.readyState >= 1) video.currentTime = sec;
  else seekWhenReady = sec;             // 아직 열리는 중이면 열린 뒤에 옮긴다
  showClock();
}
function seekBy(delta) { seekTo((seekWhenReady !== null ? seekWhenReady : video.currentTime) + delta); }
function togglePlay() {
  if (!session) { setStatus('먼저 주소를 넣고 [자동 분석]이나 [분석 없이 열기]를 누르세요.', true); return; }
  if (video.paused) video.play().catch(() => {}); else video.pause();
}
video.addEventListener('loadedmetadata', () => {
  if (seekWhenReady !== null) { video.currentTime = seekWhenReady; seekWhenReady = null; }
  showClock();
});
video.addEventListener('timeupdate', showClock);
video.addEventListener('error', () => { if (video.error && session) setStatus('영상을 재생할 수 없습니다.', true); });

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
function deleteRow(i) {
  if (i < 0 || i >= entries.length) return;
  remember();
  entries.splice(i, 1);
  // 연달아 지우기 쉽도록 같은 자리의 다음 행을 선택해 둔다
  if (selected === i) selected = Math.min(i, entries.length - 1); else if (selected > i) selected--;
  changed(); render();
}
function editNote() {
  if (selected < 0) { setStatus('먼저 행을 선택하세요.', true); return; }
  const input = $('rows').children[selected].querySelectorAll('input')[2];
  input.focus(); input.select();
}
function replaySelected() {
  if (selected < 0) { setStatus('먼저 행을 선택하세요.', true); return; }
  seekTo(entries[selected].start);
  video.play().catch(() => {});
}
function changeRate(step) {
  const rates = [0.5, 0.75, 1, 1.25, 1.5, 2, 3];
  let i = rates.indexOf(video.playbackRate);
  if (i < 0) i = 2;
  video.playbackRate = rates[Math.max(0, Math.min(rates.length - 1, i + step))];
  $('rate').textContent = video.playbackRate === 1 ? '' : '(지금 ' + video.playbackRate + '배속)';
}
const isFlagged = e => e.note.startsWith('?');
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
  const body = $('rows');
  const flagOnly = $('flagOnly').checked;
  body.textContent = '';
  entries.forEach((e, i) => {
    const tr = document.createElement('tr');
    tr.className = (i === selected ? 'selected ' : '') + (e.done ? 'done' : '');
    tr.hidden = flagOnly && !isFlagged(e) && i !== selected;
    tr.innerHTML = '<td class="chk"><input type="checkbox" title="확인함 (C)"></td><td class="num"></td><td class="start"><input></td><td class="len"></td>' +
                   '<td><input></td><td class="act"><button title="이 행 삭제">삭제</button></td>';
    tr.children[1].textContent = i + 1;
    tr.children[3].textContent = fmtLen(e.length);
    const [doneInput, startInput, noteInput] = tr.querySelectorAll('input');
    doneInput.checked = !!e.done;
    doneInput.onclick = ev => ev.stopPropagation();
    doneInput.onchange = () => toggleDone(i, false);
    startInput.value = fmt(e.start);
    noteInput.value = e.note;
    noteInput.placeholder = '곡 제목';
    if (isFlagged(e)) noteInput.className = 'flag';
    startInput.onchange = () => {
      const sec = parseTime(startInput.value);
      if (sec === null) { startInput.value = fmt(e.start); setStatus('시작 시각은 1:23:45 형식으로 적어 주세요.', true); return; }
      if (sec === e.start) { startInput.value = fmt(e.start); return; }
      remember();
      e.start = sec; e.length = 0; changed(); render();   // 손으로 바꾸면 자동으로 잰 길이는 맞지 않는다
    };
    let noteBefore = e.note;
    noteInput.onchange = () => {         // 제목 입력도 한 번에 되돌릴 수 있게
      if (e.note === noteBefore) return;
      const now = e.note; e.note = noteBefore; remember(); e.note = now; noteBefore = now;
    };
    noteInput.oninput = () => { e.note = noteInput.value; changed(); noteInput.className = e.note.startsWith('?') ? 'flag' : ''; };
    tr.querySelector('button').onclick = ev => { ev.stopPropagation(); deleteRow(i); };
    tr.onclick = () => { if (selected !== i) { select(i); seekTo(e.start); } };
    body.appendChild(tr);
  });
  $('empty').style.display = entries.length ? 'none' : 'block';
  updateTally();
}
function select(i) {                    // 표를 다시 그리지 않는다 (누른 입력칸의 포커스를 지키려고)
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
  const input = $('rows').children[i].querySelectorAll('input')[2];
  input.focus(); input.scrollIntoView({block: 'nearest'});
}
function setSelectedToPosition() {
  if (selected < 0) { setStatus('먼저 행을 선택하세요.', true); return; }
  remember();
  entries[selected].start = positionSec(); entries[selected].length = 0; changed(); render();
  setStatus((selected + 1) + '번 행의 시작을 ' + fmt(entries[selected].start) + '(으)로 바꿨습니다.');
}
function sortRows() {
  remember();
  const current = entries[selected];
  entries.sort((a, b) => a.start - b.start);
  selected = entries.indexOf(current); changed(); render();
}

// ---- 파일 ----
function formatEntries() {
  return entries.map((e, i) => [i + 1, fmt(e.start), e.length ? '(' + fmtLen(e.length) + ')' : '', e.note.trim()]
    .filter(x => x !== '').join(' ')).join('\n') + (entries.length ? '\n' : '');
}
function parseEntries(text) {
  const out = [];
  for (const line of text.split(/\r?\n/)) {
    const m = line.match(/^\s*(?:\d+\s+)?(\d+:\d{2}:\d{2}|\d{1,2}:\d{2})(?:\s+\((\d+):(\d{2})\))?\s*(.*)$/);
    if (m) out.push({start: parseTime(m[1]), length: m[2] ? Number(m[2])*60 + Number(m[3]) : 0, note: m[4].trim()});
  }
  return out;
}
function save() {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([formatEntries()], {type: 'text/plain;charset=utf-8'}));
  a.download = ((session && session.title) || '타임라인') + ' 타임라인.txt';
  a.click();
  URL.revokeObjectURL(a.href);
  dirty = false;
  setStatus('타임라인 파일을 내려받았습니다.');
}
function load(file) {
  if (!file) return;
  if (entries.length && dirty && !confirm('저장하지 않은 목록을 버리고 불러올까요?')) return;
  file.text().then(text => {
    const loaded = parseEntries(text);
    if (!loaded.length) { setStatus('타임스탬프 줄을 찾지 못했습니다.', true); return; }
    if (entries.length) remember();
    entries = loaded; selected = -1; changed(); dirty = false; render();
    setStatus(loaded.length + '개를 불러왔습니다: ' + file.name);
  });
}

// ---- 키보드 ----
// 영상 플레이어가 방향키를 따로 처리하지 않도록 먼저(capture) 받아서 직접 옮긴다.
function isTyping(el) {
  return el && ((el.tagName === 'INPUT' && el.type === 'text') || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT');
}
document.addEventListener('keydown', e => {
  if (e.ctrlKey && e.key === 'Enter') { e.preventDefault(); addAtPosition(); return; }
  if (e.ctrlKey && e.code === 'KeyS') { e.preventDefault(); save(); return; }
  if (e.ctrlKey && e.code === 'KeyZ' && !isTyping(e.target)) { e.preventDefault(); undo(); return; }
  if (isTyping(e.target)) {
    if ((e.key === 'Escape' || e.key === 'Enter') && e.target.closest('#rows')) e.target.blur();
    return;
  }
  if (e.altKey || e.metaKey) return;
  const step = e.ctrlKey ? 30 : e.shiftKey ? 1 : 5;
  if (e.key === 'ArrowLeft') seekBy(-step);
  else if (e.key === 'ArrowRight') seekBy(step);
  else if (e.key === 'ArrowUp') selectStep(-1);
  else if (e.key === 'ArrowDown') selectStep(1);
  else if (e.key === ' ' && e.target.tagName !== 'BUTTON') togglePlay();
  else if (e.ctrlKey) return;
  // 글자 키는 한글 입력 상태에서도 되도록 자판 위치(code)로 본다
  else if (e.code === 'KeyT') setSelectedToPosition();
  else if (e.code === 'KeyC') toggleDone(selected, true);
  else if (e.code === 'KeyN') nextFlagged(e.shiftKey ? -1 : 1);
  else if (e.code === 'KeyA') addAtPosition();
  else if (e.code === 'KeyR') replaySelected();
  else if (e.key === 'Delete') deleteRow(selected);
  else if (e.key === 'Enter' && e.target.tagName !== 'BUTTON') editNote();
  else if (e.code === 'BracketLeft') changeRate(-1);
  else if (e.code === 'BracketRight') changeRate(1);
  else return;
  e.preventDefault(); e.stopPropagation();
}, true);

$('analyze').onclick = () => openTarget(true);
$('open').onclick = () => openTarget(false);
$('target').onkeydown = e => { if (e.key === 'Enter') openTarget(true); };
$('quality').onchange = changeQuality;
$('add').onclick = addAtPosition;
$('set').onclick = setSelectedToPosition;
$('sort').onclick = sortRows;
$('undo').onclick = undo;
$('flagOnly').onchange = render;
window.addEventListener('pagehide', writeDraft);
$('save').onclick = save;
$('load').onclick = () => $('file').click();
$('file').onchange = e => { load(e.target.files[0]); e.target.value = ''; };
window.addEventListener('beforeunload', e => { if (dirty && entries.length) { e.preventDefault(); e.returnValue = ''; } });
const initial = new URLSearchParams(location.search).get('url');
if (initial) $('target').value = initial;
render();
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description="노래 타임라인 편집기 웹 서버")
    ap.add_argument("--host", default="127.0.0.1", help="기본 127.0.0.1 (이 컴퓨터에서만 접속)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true", help="브라우저를 자동으로 열지 않음")
    args = ap.parse_args()

    local = args.host in LOOPBACK
    server = ThreadingHTTPServer((args.host, args.port), make_handler(App(allow_files=local)))
    address = "http://%s:%d" % ("127.0.0.1" if args.host == "0.0.0.0" else args.host, args.port)
    print("노래 타임라인 편집기: %s  (끝내려면 Ctrl+C)" % address)
    if not local:
        print("주의: 같은 네트워크의 누구나 접속할 수 있고 로그인은 없습니다.")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, [address]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
