#!/usr/bin/env python3
"""자동 검출을 사람이 댓글에 적은 타임라인과 견준다.

collect.py 로 모은 타임라인(eval/data/truth.json)과 levels.py 로 구한 레벨이 있어야 한다.

    python eval/evaluate.py              # 지금 기본값의 성적
    python eval/evaluate.py --videos     # 영상별로
    python eval/evaluate.py --detail     # 길이별, 의심 표시별
    python eval/evaluate.py --grid       # 설정을 바꿔 가며 비교

읽는 법
- 맞음: 댓글의 곡 시각에서 ±tol 초 안에 검출된 시작이 있다.
- 안쪽: 시작은 못 맞췄지만 그 시각이 검출된 구간 안에 있다(앞 곡과 붙었거나, 댓글이 곡 중간을 찍음).
- 늦음: 댓글 시각보다 tol~90초 뒤에 검출된 시작이 있다(댓글이 곡 소개나 잡담부터 찍은 경우가 많다).
- 놓침: 위 어느 것도 아니다. 그중 '무신호'는 그 자리에 좌우 차이 신호 자체가 없는 것(통기타 라이브 등).
- 남음: 댓글에 없는 검출. 댓글이 모든 곡을 적지는 않으므로 전부 오검출은 아니다.
"""
import argparse
import itertools
import json
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import song_timeline as st

DATA = os.path.join(HERE, "data")
# 댓글 타임라인에 섞여 있는, 곡이 아닌 줄
NOT_SONG = re.compile(r"시작|등장|입장|저챗|인트로|오프닝|엔딩|방종|소개|휴식|토크|잡담|삭제|쇼츠|공지|후원|리액션|맛보기")
DEFAULT = {"window": st.FLOOR_WINDOW, "percentile": st.FLOOR_PERCENTILE, "offset": 0.0,
           "merge_gap": 4, "min_length": 50}


def load(name=""):
    """[{videoNo, db, songs: [초]}] - 레벨이 준비된 기준 영상만. name: 묶음 이름 ("" 또는 "2")."""
    with open(os.path.join(HERE, "sample%s.txt" % name), encoding="utf-8") as f:
        sample = {line.strip() for line in f if line.strip() and not line.startswith("#")}
    with open(os.path.join(DATA, "truth%s.json" % name), encoding="utf-8") as f:
        truth = json.load(f)
    videos = []
    for v in truth:
        path = os.path.join(DATA, "levels", "%s.npy" % v["videoNo"])
        if str(v["videoNo"]) not in sample or not os.path.exists(path):
            continue
        songs = sorted(t["start"] for t in v["truth"] if t["title"] and not NOT_SONG.search(t["title"]))
        videos.append({"videoNo": v["videoNo"], "db": np.load(path).astype(np.float64), "songs": songs,
                       "floors": {}})
    return videos


def floor_of(video, window, percentile):
    key = (window, percentile)
    if key not in video["floors"]:
        saved = st.FLOOR_WINDOW, st.FLOOR_PERCENTILE
        st.FLOOR_WINDOW, st.FLOOR_PERCENTILE = window, percentile
        try:
            floor = st.rolling_floor(video["db"])
        finally:
            st.FLOOR_WINDOW, st.FLOOR_PERCENTILE = saved
        video["floors"][key] = (floor, st.auto_threshold(floor))
    return video["floors"][key]


def detect(video, p):
    """[(시작 초, 끝 초)]. song_timeline.find_segments 와 같은 규칙이다."""
    floor, auto = floor_of(video, p["window"], p["percentile"])
    mask = floor > auto + p["offset"]
    edges = np.diff(np.r_[0, mask.astype(int), 0])
    segments = []
    for a, b in zip(np.where(edges == 1)[0], np.where(edges == -1)[0]):
        if segments and (a - segments[-1][1]) * st.HOP_SEC < p["merge_gap"]:
            segments[-1][1] = b
        else:
            segments.append([a, b])
    return [(a * st.HOP_SEC, b * st.HOP_SEC) for a, b in segments if (b - a) * st.HOP_SEC >= p["min_length"]]


def score(video, p, tol):
    """댓글의 곡마다 맞음/안쪽/늦음/놓침을 가리고, 검출마다 댓글과 맞았는지 적는다."""
    segments = detect(video, p)
    starts = [s for s, _ in segments]
    floor, auto = floor_of(video, p["window"], p["percentile"])
    used, offsets, inside, late, nosignal = set(), [], 0, 0, 0
    for t in video["songs"]:
        best = None
        for i, s in enumerate(starts):
            if i not in used and abs(s - t) <= tol and (best is None or abs(s - t) < abs(starts[best] - t)):
                best = i
        if best is not None:
            used.add(best)
            offsets.append(starts[best] - t)
        elif any(s - tol <= t < e for s, e in segments):
            inside += 1
        elif any(tol < s - t <= 90 for s in starts):
            late += 1
        else:
            a, b = int(t / st.HOP_SEC), int(min(len(floor), (t + 120) / st.HOP_SEC))
            nosignal += b <= a or float((floor[a:b] > auto + p["offset"]).mean()) < 0.3
    n = len(video["songs"])
    return {"songs": n, "hit": len(offsets), "inside": inside, "late": late,
            "miss": n - len(offsets) - inside - late, "nosignal": nosignal,
            "detected": len(segments), "extra": len(segments) - len(used), "offsets": offsets,
            "segments": [(s, e, i in used) for i, (s, e) in enumerate(segments)]}


def rates(r):
    r["recall"] = r["hit"] / max(1, r["songs"])
    r["precision"] = r["hit"] / max(1, r["detected"])
    r["f1"] = 2 * r["recall"] * r["precision"] / max(1e-9, r["recall"] + r["precision"])
    return r


def total(videos, p, tol):
    out = {}
    for v in videos:
        for k, x in score(v, p, tol).items():
            out[k] = out.get(k, type(x)()) + x
    return rates(out)


def line(name, r):
    return "%-34s 맞음 %3d/%3d (%4.1f%%) 안쪽 %2d 늦음 %2d 놓침 %2d(무신호 %2d) | 검출 %3d 남음 %3d 정밀 %4.1f%% F1 %.3f" % (
        name, r["hit"], r["songs"], 100 * r["recall"], r["inside"], r["late"], r["miss"], r["nosignal"],
        r["detected"], r["extra"], 100 * r["precision"], r["f1"])


def detail(videos, tol):
    """검출된 구간이 댓글과 맞은 비율을 길이별, 의심 표시별로 본다. '?' 표시 기준을 정할 때 쓴다."""
    lengths = (50, 60, 90, 130, 240, 360, float("inf"))
    by_length, by_note = {}, {}
    for v in videos:
        segments = score(v, DEFAULT, tol)["segments"]
        frames = [(int(s / st.HOP_SEC), int(e / st.HOP_SEC)) for s, e, _ in segments]
        for (s, e, hit), entry in zip(segments, st.describe(v["db"], frames, 360)):
            low = max(x for x in lengths if x <= max(e - s, lengths[0]))
            for table, key in ((by_length, low), (by_note, entry["note"].split(" - ")[0] or "(표시 없음)")):
                table.setdefault(key, [0, 0])
                table[key][0] += 1
                table[key][1] += hit
    print("\n검출된 구간이 댓글과 맞은 비율 - 길이별")
    for low, high in zip(lengths, lengths[1:]):
        n, hit = by_length.get(low, (0, 0))
        print("  %3d~%-4s초  %3d개 중 %3d개 (%2.0f%%)" % (low, "" if high == float("inf") else "%d" % high, n, hit, 100 * hit / max(1, n)))
    print("의심 표시별")
    for note, (n, hit) in sorted(by_note.items()):
        print("  %-12s %3d개 중 %3d개 (%2.0f%%)" % (note, n, hit, 100 * hit / max(1, n)))


def name_of(p):
    return "창%d 백분위%d 기준%+g 틈%g 최소%g" % (p["window"], p["percentile"], p["offset"], p["merge_gap"], p["min_length"])


def grid():
    for window, percentile, offset, merge_gap, min_length in itertools.product(
            (8, 12, 20), (10, 20, 30), (-4, -2, 0, 2, 4), (2, 4, 6, 10), (30, 40, 50, 60, 90)):
        yield {"window": window, "percentile": percentile, "offset": float(offset),
               "merge_gap": merge_gap, "min_length": min_length}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tol", type=float, default=15, help="같은 시작으로 볼 차이(초)")
    ap.add_argument("--videos", action="store_true", help="영상별 성적")
    ap.add_argument("--detail", action="store_true", help="길이별, 의심 표시별로 댓글과 맞은 비율")
    ap.add_argument("--grid", action="store_true", help="설정을 바꿔 가며 비교")
    ap.add_argument("--set", default="", help="기준 영상 묶음. 비우면 sample.txt, 2 면 sample2.txt (확인용)")
    args = ap.parse_args()

    videos = load(args.set)
    if not videos:
        sys.exit("기준 자료가 없습니다. collect.py 와 levels.py 를 먼저 돌리세요.")
    print("기준 영상 %d개, 댓글의 곡 %d개\n" % (len(videos), sum(len(v["songs"]) for v in videos)))

    base = total(videos, DEFAULT, args.tol)
    print(line("기본값 (±%g초)" % args.tol, base))
    for tol in (5, 10, 30):
        if tol != args.tol:
            print(line("  ±%g초로 보면" % tol, total(videos, DEFAULT, tol)))
    offsets = np.array(base["offsets"])
    if len(offsets):
        print("\n검출 시작 - 댓글 시각: 중앙값 %+.1f초, 10%%~90%% 구간 %+.1f ~ %+.1f초" % (
            np.median(offsets), np.percentile(offsets, 10), np.percentile(offsets, 90)))

    if args.videos:
        print()
        for v in videos:
            print(line(str(v["videoNo"]), rates(score(v, DEFAULT, args.tol))))

    if args.detail:
        detail(videos, args.tol)

    if args.grid:
        results = sorted(((total(videos, p, args.tol), p) for p in grid()), key=lambda x: -x[0]["f1"])
        print("\nF1 상위 10개 설정")
        for r, p in results[:10]:
            print(line(name_of(p), r))
        # 한 번에 하나만 바꿨을 때
        print("\n기본값에서 하나만 바꾸면")
        for key, values in (("offset", (-4, -2, 2, 4)), ("merge_gap", (2, 6, 10)), ("min_length", (30, 40, 60, 90)),
                            ("window", (8, 20)), ("percentile", (10, 30))):
            for value in values:
                p = dict(DEFAULT, **{key: value})
                print(line(name_of(p), total(videos, p, args.tol)))
        # 과적합 확인: 영상 절반으로 고른 설정이 나머지 절반에서도 나은가
        print("\n절반으로 고르고 나머지로 확인")
        halves = videos[0::2], videos[1::2]
        for pick, check in (halves, halves[::-1]):
            best = max(grid(), key=lambda p: total(pick, p, args.tol)["f1"])
            print(line("  고른 설정: " + name_of(best), total(check, best, args.tol)))
            print(line("  같은 영상에서 기본값", total(check, DEFAULT, args.tol)))


if __name__ == "__main__":
    main()
