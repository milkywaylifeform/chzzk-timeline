// 곡 구간 분석 - 브라우저판.
//
// song_timeline.py 와 같은 계산을 한다. 다른 점은 오디오를 읽는 방법뿐이다:
// ffmpeg 대신 HLS 조각을 직접 받아 브라우저의 decodeAudioData 로 푼다.
// 숫자를 다루는 함수들은 파이썬판과 결과가 같아야 하므로 고칠 때 양쪽을 함께 본다.
const CZT = (() => {
  const SAMPLE_RATE = 8000;
  const HOP = SAMPLE_RATE / 2;        // 분석 단위 0.5초
  const HOP_SEC = HOP / SAMPLE_RATE;
  const FLOOR_WINDOW = 12;            // 바닥 레벨을 보는 창 (6초)
  const FLOOR_PERCENTILE = 20;
  // '?' 표시 기준. 댓글 타임라인과 견줘 정했다 (eval/README.md).
  const SHORT_LENGTH = 90;            // 이보다 짧으면 '짧음'
  const FULL_LENGTH = 130;            // 이보다 길면 온전한 한 곡으로 본다
  const NEAR_GAP = 20;                // 앞 구간과 이보다 가깝고 FULL_LENGTH보다 짧으면 앞 곡의 연속
  const QUIET_DB = 6;                 // 온전한 곡들의 보통 레벨보다 이만큼 작으면 '소리가 작음'
  const BATCH = 30;                   // 한 번에 묶어 푸는 조각 수
  const FETCHES = 16;                 // 동시에 받는 조각 수
  const DECODERS = 3;                 // 동시에 푸는 묶음 수

  class TimelineError extends Error {}

  const fmt = sec => {
    sec = Math.max(0, Math.floor(sec));
    return Math.floor(sec / 3600) + ':' + String(Math.floor(sec % 3600 / 60)).padStart(2, '0') +
           ':' + String(sec % 60).padStart(2, '0');
  };

  // ---- 계산 (song_timeline.py 와 같음) ----

  function median(values) {
    const sorted = Float64Array.from(values).sort();
    const mid = sorted.length >> 1;
    return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  }

  // 짧은 숨 고르기에 흔들리지 않도록, 창 안의 낮은 쪽 레벨을 구한다.
  function rollingFloor(db) {
    const n = db.length, left = FLOOR_WINDOW >> 1;
    const out = new Float64Array(n), win = new Float64Array(FLOOR_WINDOW);
    const rank = (FLOOR_WINDOW - 1) * FLOOR_PERCENTILE / 100;
    const lo = Math.floor(rank), frac = rank - lo;
    for (let i = 0; i < n; i++) {
      for (let k = 0; k < FLOOR_WINDOW; k++) win[k] = db[Math.min(n - 1, Math.max(0, i - left + k))];
      win.sort();
      out[i] = win[lo] + frac * (win[Math.min(lo + 1, FLOOR_WINDOW - 1)] - win[lo]);
    }
    return out;
  }

  // 반주 있음/없음 두 무리를 가르는 경계값(Otsu).
  function autoThreshold(floor) {
    const BINS = 180, hist = new Float64Array(BINS);
    for (const v of floor) {
      const c = Math.min(0, Math.max(-90, v));
      hist[Math.min(BINS - 1, Math.floor((c + 90) * 2))]++;
    }
    let total = 0, massTotal = 0;
    for (let i = 0; i < BINS; i++) { total += hist[i]; massTotal += hist[i] * (-90 + (i + 0.5) / 2); }
    let w0 = 0, mass0 = 0, best = -1, bestAt = 0;
    for (let i = 0; i < BINS - 1; i++) {
      w0 += hist[i]; mass0 += hist[i] * (-90 + (i + 0.5) / 2);
      const w1 = total - w0;
      if (w0 <= 0 || w1 <= 0) continue;
      const between = w0 * w1 * (mass0 / w0 - (massTotal - mass0) / w1) ** 2;
      if (between > best) { best = between; bestAt = i; }
    }
    return -90 + (bestAt + 1) / 2;
  }

  // [시작 프레임, 끝 프레임] 목록.
  function findSegments(db, threshold, mergeGap, minLength) {
    const floor = rollingFloor(db), segments = [];
    let start = -1;
    for (let i = 0; i <= floor.length; i++) {
      const on = i < floor.length && floor[i] > threshold;
      if (on && start < 0) start = i;
      else if (!on && start >= 0) {
        const last = segments[segments.length - 1];
        if (last && (start - last[1]) * HOP_SEC < mergeGap) last[1] = i;
        else segments.push([start, i]);
        start = -1;
      }
    }
    return segments.filter(s => (s[1] - s[0]) * HOP_SEC >= minLength);
  }

  // 각 구간을 {start: 초, length: 초, note: 의심 표시} 로 만든다.
  function describe(db, segments, longLength) {
    if (!segments.length) return [];
    const levels = segments.map(([a, b]) => median(db.subarray(a, b)));
    // 보통 레벨은 온전한 곡들로만 잰다. 짧은 BGM 구간이 많은 방송에서 기준이 끌려 내려가지 않게.
    const full = levels.filter((_, i) => (segments[i][1] - segments[i][0]) * HOP_SEC >= FULL_LENGTH);
    const typical = median(full.length ? full : levels);
    let prevEnd = 0;
    return segments.map(([a, b], i) => {
      const start = a * HOP_SEC, length = (b - a) * HOP_SEC, gap = start - prevEnd;
      prevEnd = b * HOP_SEC;
      let note = '';
      if (levels[i] < typical - QUIET_DB) note = '? 소리가 작음 - 대기화면 BGM일 수 있음';
      else if (length < SHORT_LENGTH || (gap < NEAR_GAP && length < FULL_LENGTH)) note = '? 짧음 - 앞 곡의 연속/재시작일 수 있음';
      else if (length > longLength) note = '? 김 - 두 곡이 붙었을 수 있음';
      return {start: Math.floor(start), length: Math.floor(length), note};
    });
  }

  function segment(db, {threshold = null, mergeGap = 4, minLength = 50, longLength = 360} = {}) {
    let max = -Infinity;
    for (const v of db) if (v > max) max = v;
    if (max < -70) throw new TimelineError('좌우 채널 차이가 거의 없습니다(모노 음원). 이 방식으로는 구간을 나눌 수 없습니다.');
    if (threshold === null) threshold = autoThreshold(rollingFloor(db));
    return {entries: describe(db, findSegments(db, threshold, mergeGap, minLength), longLength), threshold};
  }

  // '번호 시작 (길이) 메모' 형식. 파이썬판의 format_entries 와 같다.
  function formatEntries(entries) {
    return entries.map((e, i) => [i + 1, fmt(e.start),
      e.length ? '(' + Math.floor(e.length / 60) + ':' + String(e.length % 60).padStart(2, '0') + ')' : '',
      (e.note || '').trim()].filter(x => x !== '').join(' ')).join('\n') + (entries.length ? '\n' : '');
  }

  // 'H:MM:SS' 또는 'MM:SS'를 초로. 형식이 틀리면 null.
  function parseTime(text) {
    const parts = String(text).trim().split(':');
    if (parts.length < 2 || parts.length > 3 || !parts.every(p => /^\d+$/.test(p))) return null;
    return parts.reduce((sec, p) => sec * 60 + Number(p), 0);
  }

  // formatEntries 가 만든 텍스트를 다시 목록으로 읽는다. 파이썬판의 parse_entries 와 같다.
  function parseEntries(text) {
    const out = [];
    for (const line of String(text).split(/\r?\n/)) {
      const m = line.match(/^\s*(?:\d+\s+)?(\d+:\d{2}:\d{2}|\d{1,2}:\d{2})(?:\s+\((\d+):(\d{2})\))?\s*(.*)$/);
      if (m) out.push({start: parseTime(m[1]), length: m[2] ? Number(m[2]) * 60 + Number(m[3]) : 0, note: m[4].trim()});
    }
    return out;
  }

  // ---- 다시보기 정보 ----

  function parseVideoNo(url) {
    const m = String(url).match(/chzzk\.naver\.com\/video\/(\w+)/);
    return m ? m[1] : null;
  }

  async function getText(url, options) {
    const res = await fetch(url, options);
    if (!res.ok) throw new TimelineError('요청에 실패했습니다 (' + res.status + '): ' + url.split('?')[0]);
    return res.text();
  }

  // 치지직 페이지 안에서 부르므로 로그인 쿠키가 그대로 실린다(성인 인증 영상).
  async function videoInfo(videoNo) {
    const data = JSON.parse(await getText('https://api.chzzk.naver.com/service/v2/videos/' + videoNo,
                                          {credentials: 'include'}));
    const content = data.content || {};
    if (content.adult && !content.videoId) throw new TimelineError('성인 인증이 필요한 영상입니다. 로그인 후 다시 시도하세요.');
    if (!content.liveRewindPlaybackJson)
      throw new TimelineError('이 시험판은 라이브 다시보기(HLS)만 분석합니다. 업로드 영상(mp4)은 아직 지원하지 않습니다.');
    return {
      title: content.videoTitle || videoNo,
      duration: content.duration || 0,
      masterUrl: JSON.parse(content.liveRewindPlaybackJson).media[0].path,
    };
  }

  // 가장 낮은 화질의 재생목록 주소. 분석에는 소리만 쓰므로 화질은 낮을수록 빨리 받는다.
  async function lowestVariant(masterUrl) {
    const lines = (await getText(masterUrl)).split(/\r?\n/);
    let best = null;
    lines.forEach((line, i) => {
      const m = line.match(/RESOLUTION=(\d+)x(\d+)/);
      if (!m || i + 1 >= lines.length) return;
      const height = Math.min(Number(m[1]), Number(m[2]));
      if (!best || height < best.height) best = {height, url: new URL(lines[i + 1].trim(), masterUrl).href};
    });
    if (!best) throw new TimelineError('재생목록에서 화질 목록을 찾지 못했습니다.');
    return best;
  }

  async function loadPlaylist(url) {
    let initUrl = null, position = 0, pending = null;
    const segments = [];              // {start: 초, url}
    for (let line of (await getText(url)).split(/\r?\n/)) {
      line = line.trim();
      if (line.startsWith('#EXT-X-MAP:')) {
        const m = line.match(/URI="([^"]+)"/);
        if (m) initUrl = new URL(m[1], url).href;
      } else if (line.startsWith('#EXTINF:')) {
        pending = parseFloat(line.slice(8));
      } else if (line && !line.startsWith('#') && pending !== null) {
        segments.push({start: position, url: new URL(line, url).href});
        position += pending; pending = null;
      }
    }
    if (!segments.length) throw new TimelineError('재생목록에서 영상 조각을 찾지 못했습니다.');
    return {initUrl, segments, duration: position};
  }

  // ---- 오디오 읽기 ----

  function limiter(max) {             // 동시에 max 개까지만 실행한다
    let running = 0;
    const waiting = [];
    return async task => {
      if (running >= max) await new Promise(resolve => waiting.push(resolve));
      running++;
      try { return await task(); }
      finally { running--; const next = waiting.shift(); if (next) next(); }
    };
  }

  async function getBytes(url, signal) {
    let error = null;
    for (let attempt = 0; attempt < 5; attempt++) {
      try {
        const res = await fetch(url, {signal});
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return new Uint8Array(await res.arrayBuffer());
      } catch (e) {
        if (signal && signal.aborted) throw e;
        error = e;
        await new Promise(resolve => setTimeout(resolve, 1000 * (attempt + 1)));
      }
    }
    throw new TimelineError('영상 조각을 받지 못했습니다: ' + error.message);
  }

  // 0.5초 단위 사이드 채널(L-R) RMS를 dB로. 파이썬판의 side_level_db 에 해당한다.
  // onProgress({seconds, duration, bytes}), signal: AbortSignal
  async function sideLevelDb(playlist, {onProgress, signal} = {}) {
    const {initUrl, segments, duration} = playlist;
    const frames = Math.floor(duration / HOP_SEC);
    const sumsq = new Float64Array(frames + 1);
    const context = new OfflineAudioContext(2, 1, SAMPLE_RATE);   // 풀면서 8kHz로 바꿔 준다
    const fetchLimit = limiter(FETCHES);
    const init = initUrl ? await getBytes(initUrl, signal) : new Uint8Array(0);
    let done = 0, bytes = init.length, channels = 0;

    async function runBatch(first) {
      const batch = segments.slice(first, first + BATCH);
      const parts = await Promise.all(batch.map(s => fetchLimit(() => getBytes(s.url, signal))));
      const size = parts.reduce((n, p) => n + p.length, init.length);
      const joined = new Uint8Array(size);
      joined.set(init, 0);
      let at = init.length;
      for (const p of parts) { joined.set(p, at); at += p.length; }
      let audio;
      try { audio = await context.decodeAudioData(joined.buffer); }
      catch (e) { throw new TimelineError('오디오를 풀지 못했습니다 (' + fmt(batch[0].start) + ' 부근): ' + (e && e.message)); }
      channels = Math.max(channels, audio.numberOfChannels);
      if (audio.numberOfChannels >= 2) {
        const left = audio.getChannelData(0), right = audio.getChannelData(1);
        const offset = Math.round(batch[0].start * SAMPLE_RATE);
        for (let i = 0; i < left.length; i++) {
          const side = (left[i] - right[i]) / 2, frame = Math.floor((offset + i) / HOP);
          if (frame < frames) sumsq[frame] += side * side;
        }
      }
      done += batch.length; bytes += size - init.length;
      if (onProgress) onProgress({seconds: Math.min(duration, done / segments.length * duration), duration, bytes});
    }

    const starts = [];
    for (let i = 0; i < segments.length; i += BATCH) starts.push(i);
    let next = 0;
    await Promise.all(Array.from({length: DECODERS}, async () => {
      while (next < starts.length) {
        if (signal && signal.aborted) throw new DOMException('취소됨', 'AbortError');
        await runBatch(starts[next++]);
      }
    }));
    if (channels < 2) throw new TimelineError('스테레오 음원이 아닙니다. 이 방식으로는 구간을 나눌 수 없습니다.');
    const db = new Float32Array(frames);
    for (let i = 0; i < frames; i++) db[i] = 20 * Math.log10(Math.sqrt(sumsq[i] / HOP) + 1e-6);
    return {db, bytes};
  }

  // 다시보기 번호 하나를 처음부터 끝까지 분석한다.
  async function analyzeVideo(videoNo, options = {}) {
    const info = await videoInfo(videoNo);
    const variant = await lowestVariant(info.masterUrl);
    const playlist = await loadPlaylist(variant.url);
    const {db, bytes} = await sideLevelDb(playlist, options);
    return {...segment(db, options), db, bytes, title: info.title,
            duration: info.duration || playlist.duration, height: variant.height};
  }

  return {HOP_SEC, TimelineError, fmt, rollingFloor, autoThreshold, findSegments, describe, segment,
          formatEntries, parseTime, parseEntries, parseVideoNo, videoInfo, lowestVariant, loadPlaylist, sideLevelDb, analyzeVideo};
})();

if (typeof module !== 'undefined') module.exports = CZT;     // node 에서 계산 함수를 검사할 때
