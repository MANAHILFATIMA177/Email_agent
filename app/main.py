import contextlib
import hmac
import logging

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.responses import JSONResponse

from app import gmail, queries
from app.config import settings
from app.mcp_server import build_server, transport_security
from app.models import init_db
from app.scheduler import build_scheduler
from app.schemas import CategoryFix, EmailOut, TriageStats
from app.triage import run_triage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)

bearer = HTTPBearer(auto_error=False, description="Only needed when API_TOKEN is set")


def _token_ok(supplied: str) -> bool:
    return hmac.compare_digest(supplied.encode(), settings.api_token.encode())


def require_token(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> None:
    if not settings.api_token:
        return
    if creds is None or not _token_ok(creds.credentials):
        raise HTTPException(401, "Invalid or missing bearer token", headers={"WWW-Authenticate": "Bearer"})


class McpAuthMiddleware:
    """Same bearer-token rule for the /mcp endpoint (it is mounted outside FastAPI's routes)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/mcp") and settings.api_token:
            auth = dict(scope["headers"]).get(b"authorization", b"").decode()
            scheme, _, supplied = auth.partition(" ")
            if scheme.lower() != "bearer" or not _token_ok(supplied):
                resp = JSONResponse(
                    {"detail": "Unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
                )
                return await resp(scope, receive, send)
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    mcp_server = build_server() if settings.enable_mcp_http else None
    mcp_http_app = (
        # Stateless: no session to lose when the service restarts.
        mcp_server.streamable_http_app(
            stateless_http=True, json_response=True, transport_security=transport_security()
        )
        if mcp_server
        else None
    )

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db()
        if not settings.api_token:
            log.warning("API_TOKEN is empty: the API and /mcp are open to anything that can reach this port.")
        scheduler = None
        if settings.enable_scheduler:
            scheduler = build_scheduler()
            scheduler.start()
            log.info("Scheduler started: checking Gmail every %d min", settings.poll_interval_minutes)
        try:
            async with contextlib.AsyncExitStack() as stack:
                if mcp_server is not None:
                    await stack.enter_async_context(mcp_server.session_manager.run())
                yield
        finally:
            if scheduler:
                scheduler.shutdown(wait=False)

    app = FastAPI(title="Email Triage Agent", lifespan=lifespan)
    app.add_middleware(McpAuthMiddleware)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    api = APIRouter(dependencies=[Depends(require_token)])

    @api.get("/status")
    def status():
        """Last run, last error, totals. Check this first if emails stop being processed."""
        return queries.status()

    @api.post("/triage", response_model=TriageStats)
    def triage(limit: int = Query(10, ge=1, le=30)):
        """Run a pass right now (the scheduler already does this every few minutes)."""
        try:
            return run_triage(limit)
        except gmail.AUTH_ERRORS as exc:
            raise HTTPException(503, f"Google login needs renewing: run `python -m app.gmail auth` ({exc})")

    @api.get("/emails", response_model=list[EmailOut])
    def list_emails(
        category: str | None = None,
        min_urgency: int = Query(1, ge=1, le=5),
        limit: int = Query(50, ge=1, le=200),
    ):
        return queries.list_emails(category, min_urgency, limit)

    @api.get("/emails/{email_id}", response_model=EmailOut)
    def get_email(email_id: int):
        e = queries.get_email(email_id)
        if not e:
            raise HTTPException(404, "Email not found")
        return queries.to_out(e)

    @api.patch("/emails/{email_id}/category", response_model=EmailOut)
    def fix_category(email_id: int, body: CategoryFix):
        """Correct the AI. Updates the Gmail label and teaches future classifications."""
        out = queries.correct_category(email_id, body.category)
        if out is None:
            raise HTTPException(404, "Email not found")
        return out

    @api.get("/digest", response_model=list[EmailOut])
    def digest(hours: int = Query(24, ge=1, le=168)):
        """Everything from the last N hours that is not 'ignore', most urgent first."""
        return queries.digest(hours)

    app.include_router(api)

    if mcp_http_app is not None:
        # Mounted last so every route above wins; this only catches /mcp.
        app.mount("/", mcp_http_app)

    return app


app = create_app()
