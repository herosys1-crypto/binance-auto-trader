"""사다리 + OBV 거르기 반박 (2026-12-31). U4 에서 ≥25%·≥10% 가 통과한 뒤의 확인.
 near: 기준 15·20·30·35·40% (간격 50%) — 이웃 칸도 두 기간 모두 1,000 넘는 손실 비율이 줄고 평균이 줄지 않아야 한다.
 gap : 기준 25% 를 간격 25%·100% 에서.
 rand: 같은 통과 비율로 신호를 무작위로 거르기 8번(종목·봉마다) — OBV 가 이보다 나아야 「고르는 힘」이 있다.
주문 없음 · 연구 전용. 실행: OUTDIR PANEL … near|gap|rand"""
import os, sys, subprocess
HERE = os.path.dirname(os.path.abspath(__file__)); M = sys.argv[1]
src = open(os.path.join(HERE, "newpeak_ladder_safe_entry_study_2026_12_28.py"), encoding="utf-8").read()
D = {"near": (.15, .2, .3, .35, .4), "gap": (0, .25), "rand": (.25,)}[M]; k = len(D) + (8 if M == "rand" else 0); gaps = {"gap": "(.25, 1.)"}.get(M, "(.5,)")
fn = [f"OBV{d:.2f}" for d in D] + ([f"무작위{i}" for i in range(8)] if M == "rand" else [])
src = src.replace('FN = ["없음"', f"FN = {fn} + [\"x\"").replace("for fi in range(8) for gap in (.25, .5, 1.)]", f"for fi in range({k}) for gap in {gaps}]")
fl = f"[dr >= d for d in {D}]" + (" + [(np.random.default_rng([j, i]).random(m) < (dr[rev] >= .25).mean()) if rev.any() else np.ones(m, bool) for i in range(8)]" if M == "rand" else "")
src = src.replace("    FL = [np.ones(m, bool), age,", f"    vv = B['q'] / np.maximum(B['c'], 1e-12); dr = np.array([drop4(B['h'], B['l'], B['c'], vv, k) if k > 43 and rev[k] else 0. for k in K]); FL = {fl} + [age,")
src = src.replace("import newpeak_ladder_study_2026_12_27 as P", "import newpeak_ladder_study_2026_12_27 as P\nfrom obv_hold_use_study_2026_12_31 import drop4").replace("os.path.dirname(os.path.abspath(__file__))", repr(HERE)).replace("ProcessPoolExecutor(7)", "ProcessPoolExecutor(3)")
p = os.path.join(os.environ["OUTDIR"], f"atk_{M}.py"); open(p, "w", encoding="utf-8").write(src); subprocess.run([sys.executable, "-W", "ignore", p], check=True)
