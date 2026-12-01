#!/usr/bin/env python3
"""노래방송 VOD에서 곡이 시작하는 타임라인을 추출한다.

원리: 방송인의 목소리는 좌우 채널에 똑같이 들어가므로 (L-R)을 하면 사라지고,
스테레오 반주(MR)만 남는다. 이 "사이드" 신호가 계속 크게 유지되는 구간을
노래 구간으로 본다.

필요한 것: ffmpeg(PATH에 있어야 함), numpy

사용법:
    python song_timeline.py https://chzzk.naver.com/video/12345
    python song_timeline.py "영상.mp4" -o timeline.txt --min-length 60

주소를 주면 영상을 저장하지 않고 스트림에서 오디오만 읽어 분석한다.
목록을 보면서 고치려면 song_timeline_web.py(브라우저)나 song_timeline_gui.py(창)를 쓴다.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin

import numpy as np

import chzzk
from numpy.lib.stride_tricks import sliding_window_view

SAMPLE_RATE = 8000
HOP = SAMPLE_RATE // 2          # 분석 단위 0.5초
HOP_SEC = HOP / SAMPLE_RATE
FLOOR_WINDOW = 12               # 바닥 레벨을 보는 창 (6초)
FLOOR_PERCENTILE = 20
HTTP_HEADERS = {"User-Agent": "Mozilla/5.0"}
# '?' 표시 기준. 댓글 타임라인과 견줘 정했다 (eval/README.md).
SHORT_LENGTH = 90               # 이보다 짧으면 '짧음' (8개 중 1개만 실제 곡)
FULL_LENGTH = 130               # 이보다 길면 온전한 한 곡으로 본다
NEAR_GAP = 20                   # 앞 구간과 이보다 가깝고 FULL_LENGTH보다 짧으면 앞 곡의 연속
QUIET_DB = 6                    # 온전한 곡들의 보통 레벨보다 이만큼 작으면 '소리가 작음'


def fmt(sec):
    sec = int(sec)
    return "%d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60)


class TimelineError(Exception):
    """사용자에게 그대로 보여줄 수 있는 오류."""


class Cancelled(Exception):
    """분석이 중간에 취소됨."""


def is_url(text):
    return "chzzk.naver.com/" in text or text.startswith(("http://", "https://"))


class HlsStream:
    """HLS(m3u8) 다시보기. 조각을 여러 개씩 동시에 받아 순서대로 넘겨준다.

    ffmpeg에 m3u8 주소를 직접 주면 조각을 하나씩만 받아 매우 느리고,
    중간 위치로 건너뛰는 것도 불안정해서 조각 받기는 직접 한다.
    """
    WORKERS = 16

    def __init__(self, url):
        import requests
        self._requests = requests
        self._local = threading.local()
        response = requests.get(url, headers=HTTP_HEADERS, timeout=30)
        response.raise_for_status()
        self.init_url = None
        self.segments = []          # (시작 초, 조각 주소)
        position, pending = 0.0, None
        for line in response.text.splitlines():
            line = line.strip()
            if line.startswith("#EXT-X-MAP:"):
                m = re.search(r'URI="([^"]+)"', line)
                if m:
                    self.init_url = urljoin(url, m.group(1))
            elif line.startswith("#EXTINF:"):
                pending = float(line[8:].split(",")[0])
            elif line and not line.startswith("#") and pending is not None:
                self.segments.append((position, urljoin(url, line)))
                position, pending = position + pending, None
        if not self.segments:
            raise TimelineError("재생목록에서 영상 조각을 찾지 못했습니다.")
        self.duration = position

    def _get(self, url):
        session = getattr(self._local, "session", None)
        if session is None:
            session = self._local.session = self._requests.Session()
        error = None
        for attempt in range(5):
            try:
                response = session.get(url, headers=HTTP_HEADERS, timeout=30)
                response.raise_for_status()
                return response.content
            except Exception as e:
                error = e
                time.sleep(1 + attempt)
        raise TimelineError("영상 조각을 받지 못했습니다: %s" % error)

    def index_at(self, sec):
        """sec 초가 들어 있는 조각 번호."""
        lo, hi = 0, len(self.segments) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.segments[mid][0] <= sec:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def iter_bytes(self, first=0, last=None, should_stop=None):
        """초기화 조각에 이어 first~last 조각을 순서대로 내놓는다."""
        last = len(self.segments) if last is None else min(last, len(self.segments))
        if self.init_url:
            yield self._get(self.init_url)
        with ThreadPoolExecutor(self.WORKERS) as pool:
            queue, nxt = deque(), first
            try:
                while nxt < last or queue:
                    while nxt < last and len(queue) < self.WORKERS * 3:
                        queue.append(pool.submit(self._get, self.segments[nxt][1]))
                        nxt += 1
                    if should_stop and should_stop():
                        raise Cancelled()
                    yield queue.popleft().result()
            finally:
                for future in queue:
                    future.cancel()

    def export_wav(self, start_sec, length_sec, path):
        """start_sec 초부터 length_sec 초를 WAV로 저장한다. 파일의 0초가 start_sec이다."""
        start_sec = max(0, start_sec)
        first = self.index_at(start_sec)
        skip = start_sec - self.segments[first][0]      # 조각 앞부분은 잘라낸다
        last = self.index_at(min(self.duration, start_sec + length_sec)) + 1
        data = b"".join(self.iter_bytes(first, last))
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", "pipe:0", "-ss", "%.3f" % skip,
             "-vn", "-ac", "2", "-ar", "44100", path],
            input=data, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        if result.returncode != 0 or not os.path.exists(path):
            raise TimelineError("미리듣기 구간을 만들지 못했습니다.\n%s"
                                % result.stderr.decode("utf-8", "replace")[-300:])


def probe_duration(path):
    """파일 길이(초). 알 수 없으면 0."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", path], capture_output=True, timeout=30).stdout
        return int(float(out.decode().strip()))
    except Exception:
        return 0


def resolve_media(target):
    """파일 경로나 치지직 다시보기 주소에서 분석과 재생에 필요한 정보를 모은다.

    반환: {"source": 분석 입력(파일 경로, mp4 주소, 또는 HlsStream), "title", "duration",
           "video": 브라우저 재생용 {"type": "hls"|"mp4"|"file", ...}}
    주소일 때 분석은 영상을 저장하지 않고 가장 낮은 화질의 스트림으로 한다.
    """
    if not is_url(target):
        if not os.path.isfile(target):
            raise TimelineError("파일이 없습니다: %s" % target)
        return {"source": target, "title": os.path.splitext(os.path.basename(target))[0],
                "duration": probe_duration(target), "video": {"type": "file"}}

    video_no = chzzk.parse_video_no(target)
    if not video_no:
        raise TimelineError("치지직 다시보기 주소가 아닙니다: %s" % target)
    try:
        meta = chzzk.video_info(video_no, chzzk.load_cookies())
        if meta["adult"] and not meta["video_id"]:
            raise TimelineError("성인 인증이 필요한 영상입니다. README의 쿠키 설정을 참고하세요.")
        if meta["rewind_json"]:
            master_url, variants = chzzk.hls_playlists(meta["rewind_json"])
            source = HlsStream(variants[0][1])
            video = {"type": "hls", "url": master_url}
        else:
            qualities = chzzk.mp4_qualities(meta["video_id"], meta["in_key"])
            source = qualities[0][1]
            video = {"type": "mp4", "qualities": [{"height": h, "url": u} for h, u in qualities]}
    except TimelineError:
        raise
    except Exception as e:
        raise TimelineError("다시보기 정보를 가져오지 못했습니다: %s" % e)
    duration = meta.get("duration") or (source.duration if isinstance(source, HlsStream) else 0)
    return {"source": source, "title": meta["title"] or video_no,
            "duration": int(duration), "video": video}


def resolve_source(target):
    """resolve_media의 (분석 입력, 제목, 길이 초)만 돌려준다."""
    media = resolve_media(target)
    return media["source"], media["title"], media["duration"]


def side_level_db(source, progress=None, should_stop=None):
    """0.5초 단위 사이드 채널(L-R) RMS를 dB로 반환한다.

    progress(초): 진행 상황 콜백, should_stop(): True를 돌려주면 중단한다.
    """
    if not shutil.which("ffmpeg"):
        raise TimelineError("ffmpeg를 찾을 수 없습니다. 설치 후 PATH에 추가하세요.")
    cmd = ["ffmpeg", "-v", "error"]
    hls = isinstance(source, HlsStream)
    if hls:
        # 빠진 구간이 있어도 시각이 밀리지 않도록 타임스탬프에 맞춰 무음을 채운다.
        cmd += ["-i", "pipe:0", "-af", "aresample=async=1"]
    else:
        if source.startswith(("http://", "https://")):
            cmd += ["-user_agent", HTTP_HEADERS["User-Agent"], "-reconnect", "1",
                    "-reconnect_streamed", "1", "-reconnect_delay_max", "10"]
        cmd += ["-i", source]
    cmd += ["-vn", "-ac", "2", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.PIPE if hls else None)
    feeder, feed_error = None, []
    if hls:
        def feed():
            try:
                for data in source.iter_bytes(should_stop=should_stop):
                    proc.stdin.write(data)
            except BrokenPipeError:
                pass
            except BaseException as e:
                feed_error.append(e)
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
    stderr_text = []
    drain = threading.Thread(target=lambda: stderr_text.append(proc.stderr.read()), daemon=True)
    drain.start()
    block = HOP * 4             # 16bit 스테레오 0.5초
    chunks, done = [], 0
    try:
        while True:
            if should_stop and should_stop():
                raise Cancelled()
            buf = proc.stdout.read(block * 120)
            if not buf:
                break
            pcm = np.frombuffer(buf[:len(buf) // 4 * 4], dtype=np.int16)
            pcm = pcm.astype(np.float32).reshape(-1, 2) / 32768
            n = len(pcm) // HOP
            if n == 0:
                continue
            pcm = pcm[:n * HOP].reshape(n, HOP, 2)
            side = (pcm[:, :, 0] - pcm[:, :, 1]) / 2
            chunks.append(np.sqrt((side ** 2).mean(axis=1)))
            done += n
            if progress:
                progress(done * HOP_SEC)
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    code = proc.wait()
    drain.join()
    if feeder:
        feeder.join()
    if feed_error:
        if isinstance(feed_error[0], (Cancelled, TimelineError)):
            raise feed_error[0]
        raise TimelineError("스트림을 읽지 못했습니다: %s" % feed_error[0])
    message = b"".join(stderr_text).decode("utf-8", "replace").strip()
    if code != 0 and not chunks:
        raise TimelineError("ffmpeg가 오디오를 읽지 못했습니다.\n%s" % message[-500:])
    if not chunks:
        raise TimelineError("오디오 트랙을 찾지 못했습니다.")
    return 20 * np.log10(np.concatenate(chunks) + 1e-6)


def rolling_floor(db):
    """짧은 숨 고르기에 흔들리지 않도록, 창 안의 낮은 쪽 레벨을 구한다."""
    left = FLOOR_WINDOW // 2
    padded = np.pad(db, (left, FLOOR_WINDOW - left - 1), mode="edge")
    return np.percentile(sliding_window_view(padded, FLOOR_WINDOW),
                         FLOOR_PERCENTILE, axis=1)


def auto_threshold(floor):
    """반주 있음/없음 두 무리를 가르는 경계값(Otsu)."""
    values = np.clip(floor, -90, 0)
    hist, edges = np.histogram(values, bins=180, range=(-90, 0))
    centers = (edges[:-1] + edges[1:]) / 2
    weight = np.cumsum(hist).astype(float)
    total = weight[-1]
    mass = np.cumsum(hist * centers)
    w0, w1 = weight[:-1], total - weight[:-1]
    valid = (w0 > 0) & (w1 > 0)
    m0 = np.where(valid, mass[:-1] / np.maximum(w0, 1), 0)
    m1 = np.where(valid, (mass[-1] - mass[:-1]) / np.maximum(w1, 1), 0)
    between = np.where(valid, w0 * w1 * (m0 - m1) ** 2, -1)
    return float(edges[int(between.argmax()) + 1])


def find_segments(db, threshold, merge_gap, min_length):
    """(시작 프레임, 끝 프레임) 목록을 반환한다."""
    mask = rolling_floor(db) > threshold
    edges = np.diff(np.r_[0, mask.astype(int), 0])
    starts, ends = np.where(edges == 1)[0], np.where(edges == -1)[0]
    segments = []
    for a, b in zip(starts, ends):
        if segments and (a - segments[-1][1]) * HOP_SEC < merge_gap:
            segments[-1][1] = b
        else:
            segments.append([a, b])
    return [s for s in segments if (s[1] - s[0]) * HOP_SEC >= min_length]


def describe(db, segments, long_length):
    """각 구간을 {"start": 초, "length": 초, "note": 의심 표시} 로 만든다."""
    if not segments:
        return []
    levels = [float(np.median(db[a:b])) for a, b in segments]
    # 보통 레벨은 온전한 곡들로만 잰다. 짧은 BGM 구간이 많은 방송에서 기준이 끌려 내려가지 않게.
    full = [level for (a, b), level in zip(segments, levels) if (b - a) * HOP_SEC >= FULL_LENGTH]
    typical = float(np.median(full or levels))
    entries, prev_end = [], 0.0
    for (a, b), level in zip(segments, levels):
        start, length = a * HOP_SEC, (b - a) * HOP_SEC
        gap, prev_end = start - prev_end, b * HOP_SEC
        note = ""
        if level < typical - QUIET_DB:
            note = "? 소리가 작음 - 대기화면 BGM일 수 있음"
        elif length < SHORT_LENGTH or (gap < NEAR_GAP and length < FULL_LENGTH):
            note = "? 짧음 - 앞 곡의 연속/재시작일 수 있음"
        elif length > long_length:
            note = "? 김 - 두 곡이 붙었을 수 있음"
        entries.append({"start": int(start), "length": int(length), "note": note})
    return entries


def analyze(source, threshold=None, merge_gap=4, min_length=50, long_length=360,
            progress=None, should_stop=None):
    """곡 구간 목록과 실제로 쓴 기준값(dB)을 반환한다."""
    db = side_level_db(source, progress, should_stop)
    if db.max() < -70:
        raise TimelineError("좌우 채널 차이가 거의 없습니다(모노 음원). 이 방식으로는 구간을 나눌 수 없습니다.")
    if threshold is None:
        threshold = auto_threshold(rolling_floor(db))
    segments = find_segments(db, threshold, merge_gap, min_length)
    return describe(db, segments, long_length), threshold


LINE_RE = re.compile(r"^\s*(?:(\d+)\s+)?(\d+:\d{2}:\d{2}|\d{1,2}:\d{2})(?:\s+\((\d+):(\d{2})\))?\s*(.*)$")


def parse_time(text):
    """'H:MM:SS' 또는 'MM:SS'를 초로 바꾼다. 형식이 틀리면 None."""
    parts = text.strip().split(":")
    if not 2 <= len(parts) <= 3 or not all(p.isdigit() for p in parts):
        return None
    sec = 0
    for p in parts:
        sec = sec * 60 + int(p)
    return sec


def format_entries(entries):
    """'번호 시작 (길이) 메모' 형식의 줄 목록. 열 사이는 공백 한 칸."""
    lines = []
    for i, e in enumerate(entries, 1):
        parts = [str(i), fmt(e["start"])]
        if e.get("length"):
            parts.append("(%d:%02d)" % (e["length"] // 60, e["length"] % 60))
        if e.get("note"):
            parts.append(e["note"])
        lines.append(" ".join(parts))
    return lines


def parse_entries(text):
    """format_entries가 만든 텍스트를 다시 구간 목록으로 읽는다."""
    entries = []
    for line in text.splitlines():
        m = LINE_RE.match(line)
        if not m:
            continue
        length = int(m.group(3)) * 60 + int(m.group(4)) if m.group(3) else 0
        entries.append({"start": parse_time(m.group(2)), "length": length, "note": m.group(5).strip()})
    return entries


def main():
    ap = argparse.ArgumentParser(description="노래방송 VOD에서 곡 시작 타임라인을 추출합니다.")
    ap.add_argument("video", help="치지직 다시보기 주소, 또는 영상/오디오 파일")
    ap.add_argument("-o", "--output", help="결과 파일 (기본: '<제목> 타임라인.txt')")
    ap.add_argument("--threshold", type=float,
                    help="반주로 볼 사이드 레벨(dB). 생략하면 자동으로 정함")
    ap.add_argument("--merge-gap", type=float, default=4,
                    help="이보다 짧게 끊긴 구간은 한 곡으로 합침(초, 기본 4)")
    ap.add_argument("--min-length", type=float, default=50,
                    help="이보다 짧은 구간은 버림(초, 기본 50)")
    ap.add_argument("--long-length", type=float, default=360,
                    help="이보다 긴 구간은 '두 곡일 수 있음'으로 표시(초, 기본 360)")
    args = ap.parse_args()

    def progress(sec):
        print("\r오디오 분석 중... %s" % fmt(sec), end="", file=sys.stderr)

    try:
        source, title, _ = resolve_source(args.video)
        entries, threshold = analyze(source, args.threshold, args.merge_gap,
                                     args.min_length, args.long_length, progress)
    except TimelineError as e:
        sys.exit("\n%s" % e)
    print(file=sys.stderr)

    if args.output:
        output = args.output
    elif is_url(args.video):
        output = title + " 타임라인.txt"
    else:
        output = os.path.splitext(args.video)[0] + " 타임라인.txt"
    lines = format_entries(entries)
    with open(output, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))

    print("\n".join(lines))
    print("\n구간 %d개 (기준 %.1f dB) -> %s" % (len(entries), threshold, output), file=sys.stderr)


if __name__ == "__main__":
    main()
