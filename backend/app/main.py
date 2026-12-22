"""HTTP application. Health endpoints deliberately require no database."""

from datetime import datetime, timezone
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
import hashlib
import secrets
import re
import os
from app.auth import AuthService, build_auth_router, COOKIE
from app.authorization import principal
from app.image_configurations import ImageConfigStore, build_image_config_router
from app.standard_image_worker import StandardWorker

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy import inspect as inspect_database
from app.database import DatabaseConfigStore, database_url, data_directory, make_engine, storage_status

from app.model_configs import FileConfigStore, build_router, probe_models, probe_connection
from app.image_jobs import build_image_router
from app.creative_templates import build_creative_router
from app.products import build_product_router
from app.image_exports import build_export_router
from app.skills import build_skill_router
from app.skill_packages import build_skill_router as build_package_router, seed_builtin
from app.agent_runtime import AgentWorker, build_agent_router
from app.workspace import build_workspace_router
from app.creation_projects import build_creation_router, CreationWorker
from app.product_experience import build_experience_router
from app.project_delivery import build_delivery_router
from app.team_sharing import build_team_router
from app.batch_trash import build_batch_trash_router
from app.plan_trash import build_plan_trash_router
from app.market_insights import build_market_router, MarketWorker
from app.keyword_rankings import build_keyword_router, KeywordWorker
from app.keyword_trends import build_trend_router
from app.material_registry import build_material_router
from app.sales_analysis import build_sales_router
from app.historical_ads import build_historical_ads_router
from app.historical_ads_worker import HistoricalAdWorker
from app.inbound_events import RECEIVER_PATH, build_inbound_router
from app.category_research import build_category_router, CategoryWorker
from app.competitor_monitor import build_monitor_router
from app.monitor_discovery import build_discovery_router
from app.monitor_mail import build_mail_router
from app.monitor_engine import MonitorWorker
from app.admin_center import build_admin_router
from app.shared_credentials import configure as configure_shared_credentials

VERSION = "0.1.0"


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    timestamp: datetime


def create_app(data_dir: Path | None = None, probe=probe_models, db_url: str | None = None, connection_probe=probe_connection, enable_standard: bool | None = None, start_image_worker: bool = True, enable_auth: bool | None = None, start_category_worker: bool | None = None) -> FastAPI:
    auth_enabled = data_dir is None if enable_auth is None else enable_auth
    standard_enabled = data_dir is None if enable_standard is None else enable_standard
    @asynccontextmanager
    async def lifespan(app):
        if engine and data_dir is None:
            try:
                seed_builtin(engine, directory)
                from app.task_skill_configuration import sync_builtin_tasks
                sync_builtin_tasks(engine, directory)
            except Exception:
                # Built-in seeding is best effort; a failure must not block the API.
                pass
            try:
                from app.team_sharing import backfill
                backfill(engine, directory)
            except Exception:
                import logging
                logging.getLogger(__name__).warning('Completed team snapshots will be retried after the next completion.')
        worker = StandardWorker(image_store) if standard_enabled and engine and start_image_worker else None
        agent_worker = AgentWorker(engine, directory, image_store) if standard_enabled and engine and start_image_worker else None
        creation_worker = CreationWorker(image_store) if standard_enabled and engine and start_image_worker else None
        market_worker = None
        keyword_worker = None
        category_worker = None
        monitor_worker = None
        historical_worker = None
        if engine and (start_image_worker if start_category_worker is None else start_category_worker):
            if os.environ.get('SKILL_FORGE_CATEGORY_EXTERNAL_WORKER') != '1' and inspect_database(engine).has_table('category_studies'):
                category_worker = CategoryWorker(image_store)
        if engine and start_image_worker:
            try:
                if inspect_database(engine).has_table('historical_ad_imports'):
                    historical_worker = HistoricalAdWorker(engine, directory)
                if inspect_database(engine).has_table('market_queries'):
                    market_worker = MarketWorker(engine, image_store)
                if inspect_database(engine).has_table('keyword_pages'):
                    keyword_worker = KeywordWorker(engine)
                if os.environ.get('SKILL_FORGE_MONITOR_EXTERNAL_WORKER') != '1' and inspect_database(engine).has_table('monitor_targets'):
                    monitor_worker = MonitorWorker(engine, directory)
            except SQLAlchemyError:
                pass  # Health and schema diagnostics remain available before database setup.
        if worker: worker.start()
        if agent_worker: agent_worker.start()
        if creation_worker: creation_worker.start()
        if market_worker: market_worker.start()
        if keyword_worker: keyword_worker.start()
        if category_worker: category_worker.start()
        if monitor_worker: monitor_worker.start()
        if historical_worker: historical_worker.start()
        yield
        if historical_worker: historical_worker.stop()
        if monitor_worker: monitor_worker.stop()
        if category_worker: category_worker.stop()
        if keyword_worker: keyword_worker.stop()
        if market_worker: market_worker.stop()
        if creation_worker: creation_worker.stop()
        if agent_worker: agent_worker.stop()
        if worker: worker.stop()
        if engine:
            engine.dispose()

    application = FastAPI(
        title="Skill Forge API",
        description="车棚、凉棚图片工作台：健康检查与个人模型配置（本机开发阶段）。",
        version=VERSION,
        lifespan=lifespan,
    )
    application.add_middleware(TrustedHostMiddleware, allowed_hosts=os.environ.get("SKILL_FORGE_ALLOWED_HOSTS", "127.0.0.1,localhost,testserver").split(","))

    @application.middleware("http")
    async def local_origin_guard(request: Request, call_next):
        if request.url.path.startswith('/api/historical-ads'):
            origin=request.headers.get('origin')
            allowed=set(filter(None,os.environ.get('SKILL_FORGE_ALLOWED_ORIGINS','').split(','))) | {f'http://{host}:{port}' for host in ('localhost','127.0.0.1') for port in (5173,8000)}
            if origin and origin not in allowed:
                return JSONResponse(status_code=403,content={'detail':'不允许此网页来源访问历史广告。'})
            if request.method in ('POST','PUT'):
                length=request.headers.get('content-length','')
                chunk=request.url.path.endswith('/chunk')
                limit=8*1024*1024 if chunk else (2*1024*1024 if request.url.path.endswith(('/word-lists','/keyword-export')) else 64000)
                if not length.isdecimal() or int(length)>limit:
                    return JSONResponse(status_code=413,content={'detail':'上传分片最多 8 MiB，配置请求最多 64 KB。'})
                kind=request.headers.get('content-type','').split(';')[0]
                if kind!=('application/octet-stream' if chunk else 'application/json'):
                    return JSONResponse(status_code=415,content={'detail':'请求内容格式不正确。'})
        if request.url.path.startswith('/api/competitor-monitor'):
            origin=request.headers.get('origin')
            allowed=set(filter(None,os.environ.get('SKILL_FORGE_ALLOWED_ORIGINS','').split(','))) | {f'http://{host}:{port}' for host in ('localhost','127.0.0.1') for port in (5173,8000)}
            if origin and origin not in allowed:
                return JSONResponse(status_code=403,content={'detail':'不允许此网页来源访问竞品监控。'})
            if request.method in ('POST','PUT','PATCH'):
                upload=request.url.path.endswith('/references')
                kind=request.headers.get('content-type','').split(';')[0]
                length=request.headers.get('content-length','')
                if not length.isdecimal() or int(length)>(21*1024*1024 if upload else 64000):
                    return JSONResponse(status_code=413,content={'detail':'单张原图最多20MB，配置信息最多64KB。'})
                if kind!=('multipart/form-data' if upload else 'application/json'):
                    return JSONResponse(status_code=415,content={'detail':'请求内容格式不正确。'})
        if request.url.path.startswith('/api/category-research'):
            origin = request.headers.get('origin')
            allowed = set(filter(None, os.environ.get('SKILL_FORGE_ALLOWED_ORIGINS', '').split(','))) | {f'http://{host}:{port}' for host in ('localhost', '127.0.0.1') for port in (5173, 8000)}
            if origin and origin not in allowed:
                return JSONResponse(status_code=403, content={'detail': '不允许此网页来源访问品类调研。'})
            if request.method in ('POST', 'PUT'):
                raw = bytearray()
                async for chunk in request.stream():
                    if len(raw) + len(chunk) > 100000:
                        return JSONResponse(status_code=413, content={'detail': '调研请求不能超过 100 KB。'})
                    raw.extend(chunk)
                if request.headers.get('content-type', '').split(';')[0] != 'application/json':
                    return JSONResponse(status_code=415, content={'detail': '请使用 JSON 请求。'})
                request._body = bytes(raw)
        if request.url.path.startswith(('/api/material-registry','/api/sales-analysis')):
            origin = request.headers.get('origin')
            allowed = set(filter(None,os.environ.get('SKILL_FORGE_ALLOWED_ORIGINS','').split(','))) | {f'http://{host}:{port}' for host in ('localhost','127.0.0.1') for port in (5173,8000)}
            if origin and origin not in allowed:
                return JSONResponse(status_code=403,content={'detail':'不允许此网页来源访问销售资料。'})
            length = request.headers.get('content-length','')
            if request.method in ('POST','PUT') and (not length.isdecimal() or int(length)>11*1024*1024):
                return JSONResponse(status_code=413,content={'detail':'请求最多 10 MB。'})
        returning_admin = request.url.path in ('/api/auth/impersonation/stop','/api/auth/logout','/api/auth/login')
        user = auth_service.current(request.cookies.get(COOKIE), None if returning_admin else request.cookies.get('sf_impersonation')) if auth_enabled and request.url.path.startswith('/api/') else None
        request.state.user = user
        public = request.url.path in ('/api/health','/api/auth/me','/api/auth/login') or (request.method == 'POST' and request.url.path == RECEIVER_PATH)
        if auth_enabled and request.url.path.startswith('/api/') and not public:
            if not user: return JSONResponse(status_code=401, content={'detail':'请先登录。'})
            if user['must_change_password'] and request.url.path not in ('/api/auth/password','/api/auth/logout'):
                return JSONResponse(status_code=403, content={'detail':'首次登录或密码重置后，请先修改密码。'})
        token = request.cookies.get('sf_image_session', '')
        new_token = not re.fullmatch(r'[A-Za-z0-9_-]{43}', token)
        if new_token: token = secrets.token_urlsafe(32)
        request.state.image_owner = user['id'] if user else hashlib.sha256(token.encode()).hexdigest()
        if request.url.path.startswith(("/api/keyword-rankings", "/api/market-insights", "/api/team-shares", "/api/auth", "/api/admin", "/api/image-configs", "/api/model-configs", "/api/image-jobs", "/api/templates", "/api/cases", "/api/products", "/api/skills", "/api/skill-packages", "/api/agent", "/api/workspace", "/api/creation-projects", "/api/product-experience", "/api/workflow-cases")):
            origin = request.headers.get("origin")
            allowed = set(filter(None,os.environ.get("SKILL_FORGE_ALLOWED_ORIGINS", "").split(","))) | {f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (5173, 8000)}
            if origin and origin not in allowed:
                return JSONResponse(status_code=403, content={"detail": "不允许此网页来源访问模型配置。"})
            content_type = request.headers.get("content-type", "").split(";")[0]
            length = request.headers.get("content-length", "")
            image_verification = request.url.path.startswith('/api/image-configs/verify/')
            asset_upload = request.url.path.startswith('/api/products/') and request.url.path.endswith('/assets')
            package_import = request.url.path == '/api/skill-packages/import'
            agent_upload = request.url.path == '/api/agent/runs'
            recolor_upload = request.url.path == '/api/creation-projects/recolor-upload'
            material_upload = bool(re.fullmatch(r'/api/creation-projects/[^/]+/materials', request.url.path))
            creation_upload = recolor_upload or request.url.path.startswith('/api/creation-projects/') and request.url.path.endswith(('/materials', '/recolor'))
            upload_limit = (301 if recolor_upload else 201 if material_upload else 21) * 1024 * 1024
            if (request.url.path.startswith("/api/image-jobs") or asset_upload or image_verification or package_import or agent_upload or creation_upload) and request.method == "POST" and (content_type != "multipart/form-data" or not length.isdecimal() or int(length) > upload_limit):
                return JSONResponse(status_code=413, content={"detail": "换色上传需使用表单，单图不超过20MB，合计不超过300MB。" if recolor_upload else "请使用表单上传单份不超过 200 MB 的产品资料。" if material_upload else "请使用不超过 20 MB 的参考图片或技能包提交。"})
            bodyless_post = request.method == 'POST' and (not length.isdecimal() or int(length) == 0)
            if not asset_upload and not image_verification and not package_import and not agent_upload and not creation_upload and not bodyless_post and request.url.path.startswith(("/api/keyword-rankings", "/api/market-insights", "/api/team-shares", "/api/auth", "/api/admin", "/api/image-configs", "/api/model-configs", "/api/templates", "/api/cases", "/api/products", "/api/skills", "/api/skill-packages", "/api/agent", "/api/creation-projects", "/api/product-experience", "/api/workflow-cases")) and request.method in ("POST", "PUT") and (content_type != "application/json" or not length.isdecimal() or int(length) > 512000):
                return JSONResponse(status_code=415, content={"detail": "请使用 JSON 请求。"})
        context_token = principal.set(user if auth_enabled else None)
        try:
            response = await call_next(request)
        finally:
            principal.reset(context_token)
        if user and user.get('impersonation') and request.method in ('POST','PUT','PATCH','DELETE'):
            from app.admin_center import audit
            from sqlalchemy.orm import Session as AuditSession
            with AuditSession(auth_service.engine) as audit_session, audit_session.begin():
                audit(audit_session, {'id':user['impersonation']['admin_id']}, 'member.impersonation.request', user['id'],
                    {'method':request.method,'path':request.url.path,'status':response.status_code})
        if not auth_enabled and new_token and request.url.path.startswith(('/api/image-configs', '/api/creation-projects', '/api/competitor-monitor')):
            response.set_cookie('sf_image_session', token, httponly=True, samesite='strict', max_age=31536000)
        if request.url.path.startswith(("/api/market-insights", "/api/team-shares", "/api/auth", "/api/admin", "/api/image-configs", "/api/model-configs", "/api/image-jobs", "/api/templates", "/api/cases", "/api/products", "/api/skills", "/api/skill-packages", "/api/agent", "/api/workspace", "/api/creation-projects", "/api/product-experience", "/api/workflow-cases")):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path.startswith('/api/keyword-rankings'):
            response.headers['Cache-Control'] = 'no-store'
        if request.url.path.startswith(('/api/material-registry','/api/sales-analysis')):
            response.headers['Cache-Control'] = 'no-store'
        if request.url.path.startswith('/api/category-research'):
            response.headers['Cache-Control'] = 'no-store'
        if request.url.path.startswith('/api/competitor-monitor'):
            response.headers['Cache-Control'] = 'no-store'
        if request.url.path.startswith('/api/historical-ads'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Pydantic's default error payload includes the rejected input value.
        errors = [{"loc": error["loc"], "msg": error["msg"], "type": error["type"]} for error in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    @application.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError):
        return JSONResponse(status_code=503, content={"detail": "数据库暂不可用，请检查连接与表结构。"})

    directory = data_dir or data_directory()
    # Explicit data_dir keeps file-based tests isolated from a developer's .env.
    url = db_url or (database_url() if data_dir is None else None)
    engine = make_engine(url) if url else None
    configure_shared_credentials(engine, directory)
    store = DatabaseConfigStore(directory, engine) if engine else FileConfigStore(directory)
    application.include_router(build_router(store, probe, connection_probe))
    image_store = ImageConfigStore(engine, directory)
    image_store.auth_enabled = auth_enabled
    application.state.image_configs = image_store
    auth_service = AuthService(engine,image_store)
    application.state.auth_service = auth_service
    application.include_router(build_auth_router(auth_service))
    application.include_router(build_admin_router(engine, directory))
    application.include_router(build_image_config_router(image_store))
    application.include_router(build_image_router(engine, directory, image_store if standard_enabled else None))
    application.include_router(build_export_router(engine, directory))
    application.include_router(build_creative_router(engine))
    application.include_router(build_skill_router(engine))
    application.include_router(build_package_router(engine, directory))
    application.include_router(build_agent_router(engine, directory, image_store))
    application.include_router(build_workspace_router(engine, image_store))
    application.include_router(build_product_router(engine, directory))
    application.include_router(build_plan_trash_router(image_store))
    application.include_router(build_creation_router(image_store))
    application.include_router(build_experience_router(image_store))
    application.include_router(build_delivery_router(image_store))
    application.include_router(build_team_router(image_store))
    application.include_router(build_batch_trash_router(image_store))
    application.include_router(build_market_router(engine, image_store))
    application.include_router(build_keyword_router(engine))
    application.include_router(build_trend_router(engine))
    application.include_router(build_material_router(engine, directory))
    application.include_router(build_sales_router(engine, directory))
    application.include_router(build_historical_ads_router(engine, directory,image_store))
    application.include_router(build_inbound_router(engine))
    application.include_router(build_category_router(image_store))
    application.include_router(build_monitor_router(engine, directory))
    application.include_router(build_discovery_router(engine, directory))
    if engine:
        application.include_router(build_mail_router(engine, directory))
    router = APIRouter(prefix="/api")

    @router.get("/system/status", tags=["system"])
    def system_status():
        return storage_status(engine)

    @router.get("/health", response_model=HealthResponse, tags=["system"])
    def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            service="skill-forge-api",
            version=VERSION,
            timestamp=datetime.now(timezone.utc),
        )

    application.include_router(router)
    return application


app = create_app()
