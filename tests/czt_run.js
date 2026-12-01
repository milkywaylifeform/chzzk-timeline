// test_parity.py 가 부른다. 표준 입력으로 받은 것을 확장 프로그램의 계산 함수에 넣고 결과를 JSON으로 낸다.
//
// 입력: {levels: [{db: [...], options: {...}}], times: [...], seconds: [...], texts: [...]}
const CZT = require('../extension/analyzer.js');

let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', chunk => { input += chunk; });
process.stdin.on('end', () => {
  const request = JSON.parse(input);
  const levels = (request.levels || []).map(({db, options = {}}) => {
    const array = Float32Array.from(db);
    const {threshold = null, mergeGap = 4, minLength = 50, longLength = 360} = options;
    const floor = CZT.rollingFloor(array);
    const used = threshold === null ? CZT.autoThreshold(floor) : threshold;
    const segments = CZT.findSegments(array, used, mergeGap, minLength);
    const entries = CZT.describe(array, segments, longLength);
    return {floor: Array.from(floor), threshold: used, segments, entries, text: CZT.formatEntries(entries)};
  });
  process.stdout.write(JSON.stringify({
    levels,
    times: (request.times || []).map(CZT.parseTime),
    seconds: (request.seconds || []).map(CZT.fmt),
    texts: (request.texts || []).map(text => {
      const entries = CZT.parseEntries(text);
      return {entries, text: CZT.formatEntries(entries)};
    }),
  }));
});
