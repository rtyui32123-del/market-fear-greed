# -*- coding: utf-8 -*-
"""
시장 심리 점수 (공포-탐욕) : 한국 + 미국

실행 방법
  1) 설치 (처음 한 번만):  pip install yfinance pandas
  2) 실행:                python fear_greed.py
  3) 인터넷 없이 화면만 확인:  python fear_greed.py --demo

점수 계산 방식
  - 지표마다 "오늘 값이 최근 2년 중 어느 위치인지"를 0~100점으로 환산 (낮을수록 공포)
  - 지표 점수들의 단순 평균이 종합 점수
"""
import sys
import math
import webbrowser
from datetime import datetime
from pathlib import Path

import pandas as pd

LOOKBACK = 504          # 비교 기간: 약 2년 (거래일 기준)
MIN_HISTORY = 150       # 점수 계산에 필요한 최소 데이터 수
MIN_INDICATORS = 3      # 종합 점수를 내기 위한 최소 지표 수

BANDS = [               # (상한 점수, 이름, 색)
    (25, "매우 공포", "#1f4e9c"),
    (45, "공포", "#5b8dd6"),
    (55, "중립", "#8a8a8a"),
    (75, "탐욕", "#e08a5b"),
    (101, "매우 탐욕", "#c0392b"),
]


def label_of(score):
    for upper, name, color in BANDS:
        if score < upper:
            return name, color
    return BANDS[-1][1], BANDS[-1][2]


# ---------------------------------------------------------------- 데이터 받기
class Market:
    """시세를 받아서 보관해 두는 창고 (같은 종목을 두 번 받지 않음)"""

    def __init__(self, demo=False):
        self.demo = demo
        self.cache = {}

    def get(self, ticker):
        if ticker not in self.cache:
            self.cache[ticker] = self._demo(ticker) if self.demo else self._download(ticker)
        return self.cache[ticker]

    @staticmethod
    def _download(ticker):
        import yfinance as yf
        s = yf.Ticker(ticker).history(period="3y", auto_adjust=True)["Close"].dropna()
        if s.empty:
            raise ValueError(f"{ticker} 데이터 없음")
        # 시장마다 시간대가 달라서 날짜만 남김
        s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
        return s[~s.index.duplicated(keep="last")]

    @staticmethod
    def _demo(ticker):
        import random
        rnd = random.Random(ticker)
        days = pd.bdate_range(end=datetime.today().date(), periods=750)
        level = 20.0 if ticker == "^VIX" else 100.0
        vals = []
        for _ in days:
            if ticker == "^VIX":
                level = max(10.0, level + (18 - level) * 0.05 + rnd.gauss(0, 1.2))
            else:
                level *= 1 + rnd.gauss(0.0003, 0.011)
            vals.append(level)
        return pd.Series(vals, index=days)


# ---------------------------------------------------------------- 지표 계산
def ret20(s):
    return s.pct_change(20)


def momentum(mk, idx):
    s = mk.get(idx)
    ind = s / s.rolling(125).mean() - 1
    return ind, f"125일 평균 대비 {ind.iloc[-1] * 100:+.1f}%"


def vix_level(mk, t):
    s = mk.get(t)
    return -s, f"VIX {s.iloc[-1]:.1f}"


def realized_vol(mk, idx):
    s = mk.get(idx)
    vol = s.pct_change().rolling(20).std() * math.sqrt(252) * 100
    return -vol, f"20일 변동성 연 {vol.iloc[-1]:.1f}%"


def relative_strength(mk, a, b, text):
    """a의 20일 수익률 - b의 20일 수익률 (a가 강할수록 탐욕)"""
    ind = (ret20(mk.get(a)) - ret20(mk.get(b))).dropna()
    return ind, f"{text} {ind.iloc[-1] * 100:+.1f}%p"


def fx_weakness(mk, t):
    s = mk.get(t)
    chg = ret20(s)
    return -chg, f"원/달러 {s.iloc[-1]:,.0f}원 (20일 {chg.iloc[-1] * 100:+.1f}%)"


def range_position(mk, idx):
    s = mk.get(idx)
    lo, hi = s.rolling(252).min(), s.rolling(252).max()
    ind = (s - lo) / (hi - lo) * 100
    return ind, f"52주 범위의 {ind.iloc[-1]:.0f}% 지점"


MARKETS = {
    "한국 (코스피)": [
        ("시장 모멘텀", lambda m: momentum(m, "^KS11")),
        ("변동성", lambda m: realized_vol(m, "^KS11")),
        ("원/달러 환율", lambda m: fx_weakness(m, "KRW=X")),
        ("안전자산 선호 (주식 대 국고채)", lambda m: relative_strength(m, "^KS11", "148070.KS", "주식-채권 20일")),
        ("위험 선호 (코스닥 대 코스피)", lambda m: relative_strength(m, "^KQ11", "^KS11", "코스닥-코스피 20일")),
        ("52주 고점/저점 위치", lambda m: range_position(m, "^KS11")),
    ],
    "미국 (S&P 500)": [
        ("시장 모멘텀", lambda m: momentum(m, "^GSPC")),
        ("변동성 (VIX)", lambda m: vix_level(m, "^VIX")),
        ("안전자산 선호 (주식 대 국채)", lambda m: relative_strength(m, "SPY", "TLT", "주식-국채 20일")),
        ("정크본드 수요", lambda m: relative_strength(m, "HYG", "IEF", "하이일드-국채 20일")),
        ("시장 폭 (동일가중 대 시총가중)", lambda m: relative_strength(m, "RSP", "SPY", "동일가중-시총가중 20일")),
        ("52주 고점/저점 위치", lambda m: range_position(m, "^GSPC")),
    ],
}


def percentile_score(ind):
    """오늘 값이 최근 2년 중 몇 번째 백분위인지 (0~100)"""
    w = ind.dropna().iloc[-LOOKBACK:]
    if len(w) < MIN_HISTORY:
        raise ValueError("과거 데이터 부족")
    return float((w <= w.iloc[-1]).mean() * 100), w.index[-1]


def evaluate(mk):
    results = {}
    for market, indicators in MARKETS.items():
        rows, dates = [], []
        for name, fn in indicators:
            try:
                ind, detail = fn(mk)
                score, date = percentile_score(ind)
                rows.append({"name": name, "score": score, "detail": detail, "error": None})
                dates.append(date)
            except Exception as e:  # 지표 하나가 실패해도 나머지는 계속
                rows.append({"name": name, "score": None, "detail": "", "error": str(e)[:60]})
        ok = [r["score"] for r in rows if r["score"] is not None]
        total = sum(ok) / len(ok) if len(ok) >= MIN_INDICATORS else None
        results[market] = {
            "rows": rows,
            "total": total,
            "used": len(ok),
            "date": max(dates).strftime("%Y-%m-%d") if dates else "-",
        }
    return results


# ---------------------------------------------------------------- 출력
def print_report(results, demo):
    print()
    if demo:
        print("[데모 모드] 아래 숫자는 가짜 데이터입니다. 실제 시장과 무관합니다.")
    for market, r in results.items():
        print("=" * 62)
        if r["total"] is None:
            print(f"{market} : 계산 불가 (받아온 지표 {r['used']}개)")
        else:
            name, _ = label_of(r["total"])
            print(f"{market} : {r['total']:.0f}점  [{name}]   (기준일 {r['date']})")
        print("-" * 62)
        for row in r["rows"]:
            if row["score"] is None:
                print(f"  {row['name']:<28} 실패: {row['error']}")
            else:
                name, _ = label_of(row["score"])
                print(f"  {row['name']:<28} {row['score']:>3.0f}점 {name:<6} {row['detail']}")
    print("=" * 62)
    print("0~25 매우 공포 / 25~45 공포 / 45~55 중립 / 55~75 탐욕 / 75~100 매우 탐욕")
    print("시장 분위기를 보는 참고 지표이며, 주가 예측이나 투자 권유가 아닙니다.")


def write_html(results, demo, path):
    cards = []
    for market, r in results.items():
        if r["total"] is None:
            head = '<div class="score">-</div><div class="label">계산 불가</div>'
            color = "#8a8a8a"
        else:
            name, color = label_of(r["total"])
            head = (f'<div class="score" style="color:{color}">{r["total"]:.0f}</div>'
                    f'<div class="label" style="background:{color}">{name}</div>')
        trs = []
        for row in r["rows"]:
            if row["score"] is None:
                trs.append(f'<tr><td>{row["name"]}</td><td colspan="3" class="fail">'
                           f'데이터를 받지 못함</td></tr>')
            else:
                n, c = label_of(row["score"])
                trs.append(
                    f'<tr><td>{row["name"]}</td>'
                    f'<td class="num">{row["score"]:.0f}</td>'
                    f'<td><div class="bar"><div style="width:{row["score"]:.0f}%;background:{c}"></div></div>'
                    f'<small>{row["detail"]}</small></td>'
                    f'<td style="color:{c}">{n}</td></tr>')
        pos = 0 if r["total"] is None else r["total"]
        cards.append(f"""
<section>
  <h2>{market}</h2>
  <div class="head">{head}</div>
  <div class="gauge"><div class="pin" style="left:{pos:.0f}%"></div></div>
  <div class="scale"><span>매우 공포</span><span>공포</span><span>중립</span><span>탐욕</span><span>매우 탐욕</span></div>
  <table>{''.join(trs)}</table>
  <p class="meta">기준일 {r['date']} / 사용 지표 {r['used']}개</p>
</section>""")
    demo_note = '<p class="demo">데모 모드: 가짜 데이터입니다. 실제 시장과 무관합니다.</p>' if demo else ""
    html = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>시장 심리 점수</title>
<style>
body{{font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif;background:#f4f5f7;color:#222;margin:0;padding:24px}}
h1{{font-size:22px;margin:0 0 4px}} .sub{{color:#666;margin:0 0 20px;font-size:13px}}
.wrap{{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:20px;max-width:1100px}}
section{{background:#fff;border-radius:12px;padding:20px;box-shadow:0 1px 4px rgba(0,0,0,.08)}}
h2{{font-size:16px;margin:0 0 12px}}
.head{{display:flex;align-items:center;gap:14px}}
.score{{font-size:56px;font-weight:700;line-height:1}}
.label{{color:#fff;padding:6px 14px;border-radius:20px;font-weight:700}}
.gauge{{position:relative;height:12px;border-radius:6px;margin:18px 0 4px;
  background:linear-gradient(90deg,#1f4e9c 0 25%,#5b8dd6 25% 45%,#8a8a8a 45% 55%,#e08a5b 55% 75%,#c0392b 75% 100%)}}
.pin{{position:absolute;top:-5px;width:4px;height:22px;background:#111;border-radius:2px;transform:translateX(-2px)}}
.scale{{display:flex;justify-content:space-between;font-size:11px;color:#777;margin-bottom:14px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
td{{padding:8px 4px;border-top:1px solid #eee;vertical-align:top}}
.num{{font-weight:700;text-align:right;width:32px}}
.bar{{background:#eee;border-radius:4px;height:8px;margin:4px 0;min-width:110px}}
.bar div{{height:8px;border-radius:4px}}
small{{color:#777}} .fail{{color:#aaa}} .meta{{color:#888;font-size:12px;margin:12px 0 0}}
.demo{{background:#fff3cd;padding:10px 14px;border-radius:8px;max-width:1070px}}
.note{{color:#777;font-size:12px;max-width:1100px;margin-top:18px;line-height:1.6}}
</style></head><body>
<h1>시장 심리 점수</h1>
<p class="sub">생성 시각 {datetime.now().strftime('%Y-%m-%d %H:%M')} / 0에 가까울수록 공포, 100에 가까울수록 탐욕</p>
{demo_note}
<div class="wrap">{''.join(cards)}</div>
<p class="note">각 지표 점수는 오늘 값이 최근 2년 중 어느 위치인지를 나타내는 백분위이며, 종합 점수는 지표 점수의 단순 평균입니다.<br>
시장 분위기를 보는 참고 지표이며, 주가 예측이나 투자 권유가 아닙니다.</p>
</body></html>"""
    Path(path).write_text(html, encoding="utf-8")


def main():
    demo = "--demo" in sys.argv
    if not demo:
        try:
            import yfinance  # noqa: F401
        except ImportError:
            print("yfinance가 설치되어 있지 않습니다. 먼저 실행하세요:  pip install yfinance pandas")
            return
        print("시세를 받아오는 중입니다... (10~30초)")
    results = evaluate(Market(demo=demo))
    print_report(results, demo)
    if "--out" in sys.argv:      # 저장 위치 지정:  --out 폴더/파일.html
        out = Path(sys.argv[sys.argv.index("--out") + 1]).resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
    else:
        out = Path(__file__).resolve().parent / "시장심리_리포트.html"
    write_html(results, demo, out)
    print(f"\n리포트 저장: {out}")
    if all(r["total"] is None for r in results.values()):
        # 데이터를 전혀 못 받은 경우: 자동 게시가 빈 화면으로 덮어쓰지 않도록 실패로 종료
        sys.exit(1)
    if "--no-open" not in sys.argv:
        webbrowser.open(out.as_uri())


if __name__ == "__main__":
    main()
