from secrets import compare_digest
from typing import Annotated

from fastapi import HTTPException, Request, Security
from fastapi.security import APIKeyHeader

api_key = APIKeyHeader(name="X-API-Key", scheme_name="DispatcherKey", auto_error=False)


def require_reviewer(
    request: Request, token: Annotated[str | None, Security(api_key)]
) -> str:
    settings = request.app.state.settings
    expected = settings.reviewer_api_key.get_secret_value()
    reviewer = settings.reviewer_id.strip()
    if not expected.strip() or not reviewer or token is None or not compare_digest(
        token.encode(), expected.encode()
    ):
        raise HTTPException(status_code=401, detail="Dispatcher API key required")
    return reviewer
