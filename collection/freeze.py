"""사전등록용 해시 목록 → SHA256SUMS.txt      python freeze.py

등록 직전에 한 번 돌려, 이 파일을 사전등록 문서와 함께 OSF에 올린다.
등록 뒤 어떤 파일이든 해시가 달라지면 '등록 후 변경(이탈)'으로 보고한다.
"""
import datetime as dt
from common import HERE, sha256_file, sha256_text, CFG, load_charts
from prompts import turn1, turn2

files = sorted(HERE.glob('*.py')) + [HERE / 'config.json', HERE / 'requirements.txt', HERE / 'data' / 'charts.csv',
                                     (HERE / CFG['bfi_file']).resolve()]
lines = [f'{sha256_file(f)}  {f.name if f.parent == HERE else f.relative_to(HERE.parent) if HERE.parent in f.parents else f.name}'
         for f in files]
c0 = load_charts()[0]
lines += [f'{sha256_text(turn1({"성별": "{성별}", "명식표시": "{명식표시}"}))}  [질문 1 틀]',
          f'{sha256_text(turn2())}  [질문 2 전문]']
(HERE / 'SHA256SUMS.txt').write_text(f'# {dt.datetime.now().astimezone().isoformat(timespec="seconds")}\n' + '\n'.join(lines) + '\n',
                                     encoding='utf-8')
print('\n'.join(lines))
