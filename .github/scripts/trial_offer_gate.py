#!/usr/bin/env python3
"""Trial-offer phrase check for the daily 今日焦點 rotation (rule 4.4).

The phrases are a copy of threads-autopilot ``trial_offer_phrases.json``
(generated there by ``natural_cta.trial_offer_catalogue``); the guide never
fetches that repo at run time. ``trial_offer_phrases.json`` next to this file
keeps only the fields the check reads, and ``_source`` records the source
commit, the source file's sha256 and ``fields_sha256`` (the digest of the
copied fields). ``--check-source`` compares the copy with a source file,
``--sync-from`` rewrites the copy from one.

``trial_offer_match`` says the same as ``natural_cta.has_trial_offer``
(phrase list, "try … free" within ``word_gap`` characters of one sentence,
the locale's ``base_try``/``base_free`` wording, a cut-off start of one before
an ellipsis), and returns what matched. Single words such as 體驗 or 免費版 are
not phrases of the catalogue and are not blocked on their own.
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CATALOGUE_PATH = HERE / "trial_offer_phrases.json"
SOURCE_REPO = "alice51849/threads-autopilot"
SOURCE_PATH = "trial_offer_phrases.json"
# Fields of the source catalogue the check reads; locales keep only "bases".
COPIED_FIELDS = (
    "handwritten_phrases",
    "try_words",
    "free_words",
    "word_gap",
    "gap_stops",
    "ellipses",
    "name_exemptions",
    "min_truncated_prefix",
    "punctuation_fold",
)


def copied_fields(document):
    """The part of a source catalogue (or of the copy) the check reads."""
    fields = {key: document[key] for key in COPIED_FIELDS}
    fields["locales"] = {
        locale: {"bases": list(entry.get("bases") or [])}
        for locale, entry in sorted((document.get("locales") or {}).items())
    }
    return fields


def fields_sha256(document):
    canonical = json.dumps(
        copied_fields(document), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def text_sha256(text):
    return hashlib.sha256(str(text or "").strip().encode("utf-8")).hexdigest()


# Whole words that merely contain a try / free word (coordinator 11-29 1507 1771, redone 11-30
# after the re-review; same list and guard as threads-autopilot natural_cta.TRIAL_GAP_INNOCENT_WORDS,
# _trial_gap_lift_near and _trial_gap_second_guard; the compiled patterns are equal): "Free keeps your latest 5", "Free by-country guide", "Free entry
# with ..." are not "free ... test / try". Only these listed words are let through: the second word
# may still sit inside any other word, so separable and glued forms keep counting ("kostenlos
# auszuprobieren", "kostenlos anzutesten", "Gratis untuk dicoba", "Percuma untuk dicuba").
GAP_INNOCENT_WORDS = ("latest", "country", "countries", "entry", "entries")
# 11-30 2.7 review, must-fix 1 (same as natural_cta.TRIAL_GAP_INNOCENT_LIFTS): a listed word is
# not let through when one of these whole words stands within word_gap characters of it, before
# or after, in the same sentence ("Free entry trial.", "Kostenlos: Entry-Trial 7 Tage.").
GAP_INNOCENT_LIFTS = (
    "trial", "trials",
    # 11-30 2.7 review of 1130c (no regression, rule 4.4; same lists as natural_cta.TRIAL_GAP_INNOCENT_*): a spelled-out period lifts the
    # exception too ("Free entry for seven days.", "Free entry for a week.", "Free entry for
    # the first month.", "Free entry, first week only."). Whole words.
    "day", "days", "week", "weeks", "month", "months", "year", "years", "hour", "hours",
    "tag", "tage", "tagen", "woche", "wochen", "monat", "monate", "monaten", "jahr", "jahre",
    "stunde", "stunden", "jour", "jours", "semaine", "semaines", "mois", "année", "années",
    "heure", "heures", "día", "días", "dia", "dias", "semana", "semanas", "mes", "meses", "mês",
    "año", "años", "ano", "anos", "hora", "horas", "giorno", "giorni", "settimana", "settimane",
    "mese", "mesi", "anno", "anni", "ora", "ore", "dag", "dagen", "weken", "maand", "maanden",
    "jaar", "uur", "dagar", "dage", "dager", "vecka", "veckor", "uge", "uger", "uke", "uker",
    "månad", "månader", "måned", "måneder", "år", "timme", "timmar", "dzień", "dni", "tydzień",
    "tygodni", "miesiąc", "miesięcy", "rok", "lat", "godzin", "день", "дня", "дней", "неделя",
    "недели", "недель", "неделю", "месяц", "месяца", "месяцев", "год", "года", "лет", "час",
    "часа", "часов", "дні", "днів", "тиждень", "місяць", "gün", "hafta", "ay", "yıl", "saat",
    "hari", "minggu", "bulan", "tahun", "jam", "ngày", "tuần", "tháng", "năm", "giờ",
)
# 11-30 coordinator (no regression, rule 4.4): nor when any digit (\d: ASCII, full-width
# and other Unicode digits) stands there, in any language ("Free entry for 7 days.",
# "Gratis entry 30 hari.", "Kostenlos: Latest 14 Tage gratis."), nor a period character of a
# script without word spaces (CJK, Thai), wherever it stands.
GAP_INNOCENT_LIFT_PATTERNS = (r"\d",)
GAP_INNOCENT_LIFT_GLUED = (
    "日", "天", "週", "周", "月", "年", "일", "주", "달", "년", "時間", "小時", "小时", "시간",
    "วัน", "เดือน", "สัปดาห์", "ชั่วโมง",
)


def _gap_lift_near(stops, word_gap):
    """Zero-width check: a lift word, a digit or a glued period character within word_gap
    characters, same sentence (natural_cta._trial_gap_lift_near)."""
    stop = f"[^{re.escape(stops)}]"
    by_width = {}
    for word in sorted({word.casefold() for word in GAP_INNOCENT_LIFTS}):
        by_width.setdefault(len(word), []).append(re.escape(word))
    glued = {}
    for word in sorted({word.casefold() for word in GAP_INNOCENT_LIFT_GLUED}):
        glued.setdefault(len(word), []).append(re.escape(word))
    # One alternative per width: Python lookbehinds are fixed width.
    words = [
        rf"(?<![^\W_])(?:{'|'.join(group)})(?![^\W_])" for _, group in sorted(by_width.items())
    ]
    words += [f"(?:{'|'.join(group)})" for _, group in sorted(glued.items())]
    words += list(GAP_INNOCENT_LIFT_PATTERNS)
    ahead = rf"(?={stop}{{0,{word_gap}}}?(?:{'|'.join(words)}))"
    behind = [
        rf"(?<={word}{stop}{{{distance}}})"
        for word in words
        for distance in range(word_gap + 1)
    ]
    return "|".join([ahead, *behind])


def _gap_second_guard(words, stops, word_gap):
    """Zero-width check: the second word does not start inside an innocent whole word,
    unless a lift word ("trial") or a digit stands near it in the same sentence."""
    near = _gap_lift_near(stops, word_gap)
    guards = []
    for innocent in GAP_INNOCENT_WORDS:
        for cut in range(1, len(innocent)):
            if any(innocent[cut:].startswith(word) for word in words):
                guards.append(
                    rf"(?:(?<!(?<![^\W_]){re.escape(innocent[:cut])})"
                    rf"|(?!{re.escape(innocent[cut:])}(?![^\W_]))"
                    rf"|{near})"
                )
    return "".join(guards)


# 11-30 ruling 1215 (rule 4.4), reworked after the 2.7 review: a free word next to a trial
# noun, or next to a limited period, says a free trial too. Shared verbatim with ios-app-guide
# .github/scripts/trial_offer_gate.py (rule 7.6): change both in one go; the compiled patterns
# must stay equal. Every list is casefolded before it is compiled (Greek final ς -> σ).
#
# 1. Trial noun: a free word and a trial noun in one sentence, TRIAL_WORD_GAP characters
#    apart, either order ("Free 7-day trial.", "Kostenlos Probeabo", "Gratis proefperiode.",
#    "무료 평가판"). Neither may follow a Latin, Greek or Cyrillic letter or a digit
#    ("industrial" is not "trial"); "clinical trial" is not an offer. Words that also mean
#    something else count only right after the free word: Arabic تجربة (also "experience"),
#    French essai (also "essay"), Hindi परीक्षण (also "test").
# 2. Limited period: a quantity ("7", "seven", "a", "first", "the first", 初, 首, 첫, 七)
#    with a unit (day, week, month, year, hour in 30 languages; 日, 天, 週, 달, 時間 ...),
#    a. right after the free word, or after only a connector ("for", "pendant", "durante",
#       "für", "przez", "на", "لمدة", ":", "(", "–"), and then nothing but the sentence end,
#       punctuation or a following clause word ("then", "with", "only"): "Free for 7 days
#       then $2.99.", "Free for the first month.", "Gratuit pendant 7 jours.", "免費七天";
#       a noun after the period means it describes the free thing ("Free 7 day forecast",
#       "Free 24 hour clock widget", "無料で7日間の天気予報") and does not count;
#    b. before the free word, with only a copula or "lang" / "for" between, at the start
#       of the clause or after "enjoy", "get", "unlock", "is" ...: "Seven days free.",
#       "Erster Monat gratis.", "Get your first month free!", "Premier mois offert.";
#       "Pronóstico de 7 días gratis", "توقعات 7 أيام مجانًا" do not count;
#    c. quantity, free word, unit: "Start with 30 free days", "A free week of Pro".
#    CJK has no word spaces: the period sits next to its free word (前 7 天免費, 7日間無料,
#    24시간 동안 무료, 免費使用一週); an ordinal (第 3 天) or a per-day quota (1日3件) is not a
#    period, but 第一週 (the first week) is.
TRIAL_TERM_WORDS = (
    "trial", "trials", "probeabo", "probeabonnement", "probemonat", "probezeit", "probephase",
    "probeversion", "probewoche", "probezugang", "période d'essai", "periode d'essai",
    "version d'essai", "offre d'essai", "proef", "provperiod", "provmånad", "provversion",
    "prøveperiode", "prøveversion", "kokeilu", "próbn", "zkušební", "skúšobn", "próbaidő",
    "próbaverzió", "probă", "пробн", "триал", "תקופת ניסיון", "גרסת ניסיון", "تجريبي",
    "ทดลอง", "ट्रायल", "percobaan", "percubaan", "평가판", "آزمایشی",
)
# Free words the trial and period checks add to the catalogue's free words.
TRIAL_TERM_FREE_WORDS = (
    "darmow", "bezplatn", "bezpłatn", "निःशुल्क", "offert", "رایگان",
    "無料", "免費", "免费", "무료",
)
TRIAL_TERM_TIGHT = (
    r"تجرب[ةه]\s+(?:ال)?مجان",
    r"essai\s+gratuit",
    r"(?:मुफ़्त|मुफ्त|निःशुल्क)\s+परीक्षण",
    r"avalia[çc][ãa]o\s+gratuita",
)
# Words right before a trial noun that make it something else ("clinical trial").
TRIAL_TERM_NOT = ("clinical",)
TRIAL_PERIOD_UNITS = (
    "day", "days", "week", "weeks", "month", "months", "year", "years", "hour", "hours",
    "tag", "tage", "tagen", "woche", "wochen", "monat", "monate", "monaten", "jahr", "jahre",
    "stunde", "stunden", "jour", "jours", "semaine", "semaines", "mois", "an", "ans", "année",
    "années", "heure", "heures", "día", "días", "dia", "dias", "semana", "semanas", "mes",
    "meses", "mês", "año", "años", "ano", "anos", "hora", "horas", "giorno", "giorni",
    "settimana", "settimane", "mese", "mesi", "anno", "anni", "ora", "ore", "dag", "dagen",
    "week", "weken", "maand", "maanden", "jaar", "uur", "dagar", "dage", "dager", "vecka",
    "veckor", "uge", "uger", "uke", "uker", "månad", "månader", "måned", "måneder", "år",
    "timme", "timmar", "päivä", "päivää", "päivän", "viikko", "viikkoa", "kuukausi",
    "kuukautta", "tunti", "tuntia", "dzień", "dni", "tydzień", "tygodnie", "tygodni",
    "miesiąc", "miesiące", "miesięcy", "rok", "lata", "lat", "godzina", "godziny", "godzin",
    "den", "dny", "dní", "dnů", "týden", "týdny", "týdnů", "měsíc", "měsíce", "měsíců",
    "hodina", "hodiny", "hodin", "deň", "týždeň", "týždne", "týždňov", "mesiac", "mesiace",
    "mesiacov", "hodín", "nap", "napig", "napos", "hét", "hétig", "hetes", "hónap", "hónapig",
    "hónapos", "óra", "órás", "óráig", "zi", "zile", "săptămână", "săptămâni", "lună", "luni",
    "oră", "gün", "günlük", "hafta", "haftalık", "ay", "aylık", "yıl", "saat", "saatlik",
    "день", "дня", "дней", "неделя", "недели", "недель", "неделю", "месяц", "месяца",
    "месяцев", "год", "года", "лет", "час", "часа", "часов", "дні", "днів", "тиждень",
    "тижні", "тижнів", "місяць", "місяці", "місяців", "рік", "роки", "років", "година",
    "години", "годин", "ημέρα", "ημέρες", "ημερών", "μέρα", "μέρες", "μερών", "εβδομάδα",
    "εβδομάδες", "εβδομάδων", "μήνα", "μήνες", "μηνών", "ώρα", "ώρες", "ωρών", "יום", "ימים",
    "שבוע", "שבועות", "חודש", "חודשים", "שעה", "שעות", "يوم", "أيام", "ايام", "يوما",
    "يومًا", "أسبوع", "أسابيع", "شهر", "أشهر", "ساعة", "ساعات", "روز", "هفته", "ماه",
    "दिन", "दिनों", "सप्ताह", "हफ्ते", "हफ़्ते", "महीने", "महीना", "घंटे", "घंटा", "ngày",
    "tuần", "tháng", "năm", "giờ", "hari", "minggu", "bulan", "tahun", "jam",
)
TRIAL_PERIOD_UNITS_THAI = ("วัน", "สัปดาห์", "เดือน", "ชั่วโมง")
TRIAL_PERIOD_NUMBERS = (
    "a", "an", "one", "two", "three", "four", "five", "six", "seven", "ten", "fourteen",
    "thirty", "ein", "eine", "einen", "zwei", "drei", "sieben", "vierzehn", "dreißig", "un",
    "une", "deux", "trois", "sept", "quatorze", "trente", "una", "dos", "tres", "siete",
    "catorce", "treinta", "um", "uma", "dois", "duas", "três", "sete", "due", "tre", "sette",
    "trenta", "een", "één", "twee", "drie", "zeven", "veertien", "dertig", "en", "ett", "två",
    "sju", "syv", "jeden", "jedna", "dwa", "trzy", "siedem", "один", "одна", "одну", "два",
    "три", "семь", "сім", "bir", "iki", "üç", "yedi", "satu", "dua", "tiga", "tujuh", "một",
    "bảy", "μία", "ένα", "δύο", "τρεις", "επτά",
)
TRIAL_PERIOD_FIRST = (
    "first", "1st", "erste", "ersten", "erster", "erstes", "premier", "première", "premiers",
    "premières", "primer", "primera", "primeros", "primeras", "primeiro", "primeira",
    "primeiros", "primeiras", "primo", "prima", "primi", "eerste", "första", "første",
    "pierwszy", "pierwsza", "pierwszy", "pierwszych", "první", "prvý", "ilk", "первый",
    "первую", "первые", "первых", "перший", "першу", "перші", "πρώτο", "πρώτη", "πρώτες",
    "pertama",
)
TRIAL_PERIOD_DETERMINERS = (
    "the", "your", "its", "die", "den", "der", "das", "dein", "deine", "deinen", "ihren",
    "les", "le", "la", "tes", "vos", "votre", "ton", "los", "las", "el", "tu", "tus", "su",
    "sus", "os", "as", "seu", "sua", "seus", "suas", "il", "gli", "i", "de", "het", "je",
    "jouw", "din", "dina", "dine", "ditt",
)
# Between the free word and a period after it.
TRIAL_PERIOD_CONNECTORS = (
    "for", "during", "für", "pendant", "durant", "durante", "por", "per", "de", "voor", "gedurende",
    "i", "under", "przez", "na", "počas", "po dobu", "timp de", "на", "в течение", "протягом",
    "για", "למשך", "במשך", "لمدة", "trong", "selama", "use", "using",
)
# Between a period and the free word after it.
TRIAL_PERIOD_LINKS = (
    "for", "lang", "is", "are", "ist", "sind", "est", "sont", "es", "son", "está", "é", "são",
    "è", "sono", "är", "er", "on", "jest", "są", "je", "jsou", "sú", "este", "sunt", "είναι",
    "के लिए", "के लिये",
)
# Before a period that the free word follows.
TRIAL_PERIOD_LEADS = (
    "enjoy", "get", "try", "use", "unlock", "claim", "start", "plus", "with", "genieße",
    "genießen", "profitez", "profite", "disfruta", "aproveite", "is", "are", "ist", "sind",
    "est", "sont", "es", "son", "é", "são", "è", "sono", "är", "er", "on", "jest", "są", "je",
    "jsou", "sú", "este", "sunt",
)
# After a period that follows the free word: the sentence goes on with a new clause.
TRIAL_PERIOD_FOLLOWS = (
    "then", "and then", "after", "afterwards", "with", "only", "free", "danach", "dann",
    "mit", "nur", "puis", "ensuite", "avec", "seulement", "luego", "después", "con", "solo",
    "sólo", "depois", "com", "só", "poi", "dopo", "daarna", "met", "alleen", "sedan", "med",
    "bara", "deretter", "derefter", "potem", "tylko", "pak", "jen", "potom", "apoi", "doar",
    "sonra", "ile", "sadece", "затем", "потом", "только", "потім", "лише", "μετά", "με",
    "μόνο", "ואז", "עם", "רק", "ثم", "مع", "فقط", "फिर", "sau đó", "với", "chỉ", "kemudian",
    "lalu", "dengan", "hanya", "แรก", "แล้ว", "จากนั้น",
)
TRIAL_PERIOD_GAP = 20
TRIAL_CJK_FREE_WORDS = ("無料", "免費", "免费", "무료")
TRIAL_CJK_PERIOD_UNITS = (
    "日間", "日", "天", "일간", "일", "週間", "週", "周", "주간", "주일", "주", "か月", "ヶ月",
    "カ月", "个月", "個月", "개월", "時間", "小时", "小時", "시간",
)
TRIAL_CJK_FIRST_MONTH = ("初月", "首月", "첫 달", "첫달", "한 달", "한달", "頭一個月", "头一个月")
TRIAL_CJK_CONNECTORS = ("使用", "利用", "用", "で", "로", "으로", "이용", "體驗", "体验")
TRIAL_CJK_LINKS = ("동안", "の間", "間", "期間", "は", "도", "은", "는", "都", "全部", "内", "內")
TRIAL_CJK_FOLLOWS = ("後", "后", "之後", "之后", "후", "이후", "뒤", "まで", "까지", "만", "だけ", "限定")


def _trial_term_sources(free_words, stops, word_gap):
    """The 1215 trial-noun / limited-period pattern sources (both repos compile each on its
    own: one alternation of all of them is several times slower in Python's re)."""

    def fold(words):
        return sorted({str(word).casefold() for word in words}, key=len, reverse=True)

    def alternatives(words):
        return "|".join(re.escape(word).replace(r"\ ", r"\s+") for word in fold(words))

    stop = f"[^{re.escape(stops)}]"
    lead = r"(?<![0-9a-zÀ-ɏḀ-ỿͰ-ϿЀ-ӿ])"
    end = r"(?![^\W_])"
    # Rest of the free word (at most 30 characters): letters, or combining marks that are not
    # letters (Thai, Hindi, Arabic). The two never overlap and the length is capped, so a long
    # run without spaces ("ฟรีแลนซ์…") cannot backtrack badly.
    marks = r"[\u0300-\u036f\u0900-\u097f\u0e00-\u0e7f\u064b-\u065f\u0670]"
    tail = rf"(?:[^\W\d_]|(?![^\W\d_]){marks}){{0,30}}"
    frees = alternatives(tuple(free_words) + TRIAL_TERM_FREE_WORDS)
    free = rf"{lead}(?:{frees}){tail}"
    term = rf"{lead}(?:{alternatives(TRIAL_TERM_WORDS)})"
    for head in TRIAL_TERM_NOT:
        term = rf"(?<!{head} )(?<!{head}-)" + term
    gap = f"{stop}{{0,{word_gap}}}?"
    number = rf"(?:\d+(?:[.,]\d+)?|{lead}(?:{alternatives(TRIAL_PERIOD_NUMBERS)}){end})"
    first = rf"{lead}(?:{alternatives(TRIAL_PERIOD_FIRST)}){end}"
    determiner = rf"{lead}(?:{alternatives(TRIAL_PERIOD_DETERMINERS)}){end}"
    unit = (
        rf"(?:(?:{alternatives(TRIAL_PERIOD_UNITS)}){end}"
        rf"|(?:{alternatives(TRIAL_PERIOD_UNITS_THAI)}))"
    )
    quantity = rf"(?:(?:{determiner}\s+)?{first}\s+(?:{number}\s?[-‑–]?\s?)?|{number}\s?[-‑–]?\s?)"
    period = rf"(?<![0-9]){quantity}{unit}"
    connector = rf"(?:\s*[:(–—,-]\s*|\s+)(?:(?:{alternatives(TRIAL_PERIOD_CONNECTORS)}){end}\s+)?"
    follows = alternatives(TRIAL_PERIOD_FOLLOWS)
    after = rf"(?=\s*(?:$|[^\w\s]|(?:{follows}){end}))"
    leads = alternatives(TRIAL_PERIOD_LEADS)
    before = rf"(?:^|(?<=\n)|(?<=[^\w\s])|(?<=[^\w\s]\s)|(?<![^\W_])(?:{leads})\s+)"
    link = rf"\s*(?:[:,–—-]\s*)?(?:(?:{alternatives(TRIAL_PERIOD_LINKS)}){end}\s*)?"
    cjk_free = alternatives(TRIAL_CJK_FREE_WORDS)
    cjk_number = r"(?:\d+|[一二兩两三四五六七八九十]+)"
    cjk_unit = alternatives(TRIAL_CJK_PERIOD_UNITS)
    cjk_period = (
        rf"(?:(?:{alternatives(TRIAL_CJK_FIRST_MONTH)})"
        rf"|(?:前\s?)?(?:第一|(?<![0-9第])(?<!第\s){cjk_number})\s?(?:{cjk_unit})(?![0-9回次번개件]))"
    )
    cjk_connector = rf"(?:\s?(?:{alternatives(TRIAL_CJK_CONNECTORS)})?\s?)"
    cjk_after = rf"(?=\s*(?:$|[^\w\s]|(?:{alternatives(TRIAL_CJK_FOLLOWS)})))"
    cjk_link = rf"(?:\s?(?:{alternatives(TRIAL_CJK_LINKS)})?\s?)"
    return (
        rf"{free}{gap}{term}",
        rf"{term}{gap}{free}",
        *TRIAL_TERM_TIGHT,
        rf"{free}{connector}{period}{after}",
        rf"{before}{period}{link}{free}",
        rf"{lead}{number}\s+{free}\s+{unit}",
        rf"(?:{cjk_free}){cjk_connector}{cjk_period}{cjk_after}",
        rf"{cjk_period}{cjk_link}(?:{cjk_free})",
    )


def _trial_term_hint_source(free_words):
    """Every pattern of _trial_term_sources needs a free word: texts without one skip them."""
    words = sorted(
        {str(word).casefold() for word in tuple(free_words) + TRIAL_TERM_FREE_WORDS},
        key=len,
        reverse=True,
    )
    return "|".join(re.escape(word) for word in words)


class TrialOfferCatalogue:
    def __init__(self, document):
        self.document = document
        self._fold_table = str.maketrans(dict(document["punctuation_fold"]))
        self.exemptions = [self.fold(name) for name in document["name_exemptions"]]
        # Word-spaced phrases match whole words only ("try free" is not inside
        # "country free"); CJK phrases have no word boundary to check.
        self.handwritten = [
            (
                phrase,
                re.compile(
                    re.escape(phrase)
                    if ord(phrase[0]) >= 0x3000
                    else rf"(?<![^\W_]){re.escape(phrase)}(?![^\W_])"
                ),
            )
            for phrase in document["handwritten_phrases"]
        ]

        def alternatives(words):
            return "|".join(re.escape(word) for word in sorted(words, key=len, reverse=True))

        tries = alternatives(document["try_words"])
        frees = alternatives(document["free_words"])
        gap = f"[^{re.escape(document['gap_stops'])}]{{0,{int(document['word_gap'])}}}?"
        lead = r"(?<![^\W_])"
        stops, word_gap = document["gap_stops"], int(document["word_gap"])
        try_guard = _gap_second_guard(document["try_words"], stops, word_gap)
        free_guard = _gap_second_guard(document["free_words"], stops, word_gap)
        self.gap = re.compile(
            rf"{lead}(?:{tries}){gap}(?=(?:{frees})){free_guard}(?:{frees})"
            rf"|{lead}(?:{frees}){gap}(?=(?:{tries})){try_guard}(?:{tries})"
        )
        self.term = tuple(
            re.compile(source)
            for source in _trial_term_sources(document["free_words"], stops, word_gap)
        )
        self.term_hint = re.compile(_trial_term_hint_source(document["free_words"]))
        self.ellipses = list(document["ellipses"])
        self.min_prefix = int(document["min_truncated_prefix"])
        self.locales = document.get("locales") or {}

    def fold(self, value):
        return str(value).translate(self._fold_table).casefold()

    def bases(self, locale):
        """The locale's bases; a bare language code ("en") takes all its regions'."""
        locale = str(locale or "")
        if locale in self.locales:
            names = [locale]
        else:
            names = sorted(name for name in self.locales if name.split("-")[0] == locale)
        seen = []
        for name in names:
            for base in self.locales[name].get("bases") or []:
                folded = self.fold(base)
                if folded not in seen:
                    seen.append(folded)
        return seen

    def match(self, locale, text):
        """What in ``text`` says a free-trial offer, or None."""
        folded = self.fold(str(text or "")).casefold()
        for name in self.exemptions:
            folded = folded.replace(name, " ")
        for phrase, pattern in self.handwritten:
            if pattern.search(folded):
                return phrase
        found = self.gap.search(folded)
        if found:
            return found.group(0)
        for pattern in self.term if self.term_hint.search(folded) else ():
            found = pattern.search(folded)
            if found:
                return found.group(0)
        bases = self.bases(locale)
        for base in bases:
            if base in folded:
                return base
        return self._truncated(folded, bases)

    def _truncated(self, folded, bases):
        for ellipsis in self.ellipses:
            start = folded.find(ellipsis)
            while start >= 0:
                head = folded[:start].rstrip()
                for base in bases:
                    minimum = min(len(base), max(self.min_prefix, len(base) // 2))
                    for length in range(len(base) - 1, minimum - 1, -1):
                        prefix = base[:length].rstrip()
                        if head.endswith(prefix):
                            return prefix + ellipsis
                start = folded.find(ellipsis, start + 1)
        return None


def load_document(path=CATALOGUE_PATH):
    with Path(path).open(encoding="utf-8") as source:
        return json.load(source)


@functools.lru_cache(maxsize=None)
def _catalogue_at(path):
    return TrialOfferCatalogue(load_document(path))


def catalogue(path=None):
    return _catalogue_at(str(path or CATALOGUE_PATH))


def trial_offer_match(locale, text):
    return catalogue().match(locale, text)


def hold_reason(post):
    """The post's structured ``hold`` (true or a reason string), or None.

    Absent, null, false and "" mean not held; any other value holds the post.
    """
    value = post.get("hold")
    if value is None or value is False or value == "":
        return None
    if value is True:
        return "true"
    return str(value)


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def load_allowed(path):
    """text_sha256 → entry of the reviewed allow-list (exact text only).

    A row counts only with a 64-hex text_sha256 and a non-empty review (where
    the 2.7 review is recorded) and added date; other rows are ignored with a
    warning, so a bare hash cannot open the check.
    """
    path = Path(path)
    if not path.is_file():
        return {}
    try:
        with path.open(encoding="utf-8") as source:
            document = json.load(source)
        rows = document.get("allow") or []
        if not isinstance(rows, list):
            raise TypeError("allow is not a list")
    except (OSError, ValueError, TypeError, AttributeError) as error:
        # A broken allow-list never stops the digest; blocked posts stay blocked.
        print(f"::warning::trial-offer allow-list unreadable ({path.name}: {error}); none allowed")
        return {}
    allowed = {}
    for index, row in enumerate(rows):
        digest = str(row.get("text_sha256") or "") if isinstance(row, dict) else ""
        if (
            not SHA256_RE.match(digest)
            or not str(row.get("review") or "").strip()
            or not str(row.get("added") or "").strip()
        ):
            print(
                f"::warning::trial-offer allow-list row {index} ignored ({path.name}): "
                "needs a 64-hex text_sha256 and non-empty review and added"
            )
            continue
        allowed[digest] = row
    return allowed


def check_source(source_path, copy_path=CATALOGUE_PATH):
    """(same, message) for the copy against a source catalogue file."""
    source = load_document(source_path)
    copy = load_document(copy_path)
    recorded = (copy.get("_source") or {}).get("fields_sha256")
    actual_copy = fields_sha256(copy)
    actual_source = fields_sha256(source)
    raw = Path(source_path).read_bytes()
    same = recorded == actual_copy == actual_source
    message = (
        f"copy fields_sha256={actual_copy} recorded={recorded} "
        f"source fields_sha256={actual_source} source file sha256={hashlib.sha256(raw).hexdigest()} "
        f"(recorded {(copy.get('_source') or {}).get('sha256')})"
    )
    return same, message


def sync_from(source_path, commit, read_at, copy_path=CATALOGUE_PATH):
    source = load_document(source_path)
    raw = Path(source_path).read_bytes()
    document = {
        "_source": {
            "repo": SOURCE_REPO,
            "path": SOURCE_PATH,
            "commit": commit,
            "generated_by": "natural_cta.trial_offer_catalogue",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "read_at": read_at,
            "fields_sha256": fields_sha256(source),
        },
        "note": (
            "Copy of the fields trial_offer_gate.py reads from threads-autopilot "
            "trial_offer_phrases.json (locales keep only bases). Do not edit by hand: "
            "rewrite with trial_offer_gate.py --sync-from and check with --check-source."
        ),
        **copied_fields(source),
    }
    Path(copy_path).write_text(
        json.dumps(document, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    return document


def main(argv=None):
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check-source", metavar="SOURCE_JSON")
    group.add_argument("--sync-from", metavar="SOURCE_JSON")
    parser.add_argument("--commit", help="threads-autopilot commit of SOURCE_JSON (with --sync-from)")
    parser.add_argument("--read-at", help="date read, YYYY-MM-DD (with --sync-from)")
    args = parser.parse_args(argv)
    if args.check_source:
        same, message = check_source(args.check_source)
        print(("same: " if same else "DIFFERENT: ") + message)
        return 0 if same else 1
    if not args.commit or not args.read_at:
        parser.error("--sync-from needs --commit and --read-at")
    document = sync_from(args.sync_from, args.commit, args.read_at)
    print(f"wrote {CATALOGUE_PATH.name}: fields_sha256={document['_source']['fields_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
