"""Wykrywanie wypowiadanych danych osobowych (rozdział 7.8): reguły + spaCy NER (pl, en)."""
from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

log = logging.getLogger("anon.pii")

CATEGORIES = {
    "imie_nazwisko": "imię i nazwisko",
    "adres": "adres",
    "telefon": "telefon",
    "email": "e-mail",
    "pesel_dokument": "PESEL / dokument",
    "rejestracja": "numer rejestracyjny",
    "rachunek": "rachunek bankowy",
    "data_urodzenia": "data urodzenia",
}


@dataclass
class Hit:
    words: list[int]
    category: str
    review: bool = False


def norm(tok: str) -> str:
    return tok.strip().strip(".,;:!?\"'()[]«»„”“…").lower()


# ------------------------------------------------------------------ liczby słownie

PL_UNITS = {"zero": 0, "jeden": 1, "jedna": 1, "jedno": 1, "dwa": 2, "dwie": 2, "trzy": 3, "cztery": 4,
            "pięć": 5, "sześć": 6, "siedem": 7, "osiem": 8, "dziewięć": 9}
PL_TEENS = {"dziesięć": 10, "jedenaście": 11, "dwanaście": 12, "trzynaście": 13, "czternaście": 14,
            "piętnaście": 15, "szesnaście": 16, "siedemnaście": 17, "osiemnaście": 18, "dziewiętnaście": 19}
PL_TENS = {"dwadzieścia": 20, "trzydzieści": 30, "czterdzieści": 40, "pięćdziesiąt": 50, "sześćdziesiąt": 60,
           "siedemdziesiąt": 70, "osiemdziesiąt": 80, "dziewięćdziesiąt": 90}
PL_HUNDREDS = {"sto": 100, "dwieście": 200, "trzysta": 300, "czterysta": 400, "pięćset": 500, "sześćset": 600,
               "siedemset": 700, "osiemset": 800, "dziewięćset": 900}
EN_UNITS = {"zero": 0, "oh": 0, "o": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9}
EN_TEENS = {"ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
            "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
           "ninety": 90}
UNITS = {**PL_UNITS, **EN_UNITS}
TEENS = {**PL_TEENS, **EN_TEENS}
TENS = {**PL_TENS, **EN_TENS}
NUMBER_WORDS = set(UNITS) | set(TEENS) | set(TENS) | set(PL_HUNDREDS) | {"hundred", "double", "triple"}


def is_numberish(tok: str) -> bool:
    t = norm(tok)
    if not t:
        return False
    if re.fullmatch(r"[\-–+]?\d[\d\-–/ ]*", t):
        return True
    return t in NUMBER_WORDS and t not in ("o",)


def spoken_digits(tokens: list[str]) -> str:
    """Zamienia ciąg słów/cyfr na ciąg cyfr grupami, np. „sześćset dwanaście trzysta” → 612300."""
    out: list[str] = []
    h = td = ud = None
    last = None  # rząd ostatniego składnika: 3 setki, 2 dziesiątki, 1 jedności
    rep = 1

    def flush():
        nonlocal h, td, ud, last
        if h is not None:
            out.append(f"{h}{td or 0}{ud or 0}")
        elif td is not None:
            out.append(f"{td}{ud or 0}")
        elif ud is not None:
            out.append(str(ud))
        h = td = ud = last = None

    for tok in tokens:
        t = norm(tok)
        if re.fullmatch(r"[\d\-–/ ]+", t) and re.search(r"\d", t):
            flush()
            out.append(re.sub(r"\D", "", t))
        elif t in ("double", "triple"):
            rep = 2 if t == "double" else 3
        elif t == "hundred":
            if ud is not None and h is None and td is None:
                h, ud, last = ud, None, 3
            else:
                flush()
                h, last = 1, 3
        elif t in PL_HUNDREDS:
            flush()
            h, last = PL_HUNDREDS[t] // 100, 3
        elif t in TENS:
            if last is not None and last <= 2:
                flush()
            td, last = TENS[t] // 10, 2
        elif t in TEENS:
            if last is not None and last <= 2:
                flush()
            td, ud, last = 1, TEENS[t] % 10, 1
        elif t in UNITS:
            if last is not None and last <= 1:
                flush()
            ud, last = UNITS[t], 1
            if rep > 1:
                flush()
                out.append(str(UNITS[t]) * (rep - 1))
                rep = 1
        else:
            flush()
    flush()
    return "".join(out)


def pesel_valid(d: str) -> bool:
    if len(d) != 11 or not d.isdigit():
        return False
    w = [1, 3, 7, 9, 1, 3, 7, 9, 1, 3]
    s = sum(int(d[i]) * w[i] for i in range(10))
    return (10 - s % 10) % 10 == int(d[10])


# ------------------------------------------------------------------ słowniki

CONTEXT_PHONE = ("telefon", "tel", "komórk", "numer", "dzwoń", "zadzwo", "phone", "call", "mobile", "number")
CONTEXT_PESEL = ("pesel", "dowod", "dowód", "paszport", "legitymac", "id", "passport", "document", "dokument",
                 "seria", "serial")
CONTEXT_PLATE = ("rejestrac", "tablic", "plate", "registration", "numery", "auto", "samoch", "car")
CONTEXT_ACCOUNT = ("konto", "konta", "rachun", "iban", "account", "przelew")
CONTEXT_BIRTH = ("urodzi", "urodzo", "urodzen", "born", "birth", "birthday")
ADDRESS_KEYS = ("ulica", "ulicy", "ulicę", "ul", "aleja", "alei", "aleję", "al", "plac", "placu", "osiedle",
                "osiedlu", "os", "street", "avenue", "road", "lane", "st", "ave", "rd", "boulevard", "blvd")
LIVE_KEYS = ("mieszkam", "mieszka", "mieszkał", "zamieszkał", "zamieszkały", "zamieszkała", "adres", "live",
             "lives", "living", "address")
TITLE_KEYS = ("pan", "pani", "pana", "panu", "panem", "panią", "państwo", "mr", "mrs", "ms", "miss", "dr",
              "doktor", "profesor", "prof", "inspektor", "sir", "madam")
MONTHS = ("stycz", "lut", "marc", "marzec", "kwie", "maj", "czerw", "lip", "sierp", "wrze", "październik",
          "paździer", "listopad", "grud", "january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december")
ORDINAL_STEMS = ("pierwsz", "drug", "trzeci", "czwart", "piąt", "szóst", "siódm", "ósm", "dziewiąt", "dziesiąt",
                 "jedenast", "dwunast", "trzynast", "czternast", "piętnast", "szesnast", "siedemnast",
                 "osiemnast", "dziewiętnast", "dwudziest", "trzydziest", "czterdziest", "pięćdziesiąt",
                 "sześćdziesiąt", "siedemdziesiąt", "osiemdziesiąt", "dziewięćdziesiąt", "tysiąc", "tysięczn",
                 "dwutysięczn", "dziewięćset", "dziewięćsetn", "first", "second", "third", "fourth", "fifth",
                 "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh", "twelfth", "thirteenth",
                 "twentieth", "thirtieth", "thousand", "nineteen")
DATE_FILLERS = ("się", "w", "dnia", "roku", "r", "of", "the", "on", "in", "year", "dzień", "rok", "a", "and")
LETTER_NAMES = {"a", "be", "ce", "de", "e", "ef", "gie", "ha", "i", "jot", "ka", "el", "em", "en", "o", "pe",
                "ku", "er", "es", "te", "u", "wu", "fał", "iks", "igrek", "zet", "bi", "si", "di", "dżi", "ej",
                "kej", "ar", "ti", "ju", "wi", "dablju", "eks", "łaj", "zi", "zed"}
SURNAME_SUFFIX = re.compile(r"^[A-ZŁŚŻŹĆŃÓĘĄ][a-ząćęłńóśźż]+(ski|ska|skiego|skiej|ckiego|ckiej|cki|cka|dzki|dzka|"
                            r"wicz|wicza|owicz|czyk|czyka|iak|iaka|ek|ka|ńczak|niak|uk|chuk|son|sen|man)$")
NOT_SURNAMES = {"polska", "polski", "polskiego", "warszawska", "krakowska", "europejska", "ameryka", "afryka",
                "praska", "rzeka", "matka", "córka", "wnuczka", "babka", "ulica", "taka", "jaka", "która"}

POLISH_FIRST_NAMES = set("""
adam adrian agata agnieszka aleksander aleksandra alicja amelia andrzej aneta angelika anna antoni antonina
arkadiusz artur barbara bartłomiej bartosz beata bogdan bogusław bożena cezary czesław damian daniel danuta
dariusz dawid dominik dominika dorota edward elżbieta emilia ewa ewelina filip franciszek gabriela grażyna
grzegorz halina hanna helena henryk hubert igor ilona irena iwona izabela jacek jadwiga jakub jan janina
janusz jarosław jerzy joanna jolanta józef julia julian justyna kacper kamil kamila karol karolina katarzyna
kazimierz kinga klaudia konrad krystyna krzysztof leszek lucyna łucja łukasz maciej magdalena maja malwina
małgorzata marcin marek maria marian mariusz marta martyna marzena mateusz michał mieczysław mikołaj milena
miłosz mirosław monika natalia nikola norbert oliwia oskar patryk paulina paweł piotr przemysław radosław
rafał renata robert roman ryszard sebastian stanisław stefan sylwia szymon tadeusz teresa tomasz urszula
wanda weronika wiesław wiktor wiktoria witold władysław włodzimierz wojciech zbigniew zdzisław zofia zuzanna
zygmunt jana janem janowi anny annie annę piotra piotrem marka markiem tomka tomkiem kasia kasi basia ola
kuba bartek wojtek michała pawła pawłem krzyśka krzysztofa adama adamem ewy ewą marii marią
john james robert michael william david richard joseph thomas charles mary patricia jennifer linda elizabeth
barbara susan jessica sarah karen emma olivia sophia liam noah oliver george harry jack peter paul mark
""".split())


@lru_cache(maxsize=2)
def _spacy(lang: str):
    try:
        import spacy
        name = {"pl": "pl_core_news_sm", "en": "en_core_web_sm"}[lang]
        return spacy.load(name, disable=["lemmatizer", "parser"])
    except Exception as e:
        log.warning("Model spaCy dla %s niedostępny (%s) – tylko reguły i słowniki.", lang, e)
        return None


# ------------------------------------------------------------------ detekcja

def _numeric_runs(words: list[dict]) -> list[list[int]]:
    runs, cur = [], []
    for i, w in enumerate(words):
        t = norm(w["text"])
        if is_numberish(w["text"]) or (cur and t in ("i", "and", "-", "–")) or (cur and t in ("double", "triple")):
            cur.append(i)
        else:
            if cur:
                runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    # nie kończymy ciągu spójnikiem
    return [[i for i in r if is_numberish(words[i]["text"]) or norm(words[i]["text"]) in ("double", "triple")]
            for r in runs]


def _context(words: list[dict], idx: list[int], keys: tuple, before: int = 8, after: int = 2) -> bool:
    lo, hi = max(idx[0] - before, 0), min(idx[-1] + after + 1, len(words))
    for j in range(lo, hi):
        t = norm(words[j]["text"])
        if any(t.startswith(k) for k in keys):
            return True
    return False


def _rule_numbers(words: list[dict], hits: list[Hit]) -> None:
    for run in _numeric_runs(words):
        if not run:
            continue
        digits = spoken_digits([words[i]["text"] for i in run])
        n = len(digits)
        if n == 0:
            continue
        if n == 11 and (pesel_valid(digits) or _context(words, run, CONTEXT_PESEL)):
            hits.append(Hit(run, "pesel_dokument"))
        elif n in (26, 28) or (n >= 20 and _context(words, run, CONTEXT_ACCOUNT)):
            hits.append(Hit(run, "rachunek"))
        elif n == 9 or (n == 11 and digits.startswith("48")) or (n >= 7 and _context(words, run, CONTEXT_PHONE)):
            hits.append(Hit(run, "telefon"))
        elif n >= 6 and _context(words, run, CONTEXT_PESEL):
            hits.append(Hit(run, "pesel_dokument"))
        elif n >= 7:
            # długi ciąg cyfr bez kontekstu – wyciszamy i oznaczamy do przeglądu
            hits.append(Hit(run, "telefon", review=True))


AT_WORDS = ("małpa", "małpą", "małpę", "maupa", "malpa", "at")
EMAIL_JOINERS = ("kropka", "dot", "podkreślnik", "underscore", "myślnik", "dash", "minus", "hyphen")


def _is_at(tok: str) -> bool:
    t = norm(tok)
    # Whisper często skleja „małpa” z poprzednim słowem lub zapisuje ją fonetycznie („kowalskimaupa”)
    return "@" in tok or t in AT_WORDS or bool(re.search(r"\w(małp|maup|malp)[aąę]$", t))


def _rule_email(words: list[dict], hits: list[Hit]) -> None:
    n = len(words)

    def raw(j: int) -> str:
        return words[j]["text"].strip().rstrip(",;:!?")

    for i in range(n):
        if not _is_at(words[i]["text"]):
            continue
        t = norm(words[i]["text"])
        literal = "@" in words[i]["text"]
        standalone = t in AT_WORDS
        idx, dotted = [i], literal and "." in words[i]["text"]
        # domena: „gmail kropka com”, „.gmail .com”
        j, first = i + 1, True
        while j < n:
            tj, rj = norm(words[j]["text"]), raw(j)
            if tj in EMAIL_JOINERS and j + 1 < n:
                idx += [j, j + 1]
                j += 2
                dotted = True
            elif rj.startswith("."):
                idx.append(j)
                j += 1
                dotted = True
            elif first and not literal:
                idx.append(j)
                dotted = dotted or bool(re.search(r"\w\.\w", rj))
                j += 1
            else:
                break
            first = False
        if t == "at" and not dotted:
            continue  # angielskie „at” bez domeny to zwykły przyimek
        # nazwa użytkownika: „jan kropka kowalski”, „jan .kowalski”
        k = i
        while k > 0:
            prev = norm(words[k - 1]["text"])
            if raw(k).startswith(".") or (k == i and standalone):
                idx.append(k - 1)
                k -= 1
            elif prev in EMAIL_JOINERS and k >= 2:
                idx += [k - 1, k - 2]
                k -= 2
            else:
                break
        hits.append(Hit(sorted(set(idx)), "email"))


def _rule_plates(words: list[dict], hits: list[Hit]) -> None:
    plate_re = re.compile(r"^[A-Z]{1,3}[\s\-]?[0-9A-Z]{3,5}$")
    for i, w in enumerate(words):
        raw = w["text"].strip(".,;:!?")
        if plate_re.match(raw) and sum(c.isdigit() for c in raw) >= 2 and sum(c.isalpha() for c in raw) >= 1:
            hits.append(Hit([i], "rejestracja"))
    i = 0
    while i < len(words):
        j = i
        letters = []
        while j < len(words):
            raw = words[j]["text"].strip(".,;:!?")
            t = norm(raw)
            if (len(raw) == 1 and raw.isalpha()) or (re.fullmatch(r"[A-Z]{2,3}", raw)) or t in LETTER_NAMES:
                letters.append(j); j += 1
            else:
                break
        nums = []
        k = j
        while k < len(words) and (is_numberish(words[k]["text"]) or
                                  (len(words[k]["text"].strip(".,")) == 1 and words[k]["text"].strip(".,").isalpha())):
            nums.append(k); k += 1
        digit_count = len(spoken_digits([words[x]["text"] for x in nums if is_numberish(words[x]["text"])]))
        strong = len(letters) >= 2 and 3 <= digit_count <= 6
        ctx = letters and digit_count >= 3 and _context(words, letters, CONTEXT_PLATE)
        if letters and (strong or ctx):
            only_conj = all(norm(words[x]["text"]) in ("i", "a", "o", "u", "w", "z") for x in letters)
            if not only_conj or ctx:
                hits.append(Hit(letters + nums, "rejestracja"))
                i = k
                continue
        i = max(j, i + 1)


def _rule_birth(words: list[dict], hits: list[Hit]) -> None:
    for i, w in enumerate(words):
        t = norm(w["text"])
        if not any(t.startswith(k) for k in CONTEXT_BIRTH):
            continue
        idx, j, gap = [], i + 1, 0
        while j < len(words) and len(idx) < 12:
            tt = norm(words[j]["text"])
            dateish = (is_numberish(words[j]["text"]) or any(tt.startswith(m) for m in MONTHS)
                       or any(tt.startswith(s) for s in ORDINAL_STEMS) or re.fullmatch(r"\d{1,4}(st|nd|rd|th)?", tt))
            if dateish:
                idx.append(j); gap = 0
            elif tt in DATE_FILLERS and gap < 2:
                gap += 1
                if idx:
                    idx.append(j)
            else:
                break
            j += 1
        while idx and norm(words[idx[-1]]["text"]) in DATE_FILLERS:
            idx.pop()
        if idx:
            hits.append(Hit(idx, "data_urodzenia"))


def _rule_address(words: list[dict], hits: list[Hit]) -> None:
    for i, w in enumerate(words):
        t = norm(w["text"])
        if t in ADDRESS_KEYS or (t in LIVE_KEYS):
            idx, j = [], i + 1
            seen_num = False
            limit = 7 if t in LIVE_KEYS else 6
            while j < len(words) and j - i <= limit:
                prev = words[j - 1]["text"].strip()
                if prev.endswith((".", "!", "?")) and not re.fullmatch(r"(ul|al|os|pl|nr)\.", prev.lower()):
                    break  # koniec zdania
                tok = words[j]["text"]
                tt = norm(tok)
                if is_numberish(tok) or re.fullmatch(r"\d+[a-z]?(/\d+)?", tt):
                    idx.append(j); seen_num = True
                elif tt in ("m", "mieszkania", "lokal", "lokalu", "flat", "apartment", "apt", "przez", "na", "przy",
                            "w", "at", "on", "ulicy", "ulica", "ul") or tok[:1].isupper():
                    if seen_num and tt not in ("m", "mieszkania", "lokal", "lokalu", "flat", "apartment", "apt",
                                               "przez") and not is_numberish(tok):
                        break
                    if tt not in ("na", "przy", "w", "at", "on"):
                        idx.append(j)
                else:
                    break
                j += 1
            if seen_num and idx:
                hits.append(Hit(idx, "adres"))
            elif t in ADDRESS_KEYS and idx:
                hits.append(Hit(idx, "adres", review=True))
    # „123 Main Street”
    for i in range(len(words) - 2):
        if re.fullmatch(r"\d+", norm(words[i]["text"])) and words[i + 1]["text"][:1].isupper() and \
                norm(words[i + 2]["text"]) in ADDRESS_KEYS:
            hits.append(Hit([i, i + 1, i + 2], "adres"))


def _rule_names(words: list[dict], hits: list[Hit]) -> None:
    n = len(words)
    for i, w in enumerate(words):
        raw = w["text"].strip(".,;:!?\"'")
        t = raw.lower()
        if t in TITLE_KEYS and i + 1 < n and words[i + 1]["text"][:1].isupper():
            idx = [i + 1]
            if i + 2 < n and words[i + 2]["text"][:1].isupper():
                idx.append(i + 2)
            hits.append(Hit(idx, "imie_nazwisko"))
        elif t in POLISH_FIRST_NAMES and raw[:1].isupper():
            idx = [i]
            if i + 1 < n and words[i + 1]["text"][:1].isupper() and norm(words[i + 1]["text"]) not in TITLE_KEYS:
                idx.append(i + 1)
            hits.append(Hit(idx, "imie_nazwisko", review=len(idx) == 1))
        elif SURNAME_SUFFIX.match(raw) and t not in NOT_SURNAMES and i > 0 and \
                not words[i - 1]["text"].rstrip().endswith((".", "?", "!")):
            if re.search(r"(ski|ska|cki|cka|dzki|dzka|wicz|czyk)", t):
                hits.append(Hit([i], "imie_nazwisko", review=True))


def _ner(words: list[dict], hits: list[Hit]) -> None:
    """NER per język: imiona i nazwiska oraz nazwy ulic (placeName z numerem)."""
    for lang, label in (("pl", ("persName",)), ("en", ("PERSON",))):
        idxs = [i for i, w in enumerate(words) if w.get("lang", "pl") == lang]
        if not idxs:
            continue
        nlp = _spacy(lang)
        if nlp is None:
            continue
        # fragmenty ciągłe (łączymy słowa w tekst, pamiętając przesunięcia znaków)
        chunks, cur = [], [idxs[0]]
        for a, b in zip(idxs, idxs[1:]):
            if b == a + 1 and len(cur) < 400:
                cur.append(b)
            else:
                chunks.append(cur); cur = [b]
        chunks.append(cur)
        for chunk in chunks:
            text, spans = "", []
            for i in chunk:
                tok = words[i]["text"].strip()
                start = len(text) + (1 if text else 0)
                text = f"{text} {tok}" if text else tok
                spans.append((start, start + len(tok), i))
            doc = nlp(text)
            for ent in doc.ents:
                if ent.label_ not in label:
                    continue
                covered = [i for s, e, i in spans if s < ent.end_char and e > ent.start_char]
                if covered:
                    hits.append(Hit(covered, "imie_nazwisko"))


def detect(words: list[dict], enabled: dict[str, bool]) -> list[Hit]:
    hits: list[Hit] = []
    for rule in (_rule_numbers, _rule_email, _rule_plates, _rule_birth, _rule_address, _rule_names, _ner):
        try:
            rule(words, hits)
        except Exception as e:  # reguła nie może przerwać przetwarzania
            log.exception("Reguła %s: %s", rule.__name__, e)
    return [h for h in hits if enabled.get(h.category, True)]


def mute_entries(words: list[dict], hits: list[Hit]) -> list[dict]:
    """Jedno wyciszenie na słowo (statystyka „usunięte słowa”). Przy konflikcie: pewniejsza kategoria."""
    by_word: dict[int, Hit] = {}
    for h in hits:
        for i in h.words:
            if i not in by_word or (by_word[i].review and not h.review):
                by_word[i] = h
    entries = []
    for i in sorted(by_word):
        w, h = words[i], by_word[i]
        entries.append({"w": i, "start": round(w["start"], 3), "end": round(w["end"], 3), "text": w["text"],
                        "category": h.category, "speaker": w.get("speaker"), "state": "muted", "source": "auto",
                        "review": h.review})
    return entries


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
