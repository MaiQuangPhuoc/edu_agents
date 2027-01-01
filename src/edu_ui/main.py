"""EDUAGENT UI standalone FastAPI entrypoint.
Run at repository root: uvicorn src.edu_ui.main:app --reload --port 8001
QA, Exam and Planning graphs are lazy-loaded by workflow_api.
The retired QA-only endpoint reports stale browser bundles explicitly.
"""
from pathlib import Path
from contextlib import asynccontextmanager, suppress
import asyncio
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi import Request, Form
from pydantic import BaseModel, Field
from urllib.parse import quote
from starlette.middleware.sessions import SessionMiddleware

from dotenv import load_dotenv
BASE = Path(__file__).resolve().parent
load_dotenv(BASE.parents[1] / ".env", encoding="utf-8-sig", override=False)
@asynccontextmanager
async def ui_lifespan(app):
    from src.edu_ui.workflow_engine import engine
    warmup = asyncio.create_task(engine.warmup())
    try:
        yield
    finally:
        if not warmup.done():
            warmup.cancel()
        with suppress(asyncio.CancelledError):
            await warmup

app = FastAPI(title="EDUAGENT UI", lifespan=ui_lifespan)
app.mount("/ui-static", StaticFiles(directory=BASE / "static"), name="ui-static")
# Read-only frontend fixtures. No new learning-data API.
app.mount("/ui-demo", StaticFiles(directory=BASE / "demo_data"), name="ui-demo")
templates = Jinja2Templates(directory=str(BASE / "templates"))

from src.edu_ui.auth import initialize, get_user, touch_user, save_class_level, save_plan, register_email, login_email, create_captcha, validate_captcha, AUTH_REQUIRED, SESSION_SECRET, COOKIE_SECURE, SESSION_MAX_AGE
initialize()

@app.middleware("http")
async def auth_guard(request: Request, call_next):
    path = request.url.path
    public = (
        path in ("/login", "/auth/google", "/auth/google/callback", "/auth/logout",
                 "/auth/login", "/auth/register", "/auth/captcha", "/auth/guest",
                 "/api/ui/health")
        or path.startswith("/ui-static/")
        or path.startswith("/ui-demo/")
    )
    user_id = request.session.get("user_id") if hasattr(request, "session") else None
    if user_id:
        touch_user(user_id)
        request.state.user = get_user(user_id)
    guest = request.session.get("guest") is True
    if AUTH_REQUIRED and not user_id and not guest and not public:
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Hãy đăng nhập bằng Google."}, status_code=401)
        return RedirectResponse("/login", status_code=302)
    return await call_next(request)

app.add_middleware(SessionMiddleware, secret_key=SESSION_SECRET,
                   session_cookie="eduagent_session", same_site="lax",
                   https_only=COOKIE_SECURE,
                   max_age=SESSION_MAX_AGE)

class ChatInput(BaseModel):
    session_id: str | None = None
    message: str = Field(min_length=1, max_length=15000)

@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(
        request=request, name="chat.html", context={"active_page": "chat"}
    )

@app.get("/login", response_class=HTMLResponse)
def login(request: Request):
    if request.session.get("user_id"):
        return RedirectResponse("/", status_code=302)
    captcha_question = create_captcha(request)
    return templates.TemplateResponse(request=request, name="login.html",
                                      context={"error": request.query_params.get("error"),
                                               "captcha_question": captcha_question})

@app.get("/auth/captcha")
def captcha_route(request: Request):
    return {"question": create_captcha(request)}

@app.get("/auth/guest")
def guest_route(request: Request):
    request.session.clear()
    request.session["guest"] = True
    return RedirectResponse("/", status_code=302)

from src.edu_ui.auth import google_login, google_callback, logout
@app.get("/auth/google")
def google_get_route():
    return RedirectResponse("/login", status_code=302)

@app.post("/auth/google", name="google_login")
async def google_login_route(request: Request, captcha: str = Form(...)):
    if not validate_captcha(request, captcha):
        return RedirectResponse("/login?error=captcha", status_code=302)
    return await google_login(request)

@app.get("/auth/google/callback", name="google_callback")
async def google_callback_route(request: Request):
    return await google_callback(request)

@app.get("/auth/logout")
def logout_route(request: Request):
    return logout(request)

@app.post("/auth/register")
def register_route(request: Request, name: str = Form(...), email: str = Form(...),
                   password: str = Form(...), captcha: str = Form(...)):
    if not validate_captcha(request, captcha):
        return RedirectResponse("/login?error=captcha", status_code=302)
    try:
        user = register_email(name, email, password)
    except ValueError as error:
        return RedirectResponse(f"/login?error=register&message={quote(str(error))}", status_code=302)
    request.session.clear()
    request.session["user_id"] = user["id"]
    request.session["email"] = user["email"]
    return RedirectResponse("/", status_code=302)

@app.post("/auth/login")
def login_route(request: Request, email: str = Form(...), password: str = Form(...),
                captcha: str = Form(...)):
    if not validate_captcha(request, captcha):
        return RedirectResponse("/login?error=captcha", status_code=302)
    try:
        user = login_email(email, password)
    except ValueError:
        return RedirectResponse("/login?error=bad_login", status_code=302)
    request.session.clear()
    request.session["user_id"] = user["id"]
    request.session["email"] = user["email"]
    return RedirectResponse("/", status_code=302)

@app.get("/api/auth/me")
def auth_me(request: Request):
    user = request.state.user if hasattr(request.state, "user") else None
    if not user:
        return JSONResponse({"detail": "Hãy đăng nhập bằng Google."}, status_code=401)
    return user

@app.post("/api/auth/class")
def auth_class(request: Request):
    user_id = request.session.get("user_id")
    if not user_id:
        return JSONResponse({"detail": "Hãy đăng nhập bằng Google."}, status_code=401)
    class_level = request.query_params.get("class_level", "").strip()
    save_class_level(user_id, class_level)
    return {"class_level": class_level}

@app.post("/api/auth/plan")
def auth_plan(request: Request, plan: str = Form(...)):
    user_id = request.session.get("user_id")
    if not user_id:
        return JSONResponse({"detail": "Hãy đăng nhập để chọn gói."}, status_code=401)
    try:
        value = save_plan(user_id, plan)
    except ValueError as error:
        return JSONResponse({"detail": str(error)}, status_code=422)
    return {"plan": value}

@app.post("/api/ui/chat")
async def legacy_chat(body: ChatInput):
    # A stale browser bundle must not silently use the retired QA-only proxy.
    raise HTTPException(status_code=409, detail=(
        "Trình duyệt đang dùng giao diện chat cũ. Nhấn Ctrl+F5; nếu vẫn lỗi, "
        "cập nhật đủ chat.html, chat.js và workflow.js trong src/edu_ui."
    ))

@app.get("/api/ui/health")
def health():
    return {"status": "ok", "ui_version": "student-ui-9",
            "workflow_api": "/api/ui/workflows", "project_root": str(BASE.parents[1])}

@app.middleware("http")
async def fresh_ui_assets(request: Request, call_next):
    response = await call_next(request)
    captcha_token = getattr(request.state, "captcha_token", None)
    if captcha_token:
        response.set_cookie(
            "eduagent_captcha",
            captcha_token,
            max_age=600,
            httponly=True,
            samesite="lax",
            secure=COOKIE_SECURE,
        )
    if request.url.path.startswith("/ui-static/") or response.headers.get("content-type", "").startswith("text/html"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


# Book-name registration endpoints (without RAG ingestion)
from src.edu_ui.book_api import router as book_router
app.include_router(book_router)

@app.get("/documents", response_class=HTMLResponse)
def documents_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="documents.html", context={"active_page": "documents"}
    )

# Exams UI and data endpoints
from src.edu_ui.exam_api import router as exam_router
app.include_router(exam_router)

@app.get("/exams", response_class=HTMLResponse)
def exams_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="exams.html", context={"active_page": "exams"}
    )

# Versioned roadmap library and persistent session completion
from src.edu_ui.roadmap_api import router as roadmap_router
app.include_router(roadmap_router)

@app.get("/roadmap", response_class=HTMLResponse)
def roadmap_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="roadmap_library.html", context={"active_page": "roadmap"}
    )

# Student profile uses the canonical planning StudentModel schema.
from src.edu_ui.profile_api import router as profile_router
app.include_router(profile_router)

from src.edu_ui.community_api import router as community_router
app.include_router(community_router)

@app.get("/community", response_class=HTMLResponse)
def community_page(request: Request):
    return templates.TemplateResponse(request=request, name="community.html",
                                      context={"active_page": "community"})

@app.get("/plans", response_class=HTMLResponse)
def plans_page(request: Request):
    return templates.TemplateResponse(request=request, name="plans.html",
                                      context={"active_page": "plans"})

@app.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="profile.html", context={"active_page": "profile"}
    )


# Real graph workflows are lazy-loaded; this UI needs only one server process.
from src.edu_ui.workflow_api import router as workflow_router
app.include_router(workflow_router)

@app.get("/study", response_class=HTMLResponse)
def study_page(request: Request):
    return templates.TemplateResponse(request=request, name="study.html", context={"active_page": "chat"})

@app.get("/schedule", response_class=HTMLResponse)
def schedule_page(request: Request):
    return templates.TemplateResponse(request=request, name="schedule.html", context={"active_page": "schedule"})


@app.get("/progress", response_class=HTMLResponse)
def progress_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="progress.html", context={"active_page": "progress"}
    )
