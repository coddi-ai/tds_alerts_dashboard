"""
Generic delivery through the email Lambda. Knows nothing about alerts or reports.

Contract (the same one the other Coddi emails use): the Lambda receives the event
`{"body": json.dumps({"fieldName": "CDA-alert", "variables": {"sendCDAAlertEmailInput":
{"mailTo": [...], "mailSubject": ..., "mailText": <html>}}})}` and answers `statusCode` 200 on
success.

Transport: AWS SDK `lambda:Invoke` (synchronous, RequestResponse) on the function in
`LAMBDA_FUNCTION_NAME` (its ARN). The caller runs in another account and region (sa-east-1)
than the function (us-east-1), so the client is created in the region taken from the ARN, not
the caller's default region. Credentials come from the default AWS chain (the execution role
of the caller). That role needs `lambda:InvokeFunction` on the ARN, and the function's
resource-based policy must allow the caller's role (cross-account).

Never retried at the SDK level: an invoke that timed out may still have sent the email, and a
retry would send it twice. Retries are the service layer's decision.

Every attempt ends in one of three outcomes (mailing Spec 1, change 3):

``accepted``  the Lambda confirmed the send: the mail is ``sent``.
``rejected``  the Lambda (or the AWS API in front of it) answered with an error, the request could not leave this
              machine, or there was nothing to send: the attempt ``failed`` and the caller's rules may retry it.
``unknown``   the request left and the answer never came back (read timeout, connection closed): the mail may have
              gone out. The caller records ``unknown`` and NEVER retries it automatically.

Security: the function ARN is read from the environment per call and never logged or placed
in an error. SDK exceptions can embed it, so they are reduced to a short generic reason here
and never propagate.
"""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable, Iterator, Optional, Sequence

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from src.utils.logger import get_logger

from . import config

logger = get_logger(__name__)

# At DEBUG these libraries print request details (botocore: parameters incl. FunctionName;
# urllib3: "Starting new HTTPS connection"); keep the function ARN out of the logs.
for _noisy in ("botocore", "urllib3.connectionpool"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

LAMBDA_FIELD_NAME = "CDA-alert"
GENERIC_FAILURE = "No se pudo contactar el servicio de correo."


OUTCOME_ACCEPTED = "accepted"
OUTCOME_REJECTED = "rejected"
OUTCOME_UNKNOWN = "unknown"

# Errors raised AFTER the request left this machine: the Lambda may have run and sent the mail.
_UNKNOWN_ERRORS = ("ReadTimeoutError", "ConnectionClosedError")


@dataclass(frozen=True)
class DeliveryResult:
    ok: bool
    reason: Optional[str] = None  # short, safe-to-show reason when not ok
    # accepted | rejected | unknown. Left out by callers that build a result themselves: derived from `ok`.
    outcome: Optional[str] = None

    def __post_init__(self):
        if self.outcome is None:
            object.__setattr__(self, "outcome", OUTCOME_ACCEPTED if self.ok else OUTCOME_REJECTED)
        if self.outcome not in (OUTCOME_ACCEPTED, OUTCOME_REJECTED, OUTCOME_UNKNOWN):
            raise ValueError(f"unknown delivery outcome {self.outcome!r}")
        if self.ok != (self.outcome == OUTCOME_ACCEPTED):
            raise ValueError("a delivery is ok exactly when its outcome is accepted")

    @property
    def unknown(self) -> bool:
        """The request may have reached the mail service: never retry it automatically."""
        return self.outcome == OUTCOME_UNKNOWN


UNKNOWN_FAILURE = "El servicio de correo no respondió a tiempo; el correo pudo haber salido."


def unknown_result(reason: str = UNKNOWN_FAILURE) -> DeliveryResult:
    return DeliveryResult(False, reason, OUTCOME_UNKNOWN)


def build_payload(subject: str, html: str, recipients: Sequence[str]) -> str:
    inner = {
        "fieldName": LAMBDA_FIELD_NAME,
        "variables": {
            "sendCDAAlertEmailInput": {
                "mailTo": list(recipients),
                "mailSubject": subject,
                "mailText": html,
            }
        },
    }
    return json.dumps(inner)


def _region_from_arn(function_arn: str) -> Optional[str]:
    """`arn:aws:lambda:us-east-1:123456789012:function:name` -> `us-east-1`."""
    parts = function_arn.split(":")
    if len(parts) >= 6 and parts[0] == "arn" and parts[2] == "lambda" and parts[3]:
        return parts[3]
    return None


@lru_cache(maxsize=4)
def _client(region: Optional[str]):
    return boto3.client(
        "lambda",
        region_name=region,
        config=Config(
            connect_timeout=config.DEFAULT_LAMBDA_TIMEOUT[0],
            read_timeout=config.DEFAULT_LAMBDA_TIMEOUT[1],
            retries={"total_max_attempts": 1},  # a single attempt: no automatic re-invoke (duplicate emails)
        ),
    )


def _lambda_confirms_success(response: dict) -> bool:
    if response.get("StatusCode") != 200 or response.get("FunctionError"):
        return False
    stream = response.get("Payload")
    raw = stream.read() if stream is not None else b""
    if not raw:
        return True
    try:
        body = json.loads(raw)
    except ValueError:
        return True  # non-JSON payload: handler returned fine
    if isinstance(body, dict):
        if "errorMessage" in body or "errorType" in body or body.get("errors"):
            return False
        status = body.get("statusCode", 200)
        try:
            return int(status) == 200
        except (TypeError, ValueError):
            return False
    return True


DRY_RUN_REASON = "Modo de prueba: el correo no se envió (MAILING_TRANSPORT=dry-run)."

# Rehearsal guard (src/mailing/rehearsal.py): while set, the transport refuses any message with a recipient outside the
# set, whatever built the list. It is the LAST check before the Lambda, so no bug upstream can reach a client.
_ALLOWED_RECIPIENTS: ContextVar[Optional[frozenset]] = ContextVar("mailing_allowed_recipients", default=None)
RESTRICTED_REASON = "Ensayo: un destinatario no está en la lista permitida; el correo no se envió."


@contextmanager
def restricted_to(emails: Iterable[str]) -> Iterator[frozenset]:
    """Inside this block, :func:`send_email` sends only when every recipient is in ``emails`` (case ignored)."""
    allowed = frozenset(str(e).strip().lower() for e in emails if str(e).strip())
    if not allowed:
        raise ValueError("a restricted send needs at least one allowed recipient")
    token = _ALLOWED_RECIPIENTS.set(allowed)
    try:
        yield allowed
    finally:
        _ALLOWED_RECIPIENTS.reset(token)


def _outside_allowed(recipients: Sequence[str]) -> int:
    allowed = _ALLOWED_RECIPIENTS.get()
    if allowed is None:
        return 0
    return sum(1 for r in recipients if str(r).strip().lower() not in allowed)


def _dry_run(function: str, event: dict, recipients: int) -> DeliveryResult:
    """Cut-over check (Spec 3, change 3): the Lambda is invoked with ``InvocationType=DryRun`` (it verifies the
    permission and the parameters, sends nothing). Always ``rejected``, so no record ever says ``sent``."""
    try:
        response = _client(_region_from_arn(function)).invoke(FunctionName=function, InvocationType="DryRun",
                                                              Payload=json.dumps(event).encode("utf-8"))
        reachable = response.get("StatusCode") == 204
    except Exception as exc:  # noqa: BLE001
        logger.warning("mailing: DRY RUN, the Lambda is NOT reachable (%s)", type(exc).__name__)
        return DeliveryResult(False, DRY_RUN_REASON, OUTCOME_REJECTED)
    logger.warning("mailing: DRY RUN, nothing sent (recipients=%d, lambda reachable=%s)", recipients, reachable)
    return DeliveryResult(False, DRY_RUN_REASON, OUTCOME_REJECTED)


def send_email(subject: str, html: str, recipients: Sequence[str]) -> DeliveryResult:
    """Send one message to all `recipients` through the Lambda. Never raises."""
    function = config.get_lambda_function_name()
    if not function:
        logger.error("mailing: LAMBDA_FUNCTION_NAME is not configured")
        return DeliveryResult(False, "El servicio de correo no está configurado.")
    if not recipients:
        return DeliveryResult(False, "No hay destinatarios.")
    outside = _outside_allowed(recipients)
    if outside:
        logger.error("mailing: send REFUSED by the rehearsal guard (%d recipient(s) outside the allowed list)", outside)
        return DeliveryResult(False, RESTRICTED_REASON, OUTCOME_REJECTED)

    event = {"body": build_payload(subject, html, recipients)}
    if config.dry_run_transport():
        return _dry_run(function, event, len(recipients))
    try:
        response = _client(_region_from_arn(function)).invoke(
            FunctionName=function,
            InvocationType="RequestResponse",
            Payload=json.dumps(event).encode("utf-8"),
        )
        confirmed = _lambda_confirms_success(response)
    except ClientError as exc:
        # Error code only (e.g. AccessDeniedException): str(exc) would carry the ARN.
        code = exc.response.get("Error", {}).get("Code", "unknown")
        logger.warning("mailing: Lambda invoke failed (%s)", code)
        return DeliveryResult(False, GENERIC_FAILURE)
    except BotoCoreError as exc:
        name = type(exc).__name__  # e.g. ReadTimeoutError, EndpointConnectionError, NoCredentialsError
        if name in _UNKNOWN_ERRORS:
            # The invoke left this machine and no answer came back: the Lambda may have sent the mail.
            logger.error("mailing: Lambda invoke outcome UNKNOWN (%s): the mail may have been sent; never retried", name)
            return unknown_result()
        # ConnectTimeoutError, EndpointConnectionError, NoCredentialsError ...: the request never reached the Lambda.
        logger.warning("mailing: Lambda invoke failed (%s)", name)
        if "Timeout" in name:
            return DeliveryResult(False, "El servicio de correo no respondió a tiempo.")
        return DeliveryResult(False, GENERIC_FAILURE)

    if confirmed:
        return DeliveryResult(True)
    logger.warning("mailing: Lambda did not confirm success (HTTP %s)", response.get("StatusCode"))
    return DeliveryResult(False, "El servicio de correo rechazó el envío.")
