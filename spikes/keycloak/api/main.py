"""Stand-in for the planned API: the OIDC code flow of ADR-0013 section 4 and a
slow endpoint. Spike code only."""

import asyncio
import os
import secrets

import psycopg  # noqa: F401  (loaded so that idle memory is closer to the real API)
import sqlalchemy  # noqa: F401
from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

PUBLIC_URL = os.environ["PUBLIC_URL"]
COOKIE = "hr_session"

app = FastAPI()
app.add_middleware(
    SessionMiddleware,
    secret_key=os.environ["SESSION_SECRET"],
    session_cookie="oidc_state",
    https_only=PUBLIC_URL.startswith("https://"),
)

oauth = OAuth()
oauth.register(
    "kc",
    client_id="hr-api",
    client_secret=os.environ["API_CLIENT_SECRET"],
    # Internal address: discovery must return internal token and JWKS URLs but
    # the public issuer and authorization URL.
    issuer=os.environ["ISSUER"],
    server_metadata_url="http://keycloak:8080/auth/realms/hr/.well-known/openid-configuration",
    client_kwargs={"scope": "openid", "code_challenge_method": "S256"},
)
sessions: dict[str, dict] = {}


@app.get("/spike/health")
def health():
    return {"ok": True}


@app.get("/spike/login")
async def login(request: Request):
    return await oauth.kc.authorize_redirect(request, f"{PUBLIC_URL}/spike/callback")


@app.get("/spike/callback")
async def callback(request: Request):
    try:
        token = await oauth.kc.authorize_access_token(request)
    except OAuthError as e:
        return JSONResponse({"error": e.error, "description": e.description}, 400)
    sid = secrets.token_urlsafe(32)
    sessions[sid] = dict(token["userinfo"])
    res = RedirectResponse(f"{PUBLIC_URL}/spike/me", 303)
    res.set_cookie(
        COOKIE, sid, httponly=True, samesite="lax", secure=PUBLIC_URL.startswith("https://")
    )
    return res


@app.get("/spike/me")
def me(request: Request):
    claims = sessions.get(request.cookies.get(COOKIE, ""))
    return JSONResponse(claims or {"error": "no session"}, 200 if claims else 401)


@app.api_route("/spike/headers", methods=["GET", "POST"])
def headers(request: Request):
    return {"peer": request.client.host, "headers": dict(request.headers)}


@app.post("/spike/slow")
async def slow(request: Request, seconds: float):
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
    await asyncio.sleep(seconds)
    return {"slept": seconds, "bytes": size}
