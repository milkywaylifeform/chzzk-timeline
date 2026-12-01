"""파이썬판(song_timeline.py)과 확장 프로그램(extension/analyzer.js)이 같은 답을 내는지 본다.

같은 레벨을 양쪽에 넣고 바닥 레벨, 기준값, 구간, 의심 표시, 출력 텍스트를 견준다.
node 가 없으면 건너뛴다. eval/data/levels 에 기준 영상의 레벨이 있으면 그것으로도 견준다.

    python -m unittest discover tests
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
import song_timeline as st
import synth

NODE = shutil.which("node")
OPTIONS = [
    {},
    {"mergeGap": 2, "minLength": 30, "longLength": 300},
    {"mergeGap": 10, "minLength": 90, "longLength": 480},
    {"threshold": -40.0},
]


def run_js(request):
    done = subprocess.run([NODE, os.path.join(HERE, "czt_run.js")], input=json.dumps(request).encode("utf-8"),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
    if done.returncode:
        raise AssertionError("czt_run.js 실패:\n" + done.stderr.decode("utf-8", "replace"))
    return json.loads(done.stdout.decode("utf-8"))


def run_python(db, options):
    """czt_run.js 와 같은 모양으로 파이썬판의 결과를 만든다."""
    db = np.asarray(db, dtype=np.float32).astype(np.float64)
    floor = st.rolling_floor(db)
    threshold = options.get("threshold")
    if threshold is None:
        threshold = st.auto_threshold(floor)
    segments = st.find_segments(db, threshold, options.get("mergeGap", 4), options.get("minLength", 50))
    entries = st.describe(db, segments, options.get("longLength", 360))
    lines = st.format_entries(entries)
    return {"floor": floor, "threshold": threshold, "segments": [[int(a), int(b)] for a, b in segments],
            "entries": entries, "text": "\n".join(lines) + ("\n" if lines else "")}


@unittest.skipUnless(NODE, "node 가 없어 확장 프로그램과 견줄 수 없습니다")
class Parity(unittest.TestCase):
    def compare(self, cases):
        """cases: [(이름, db, options)]"""
        answers = run_js({"levels": [{"db": np.asarray(db, dtype=np.float32).tolist(), "options": options}
                                     for _, db, options in cases]})["levels"]
        self.assertEqual(len(answers), len(cases))
        for (name, db, options), js in zip(cases, answers):
            with self.subTest(name):
                py = run_python(db, options)
                np.testing.assert_allclose(js["floor"], py["floor"], rtol=0, atol=1e-9)
                self.assertEqual(js["threshold"], py["threshold"])
                self.assertEqual(js["segments"], py["segments"])
                self.assertEqual(js["entries"], py["entries"])
                self.assertEqual(js["text"], py["text"])

    def test_synthetic_broadcasts(self):
        cases = [("seed %d, %s" % (seed, options or "기본값"), synth.broadcast(seed), options)
                 for seed in range(40) for options in OPTIONS]
        # 가짜 방송이 실제로 여러 표시를 내는지. 다 비어 있으면 견줘도 의미가 없다.
        notes = {e["note"].split(" - ")[0] for _, db, options in cases for e in run_python(db, options)["entries"]}
        self.assertEqual(notes, {"", "? 짧음", "? 소리가 작음", "? 김"})
        self.compare(cases)

    def test_edge_cases(self):
        self.compare([
            ("곡 없음", synth.levels(600, []), {}),
            ("전부 곡", synth.levels(600, [], base=-25), {}),
            ("창보다 짧음", synth.levels(3, []), {}),
            ("한 프레임", synth.levels(0.5, []), {}),
            ("범위 밖의 값", synth.levels(900, [(100, 300, 5.0)], base=-120), {}),
            ("양 끝의 곡", synth.levels(900, [(0, 150, -25), (750, 150, -25)]), {}),
            ("소리가 같은 두 무리", synth.levels(900, [(0, 450, -25)]), {}),
        ])

    def test_reference_videos(self):
        paths = sorted(glob.glob(os.path.join(ROOT, "eval", "data", "levels", "*.npy")))
        if not paths:
            self.skipTest("eval/data/levels 가 없습니다 (eval/levels.py 로 받는다)")
        self.compare([(os.path.basename(path), np.load(path), {}) for path in paths])

    def test_time_text(self):
        times = ["1:02:05", "2:05", " 0:00:07 ", "", "125", "1:2:3:4", "a:10", "1:-5", "1:02:", "99:59", "100:00:00"]
        seconds = [0, 59, 60, 3599, 3600, 3725, 35999, 36000, 360000]
        texts = [
            "1 0:01:05 (3:20)\n2 1:02:05 (0:59) ? 짧음 - 앞 곡의 연속/재시작일 수 있음\n3 1:06:40 제목\n",
            "타임라인\n12:34 첫 곡\n3 1:02:03 (4:05) 둘째 곡\n  1:10:00\n\n",
            "1:23:45 가수 - 노래 (라이브)\r\n2:00 (1:30) 3:15 에 다시 시작\r\n",
            "0:00 시작\n123:45 분이 세 자리\n1:2:3 자릿수 틀림\n10:00:00 열 시간\n",
            "",
        ]
        js = run_js({"times": times, "seconds": seconds, "texts": texts})
        self.assertEqual(js["times"], [st.parse_time(t) for t in times])
        self.assertEqual(js["seconds"], [st.fmt(s) for s in seconds])
        for text, answer in zip(texts, js["texts"]):
            with self.subTest(text):
                entries = st.parse_entries(text)
                lines = st.format_entries(entries)
                self.assertEqual(answer["entries"], entries)
                self.assertEqual(answer["text"], "\n".join(lines) + ("\n" if lines else ""))


if __name__ == "__main__":
    unittest.main()
