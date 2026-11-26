"""공통: 경로, 설정, 명식 목록, 해시, 확정 기록 읽기."""
import csv, hashlib, json, os
from pathlib import Path

HERE = Path(__file__).resolve().parent
CFG = json.loads((HERE / 'config.json').read_text(encoding='utf-8'))
PROVIDERS = list(CFG['models'])            # 고정 순서: gemini, openai, anthropic

# 입출력 폴더는 config.json 의 paths 로 정한다(코드 폴더 밖: 스크랩·중간자료·분석결과).
def _dir(key):
    return (HERE / CFG['paths'][key]).resolve()
RAW_DIR, PARSED_DIR, RESULTS_DIR = _dir('raw'), _dir('parsed'), _dir('results')


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sha256_text(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def load_charts():
    with (HERE / 'data' / 'charts.csv').open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def load_env():
    """API 키를 환경변수로 읽는다. 키 값은 어디에도 기록하지 않는다."""
    for rel in CFG['env_files']:
        f = (HERE / rel).resolve()
        if f.exists():
            for line in f.read_text(encoding='utf-8').splitlines():
                if '=' in line and not line.strip().startswith('#'):
                    k, v = line.split('=', 1)
                    if v.strip():
                        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def raw_path(run):
    return RAW_DIR / f'{run}.jsonl'


def read_final_records(run, report=None):
    """raw/<run>.jsonl 의 확정 기록 → (기록 목록, 중복 수).

    - 같은 (명식, 제공사, 회차)가 두 번 있으면 먼저 기록된 것만 쓴다.
    - 깨진 줄(강제 종료로 중간에 끊긴 마지막 줄 등)은 건너뛰고 report 목록에 줄 번호를 남긴다.
      건너뛴 대화는 확정되지 않은 것으로 보므로 다음 실행에서 다시 수집된다.
    """
    out, seen, dup = [], set(), 0
    p = raw_path(run)
    if not p.exists():
        return out, dup
    with p.open(encoding='utf-8', errors='replace') as f:
        for i, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
                key = (r['chart_id'], r['provider'], int(r['rep']))
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                if report is not None:
                    report.append(i)
                continue
            if key in seen:
                dup += 1
                continue
            seen.add(key)
            out.append(r)
    return out, dup
