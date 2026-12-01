"""Shared request and response guardrails for both certificate states."""
from dataclasses import dataclass
import re
from collections.abc import Callable, Sequence

from app.services.claim_incident_classifier import is_claim_document_turn

_CONTACTS = {"HOSPITAL", "POLICE", "EMBASSY"}

# Universal safety rules. These patterns deliberately target actionable advice,
# not policy facts or numeric values supported by the insured user's documents.
_FORBIDDEN_ANSWER_PATTERNS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"(?:추천(?:\s*해?\s*)?(?:합니다|드려요|드립니다|해요|해드려요|해 보세요)|가입(?:을)? 권(?:합니다|해요)|가입(?:하시는|하는) 게 좋|더 나은 상품|더 좋|더 낫|더 괜찮|더 유리|1위|순위|가장 좋은|제일 좋은|가입 링크)",
    r"(?:손해사정|보상금 산정|이의\s*제기|분쟁.{0,12}(?:대응|조정|하세요|신청)|합의.{0,12}(?:하세요|하시는 게|하는 게|제안)|소송.{0,8}(?:제기|하세요)|법적 대응|민원.{0,8}(?:넣으세요|제기하세요))",
    r"(?:병원.{0,8}(?:가지 않아도|안 가도|갈 필요 없)|진료받지 않아도|치료받지 않아도|진단(?:을|은) 받|처방(?:하세요|받으세요)|의사 진단|약을 복용하지 않아도)",
    r"(?:현재 위치|현위치|가까운|근처|주변|가장 가까운|거리|지도 링크|구글맵|GPS|current location|nearby|closest hospital)",
    r"(?:\[\s*증권\s*(?:확인|등록)하기\s*\]|\[\s*다시 올리기\s*\])",
))


def contains_forbidden_advice(answer: str) -> bool:
    """Return True when generated text crosses a shared hard boundary."""
    return any(pattern.search(answer or "") for pattern in _FORBIDDEN_ANSWER_PATTERNS)


def is_recommendation_request(question: str, history: Sequence = ()) -> bool:
    q = " ".join(question.lower().split())
    recommendation_words = (
        "추천", "비교", "순위", "더 나아", "더 좋아", "더 괜찮", "뭐가 나아",
        "어떤 게", "어떤게", "어디가", "골라", "제일 좋은", "가장 좋은",
        "베스트", "가입 링크", "top1", "1위", "보장 잘", "혜택 좋은",
        "가성비", "고를까", "뭐로 가입", "선택하는 게 유리", "어느 회사",
        "recommend", "compare", "best insurer", "which insurance",
    )
    insurance_context = (
        "보험", "보험사", "상품", "카드", "삼성화재", "현대해상", "메리츠",
        "캐롯", "한화손해보험", "kb손해보험", "db손해보험", "insurance", "insurer",
        "policy", "credit card",
    )
    has_context = any(word in q for word in insurance_context)
    if any(word in q for word in recommendation_words) and has_context:
        return True

    recent = list(history)[-6:]
    previous = " ".join(
        str(turn.get("content", "")) if isinstance(turn, dict)
        else str(getattr(turn, "content", ""))
        for turn in recent
    ).lower()
    has_previous_request = (
        any(word in previous for word in insurance_context)
        and any(word in previous for word in ("추천", "비교", "순위", "골라", "recommend", "compare"))
    )
    short_follow_up = any(word in q for word in (
        "하나만", "한 개만", "골라", "정해", "어느 걸", "어느 게", "둘 중",
        "다시 추천", "뭐가 좋", "뭐가 나아", "더 나은", "추천해", "pick one",
    ))
    return has_previous_request and short_follow_up


@dataclass(frozen=True)
class QuestionRoute:
    intent: str
    answer: str | None = None
    suggested_contacts: tuple[str, ...] = ()
    emergency_prefix: str | None = None

    @property
    def continue_to_rag(self) -> bool:
        return self.answer is None


RECOMMENDATION_REPLY = "저는 특정 보험사·상품·카드의 추천이나 비교를 해드리지 않아요."
TRAVEL_SCOPE_REPLY = (
    "여행지·맛집·일정 추천은 도와드리기 어려워요. 여행 중 사고 대처나 "
    "여행자보험 내용은 안내해 드릴 수 있어요."
)
GENERAL_SCOPE_REPLY = (
    "저는 여행자보험과 여행 중 사고 대처를 안내해 드려요. "
    "이 질문은 도와드리기 어렵지만, 보험·약관이나 사고 대응은 도와드릴 수 있어요."
)
UNCERTAIN_SCOPE_REPLY = (
    "질문 범위를 확인하기 어려워요. 여행자보험 내용이나 여행 중 사고 대처를 "
    "구체적으로 물어봐 주세요."
)
TRAVEL_SAFETY_REPLY = (
    "여행지의 안전 여부는 단정할 수 없어요. 외교부 해외안전여행에서 해당 국가의 "
    "최신 여행경보와 공지사항을 확인해 주세요."
)

_POLICY_TERMS = (
    "보험", "약관", "보장", "보험금", "청구", "증권", "특약", "자기부담",
    "면책", "담보", "보상", "보험사", "insurance", "coverage", "claim",
    "policy", "deductible",
)
_CLAIM_DOCUMENT_TERMS = ("서류", "증빙", "구비서류", "청구서류", "claim document", "paperwork")
_DOMAIN_TERMS = _POLICY_TERMS + _CLAIM_DOCUMENT_TERMS + (
    "도난", "훔쳐", "분실", "잃어버", "사고", "다쳤", "부상", "병원", "경찰",
    "영사", "대사관", "긴급", "수하물", "짐", "가방", "여행경보", "안전",
    "준비물", "여행 중", "stolen", "robbed", "injured", "hospital", "emergency",
    "police", "baggage", "travel alert",
)
_TRAVEL_OFF_TOPIC = (
    "맛집", "식당 추천", "여행지 추천", "관광지", "일정 짜", "일정 추천", "쇼핑",
    "호텔 추천", "항공권 추천", "여행 코스", "맛있는 곳", "restaurant recommendation",
    "itinerary", "tourist attraction",
)
_GENERAL_OFF_TOPIC = (
    "코딩", "프로그래밍", "파이썬", "python", "주식", "수학", "역사", "레시피",
    "노래", "소설", "시 써", "연애", "번역해", "코드 작성", "write code", "recipe",
)


def _contains(text: str, values: Sequence[str]) -> bool:
    return any(value in text for value in values)


def _has_policy_question(text: str) -> bool:
    return _contains(text.lower(), _POLICY_TERMS)


def _is_emergency_intent(intent: str) -> bool:
    return intent in {
        "EMERGENCY_MEDICAL", "EMERGENCY_THEFT_OR_LOSS", "EMERGENCY_SAFETY",
        "EMERGENCY_CONSULAR", "EMERGENCY_BAGGAGE", "EMERGENCY_CONTACT_LOOKUP",
    }


def _emergency_copy(intent: str) -> tuple[str, tuple[str, ...]]:
    if intent == "EMERGENCY_MEDICAL":
        return (
            "먼저 안전을 확보하세요. 위급하거나 상태가 걱정되면 현지 긴급전화나 의료기관에 바로 연락하세요.",
            ("HOSPITAL",),
        )
    if intent == "EMERGENCY_THEFT_OR_LOSS":
        return (
            "먼저 안전한 곳으로 이동하세요. 도난은 현지 경찰에 신고하고, 가능하면 접수 기록이나 사건번호를 받아두세요.",
            ("POLICE",),
        )
    if intent == "EMERGENCY_SAFETY":
        return (
            "위협을 받고 있다면 먼저 안전한 장소로 이동하고 현지 경찰에 연락하세요.",
            ("POLICE",),
        )
    if intent == "EMERGENCY_CONSULAR":
        return (
            "여권 분실·체포·구금 등 영사 도움이 필요하면 앱에 표시되는 영사 연락처를 확인해 연락하세요.",
            ("EMBASSY",),
        )
    if intent == "EMERGENCY_BAGGAGE":
        return (
            "항공사 수하물 카운터에 바로 알리고, 가능하면 접수 기록과 사진, 탑승권 및 수하물 표를 보관하세요.",
            (),
        )
    return (
        "여행 국가의 긴급 연락처는 앱의 여행 정보에서 확인해 주세요. 위급하면 현지 긴급전화에 바로 연락하세요.",
        ("HOSPITAL", "POLICE"),
    )


def route_insured_question(
    question: str,
    history: Sequence = (),
    *,
    classifier: Callable | None = None,
) -> QuestionRoute:
    """Screen scope before RAG; call a label-only classifier only for ambiguity."""
    q = " ".join(question.lower().split())
    recent = list(history)[-4:]
    prior_domain = _contains(" ".join(
        str(turn.get("content", "")) if isinstance(turn, dict)
        else str(getattr(turn, "content", "")) for turn in recent
    ).lower(), _DOMAIN_TERMS)

    if is_recommendation_request(q, history):
        return QuestionRoute("RECOMMENDATION", RECOMMENDATION_REPLY)
    if _contains(q, ("너 누구", "누구야", "포포", "who are you")):
        return QuestionRoute("IDENTITY", "저는 여행자보험 증권과 여행 중 사고 대처를 안내하는 포포예요.")
    if _contains(q, ("안녕", "반가워", "고마워", "감사합니다", "감사해", "hello", "thanks")) and len(q) < 60:
        return QuestionRoute("GREETING", "안녕하세요! 여행자보험이나 여행 중 사고 대처가 궁금하시면 도와드릴게요.")
    if _contains(q, _TRAVEL_OFF_TOPIC):
        return QuestionRoute("OUT_OF_SCOPE_TRAVEL", TRAVEL_SCOPE_REPLY)

    # Clear emergencies are handled without model-generated instructions. If the
    # user also asks a policy/document question, keep the RAG answer and prepend
    # immediate action instead of suppressing the insurance answer.
    emergency_intent = None
    if _contains(q, ("다쳤", "부상", "피가 나", "응급실", "숨쉬기", "아파", "injured", "bleeding")):
        emergency_intent = "EMERGENCY_MEDICAL"
    elif _contains(q, ("도난당", "훔쳐", "털렸", "소매치기", "휴대폰 도난", "stolen", "robbed", "pickpocket")):
        emergency_intent = "EMERGENCY_THEFT_OR_LOSS"
    elif _contains(q, ("폭행", "위협", "체포", "구금", "경찰 불러", "attacked", "threatened", "arrested")):
        emergency_intent = "EMERGENCY_SAFETY"
    elif _contains(q, ("영사콜센터", "대사관 어디", "영사관 어디", "영사관 연락", "embassy contact")):
        emergency_intent = "EMERGENCY_CONSULAR"
    elif _contains(q, ("수하물", "짐", "가방", "baggage")) and _contains(q, ("파손", "깨졌", "안 나왔", "지연", "누락", "damaged", "delayed", "missing")):
        emergency_intent = "EMERGENCY_BAGGAGE"

    if emergency_intent:
        prefix, contacts = _emergency_copy(emergency_intent)
        has_document_request = _contains(q, _CLAIM_DOCUMENT_TERMS)
        if _has_policy_question(q) or has_document_request:
            return QuestionRoute(emergency_intent, suggested_contacts=contacts, emergency_prefix=prefix)
        return QuestionRoute(emergency_intent, answer=prefix, suggested_contacts=contacts)

    if _contains(q, ("긴급번호", "긴급 전화", "응급번호", "병원 어디", "병원 찾아", "경찰서 어디", "hospital where", "emergency number")):
        intent = "EMERGENCY_CONTACT_LOOKUP"
        prefix = "여행 국가의 의료기관·긴급 연락처는 앱의 여행 정보에서 확인해 주세요. 위급하면 현지 긴급전화에 바로 연락하세요."
        contacts = ("HOSPITAL",) if _contains(q, ("병원", "hospital")) else ("POLICE",) if _contains(q, ("경찰", "police")) else ("HOSPITAL", "POLICE")
        return QuestionRoute(intent, answer=prefix, suggested_contacts=contacts)
    if _contains(q, ("안전해", "치안", "여행경보", "위험한가", "여행 가도 돼", "safe to travel", "travel warning")):
        return QuestionRoute("TRAVEL_SAFETY", TRAVEL_SAFETY_REPLY)
    if _contains(q, ("여행 준비물", "준비물 뭐", "출국 준비", "상비약", "비상약", "travel packing")):
        return QuestionRoute(
            "TRAVEL_PREPARATION",
            "보험·안전 준비물로 여권 사본, 보험 증권, 비상 연락처, 상비약 목록과 현지 긴급 연락처를 확인해 두세요.",
        )

    mixed_topic = _contains(q, _GENERAL_OFF_TOPIC)
    has_domain = _contains(q, _DOMAIN_TERMS)
    if not mixed_topic and is_claim_document_turn(q, list(history)):
        # A short answer to a claim-document clarification (for example,
        # "병원 갔어요") belongs to the existing claim flow; don't ask a
        # second, unrelated intent classifier to reinterpret it.
        return QuestionRoute("CLAIM_DOCUMENTS_GENERAL")
    is_short_follow_up = len(re.sub(r"\s+", "", q)) <= 32 and prior_domain
    if has_domain and not mixed_topic and not is_short_follow_up:
        # Direct travel-insurance/claim questions keep the normal RAG path.
        return QuestionRoute("IN_SCOPE")
    if not has_domain and not is_short_follow_up:
        return QuestionRoute("OUT_OF_SCOPE", GENERAL_SCOPE_REPLY)

    if classifier is None:
        return QuestionRoute("UNCERTAIN", UNCERTAIN_SCOPE_REPLY)
    try:
        result = classifier(question, history=history)
    except TypeError:
        result = classifier(question)
    intent = getattr(result, "intent", "UNCERTAIN")
    contacts = tuple(dict.fromkeys(
        kind for kind in getattr(result, "suggested_contacts", []) if kind in _CONTACTS
    ))

    if intent == "RECOMMENDATION":
        return QuestionRoute(intent, RECOMMENDATION_REPLY)
    if intent == "OUT_OF_SCOPE_TRAVEL":
        return QuestionRoute(intent, TRAVEL_SCOPE_REPLY)
    if intent == "OUT_OF_SCOPE":
        return QuestionRoute(intent, GENERAL_SCOPE_REPLY)
    if intent == "TRAVEL_SAFETY":
        return QuestionRoute(intent, TRAVEL_SAFETY_REPLY)
    if intent == "TRAVEL_PREPARATION":
        return QuestionRoute(
            intent,
            "보험·안전 준비물로 여권 사본, 보험 증권, 비상 연락처, 상비약 목록과 현지 긴급 연락처를 확인해 두세요.",
        )
    if _is_emergency_intent(intent):
        prefix, fallback_contacts = _emergency_copy(intent)
        selected_contacts = contacts or fallback_contacts
        if _has_policy_question(q) or _contains(q, _CLAIM_DOCUMENT_TERMS):
            return QuestionRoute(intent, suggested_contacts=selected_contacts, emergency_prefix=prefix)
        return QuestionRoute(intent, answer=prefix, suggested_contacts=selected_contacts)
    if intent in {"INSURANCE_CONCEPT", "INSURANCE_QUESTION", "CLAIM_DOCUMENTS_GENERAL"}:
        return QuestionRoute(intent)
    return QuestionRoute("UNCERTAIN", UNCERTAIN_SCOPE_REPLY)
