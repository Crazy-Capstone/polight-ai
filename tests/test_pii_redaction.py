from app.services.pii_redaction import redact_pii


def test_redacts_common_identifiers_in_question_and_history_text():
    text = (
        "이전 대화: 연락처 010-1234-5678, 메일 test@example.com. "
        "이번 질문: 주민번호 900101-1234567, 증권번호 POL-123456."
    )

    result = redact_pii(text)

    assert "010-1234-5678" not in result
    assert "test@example.com" not in result
    assert "900101-1234567" not in result
    assert "POL-123456" not in result


def test_replaces_explicit_person_name_consistently():
    text = "제 이름은 김민수입니다. 김민수님 증권에서 보장 내용을 알려주세요."

    result = redact_pii(text)

    assert "김민수" not in result
    assert result.count("[인물1]") == 2


def test_masks_labeled_address_booking_and_clinical_details_but_keeps_needed_context():
    text = (
        "주소는 서울특별시 강남구 테헤란로 123, 예약번호: AB12-XYZ. "
        "진단명은 급성 위염. 해외 통원 치료이고 청구액은 5만원입니다."
    )

    result = redact_pii(text)

    assert "테헤란로 123" not in result
    assert "AB12-XYZ" not in result
    assert "급성 위염" not in result
    assert "해외 통원 치료" in result
    assert "5만원" in result

