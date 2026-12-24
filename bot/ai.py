"""Нейросети бота: DeepSeek, Kimi, Qwen, Claude и Gemini за одним интерфейсом.

ask()  — один вопрос, ответ строго JSON: разборы блокировок, Страж, «Мои скрипты», релизы панели;
talk() — разговор с инструментами (помощник, см. agent.py): модель просит данные, бот их отдаёт, пока не будет ответа.
Расход считаем по ценам провайдеров и ведём по дням; дневной лимит общий на все запросы бота.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time

import httpx

from . import scripts as sc

log = logging.getLogger(__name__)
AIError = sc.ScriptError   # веб уже показывает её человеку как есть

# цены — доллары за 1 млн токенов: (вход, вход из кэша, выход). agent и fast — модели по порядку: берём первую,
# которая уже доступна по ключу (так новая модель подключится сама, когда её откроют)
PROVIDERS: dict[str, dict] = {
    'deepseek': {'name': 'DeepSeek', 'base': 'https://api.deepseek.com', 'agent': ['deepseek-flash'], 'fast': ['deepseek-flash'],
                 'price': {'deepseek-flash': (.15, .003, .6), 'deepseek-v4-pro': (.66, .022, 1.98)}},
    'kimi': {'name': 'Kimi', 'base': 'https://api.moonshot.ai/v1', 'agent': ['kimi-k3.2-flash', 'kimi-k3.1-pro'],
             'fast': ['kimi-k3.2-flash', 'kimi-k3.1-pro'],
             'price': {'kimi-k3.2-flash': (.3, .006, 1.2), 'kimi-k3.1-pro': (2, .2, 10), 'kimi-k3': (3, .3, 15)}},
    'qwen': {'name': 'Qwen', 'base': 'https://dashscope-intl.aliyuncs.com/compatible-mode/v1', 'agent': ['qwen4-max'], 'fast': ['qwen3.8-flash'],
             'price': {'qwen4-max': (1.5, .075, 4.5), 'qwen3.8-flash': (.15, .15, .47)}},
    'claude': {'name': 'Claude', 'base': 'https://api.anthropic.com', 'agent': ['claude-sonnet-5-6'], 'fast': ['claude-haiku-5-5'],
               'price': {'claude-haiku-5-5': (.1, .01, .5), 'claude-sonnet-5-6': (2, .1, 10), 'claude-opus-5-6': (4, .4, 20)}},
    'gemini': {'name': 'Gemini', 'base': sc.GEMINI_API, 'agent': [], 'fast': [],
               'price': {'gemini-3.8-flash': (1.5, .15, 7.5), 'gemini-3.7-flash': (1.5, .15, 7.5), 'gemini-3.6-flash': (1.5, .15, 7.5)}},
}
GEMINI_HALF = 1798761600    # до 1 января 2027 Gemini 3.6–3.8 Flash вдвое дешевле
UNKNOWN = (4, 4, 20)        # цена модели неизвестна — считаем с запасом
LIMIT_DEF = 1.0             # долларов в день, пока администратор не задал свой
MAX_OUT = 16000
STEPS = 10                  # запросов к модели на один вопрос
SPENT = 'ai_spent'


# ───────── расход и лимит ─────────
def today(now: float | None = None) -> str:
    return time.strftime('%Y-%m-%d', time.gmtime(now or time.time()))


def spent(store) -> dict:
    """{день: доллары} за последний месяц."""
    try:
        d = json.loads(store.get(SPENT) or '{}')
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def limit(store) -> float:
    try:
        return float(store.get('ai_limit') or LIMIT_DEF)
    except ValueError:
        return LIMIT_DEF


def add_spent(store, usd: float) -> None:
    d = spent(store)
    d[today()] = round(d.get(today(), 0) + usd, 6)
    store.set(SPENT, json.dumps(dict(sorted(d.items())[-31:])))


def peak(now: float | None = None) -> bool:
    """Часы пик DeepSeek: 01–04 и 06–10 UTC по будням — цена вдвое выше (китайские праздники не учитываем)."""
    t = time.gmtime(now or time.time())
    return t.tm_wday < 5 and (1 <= t.tm_hour < 4 or 6 <= t.tm_hour < 10)


def cost(provider: str, model: str, u: dict, now: float | None = None) -> float:
    """Цена запроса в долларах. u: fresh — вход мимо кэша, cached — из кэша, out — выход вместе с размышлениями."""
    table = PROVIDERS[provider]['price']
    p = table.get(model) or next((v for k, v in table.items() if model.startswith(k + '-')), None) or UNKNOWN
    k = 1.0
    if provider == 'deepseek' and peak(now):
        k = 2.0
    if provider == 'gemini' and p is not UNKNOWN and (now or time.time()) < GEMINI_HALF:
        k = 0.5
    if model.startswith('claude-haiku-5-5') and u['fresh'] + u['cached'] > 100_000:
        k = 5.0
    return k * (u['fresh'] * p[0] + u['cached'] * p[1] + u['out'] * p[2]) / 1e6


def known_price(provider: str, model: str) -> bool:
    return any(model == k or model.startswith(k + '-') for k in PROVIDERS[provider]['price'])


# не для разговора: картинки, звук, поиск по смыслу и прочее
NOT_CHAT = re.compile(r'embed|image|imagen|tts|audio|speech|voice|asr|ocr|video|veo|live|realtime|omni|rerank|moderation|translat|mt-|wan\d|'
                      r'robotics|computer-use|captioner|livetranslate|learnlm|aqa|nano-banana|lyria', re.I)


def price_of(provider: str, model: str, now: float | None = None) -> str:
    """«0.15 / 0.6 $» за 1 млн токенов, вход / выход; '' — цену не знаем."""
    if not known_price(provider, model):
        return ''
    k = 1e6
    a, b = (cost(provider, model, {'fresh': f, 'cached': 0, 'out': o}, NIGHT if provider == 'deepseek' else now) * k for f, o in ((1, 0), (0, 1)))
    return f'{a:.4g} / {b:.4g} $'


NIGHT = 1798135200   # 18:00 UTC — DeepSeek вне часов пик


async def choices(store, provider: str) -> dict:
    """Модели, доступные по ключу, — для выпадающего списка. live: False — провайдер список не отдал, показываем известные боту."""
    g = client(store, provider, 'agent')
    ids = [m for m in await g.models() if re.fullmatch(r'[a-z0-9][a-z0-9.\-]{2,60}', m) and not NOT_CHAT.search(m)]
    live, known = bool(ids), list(PROVIDERS[provider]['price'])
    ids = list(dict.fromkeys(ids)) or known
    g.model = ''
    if provider == 'gemini':
        try:
            auto = sc.Gemini.pick(ids)
        except AIError:
            auto = ''
    else:
        auto = next((m for m in PROVIDERS[provider]['agent'] if m in ids), PROVIDERS[provider]['agent'][-1])

    def fresh(m: str) -> list:  # новые версии выше: qwen4 раньше qwen3.8
        return [-float(x) for x in re.findall(r'\d+(?:\.\d+)?', m)[:1]] or [0]
    ids.sort(key=lambda m: (m not in known, *fresh(m), m))
    return {'live': live, 'auto': auto, 'models': [{'id': m, 'price': price_of(provider, m)} for m in ids[:150]]}


# ───────── клиенты ─────────
def parse_json(text: str) -> dict:
    t = re.sub(r'^```(?:json)?\s*|\s*```$', '', (text or '').strip())
    if not t.startswith('{') and '{' in t:
        t = t[t.index('{'):t.rindex('}') + 1] if '}' in t else t
    out = json.loads(t)
    if not isinstance(out, dict):
        raise ValueError('не объект')
    return out


class Meter:
    """Общее для всех клиентов: проверка лимита перед запросом и учёт расхода после."""
    provider, store, spent_usd = '', None, 0.0

    @property
    def name(self) -> str:
        return PROVIDERS[self.provider]['name']

    def before(self) -> None:
        if self.store is None:
            return
        used, lim = spent(self.store).get(today(), 0), limit(self.store)
        if used >= lim:
            raise AIError(f'Дневной лимит на нейросети исчерпан: потрачено {used:.2f} $ из {lim:.2f} $. '
                          'Поднять его можно в «Подключениях», новый день начинается в 00:00 UTC')

    def count(self, u: dict) -> None:
        usd = cost(self.provider, self.model or '', u)
        self.spent_usd += usd
        if self.store is not None:
            add_spent(self.store, usd)

    async def talk(self, system: str, user: str, tools: list[dict], run, steps: int = STEPS) -> str:
        """Вопрос с инструментами. run(имя, аргументы) → текст. На последнем шаге инструменты запрещаем: пора отвечать."""
        await self.ensure_model()
        hist = self.start(user)
        for i in range(steps):
            text, calls = await self.step(system, hist, tools, last=i == steps - 1)
            if not calls:
                if not text.strip():
                    raise AIError(f'{self.name} прислал пустой ответ — попробуйте ещё раз')
                return text.strip()
            res = await asyncio.gather(*(run(c['name'], c['args']) for c in calls))
            self.results(hist, calls, res)
        raise AIError(f'{self.name} не пришёл к ответу за {steps} шагов — задайте вопрос уже')


class Http(Meter):
    """Провайдер с обычным HTTP API: OpenAI-совместимые и Claude."""

    def __init__(self, provider: str, key: str, model: str = '', base: str = '', role: str = 'fast', store=None):
        if not key:
            raise AIError(f'не задан ключ {PROVIDERS[provider]["name"]} (Подключения → Нейросети)')
        self.provider, self.key, self.model, self.role, self.store = provider, key, model, role, store
        self.base = (base or PROVIDERS[provider]['base']).rstrip('/')

    def _client(self, timeout: float = 240) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=20))

    def headers(self) -> dict:
        return {'Authorization': f'Bearer {self.key}'}

    def _error(self, r: httpx.Response) -> AIError:
        try:
            e = r.json().get('error') or {}
            msg = str(e.get('message') if isinstance(e, dict) else e)
        except (ValueError, AttributeError):
            msg = r.text[:200]
        msg, low = msg.replace(self.key, '***')[:200], msg.lower()
        if r.status_code == 401:
            return AIError(f'{self.name} не принял ключ — проверьте, что скопировали целиком')
        if r.status_code == 402 or 'balance' in low or 'credit' in low or 'arrear' in low or 'quota' in low:
            return AIError(f'{self.name}: на балансе нет денег или исчерпана квота — пополните счёт у провайдера')
        if r.status_code == 403:
            return AIError(f'{self.name} отказал в доступе: {msg}')
        if r.status_code == 404:
            return AIError(f'{self.name}: модель «{self.model}» недоступна по этому ключу')
        if r.status_code == 429:
            return AIError(f'{self.name}: слишком много запросов — попробуйте через минуту')
        return AIError(f'{self.name} {r.status_code}: {msg}')

    async def _post(self, path: str, body: dict) -> dict:
        self.before()
        for attempt in range(3):  # перегрузка у провайдера — повторяем, такой запрос не оплачивается
            try:
                async with self._client() as c:
                    r = await c.post(self.base + path, json=body, headers=self.headers())
            except httpx.TimeoutException:
                raise AIError(f'{self.name} не ответил вовремя — попробуйте ещё раз') from None
            except httpx.HTTPError as ex:
                raise AIError(f'{self.name} недоступен: {type(ex).__name__}') from None
            if r.status_code in (429, 500, 502, 503, 529) and attempt < 2 and 'balance' not in r.text.lower():
                await asyncio.sleep(2 * (attempt + 1))
                continue
            break
        if r.status_code >= 300:
            raise self._error(r)
        try:
            return r.json()
        except ValueError:
            raise AIError(f'{self.name} ответил непонятно — попробуйте ещё раз') from None

    async def models(self) -> list[str]:
        """Модели, доступные по ключу; [] — провайдер список не отдаёт."""
        try:
            async with self._client(20) as c:
                r = await c.get(self.base + self.MODELS, headers=self.headers())
            if r.status_code == 401:
                raise self._error(r)
            return [str(m.get('id')) for m in r.json().get('data') or []] if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError, AttributeError):
            return []

    async def ensure_model(self) -> str:
        if self.model:
            return self.model
        want = PROVIDERS[self.provider][self.role]
        if len(want) > 1:  # есть модель, которая может быть ещё закрыта, — смотрим список, но не чаще раза в 6 часов
            k = f'ai_models:{self.provider}'
            hit = json.loads((self.store.get(k) if self.store is not None else '') or 'null') or {}
            if time.time() - hit.get('at', 0) > 6 * 3600:
                hit = {'at': time.time(), 'ids': await self.models()}
                if self.store is not None and hit['ids']:
                    self.store.set(k, json.dumps(hit))
            self.model = next((m for m in want if m in hit['ids']), want[-1])
        else:
            self.model = want[0]
        return self.model

    async def ask(self, system: str, turns: list[dict]) -> dict:
        await self.ensure_model()
        for attempt in range(2):
            text = await self.one(system, turns)
            try:
                return parse_json(text)
            except ValueError as ex:
                log.info('%s: не JSON (%s)', self.provider, ex)
        raise AIError(f'{self.name} ответил не JSON — попробуйте ещё раз')


class OpenAILike(Http):
    MODELS = '/models'

    def extra(self) -> dict:
        if self.provider == 'deepseek':
            return {'max_tokens': MAX_OUT, 'thinking': {'type': 'enabled'}, 'reasoning_effort': 'high'}
        if self.provider == 'kimi' and self.model.startswith('kimi-k3'):
            return {'max_completion_tokens': MAX_OUT, 'reasoning_effort': 'high'}
        return {'max_completion_tokens': MAX_OUT}

    async def _chat(self, body: dict) -> dict:
        j = await self._post('/chat/completions', {'model': self.model, **self.extra(), **body})
        u = j.get('usage') or {}
        inp = int(u.get('prompt_tokens') or 0)
        cached = int(u.get('prompt_cache_hit_tokens') or u.get('cached_tokens') or (u.get('prompt_tokens_details') or {}).get('cached_tokens') or 0)
        self.count({'fresh': max(0, inp - cached), 'cached': cached, 'out': int(u.get('completion_tokens') or 0)})
        try:
            ch = j['choices'][0]
            msg = ch['message']
        except (KeyError, IndexError, TypeError):
            raise AIError(f'{self.name} ответил непонятно — попробуйте ещё раз') from None
        if ch.get('finish_reason') == 'length' and not msg.get('tool_calls'):
            raise AIError(f'{self.name} не уложился в длину ответа — задайте вопрос уже')
        return msg

    async def one(self, system: str, turns: list[dict]) -> str:
        msgs = [{'role': 'system', 'content': system}] + [
            {'role': 'assistant' if t['role'] == 'model' else 'user', 'content': t['text']} for t in turns]
        return (await self._chat({'messages': msgs, 'response_format': {'type': 'json_object'}})).get('content') or ''

    @staticmethod
    def start(user: str) -> list[dict]:
        return [{'role': 'user', 'content': user}]

    async def step(self, system: str, hist: list, tools: list[dict], last: bool) -> tuple[str, list[dict]]:
        msg = await self._chat({'messages': [{'role': 'system', 'content': system}, *hist], 'tool_choice': 'none' if last else 'auto',
                                'tools': [{'type': 'function', 'function': {'name': t['name'], 'description': t['description'],
                                                                            'parameters': t['schema']}} for t in tools]})
        hist.append({k: v for k, v in msg.items() if v is not None or k == 'content'})  # размышления возвращаем: без них DeepSeek отвечает 400
        calls = []
        for c in msg.get('tool_calls') or []:
            f = c.get('function') or {}
            try:
                args = json.loads(f.get('arguments') or '{}')
            except ValueError:
                args = {}
            calls.append({'id': c.get('id'), 'name': f.get('name') or '', 'args': args if isinstance(args, dict) else {}})
        return msg.get('content') or '', calls

    @staticmethod
    def results(hist: list, calls: list[dict], res: list[str]) -> None:
        hist += [{'role': 'tool', 'tool_call_id': c['id'], 'content': t} for c, t in zip(calls, res)]


class Claude(Http):
    MODELS = '/v1/models?limit=100'

    def headers(self) -> dict:
        return {'x-api-key': self.key, 'anthropic-version': '2023-06-01'}

    async def _msg(self, system: str, msgs: list, **kw) -> dict:
        j = await self._post('/v1/messages', {'model': self.model, 'max_tokens': MAX_OUT, 'messages': msgs, **kw,
                                              'system': [{'type': 'text', 'text': system, 'cache_control': {'type': 'ephemeral'}}]})
        u = j.get('usage') or {}
        # запись в кэш на четверть дороже обычного входа
        self.count({'fresh': int(u.get('input_tokens') or 0) + int(1.25 * int(u.get('cache_creation_input_tokens') or 0)),
                    'cached': int(u.get('cache_read_input_tokens') or 0), 'out': int(u.get('output_tokens') or 0)})
        if j.get('stop_reason') == 'max_tokens':
            raise AIError(f'{self.name} не уложился в длину ответа — задайте вопрос уже')
        if j.get('stop_reason') == 'refusal':
            raise AIError(f'{self.name} отказался отвечать на этот вопрос')
        return j

    @staticmethod
    def text_of(j: dict) -> str:
        return ''.join(b.get('text', '') for b in j.get('content') or [] if b.get('type') == 'text')

    async def one(self, system: str, turns: list[dict]) -> str:
        return self.text_of(await self._msg(system, [{'role': 'assistant' if t['role'] == 'model' else 'user', 'content': t['text']} for t in turns]))

    start = staticmethod(OpenAILike.start)

    async def step(self, system: str, hist: list, tools: list[dict], last: bool) -> tuple[str, list[dict]]:
        msgs = list(hist)
        if isinstance(msgs[-1]['content'], list):  # всё прочитанное до этого места — в кэш: следующий шаг дешевле
            blocks = msgs[-1]['content']
            msgs[-1] = {**msgs[-1], 'content': [*blocks[:-1], {**blocks[-1], 'cache_control': {'type': 'ephemeral'}}]}
        j = await self._msg(system, msgs, tool_choice={'type': 'none' if last else 'auto'},
                            tools=[{'name': t['name'], 'description': t['description'], 'input_schema': t['schema']} for t in tools])
        hist.append({'role': 'assistant', 'content': j.get('content') or []})
        return self.text_of(j), [{'id': b['id'], 'name': b['name'], 'args': b.get('input') or {}} for b in j.get('content') or []
                                 if b.get('type') == 'tool_use']

    @staticmethod
    def results(hist: list, calls: list[dict], res: list[str]) -> None:
        hist.append({'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': c['id'], 'content': t} for c, t in zip(calls, res)]})


class Gemini(Meter, sc.Gemini):
    provider = 'gemini'

    def __init__(self, key: str, model: str = '', proxy: str = '', base: str | None = None, store=None):
        sc.Gemini.__init__(self, key, model, proxy, base)
        self.store = store

    def used(self, j: dict) -> None:
        u = j.get('usageMetadata') or {}
        cached = int(u.get('cachedContentTokenCount') or 0)
        self.count({'fresh': max(0, int(u.get('promptTokenCount') or 0) - cached), 'cached': cached,
                    'out': int(u.get('candidatesTokenCount') or 0) + int(u.get('thoughtsTokenCount') or 0)})

    @staticmethod
    def start(user: str) -> list[dict]:
        return [{'role': 'user', 'parts': [{'text': user}]}]

    async def step(self, system: str, hist: list, tools: list[dict], last: bool) -> tuple[str, list[dict]]:
        j = await self.generate({'systemInstruction': {'parts': [{'text': system}]}, 'contents': hist,
                                 'tools': [{'functionDeclarations': [{'name': t['name'], 'description': t['description'],
                                                                      **({'parameters': t['schema']} if t['schema']['properties'] else {})}
                                                                     for t in tools]}],
                                 'toolConfig': {'functionCallingConfig': {'mode': 'NONE' if last else 'AUTO'}}})
        try:
            content = j['candidates'][0]['content']
            parts = content['parts']
        except (KeyError, IndexError):
            raise AIError('Gemini прислал пустой ответ — попробуйте ещё раз') from None
        hist.append(content)
        return (''.join(p.get('text', '') for p in parts if not p.get('thought')),
                [{'id': p['functionCall'].get('id'), 'name': p['functionCall']['name'], 'args': p['functionCall'].get('args') or {}}
                 for p in parts if p.get('functionCall')])

    @staticmethod
    def results(hist: list, calls: list[dict], res: list[str]) -> None:
        hist.append({'role': 'user', 'parts': [{'functionResponse': {**({'id': c['id']} if c['id'] else {}), 'name': c['name'],
                                                                     'response': {'result': t}}} for c, t in zip(calls, res)]})


# ───────── выбор ─────────
def ready(store) -> list[str]:
    """Провайдеры, у которых задан ключ."""
    return [p for p in PROVIDERS if store.get(f'{p}_key')]


def main(store) -> str:
    """Основная нейросеть: выбранная в «Подключениях», а если не выбрана или её ключ убрали — первая с ключом."""
    have, want = ready(store), store.get('ai_provider')
    return want if want in have else have[0] if have else ''


def second(store) -> str:
    """Кто даёт второе мнение: выбранная, иначе первая другая с ключом."""
    have = [p for p in ready(store) if p != main(store)]
    want = store.get('ai_second')
    return want if want in have else have[0] if have else ''


def client(store, provider: str = '', role: str = 'fast'):
    """Клиент нейросети: provider пуст — основная; role — fast (разборы) или agent (помощник)."""
    p = provider or main(store)
    if not p:
        raise AIError('Нейросеть не подключена: задайте ключ в «Подключениях» → «Нейросети»')
    key, model, base = (store.get(f'{p}_{k}') for k in ('key', 'model', 'base'))
    if p == 'gemini':
        return Gemini(key, model, store.get('gemini_proxy'), base or None, store)
    return (Claude if p == 'claude' else OpenAILike)(p, key, model, base, role, store)


def state(store) -> dict:
    """Для интерфейса: что подключено и сколько потрачено."""
    m, s, sp = main(store), second(store), spent(store)
    month = today()[:7]
    return {'main': m, 'main_name': PROVIDERS[m]['name'] if m else '', 'second': s, 'second_name': PROVIDERS[s]['name'] if s else '',
            'providers': [{'id': p, 'name': PROVIDERS[p]['name'], 'ready': bool(store.get(f'{p}_key'))} for p in PROVIDERS],
            'today': sp.get(today(), 0), 'month': round(sum(v for k, v in sp.items() if k.startswith(month)), 6), 'limit': limit(store)}
