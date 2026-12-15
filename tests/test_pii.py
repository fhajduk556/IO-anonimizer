from app.engine import pii

ALL = {k: True for k in ("imie_nazwisko", "adres", "telefon", "email", "pesel_dokument", "rejestracja",
                         "rachunek", "data_urodzenia")}


def words(text: str) -> list[dict]:
    return [{"text": w, "start": i * 0.4, "end": i * 0.4 + 0.35, "prob": 0.95} for i, w in enumerate(text.split())]


def cats(text: str) -> dict[str, list[str]]:
    ws = words(text)
    out: dict[str, list[str]] = {}
    for h in pii.detect(ws, ALL):
        out.setdefault(h.category, []).append(" ".join(ws[i]["text"] for i in h.words))
    return out


def test_spoken_digits_pl():
    assert pii.spoken_digits("sześćset dwanaście trzysta".split()) == "612300"
    assert pii.spoken_digits("sześćset dwanaście trzysta czterdzieści pięć sześćset siedemdziesiąt osiem".split()) == "612345678"
    assert pii.spoken_digits("dziewięć osiem siedem".split()) == "987"
    assert pii.spoken_digits(["600", "123", "456"]) == "600123456"


def test_spoken_digits_en():
    assert pii.spoken_digits("double seven one two".split()) == "7712"
    assert pii.spoken_digits("five hundred twelve".split()) == "512"


def test_pesel_checksum():
    assert pii.pesel_valid("44051401359")
    assert not pii.pesel_valid("44051401358")


def test_phone_spoken():
    c = cats("mój numer telefonu to sześćset dwanaście trzysta czterdzieści pięć sześćset siedemdziesiąt osiem dziękuję")
    assert "telefon" in c
    assert "dziękuję" not in c["telefon"][0]


def test_pesel_digits():
    c = cats("PESEL 44051401359 proszę zapisać")
    assert "pesel_dokument" in c


def test_email_spoken():
    c = cats("napisz na jan kropka kowalski małpa gmail kropka com wieczorem")
    assert "email" in c
    joined = c["email"][0]
    assert "kowalski" in joined and "gmail" in joined and "wieczorem" not in joined


def test_email_literal():
    assert "email" in cats("adres jan.kowalski@example.com i tyle")


def test_address():
    c = cats("mieszkam na ulicy Długiej czternaście w Gdańsku")
    assert "adres" in c


def test_name_with_title():
    c = cats("rozmawiałem z panem Kowalskim wczoraj")
    assert "imie_nazwisko" in c


def test_disabled_category():
    ws = words("mój numer telefonu to sześćset dwanaście trzysta czterdzieści pięć sześćset siedemdziesiąt osiem")
    enabled = dict(ALL, telefon=False)
    assert not [h for h in pii.detect(ws, enabled) if h.category == "telefon"]


WHISPER_PL = ("Dzień dobry, nazywam się Jan Kowalski. Mieszkam na ulicy Długiej 14 w Gdańsku. Mój numer telefonu "
              "to 612 -345 -678. Proszę pisać na adres jan .kowalskimaupa .gmail .com. Mój PESEL to 4405 -1401 -359. "
              "Dzisiaj rozmawiamy o sytuacji na budowie.")


def test_whisper_style_output():
    c = cats(WHISPER_PL)
    assert "Kowalski." in " ".join(c.get("imie_nazwisko", []))
    assert c.get("telefon") and "-678." in c["telefon"][0] and "612" in c["telefon"][0]
    assert c.get("pesel_dokument") and "-359." in c["pesel_dokument"][0]
    assert c.get("email") and all(x in c["email"][0] for x in ("jan", ".kowalskimaupa", ".gmail", ".com."))
    assert "Długiej" in " ".join(c.get("adres", []))
    muted = " ".join(sum(c.values(), []))
    assert "budowie" not in muted and "Dzisiaj" not in muted


def test_whisper_english():
    c = cats("Hello, my name is Sarah Johnson and my phone number is 555 -123 -4567. I live at 12 Baker Street. "
             "Thank you for having me.")
    assert "Johnson" in " ".join(c.get("imie_nazwisko", []))
    assert c.get("telefon")
    assert "Baker" in " ".join(c.get("adres", []))


def test_no_false_positive_plain_sentence():
    assert cats("dzisiaj jest bardzo ładna pogoda nad morzem") == {}
