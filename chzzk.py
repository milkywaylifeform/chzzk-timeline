"""치지직 다시보기 정보 조회.

chzzk-vod-downloader-v2 의 content/network.py 에서 필요한 부분만 옮겨 다듬은 것이다.
"""
import json
import os
import platform
import re
import xml.etree.ElementTree as ET
from urllib.parse import urljoin

import requests

CHZZK_API = "https://api.chzzk.naver.com"
NAVER_API = "https://apis.naver.com"
HEADERS = {"User-Agent": "Mozilla/5.0"}
TIMEOUT = 30


def parse_video_no(url):
    """다시보기 주소에서 영상 번호를 꺼낸다. 다시보기 주소가 아니면 None."""
    match = re.search(r"chzzk\.naver\.com/video/(\w+)", url)
    return match.group(1) if match else None


def load_cookies():
    """성인 인증 영상용 쿠키(NID_AUT, NID_SES).

    환경 변수 CHZZK_NID_AUT / CHZZK_NID_SES 가 있으면 그것을, 없으면
    chzzk-vod-downloader-v2 를 쓰고 있을 때 그 설정 파일의 값을 읽는다.
    """
    if os.getenv("CHZZK_NID_AUT") and os.getenv("CHZZK_NID_SES"):
        return {"NID_AUT": os.environ["CHZZK_NID_AUT"], "NID_SES": os.environ["CHZZK_NID_SES"]}
    system = platform.system()
    if system == "Windows":
        base = os.getenv("APPDATA", "")
    elif system == "Darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.getenv("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    try:
        with open(os.path.join(base, "chzzk-vod-downloader-v2", "config.json"), encoding="utf-8") as f:
            cookies = json.load(f).get("cookies", {})
        return {k: v for k, v in cookies.items() if v}
    except (OSError, ValueError):
        return {}


def video_info(video_no, cookies=None):
    """영상 정보. rewind_json 이 있으면 HLS(라이브 다시보기), 없으면 mp4(DASH) 영상이다."""
    response = requests.get("%s/service/v2/videos/%s" % (CHZZK_API, video_no),
                            cookies=cookies or {}, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    content = response.json().get("content") or {}
    return {
        "video_id": content.get("videoId"),
        "in_key": content.get("inKey"),
        "adult": content.get("adult"),
        "rewind_json": content.get("liveRewindPlaybackJson"),
        "title": re.sub(r'[\\/:\*\?"<>|\n]', "", content.get("videoTitle") or ""),
        "duration": content.get("duration") or 0,
    }


def mp4_qualities(video_id, in_key):
    """mp4 영상의 [(세로 해상도, 주소)] 목록, 낮은 화질부터."""
    response = requests.get("%s/neonplayer/vodplay/v2/playback/%s?key=%s" % (NAVER_API, video_id, in_key),
                            headers={"Accept": "application/dash+xml"}, timeout=TIMEOUT)
    response.raise_for_status()
    ns = {"mpd": "urn:mpeg:dash:schema:mpd:2011"}
    qualities = []
    for rep in ET.fromstring(response.text).findall(".//mpd:Representation", namespaces=ns):
        base_url = rep.find(".//mpd:BaseURL", namespaces=ns)
        if base_url is None or base_url.text.endswith("/hls/") or not rep.get("width"):
            continue
        qualities.append((min(int(rep.get("width")), int(rep.get("height"))), base_url.text))
    return sorted(qualities)


def hls_playlists(rewind_json):
    """HLS 영상의 (마스터 재생목록 주소, [(세로 해상도, 화질별 재생목록 주소)] 낮은 화질부터)."""
    master_url = json.loads(rewind_json)["media"][0]["path"]
    response = requests.get(master_url, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    lines = response.text.splitlines()
    variants = []
    for i, line in enumerate(lines):
        match = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
        if match and i + 1 < len(lines):
            height = min(int(match.group(1)), int(match.group(2)))
            variants.append((height, urljoin(master_url, lines[i + 1].strip())))
    return master_url, sorted(variants)
