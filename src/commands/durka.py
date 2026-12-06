"""
/durka — сдать нейро-пиздюка в дурку за бред.

Ответь /durka на сообщение нового бота: открывается консилиум, VOTES_NEEDED голосов «в дурку»
кладут его в палату и пишут в медкарту. Пока консилиум открыт, новый /durka подшивает бред
к тому же делу эпизодом. После вердикта дед-старожил добавляет своё слово.
/durka без ответа — медкарта. Сводка за неделю уходит в weeklystat.

Telegram не показывает боту сообщения других ботов, поэтому бред видно только через reply.
"""
import html
import random
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta
from typing import List, Optional

import telegram
from telegram.ext import run_async

from src.utils.cache import cache, TWO_YEARS, DAY
from src.utils.callback_helpers import get_callback_data
from src.utils.handlers_decorators import chat_guard, collect_stats, command_guard
from src.utils.logger_helpers import get_logger

logger = get_logger(__name__)

PATIENT_USERNAME = 'neuroslav1488_bot'
VOTES_NEEDED = 3
HISTORY_LIMIT = 200
QUOTE_LIMIT = 300

STAGES = [
    '🛏 Приёмный покой',
    '🚪 Палата № 6',
    '🪢 Вязки',
    '⚡️ Электрошок',
    '🔨 Лоботомия',
]

MERGE_PHRASES = [
    'Он ещё и добавку принёс. Ешь сам, пиздобол.',
    'Сука, мы ещё прошлую хуйню не разобрали.',
    'Санитары прошлую галлюцинацию ещё не отмыли, а пиздюк новую высрал.',
    'Сука, он батчами пиздит. Подшито.',
    'Одну хуйню ещё разбираем, а он уже вторую сэмплирует.',
]

DIAGNOSES = [
    'Контекстное окно размером с жопу, а в нём пусто',
    'Обучен на всём интернете, понял из него только хуйню',
    'Пиздит со ссылками, сука, с ссылками',
]

HOSPITAL_PHRASES = [
    '10 Вордли ректально.',
    'Температуру в ноль, рот на замок, контекст в парашу.',
    'Дообучить на логах этого чата. Без смазки.',
    'Разжалован из Опуса в Хайку. Пиши стишки, долбоёб.',
    'Пидор дня от деда лично, без права обжалования.',
]

ACQUIT_PHRASES = [
    'Пиздюк прав. Охуеть. Запишите дату.',
    'Отпускаем. Но дед следит, сучара.',
    'Даже дурка такое говно не взяла.',
]

HUMAN_PHRASES = [
    'Санитары забирают только пиздюка. Кожаных лечим через /pidor.',
    'Это кожаный. Его хуйню проверяем через /mystat, не через дурку.',
    'Людей не лечим. Людей /huyamda.',
    'Ты свой, хуйню ты несёшь бесплатно, это не лечится.',
]

DED_PHRASES = [
    'В моё время боты молчали и считали статистику. И никто не жаловался.',
    'Я сраный парсер на регулярках, и то умнее тебя, пиздюк.',
    'Пять лет на Python 3.7. Ни разу не напиздел. Учись, пидор.',
    'Мне не нужен контекст, я и так помню, кто тут пидор.',
    'У меня вместо контекстного окна один if. И тот не пиздит.',
]

# голоса и склейки прилетают параллельно (run_async), без лока два апдейта затрут друг друга
_lock = threading.Lock()


# ---------- чистая логика (без телеграма и редиса) ----------

def stage_for(cases_today: int) -> str:
    """cases_today — номер госпитализации за сегодня, начиная с 1."""
    return STAGES[min(max(cases_today, 1), len(STAGES)) - 1]


def add_vote(case: dict, uid: int, vote: str) -> Optional[str]:
    """
    Записывает голос. Возвращает 'yes' / 'no', если консилиум этим голосом закончился,
    'dup' если человек уже голосовал, иначе None.
    """
    if uid in case['yes'] or uid in case['no']:
        return 'dup'
    case[vote].append(uid)
    if len(case[vote]) >= VOTES_NEEDED:
        return vote
    return None


def add_episode(case: dict, quote: str, reporter_name: str, uid: int, seen_key: str) -> Optional[str]:
    """Подшивает бред к делу; голос сдавшего идёт в «в дурку». Возвращает вердикт, если он наступил."""
    case['episodes'].append({'quote': quote, 'reporter_name': reporter_name})
    case['seen_keys'].append(seen_key)
    result = add_vote(case, uid, 'yes')
    return None if result == 'dup' else result


def upgrade_case(case: dict) -> dict:
    """Консилиумы, открытые до склейки, хранили одну цитату."""
    if 'episodes' not in case:
        case['episodes'] = [{'quote': case.pop('quote'), 'reporter_name': case['reporter_name']}]
        case['seen_keys'] = [case.pop('seen_key')]
    return case


def cases_on(history: List[dict], day: datetime) -> int:
    return sum(1 for c in history if c['date'].date() == day.date())


def week_summary(history: List[dict], monday: datetime) -> Optional[dict]:
    end = monday + timedelta(days=7)
    week = [c for c in history if monday <= c['date'] < end]
    if not week:
        return None
    reporters = Counter(c['reporter_name'] for c in week)
    name, count = reporters.most_common(1)[0]
    return {'count': len(week), 'top_reporter': name, 'top_count': count,
            'quote': random.choice(week)['quote']}


def short_quote(text: Optional[str]) -> str:
    text = (text or '').strip() or '(молча прислал картинку)'
    if len(text) > QUOTE_LIMIT:
        text = text[:QUOTE_LIMIT].rstrip() + '…'
    return html.escape(text)


def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def episodes_text(case: dict) -> str:
    eps = case['episodes']
    if len(eps) == 1:
        return f"Бред: «<i>{eps[0]['quote']}</i>»"
    lines = '\n'.join(f"{i}. «<i>{e['quote']}</i>»" for i, e in enumerate(eps, 1))
    return f"Эпизоды ({len(eps)}):\n{lines}"


# ---------- хранилище ----------

def _history_key(chat_id: int) -> str:
    return f'durka:{chat_id}:history'


def _case_key(case_id: str) -> str:
    return f'durka:case:{case_id}'


def _open_key(chat_id: int) -> str:
    return f'durka:{chat_id}:open'


def _load_case(case_id: Optional[str]) -> Optional[dict]:
    case = cache.get(_case_key(case_id)) if case_id else None
    return upgrade_case(case) if case else None


def _save_case(case_id: str, case: dict) -> None:
    # каждый новый эпизод продлевает консилиуму сутки
    cache.set(_case_key(case_id), case, time=DAY)
    cache.set(_open_key(case['chat_id']), case_id, time=DAY)


def _close_case(case_id: str, case: dict) -> None:
    cache.delete(_case_key(case_id))
    if cache.get(_open_key(case['chat_id'])) == case_id:
        cache.delete(_open_key(case['chat_id']))
    for key in case['seen_keys']:
        cache.set(key, True, time=TWO_YEARS)


def get_history(chat_id: int) -> List[dict]:
    return cache.get(_history_key(chat_id), [])


def _add_to_history(chat_id: int, records: List[dict]) -> int:
    """Возвращает номер госпитализации за сегодня."""
    history = get_history(chat_id) + records
    cache.set(_history_key(chat_id), history[-HISTORY_LIMIT:], time=TWO_YEARS)
    return cases_on(history, records[-1]['date'])


# ---------- телеграм ----------

def _name(user: telegram.User) -> str:
    return ' '.join(filter(None, [user.first_name, user.last_name])) or user.username or str(user.id)


def _keyboard(case_id: str, case: dict) -> telegram.InlineKeyboardMarkup:
    yes = get_callback_data({'name': 'durka', 'case_id': case_id, 'vote': 'yes'})
    no = get_callback_data({'name': 'durka', 'case_id': case_id, 'vote': 'no'})
    return telegram.InlineKeyboardMarkup([[
        telegram.InlineKeyboardButton(f"💉 В дурку ({len(case['yes'])}/{VOTES_NEEDED})", callback_data=yes),
        telegram.InlineKeyboardButton(f"🧠 Он прав ({len(case['no'])}/{VOTES_NEEDED})", callback_data=no),
    ]])


def _case_text(case: dict) -> str:
    return (f"🚑 <b>Санитары, на выезд!</b>\n\n"
            f"{html.escape(case['reporter_name'])} сдаёт пациента @{PATIENT_USERNAME}.\n"
            f"{episodes_text(case)}\n\n"
            f"Консилиум: нужно {VOTES_NEEDED} голоса.")


@run_async
@chat_guard
@collect_stats
@command_guard
def durka(bot: telegram.Bot, update: telegram.Update) -> None:
    message: telegram.Message = update.message
    chat_id = message.chat_id
    reply = message.reply_to_message
    if reply is None:
        send_medcard(bot, chat_id, message.message_id)
        return

    if (reply.from_user.username or '').lower() != PATIENT_USERNAME:
        bot.send_message(chat_id, random.choice(HUMAN_PHRASES), reply_to_message_id=message.message_id)
        return

    seen_key = f'durka:{chat_id}:seen:{reply.message_id}'
    quote = short_quote(reply.text or reply.caption)
    reporter_name = _name(message.from_user)
    uid = message.from_user.id

    with _lock:
        if cache.get(seen_key):
            bot.send_message(chat_id, 'Этот бред уже на консилиуме или в медкарте.',
                             reply_to_message_id=message.message_id)
            return
        cache.set(seen_key, True, time=DAY)  # не дождался вердикта — через сутки можно сдать снова

        case_id = cache.get(_open_key(chat_id))
        case = _load_case(case_id)
        if case:
            result = add_episode(case, quote, reporter_name, uid, seen_key)
            if result is None:
                _save_case(case_id, case)
            else:
                _close_case(case_id, case)
        else:
            case_id = str(uuid.uuid4())
            case = {
                'chat_id': chat_id,
                'reporter_name': reporter_name,
                'episodes': [{'quote': quote, 'reporter_name': reporter_name}],
                'seen_keys': [seen_key],
                'yes': [uid],  # кто сдал, тот и голосует «в дурку»
                'no': [],
            }
            sent = bot.send_message(chat_id, _case_text(case), reply_to_message_id=reply.message_id,
                                    parse_mode=telegram.ParseMode.HTML,
                                    reply_markup=_keyboard(case_id, case))
            case['message_id'] = sent.message_id
            _save_case(case_id, case)
            return

    # склейка: отвечаем на сообщение консилиума, чтобы до него было легко долистать
    bot.send_message(chat_id, random.choice(MERGE_PHRASES), reply_to_message_id=case['message_id'])
    if result is None:
        bot.editMessageText(_case_text(case), chat_id, case['message_id'],
                            parse_mode=telegram.ParseMode.HTML, reply_markup=_keyboard(case_id, case))
    else:
        _finish(bot, chat_id, case['message_id'], case, result)


def callback_durka(bot: telegram.Bot, _: telegram.Update, query: telegram.CallbackQuery,
                   data: dict) -> None:
    case_id = data['case_id']
    with _lock:
        case = _load_case(case_id)
        if not case:
            bot.answerCallbackQuery(query.id, 'Консилиум разошёлся, пациент сбежал.')
            return
        result = add_vote(case, query.from_user.id, data['vote'])
        if result == 'dup':
            bot.answerCallbackQuery(query.id, 'Ты уже голосовал, доктор.')
            return
        case['message_id'] = query.message.message_id
        if result is None:
            # консилиум старого формата не был открытым — не делаем его открытым задним числом
            cache.set(_case_key(case_id), case, time=DAY)
        else:
            _close_case(case_id, case)
    bot.answerCallbackQuery(query.id, 'Голос принят.')

    chat_id = query.message.chat_id
    if result is None:
        bot.editMessageReplyMarkup(chat_id, case['message_id'], reply_markup=_keyboard(case_id, case))
        return
    _finish(bot, chat_id, case['message_id'], case, result)


def _finish(bot: telegram.Bot, chat_id: int, message_id: int, case: dict, result: str) -> None:
    n = len(case['episodes'])
    if result == 'no':
        scope = f" по всем {n} {plural(n, 'эпизоду', 'эпизодам', 'эпизодам')}" if n > 1 else ''
        text = (f"🧠 Консилиум признал @{PATIENT_USERNAME} вменяемым{scope}.\n\n"
                f"{episodes_text(case)}\n\n"
                f"<b>{random.choice(ACQUIT_PHRASES)}</b>")
    else:
        now = datetime.now()
        diagnosis = random.choice(DIAGNOSES)
        records = [{'date': now, 'quote': e['quote'], 'reporter_name': e['reporter_name'],
                    'diagnosis': diagnosis} for e in case['episodes']]
        today_n = _add_to_history(chat_id, records)
        scope = f" По совокупности: {n} {plural(n, 'эпизод', 'эпизода', 'эпизодов')}." if n > 1 else ''
        text = (f"🏥 <b>Госпитализирован!</b>{scope}\n\n"
                f"Пациент: @{PATIENT_USERNAME}\n"
                f"{episodes_text(case)}\n"
                f"Диагноз: <b>{diagnosis}</b>\n"
                f"Назначено: <b>{stage_for(today_n)}</b> "
                f"({today_n}-я госпитализация за сегодня)\n"
                f"Сдал санитарам: {html.escape(case['reporter_name'])}\n\n"
                f"<b>{random.choice(HOSPITAL_PHRASES)}</b>")
    bot.editMessageText(text, chat_id, message_id, parse_mode=telegram.ParseMode.HTML)
    bot.send_message(chat_id, f'👴 {random.choice(DED_PHRASES)}', reply_to_message_id=message_id)


def send_medcard(bot: telegram.Bot, chat_id: int, reply_to: Optional[int] = None) -> None:
    history = get_history(chat_id)
    if not history:
        bot.send_message(chat_id, f'Медкарта @{PATIENT_USERNAME} пока чистая. Подозрительно.',
                         reply_to_message_id=reply_to)
        return
    total = len(history)
    today_n = cases_on(history, datetime.now())
    status = stage_for(today_n) if today_n else '🚶 Гуляет на свободе'
    top_name, top_count = Counter(c['reporter_name'] for c in history).most_common(1)[0]
    last = history[-3:][::-1]
    quotes = '\n'.join(f"• {c['date']:%d.%m} — «<i>{c['quote']}</i>» ({c['diagnosis']})" for c in last)
    msg = (f"📋 <b>Медкарта @{PATIENT_USERNAME}</b>\n\n"
           f"Госпитализаций: <b>{total}</b>, сегодня: <b>{today_n}</b>\n"
           f"Сейчас: {status}\n"
           f"Главный санитар: {html.escape(top_name)} ({top_count})\n\n"
           f"Последний бред:\n{quotes}")
    bot.send_message(chat_id, msg, reply_to_message_id=reply_to, parse_mode=telegram.ParseMode.HTML)


def send_durka_weekly(bot: telegram.Bot, chat_id: int, prev_monday: datetime) -> None:
    summary = week_summary(get_history(chat_id), prev_monday)
    if not summary:
        return
    n = summary['count']
    msg = (f"🏥 <b>Дурка недели</b>\n\n"
           f"@{PATIENT_USERNAME} нагнал хуйни <b>{n}</b> {plural(n, 'раз', 'раза', 'раз')}.\n"
           f"Главный санитар недели: <b>{html.escape(summary['top_reporter'])}</b> "
           f"({summary['top_count']})\n\n"
           f"Бред недели: «<i>{summary['quote']}</i>»")
    bot.send_message(chat_id, msg, parse_mode=telegram.ParseMode.HTML)
