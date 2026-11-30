"""Avengers: Doomsday @ Cinemark Redwood City: 좋은 자리가 나면 폰으로 ntfy 알림.

NTFY_TOPIC 환경변수 필요 (폰 ntfy 앱에서 구독한 topic).
python watch.py          # 계속 감시 + 알림
python watch.py --once   # 한 번만 확인 + 알림 (GitHub Actions용)
python watch.py --test   # 좌석 판정 로직 self-check
"""
import datetime as dt
import json
import os
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")
STATE = pathlib.Path(__file__).with_name("seen.json")  # 이미 알린 좌석 (실행 사이에 유지)
DAYS = ["2026-12-17", "2026-12-18"]    # 목, 금
START_HOUR, END_HOUR = 19, 22          # 19:00 <= 시작 < 22:00
SKIP_ROWS = {"A", "B"}                 # 제외할 줄 (C열부터 감시)
CENTER = 0.6                           # 가운데 60% 폭만
PARTY = 2                              # 붙어 있어야 하는 자리 수 (2명이면 2)
INTERVAL = 120                         # 초

MOVIE, THEATER, ZIP = 110907, 485, "94063"
BASE = "https://www.cinemark.com"
PST = dt.timezone(dt.timedelta(hours=-8))  # ponytail: 12월이라 PST 고정. DST 기간에 쓰려면 tzdata + ZoneInfo
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"}


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return r.read().decode("utf-8")


def showtimes():
    for day in DAYS:
        j = json.loads(get(f"{BASE}/papi/movies/{MOVIE}/showtimes?date={day}&zipCode={ZIP}&pageSize=5"))
        for th in j["theaters"]:
            if th["theaterId"] != THEATER:
                continue
            for pt in th["showtimesByPrintType"]:
                fmt = " ".join(k for k in ("XD", "3D", "D-Box") if k in pt["printTypeName"]) or "Standard"
                if "3D" in fmt:
                    continue
                for s in pt["showtimes"]:
                    t = dt.datetime.fromisoformat(s["startTime"].replace("Z", "+00:00")).astimezone(PST)
                    if t.date().isoformat() == day and START_HOUR <= t.hour < END_HOUR and t > dt.datetime.now(PST):
                        yield s, t, fmt


def seat_url(s, t):
    q = urllib.parse.urlencode({
        "cinemarkMovieId": MOVIE, "linkedShowtimeId": s.get("linkedShowtimeId", 0),
        "showtime": t.strftime("%Y-%m-%dT%H:%M:%S"), "showtimeId": s["id"], "theaterId": THEATER,
    })
    return f"{BASE}/TicketSeatMap/?{q}"


def seats(html):
    """[(이름, row_idx, col_idx, 예매가능)] - 일반 좌석만 (휠체어/동반석/D-BOX 제외)."""
    out = []
    for tag in re.findall(r"<button [^>]*seatBlock[^>]*>", html):
        a = dict(re.findall(r'(\w+)="([^"]*)"', tag))
        row, num, r, c, _ = a["info"].split(",")
        out.append((row + num, int(r), int(c), a["available"] == "True" and a["seatType"] == "seat"))
    return out


def good_runs(seats, party=PARTY):
    """좋은 구역 안에서 붙어 있는 빈자리 묶음 중 party 이상인 것."""
    if not seats:
        return []
    cols = max(c for _, _, c, _ in seats) + 1
    ok = sorted((r, c, n) for n, r, c, avail in seats
                if avail and n.rstrip("0123456789") not in SKIP_ROWS
                and abs(c - (cols - 1) / 2) <= CENTER * cols / 2)
    runs, cur = [], []
    for r, c, n in ok:
        if cur and (r, c) != (cur[-1][0], cur[-1][1] + 1):
            runs.append(cur)
            cur = []
        cur.append((r, c, n))
    if cur:
        runs.append(cur)
    return [[n for _, _, n in run] for run in runs if len(run) >= party]


def notify(title, msg, url):
    req = urllib.request.Request(f"https://ntfy.sh/{NTFY_TOPIC}", data=msg.encode("utf-8"),
                                 headers={"Title": title, "Click": url, "Priority": "high", "Tags": "movie_camera"})
    urllib.request.urlopen(req, timeout=30).close()


def main(once=False):
    if not NTFY_TOPIC:
        sys.exit("NTFY_TOPIC 환경변수를 설정하세요")
    # showtime id -> 이미 알린 좌석들 (빠졌다가 다시 나오면 또 알림)
    told = json.loads(STATE.read_text()) if STATE.exists() else {}
    while True:
        try:
            for s, t, fmt in showtimes():
                url = seat_url(s, t)
                runs = good_runs(seats(get(url)))
                names = {n for run in runs for n in run}
                new = names - set(told.get(str(s["id"]), []))
                told[str(s["id"])] = sorted(names)
                label = f"{t:%a %m/%d %I:%M%p} {fmt}"
                print(f"{dt.datetime.now(PST):%H:%M:%S}  {label:28} {' / '.join(' '.join(r) for r in runs) or '-'}")
                if new:
                    notify(f"Doomsday {label}", "Good seats: " + " / ".join(" ".join(r) for r in runs)
                           + f"\nChecked {dt.datetime.now(PST):%m/%d %I:%M:%S %p} PST", url)
                time.sleep(1)
        except Exception as e:
            print("error:", e)
            if once:
                raise  # Actions에서 실패로 보이게
        finally:
            STATE.write_text(json.dumps(told))
        if once:
            return
        time.sleep(INTERVAL)


def _test():
    s = [("A5", 0, 5, True), ("C5", 2, 5, True), ("J4", 9, 4, True), ("J5", 9, 5, True),
         ("J0", 9, 0, True), ("E9", 4, 9, False), ("A0", 0, 0, False)]  # 10칸 폭: A열, 구석 J0 탈락
    assert good_runs(s, 1) == [["C5"], ["J4", "J5"]], good_runs(s, 1)
    assert good_runs(s, 2) == [["J4", "J5"]]
    assert good_runs(s, 3) == []
    print("ok")


if __name__ == "__main__":
    _test() if "--test" in sys.argv else main(once="--once" in sys.argv)
