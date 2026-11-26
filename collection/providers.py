"""세 제공사 호출과 오류 분류.

- 각 제공사 API의 기본 설정을 그대로 쓴다. temperature·top_p·seed·추론 강도를 지정하지 않는다.
  시스템 프롬프트도 없다. Claude는 max_tokens가 필수 인자라 충분히 큰 값만 준다.
- SDK의 자체 재시도는 끈다(max_retries=0). 재시도는 collect.py가 세면서 한다.
- 반환: dict(text, model_returned, stop_reason, truncated, usage)
"""
import os
from common import CFG

TIMEOUT = CFG['request_timeout_sec']
TRUNC_STOPS = {'max_tokens', 'length', 'MAX_TOKENS'}


def call_anthropic(model, messages):
    import anthropic
    client = anthropic.Anthropic(max_retries=0, timeout=TIMEOUT)
    r = client.messages.create(model=model, max_tokens=CFG['anthropic_max_tokens'], messages=messages)
    text = ''.join(b.text for b in r.content if b.type == 'text')
    return dict(text=text, model_returned=r.model, stop_reason=str(r.stop_reason),
                usage=dict(input=r.usage.input_tokens, output=r.usage.output_tokens))


def call_openai(model, messages):
    from openai import OpenAI
    client = OpenAI(max_retries=0, timeout=TIMEOUT)
    r = client.chat.completions.create(model=model, messages=messages)
    if not r.choices:
        return dict(text='', model_returned=r.model, stop_reason='NO_CHOICE', usage=dict(input=0, output=0))
    c = r.choices[0]
    stop = str(c.finish_reason)
    if getattr(c.message, 'refusal', None):
        stop = 'refusal'
    u = r.usage
    return dict(text=c.message.content or '', model_returned=r.model, stop_reason=stop,
                usage=dict(input=getattr(u, 'prompt_tokens', 0) or 0, output=getattr(u, 'completion_tokens', 0) or 0))


def call_gemini(model, messages):
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=os.environ.get('GEMINI_API_KEY') or os.environ.get('GOOGLE_API_KEY'),
                          http_options=types.HttpOptions(timeout=TIMEOUT * 1000))
    contents = [{'role': 'model' if m['role'] == 'assistant' else 'user',
                 'parts': [{'text': m['content']}]} for m in messages]
    r = client.models.generate_content(model=model, contents=contents)
    cand = r.candidates[0] if r.candidates else None
    stop = getattr(getattr(cand, 'finish_reason', None), 'name', None) or str(getattr(cand, 'finish_reason', 'NO_CANDIDATE'))
    fb = getattr(r, 'prompt_feedback', None)
    if cand is None and fb is not None and getattr(fb, 'block_reason', None):
        stop = 'BLOCKED_' + str(getattr(fb.block_reason, 'name', fb.block_reason))
    # r.text 는 생각(thought) 부분을 빼고 답 부분만 이어 붙인다. 부분이 없으면 예외가 날 수 있다.
    try:
        text = r.text or ''
    except Exception:
        text = ''
    u = r.usage_metadata
    return dict(text=text, model_returned=getattr(r, 'model_version', None) or model, stop_reason=stop,
                usage=dict(input=getattr(u, 'prompt_token_count', None) or 0,
                           output=(getattr(u, 'candidates_token_count', 0) or 0)
                           + (getattr(u, 'thoughts_token_count', 0) or 0)))


CALLERS = {'anthropic': call_anthropic, 'openai': call_openai, 'gemini': call_gemini}

# ---------------------------------------------------------------- 오류 분류
REFUSAL_STOPS = {'refusal', 'content_filter', 'SAFETY', 'PROHIBITED_CONTENT', 'BLOCKLIST', 'SPII',
                 'RECITATION', 'IMAGE_SAFETY', 'NO_CANDIDATE', 'NO_CHOICE', 'None', 'MALFORMED_FUNCTION_CALL'}
PERMANENT_STATUS = {400, 401, 402, 403, 404, 405, 413, 422}
PERMANENT_WORDS = ('insufficient_quota', 'billing', 'credit balance', 'API key not valid', 'invalid_api_key',
                   'PERMISSION_DENIED', 'UNAUTHENTICATED', 'model_not_found', 'does not exist')


def content_problem(res):
    """응답은 왔으나 쓸 수 없는 경우의 사유. 쓸 수 있으면 ''.

    길이 제한으로 잘린 응답(max_tokens/length)은 모델의 출력이므로 그대로 쓴다(재시도하지 않는다).
    다만 잘렸는데 글자가 하나도 없으면(추론 토큰이 한도를 다 쓴 경우) 빈 응답으로 본다.
    """
    stop = res.get('stop_reason') or ''
    if stop in REFUSAL_STOPS or stop.startswith('BLOCKED_'):
        return f'거부·차단({stop})'
    if not (res.get('text') or '').strip():
        return f'빈 응답({stop})'
    return ''


def status_of(e):
    for attr in ('status_code', 'code', 'status'):
        v = getattr(e, attr, None)
        if isinstance(v, int) and 100 <= v < 600:
            return v
    resp = getattr(e, 'response', None)
    v = getattr(resp, 'status_code', None)
    return v if isinstance(v, int) else None


def error_kind(e):
    """예외 → 'permanent'(기다려도 안 풀림: 그 제공사 수집 중단) 또는 'transient'(기다렸다 다시 부름)."""
    status = status_of(e)
    msg = f'{type(e).__name__}: {e}'
    if any(w in msg for w in PERMANENT_WORDS):
        return 'permanent'
    if status is not None:
        return 'permanent' if status in PERMANENT_STATUS else 'transient'      # 408·409·429·5xx·529
    name = type(e).__name__
    mod = (type(e).__module__ or '').split('.')[0]
    if any(w in name for w in ('Timeout', 'Connection', 'RemoteProtocol', 'ReadError', 'WriteError')) \
            or mod in ('httpx', 'httpcore', 'socket', 'ssl', 'urllib3', 'requests', 'aiohttp') \
            or isinstance(e, (TimeoutError, ConnectionError)):
        return 'transient'
    return 'permanent'        # 예상하지 못한 오류(코드 버그 포함)는 조용히 반복하지 않고 멈춘다
