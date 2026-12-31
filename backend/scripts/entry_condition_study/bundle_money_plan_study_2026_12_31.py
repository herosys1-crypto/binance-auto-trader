"""8개 묶음의 돈 관리 — 크기 조절 방법과 1년 앞 확률 (2026-12-31 사장님 「이많은 자료를 가지고 수익을 내는 방법을 만들어줘」).

사전등록(돌리기 전 고정 · Claude가 정함). 새 진입 신호는 찾지 않는다 — 이미 있는 묶음의 「얼마를 걸까」만 정한다.
 방법 12칸: 고정 1·1.5·2·3배 / 변동성 맞춤(최근 30일 실제 변동성으로 연 10·15·20·30% 에 맞춤, 0.3~3배) / 낙폭 줄이기(1배 곡선이 고점에서 5% 또는 8% 넘게 내려가면 절반, 회복하면 원래대로 · 2배와 3배).
   크기는 전날까지의 수익만 보고 정한다. 비용 0.10% · 실제 펀딩.
 고르기 = 2021-07~2023: 연 수익 ÷ 최대 낙폭 1등(최대 낙폭 30% 이하인 것 중). 확인 = 2024-01~2026-11.
 쓸 만함 = 확인에서 평균 배수가 같은 고정 배수보다 ① 샤프가 높고 ② 낙폭이 작음 ③ 비용 0.20% 에서도 ①. 아니면 고정 배수를 쓴다.
 1년 앞 확률: 전체 기간 하루 수익을 30일 토막으로 다시 뽑아 5,000번. 과거 성적 그대로 / 평균 수익을 절반으로 깎은 것(과거에 맞춘 몫) / 0 으로 깎은 것. 손실 한도 20% 에 닿으면 멈춤.
주문 없음 · 연구 전용. OUTDIR = bundle_T.npz 폴더."""
import monthly10_study_2026_12_30 as Z
from monthly10_study_2026_12_30 import *
A, B_ = 180, N - 1


def run(sc, cost=.001):
    r = np.zeros(N); w0 = np.zeros(m)
    for i in range(A, B_):
        w = np.where(np.isfinite(O[i]), T[i] * sc[i], 0); nx = np.where(np.isfinite(O[i + 1]), O[i + 1], C[i]); x = np.nan_to_num(nx / O[i] - 1)
        f = np.where(cb[i] > 0, bar[i] * w, .0003 * np.maximum(w, 0)).sum(); r[i] = (w * x).sum() - np.abs(w - w0).sum() * cost - f; w0 = w * (1 + x) / (1 + r[i])
    return r


def st(r, a, b):
    r = r[a:b]; e = np.cumprod(1 + r); dd = 1 - (e / np.maximum.accumulate(np.append(1, e))[1:]).min(); return e[-1] ** (365 / len(r)) - 1, dd, r.mean() / r.std() * 365 ** .5


if __name__ == "__main__":
    one = np.ones(N); u = run(one); vol = np.full(N, .15); dd = np.zeros(N); e = np.cumprod(1 + u); pk = np.maximum.accumulate(e)
    for i in range(A + 30, N): vol[i] = u[i - 30:i].std() * 365 ** .5
    dd[1:] = 1 - e[:-1] / pk[:-1]; M_ = {f"고정 {k}배": one * k for k in (1, 1.5, 2, 3)}
    for v in (.10, .15, .20, .30): M_[f"변동성 {v*100:.0f}%"] = np.clip(v / np.maximum(vol, 1e-4), .3, 3)
    for k in (2, 3):
        for q in (.05, .08): M_[f"{k}배·낙폭 {q*100:.0f}% 절반"] = np.where(dd > q, k / 2, k)
    print("날", DAYS[A], DAYS[B_], "1배 변동성", round(u[A:B_].std() * 365 ** .5, 3)); R = {}
    for n, sc in M_.items():
        r = run(sc); R[n] = r; g, d, s = st(r, A, SPLIT); g2, d2, s2 = st(r, SPLIT, B_); k = sc[SPLIT:B_].mean(); c = run(one * k); gc, dc, scx = st(c, SPLIT, B_); s3 = st(run(sc, .002), SPLIT, B_)[2]; s4 = st(run(one * k, .002), SPLIT, B_)[2]
        print(f"{n:14s} 고르기 연 {g*100:+5.1f}% 낙폭 {d*100:4.1f}% 비 {g/d:4.2f} | 확인 연 {g2*100:+5.1f}% 낙폭 {d2*100:4.1f}% 샤프 {s2:.2f} (평균 {k:.2f}배 · 같은 고정 연 {gc*100:+.1f}% 낙폭 {dc*100:.1f}% 샤프 {scx:.2f}) 비용2배 샤프 {s3:.2f}/{s4:.2f} {[int(s2 > scx), int(d2 < dc), int(s3 > s4)]}", flush=True)
    rng = np.random.default_rng(7); base = u[A:B_]; n = len(base); ix = (rng.integers(0, n - 30, (5000, 13))[:, :, None] + np.arange(30)).reshape(5000, -1)[:, :365]
    print("1년 앞(5,000번) — 배수 | 평균 | 손실로 끝남 | 한도 20% 에 닿음 | 하위10% · 중앙 · 상위10%")
    for k in (1, 1.5, 2, 3):
        b = R[f"고정 {k}배"][A:B_]
        for nm, h in (("그대로", 1), ("절반", .5), ("0", 0)):
            p = b - b.mean() * (1 - h); q = np.cumprod(1 + p[ix], 1); hit = q.min(1) <= .8; fin = np.where(hit, .8, q[:, -1]) - 1
            print(f"  {k}배 평균수익 {nm:4s} 손실 {np.mean(fin < 0)*100:3.0f}% 한도 {hit.mean()*100:3.0f}% | {np.quantile(fin, .1)*100:+5.0f} · {np.median(fin)*100:+5.0f} · {np.quantile(fin, .9)*100:+5.0f}%", flush=True)
