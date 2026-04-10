import asyncio
from contextlib import asynccontextmanager
import errno
import json
import mimetypes
import os
import re
import time
from pathlib import Path
from urllib.parse import quote

from dotenv import load_dotenv

# Always load .env from the application folder first (stable across services, Task Scheduler, etc.).
# Fallback to current working directory so local dev behavior remains unchanged.
_APP_DIR = Path(__file__).resolve().parent
load_dotenv(_APP_DIR / ".env", override=False)
load_dotenv(override=False)

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware
from sqlalchemy.orm import Session, joinedload
from database import engine, Base, SessionLocal, get_db, run_safe_migrations

# Import routers
from routers import audit, auth, checklists, dashboard, execution, masters, push, tasks

try:
    from routers import admin_tools
except ImportError:
    admin_tools = None

try:
    from routers import reports 
except ImportError:
    reports = None

from services.scheduler import start_scheduler 
from utils.security import get_password_hash
from utils.permissions import require_permission
from utils.jinja_display import register_display_format_filters

try:
    from utils.logger import app_logger 
except ImportError:
    import logging
    app_logger = logging.getLogger("dummy")


def _is_production() -> bool:
    return os.getenv("ZASHPAL_ENV", "").strip().lower() in ("production", "prod")


def _resolve_session_secret_key() -> str:
    key = (os.getenv("SESSION_SECRET_KEY") or "").strip()
    if key:
        return key
    if _is_production():
        raise RuntimeError(
            "SESSION_SECRET_KEY is required when ZASHPAL_ENV is production (or prod)."
        )
    app_logger.warning(
        "SESSION_SECRET_KEY is not set; using insecure legacy default for local dev only."
    )
    return "zashpal_super_secret_key_2026"


def _resolve_first_admin_plain_password() -> str:
    pw = (os.getenv("FIRST_ADMIN_PASSWORD") or "").strip()
    if pw:
        return pw
    if _is_production():
        raise RuntimeError(
            "FIRST_ADMIN_PASSWORD is required when the database is empty and ZASHPAL_ENV is production (or prod)."
        )
    app_logger.warning(
        "FIRST_ADMIN_PASSWORD is not set; first Super Admin password defaults to 'admin' (change after login)."
    )
    return "admin"


# Import models
import models.hierarchy
import models.users
import models.checklists
import models.departments
import models.clusters
import models.designations
import models.staff_tasks
import models.asops
import models.notification_control
import models.notification_dispatch_log
import models.mobile_push
try:
    import models.settings 
except ImportError:
    pass
import models.web_push
import models.staff_audits

# Auto-Directory Creation
os.makedirs("uploads/photos", exist_ok=True) 
os.makedirs("uploads/pdfs", exist_ok=True)
os.makedirs("uploads/staff_task_proofs", exist_ok=True)
os.makedirs("uploads/audit_photos", exist_ok=True)
os.makedirs("static", exist_ok=True)
os.makedirs("logs", exist_ok=True)       
os.makedirs("archives", exist_ok=True)   
os.makedirs("backups", exist_ok=True)    

Base.metadata.create_all(bind=engine)
run_safe_migrations()


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_first_admin()
    ensure_default_designations()
    start_scheduler()
    _silence_windows_asyncio_connection_reset()
    yield


app = FastAPI(title="ZASHPAL Arcade Ops Engine", version="2.0", lifespan=lifespan)


def _is_benign_windows_socket_shutdown(exc: BaseException | None) -> bool:
    """Peer closed socket (browser, PWA); harmless on Windows Proactor loop."""
    if exc is None:
        return False
    if isinstance(exc, (ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):
        return True
    if isinstance(exc, OSError):
        if getattr(exc, "winerror", None) == 10054:
            return True
        e = getattr(exc, "errno", None)
        if e in (errno.ECONNRESET, errno.EPIPE, errno.ECONNABORTED, 10054):
            return True
    cause = getattr(exc, "__cause__", None)
    if cause is not None and cause is not exc:
        return _is_benign_windows_socket_shutdown(cause)
    return False


_win_asyncio_handler_installed = False


def _silence_windows_asyncio_connection_reset() -> None:
    """Avoid spammy tracebacks when clients drop TLS connections (browser tab, SW, refresh)."""
    global _win_asyncio_handler_installed
    if os.name != "nt" or _win_asyncio_handler_installed:
        return
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()

    def _handler(loop, context):
        exc = context.get("exception")
        if _is_benign_windows_socket_shutdown(exc):
            return
        if previous is not None:
            previous(loop, context)
        else:
            loop.default_exception_handler(context)

    loop.set_exception_handler(_handler)
    _win_asyncio_handler_installed = True


@app.middleware("http")
async def _ensure_windows_asyncio_reset_handler(request: Request, call_next):
    """Fallback if startup order ever skips the handler; cheap after first request."""
    if os.name == "nt" and not _win_asyncio_handler_installed:
        try:
            _silence_windows_asyncio_connection_reset()
        except RuntimeError:
            pass
    return await call_next(request)


# =================================================================
# EXCEPTION HANDLERS 
# =================================================================
def _is_json_api_path(path: str) -> bool:
    """XHR/fetch JSON endpoints must not be turned into HTML redirects (breaks content-type checks)."""
    return (
        path.startswith("/tasks/api/")
        or path.startswith("/checklists/api/")
        or path.startswith("/push/api/")
        or path.startswith("/execution/submit-staff-task/")
        or (path.startswith("/execution/staff-task/") and "/extended-due" in path)
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if _is_json_api_path(request.url.path):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    if exc.status_code == 401:
        return RedirectResponse(url="/?error=Unauthorized", status_code=303)
    if exc.status_code == 404:
        return templates.TemplateResponse(request, "base.html", {"request": request, "title": "404 - Not Found"})
    return RedirectResponse(url=f"/dashboard?error={exc.detail}", status_code=303)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    app_logger.error(f"Global Error: {request.url} - {str(exc)}", exc_info=True)
    if _is_json_api_path(request.url.path):
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})
    return RedirectResponse(url="/dashboard?error=InternalServerError", status_code=303)


# =================================================================
# STARTUP LOGIC
# =================================================================
def create_first_admin():
    db = SessionLocal()
    from models.users import User
    if db.query(User).count() == 0:
        admin = User(
            name="Super Admin", 
            email="admin@zashpal.com", 
            hashed_password=get_password_hash(_resolve_first_admin_plain_password()),
            login_id="EMP0001",
            role="Super Admin",
            is_active=True,
            # Keep bootstrap admin accessible from every login surface on fresh DBs.
            enable_browser_access=True,
            enable_pwa_access=True,
            enable_mobile_app_access=True,
            enable_mobile_browser_access=True,
        )
        db.add(admin)
        db.commit()
    else:
        admin = db.query(User).filter(User.id == 1).first()
        if admin and not admin.login_id:
            admin.login_id = "EMP0001"
            db.commit()
    db.close()


def ensure_default_designations():
    db = SessionLocal()
    from models.users import User
    from models.designations import Designation

    default_designations = {
        "Super Admin",
        "Brand Head",
        "Cluster Manager",
        "Store Manager",
        "Associate"
    }
    user_roles = {
        item[0].strip()
        for item in db.query(User.role).filter(User.role.isnot(None)).distinct().all()
        if item[0] and item[0].strip()
    }
    required_designations = default_designations.union(user_roles)

    existing_designations = {
        item.name.lower(): item
        for item in db.query(Designation).all()
        if item.name
    }

    def default_flags_for_role(role_name: str) -> dict[str, bool]:
        name = role_name.strip()
        is_super = name == "Super Admin"
        is_admin = name in {"Super Admin", "Brand Head", "Cluster Manager"}

        if is_super:
            return {
                "is_admin": True,
                "is_super_admin": True,
                "can_view_dashboard": True,
                "can_view_execution": True,
                "can_execute_checklists": True,
                "can_assign_checklists": True,
                "can_view_reports": True,
                "can_export_reports": True,
                "can_view_sops": True,
                "can_view_capa": True,
                "can_manage_checklist_designations": True,
                "can_manage_checklist_departments": True,
                "can_manage_checklist_clusters": True,
                "can_manage_checklist_templates": True,
                "can_manage_store_master": True,
                "can_manage_staff_master": True,
                "can_manage_employee_hierarchy": True,
                "can_manage_user_roles": True,
                "can_view_admin_logs": True,
                "can_manage_admin_settings": True,
                "can_manage_database_tools": True,
            }

        if name in {"Brand Head", "Cluster Manager"}:
            return {
                "is_admin": True,
                "is_super_admin": False,
                "can_view_dashboard": True,
                "can_view_execution": True,
                "can_execute_checklists": True,
                "can_assign_checklists": True,
                "can_view_reports": True,
                "can_export_reports": True,
                "can_view_sops": True,
                "can_view_capa": True,
                "can_manage_checklist_designations": True,
                "can_manage_checklist_departments": True,
                "can_manage_checklist_clusters": True,
                "can_manage_checklist_templates": True,
                "can_manage_store_master": True,
                "can_manage_staff_master": True,
                "can_manage_employee_hierarchy": True,
                "can_manage_user_roles": True,
                "can_view_admin_logs": True,
                "can_manage_admin_settings": True,
                "can_manage_database_tools": True,
            }

        if name in {"Store Manager", "Associate"}:
            return {
                "is_admin": False,
                "is_super_admin": False,
                "can_view_dashboard": True,
                "can_view_execution": True,
                "can_execute_checklists": True,
                "can_assign_checklists": False,
                "can_view_reports": True,
                "can_export_reports": False,
                "can_view_sops": True,
                "can_view_capa": False,
                "can_manage_checklist_designations": False,
                "can_manage_checklist_departments": False,
                "can_manage_checklist_clusters": False,
                "can_manage_checklist_templates": False,
                "can_manage_store_master": False,
                "can_manage_staff_master": False,
                "can_manage_employee_hierarchy": False,
                "can_manage_user_roles": False,
                "can_view_admin_logs": False,
                "can_manage_admin_settings": False,
                "can_manage_database_tools": False,
            }

        # Fallback: deny by default
        return {
            "is_admin": is_admin,
            "is_super_admin": is_super,
        }

    for designation_name in sorted(required_designations):
        existing = existing_designations.get(designation_name.lower())
        if existing:
            continue
        flags = default_flags_for_role(designation_name)
        db.add(
            Designation(
                name=designation_name,
                is_active=True,
                is_admin=bool(flags.get("is_admin", False)),
                is_super_admin=bool(flags.get("is_super_admin", False)),
                can_view_dashboard=bool(flags.get("can_view_dashboard", False)),
                can_view_execution=bool(flags.get("can_view_execution", False)),
                can_execute_checklists=bool(flags.get("can_execute_checklists", False)),
                can_assign_checklists=bool(flags.get("can_assign_checklists", False)),
                can_view_reports=bool(flags.get("can_view_reports", False)),
                can_export_reports=bool(flags.get("can_export_reports", False)),
                can_view_sops=bool(flags.get("can_view_sops", False)),
                can_view_capa=bool(flags.get("can_view_capa", False)),
                can_manage_checklist_designations=bool(flags.get("can_manage_checklist_designations", False)),
                can_manage_checklist_departments=bool(flags.get("can_manage_checklist_departments", False)),
                can_manage_checklist_clusters=bool(flags.get("can_manage_checklist_clusters", False)),
                can_manage_checklist_templates=bool(flags.get("can_manage_checklist_templates", False)),
                can_manage_store_master=bool(flags.get("can_manage_store_master", False)),
                can_manage_staff_master=bool(flags.get("can_manage_staff_master", False)),
                can_manage_employee_hierarchy=bool(flags.get("can_manage_employee_hierarchy", False)),
                can_manage_user_roles=bool(flags.get("can_manage_user_roles", False)),
                can_view_admin_logs=bool(flags.get("can_view_admin_logs", False)),
                can_manage_admin_settings=bool(flags.get("can_manage_admin_settings", False)),
                can_manage_database_tools=bool(flags.get("can_manage_database_tools", False)),
            )
        )

    db.commit()
    db.close()


app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")
templates = Jinja2Templates(directory="templates")
register_display_format_filters(templates.env)


def _path_skips_permission_db_refresh(path: str) -> bool:
    """Static/PWA assets do not need user+designation queries on every request."""
    if path.startswith("/static/") or path.startswith("/uploads/"):
        return True
    if path in ("/sw.js", "/manifest.webmanifest", "/favicon.ico", "/health"):
        return True
    return False


def _is_mobile_client(request: Request) -> bool:
    """Best-effort mobile detection for enforcing mobile-only restrictions."""
    ch_mobile = (request.headers.get("sec-ch-ua-mobile") or "").strip().lower()
    if ch_mobile in {"?1", "1", "true"}:
        return True
    if ch_mobile in {"?0", "0", "false"}:
        return False

    ua = (request.headers.get("user-agent") or "").lower()
    return bool(
        re.search(
            r"android|iphone|ipod|webos|blackberry|bb\d+|meego|mobile|tablet|ipad|playbook|silk|kindle|iemobile|opera mini|opera mobi",
            ua,
        )
    )


def _resolve_upload_file_path(web_path: str) -> str:
    raw = (web_path or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="Missing file path.")
    if not raw.startswith("/uploads/"):
        raise HTTPException(status_code=400, detail="Invalid upload path.")
    rel = raw.lstrip("/").replace("/", os.sep)
    normalized = os.path.normpath(rel)
    if not normalized.startswith(f"uploads{os.sep}"):
        raise HTTPException(status_code=400, detail="Unsafe upload path.")
    abs_path = os.path.abspath(normalized)
    uploads_root = os.path.abspath("uploads")
    if not abs_path.startswith(uploads_root + os.sep):
        raise HTTPException(status_code=400, detail="Path traversal blocked.")
    if not os.path.exists(abs_path) or not os.path.isfile(abs_path):
        raise HTTPException(status_code=404, detail="File not found.")
    return abs_path


# Rebuilding full session permission flags hits DB + JSON merge per navigation; hard refresh (Ctrl+F5)
# still runs HTML but static assets are skipped below — so this throttle is the main win for snappy UI.
SESSION_PERMS_REFRESH_INTERVAL_SEC = 90.0


@app.middleware("http")
async def refresh_permission_session(request: Request, call_next):
    # Session may be unavailable for some middleware ordering paths.
    if "session" not in request.scope:
        return await call_next(request)

    if _path_skips_permission_db_refresh(request.url.path):
        return await call_next(request)

    user_id = request.session.get("user_id")
    user_email = request.session.get("user_email")
    if user_id or user_email:
        last = request.session.get("perms_refreshed_at")
        now = time.time()
        if last is not None:
            try:
                if (now - float(last)) < SESSION_PERMS_REFRESH_INTERVAL_SEC:
                    return await call_next(request)
            except (TypeError, ValueError):
                pass
        db = SessionLocal()
        try:
            from models.users import User
            from utils.permissions import build_session_permissions
            user = None
            if user_id:
                user = db.query(User).filter(User.id == user_id, User.is_active == True).first()
            if not user and user_email:
                user = (
                    db.query(User)
                    .filter(User.email == user_email, User.is_active == True)
                    .first()
                )
            if user:
                request.session["user_id"] = user.id
                request.session["user_email"] = user.email
                request.session["user_role"] = user.role
                request.session.update(build_session_permissions(db, user))
                request.session["perms_refreshed_at"] = now
        finally:
            db.close()
    return await call_next(request)


@app.middleware("http")
async def cache_static_middleware(request: Request, call_next):
    """Browser refresh: reuse CSS/JS from cache instead of revalidating every asset."""
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=86400"
    elif path in ("/sw.js", "/manifest.webmanifest"):
        response.headers["Cache-Control"] = "public, max-age=1800"
    return response


@app.middleware("http")
async def block_mobile_file_downloads(request: Request, call_next):
    """Mobile app usage policy: allow view-only, deny file downloads."""
    if _is_mobile_client(request) and request.url.path.startswith("/uploads/"):
        view_url = "/view-file?path=" + quote(request.url.path, safe="")
        return RedirectResponse(url=view_url, status_code=307)

    response = await call_next(request)
    if not _is_mobile_client(request):
        return response

    disposition = (response.headers.get("content-disposition") or "").lower()
    if "attachment" not in disposition:
        return response

    if _is_json_api_path(request.url.path):
        return JSONResponse(
            status_code=403,
            content={"detail": "Download is blocked on mobile. View-only access is enabled."},
        )

    return RedirectResponse(url="/dashboard?error=MobileDownloadBlocked", status_code=303)


@app.get("/view-file")
async def view_uploaded_file_inline(
    path: str = Query(..., description="Web path under /uploads/..."),
):
    abs_path = _resolve_upload_file_path(path)
    guessed_type, _ = mimetypes.guess_type(abs_path)
    media_type = guessed_type or "application/octet-stream"
    filename = os.path.basename(abs_path)
    safe_filename = quote(filename)
    return FileResponse(
        abs_path,
        media_type=media_type,
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{safe_filename}",
            "Cache-Control": "no-store, max-age=0",
            "X-Content-Type-Options": "nosniff",
            "X-Download-Options": "noopen",
        },
    )


# =================================================================
# UI ROUTES FIX (SIDEBAR LINKS)
# =================================================================
@app.get("/sops")
async def sops_page(request: Request, _: object = Depends(require_permission("view_sops"))):
    return templates.TemplateResponse(request, "sops.html", {"request": request, "title": "Security"})

@app.get("/capa")
async def capa_page(request: Request, _: object = Depends(require_permission("view_capa"))):
    return RedirectResponse(url="/dashboard", status_code=303)


def get_master_setup_context(db: Session):
    from models.hierarchy import Store
    from models.designations import Designation
    from models.users import User

    stores = db.query(Store).order_by(Store.store_name.asc()).all()
    designations = db.query(Designation).filter(
        Designation.is_active == True
    ).order_by(
        Designation.name.asc()
    ).all()
    staff_members = db.query(User).options(
        joinedload(User.store),
        joinedload(User.manager)
    ).filter(
        User.is_active == True
    ).order_by(User.name.asc()).all()

    manager_options = db.query(User).filter(
        User.is_active == True
    ).order_by(User.name.asc()).all()

    designation_perm_by_name: dict[str, dict] = {}
    for d in designations:
        try:
            parsed = json.loads(d.permissions_json or "{}")
            designation_perm_by_name[d.name] = parsed if isinstance(parsed, dict) else {}
        except Exception:
            designation_perm_by_name[d.name] = {}

    return {
        "stores": stores,
        "designations": designations,
        "staff_members": staff_members,
        "manager_options": manager_options,
        "designation_perm_by_name": designation_perm_by_name,
    }


@app.get("/masters")
async def masters_page(request: Request):
    if not request.session.get("user_id") and not request.session.get("user_email"):
        return RedirectResponse(url="/", status_code=303)
    return RedirectResponse(url="/masters/store", status_code=303)


@app.get("/masters/store")
async def masters_store_page(request: Request, db: Session = Depends(get_db), _: object = Depends(require_permission("manage_store_master"))):

    context = get_master_setup_context(db)
    return templates.TemplateResponse(
        request,
        "masters_store.html",
        {
            "request": request,
            "title": "Master Setup - Add New Store",
            **context
        }
    )


@app.get("/masters/staff")
async def masters_staff_page(request: Request, db: Session = Depends(get_db), _: object = Depends(require_permission("manage_staff_master"))):

    context = get_master_setup_context(db)
    return templates.TemplateResponse(
        request,
        "masters_staff.html",
        {
            "request": request,
            "title": "Master Setup - Add New Staff",
            **context
        }
    )


@app.get("/masters/employee-hierarchy")
async def masters_employee_hierarchy_page(request: Request, _: object = Depends(require_permission("manage_employee_hierarchy"))):

    return templates.TemplateResponse(
        request,
        "masters_employee_hierarchy.html",
        {
            "request": request,
            "title": "Master Setup - Employees Hierarchy",
        },
    )


@app.get("/masters/user-roles")
async def masters_user_roles_page(request: Request, db: Session = Depends(get_db), _: object = Depends(require_permission("manage_user_roles"))):

    from models.designations import Designation

    roles = (
        db.query(Designation)
        .filter(Designation.is_active == True)
        .order_by(Designation.name.asc())
        .all()
    )

    return templates.TemplateResponse(
        request,
        "masters_user_roles.html",
        {
            "request": request,
            "title": "Master Setup - User Roles & Access",
            "roles": roles,
        },
    )
# =================================================================


@app.get("/masters/notifications")
async def masters_notifications_page(
    request: Request,
    _: object = Depends(require_permission("manage_notifications")),
):
    return templates.TemplateResponse(
        request,
        "masters_notifications.html",
        {
            "request": request,
            "title": "Security - Notification Control",
        },
    )


# Mount Routers
app.include_router(auth.router)           
app.include_router(dashboard.router)      
app.include_router(masters.router)    
app.include_router(checklists.router)
app.include_router(execution.router)
app.include_router(push.router)
app.include_router(tasks.router)
app.include_router(audit.router)

# Register Create Task page on the app root so /tasks/assign always resolves (some deployments
# had 404 on router-only registration; API routes remain on tasks.router).
@app.get("/tasks/assign")
@app.get("/tasks/assign/")
async def tasks_assign_page(request: Request, db: Session = Depends(get_db)):
    from routers.tasks import create_task_page

    return await create_task_page(request, db)


if admin_tools:
    app.include_router(admin_tools.router)

if reports:
    app.include_router(reports.router)

@app.get("/health")
def health_check():
    return {"status": "ZASHPAL Core Engine Online"}


def _public_base_url(request: Request) -> str:
    """Use X-Forwarded-* when behind HTTPS reverse proxy so manifest URLs match the browser."""
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    if not host:
        return str(request.base_url).rstrip("/")
    scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
    return f"{scheme}://{host}"


@app.get("/manifest.webmanifest")
async def pwa_manifest(request: Request):
    base = _public_base_url(request)
    return JSONResponse(
        content={
            "id": "zashpal-tasks",
            "prefer_related_applications": False,
            "name": "Zashpal Tasks",
            "short_name": "Tasks",
            "description": "My pending checklist tasks — Zashpal Arcade LLP",
            "start_url": f"{base}/",
            "scope": "/",
            "display": "standalone",
            "display_override": ["standalone", "minimal-ui"],
            "background_color": "#f0f4f8",
            "theme_color": "#1167b1",
            "orientation": "portrait-primary",
            "lang": "en",
            "categories": ["business", "productivity"],
            "shortcuts": [
                {
                    "name": "Pending tasks",
                    "short_name": "Tasks",
                    "description": "Open mobile tasks",
                    "url": "/execution/app",
                    "icons": [
                        {
                            "src": f"{base}/static/icons/pwa-192.png",
                            "sizes": "192x192",
                            "type": "image/png",
                        }
                    ],
                }
            ],
            "icons": [
                {
                    "src": f"{base}/static/icons/pwa-192.png",
                    "sizes": "192x192",
                    "type": "image/png",
                    "purpose": "any",
                },
                {
                    "src": f"{base}/static/icons/pwa-512.png",
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "any",
                },
                {
                    "src": f"{base}/static/icons/pwa-512.png",
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "maskable",
                },
            ],
        },
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.get("/sw.js")
async def pwa_service_worker():
    return FileResponse(
        os.path.join("static", "sw.js"),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )

@app.get("/")
async def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {"request": request, "title": "Login - ZASHPAL"})


# SessionMiddleware must be registered last so it runs outermost: scope["session"] exists before
# other HTTP middleware (e.g. refresh_permission_session) runs; otherwise permissions never refresh.
_SESSION_SECRET_KEY = _resolve_session_secret_key()
app.add_middleware(SessionMiddleware, secret_key=_SESSION_SECRET_KEY, max_age=28800)
