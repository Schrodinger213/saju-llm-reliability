"""BFI-2 기반 분석 (draft.docx 3.3절 방법론 그대로).

입력: ../data/main_parsed.csv (읽기만 함, 2026-11-24 수집 1,800건)
출력: H1.csv, H2_영역.csv, H3.csv, 결론_표.xlsx

- 가설 1 (3.3.1): 모델별, 영역별 ICC(1,1) (일원 무선효과, 단일측정; Shrout & Fleiss, 1979).
          판정: 95% CI 하한 >= .50 (Koo & Li, 2016 '보통' 하한).
- 가설 2 (3.3.2): 영역별, 명식 평균(10회 평균) 점수에 대한 세 모델 ICC(A,1)
          (이원 혼합효과 절대일치 단일측정; McGraw & Wong, 1996). 판정: 95% CI 하한 >= .50.
- CI (3.3.3): 명식 단위 비모수 부트스트랩 2,000회, 백분위 방법.
          가설 1은 뽑힌 명식의 반복 응답 전체를, 가설 2는 뽑힌 명식의 세 모델 평균 점수를 함께 가져옴.
- 가설 3 (3.3.4): 모델별 600개 응답(600개 응답 전체 기준 z점수, 다섯 영역 벡터)에 대한
          leave-one-out 최근접 중심점 분류(유클리드 거리). 자기 명식 중심점만 해당 응답을 빼고 다시 계산.
          순열검정: 응답 벡터 고정, 명식 라벨을 각 라벨의 원래 개수를 유지하며 재배정, B = 10,000.
          p = (1 + #{A_b >= A}) / (B + 1), 단측. 판정: p < .05.

결측 처리 (드래프트에 규정이 없어 정한 것, 보고 시 명시)
- 영역 점수는 그 영역 12문항 중 9문항 이상 응답했을 때만 산출(사전등록 extract.py 규칙 그대로).
- gemini-4-argon 2건(C53 1회차, C56 4회차)은 질문 2에 '1번: x' 한 줄만 답해 다섯 영역 모두 결측.
  수집 오류 조항(양식 위반은 그대로 저장, 재질문 안 함)에 따라 재수집하지 않았고 분석에서 뺐다.
  따라서 Gemini는 응답 598개(명식 58개는 10회, 2개는 9회).
  * 가설 1: 불균형 설계의 ICC(1,1). k 대신 k0 = (N - sum n_i^2 / N) / (n - 1) 사용(Shrout & Fleiss, 1979;
    McGraw & Wong, 1996). 균형일 때 k0 = 10 이므로 GPT, Claude는 드래프트 식과 똑같다.
  * 가설 2: 해당 두 명식의 Gemini 점수는 9회 평균.
  * 가설 3: 해당 명식의 자기 중심점은 남은 8개 응답으로 계산, A는 598개 중 정분류 비율.
    순열 시 라벨 개수(58개 x 10, 2개 x 9)를 유지.
"""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data" / "main_parsed.csv"
DOMS = ["외향성", "친화성", "성실성", "신경성", "개방성"]
COLS = ["영역_" + x for x in DOMS]
MODELS = ["gpt-6.1-sol", "claude-sonnet-5-5", "gemini-4-argon"]
SHORT = {"gpt-6.1-sol": "GPT", "claude-sonnet-5-5": "Claude", "gemini-4-argon": "Gemini"}
CUT = 0.50
N_BOOT = 2000
N_PERM = 10000
SEED_H1, SEED_H2, SEED_H3 = 20261125, 20261126, 20261127

raw = pd.read_csv(DATA, encoding="utf-8")
assert len(raw) == 1800 and (raw["status"] == "ok").all()
assert raw.groupby(["model", "chart_id"]).size().eq(10).all()
excluded = raw[raw[COLS].isna().any(axis=1)][["model", "chart_id", "rep", "bfi_missing"]]
assert raw.loc[excluded.index, COLS].isna().all(axis=1).all(), "일부 영역만 결측인 응답이 있음"
d = raw.drop(excluded.index).copy()
CHARTS = sorted(d["chart_id"].unique())
assert len(CHARTS) == 60


# ---------------- 통계량 ----------------
def icc11(groups):
    """ICC(1,1). 균형이면 k0 = k (드래프트 식), 불균형이면 k0 사용."""
    ni = np.array([len(x) for x in groups], float)
    n, N = len(groups), ni.sum()
    means = np.array([x.mean() for x in groups])
    grand = np.concatenate(groups).mean()
    msb = (ni * (means - grand) ** 2).sum() / (n - 1)
    msw = sum(((x - x.mean()) ** 2).sum() for x in groups) / (N - n)
    k0 = (N - (ni ** 2).sum() / N) / (n - 1)
    return (msb - msw) / (msb + (k0 - 1) * msw)


def icc_a1(Y):
    """Y: 명식 x 모델. ICC(A,1) = (MSR - MSE) / (MSR + (M-1)MSE + M/n (MSC - MSE))."""
    n, M = Y.shape
    gm = Y.mean()
    rm, cm = Y.mean(axis=1), Y.mean(axis=0)
    msr = M * ((rm - gm) ** 2).sum() / (n - 1)
    msc = n * ((cm - gm) ** 2).sum() / (M - 1)
    mse = ((Y - rm[:, None] - cm[None, :] + gm) ** 2).sum() / ((n - 1) * (M - 1))
    return (msr - mse) / (msr + (M - 1) * mse + M / n * (msc - mse))


def pct_ci(vals):
    return np.percentile(vals, [2.5, 97.5])


# ---------------- 가설 1 ----------------
rng1 = np.random.default_rng(SEED_H1)
h1_rows = []
for m in MODELS:
    sub = d[d["model"] == m]
    for col, dom in zip(COLS, DOMS):
        groups = [sub.loc[sub["chart_id"] == c, col].to_numpy() for c in CHARTS]
        est = icc11(groups)
        boot = np.empty(N_BOOT)
        for b in range(N_BOOT):
            idx = rng1.integers(0, 60, 60)
            boot[b] = icc11([groups[i] for i in idx])  # 중복 선택된 명식은 별개 집단
        lo, hi = pct_ci(boot)
        h1_rows.append({"모델": m, "영역": dom, "응답 수": sum(len(g) for g in groups),
                        "ICC(1,1)": est, "CI 하한": lo, "CI 상한": hi,
                        "판정(CI 하한 >= .50)": "지지" if lo >= CUT else "미지지"})
h1 = pd.DataFrame(h1_rows)
h1.to_csv(HERE / "H1.csv", index=False, encoding="utf-8-sig")

# ---------------- 가설 2 ----------------
rng2 = np.random.default_rng(SEED_H2)
h2_rows = []
for col, dom in zip(COLS, DOMS):
    Y = d.groupby(["chart_id", "model"])[col].mean().unstack().loc[CHARTS, MODELS].to_numpy()
    est = icc_a1(Y)
    boot = np.array([icc_a1(Y[rng2.integers(0, 60, 60)]) for _ in range(N_BOOT)])
    lo, hi = pct_ci(boot)
    row = {"영역": dom, "ICC(A,1)": est, "CI 하한": lo, "CI 상한": hi}
    for j, m in enumerate(MODELS):
        row[f"평균 {SHORT[m]}"] = Y[:, j].mean()
    row["판정(CI 하한 >= .50)"] = "지지" if lo >= CUT else "미지지"
    h2_rows.append(row)
h2 = pd.DataFrame(h2_rows)
h2.to_csv(HERE / "H2_영역.csv", index=False, encoding="utf-8-sig")


# ---------------- 가설 3 ----------------
def identify(Z, lab, k):
    """leave-one-out 최근접 중심점. 반환: 정확도, 상위 5 적중률(참고)."""
    cnt = np.bincount(lab, minlength=k).astype(float)
    S = np.zeros((k, Z.shape[1]))
    np.add.at(S, lab, Z)
    D = np.linalg.norm(Z[:, None, :] - (S / cnt[:, None])[None, :, :], axis=2)
    ar = np.arange(len(Z))
    own = (S[lab] - Z) / (cnt[lab] - 1)[:, None]
    D[ar, lab] = np.linalg.norm(Z - own, axis=1)
    acc = (D.argmin(axis=1) == lab).mean()
    rank = (D < D[ar, lab][:, None]).sum(axis=1)
    return acc, (rank < 5).mean()


rng3 = np.random.default_rng(SEED_H3)
h3_rows = []
for m in MODELS:
    sub = d[d["model"] == m].sort_values(["chart_id", "rep"])
    X = sub[COLS].to_numpy()
    Z = (X - X.mean(axis=0)) / X.std(axis=0, ddof=1)
    lab = np.array([CHARTS.index(c) for c in sub["chart_id"]])
    acc, top5 = identify(Z, lab, 60)
    null = np.empty(N_PERM)
    for b in range(N_PERM):
        null[b] = identify(Z, rng3.permutation(lab), 60)[0]  # 라벨 재배정, 라벨별 개수 유지
    p = (1 + (null >= acc).sum()) / (N_PERM + 1)
    h3_rows.append({"모델": m, "응답 수": len(Z), "식별 정확도 A": acc, "정분류 수": int(round(acc * len(Z))),
                    "우연 수준": 1 / 60, "순열 평균": null.mean(), "순열 95분위수": np.percentile(null, 95),
                    "순열 최댓값": null.max(), "p(단측)": p, "상위5 적중률(참고)": top5,
                    "판정(p < .05)": "지지" if p < 0.05 else "미지지"})
h3 = pd.DataFrame(h3_rows)
h3.to_csv(HERE / "H3.csv", index=False, encoding="utf-8-sig")

(HERE / "run_info.json").write_text(json.dumps({
    "input": str(DATA.relative_to(HERE.parent)), "n_rows": len(raw), "n_analyzed": len(d),
    "excluded": excluded.to_dict("records"), "seeds": {"H1_bootstrap": SEED_H1, "H2_bootstrap": SEED_H2,
                                                       "H3_permutation": SEED_H3},
    "n_boot": N_BOOT, "n_perm": N_PERM, "numpy": np.__version__, "pandas": pd.__version__,
}, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------- 결론_표.xlsx (분석_BFI2/결론_표.xlsx 서식) ----------------
def f3(x):
    return f"{x:.3f}"


def fp(p):
    return "< 0.0001" if p < 0.0001 else f"{p:.4f}"


thin = Side(style="thin")
BOX = Border(top=thin, bottom=thin)
BODY = Font(name="Calibri", size=11)


def sheet(wb, name, title, header, rows, notes, widths):
    ws = wb.create_sheet(name)
    ws["A1"] = title
    ws["A1"].font = Font(size=11, bold=True)
    for j, h in enumerate(header, 1):
        c = ws.cell(2, j, h)
        c.font = Font(bold=True)
        c.alignment = Alignment(horizontal="center", wrap_text=True)
        c.border = BOX
    for i, r in enumerate(rows, 3):
        for j, v in enumerate(r, 1):
            c = ws.cell(i, j, v)
            c.font = BODY
            c.alignment = Alignment(wrap_text=True)
            c.border = BOX
    for k, t in enumerate(notes, 3 + len(rows)):
        ws.cell(k, 1, t).font = Font(size=9)
    for col, w in widths.items():
        ws.column_dimensions[col].width = w


h1s = h1[h1["판정(CI 하한 >= .50)"] == "지지"]
h1n = h1[h1["판정(CI 하한 >= .50)"] == "미지지"]
h1_sum = f"15개 중 {len(h1s)}개 지지."
if len(h1n):
    h1_sum += "\n미지지: " + ", ".join(f"{SHORT[r['모델']]} {r['영역']}" for _, r in h1n.iterrows()) + "."
h1_sum += f"\nICC(1,1) = {f3(h1['ICC(1,1)'].min())} ~ {f3(h1['ICC(1,1)'].max())}."
h2s = h2[h2["판정(CI 하한 >= .50)"] == "지지"]
h2n = h2[h2["판정(CI 하한 >= .50)"] == "미지지"]
h2_sum = f"5개 중 {len(h2s)}개 지지" + (f" ({', '.join(h2s['영역'])})." if 0 < len(h2s) < 5 else ".")
h2_sum += "\n" + ", ".join(f"{r['영역']} {f3(r['ICC(A,1)'])} [{f3(r['CI 하한'])}, {f3(r['CI 상한'])}]" for _, r in h2.iterrows()) + "."
nsup = int((h3["판정(p < .05)"] == "지지").sum())
q_lo, q_hi = f"{h3['순열 95분위수'].min():.1%}", f"{h3['순열 95분위수'].max():.1%}"
q_txt = q_lo if q_lo == q_hi else f"{q_lo}~{q_hi}"
h3_sum = (("3개 모델 모두 지지." if nsup == 3 else f"3개 모델 중 {nsup}개 지지.") + "\n정확도 "
          + ", ".join(f"{SHORT[r['모델']]} {r['식별 정확도 A']:.1%}" for _, r in h3.iterrows())
          + f".\n우연 수준 1.7%, 순열 95분위수 {q_txt}, "
          + ("p < 0.0001." if (h3["p(단측)"] < 0.0001).all() else "p = " + ", ".join(fp(x) for x in h3["p(단측)"]) + "."))

wb = Workbook()
wb.remove(wb.active)
sheet(wb, "표1_가설검정요약", "표 1. 가설 검정 요약", ["가설", "검정 방법", "결과 요약"], [
    ["가설 1. 모델 내 반복 재현성\n(모델별 · 영역별 ICC(1,1))",
     "ICC(1,1), 명식 단위 부트스트랩 2,000회 백분위 95% CI.\n판정: 95% CI 하한 ≥ .50 (Koo & Li, 2016)", h1_sum],
    ["가설 2. 모델 간 절대일치\n(영역별 명식 평균 점수의 ICC(A,1))",
     "이원 혼합효과 절대일치 ICC(A,1), 명식 단위 부트스트랩 2,000회 백분위 95% CI.\n판정: 95% CI 하한 ≥ .50", h2_sum],
    ["가설 3. 명식 식별 정확도\n(모델별 leave-one-out 최근접 중심점 분류)",
     "다섯 영역 z점수 프로필로 분류, 우연 수준 1/60.\n라벨 재배정 순열 10,000회, 단측 p. 판정: p < .05", h3_sum],
], ["ICC 값은 소수 셋째 자리까지 표기. 가설 3의 p < 0.0001은 10,000회 순열의 최소값(1/10,001)과 일치하는 표기.",
    "가설 1, 2는 신뢰구간 하한 기준으로 판정하였으며 다중비교 보정은 적용하지 않음.",
    "Gemini 응답 2건(C53 1회차, C56 4회차)은 BFI-2 60문항 중 1문항만 응답하여 분석에서 제외(분석 응답 1,798건)."],
    {"A": 34, "B": 52, "C": 52})

sheet(wb, "표2_가설1", "표 2. 가설 1 검정 결과 (모델·영역별 반복 응답의 ICC(1,1))",
      ["모델", "성격 영역", "ICC(1,1) [95% CI]", "판정 (CI 하한 ≥ 0.50)"],
      [[SHORT[r["모델"]], r["영역"], f"{f3(r['ICC(1,1)'])} [{f3(r['CI 하한'])}, {f3(r['CI 상한'])}]", r["판정(CI 하한 >= .50)"]] for _, r in h1.iterrows()],
      ["ICC(1,1) = (MSB − MSW) / (MSB + 9·MSW). 명식 60개, 명식당 반복 응답 10회.",
       "Gemini는 명식 2개(C53, C56)가 9회이므로 9 대신 k0 − 1 (k0 = 9.967)을 사용(불균형 설계).",
       "95% CI는 명식 단위 부트스트랩(2,000회, 백분위 방법)으로 산출.",
       "판정은 CI 하한이 0.50 이상이면 지지. 기준은 Koo & Li(2016)의 '보통' 구간 하한."],
      {"A": 12, "B": 14, "C": 30, "D": 24})

sheet(wb, "표3_가설2", "표 3. 가설 2 검정 결과 (영역별 세 모델 간 ICC(A,1))",
      ["성격 영역", "ICC(A,1) [95% CI]", "GPT 평균", "Claude 평균", "Gemini 평균", "판정 (CI 하한 ≥ 0.50)"],
      [[r["영역"], f"{f3(r['ICC(A,1)'])} [{f3(r['CI 하한'])}, {f3(r['CI 상한'])}]",
        f"{r['평균 GPT']:.2f}", f"{r['평균 Claude']:.2f}", f"{r['평균 Gemini']:.2f}", r["판정(CI 하한 >= .50)"]]
       for _, r in h2.iterrows()],
      ["ICC(A,1): 명식 평균(10회 응답 평균)을 대상, 세 모델을 고정 평가자로 한 절대일치 단일측정 ICC (McGraw & Wong, 1996).",
       "모델 평균은 명식 60개 평균 점수의 평균(1~5점). 모델 간 평균 차이가 클수록 ICC(A,1)이 낮아짐.",
       "95% CI는 명식 단위 부트스트랩(2,000회, 백분위 방법). 판정은 CI 하한이 0.50 이상이면 지지."],
      {"A": 12, "B": 30, "C": 12, "D": 12, "E": 12, "F": 24})

sheet(wb, "표4_가설3", "표 4. 가설 3 검정 결과 (모델별 명식 식별 정확도)",
      ["모델", "식별 정확도", "우연 수준", "순열 95분위수", "p (단측)", "상위 5 적중률 (참고)", "판정"],
      [[SHORT[r["모델"]], f"{r['식별 정확도 A']:.1%}", "1.7%", f"{r['순열 95분위수']:.1%}", fp(r["p(단측)"]),
        f"{r['상위5 적중률(참고)']:.1%}", r["판정(p < .05)"]] for _, r in h3.iterrows()],
      ["분류: 응답 하나를 분류할 때 자기 명식의 중심점만 그 응답을 빼고 다시 계산하고, 유클리드 거리가 가장 가까운 중심점의 명식으로 분류(leave-one-out).",
       "변수: 모델별 전체 응답 기준으로 z 표준화한 다섯 영역 점수. 우연 수준은 1/60. Gemini는 598개 응답.",
       "귀무분포: 응답 벡터를 고정하고 명식 라벨을 라벨별 개수를 유지해 재배정한 순열 10,000회. p = (1 + #{A_b ≥ A}) / 10,001.",
       "상위 5 적중률은 원래 명식의 중심점이 가까운 순 5위 안에 든 비율로, 판정에 쓰지 않는 참고값."],
      {"A": 12, "B": 14, "C": 12, "D": 16, "E": 12, "F": 20, "G": 10})
wb.save(HERE / "결론_표.xlsx")

pd.set_option("display.width", 250)
pd.set_option("display.max_columns", 30)
print("제외:", excluded.to_dict("records"))
print("\n== 가설 1 ==\n", h1.round(4).to_string(index=False))
print("\n== 가설 2 ==\n", h2.round(4).to_string(index=False))
print("\n== 가설 3 ==\n", h3.round(4).to_string(index=False))
