"""검사에 쓰는 가짜 방송 레벨. 네트워크도 ffmpeg도 쓰지 않는다."""
import numpy as np

import song_timeline as st

TALK_DB = -60.0     # 말만 하는 자리의 좌우 차이 레벨
SONG_DB = -25.0     # 반주가 나오는 자리


def frames(seconds):
    return int(round(seconds / st.HOP_SEC))


def levels(total_sec, songs, base=TALK_DB):
    """songs: [(시작 초, 길이 초, dB)]. 그 밖의 자리는 base 로 채운 0.5초 단위 레벨."""
    db = np.full(frames(total_sec), base, dtype=np.float32)
    for start, length, level in songs:
        db[frames(start):frames(start + length)] = level
    return db


def broadcast(seed):
    """곡, 짧은 조각, 작은 BGM, 곡 중간의 끊김이 섞인 방송 하나를 만든다. 같은 seed면 같은 결과."""
    rng = np.random.RandomState(seed)
    parts = []
    for _ in range(rng.randint(8, 30)):
        parts.append(TALK_DB + rng.uniform(-8, 8) + rng.normal(0, 3, frames(rng.uniform(1, 400))))
        kind = rng.choice(["song", "song", "song", "short", "bgm", "long"])
        length = {"song": rng.uniform(130, 330), "short": rng.uniform(20, 130),
                  "bgm": rng.uniform(40, 500), "long": rng.uniform(360, 700)}[kind]
        level = SONG_DB + rng.uniform(-6, 6) - (14 if kind == "bgm" else 0)
        song = level + rng.normal(0, 2.5, frames(length))
        for _ in range(rng.randint(0, 4)):          # 반주가 잠깐 끊기는 자리
            at = rng.randint(0, len(song))
            song[at:at + frames(rng.uniform(0.5, 8))] = TALK_DB
        parts.append(song)
    parts.append(TALK_DB + rng.normal(0, 3, frames(rng.uniform(1, 200))))
    return np.clip(np.concatenate(parts), -120, 0).astype(np.float32)
