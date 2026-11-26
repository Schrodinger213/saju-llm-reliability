"""raw/<run>.jsonl → data/<run>_parsed.csv (대화당 한 줄)      python extract.py [run]

읽는 규칙 (수집 전에 고정)
- 중복: 같은 (명식, 제공사, 회차)의 기록이 여럿이면 먼저 기록된 것만 쓴다. 깨진 줄은 건너뛴다.
- 양식은 풀이 맨 끝에 있으므로, 마지막 '일간:' 줄부터를 양식으로 본다.
- 칸 이름 뒤의 괄호 설명은 있어도 없어도 된다('용신 (오행 하나만):' 과 '용신:' 을 같게 읽는다).
- 보기에서 고르는 칸: 한자는 한글로 바꾸고, 괄호 안 설명과 꾸밈 기호를 지운 뒤
    · 한 글자 보기(천간·지지·오행)는 값이 보기와 같아야 한다. 일간·일지는 '갑목', '오화'처럼 오행이 붙은 것도 받는다.
    · 여러 글자 보기는 값 안에 보기가 정확히 한 종류만 들어 있으면 그 보기로 읽는다('신강 쪽' → 신강).
      '극신강' → 태강, '극신약' → 태약으로 읽는다(양식의 괄호 표기와 같은 뜻).
    · 보기가 둘 이상 들어 있거나 하나도 없으면 '무효'. 칸이 아예 없으면 '결측'.
    · '판단 안 함'은 정상적인 답이다(보기에 있는 칸만). 일간·일지·월지의 십성에 '판단 안 함'을 쓰면 무효.
- BFI-2: '번호: 점수' 줄('1번: 4', '1. 4', '| 1 | 4 |' 등). 같은 번호가 두 번 나오면 첫 번째.
    빠진 문항은 빈칸(다시 묻지 않음). 역채점(6 − 점수) 후 영역 12문항 평균.
    영역은 bfi_min_items_domain(9)문항 이상 답했을 때만 점수를 낸다.
"""
import csv, re, sys
from common import HERE, CFG, load_charts, read_final_records, PARSED_DIR
from prompts import OPTIONS, NOJ, bfi_items

ELEMS = '목화토금수'
H2K = dict(zip('甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉戌亥木火土金水',
               '갑을병정무기경신임계자축인묘진사오미신유술해목화토금수'))
ALIASES = [('극신강', '태강'), ('극신약', '태약'), ('극 신강', '태강'), ('극 신약', '태약')]
ITEMS = list(OPTIONS)


def clean(raw):
    s = ''.join(H2K.get(ch, ch) for ch in raw)
    for a, b in ALIASES:
        s = s.replace(a, b)
    s = re.sub(r'[(（\[][^)）\]]*[)）\]]', '', s)            # 괄호 안 설명 삭제
    return re.sub(r'[*_`#>~"“”\'‘’]', '', s).strip()


def last_form(text):
    ms = list(re.finditer(r'^[\s*#>\-|]*일간[\s*]*[:：]', text, re.M))
    return text[ms[-1].start():] if ms else ''


def field_raw(block, key):
    pat = re.escape(key).replace('·', '[·ㆍ・.]?').replace(r'\ ', r'\s*')
    m = re.search(r'^[\s*#>\-|]*' + pat + r'[\s*]*(?:[(（][^)）\n]*[)）])?[\s*]*[:：]\s*([^\n]*)', block, re.M)
    return m.group(1) if m else None


def read_choice(raw, key):
    """→ (값, 상태). 상태: ok / 무효 / 결측"""
    if raw is None:
        return '', '결측'
    s = clean(raw)
    opts = OPTIONS[key]
    if re.search(r'판단\s*안\s*함', s):
        if NOJ not in opts:
            return '', '무효'
        others = [o for o in opts if o != NOJ and len(o) > 1 and o in s]
        return (NOJ, 'ok') if not others else ('', '무효')
    compact = re.sub(r'[\s.,。]+$', '', s)
    if all(len(o) == 1 for o in opts if o != NOJ):           # 한 글자 보기
        if compact in opts:
            return compact, 'ok'
        if key in ('일간', '일지') and len(compact) == 2 and compact[0] in opts and compact[1] in ELEMS:
            return compact[0], 'ok'
        return '', '무효'
    hits = [o for o in opts if o != NOJ and o in s]
    if key == '격국' and '외격' in s and '기타 외격' not in hits:
        hits.append('기타 외격')
    return (hits[0], 'ok') if len(hits) == 1 else ('', '무효')


def parse_turn1(text):
    b = last_form(text)
    out, status = {}, {}
    for k in ITEMS:
        out[k], status[k] = read_choice(field_raw(b, k), k) if b else ('', '결측')
    out['양식_있음'] = int(bool(b))
    out['무효'] = '|'.join(k for k, v in status.items() if v == '무효')
    out['결측'] = '|'.join(k for k, v in status.items() if v == '결측')
    return out


def parse_turn2(text):
    got = {}
    for n, s in re.findall(r'^[\s*#>\-|]*(\d{1,2})\s*번?[\s*]*[:：.)\]|]+[\s*]*([1-5])\s*점?[\s*|]*$', text, re.M):
        if 1 <= int(n) <= 60:
            got.setdefault(int(n), int(s))
    items = bfi_items()
    out = {f'bfi_{n}': got.get(n, '') for n, *_ in items}
    out['bfi_missing'] = sum(1 for n, *_ in items if n not in got)
    dom = {}
    for n, _, d, f, rev in items:
        if n in got:
            dom.setdefault(d, []).append(6 - got[n] if rev else got[n])
    for d in dict.fromkeys(i[2] for i in items):
        v = dom.get(d, [])
        out['영역_' + d] = round(sum(v) / len(v), 4) if len(v) >= CFG['bfi_min_items_domain'] else ''
    return out


def main(run):
    charts = {c['chart_id']: c for c in load_charts()}
    broken = []
    recs, dup = read_final_records(run, broken)
    rows = []
    for r in recs:
        c = charts[r['chart_id']]
        row = dict(chart_id=r['chart_id'], provider=r['provider'], model=r['model'], rep=r['rep'],
                   status=r['status'], missing_reason=r.get('missing_reason', ''), started=r.get('started', ''),
                   일간_양=c['일간_양'])
        if r['status'] == 'ok':
            t1, t2 = r['turn1'], r['turn2']
            row.update(model_returned=t1.get('model_returned', ''), stop1=t1['stop_reason'], stop2=t2['stop_reason'],
                       truncated1=int(bool(t1.get('truncated'))), truncated2=int(bool(t2.get('truncated'))),
                       in1=t1['usage']['input'], out1=t1['usage']['output'],
                       in2=t2['usage']['input'], out2=t2['usage']['output'], len1=len(t1['text']),
                       content_retries=t1.get('content_retries', 0) + t2.get('content_retries', 0),
                       transient_retries=t1.get('transient_retries', 0) + t2.get('transient_retries', 0))
            row.update(parse_turn1(t1['text']))
            row.update(parse_turn2(t2['text']))
        rows.append(row)
    cols = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    PARSED_DIR.mkdir(parents=True, exist_ok=True)
    out = PARSED_DIR / f'{run}_parsed.csv'
    with out.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(rows)
    print(f'{len(rows)}행 (중복 기록 {dup}건, 깨진 줄 {len(broken)}개 제외) -> {out}')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else CFG['run'])
