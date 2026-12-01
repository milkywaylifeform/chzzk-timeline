// 확장 프로그램에만 있는 부분의 검사: 주소 읽기, 재생목록 읽기.
// 계산 함수가 파이썬판과 같은지는 test_parity.py 가 본다.
//
//     node --test tests/
const test = require('node:test');
const assert = require('node:assert/strict');
const CZT = require('../extension/analyzer.js');

// fetch 를 주소별로 정해 둔 글로 바꿔 놓고 fn 을 돌린다.
async function withPages(pages, fn) {
  const saved = globalThis.fetch;
  globalThis.fetch = async url => {
    const body = pages[url];
    return {ok: body !== undefined, status: body === undefined ? 404 : 200, text: async () => body};
  };
  try { return await fn(); }
  finally { globalThis.fetch = saved; }
}

test('parseVideoNo', () => {
  assert.equal(CZT.parseVideoNo('https://chzzk.naver.com/video/16384755'), '16384755');
  assert.equal(CZT.parseVideoNo('https://chzzk.naver.com/video/16384755?t=120'), '16384755');
  assert.equal(CZT.parseVideoNo('https://chzzk.naver.com/live/abcdef'), null);
  assert.equal(CZT.parseVideoNo('https://example.com/video/1'), null);
});

test('loadPlaylist: 조각의 시작 시각과 주소', async () => {
  const url = 'https://cdn.example/a/b/144p.m3u8?token=1';
  const playlist = await withPages({[url]: [
    '#EXTM3U', '#EXT-X-VERSION:7', '#EXT-X-MAP:URI="init.m4v"',
    '#EXTINF:2.000,', 'seg0.m4v', '#EXTINF:2.5,', '../other/seg1.m4v',
    '#EXTINF:1.5,', 'https://else.example/seg2.m4v', '#EXT-X-ENDLIST', '',
  ].join('\r\n')}, () => CZT.loadPlaylist(url));
  assert.equal(playlist.initUrl, 'https://cdn.example/a/b/init.m4v');
  assert.deepEqual(playlist.segments, [
    {start: 0, url: 'https://cdn.example/a/b/seg0.m4v'},
    {start: 2, url: 'https://cdn.example/a/other/seg1.m4v'},
    {start: 4.5, url: 'https://else.example/seg2.m4v'},
  ]);
  assert.equal(playlist.duration, 6);
});

test('loadPlaylist: 조각이 없으면 오류', async () => {
  const url = 'https://cdn.example/empty.m3u8';
  await assert.rejects(withPages({[url]: '#EXTM3U\n#EXT-X-ENDLIST\n'}, () => CZT.loadPlaylist(url)), CZT.TimelineError);
});

test('loadPlaylist: 받지 못하면 오류', async () => {
  await assert.rejects(withPages({}, () => CZT.loadPlaylist('https://cdn.example/none.m3u8')), CZT.TimelineError);
});

test('lowestVariant: 가장 낮은 화질을 고른다', async () => {
  const url = 'https://cdn.example/v/master.m3u8';
  const master = [
    '#EXTM3U',
    '#EXT-X-STREAM-INF:BANDWIDTH=8000000,RESOLUTION=1920x1080', '1080p/list.m3u8',
    '#EXT-X-STREAM-INF:BANDWIDTH=192000,RESOLUTION=256x144', '144p/list.m3u8',
    '#EXT-X-STREAM-INF:BANDWIDTH=800000,RESOLUTION=640x360', '360p/list.m3u8',
  ].join('\n');
  const best = await withPages({[url]: master}, () => CZT.lowestVariant(url));
  assert.deepEqual(best, {height: 144, url: 'https://cdn.example/v/144p/list.m3u8'});
});

test('lowestVariant: 세로 영상은 짧은 변으로 견준다', async () => {
  const url = 'https://cdn.example/v/master.m3u8';
  const master = [
    '#EXT-X-STREAM-INF:RESOLUTION=720x1280', '720.m3u8',
    '#EXT-X-STREAM-INF:RESOLUTION=360x640', '360.m3u8',
  ].join('\n');
  assert.equal((await withPages({[url]: master}, () => CZT.lowestVariant(url))).height, 360);
});

test('lowestVariant: 화질 목록이 없으면 오류', async () => {
  const url = 'https://cdn.example/v/master.m3u8';
  await assert.rejects(withPages({[url]: '#EXTM3U\n'}, () => CZT.lowestVariant(url)), CZT.TimelineError);
});

test('segment: 좌우 차이가 없으면 오류', () => {
  assert.throws(() => CZT.segment(new Float32Array(1200).fill(-110)), CZT.TimelineError);
});

test('segment: 곡 하나를 찾는다', () => {
  const db = new Float32Array(1200).fill(-60);
  db.fill(-25, 200, 600);                         // 100초부터 200초 동안
  const {entries, threshold} = CZT.segment(db);
  assert.ok(threshold > -59 && threshold < -29);
  assert.equal(entries.length, 1);
  assert.ok(Math.abs(entries[0].start - 100) <= 3);
  assert.equal(entries[0].note, '');
});
