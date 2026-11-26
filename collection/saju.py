"""명식 계산: 간지, 규칙 항목의 기준 답(일간·일지·월지의 십성), AI에는 주지 않는 사전 계산 특징.

규칙 (수집 전에 고정)
- 지지의 십성과 오행은 지장간 정기(본기)로 정한다(부록 2 표).
- 십성: 일간과 상대 천간의 오행 생극 관계와 음양 같음/다름으로 정한다.
"""
STEMS_H = '甲乙丙丁戊己庚辛壬癸'
STEMS_K = '갑을병정무기경신임계'
BR_H = '子丑寅卯辰巳午未申酉戌亥'
BR_K = '자축인묘진사오미신유술해'
EORDER = ['목', '화', '토', '금', '수']
BR_MAIN = dict(zip(BR_H, '癸己甲乙戊丙丁己庚辛戊壬'))          # 지지 → 정기 천간
TEN_GODS = ['비견', '겁재', '식신', '상관', '편재', '정재', '편관', '정관', '편인', '정인']


def k_stem(h): return STEMS_K[STEMS_H.index(h)]
def k_br(h): return BR_K[BR_H.index(h)]
def stem_elem(h): return EORDER[STEMS_H.index(h) // 2]
def stem_yang(h): return STEMS_H.index(h) % 2 == 0


def ten_god(day_stem, other_stem):
    """일간 기준 다른 천간(또는 지지 정기)의 십성."""
    rel = (EORDER.index(stem_elem(other_stem)) - EORDER.index(stem_elem(day_stem))) % 5
    same = stem_yang(day_stem) == stem_yang(other_stem)
    return TEN_GODS[rel * 2 + (0 if same else 1)]


def pillars(y, m, d, h, mi):
    """양력 생년월일시 → [연주, 월주, 일주, 시주] (한자 두 글자씩). 만세력은 lunar_python."""
    from lunar_python import Solar
    e = Solar.fromYmdHms(y, m, d, h, mi, 0).getLunar().getEightChar()
    return [e.getYear(), e.getMonth(), e.getDay(), e.getTime()]


def features(p):
    """p: ['己卯','丙子','戊午','戊午'] (연·월·일·시). 기준 답과 기술 통계용 특징. AI에는 주지 않는다."""
    stems = [x[0] for x in p]
    brs = [x[1] for x in p]
    day = stems[2]
    elem = {e: 0 for e in EORDER}
    for s in stems + [BR_MAIN[b] for b in brs]:
        elem[stem_elem(s)] += 1
    return {
        '일간': k_stem(day), '일지': k_br(brs[2]),
        '일간_양': int(stem_yang(day)), '일간_오행': stem_elem(day),
        '규칙_월지십성': ten_god(day, BR_MAIN[brs[1]]),
        # 양 글자 수: 천간은 그대로, 지지는 본기(정기) 천간의 음양으로 센다(질문에 명시한 기준).
        '규칙_양글자수': sum(stem_yang(s) for s in stems) + sum(stem_yang(BR_MAIN[b]) for b in brs),
        **{f'오행_{e}': c for e, c in elem.items()},
    }


def display(p):
    names = ['연주', '월주', '일주', '시주']
    return ' / '.join(f'{n}: {k_stem(x[0])}{k_br(x[1])}({x})' for n, x in zip(names, p))
