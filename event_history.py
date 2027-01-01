"""Source-evidence event dedup, independent of the 72-hour article cache.

No model calls or dependencies. A changed model label/publication time is not a
new event. Only concrete source-text stages, amounts or event dates can reopen a
known event. Histories describe delivered cards, separately for self/full mail.
"""
from datetime import datetime, timedelta, timezone
import re
from decimal import Decimal
from difflib import SequenceMatcher
import unicodedata

HISTORY_KEY = "_event_history"
RETENTION_DAYS = 180
MAX_RECORDS = 2000
MAX_FACTS = 80
KST = timezone(timedelta(hours=9))


def _compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


# Related listing-risk labels often drift between runs. Other risk families stay
# separate, so a known listing case does not silence a new fraud/default story.
_FAMILIES = {
    "listing": r"상장폐지|상폐|거래정지|매매거래정지|감사의견|의견거절|정리매매|가처분|효력정지|집행정지|이의신청|항고",
    "insolvency": r"파산|회생|법정관리|워크아웃|청산절차|부도|디폴트",
    "sanction": r"과징금|과태료|제재|검찰고발|직무정지|영업정지",
    "crime": r"횡령|배임|기소|구속|압수수색|수사착수",
    "liquidity": r"미상환|미지급|연체|상환불능|지급불능|차환실패|유동성|자금난|주식매수청구권",
    "credit": r"신용등급|등급강등",
    "operations": r"영업중단|공장가동중단|생산중단|대규모리콜|중대재해",
}

# Stage patterns express an action/outcome, not a background noun such as
# '가처분 계류' or '2년 연속 감사의견 거절로 상폐 문턱에 선'.
_COURT = (r"(?:법원|대법원|(?:서울|수원|대전|대구|부산|광주|울산|인천|춘천|청주|전주|창원|제주|의정부)"
          r"(?:중앙|동부|서부|남부|북부)?(?:지방법원|고등법원|회생법원|지법|고법))")
_OPENING_REQUEST = r"(?:결정)?[를을]?(?:" + _COURT + r"에)?(?:신청|요청)"
_STAGES = [
    ("listing", "가처분기각", r"(?:가처분|효력정지|집행정지|이의신청|항고).{0,18}?(?:기각|각하)"),
    ("listing", "가처분신청", r"(?:가처분|효력정지|집행정지).{0,10}?신청"),
    ("listing", "상장폐지결정", r"(?:상장폐지|상폐).{0,5}?(?:결정|확정|효력발생)"),
    ("listing", "상장폐지사유", r"(?:상장폐지|상폐)(?:기준|사유).{0,8}?(?:해당|발생|통보)"),
    ("listing", "정리매매개시", r"정리매매.{0,6}?(?:개시|재개|돌입|시작|첫날)"),
    ("listing", "거래정지", r"(?:매매)?거래정지(?:결정|통보|시행|돌입|조치)?"),
    ("listing", "감사의견거절", r"(?:감사의견|의견)[\"'‘’“”]*(?:거절|부적정)"),
    ("insolvency", "파산선고", r"파산선고|부도(?:처리|발생|확정)|디폴트(?:발생|선언)"),
    ("insolvency", "회생신청", r"(?:기업)?회생(?:절차)?(?:개시" + _OPENING_REQUEST + r"|[를을]?(?:신청|요청))|법정관리신청"),
    ("insolvency", "회생개시", r"회생(?:절차)?.{0,5}?개시(?!" + _OPENING_REQUEST + r")"),
    ("insolvency", "회생기각", r"회생(?:절차)?(?:개시(?:결정)?)?[를을]?(?:(?:" + _COURT + r"에)?(?:신청|요청).{0,12}?)?(?:기각|각하)"),
    ("insolvency", "회생폐지", r"회생(?:절차)?.{0,5}?폐지(?!(?:결정)?[를을]?(?:신청|요청))"),
    ("insolvency", "회생인가", r"회생계획.{0,5}?인가|회생인가"),
    ("insolvency", "청산절차", r"청산(?:절차|신청)|폐업(?:결정|신고)"),
    ("insolvency", "워크아웃개시", r"워크아웃(?:개시|신청|확정)"),
    ("sanction", "과징금", r"과징금|추가제재|과태료"),
    ("sanction", "검찰고발", r"검찰고발|검찰에.{0,8}?고발"),
    ("sanction", "영업정지", r"(?:영업|직무)정지(?:처분|결정|명령)"),
    ("crime", "기소", r"검찰기소|구속기소|(?:횡령|배임).{0,12}?기소"),
    ("crime", "수사착수", r"수사착수|압수수색|구속영장(?:청구|발부)"),
    ("liquidity", "미상환", r"미상환|미지급|상환불능|지급불능|차환실패|이자연체"),
    ("liquidity", "지급의무확정", r"(?:주식매수청구권|상환|지급).{0,25}?(?:의무확정|청구확정|대금확정|지급명령)"),
    ("liquidity", "지급부담현실화", r"(?:주식매수청구권|지급|상환).{0,30}?(?:부담현실화|자금부족|유동성위기)"),
    ("liquidity", "자금부족확대", r"(?:자금부족|유동성부족|부족자금|손실|채무).{0,25}?(?:확대|증가|급증|발생)"),
    ("credit", "등급강등", r"(?:신용)?등급.{0,12}?(?:강등|하향)"),
    ("operations", "영업중단", r"영업중단|공장가동중단|생산중단|대규모리콜|중대재해"),
]
_BACKGROUND = re.compile(r"지난|작년|당시|앞서|기존|그동안|계류|상태|바있|받은바|"
                         r"\d+년연속|문턱|여파|이후|결정했던|신청했던|받았던")
_UNCERTAIN = re.compile(r"가능성|전망|우려|예상|여부|할까|될까|검토중|검토하고|추진중")
# Resolution polarity is local to the outcome. Dismissal of a delisting stay is
# adverse; dismissal of a creditor's bankruptcy petition is not the same event.
_RESOLVED_STAGES = {
    "가처분신청": r"(?:가처분|효력정지|집행정지).{0,12}?인용",
    "거래정지": r"거래정지해제|거래재개",
    "상장폐지결정": r"상장유지|상장폐지.{0,5}?(?:철회|취소)",
    "상장폐지사유": r"상장유지|상장폐지.{0,5}?(?:철회|취소)",
    "감사의견거절": r"거절.{0,4}?적정",
    "과징금": r"(?:과징금|제재).{0,10}?(?:취소|철회)",
}
_AMOUNT = re.compile(r"\d[\d,]*(?:\.\d+)?(?:조|억|만)(?:\d[\d,]*(?:\.\d+)?(?:억|만))*(?:원)?")
_DATE = re.compile(r"(?:20\d{2}년)?\d{1,2}월\d{1,2}일|20\d{2}[-./]\d{1,2}[-./]\d{1,2}")
_RELATIVE_DATE = re.compile(r"오늘|금일|어제|전날|그제|그저께|내일|모레|(?<!\d)\d+일전|(?:지난|오는)\d{1,2}일")
_OLD_PERIOD = re.compile(r"작년|지난해|지난달|전월|지난주")
_FUTURE_PERIOD = re.compile(r"내년|다음해|다음달|다음주")
_NON_EVENT_DATE = re.compile(r"납부기한|상환기한|변제기한|신청기한|마감일|예정|기준일|만기일?|효력발생일")


def _event_dates(src, now):
    """Source event dates, never article publication time or accounting year.

    A day-only report is fresh if any part of that day overlaps the collector's
    14-hour window. This deliberately permits yesterday's delayed morning news.
    """
    dates = []
    for match in _DATE.finditer(src):
        parts = [int(n) for n in re.findall(r"\d+", match.group())]
        before, after = src[max(0, match.start()-12):match.start()], src[match.end():match.end()+16]
        if (_NON_EVENT_DATE.search(before) or re.match(
                r"(?:을|를|이|가|은|는)?(?:납부기한|상환기한|변제기한|신청기한|마감일|예정|기준|만기|부터효력)|"
                r"까지(?:납부|상환|변제|신청|제출|지급)", after)):
            continue  # A deadline/reference date does not date the action.
        if len(parts) == 2:
            parts.insert(0, now.year)
            if re.search(r"작년|지난해", src[:match.start()]):
                parts[0] -= 1
            elif "지난" in src[:match.start()] and tuple(parts[1:]) > (now.month, now.day):
                parts[0] -= 1
        try:
            dates.append(datetime(*parts, tzinfo=KST).date())
        except ValueError:
            continue  # An invalid or ambiguous source date is not old evidence.
    for value in _RELATIVE_DATE.findall(src):
        if value.startswith(("지난", "오는")):
            day = int(re.search(r"\d+", value).group())
            try:
                date = now.date().replace(day=day)
                if value.startswith("지난") and date > now.date():
                    date = (now.replace(day=1) - timedelta(days=1)).date().replace(day=day)
                elif value.startswith("오는") and date < now.date():
                    date = (now.replace(day=28) + timedelta(days=4)).date().replace(day=day)
                dates.append(date)
            except ValueError:
                continue
        else:
            offset = {"오늘": 0, "금일": 0, "어제": 1, "전날": 1, "그제": 2, "그저께": 2,
                      "내일": -1, "모레": -2}.get(value)
            if offset is None:
                offset = int(re.search(r"\d+", value).group())
            dates.append((now - timedelta(days=offset)).date())
    old = bool(dates) and max(dates) < (now - timedelta(hours=14)).date()
    return sorted({d.isoformat() for d in dates}), old if dates else bool(_OLD_PERIOD.search(src))


def _amounts(src):
    values = set()
    units = {"조": 10**12, "억": 10**8, "만": 10**4}
    for amount in _AMOUNT.findall(src):
        total = sum(Decimal(number.replace(",", "")) * units[unit]
                    for number, unit in re.findall(r"(\d[\d,]*(?:\.\d+)?)(조|억|만)", amount))
        values.add(str(int(total)))
    return sorted(values)


def _identities(src):
    identities = set()
    for label, pattern in {
        "금융위": r"금융위원회|금융위", "금감원": r"금융감독원|금감원",
        "공정위": r"공정거래위원회|공정위", "증선위": r"증권선물위원회|증선위",
        "거래소": r"한국거래소|거래소", "국세청": r"국세청",
        "전단채": r"전단채|전자단기사채", "회사채": r"회사채",
        "CP": r"기업어음|CP", "CB": r"전환사채|CB",
        "주식매수청구권": r"주식매수청구권", "대여금": r"대여금",
        "추가": r"추가(?:제재|과징금|부과|부도|손실|회생|신청)",
    }.items():
        if re.search(pattern, src):
            identities.add(label)
    # Explicit accounting periods, including headline shorthand "2026년 감사".
    # Do not derive a fiscal year from pubDate or an ordinary YYYY년MM월 date.
    years = re.findall(r"(20\d{2})(?:사업연도|회계연도|년(?:도|반기|[1-4]분기|결산))", src)
    years += re.findall(r"(20\d{2})년(?:도)?(?:회계연도|사업연도|감사의견|감사보고서|의견)", src)
    identities.update("회계연도:" + year for year in years)
    identities.update(re.findall(r"20\d{2}년(?:(?:상|하)반기|[1-4]분기)", src))
    # Court abbreviations retain the jurisdiction and appeal level. Avoid a
    # greedy Hangul prefix, which can accidentally include the company name.
    for place, branch, kind in re.findall(
            r"(서울|수원|대전|대구|부산|광주|울산|인천|춘천|청주|전주|창원|제주|의정부)"
            r"(중앙|동부|서부|남부|북부)?(지방법원|고등법원|회생법원|지법|고법)", src):
        identities.add(place + branch + {"지법": "지방법원", "고법": "고등법원"}.get(kind, kind))
    identities.update(re.findall(r"대법원|헌법재판소|재항고|항고|항소|상고|[1-3]심|20\d{2}[가-힣]{1,3}\d{2,}", src))
    return sorted(identities)


def event_families(title, desc="", event_type=""):
    src = _compact(title + " " + desc)
    families = {key for key, pattern in _FAMILIES.items() if re.search(pattern, src)}
    # Fallback only when source does not identify a family; model labels never
    # replace a source-derived identity.
    if not families:
        families = {key for key, pattern in _FAMILIES.items() if re.search(pattern, _compact(event_type))}
    return families


def _event_clauses(text):
    # Numeric separators belong to amounts; other commas/ellipses can separate
    # an old stage from a new action. Subject-only fragments ("금융위,") belong
    # to the next action, including any date/background qualification.
    text = re.sub(r"(?<=\d),(?=\d)", "", text or "")
    for sentence in re.split(
            r"(?<!\d)[.!?。](?!\d)|;|이후|한편|반면|그러나|하지만|(?:지만|으며|면서)[,\s]", text):
        prefix = ""
        for clause in re.split(r"[,…]", sentence):
            src = _compact(clause)
            if not src:
                continue
            if not any(re.search(pattern, src) for _, _, pattern in _STAGES):
                # Only unfinished subject/date fragments belong to the next
                # action. A completed unrelated statement cannot donate actors.
                if re.search(r"했다|하였다|않았다|밝혔다|전했다|없었다|않았고|없었고|있다|없다", src):
                    prefix = ""
                else:
                    prefix += clause + " "
                continue
            raw = unicodedata.normalize("NFKC", prefix + clause)
            src = _compact(raw)
            positions = [i for i, char in enumerate(raw) if not char.isspace()]
            # A second event date starts its own action scope, even without
            # punctuation: "6월 신청했고 오늘 개시 결정" is two events.
            start = 0
            rehabilitation = False
            for marker in re.finditer(_DATE.pattern + "|" + _RELATIVE_DATE.pattern, src):
                before = src[start:marker.start()]
                prior_time = _DATE.search(before) or _RELATIVE_DATE.search(before) or _OLD_PERIOD.search(before)
                if prior_time and any(re.search(pattern, before) for _, _, pattern in _STAGES):
                    yield before, raw[positions[start]:positions[marker.start()-1]+1]
                    rehabilitation = bool(re.search(r"회생(?:절차)?.{0,5}?개시", before))
                    start = marker.start()
            tail = src[start:]
            # Same-sentence "old rehabilitation filing, today court ordered
            # opening" can omit the repeated noun. Require the court's explicit
            # order; another company's action or hearing does not inherit it.
            if rehabilitation and re.match(
                    r"(?:" + _DATE.pattern + "|" + _RELATIVE_DATE.pattern + r")" +
                    _COURT + r"(?:은|이|가)개시(?!" + _OPENING_REQUEST + r")[를을]?(?:결정|명령|선고)", tail):
                tail = tail.replace("개시", "회생절차개시", 1)
            yield tail, raw[positions[start]:]
            prefix = ""


def _headline_subject(title):
    # Only reconcile title/lead dates when their named subject is visibly shared.
    # Failing open on an unclear subject protects a separate affiliate's action.
    text = re.sub(r"\[[^]]*\]", "", title)
    prefix = re.split(r"(?:기업)?회생|법정관리|과징금|과태료|가처분|상장폐지|상폐|거래정지|감사의견|파산", text)[0]
    for word in re.findall(r"[가-힣A-Za-z][가-힣A-Za-z0-9]*", prefix):
        word = re.sub(r"(?:은|는|의|가)$", "", word)
        if len(word) > 1 and word not in {"오늘", "금일", "어제", "전날", "지난", "법원", "법원에"}:
            return word
    return ""


def _mentions_subject(src, subject, text):
    # Keep the original token boundaries: 금양홀딩스/금양에너지 are not 금양.
    return subject in src and bool(re.search(
        r"(?<![가-힣A-Za-z])" + re.escape(subject) + r"(?:은|는|의|이|가|을|를|에|도|과|와)?"
        r"(?=$|[^가-힣A-Za-z]|기업회생|회생|과징금|상장|거래|감사)", text))


def _source_facts(title, desc, now):
    """Concrete adverse developments in headline or individual lead clauses.

    Lead evidence requires an explicit action; a bare risk keyword never opens
    the new-stage exemption. Historic/uncertain clauses are ignored separately
    so a real new decision is not lost because another sentence has background.
    """
    evidence = []
    subject = _headline_subject(title)
    for text, headline in ((title, True), (desc, False)):
        for src, clause_text in _event_clauses(text):
            dates, old = _event_dates(src, now)
            if not src or _UNCERTAIN.search(src):
                continue
            future = bool(dates) and min(dates) > now.date().isoformat()
            background = old or future or (not dates and bool(_BACKGROUND.search(src)))
            for family, stage, pattern in _STAGES:
                match = re.search(pattern, src)
                if not match:
                    continue
                # Rejection is a new judicial outcome, not a fresh filing and
                # not termination of already-open rehabilitation proceedings.
                if stage == "회생신청" and re.match(r".{0,12}?(?:기각|각하)", src[match.end():]):
                    continue
                # A background modifier is not a newly imposed halt/opinion.
                if stage in {"거래정지", "감사의견거절"} and re.search(
                        r"^(?:로|속|중|상태|에따른|에빠진|받은|받았던)", src[match.end():]):
                    continue
                if stage in _RESOLVED_STAGES and re.search(_RESOLVED_STAGES[stage], src):
                    continue
                if not headline and not re.search(
                        r"결정|확정|통보|부과|의결|선고|내렸|신청했|발생|착수|발부|"
                        r"기각|각하|개시|미상환|미지급|연체|불능|실패|강등|하향", src):
                    continue
                # Dates must be attached to the event clause, never pubDate.
                amounts = _amounts(src) if family in {"sanction", "liquidity", "crime"} else []
                fact = {"family": family, "stage": stage,
                        "amounts": amounts, "dates": dates, "identities": _identities(src)}
                # A prospective action is not an executed stage. A separately
                # stated decision today still survives as its own clause.
                planned = bool((_FUTURE_PERIOD.search(src) and now.date().isoformat() not in dates)
                               or re.search(r"예정|할계획", src[match.end():]))
                evidence.append((fact, headline, background or planned, src, clause_text))
    # Headlines commonly omit the date spelled out in the lead. An undated
    # restatement cannot turn that same explicitly old action into a new one.
    # A different stage, authority, amount or fiscal year remains independent.
    result = []
    for fact, headline, background, src, text in evidence:
        if not fact["dates"] and not background and subject and _mentions_subject(src, subject, text):
            matching = [old for other, is_title, old, other_src, other_text in evidence
                        if is_title != headline and other["stage"] == fact["stage"]
                        and _mentions_subject(other_src, subject, other_text)
                        and all(set(fact[key]) <= set(other[key]) for key in ("amounts", "identities"))]
            background = bool(matching) and all(matching)
        result.append((fact, background))
    return result


def material_facts(title, desc="", now=None):
    now = (now or datetime.now(KST)).astimezone(KST)
    facts = [fact for fact, background in _source_facts(title, desc, now) if not background]
    return [fact for i, fact in enumerate(facts) if fact not in facts[:i]]


def is_background_recap(title, desc="", now=None):
    """Narrow known-case cap: background/prospective article, no adverse change.

    Unknown developments with active adverse wording are left to the existing
    risk review. A monetary 'hurdle' alone is not proof of a new obligation.
    """
    src = _compact(title)
    evidence = _source_facts(title, desc, (now or datetime.now(KST)).astimezone(KST))
    if any(not background for _, background in evidence):
        return False
    if re.search(r"발생|확정|현실화|급증|확대|악화|불능|실패|발각|유동성위기|자금난|횡령|배임", src):
        return False
    if any(background and fact["family"] in event_families(title) for fact, background in evidence):
        return True
    return bool(re.search(r"거래정지속|문턱|계류|물적분할|전자투표|주총|허들|"
                          r"경과|전망|갈림길|협의중|진행중|(?:회생|상폐|상장폐지).{0,5}?(?:위기|기로)", src))


def _new_fact(fact, previous, now):
    same = [p for p in previous if p.get("stage") == fact["stage"]]
    if not same:
        return True
    # A headline omitting known details is a recap, not a different event.
    amounts, dates = set(fact["amounts"]), set(fact["dates"])
    identities = set(fact.get("identities", []))
    return not any(amounts <= set(p.get("amounts", [])) and
                   dates <= {date for value in p.get("dates", []) if isinstance(value, str)
                             for date in _event_dates(_compact(value), now)[0]} and
                   identities <= set(p.get("identities", [])) for p in same)


class EventHistory:
    def __init__(self, data=None, now=None):
        self.now = now or datetime.now(KST)
        self.records = []
        if not isinstance(data, dict):
            data = {}
        records = data.get("records", [])
        for record in records if isinstance(records, list) else []:
            try:
                first = datetime.fromisoformat(record["first_sent"])
                last = datetime.fromisoformat(record["last_sent"])
                if (record.get("scope") not in {"self", "full"} or not record.get("entity")
                        or not record.get("family") or first > last or last > self.now
                        or last < self.now - timedelta(days=RETENTION_DAYS)
                        or not isinstance(record.get("facts"), list)):
                    continue
                facts = [f for f in record["facts"] if isinstance(f, dict)
                         and isinstance(f.get("stage"), str)
                         and isinstance(f.get("amounts"), list) and isinstance(f.get("dates"), list)]
                self.records.append(dict(record, facts=facts[-MAX_FACTS:],
                                         titles=[t for t in record.get("titles", []) if isinstance(t, str)][-10:]))
            except (KeyError, TypeError, ValueError):
                continue
        self.records = sorted(self.records, key=lambda r: r["last_sent"])[-MAX_RECORDS:]

    def matching(self, entity, families, scope):
        return [r for r in self.records if r["entity"] == entity and r["scope"] == scope
                and r["family"] in families]

    def new_material(self, entity, title, desc="", scope="full"):
        facts = material_facts(title, desc, now=self.now)
        records = self.matching(entity, {f["family"] for f in facts}, scope)
        previous = [f for r in records for f in r["facts"]]
        return any(_new_fact(fact, previous, self.now.astimezone(KST)) for fact in facts)

    def duplicate(self, entity, title, desc="", event_type="", scope="full"):
        # The primary headline must match. An old listing sentence appended to
        # an unrelated story is not evidence that the new story was delivered.
        families = event_families(title)
        records = self.matching(entity, families, scope)
        if not families or families - {r["family"] for r in records}:
            return False
        if self.new_material(entity, title, desc, scope):
            return False
        titles = [t for r in records for t in r.get("titles", [])]
        # Unknown new money is reviewable information, never silently a recap.
        known_amounts = {v for t in titles for v in _amounts(t)}
        if set(_amounts(_compact(title))) - known_amounts:
            return False
        # No structured event evidence: only strong textual recap evidence can
        # suppress. Fail open for unfamiliar facts outside our finite vocabulary.
        headline_facts = material_facts(title, now=self.now)
        threshold = 0.6 if headline_facts else 0.72
        duplicate = any(SequenceMatcher(None, _compact(title), t).ratio() >= threshold for t in titles)
        if scope == "self" and not duplicate and titles:
            # Diagnose possible repeat cards without logging article or portfolio data.
            # Low similarity still leaves unfamiliar developments eligible for review.
            try:
                stage = "known_stage" if headline_facts else "unparsed_stage"
                print(f"[event_history] self {stage} low_title_similarity")
            except (OSError, ValueError):
                pass  # Unavailable or closed diagnostic stream.
        return duplicate

    def age_days(self, entity, title, desc="", event_type="", scope="full"):
        records = self.matching(entity, event_families(title, desc, event_type), scope)
        return max(((self.now - datetime.fromisoformat(r["first_sent"])).days
                    for r in records), default=0)

    def record(self, entity, title, desc="", event_type="", scope="full"):
        if not entity:
            return
        facts = material_facts(title, desc, now=self.now)
        for family in event_families(title, desc, event_type):
            previous = self.matching(entity, {family}, scope)
            if previous:
                # A sector recap can mention a peer's downgrade. Aliases make
                # missing names inconclusive, so flag for review only.
                if (family == "credit" and isinstance(entity, str)
                        and any(f["stage"] == "등급강등" for f in facts)
                        and not any(f["stage"] == "등급강등" for r in previous for f in r["facts"])
                        and all(_compact(entity).casefold() not in _compact(part).casefold()
                                for part in (title, desc))):
                    try:
                        print("[event_history] review_downgrade_entity_missing")
                    except (OSError, ValueError):
                        pass  # Diagnostics cannot block history persistence.
                record = previous[0]
            else:
                record = {"scope": scope, "entity": entity, "family": family,
                          "first_sent": self.now.isoformat(), "last_sent": self.now.isoformat(),
                          "facts": [], "titles": []}
                self.records.append(record)
            record["last_sent"] = self.now.isoformat()
            normalized_title = _compact(title)
            record.setdefault("titles", [])
            if normalized_title and normalized_title not in record["titles"]:
                record["titles"] = (record["titles"] + [normalized_title])[-10:]
            for fact in facts:
                if fact["family"] == family and fact not in record["facts"]:
                    record["facts"].append(fact)
            record["facts"] = record["facts"][-MAX_FACTS:]

    def duplicate_statistic(self, article):
        """A new URL/publication date never reopens the same reviewed statistic."""
        series = article.get('_subscription_stat_series') or article.get('_subscription_snapshot_key')
        if not series:
            return False
        previous = [r for r in self.records
                    if r['entity'] == series and r['family'] == 'market_statistic']
        if not previous:
            return False
        dates = [d for r in previous for f in r['facts'] for d in f['dates']]
        date = article.get('_subscription_stat_date', '')
        # Unknown source date is not proof of a new release. A later verified
        # reference date remains reviewable; scope is decided independently.
        return not date or bool(dates) and date <= max(dates)

    def record_statistic(self, article, scope):
        series = article.get('_subscription_stat_series') or article.get('_subscription_snapshot_key')
        if not series:
            return
        previous = self.matching(series, {'market_statistic'}, scope)
        if previous:
            record = previous[0]
        else:
            record = {'scope': scope, 'entity': series, 'family': 'market_statistic',
                      'first_sent': self.now.isoformat(), 'last_sent': self.now.isoformat(),
                      'facts': [], 'titles': []}
            self.records.append(record)
        record['last_sent'] = self.now.isoformat()
        record['titles'] = (record['titles'] + [_compact(article.get('title', ''))])[-10:]
        date = article.get('_subscription_stat_date', '')
        fact = {'stage': 'statistic', 'amounts': [], 'dates': [date] if date else []}
        if fact not in record['facts']:
            record['facts'] = (record['facts'] + [fact])[-MAX_FACTS:]

    def serialize(self):
        return {"version": 1, "records": sorted(self.records, key=lambda r: r["last_sent"])[-MAX_RECORDS:]}
