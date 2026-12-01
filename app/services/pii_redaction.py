"""Minimize personal data in text sent to external AI services."""

import re


_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Explicit self-identification or name fields.
    re.compile(
        r"(?:(?:제|저의)\s*)?(?:이름|성명)\s*(?:은|는|이|가|[:：])\s*"
        r"(?P<name>[가-힣]{2,4})(?=$|[\s,.;!?]|입니다|이에요|예요|라고|이고|은|는|이|가|님|씨)"
    ),
    re.compile(
        r"(?:저는|제가|저)\s+(?P<name>[가-힣]{2,4})"
        r"(?=님|씨|입니다|이에요|예요|이고|은|는|이|가|께서|에게|을|를)"
    ),
    # A role followed by a clearly labeled name.
    re.compile(
        r"(?:피보험자|계약자|가입자|청구인|신청인|환자|동행자|배우자|자녀|보호자)"
        r"\s*(?:이름|성명)\s*(?:은|는|이|가|[:：])\s*(?P<name>[가-힣]{2,4})"
    ),
    # Honorifics are a high-confidence signal for a person name.
    re.compile(r"(?P<name>[가-힣]{2,4})\s*(?:님|씨)(?![가-힣])"),
    # English self-identification and labeled identity fields.
    re.compile(r"(?i)(?:my name is|i am|i'm)\s+(?P<name>[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b"),
    re.compile(r"(?i)(?:insured|policyholder|patient)\s+name\s*[:=]\s*(?P<name>[A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b"),
)

_LABELED_VALUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Addresses and lodging locations. Keep the field label and remove its value.
    (
        re.compile(
            r"(?i)(?P<label>(?:자택|집|주거지|거주지|숙소|호텔)?\s*(?:주소|address))"
            r"\s*(?:는|가|은|:|：|=)\s*(?P<value>[^\n,.;!?]{4,100})"
        ),
        "[주소]",
    ),
    # Ticket, booking, and medical record identifiers.
    (
        re.compile(
            r"(?i)(?P<label>(?:항공권|탑승권|티켓|예약|booking|ticket|PNR|환자|진료|의무기록|차트)"
            r"\s*(?:번호|코드|ID|no\.?))\s*[:：#=]?\s*"
            r"(?P<value>[A-Z0-9][A-Z0-9-]{2,31})"
        ),
        "[식별번호]",
    ),
    # Explicit clinical record details. General treatment facts remain available.
    (
        re.compile(
            r"(?P<label>진단명|병명|질병명|증상|병원명|의료기관명|진료기록|의무기록|처방전)"
            r"\s*(?:은|는|이|가|[:：=])\s*(?P<value>[^\n,.;!?]{2,100})"
        ),
        "[의료정보]",
    ),
)

_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Korean resident registration numbers (with or without the hyphen).
    re.compile(r"(?<!\d)\d{6}[- ]?[1-4]\d{6}(?!\d)"),
    # Email addresses.
    # Allow a sentence-ending period after the address, but do not accept a
    # partial address when another domain label follows (e.g. .com.example).
    re.compile(
        r"(?i)(?<![\w.+-])[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}(?![\w-]|\.[A-Z0-9])"
    ),
    # Korean mobile numbers, including the +82 country prefix.
    re.compile(r"(?<!\d)(?:\+?82[-. ]?)?0?(?:10|11|16|17|18|19)[-. ]?\d{3,4}[-. ]?\d{4}(?!\d)"),
    # Other Korean landline/fax numbers.
    re.compile(r"(?<!\d)0(?:2|3[1-3]|4[1-4]|5[1-5]|6[1-4]|70)[-. ]?\d{3,4}[-. ]?\d{4}(?!\d)"),
    # Labeled policy, contract, account, passport, card, and registration numbers.
    re.compile(
        r"(?i)(?:보험\s*)?(?:증권|계약|계좌|통장|여권|카드|주민등록|외국인등록|등록)\s*번호"
        r"\s*[:：#]?\s*(?:[A-Z0-9][A-Z0-9-]{3,31}|\d[\d -]{2,30}\d)"
    ),
    # Reservation and boarding identifiers without spaces in the field label.
    re.compile(
        r"(?i)(?:예약|항공권|탑승권|티켓|booking|ticket|PNR)\s*"
        r"(?:번호|코드|ID|no\.?)\s*[:：#=]?\s*[A-Z0-9][A-Z0-9-]{2,31}"
    ),
    # A full Korean street address, when the address is written without a label.
    re.compile(
        r"(?<![가-힣])(?:서울|부산|대구|인천|광주|대전|울산|세종|제주|"
        r"[가-힣]{2,8}(?:특별시|광역시|특별자치시|특별자치도|도))\s+"
        r"[가-힣0-9]{1,10}(?:구|군|시)\s+[가-힣0-9]{2,24}(?:로|길)\s*"
        r"\d{1,5}(?:-\d{1,5})?(?:\s*\d{1,4}(?:동|층|호))?"
    ),
    # GPS coordinates identify a precise location.
    re.compile(r"(?<!\d)-?\d{1,2}\.\d{4,}\s*[,/]\s*-?\d{1,3}\.\d{4,}(?!\d)"),
    # Long digit-only identifiers, including account/card/policy numbers.
    re.compile(r"(?<!\d)(?:\d[ -]?){9,18}\d(?!\d)"),
    # Birth dates when explicitly identified as such.
    re.compile(
        r"(?:생년월일|생일|출생일)\s*[:：]?\s*"
        r"(?:19|20)\d{2}[./년 -]\s?\d{1,2}[./월 -]\s?\d{1,2}일?"
    ),
)


def _redact_names(text: str) -> str:
    """Replace names identifiable from explicit name context with stable labels.

    This intentionally avoids guessing from every Korean proper noun, which
    would corrupt ordinary terms. Backend-side masking remains useful for names
    supplied as structured profile data or written without identifying context.
    """
    name_positions: list[tuple[int, str]] = []
    for pattern in _NAME_PATTERNS:
        for match in pattern.finditer(text):
            name = match.group("name").strip()
            if name:
                name_positions.append((match.start("name"), name))

    names: list[str] = []
    for _, name in sorted(name_positions):
        if name not in names:
            names.append(name)

    redacted = text
    for index, name in enumerate(names, start=1):
        redacted = re.sub(re.escape(name), f"[인물{index}]", redacted)
    return redacted


def redact_pii(text: str) -> str:
    """Redact identifiers and explicitly identifiable person/health details."""
    redacted = _redact_names(text)
    for pattern, replacement in _LABELED_VALUE_PATTERNS:
        redacted = pattern.sub(lambda match: f"{match.group('label')} {replacement}", redacted)
    for pattern in _PATTERNS:
        redacted = pattern.sub("[개인정보]", redacted)
    return redacted

