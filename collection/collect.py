"""수집: 명식 60 × 모델 3 × 10회 = 대화 1,800건 → raw/<run>.jsonl

python collect.py --dry              # API를 부르지 않고 질문 문장, 남은 작업 수, 이어받기 점검 결과만 확인
python collect.py                    # 수집. 끊겨도 다시 실행하면 남은 것만 이어서 한다
python collect.py --only gemini      # 한 제공사만

대화 한 건
- 매번 새 대화로 시작한다(이전 대화 기록 없음). 한 대화에서 두 번 묻는다: ① 풀이+양식 ② BFI-2 60문항.
- 설정은 각 제공사 API 기본값. temperature·top_p·seed를 지정하지 않는다.
- 둘째 질문이 실패해 대화가 '보류'되면 첫째 답도 버리고 다음에 새 대화로 처음부터 다시 한다
  (첫째 답과 둘째 답이 언제나 같은 대화에서 나오게 하려는 것). 버린 답은 attempts 에 남는다.

오류 처리 (세 가지로 나눈다)
1) 일시 오류: 응답 자체가 오지 않은 경우(HTTP 408·409·429·5xx·529, 시간 초과, 연결 끊김).
   모델의 출력이 아니므로 내용 재시도 횟수에 넣지 않는다. 기다렸다가 같은 조건으로 다시 부른다
   (대기 15초부터 두 배씩, 최대 10분, Retry-After 헤더가 더 길면 그만큼, 한 판에서 최대 12번).
   그래도 안 되면 이 대화는 '보류'로 두고 확정 기록을 남기지 않는다. 다음 판에서 새 대화로 다시 한다.
2) 내용 오류: 응답은 왔으나 쓸 수 없는 경우(빈 응답, 거부·차단).
   같은 조건으로 최대 3번 다시 부르고(총 4번), 그래도 실패하면 '결측'으로 확정한다. 결측은 다시 수집하지 않는다.
   양식을 지키지 않았거나 길이 제한에 잘린 응답은 모델의 출력이므로 그대로 저장한다(재시도 없음, truncated 표시).
3) 영구 오류: 키·권한·결제·모델 ID·요청 형식 오류(HTTP 400·401·402·403·404·413·422 등)와 예상하지 못한 오류.
   기다려도 풀리지 않으므로 그 제공사의 수집을 멈춘다. 확정 기록은 남기지 않는다.

다시 실행(이어받기)할 때의 점검 — 하나라도 어긋나면 수집하지 않고 멈춘다(종료 코드 5)
- 이미 확정된 기록의 질문 해시·명식 파일 해시·모델 ID·회차 범위가 지금 설정과 같아야 한다.
  (질문이나 모델을 바꾸고 같은 run 이름으로 이어 쓰면 서로 다른 조건의 자료가 섞이기 때문)
- 코드 파일 해시가 첫 실행 때와 다르면 멈춘다. 고친 것이 맞으면 --allow-code-change 로 실행하고,
  manifest 에 '코드 변경' 으로 남긴다(사전등록 후라면 이탈로 보고한다).
- 깨진 줄(강제 종료로 끊긴 줄)은 확정으로 치지 않고 다시 수집하며, 파일 끝이 줄바꿈으로 끝나지 않으면 줄바꿈을 먼저 넣는다.
- 남은 잠금 파일: 기록된 프로세스가 이미 끝났으면 저절로 지우고 진행한다. 살아 있으면 멈춘다(종료 코드 2).
- 반환된 모델 버전(model_returned)이 실행 중에 바뀌면 경고하고 manifest 에 남긴다.

기록
- raw/<run>.jsonl          : 대화당 한 줄의 확정 기록(status = ok 또는 missing). 한 번 확정되면 다시 수집하지 않는다.
                             같은 (명식, 제공사, 회차)가 두 번 기록되면 분석은 먼저 기록된 것만 쓴다.
- raw/<run>_attempts.jsonl : 모든 실패 시도(일시·내용·영구·보류)의 시각과 사유. 버려진 응답도 여기에 남는다.
- raw/<run>_manifest.json  : 실행할 때마다 모델 ID, 설정, 코드·문항·명식 해시, 패키지 버전, 시각, 경고를 덧붙인다.

종료 코드: 0 = 전부 확정, 2 = 다른 수집이 돌고 있음, 3 = 영구 오류로 멈춘 제공사 있음, 4 = 보류가 남음,
          5 = 이어받기 점검 실패(조건이 다른 기록이 섞이려 함)
"""
import argparse, datetime as dt, json, os, random, sys, threading
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata

from common import HERE, CFG, PROVIDERS, RAW_DIR, load_charts, load_env, raw_path, read_final_records, sha256_file, sha256_text
from prompts import turn1, turn2
import providers

KEY_ENV = {'anthropic': ['ANTHROPIC_API_KEY'], 'openai': ['OPENAI_API_KEY'], 'gemini': ['GEMINI_API_KEY', 'GOOGLE_API_KEY']}
WRITE_LOCK = threading.Lock()
STOP_ALL = threading.Event()                          # Ctrl+C
STOP = {p: threading.Event() for p in PROVIDERS}      # 제공사별 영구 오류
SEEN_MODELS = {p: set() for p in PROVIDERS}           # 실행 중 반환된 모델 버전

try:                                                   # 윈도 콘솔에서 출력할 수 없는 글자 때문에 멈추지 않게
    sys.stdout.reconfigure(errors='replace'); sys.stderr.reconfigure(errors='replace')
except Exception:
    pass


def now():
    return dt.datetime.now(dt.timezone.utc).astimezone().isoformat(timespec='seconds')


def append(path, obj):
    with WRITE_LOCK, open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(obj, ensure_ascii=False) + '\n')
        f.flush(); os.fsync(f.fileno())


def ensure_newline(path):
    """강제 종료로 마지막 줄이 끊긴 채 남았으면 줄바꿈을 넣어, 다음 기록이 깨진 줄에 붙지 않게 한다."""
    if path.exists() and path.stat().st_size:
        with open(path, 'rb') as f:
            f.seek(-1, os.SEEK_END)
            last = f.read(1)
        if last != b'\n':
            with open(path, 'ab') as f:
                f.write(b'\n')
            return True
    return False


def retry_after(e):
    try:
        v = e.response.headers.get('retry-after')
        return float(v) if v else None
    except Exception:
        return None


def pid_alive(pid):
    """프로세스가 살아 있는지. 윈도에서는 os.kill(pid, 0)이 프로세스를 끝내 버리므로 쓰지 않는다."""
    if pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)              # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259              # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def ask(provider, model, msgs, key, turn, att_path):
    """한 번의 질문을 오류 정책에 따라 부른다.

    반환: (상태, 값, 내용 오류 수, 일시 오류 수). 상태는 ok / missing / pending / abort
    """
    call = providers.CALLERS[provider]
    lo, hi = CFG['transient_wait_sec']
    n_content = n_transient = 0
    while True:
        if STOP_ALL.is_set() or STOP[provider].is_set():
            return 'abort', '중단됨', n_content, n_transient
        t0 = now()
        try:
            res = call(model, msgs)
        except Exception as e:
            kind = providers.error_kind(e)
            msg = f'{type(e).__name__}: {str(e)[:500]}'
            append(att_path, dict(key=key, turn=turn, kind=kind, status=providers.status_of(e),
                                  error=msg, started=t0, at=now()))
            if kind == 'permanent':
                STOP[provider].set()
                print(f'[{provider}] 영구 오류로 멈춤: {msg[:300]}', flush=True)
                return 'abort', msg, n_content, n_transient
            n_transient += 1
            if n_transient >= CFG['transient_tries']:
                return 'pending', msg, n_content, n_transient
            wait = min(hi, lo * 2 ** (n_transient - 1)) * random.uniform(0.8, 1.2)
            wait = max(wait, retry_after(e) or 0)
            if STOP_ALL.wait(min(wait, hi * 2)):
                return 'abort', '중단됨', n_content, n_transient
            continue
        res['started'], res['finished'] = t0, now()
        res['truncated'] = res.get('stop_reason') in providers.TRUNC_STOPS
        problem = providers.content_problem(res)
        if not problem:
            SEEN_MODELS[provider].add(str(res.get('model_returned')))
            return 'ok', res, n_content, n_transient
        n_content += 1
        append(att_path, dict(key=key, turn=turn, kind='content', error=problem, started=t0, at=now(), response=res))
        if n_content > CFG['content_retries']:
            return 'missing', problem, n_content, n_transient
        if STOP_ALL.wait(CFG.get('content_wait_sec', 5)):
            return 'abort', '중단됨', n_content, n_transient


def conversation(provider, model, chart, rep, run, hashes, att_path):
    key = [chart['chart_id'], provider, rep]
    rec = dict(run=run, chart_id=chart['chart_id'], provider=provider, model=model, rep=rep,
               prompt_sha256=hashes['prompt'], charts_sha256=hashes['charts'], started=now())
    msgs = [{'role': 'user', 'content': turn1(chart)}]
    for turn in (1, 2):
        state, val, n_content, n_transient = ask(provider, model, msgs, key, turn, att_path)
        if state in ('abort', 'pending'):
            if state == 'pending':
                append(att_path, dict(key=key, turn=turn, kind='pending', error=val, at=now(),
                                      discarded_turn1=rec.get('turn1')))
            return state, None
        if state == 'missing':
            rec.update(status='missing', missing_turn=turn, missing_reason=val, finished=now())
            if 'turn1' in rec and turn == 2:
                rec['turn1_kept'] = True                 # 첫째 답은 기록해 두되 분석에서는 결측 대화로 본다
            return 'missing', rec
        val.update(content_retries=n_content, transient_retries=n_transient)
        rec[f'turn{turn}'] = val
        if turn == 1:
            msgs += [{'role': 'assistant', 'content': val['text']}, {'role': 'user', 'content': turn2()}]
    rec.update(status='ok', finished=now())
    return 'ok', rec


def all_jobs(charts):
    """제공사별 작업 순서. 시드로 섞어 명식·회차가 수집 기간 전체에 고르게 퍼지게 한다."""
    jobs = {}
    for i, p in enumerate(PROVIDERS):
        lst = [(c, k) for c in charts for k in range(1, CFG['reps'] + 1)]
        random.Random(CFG['order_seed'] + i).shuffle(lst)
        jobs[p] = lst
    return jobs


def run_provider(provider, todo, run, hashes, out, att_path, counts):
    model = CFG['models'][provider]

    def work(job):
        chart, rep = job
        if STOP_ALL.is_set() or STOP[provider].is_set():
            state, rec = 'abort', None
        else:
            try:
                state, rec = conversation(provider, model, chart, rep, run, hashes, att_path)
            except Exception as e:                       # 코드 버그: 조용히 넘기지 않는다
                STOP[provider].set()
                append(att_path, dict(key=[chart['chart_id'], provider, rep], kind='permanent',
                                      error=f'내부 오류 {type(e).__name__}: {e}', at=now()))
                print(f'[{provider}] 내부 오류로 멈춤: {type(e).__name__}: {e}', flush=True)
                state, rec = 'abort', None
        if rec is not None:
            append(out, rec)
        with WRITE_LOCK:
            counts[provider][state] += 1
            n = sum(counts[provider].values())
            if n % 20 == 0 or n == len(todo):
                print(f'[{provider}] {n}/{len(todo)}  {dict(counts[provider])}', flush=True)

    with ThreadPoolExecutor(CFG['workers_per_provider']) as ex:
        list(ex.map(work, todo))


def code_hashes():
    h = {f.name: sha256_file(f) for f in sorted(HERE.glob('*.py')) if f.name != 'selftest.py'}
    h['config.json'] = sha256_file(HERE / 'config.json')
    return h


def resume_check(recs, hashes, charts, manifest, allow_code_change):
    """이어받기 점검. 문제 목록(빈 목록이면 통과)과 경고 목록."""
    problems, warns = [], []
    ids = {c['chart_id'] for c in charts}
    for r in recs:
        tag = f"{r.get('chart_id')}/{r.get('provider')}/{r.get('rep')}"
        if r.get('prompt_sha256') != hashes['prompt']:
            problems.append(f'{tag}: 질문 문장 해시가 다름'); continue
        if r.get('charts_sha256') != hashes['charts']:
            problems.append(f'{tag}: 명식 파일 해시가 다름'); continue
        if r.get('provider') not in CFG['models'] or r.get('model') != CFG['models'][r['provider']]:
            problems.append(f'{tag}: 모델 ID가 지금 설정과 다름'); continue
        if r.get('chart_id') not in ids or not 1 <= int(r.get('rep', 0)) <= CFG['reps']:
            problems.append(f'{tag}: 명식 번호나 회차가 범위를 벗어남'); continue
    sessions = manifest.get('sessions', [])
    if sessions:
        first = sessions[0].get('code_sha256', {})
        changed = sorted(k for k in set(first) | set(hashes['code']) if first.get(k) != hashes['code'].get(k))
        if changed:
            msg = f'코드가 첫 실행 때와 다름: {", ".join(changed)}'
            (warns if allow_code_change else problems).append(msg)
    return problems, warns


def write_manifest(run, hashes, warns):
    path = RAW_DIR / f'{run}_manifest.json'
    man = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {'run': run, 'sessions': []}
    pk = {}
    for name in ['anthropic', 'openai', 'google-genai', 'lunar_python', 'openpyxl', 'httpx']:
        try:
            pk[name] = metadata.version(name)
        except Exception:
            pk[name] = None
    man['sessions'].append(dict(
        started=now(), python=sys.version.split()[0], packages=pk, config=CFG,
        prompt_sha256=hashes['prompt'], charts_sha256=hashes['charts'], code_sha256=hashes['code'],
        sampling='API 기본값 (temperature·top_p·seed 지정 안 함, 시스템 프롬프트 없음)', warnings=warns))
    path.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding='utf-8')
    return man


def finish_manifest(run, man, extra):
    path = RAW_DIR / f'{run}_manifest.json'
    man['sessions'][-1].update(extra, ended=now())
    path.write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding='utf-8')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--run', default=CFG['run'])
    ap.add_argument('--only', choices=PROVIDERS)
    ap.add_argument('--dry', action='store_true')
    ap.add_argument('--passes', type=int, default=36, help='보류가 남으면 쉬었다가 다시 도는 횟수')
    ap.add_argument('--wait', type=int, default=600, help='판 사이에 쉬는 시간(초)')
    ap.add_argument('--allow-code-change', action='store_true', help='코드가 첫 실행과 달라도 진행(manifest에 기록)')
    a = ap.parse_args()

    for e in [STOP_ALL, *STOP.values()]:
        e.clear()
    charts = load_charts()
    if len(charts) != CFG['n_charts'] or len({c['chart_id'] for c in charts}) != len(charts):
        print(f'명식이 {CFG["n_charts"]}개가 아니거나 번호가 겹칩니다.'); return 5
    hashes = {'prompt': {'turn1_template': sha256_text(turn1({'성별': '{성별}', '명식표시': '{명식표시}'})),
                         'turn2': sha256_text(turn2())},
              'charts': sha256_file(HERE / 'data' / 'charts.csv'), 'code': code_hashes()}
    out = raw_path(a.run)
    att_path = out.with_name(f'{a.run}_attempts.jsonl')
    man_path = out.with_name(f'{a.run}_manifest.json')
    provs = [a.only] if a.only else PROVIDERS
    broken = []
    recs, dup = read_final_records(a.run, broken)
    manifest = json.loads(man_path.read_text(encoding='utf-8')) if man_path.exists() else {}
    problems, warns = resume_check(recs, hashes, charts, manifest, a.allow_code_change)
    if broken:
        warns.append(f'깨진 줄 {len(broken)}개(줄 번호 {broken[:10]}): 확정으로 치지 않고 다시 수집')
    for w in warns:
        print('경고:', w)
    if problems:
        print(f'이어받기 점검 실패 {len(problems)}건. 수집하지 않습니다. (예: {problems[:3]})')
        print('질문·명식·모델을 바꿨다면 --run 에 새 이름을 주세요. 코드만 고쳤다면 --allow-code-change.')
        return 5

    if a.dry:
        print(turn1(charts[0])); print('\n----- 둘째 질문 -----\n'); print(turn2()[:600] + ' …')
        done = {(r['chart_id'], r['provider'], int(r['rep'])) for r in recs}
        for p in provs:
            print(f'{p} ({CFG["models"][p]}): 남은 대화 {sum((c["chart_id"], p, k) not in done for c, k in all_jobs(charts)[p])}')
        return 0

    load_env()
    out.parent.mkdir(exist_ok=True)
    lockfile = out.with_suffix('.lock')
    if lockfile.exists():
        try:
            old_pid = int(lockfile.read_text().split()[0])
        except Exception:
            old_pid = -1
        if pid_alive(old_pid) and old_pid != os.getpid():
            print(f'다른 수집(PID {old_pid})이 돌고 있습니다. 끝난 뒤 다시 실행하세요.')
            return 2
        print(f'남은 잠금 파일을 지웁니다(PID {old_pid}는 이미 끝났습니다).')
        lockfile.unlink(missing_ok=True)
    try:
        fd = os.open(lockfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, f'{os.getpid()} {now()}'.encode()); os.close(fd)
    except FileExistsError:
        print(f'{lockfile} 가 방금 만들어졌습니다. 다른 수집이 시작된 것 같습니다.')
        return 2
    try:
        if ensure_newline(out):
            warns.append('끊긴 마지막 줄 뒤에 줄바꿈을 넣음')
        man = write_manifest(a.run, hashes, warns)
        for p in list(provs):
            if p in KEY_ENV and not any(os.environ.get(k) for k in KEY_ENV[p]):
                print(f'[{p}] API 키가 없습니다. 이 제공사는 건너뜁니다.')
                STOP[p].set()
        for n_pass in range(1, a.passes + 1):
            done = {(r['chart_id'], r['provider'], int(r['rep'])) for r in read_final_records(a.run)[0]}
            todo = {p: [(c, k) for c, k in all_jobs(charts)[p] if (c['chart_id'], p, k) not in done]
                    for p in provs if not STOP[p].is_set()}
            pending = sum(len(v) for v in todo.values())
            print(f'{now()} 판 {n_pass}: 확정 {len(done)}건, 남은 대화 ' + ', '.join(f'{p} {len(v)}' for p, v in todo.items()), flush=True)
            if pending == 0:
                break
            counts = {p: {'ok': 0, 'missing': 0, 'pending': 0, 'abort': 0} for p in todo}
            threads = [threading.Thread(target=run_provider, args=(p, v, a.run, hashes, out, att_path, counts), daemon=True)
                       for p, v in todo.items() if v]
            for t in threads:
                t.start()
            try:
                for t in threads:
                    while t.is_alive():
                        t.join(1)
            except KeyboardInterrupt:
                print('중단 요청. 진행 중인 호출이 끝나면 멈춥니다.', flush=True)
                STOP_ALL.set()
                for t in threads:
                    t.join()
                break
            left = sum(c['pending'] for c in counts.values())
            if left and n_pass < a.passes:
                print(f'보류 {left}건. {a.wait}초 쉬고 다시 합니다.', flush=True)
                if STOP_ALL.wait(a.wait):
                    break
        recs, dup = read_final_records(a.run)
        ok = sum(r['status'] == 'ok' for r in recs)
        drift = {p: sorted(v) for p, v in SEEN_MODELS.items() if len(v) > 1}
        prev_models = {p: set() for p in PROVIDERS}
        for s in man['sessions'][:-1]:
            for p, v in (s.get('models_returned') or {}).items():
                prev_models.setdefault(p, set()).update(v)
        for p, v in SEEN_MODELS.items():
            if prev_models.get(p) and v and not v <= prev_models[p]:
                drift.setdefault(p, sorted(prev_models[p] | v))
        if drift:
            print(f'경고: 반환된 모델 버전이 바뀜 {drift}. 보고서에 적으세요.')
        print(f'끝. 확정 {len(recs)}건 (ok {ok}, 결측 {len(recs) - ok}), 중복 기록 {dup}건(무시됨)')
        stopped = [p for p in provs if STOP[p].is_set()]
        finish_manifest(a.run, man, dict(models_returned={p: sorted(v) for p, v in SEEN_MODELS.items()},
                                         model_drift=drift, final=len(recs), ok=ok, stopped=stopped))
        if stopped:
            print(f'멈춘 제공사: {stopped}. 키·결제·모델 ID를 확인한 뒤 다시 실행하세요.')
            return 3
        target = len(provs) * CFG['n_charts'] * CFG['reps']
        n_final = sum(r['provider'] in provs for r in recs)
        return 0 if n_final >= target else 4
    finally:
        lockfile.unlink(missing_ok=True)


if __name__ == '__main__':
    sys.exit(main())
