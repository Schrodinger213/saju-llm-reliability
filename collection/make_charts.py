"""무작위 사주 60개 생성 → data/charts.csv   (python make_charts.py)

절차 (config.json 의 chart_seed 로 고정. 다시 돌리면 같은 60개가 나온다)
- 1960-01-01 ~ 2005-12-30 사이의 무작위 양력 날짜. 실제 인물의 정보는 쓰지 않는다.
- 시각은 짝수시(02~22시) + 무작위 분. 시주가 바뀌는 홀수시 정각과 자시(23~01시)를 피한다.
- 제외 기준: 앞뒤 24시간의 월주가 다르면(절입 경계 근처) 버린다.
- 균형: 일간 10종 × 6개 → 양간 30 · 음간 30. 일간마다 남 3 · 여 3을 무작위 배정.
- 같은 날짜·시각이 두 번 뽑히면 뒤의 것을 버린다.
- 마지막에 60개의 순서를 섞어 C01~C60 번호를 붙인다.
- 이전 연구의 명식 목록과 겹치지 않도록 새 시드를 쓴다. 겹치는 명식이 있으면 버린다(--exclude).
"""
import argparse, csv, random, datetime as dt
from pathlib import Path
from common import CFG, HERE
from saju import pillars, features, display, STEMS_H

OUT = HERE / 'data' / 'charts.csv'


def generate(seed, exclude=frozenset()):
    rng = random.Random(seed)
    start, end = dt.date(1960, 1, 1), dt.date(2005, 12, 31)
    span = (end - start).days
    per = CFG['n_charts'] // 10
    buckets = {s: [] for s in STEMS_H}
    seen = set()
    while any(len(v) < per for v in buckets.values()):
        d = start + dt.timedelta(days=rng.randrange(span))
        h, mi = rng.choice(range(2, 23, 2)), rng.randrange(60)
        p = pillars(d.year, d.month, d.day, h, mi)
        if len(buckets[p[2][0]]) >= per or ''.join(p) in exclude:
            continue
        t = dt.datetime(d.year, d.month, d.day, h, mi)
        prev, nxt = t - dt.timedelta(days=1), t + dt.timedelta(days=1)
        if pillars(prev.year, prev.month, prev.day, prev.hour, prev.minute)[1] != p[1] or \
           pillars(nxt.year, nxt.month, nxt.day, nxt.hour, nxt.minute)[1] != p[1]:
            continue
        if t in seen:
            continue
        seen.add(t)
        buckets[p[2][0]].append((t, p))
    rows = []
    for s in STEMS_H:
        sexes = ['남'] * (per // 2) + ['여'] * (per - per // 2)
        rng.shuffle(sexes)
        for (t, p), sex in zip(buckets[s], sexes):
            rows.append({'birth': t.strftime('%Y-%m-%d %H:%M'), '성별': sex,
                         '연주': p[0], '월주': p[1], '일주': p[2], '시주': p[3],
                         '명식표시': display(p), **features(p)})
    rng.shuffle(rows)
    for i, r in enumerate(rows, 1):
        r['chart_id'] = f'C{i:02d}'
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--exclude', help='겹치면 안 되는 이전 charts.csv 경로')
    a = ap.parse_args()
    exclude = set()
    if a.exclude:
        with open(a.exclude, encoding='utf-8-sig') as f:
            exclude = {r['연주'] + r['월주'] + r['일주'] + r['시주'] for r in csv.DictReader(f)}
    if OUT.exists():
        raise SystemExit(f'{OUT} 가 이미 있습니다. 수집에 쓰는 명식 목록은 덮어쓰지 않습니다.')
    rows = generate(CFG['chart_seed'], frozenset(exclude))
    OUT.parent.mkdir(exist_ok=True)
    cols = ['chart_id'] + [k for k in rows[0] if k != 'chart_id']
    with OUT.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader(); w.writerows(rows)
    print(f'{len(rows)} charts -> {OUT} (양간 {sum(int(r["일간_양"]) for r in rows)}, 겹침 제외 기준 {len(exclude)}개)')


if __name__ == '__main__':
    main()
