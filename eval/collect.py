#!/usr/bin/env python3
"""기준 자료 모으기: 댓글에 타임라인이 달린 노래방송 다시보기를 찾는다.

음악/노래 카테고리의 다시보기 목록을 훑으면서 댓글을 읽고, 타임스탬프로 시작하는
줄이 여러 개 있는 댓글을 사람이 만든 타임라인으로 본다. 결과는 eval/data/truth.json.
댓글 작성자 정보는 저장하지 않는다.

    python eval/collect.py --scan 2000 --want 40
    python eval/collect.py --scan 4000 --want 120 --out found2.json   # 다른 파일에 쓰기
    python eval/collect.py --sample        # eval/sample.txt 의 영상만 다시 받기
"""
import argparse
import json
import os
import re
import time

import requests

HEADERS = {"User-Agent": "Mozilla/5.0"}
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
LIST_URL = "https://api.chzzk.naver.com/service/v2/categories/ETC/music/videos"
COMMENT_URL = ("https://apis.naver.com/nng_main/nng_comment_api/v1/type/STREAMING_VIDEO/id/%s/comments"
               "?limit=30&offset=0&orderType=POPULAR&pagingType=PAGE")
# 줄 머리의 번호나 기호는 건너뛰고, 타임스탬프로 시작하는 줄만 본다.
LINE_RE = re.compile(r"^\s*(?:\d{1,2}[.)]\s+|[-*•·▶☞]\s*)?\[?(\d{1,2}:\d{2}:\d{2}|\d{1,3}:\d{2})\]?\s*[-~:]?\s*(.*)$")


def get_json(url, params=None):
    for attempt in range(4):
        try:
            r = requests.get(url, params=params, headers=HEADERS, timeout=30)
            if r.status_code == 200:
                return r.json().get("content") or {}
        except (requests.RequestException, ValueError):
            pass
        time.sleep(1 + attempt)
    return {}


def to_sec(text):
    sec = 0
    for part in text.split(":"):
        sec = sec * 60 + int(part)
    return sec


def parse_timeline(text, duration):
    """댓글 한 개에서 [{start, title}] 를 뽑는다."""
    items = []
    for line in text.splitlines():
        m = LINE_RE.match(line)
        if m and to_sec(m.group(1)) < duration:
            items.append({"start": to_sec(m.group(1)), "title": m.group(2).strip()})
    return items


def best_timeline(video_no, duration, min_items):
    best = []
    data = (get_json(COMMENT_URL % video_no).get("comments") or {}).get("data") or []
    for row in data:
        comment = row.get("comment") or {}
        if comment.get("deleted") or comment.get("hideByCleanBot"):
            continue
        items = parse_timeline(comment.get("content") or "", duration)
        if len(items) > len(best):
            best = items
    return best if len(best) >= min_items else []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", type=int, default=2000, help="목록에서 훑을 영상 수")
    ap.add_argument("--want", type=int, default=40, help="이만큼 찾으면 멈춤")
    ap.add_argument("--min-items", type=int, default=6, help="타임라인으로 볼 최소 줄 수")
    ap.add_argument("--min-hours", type=float, default=1.0)
    ap.add_argument("--max-hours", type=float, default=6.0)
    ap.add_argument("--out", default="truth.json", help="eval/data 안에 쓸 파일 이름 (--scan 일 때)")
    ap.add_argument("--sample", action="store_true", help="목록을 훑지 않고 eval/sample.txt 의 영상만 받음")
    args = ap.parse_args()

    os.makedirs(DATA, exist_ok=True)
    if args.sample:
        found = []
        with open(os.path.join(os.path.dirname(DATA), "sample.txt"), encoding="utf-8") as f:
            numbers = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        for number in numbers:
            info = get_json("https://api.chzzk.naver.com/service/v2/videos/" + number)
            items = best_timeline(number, info.get("duration") or 0, args.min_items)
            time.sleep(0.15)
            if items:
                found.append({"videoNo": int(number), "duration": info["duration"],
                              "publishDate": info.get("publishDate"), "truth": items})
            else:
                print("%s: 타임라인 댓글을 찾지 못했습니다." % number)
        with open(os.path.join(DATA, "truth.json"), "w", encoding="utf-8") as f:
            json.dump(found, f, ensure_ascii=False, indent=1)
        print("기준 영상 %d개 중 타임라인 %d개" % (len(numbers), len(found)))
        return
    found, seen, checked, cursor = [], 0, 0, {}
    while seen < args.scan and len(found) < args.want:
        page = get_json(LIST_URL, dict(size=50, **cursor))
        videos = page.get("data") or []
        if not videos:
            break
        for v in videos:
            seen += 1
            hours = (v.get("duration") or 0) / 3600
            if (v.get("videoType") != "REPLAY" or v.get("adult") or not v.get("commentActive")
                    or not args.min_hours <= hours <= args.max_hours):
                continue
            checked += 1
            items = best_timeline(v["videoNo"], v["duration"], args.min_items)
            time.sleep(0.15)
            if items:
                found.append({"videoNo": v["videoNo"], "duration": v["duration"],
                              "publishDate": v.get("publishDate"), "truth": items})
                print("%s  %4.1fh  %2d줄  %s" % (v["videoNo"], hours, len(items), items[0]["title"][:30]), flush=True)
                if len(found) >= args.want:
                    break
        cursor = (page.get("page") or {}).get("next") or {}
        if not cursor:
            break
    with open(os.path.join(DATA, args.out), "w", encoding="utf-8") as f:
        json.dump(found, f, ensure_ascii=False, indent=1)
    print("목록 %d개 중 %d개의 댓글을 확인, 타임라인 %d개" % (seen, checked, len(found)))


if __name__ == "__main__":
    main()
