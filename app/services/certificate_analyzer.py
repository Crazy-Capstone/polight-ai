"""증권 PDF를 Upstage Studio Agent로 분석해 구조화 JSON을 얻는다.

약관 파싱(/v1/document-digitization)과는 다른 API다. Studio에서 만든 에이전트가
파싱 -> 분류 -> 추출을 다단계로 수행하고, 응답의 output[].model이 step_1_parse 같은
단계 이름으로 나온다. 스키마는 에이전트에 저장돼 있어 우리가 들고 있지 않는다.

동기 요청이 아니라 잡이다.

    POST /v2/files              업로드 -> file_id
    POST /v2/responses          잡 생성 -> job_id
    GET  /v2/responses/{id}     완료될 때까지 폴링
    DELETE /v2/responses/{id}   작업 기록·결과 삭제
    DELETE /v2/files/{id}       업로드 파일 삭제

작업 결과와 파일은 별도 데이터다. 성공·실패 경로에서 둘 다 삭제하고, 자동 만료는
프로세스 강제 종료나 삭제 API 실패에 대비하는 안전망으로 설정한다.
"""

import json
import logging
import threading
import time
from pathlib import Path

from openai import OpenAI

from app.core.config import get_settings
from app.services.analysis_errors import AnalysisFailure

logger = logging.getLogger(__name__)

# 잡이 끝났다고 볼 수 있는 상태.
TERMINAL = {"completed", "failed", "cancelled", "incomplete"}
_retention_lock = threading.Lock()
_configured_retention: set[tuple[str, int]] = set()


class CertificateAnalysisError(AnalysisFailure):
    """증권 분석 실패. process_analysis가 잡아 FAILED 콜백으로 바꾼다.

    인자로 주는 문자열은 로그용이다. 사용자에게는 user_message가 나간다.
    """

    user_message = "증권을 분석하지 못했습니다. 잠시 후 다시 시도해 주세요."


# 설정이 빠진 것은 사용자가 파일을 바꿔 봐야 해결되지 않는다. 다시 시도하라고
# 안내하면 같은 실패를 반복하게 되므로 문구를 따로 둔다.
CONFIG_USER_MESSAGE = "분석 서버 설정 문제로 실패했습니다. 관리자에게 문의해 주세요."


def agent_api_key() -> str:
    """에이전트 호출용 키. 따로 지정하지 않으면 공용 키를 쓴다.

    에이전트가 다른 계정에 있으면 공용 키로는 404가 난다. 인증은 통과하는데
    그 계정에 그 에이전트가 없어서다. 그때 이 값만 채우면 약관 파싱·임베딩은
    기존 계정 그대로 두고 증권만 다른 계정으로 부를 수 있다.
    """
    settings = get_settings()
    return settings.upstage_agent_api_key or settings.upstage_api_key


def _client() -> OpenAI:
    settings = get_settings()
    key = agent_api_key()
    if not key:
        raise CertificateAnalysisError(
            ".env에 UPSTAGE_API_KEY(또는 UPSTAGE_AGENT_API_KEY)가 설정되지 않았습니다.",
            user_message=CONFIG_USER_MESSAGE,
        )
    if not settings.upstage_agent_id:
        raise CertificateAnalysisError(
            ".env에 UPSTAGE_AGENT_ID가 설정되지 않았습니다. "
            "Upstage Studio의 에이전트 ID(agt_로 시작)를 넣으십시오.",
            user_message=CONFIG_USER_MESSAGE,
        )
    return OpenAI(api_key=key, base_url=settings.upstage_agent_base_url)


def _wait(client: OpenAI, job, interval: float, timeout: float):
    """잡이 끝날 때까지 폴링한다.

    시간 제한을 두는 이유: 에이전트 설정이 잘못되면 잡이 오래 매달릴 수 있는데,
    process_analysis는 BackgroundTasks에서 돌아 아무도 취소해주지 않는다.
    무한정 기다리면 워커가 물린 채로 남는다.
    """
    deadline = time.monotonic() + timeout

    while job.status not in TERMINAL:
        if time.monotonic() > deadline:
            raise CertificateAnalysisError(
                f"증권 분석이 {timeout:.0f}초 안에 끝나지 않았습니다 (job {job.id}, 상태 {job.status})"
            )
        time.sleep(interval)
        job = client.responses.retrieve(job.id, include=["last"])
        logger.info("증권 분석 진행 중: %s (%s)", job.id, job.status)

    return job


def _ensure_agent_job_retention(client: OpenAI, settings) -> None:
    """Workflow 작업 데이터 TTL을 한 프로세스에서 한 번 설정하고 확인한다.

    Upstage의 expires_after는 Workflow 메타데이터 설정이다. 결과 삭제를 대신하지
    않으며, 삭제 호출이 실패하거나 프로세스가 강제 종료된 경우를 위한 안전망이다.
    """
    if not isinstance(client, OpenAI):
        return

    agent_id = settings.upstage_agent_id
    retention_seconds = settings.upstage_agent_job_retention_seconds
    cache_key = (agent_id, retention_seconds)
    if cache_key in _configured_retention:
        return

    with _retention_lock:
        if cache_key in _configured_retention:
            return
        try:
            updated = client.post(
                f"/agents/{agent_id}",
                cast_to=dict,
                body={"expires_after": retention_seconds},
            )
            actual = updated.get("expires_after")
            if actual != retention_seconds:
                # 응답에 값이 없거나 다르면 GET으로 다시 확인한다.
                current = client.get(f"/agents/{agent_id}", cast_to=dict)
                actual = current.get("expires_after")
            if actual == retention_seconds:
                _configured_retention.add(cache_key)
                logger.info(
                    "Upstage 작업 결과 자동 만료 확인 (retention_seconds=%s)",
                    retention_seconds,
                )
            else:
                logger.error(
                    "Upstage 작업 결과 자동 만료 확인 실패 (expected_seconds=%s)",
                    retention_seconds,
                )
        except Exception as e:
            # 명시 삭제는 계속 수행한다. TTL 설정 실패는 보안 운영 경보로 남긴다.
            logger.error(
                "Upstage 작업 결과 자동 만료 설정 실패 (error_type=%s)",
                type(e).__name__,
            )


def _delete_job(client: OpenAI, job_id: str, known_status: str | None, settings) -> None:
    """종료된 Agent 작업과 결과를 삭제한다. 진행 중이면 취소 후 종료를 기다린다."""
    responses = getattr(client, "responses", None)
    delete = getattr(responses, "delete", None)
    if not callable(delete):
        logger.error("Upstage 작업 결과 삭제 API를 사용할 수 없음 (job_id=%s)", job_id)
        return

    status = known_status
    try:
        if status not in TERMINAL:
            current = responses.retrieve(job_id, include=["last"])
            status = getattr(current, "status", None)

        if status not in TERMINAL:
            responses.cancel(job_id)
            deadline = time.monotonic() + settings.certificate_cleanup_timeout
            while status not in TERMINAL and time.monotonic() < deadline:
                time.sleep(min(settings.certificate_poll_interval, 1.0))
                current = responses.retrieve(job_id, include=["last"])
                status = getattr(current, "status", None)

        if status not in TERMINAL:
            logger.error(
                "Upstage 작업 종료 대기 후에도 결과 삭제 불가 (job_id=%s, status=%s)",
                job_id,
                status or "unknown",
            )
            return

        _delete_remote_resource(
            lambda: delete(job_id),
            resource="작업 결과",
            resource_id=job_id,
        )
    except Exception as e:
        logger.error(
            "Upstage 작업 결과 삭제 실패 (job_id=%s, error_type=%s)",
            job_id,
            type(e).__name__,
        )


def _delete_remote_resource(operation, resource: str, resource_id: str) -> bool:
    """일시적인 네트워크·서버 오류에 한해 삭제 요청을 제한적으로 재시도한다."""
    for attempt in range(1, 4):
        try:
            operation()
            logger.info("Upstage %s 삭제 완료 (id=%s)", resource, resource_id)
            return True
        except Exception as e:
            status_code = getattr(e, "status_code", None)
            if status_code == 404:
                # 직전 요청이 서버에서 처리됐지만 응답만 유실된 경우도 삭제 완료로 본다.
                logger.info("Upstage %s가 이미 삭제됨 (id=%s)", resource, resource_id)
                return True

            retryable = status_code is None or status_code == 429 or status_code >= 500
            if retryable and attempt < 3:
                time.sleep(0.5 * attempt)
                continue

            logger.error(
                "Upstage %s 삭제 실패 (id=%s, attempt=%s, status=%s, error_type=%s)",
                resource,
                resource_id,
                attempt,
                status_code or "unknown",
                type(e).__name__,
            )
            return False
    return False


def _read_output(job) -> dict:
    """최종 단계의 output_text를 파싱한다.

    문자열이 아니라 dict를 돌려주는 이유: 호출하는 쪽이 매번 json.loads를 하면
    실패 지점이 흩어지고, 에이전트가 JSON이 아닌 것을 뱉었을 때 원인이 안 보인다.
    """
    text = getattr(job, "output_text", None)
    if not text:
        raise CertificateAnalysisError(f"증권 분석 결과가 비어 있습니다 (job {job.id})")

    try:
        result = json.loads(text)
    except json.JSONDecodeError as e:
        raise CertificateAnalysisError(
            f"증권 분석 결과가 JSON이 아닙니다 (job {job.id}, position {e.pos})"
        ) from None

    if not isinstance(result, dict):
        raise CertificateAnalysisError(
            f"증권 분석 결과가 객체가 아닙니다 (job {job.id}): {type(result).__name__}"
        )
    return result


def analyze_certificate(pdf_path: Path, client: OpenAI | None = None) -> dict:
    """증권 PDF -> 구조화 JSON. certificate_adapter가 받는 그 형태다."""
    settings = get_settings()
    client = client or _client()

    _ensure_agent_job_retention(client, settings)

    try:
        with pdf_path.open("rb") as f:
            # 현재 Upstage 파일 업로드 API 명세에서 expires_after는 미지원으로
            # 안내되어 있다. 파일 보관은 아래 finally의 명시 삭제로 처리한다.
            uploaded = client.files.create(file=f, purpose="user_data")
    except Exception as e:
        raise CertificateAnalysisError(
            f"증권 업로드 실패 (error_type={type(e).__name__})"
        ) from None
    logger.info("증권 업로드 완료 (file_id=%s)", uploaded.id)

    job = None
    try:
        params = {
            "model": settings.upstage_agent_id,
            "include": ["last"],
            "input": [
                {
                    "role": "user",
                    "content": [{"type": "input_file", "file_id": uploaded.id}],
                }
            ],
        }
        # 비우면 최신 설정을 쓴다. Studio에서 고친 것이 바로 반영되게 하려는 것이다.
        if settings.upstage_agent_config_id:
            params["config_id"] = settings.upstage_agent_config_id

        job = client.responses.create(**params)
        logger.info("증권 분석 잡 생성: %s", job.id)

        job = _wait(
            client,
            job,
            interval=settings.certificate_poll_interval,
            timeout=settings.certificate_timeout,
        )

        if job.status != "completed":
            # 잡 단위 실패는 대개 에이전트 설정 문제다. Studio를 봐야 한다.
            raise CertificateAnalysisError(
                f"증권 분석 실패 (job {job.id}, 상태 {job.status}). Studio에서 에이전트 설정을 확인하십시오."
            )

        return _read_output(job)

    except CertificateAnalysisError:
        raise
    except Exception as e:
        # SDK 오류에는 요청·응답 조각이 포함될 수 있으므로 원문을 예외로 전파하지 않는다.
        raise CertificateAnalysisError(
            f"증권 분석 API 호출 실패 (error_type={type(e).__name__})"
        ) from None

    finally:
        # 실행 결과에는 추출된 개인정보가 들어갈 수 있으므로 작업 결과를 먼저 지운다.
        if job is not None:
            _delete_job(client, job.id, getattr(job, "status", None), settings)

        # 파일은 작업 결과와 별도 보관이므로 따로 삭제한다.
        _delete_remote_resource(
            lambda: client.files.delete(uploaded.id),
            resource="업로드 파일",
            resource_id=uploaded.id,
        )
