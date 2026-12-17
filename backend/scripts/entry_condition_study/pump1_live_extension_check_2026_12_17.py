"""1번 「지표 확인」 실주문 방식 그대로 — 확장(증거금 추가)을 켜 둔 지금 vs 끄거나 바꾼 것 (2026-12-17 사장님 「실제 운영과 같은 진입·청산으로 다시 시험해줘」).
연구 전용(주문 없음). 12/15 pump548_unseen · 12/16 pump_relax_grid 와 같은 자료(만들 때 쓴 것 + 안 본 2023~2024-12 · 상폐)·진입(지표 8개 약세 확인)·
청산(2배 · TP1 ROI 25% 부터 사다리 · 손절 = 합친 증거금 −60% · 동시 3 · 왕복 0.2% · 펀딩 제외)을 쓴다 — 바꾸는 것은 확장 칸뿐.
칸(Claude가 정함):
  지금      확장 A(수량도 늘림) −58% 에서 500 · 손절 −60%   ← 실주문 설정(part 0.5 · roi 58)
  확장 끔   확장 없음 · 손절 −60%
  끔·넓게   확장 없음 · 손절 −100%(사실상 청산까지)
  증거금만  확장 B(수량 그대로 증거금만) −58% 에서 500 · 손절 합친 증거금 −60%
  증거금 2배 확장 B −58% 에서 1000(사장님 경험 「전체증거금만큼 보증금 추가」)
실행: py -3.14 pump1_live_extension_check_2026_12_17.py  (필요: %TEMP%/surgeU.pkl)
"""
import json, time
from pump_relax_grid_2026_12_16 import *  # noqa: F401,F403 — inject·prep·C·entries·okf·go·P0·split·stats

CELLS = [
    ("지금(확장 A −58% 500)", dict(lev=2, add=58., amt=500., mode="A", sl=60.)),
    ("확장 끔(손절 −60%)", dict(lev=2, add=None, sl=60.)),
    ("확장 끔·손절 −100%", dict(lev=2, add=None, sl=100.)),
    ("증거금만 −58% 500", dict(lev=2, add=58., amt=500., mode="B", sl=60.)),
    ("증거금 2배 −58% 1000", dict(lev=2, add=58., amt=1000., mode="B", sl=60.)),
]

if __name__ == "__main__":
    t0 = time.time()
    inject()
    sig = prep(C.sigs(P0))
    E1 = entries(sig, okf(-9, "둘다", 4))
    print("신호", len(sig), "진입", len(E1), f"{time.time() - t0:.0f}s", flush=True)
    res = []
    for name, kw in CELLS:
        v = go(E1, 3, **kw)
        g = split(v)
        res.append({"cell": name, "kw": kw, "groups": g, "all": stats(v)})
        a, b, al = g["안 본 것 모두"], g["만들 때 쓴 시기·종목"], stats(v)
        print(f"{name} | 전체 {al.get('n',0)}건 승 {al.get('win','-')}% 건당 {al.get('avg','-')} 합 {al.get('sum','-')} 최악 {al.get('worst','-')} 최대손실 {al.get('dd','-')} 구간 {al.get('ci90','-')}"
              f" | 안 본 {a.get('n',0)}건 건당 {a.get('avg','-')} | 쓴 {b.get('n',0)}건 건당 {b.get('avg','-')}", flush=True)
    json.dump({"made": "2026-12-17", "cells": res}, open("pump1_live_extension_check_2026_12_17.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
