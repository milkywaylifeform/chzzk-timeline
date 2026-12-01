#!/usr/bin/env python3
"""기준 자료 영상들의 0.5초 단위 L-R 레벨을 구해 eval/data/levels/<번호>.npy 로 저장한다.

영상 하나에 스트림 전체를 읽으므로 오래 걸린다. 이미 있는 것은 건너뛴다.

    python eval/levels.py            # eval/sample.txt 의 영상 전부
    python eval/levels.py 16384755   # 고른 것만
"""
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import song_timeline as st

LEVELS = os.path.join(HERE, "data", "levels")


def sample():
    with open(os.path.join(HERE, "sample.txt"), encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip() and not line.startswith("#")]


def main():
    os.makedirs(LEVELS, exist_ok=True)
    for video_no in sys.argv[1:] or sample():
        path = os.path.join(LEVELS, video_no + ".npy")
        if os.path.exists(path):
            continue
        began = time.time()
        try:
            source, _title, duration = st.resolve_source("https://chzzk.naver.com/video/" + video_no)
            db = st.side_level_db(source)
        except st.TimelineError as e:
            print("%s 실패: %s" % (video_no, str(e).splitlines()[0]), flush=True)
            continue
        np.save(path, db.astype(np.float32))
        print("%s  %s  %.0f초" % (video_no, st.fmt(duration), time.time() - began), flush=True)


if __name__ == "__main__":
    main()
