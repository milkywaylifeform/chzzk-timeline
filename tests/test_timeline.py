"""song_timeline.py 의 계산 함수 검사. 가짜 레벨만 쓰므로 네트워크와 ffmpeg 없이 돈다.

    python -m unittest discover tests
"""
import os
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import song_timeline as st
import synth

SHORT = "? 짧음"
QUIET = "? 소리가 작음"
LONG = "? 김"


def notes(entries):
    return [e["note"].split(" - ")[0] for e in entries]


class TimeText(unittest.TestCase):
    def test_fmt(self):
        self.assertEqual(st.fmt(0), "0:00:00")
        self.assertEqual(st.fmt(3725), "1:02:05")
        self.assertEqual(st.fmt(59.9), "0:00:59")
        self.assertEqual(st.fmt(36000), "10:00:00")

    def test_parse_time(self):
        self.assertEqual(st.parse_time("1:02:05"), 3725)
        self.assertEqual(st.parse_time("2:05"), 125)
        self.assertEqual(st.parse_time(" 0:00:07 "), 7)
        for wrong in ("", "125", "1:2:3:4", "a:10", "1:-5", "1:02:"):
            self.assertIsNone(st.parse_time(wrong), wrong)

    def test_format_entries(self):
        entries = [{"start": 65, "length": 200, "note": ""},
                   {"start": 3725, "length": 59, "note": "? 짧음 - 앞 곡의 연속/재시작일 수 있음"},
                   {"start": 4000, "length": 0, "note": "제목"}]
        self.assertEqual(st.format_entries(entries), [
            "1 0:01:05 (3:20)",
            "2 1:02:05 (0:59) ? 짧음 - 앞 곡의 연속/재시작일 수 있음",
            "3 1:06:40 제목"])
        self.assertEqual(st.format_entries([]), [])

    def test_round_trip(self):
        entries = [{"start": 65, "length": 200, "note": ""},
                   {"start": 3725, "length": 59, "note": "가수 - 노래 (라이브)"},
                   {"start": 40000, "length": 0, "note": "3:15 에 다시 시작"}]
        text = "\n".join(st.format_entries(entries))
        self.assertEqual(st.parse_entries(text), entries)

    def test_parse_entries_hand_written(self):
        text = "\n".join([
            "타임라인",                      # 시각이 없는 줄은 건너뛴다
            "12:34 첫 곡",                   # 번호와 길이 없이, 분:초
            "3 1:02:03 (4:05) 둘째 곡",
            "  1:10:00",                     # 제목 없음
            "",
        ])
        self.assertEqual(st.parse_entries(text), [
            {"start": 754, "length": 0, "note": "첫 곡"},
            {"start": 3723, "length": 245, "note": "둘째 곡"},
            {"start": 4200, "length": 0, "note": ""}])


class Floor(unittest.TestCase):
    def test_keeps_length_and_flat_level(self):
        db = np.full(100, -30.0)
        floor = st.rolling_floor(db)
        self.assertEqual(len(floor), 100)
        np.testing.assert_allclose(floor, -30.0)

    def test_ignores_one_second_dip(self):
        db = np.full(200, -25.0)
        db[100:102] = -60.0                 # 1초 숨 고르기
        np.testing.assert_allclose(st.rolling_floor(db), -25.0)

    def test_follows_long_dip(self):
        db = np.full(200, -25.0)
        db[80:120] = -60.0                  # 20초 끊김
        self.assertAlmostEqual(st.rolling_floor(db)[100], -60.0)

    def test_ignores_short_burst(self):
        db = np.full(200, -60.0)
        db[100:104] = -20.0                 # 2초짜리 효과음
        self.assertLess(st.rolling_floor(db).max(), -50)


class Threshold(unittest.TestCase):
    def test_between_two_groups(self):
        db = synth.levels(3600, [(600, 200, -25), (1500, 240, -28), (2400, 180, -22)])
        threshold = st.auto_threshold(st.rolling_floor(db))
        self.assertGreater(threshold, -59)
        self.assertLess(threshold, -29)

    def test_follows_quiet_broadcast(self):
        loud = synth.levels(3600, [(600, 200, -25), (1500, 240, -25)], base=-55)
        quiet = synth.levels(3600, [(600, 200, -50), (1500, 240, -50)], base=-80)
        self.assertLess(st.auto_threshold(st.rolling_floor(quiet)),
                        st.auto_threshold(st.rolling_floor(loud)) - 15)

    def test_out_of_range_values(self):
        db = synth.levels(600, [(100, 200, 3.0)], base=-120)
        threshold = st.auto_threshold(st.rolling_floor(db))
        self.assertTrue(-90 < threshold <= 0)


class Segments(unittest.TestCase):
    def find(self, db, merge_gap=4, min_length=50):
        return [(a * st.HOP_SEC, b * st.HOP_SEC) for a, b in st.find_segments(db, -40, merge_gap, min_length)]

    def test_finds_song(self):
        found = self.find(synth.levels(600, [(100, 200, -25)]))
        self.assertEqual(len(found), 1)
        self.assertAlmostEqual(found[0][0], 100, delta=3)
        self.assertAlmostEqual(found[0][1], 300, delta=3)

    def test_nothing(self):
        self.assertEqual(self.find(synth.levels(600, [])), [])

    def test_song_at_both_ends(self):
        found = self.find(synth.levels(600, [(0, 100, -25), (500, 100, -25)]))
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0][0], 0)
        self.assertEqual(found[1][1], 600)

    def test_drops_short(self):
        db = synth.levels(600, [(100, 30, -25), (300, 80, -25)])
        self.assertEqual(len(self.find(db)), 1)
        self.assertEqual(len(self.find(db, min_length=20)), 2)

    def test_one_second_dip_does_not_split(self):
        db = synth.levels(600, [(100, 100, -25), (201, 100, -25)])
        self.assertEqual(len(self.find(db, merge_gap=0)), 1)

    def test_merge_gap(self):
        # 바닥 레벨로 보면 끊김이 창 때문에 3.5초쯤 길어진다: 3초 끊김이 6.5초 틈이 된다.
        db = synth.levels(900, [(100, 100, -25), (203, 100, -25), (400, 100, -25)])
        self.assertEqual(len(self.find(db)), 3)
        found = self.find(db, merge_gap=8)
        self.assertEqual(len(found), 2)
        self.assertAlmostEqual(found[0][1] - found[0][0], 203, delta=5)
        self.assertEqual(len(self.find(db, merge_gap=120)), 1)

    def test_merge_before_length_check(self):
        # 30초 조각 둘이 붙어 60초가 되면 남는다
        db = synth.levels(600, [(100, 30, -25), (133, 30, -25)])
        self.assertEqual(len(self.find(db)), 0)
        self.assertEqual(len(self.find(db, merge_gap=8)), 1)


class Describe(unittest.TestCase):
    def run_describe(self, songs, total=4000, long_length=360):
        db = synth.levels(total, songs)
        segments = [[synth.frames(s), synth.frames(s + n)] for s, n, _ in songs]
        return st.describe(db, segments, long_length)

    def test_empty(self):
        self.assertEqual(st.describe(synth.levels(100, []), [], 360), [])

    def test_start_and_length(self):
        entries = self.run_describe([(100.5, 200.5, -25)])
        self.assertEqual(entries, [{"start": 100, "length": 200, "note": ""}])

    def test_short(self):
        entries = self.run_describe([(100, 200, -25), (500, 89, -25), (800, 90, -25)])
        self.assertEqual(notes(entries), ["", SHORT, ""])

    def test_near_previous(self):
        # 130초보다 짧은 구간은 앞 구간과 20초 안에 붙어 있으면 표시한다
        entries = self.run_describe([(100, 200, -25), (319, 100, -25), (500, 200, -25), (720, 100, -25),
                                     (1000, 200, -25), (1210, 130, -25)])
        self.assertEqual(notes(entries), ["", SHORT, "", "", "", ""])

    def test_first_segment_near_beginning(self):
        # 첫 구간의 틈은 영상의 시작부터 잰다
        self.assertEqual(notes(self.run_describe([(10, 100, -25), (500, 200, -25)])), [SHORT, ""])
        self.assertEqual(notes(self.run_describe([(30, 100, -25), (500, 200, -25)])), ["", ""])

    def test_quiet(self):
        entries = self.run_describe([(100, 200, -25), (500, 200, -25), (900, 200, -25), (1300, 200, -31.5), (1700, 200, -30)])
        self.assertEqual(notes(entries), ["", "", "", QUIET, ""])

    def test_quiet_compares_with_full_songs_only(self):
        # 짧고 작은 구간이 많아도 보통 레벨은 130초 이상인 구간으로만 잰다
        songs = [(100, 200, -25), (400, 200, -25)] + [(700 + 150 * i, 100, -40) for i in range(5)]
        self.assertEqual(notes(self.run_describe(songs)), ["", ""] + [QUIET] * 5)

    def test_quiet_without_full_songs(self):
        # 130초 이상인 구간이 없으면 모든 구간의 중앙값과 견준다
        songs = [(100, 100, -25), (300, 100, -25), (500, 100, -25), (700, 100, -40)]
        self.assertEqual(notes(self.run_describe(songs)), ["", "", "", QUIET])

    def test_quiet_wins_over_short(self):
        self.assertEqual(notes(self.run_describe([(100, 200, -25), (500, 60, -40)])), ["", QUIET])

    def test_long(self):
        entries = self.run_describe([(100, 360, -25), (600, 361, -25)])
        self.assertEqual(notes(entries), ["", LONG])
        self.assertEqual(notes(self.run_describe([(100, 361, -25)], long_length=600)), [""])


class Analyze(unittest.TestCase):
    def analyze(self, db, **options):
        with mock.patch.object(st, "side_level_db", return_value=db):
            return st.analyze("없는 파일", **options)

    def test_whole_flow(self):
        db = synth.levels(3600, [(300, 200, -25), (700, 250, -27), (1200, 60, -25), (2000, 400, -24)])
        entries, threshold = self.analyze(db)
        self.assertTrue(-59 < threshold < -29)
        self.assertEqual(len(entries), 4)
        for entry, start in zip(entries, (300, 700, 1200, 2000)):
            self.assertAlmostEqual(entry["start"], start, delta=3)
        self.assertEqual(notes(entries), ["", "", SHORT, LONG])

    def test_given_threshold(self):
        db = synth.levels(1200, [(300, 200, -25), (700, 200, -45)])
        self.assertEqual(self.analyze(db, threshold=-30)[1], -30)
        self.assertEqual(len(self.analyze(db, threshold=-30)[0]), 1)
        self.assertEqual(len(self.analyze(db, threshold=-50)[0]), 2)

    def test_mono(self):
        with self.assertRaises(st.TimelineError):
            self.analyze(synth.levels(600, [], base=-110))


if __name__ == "__main__":
    unittest.main()
