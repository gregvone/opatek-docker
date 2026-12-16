import sys
import secrets
import hashlib
import time
from contextlib import asynccontextmanager
from hmac import compare_digest
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Response, Query
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel, ConfigDict, StrictBool, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.staticfiles import StaticFiles
from opatek.persistence.database import Database, StaleSetting, StorageUnavailable
from opatek.persistence import backup as backup_store

from opatek.services.collection import (
    MAX_PROFILE_REQUEST, CreateStrain, EditStrain, create_strain, delete_strain_picture, edit_strain,
    get_strain, list_strains, strain_picture,
)
from opatek.services.cultures import (
    AddObservation, ArchiveChange, ConfirmedChange, LifecycleChange, RegisterCultures, add_observation,
    change_archive, change_lifecycle, get_culture, list_cultures, measure_culture_volume, register_cultures,
    use_syringe,
)
from opatek.services.culture_photos import MAX_PHOTO_BYTES, InvalidPhoto, PhotoMetadata, choose_cover, delete_photo, read_photo, save_photo
from opatek.services.culture_preferences import CulturePreferences, CulturePreferenceUpdate, CultureTab
from opatek.services.lineage import CorrectSource, RecordSource, read_lineage, record_source, correct_source
from opatek.services.record_links import physical_record_kind
from opatek.services.liquid_volume import MeasureVolume, RecordSyringeUsage
from opatek.services import material_deletion, material_workflow
from opatek.services import (ac_infinity, batch_status, boom_room, contamination_incidents, dashboard, grows,
                              inventory, labels, material_alerts, recipes, room_analysis, storage_boxes)
from opatek.services.inventory_models import (
    AddEquipment, AddStockItem, AdjustStock, ConfirmInventory, RegistrationInventoryPreview,
    ReleaseEquipment, SaveMaterialList,
)

RESOURCE_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
FRONTEND_DIST = RESOURCE_ROOT / "frontend" / "dist"


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    application: Literal["Opa TEK"] = "Opa TEK"


class AppearanceUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    sidebar_collapsed: StrictBool
    revision: int = Field(strict=True, ge=0)


class StockUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    stock: labels.Stock
    revision: int = Field(strict=True, ge=0)


class RestoreConfirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    preview_id: str = Field(min_length=32, max_length=64, pattern=r'^[A-Za-z0-9_-]+$')
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')


def create_app(frontend_dist: Path = FRONTEND_DIST, database: Database | None = None, *,
               monitor: ac_infinity.Monitor | None = None, allowed_hosts: list[str] | None = None,
               label_origin: str | None = None, browser_restore: bool = False) -> FastAPI:
    if monitor is None and database is not None:
        monitor = ac_infinity.Monitor(database)

    @asynccontextmanager
    async def lifespan(_app):
        if database is not None and database.ready:
            await run_in_threadpool(material_deletion.cleanup_pending_media, database)
        if monitor is not None:
            monitor.thread.start()
        try:
            yield
        finally:
            if monitor is not None:
                monitor.close()

    app = FastAPI(title="Opa TEK", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    host_allowlist = allowed_hosts or ["127.0.0.1", "localhost"]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=host_allowlist)

    restore_previews: dict[str, tuple[Path, str, float]] = {}

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        if request.url.path == '/api/v1/ac-infinity/discover':
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail': 'Enter a valid AC Infinity app account email and password.'}, status_code=422)
        return await request_validation_exception_handler(request, error)

    session_secret = secrets.token_urlsafe(32)
    csrf_secret = secrets.token_urlsafe(32)

    @app.middleware('http')
    async def response_security(request: Request, call_next):
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.middleware('http')
    async def maintenance_gate(request: Request, call_next):
        path = request.url.path
        if (database is not None and database.maintenance_active and path.startswith('/api/v1/')
                and path not in ('/api/v1/health', '/api/v1/backup/restore', '/api/v1/backup/create')):
            return JSONResponse({'detail': 'Opa TEK is restoring a backup. Reload after it finishes.'}, status_code=503)
        tracked = (database is not None and path.startswith('/api/v1/')
                   and request.method in ('POST', 'PUT', 'PATCH', 'DELETE')
                   and path not in ('/api/v1/backup/restore', '/api/v1/backup/create'))
        if tracked:
            try:
                database.enter_mutation_request()
            except StorageUnavailable as error:
                return JSONResponse({'detail': str(error)}, status_code=503)
        try:
            return await call_next(request)
        finally:
            if tracked:
                database.leave_mutation_request()

    def require_local_client(request: Request, *, image=False):
        origin = request.headers.get('origin')
        expected_origin = label_origin or str(request.base_url).rstrip('/')
        if (origin is not None and origin != expected_origin) or request.headers.get('sec-fetch-site') not in (None, 'same-origin', 'none'):
            raise HTTPException(403, 'Open this page directly in Opa TEK.')
        if not image and request.headers.get('x-opatek-client') != 'web':
            raise HTTPException(403, 'Opa TEK browser session required.')

    def require_storage():
        if database is None or not database.ready:
            raise HTTPException(503, 'Opa TEK storage is unavailable. Check the Docker service and persistent data volume.')
        return database

    @app.get('/api/v1/session')
    def session(request: Request, response: Response):
        require_local_client(request)
        response.set_cookie('opatek_session', session_secret, httponly=True, samesite='strict',
                            secure=request.url.scheme == 'https', path='/api/v1')
        return {'csrf_token': csrf_secret}

    def require_session(request: Request, mutation=False, *, image=False):
        require_local_client(request, image=image)
        if not compare_digest(request.cookies.get('opatek_session', ''), session_secret):
            raise HTTPException(403, 'Session expired. Reload the page.')
        if mutation and (request.headers.get('origin') != str(request.base_url).rstrip('/') or
                         not compare_digest(request.headers.get('x-opatek-csrf', ''), csrf_secret)):
            raise HTTPException(403, 'Session expired. Reload the page.')

    @app.get('/api/v1/preferences/appearance')
    def appearance(request: Request):
        require_session(request)
        value, revision = require_storage().get_setting('appearance', 'sidebar_collapsed', False)
        return {'sidebar_collapsed': value, 'revision': revision}

    @app.put('/api/v1/preferences/appearance')
    def update_appearance(request: Request, body: AppearanceUpdate):
        require_session(request, mutation=True)
        try:
            revision = require_storage().set_setting('appearance', 'sidebar_collapsed', body.sidebar_collapsed, body.revision)
            return {'sidebar_collapsed': body.sidebar_collapsed, 'revision': revision}
        except StaleSetting as error:
            raise HTTPException(409, str(error)) from error
        except StorageUnavailable as error:
            raise HTTPException(503, str(error)) from error

    def domain_call(callback):
        try:
            return callback()
        except KeyError as error:
            raise HTTPException(404, error.args[0]) from error
        except StaleSetting as error:
            raise HTTPException(409, str(error)) from error
        except StorageUnavailable as error:
            raise HTTPException(503, str(error)) from error

    def confirmed_label_address(storage):
        current = label_origin
        confirmed, _ = storage.get_setting('labels', 'confirmed_address', None)
        return current if current and current == confirmed else None

    @app.get('/api/v1/labels/settings')
    def label_settings(request: Request):
        require_session(request)
        storage = require_storage()
        stock, profiles, revision = labels.stock_profiles(storage)
        return {'address': label_origin, 'ready': bool(confirmed_label_address(storage)),
                'stock': stock.model_dump(), 'revision': revision, 'profiles': [item.model_dump() for item in profiles]}

    @app.put('/api/v1/labels/settings')
    def save_label_stock(request: Request, body: StockUpdate):
        require_session(request, mutation=True)
        revision = domain_call(lambda: labels.save_stock(require_storage(), body.stock, body.revision))
        return {'revision': revision}

    @app.post('/api/v1/labels/confirm-address')
    def confirm_label_address(request: Request):
        require_session(request, mutation=True)
        current = label_origin
        if not current:
            raise HTTPException(409, 'Configure OPATEK_PUBLIC_ORIGIN before confirming label URLs.')
        storage = require_storage()
        _, revision = storage.get_setting('labels', 'confirmed_address', None)
        domain_call(lambda: storage.set_setting('labels', 'confirmed_address', current, revision))
        return {'address': current, 'ready': True}

    @app.post('/api/v1/labels/preview')
    def label_preview(request: Request, body: labels.LabelRequest):
        require_session(request, mutation=True)
        try:
            return domain_call(lambda: labels.preview_labels(require_storage(), body,
                                                           label_origin or 'https://opatek.invalid'))
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get('/api/v1/labels/jobs/{identifier}')
    def read_label_job(request: Request, identifier: UUID):
        require_session(request)
        return {'job': domain_call(lambda: labels.job_status(require_storage(), identifier))}

    @app.put('/api/v1/labels/jobs/{identifier}')
    def label_job(request: Request, identifier: UUID, body: labels.LabelRequest):
        require_session(request, mutation=True)
        storage = require_storage()
        try:
            return domain_call(lambda: labels.print_labels(storage, identifier, body, confirmed_label_address(storage)))
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @app.get('/api/v1/labels/history/{identifier}')
    def label_history(request: Request, identifier: UUID):
        require_session(request)
        return {'items': labels.history(require_storage(), identifier)}

    if browser_restore:
        @app.post('/api/v1/backup/create')
        def create_backup_download(request: Request):
            require_session(request, mutation=True)
            storage = require_storage()
            destination = storage.root / 'backups' / f'opatek-backup-{secrets.token_hex(16)}.opatek.zip'
            try:
                with storage.maintenance():
                    backup_store.create_backup(storage.root, destination)
                filename = f"opatek-backup-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}.opatek.zip"
                return FileResponse(destination, media_type='application/zip', filename=filename,
                                    background=BackgroundTask(destination.unlink, missing_ok=True))
            except backup_store.BackupError as error:
                destination.unlink(missing_ok=True)
                raise HTTPException(422, str(error)) from error
            except StorageUnavailable as error:
                destination.unlink(missing_ok=True)
                raise HTTPException(503, str(error)) from error
            except Exception:
                destination.unlink(missing_ok=True)
                raise

        @app.post('/api/v1/backup/preview')
        async def preview_backup_restore(request: Request):
            require_session(request, mutation=True)
            storage = require_storage()
            length = request.headers.get('content-length')
            if length is not None:
                try:
                    if int(length) > backup_store.MAX_BYTES:
                        raise HTTPException(413, 'Backup exceeds the 2 GiB size limit.')
                except ValueError as error:
                    raise HTTPException(400, 'Invalid upload length.') from error
            upload_root = backup_store.workspace(storage.root) / 'uploads'
            if upload_root.exists():
                backup_store.no_link(upload_root)
            upload_root.mkdir(parents=True, exist_ok=True)
            for preview_id, (old_path, _old_digest, _expires) in tuple(restore_previews.items()):
                old_path.unlink(missing_ok=True)
                restore_previews.pop(preview_id, None)
            preview_id = secrets.token_urlsafe(24)
            archive = upload_root / f'{preview_id}.zip'
            hasher = hashlib.sha256()
            total = 0
            try:
                with archive.open('xb') as output:
                    import os
                    os.chmod(archive, 0o600)
                    async for chunk in request.stream():
                        total += len(chunk)
                        if total > backup_store.MAX_BYTES:
                            raise HTTPException(413, 'Backup exceeds the 2 GiB size limit.')
                        hasher.update(chunk)
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                preview = await run_in_threadpool(backup_store.inspect_archive, archive, storage.root)
                if preview['sha256'] != hasher.hexdigest():
                    raise HTTPException(409, 'The uploaded backup changed during validation. Upload it again.')
                restore_previews[preview_id] = (archive, preview['sha256'], time.time() + 900)
                return {'preview_id': preview_id, **preview}
            except backup_store.BackupError as error:
                archive.unlink(missing_ok=True)
                raise HTTPException(422, str(error)) from error
            except Exception:
                archive.unlink(missing_ok=True)
                raise

        @app.post('/api/v1/backup/restore')
        def confirm_backup_restore(request: Request, body: RestoreConfirmation):
            nonlocal monitor
            require_session(request, mutation=True)
            storage = require_storage()
            preview = restore_previews.get(body.preview_id)
            if preview is None or preview[2] <= time.time():
                raise HTTPException(409, 'The backup preview expired. Upload and review the backup again.')
            archive, expected_digest, _expires = preview
            if body.sha256 != expected_digest or not archive.is_file():
                raise HTTPException(409, 'The backup changed after preview. Upload and review it again.')
            was_running = bool(monitor and monitor.thread.is_alive())
            prior_store = monitor.store if monitor else None
            try:
                with storage.maintenance():
                    if was_running:
                        monitor.close()
                    storage.ready = False
                    if storage.engine is not None:
                        storage.engine.dispose()
                    try:
                        result = backup_store.restore_backup(storage.root, archive,
                            expected_sha256=expected_digest, confirmed=True)
                    finally:
                        backup_store.recover_pending(storage.root)
                        storage.engine = None
                        storage.initialize()
                        if prior_store is not None:
                            monitor = ac_infinity.Monitor(storage, store=prior_store)
                            if was_running:
                                monitor.thread.start()
                return {'restored': True, 'record_count': result['record_count'],
                        'schema_revision': result['schema_revision'], 'safety_copy_retained': True}
            except (backup_store.BackupError, StorageUnavailable) as error:
                raise HTTPException(422, str(error)) from error
            finally:
                archive.unlink(missing_ok=True)
                restore_previews.pop(body.preview_id, None)

        @app.get('/api/v1/backup/restore/status')
        def backup_restore_status(request: Request):
            require_session(request)
            return {'enabled': True, 'pending_preview': any(expiry > time.time()
                    for _path, _digest, expiry in restore_previews.values())}

    @app.get('/api/v1/collection')
    def collection(request: Request, q: str = Query(default='', max_length=200)):
        require_session(request)
        return {'items': domain_call(lambda: list_strains(require_storage(), q))}

    @app.get('/api/v1/collection/{identifier}')
    def strain(request: Request, identifier: UUID):
        require_session(request)
        return domain_call(lambda: get_strain(require_storage(), str(identifier)))

    async def write_strain(request, model, save):
        require_session(request, mutation=True)
        storage = require_storage()
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_PROFILE_REQUEST:
                raise HTTPException(413, 'Choose a profile picture up to 5 MiB.')
            body.extend(chunk)

        def apply():
            try:
                fields = model.model_validate_json(body)
            except ValidationError as error:
                raise HTTPException(422, 'Check the name, field lengths, and picture size.') from error
            if fields.reference_id is not None:
                raise HTTPException(422, 'Add the strain directly in My Collection.')
            try:
                return domain_call(lambda: save(storage, fields))
            except InvalidPhoto as error:
                raise HTTPException(422, str(error)) from error

        return await run_in_threadpool(apply)

    @app.post('/api/v1/collection')
    async def add_strain(request: Request):
        return await write_strain(request, CreateStrain, create_strain)

    @app.put('/api/v1/collection/{identifier}')
    async def change_strain(request: Request, identifier: UUID):
        return await write_strain(
            request, EditStrain, lambda storage, fields: edit_strain(storage, str(identifier), fields)
        )

    @app.get('/api/v1/collection/{identifier}/picture')
    def collection_picture(request: Request, identifier: UUID):
        require_session(request, image=True)
        data, mime = domain_call(lambda: strain_picture(require_storage(), str(identifier)))
        return Response(content=data, media_type=mime)

    @app.delete('/api/v1/collection/{identifier}/picture')
    def remove_collection_picture(request: Request, identifier: UUID, revision: int = Query(ge=1)):
        require_session(request, mutation=True)
        return domain_call(lambda: delete_strain_picture(require_storage(), str(identifier), revision))

    @app.get('/api/v1/cultures')
    def cultures(request: Request):
        require_session(request)
        return {'items': domain_call(lambda: list_cultures(require_storage()))}

    @app.post('/api/v1/cultures')
    def add_cultures(request: Request, body: RegisterCultures):
        require_session(request, mutation=True)
        if body.reference_id is not None:
            raise HTTPException(422, 'Choose a strain from My Collection.')
        return {'items': domain_call(lambda: register_cultures(require_storage(), body))}

    @app.get('/api/v1/cultures/{identifier}')
    def culture(request: Request, identifier: UUID):
        require_session(request)
        return domain_call(lambda: get_culture(require_storage(), str(identifier)))

    @app.get('/api/v1/records/{identifier}/contamination')
    def record_contamination(request: Request, identifier: UUID):
        require_session(request)
        return domain_call(lambda: contamination_incidents.get_record_incidents(require_storage(), str(identifier)))

    @app.get('/api/v1/contamination-history')
    def contamination_history(request: Request, start_on: str | None = None, end_on: str | None = None,
                              record_type: str | None = None, stage: str | None = None,
                              strain_id: UUID | None = None, recipe_id: UUID | None = None,
                              search: str | None = None):
        require_session(request)
        return domain_call(lambda: contamination_incidents.history(require_storage(), start_on, end_on,
            record_type, stage, str(strain_id) if strain_id else None,
            str(recipe_id) if recipe_id else None, search))

    @app.post('/api/v1/records/batch-status')
    def batch_status_change(request: Request, body: batch_status.BatchStatus):
        require_session(request, mutation=True)
        return domain_call(lambda: batch_status.commit(require_storage(), body))

    @app.post('/api/v1/records/{identifier}/contamination')
    def report_contamination(request: Request, identifier: UUID, body: contamination_incidents.ReportCommand):
        require_session(request, mutation=True)
        return domain_call(lambda: contamination_incidents.report(require_storage(), str(identifier), body))

    @app.put('/api/v1/contamination/{incident_id}/resolve')
    def resolve_contamination(request: Request, incident_id: UUID, body: contamination_incidents.ResolveCommand):
        require_session(request, mutation=True)
        return domain_call(lambda: contamination_incidents.resolve(require_storage(), str(incident_id), body))

    @app.get('/api/v1/dashboard')
    def command_center(request: Request):
        require_session(request)
        return domain_call(lambda: dashboard.read_dashboard(require_storage()))

    @app.put('/api/v1/dashboard/reminders')
    def reminder_decision(request: Request, body: dashboard.ReminderDecision):
        require_session(request, mutation=True)
        return domain_call(lambda: dashboard.decide(require_storage(), body))

    @app.get('/api/v1/preferences/reminders')
    def reminder_policy(request: Request):
        require_session(request)
        return domain_call(lambda: dashboard.read_policy(require_storage()))

    @app.put('/api/v1/preferences/reminders')
    def save_reminder_policy(request: Request, body: dashboard.PolicyUpdate):
        require_session(request, mutation=True)
        return domain_call(lambda: dashboard.update_policy(require_storage(), body))

    @app.get('/api/v1/cultures/{identifier}/reminders')
    def culture_reminders(request: Request, identifier: UUID):
        require_session(request)
        return domain_call(lambda: dashboard.read_override(require_storage(), str(identifier)))

    @app.put('/api/v1/cultures/{identifier}/reminders')
    def save_culture_reminders(request: Request, identifier: UUID, body: dashboard.OverrideUpdate):
        require_session(request, mutation=True)
        return domain_call(lambda: dashboard.update_override(require_storage(), str(identifier), body))

    @app.get('/api/v1/preferences/material-alerts')
    def get_material_alerts(request: Request):
        require_session(request)
        return domain_call(lambda: material_alerts.read_settings(require_storage()))

    @app.put('/api/v1/preferences/material-alerts')
    def set_material_alerts(request: Request, body: material_alerts.AlertUpdate):
        require_session(request, mutation=True)
        return domain_call(lambda: material_alerts.update_settings(require_storage(), body))

    @app.get('/api/v1/records/{identifier}/material-alerts')
    def get_record_alerts(request: Request, identifier: UUID):
        require_session(request)
        return domain_call(lambda: material_alerts.read_settings(require_storage(), str(identifier)))

    @app.put('/api/v1/records/{identifier}/material-alerts')
    def set_record_alerts(request: Request, identifier: UUID, body: material_alerts.AlertUpdate):
        require_session(request, mutation=True)
        return domain_call(lambda: material_alerts.update_settings(require_storage(), body, str(identifier)))

    @app.get('/api/v1/recipes')
    def list_mix_recipes(request: Request):
        require_session(request)
        return {'items': domain_call(lambda: recipes.list_recipes(require_storage()))}

    @app.post('/api/v1/recipes')
    def add_mix_recipe(request: Request, body: recipes.NewRecipe):
        require_session(request, mutation=True)
        return domain_call(lambda: recipes.create_recipe(require_storage(), body))

    @app.put('/api/v1/recipes/{identifier}')
    def edit_mix_recipe(request: Request, identifier: UUID, body: recipes.EditRecipe):
        require_session(request, mutation=True)
        return domain_call(lambda: recipes.edit_recipe(require_storage(), str(identifier), body))

    @app.put('/api/v1/recipes/{identifier}/measurements')
    def add_mix_measurements(request: Request, identifier: UUID, body: recipes.RecipeMeasurements):
        require_session(request, mutation=True)
        return domain_call(lambda: recipes.add_measurements(require_storage(), str(identifier), body))

    @app.get('/api/v1/recipes/substrate-results')
    def compare_substrate_results(request: Request):
        require_session(request)
        return {'items': domain_call(lambda: grows.substrate_results(require_storage()))}

    @app.get('/api/v1/recipes/{identifier}/substrate-results')
    def substrate_result_detail(request: Request, identifier: UUID, completed: bool = False):
        require_session(request)
        return domain_call(lambda: grows.substrate_result_detail(
            require_storage(), str(identifier), completed_only=completed))

    @app.get('/api/v1/containers')
    def list_fruiting_containers(request: Request):
        require_session(request)
        return {'items': domain_call(lambda: grows.list_containers(require_storage()))}

    @app.get('/api/v1/storage-boxes/{box}')
    def storage_box(request: Request, box: storage_boxes.Box):
        require_session(request)
        return domain_call(lambda: storage_boxes.snapshot(require_storage(), box))

    @app.put('/api/v1/storage-boxes/{box}/temperature')
    def set_box_temperature(request: Request, box: storage_boxes.Box, body: storage_boxes.TemperatureChange):
        require_session(request, mutation=True)
        return domain_call(lambda: storage_boxes.set_temperature(require_storage(), box, body))

    @app.get('/api/v1/boom-room')
    def room(request: Request, container_id: UUID | None = None, flush_id: UUID | None = None,
             start: int | None = None, end: int | None = None,
             days: Annotated[int, Query(ge=1, le=30)] = 1):
        require_session(request)
        if not flush_id and start is None:
            end = boom_room.now_ms() if end is None else end
            start = max(0, end - days * room_analysis.DAY)
        state = domain_call(lambda: boom_room.snapshot(
            require_storage(), str(container_id) if container_id else None, start, end,
            str(flush_id) if flush_id else None,
        ))
        return {**state, 'connection': monitor.describe()}

    @app.get('/api/v1/boom-room/current')
    def current_room_conditions(request: Request, details: bool = False):
        require_session(request)
        database = require_storage()
        connection = monitor.describe()
        controller = connection['controller']
        last = None
        if controller:
            with database.engine.connect() as db:
                last = room_analysis.last_reading(db, controller['id'])
        if details:
            return {'status': connection['status'], 'last': last,
                    'fan_port': connection['fan_port'], 'humidifier_port': connection['humidifier_port']}
        if last:
            last = {field: last[field] for field in ('recorded_at', 'temperature_c', 'humidity')}
        return {'status': connection['status'], 'last': last}

    @app.get('/api/v1/boom-room/export')
    def export_room(request: Request, container_id: UUID | None = None, flush_id: UUID | None = None,
                    start: int | None = None, end: int | None = None):
        require_session(request, image=True)
        csv = domain_call(lambda: room_analysis.export_csv(
            require_storage(), str(container_id) if container_id else None,
            str(flush_id) if flush_id else None, start, end, boom_room.now_ms(),
        ))
        return Response(csv, media_type='text/csv',
                        headers={'Content-Disposition': 'attachment; filename="boom-room-conditions.csv"'})

    @app.get('/api/v1/ac-infinity')
    def integration_status(request: Request):
        require_session(request)
        require_storage()
        return monitor.describe()

    @app.post('/api/v1/ac-infinity/discover')
    def discover_controllers(request: Request, body: ac_infinity.SignIn):
        require_session(request, mutation=True)
        require_storage()
        try:
            return monitor.discover(body)
        except ac_infinity.CloudError as error:
            raise HTTPException(502, str(error)) from None

    @app.put('/api/v1/ac-infinity')
    def save_controller(request: Request, body: ac_infinity.ConnectionOption):
        require_session(request, mutation=True)
        require_storage()
        return domain_call(lambda: monitor.save(body))

    @app.post('/api/v1/ac-infinity/test')
    def test_controller(request: Request):
        require_session(request, mutation=True)
        require_storage()
        return domain_call(monitor.test)

    @app.put('/api/v1/ac-infinity/equipment')
    def map_room_equipment(request: Request, body: ac_infinity.EquipmentOptions):
        require_session(request, mutation=True)
        require_storage()
        return domain_call(lambda: monitor.map_equipment(body))

    @app.delete('/api/v1/ac-infinity')
    def disconnect_controller(request: Request):
        require_session(request, mutation=True)
        require_storage()
        return domain_call(monitor.disconnect)

    @app.post('/api/v1/containers')
    def create_fruiting_containers(request: Request, body: grows.NewIndependentContainers):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.register_independent_containers(require_storage(), body))

    @app.get('/api/v1/grows')
    def grow_batches(request: Request):
        require_session(request)
        return {'items': domain_call(lambda: grows.list_batches(require_storage()))}

    @app.post('/api/v1/grows')
    def add_batch(request: Request, body: grows.NewBatch):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.create_batch(require_storage(), body))

    @app.get('/api/v1/grows/{identifier}')
    def grow_batch(request: Request, identifier: UUID):
        require_session(request)
        return domain_call(lambda: grows.get_batch(require_storage(), str(identifier)))

    @app.put('/api/v1/grows/{identifier}/close')
    def close_grow_batch(request: Request, identifier: UUID, body: grows.ConfirmedChange):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.close_batch(require_storage(), str(identifier), body))

    @app.post('/api/v1/grows/{identifier}/containers')
    def add_containers(request: Request, identifier: UUID, body: grows.NewContainers):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.register_containers(require_storage(), str(identifier), body))

    @app.get('/api/v1/containers/released-ids')
    def released_container_ids(request: Request):
        require_session(request)
        return {'items': domain_call(lambda: grows.released_container_codes(require_storage()))}

    @app.get('/api/v1/containers/{identifier}')
    def container(request: Request, identifier: UUID):
        require_session(request)
        return domain_call(lambda: grows.get_container(require_storage(), str(identifier)))

    @app.put('/api/v1/containers/{identifier}/lifecycle')
    def update_container_lifecycle(request: Request, identifier: UUID, body: grows.ContainerLifecycle):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.change_container_lifecycle(require_storage(), str(identifier), body))

    @app.get('/api/v1/containers/{identifier}/discard-preview')
    def preview_container_discard(request: Request, identifier: UUID):
        require_session(request)
        with require_storage().engine.connect() as connection:
            return domain_call(lambda: grows.container_discard_preview(connection, str(identifier)))

    @app.post('/api/v1/containers/{identifier}/discard')
    def discard_container(request: Request, identifier: UUID, body: grows.ContainerDiscard):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.discard_container(require_storage(), str(identifier), body))

    @app.post('/api/v1/containers/{identifier}/clear-review')
    def clear_container_review(request: Request, identifier: UUID, body: ConfirmedChange):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.clear_container_review(require_storage(), str(identifier), body))

    @app.put('/api/v1/containers/{identifier}/archive')
    def update_container_archive(request: Request, identifier: UUID, body: ArchiveChange):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.change_container_archive(require_storage(), str(identifier), body))

    @app.post('/api/v1/containers/{identifier}/flushes')
    def add_flush(request: Request, identifier: UUID, body: grows.NewFlush):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.add_flush(require_storage(), str(identifier), body))

    @app.post('/api/v1/containers/{identifier}/flushes/{flush_id}/harvests')
    def add_harvest(request: Request, identifier: UUID, flush_id: UUID, body: grows.NewHarvest):
        require_session(request, mutation=True)
        return domain_call(lambda: grows.add_harvest(require_storage(), str(identifier), str(flush_id), body))

    @app.post('/api/v1/containers/{identifier}/harvest')
    async def harvest_container(request: Request, identifier: UUID, body: Annotated[grows.FinishHarvest, Query()]):
        require_session(request, mutation=True)
        storage = require_storage()
        data = await read_photo_body(request)
        try:
            return await run_in_threadpool(domain_call, lambda: grows.finish_harvest(storage, str(identifier), body, data))
        except InvalidPhoto as error:
            raise HTTPException(422, str(error)) from error

    @app.post('/api/v1/containers/{identifier}/observations')
    def observe_container(request: Request, identifier: UUID, body: AddObservation):
        require_session(request, mutation=True)
        return domain_call(lambda: add_observation(
            require_storage(), str(identifier), body, **container_media
        ))

    container_media = {'get_record': grows.get_container_row, 'details': grows.container_details}

    @app.put('/api/v1/containers/{identifier}/photos/{photo_id}')
    async def attach_container_photo(request: Request, identifier: UUID, photo_id: UUID,
                                     observation_id: UUID | None = None, flush_id: UUID | None = None,
                                     harvest_id: UUID | None = None, caption: str | None = None,
                                     captured_at: str | None = None):
        return await upload_photo(request, identifier, photo_id, observation_id,
                                  flush_id=flush_id, harvest_id=harvest_id, caption=caption,
                                  captured_at=captured_at, **container_media)

    @app.delete('/api/v1/containers/{identifier}/photos/{photo_id}')
    def remove_container_photo(request: Request, identifier: UUID, photo_id: UUID):
        require_session(request, mutation=True)
        return domain_call(lambda: delete_photo(require_storage(), str(identifier), str(photo_id), **container_media))

    @app.put('/api/v1/containers/{identifier}/cover/{photo_id}')
    def set_container_cover(request: Request, identifier: UUID, photo_id: UUID):
        require_session(request, mutation=True)
        return domain_call(lambda: choose_cover(
            require_storage(), str(identifier), str(photo_id), **container_media
        ))

    @app.get('/api/v1/inventory')
    def inventory_catalog(request: Request):
        require_session(request)
        return domain_call(lambda: inventory.read_inventory(require_storage()))

    @app.get('/api/v1/inventory/history')
    def inventory_history(request: Request, offset: int = 0):
        require_session(request)
        if offset < 0:
            raise HTTPException(422, 'Inventory history offset must be nonnegative.')
        return domain_call(lambda: inventory.read_history(require_storage(), offset))

    @app.post('/api/v1/inventory/stock')
    def add_stock(request: Request, body: AddStockItem):
        require_session(request, mutation=True)
        return domain_call(lambda: inventory.add_stock(require_storage(), body))

    @app.post('/api/v1/inventory/equipment')
    def add_equipment(request: Request, body: AddEquipment):
        require_session(request, mutation=True)
        return domain_call(lambda: inventory.add_equipment(require_storage(), body))

    @app.post('/api/v1/inventory/adjustments')
    def adjust_stock(request: Request, body: AdjustStock):
        require_session(request, mutation=True)
        return domain_call(lambda: inventory.adjust_stock(require_storage(), body))

    @app.post('/api/v1/inventory/equipment/{identifier}/allocate')
    def allocate_equipment(request: Request, identifier: UUID, body: ConfirmInventory):
        require_session(request, mutation=True)
        return domain_call(lambda: inventory.allocate_equipment(require_storage(), str(identifier), body))

    @app.post('/api/v1/inventory/equipment/{identifier}/release')
    def release_equipment(request: Request, identifier: UUID, body: ReleaseEquipment):
        require_session(request, mutation=True)
        return domain_call(lambda: inventory.release_equipment(require_storage(), str(identifier), body))

    @app.post('/api/v1/inventory/material-lists')
    def add_material_list(request: Request, body: SaveMaterialList):
        require_session(request, mutation=True)
        return domain_call(lambda: inventory.save_material_list(require_storage(), None, body))

    @app.put('/api/v1/inventory/material-lists/{identifier}')
    def edit_material_list(request: Request, identifier: UUID, body: SaveMaterialList):
        require_session(request, mutation=True)
        return domain_call(lambda: inventory.save_material_list(require_storage(), str(identifier), body))

    @app.post('/api/v1/inventory/registration-preview')
    def preview_inventory(request: Request, body: RegistrationInventoryPreview):
        require_session(request, mutation=True)
        return domain_call(lambda: inventory.preview_registration_inventory(require_storage(), body))

    @app.post('/api/v1/inventory/activities/{identifier}/correct')
    def correct_stock(request: Request, identifier: UUID, body: ConfirmInventory):
        require_session(request, mutation=True)
        return domain_call(lambda: inventory.correct_stock(require_storage(), str(identifier), body))

    @app.get('/api/v1/lineage/{identifier}')
    def lineage(request: Request, identifier: UUID, ancestors: int = 1, descendants: int = 1):
        require_session(request)
        if not (0 <= ancestors <= 6 and 0 <= descendants <= 6):
            raise HTTPException(422, 'Lineage depth must be from 0 to 6 steps.')
        return domain_call(lambda: read_lineage(require_storage(), str(identifier), ancestors, descendants))

    @app.post('/api/v1/lineage/{identifier}')
    def add_source(request: Request, identifier: UUID, body: RecordSource):
        require_session(request, mutation=True)
        return domain_call(lambda: record_source(require_storage(), str(identifier), body))

    @app.post('/api/v1/lineage/{identifier}/corrections')
    def correct_lineage_source(request: Request, identifier: UUID, body: CorrectSource):
        require_session(request, mutation=True)
        return domain_call(lambda: correct_source(require_storage(), str(identifier), body))

    @app.put('/api/v1/cultures/{identifier}/volume')
    def update_culture_volume(request: Request, identifier: UUID, body: MeasureVolume):
        require_session(request, mutation=True)
        return domain_call(lambda: measure_culture_volume(require_storage(), str(identifier), body))

    @app.post('/api/v1/cultures/{identifier}/syringe-usage')
    def log_syringe_usage(request: Request, identifier: UUID, body: RecordSyringeUsage):
        require_session(request, mutation=True)
        return domain_call(lambda: use_syringe(require_storage(), str(identifier), body))

    @app.put('/api/v1/cultures/{identifier}/lifecycle')
    def update_lifecycle(request: Request, identifier: UUID, body: LifecycleChange):
        require_session(request, mutation=True)
        return domain_call(lambda: change_lifecycle(require_storage(), str(identifier), body))

    @app.put('/api/v1/cultures/{identifier}/archive')
    def update_archive(request: Request, identifier: UUID, body: ArchiveChange):
        require_session(request, mutation=True)
        return domain_call(lambda: change_archive(require_storage(), str(identifier), body))

    @app.get('/api/v1/cultures/{identifier}/discard-preview')
    def preview_material_discard(request: Request, identifier: UUID):
        require_session(request)
        with require_storage().engine.connect() as connection:
            return domain_call(lambda: material_workflow.discard_preview(connection, str(identifier)))

    @app.post('/api/v1/cultures/{identifier}/discard')
    def discard_material(request: Request, identifier: UUID, body: material_workflow.DiscardCommand):
        require_session(request, mutation=True)
        return domain_call(lambda: material_workflow.discard(require_storage(), str(identifier), body))

    @app.post('/api/v1/cultures/{identifier}/clear-review')
    def clear_material_review(request: Request, identifier: UUID, body: ConfirmedChange):
        require_session(request, mutation=True)
        return domain_call(lambda: material_workflow.clear_review(require_storage(), str(identifier), body))

    @app.get('/api/v1/cultures/{identifier}/delete-preview')
    def preview_material_deletion(request: Request, identifier: UUID):
        require_session(request)
        with require_storage().engine.connect() as connection:
            return domain_call(lambda: material_deletion.delete_preview(connection, str(identifier)))

    @app.delete('/api/v1/cultures/{identifier}')
    def delete_material(request: Request, identifier: UUID, body: material_deletion.DeleteMaterial):
        require_session(request, mutation=True)
        return domain_call(lambda: material_deletion.delete_material(require_storage(), str(identifier), body))

    @app.post('/api/v1/cultures/{identifier}/test')
    def test_material(request: Request, identifier: UUID, body: material_workflow.StartTest):
        require_session(request, mutation=True)
        return domain_call(lambda: material_workflow.start_test(require_storage(), str(identifier), body))

    @app.put('/api/v1/cultures/{identifier}/test-result')
    def save_material_test_result(request: Request, identifier: UUID, body: material_workflow.TestResult):
        require_session(request, mutation=True)
        return domain_call(lambda: material_workflow.record_test_result(require_storage(), str(identifier), body))

    @app.post('/api/v1/cultures/{identifier}/release-test-syringe')
    def release_test_syringe(request: Request, identifier: UUID, body: ConfirmedChange):
        require_session(request, mutation=True)
        return domain_call(lambda: material_workflow.release_syringe(require_storage(), str(identifier), body))

    @app.post('/api/v1/cultures/{identifier}/observations')
    def observe_culture(request: Request, identifier: UUID, body: AddObservation):
        require_session(request, mutation=True)
        return domain_call(lambda: add_observation(require_storage(), str(identifier), body))

    @app.put('/api/v1/cultures/{identifier}/photos/{photo_id}')
    async def attach_photo(request: Request, identifier: UUID, photo_id: UUID, observation_id: UUID | None = None):
        return await upload_photo(request, identifier, photo_id, observation_id)

    @app.delete('/api/v1/cultures/{identifier}/photos/{photo_id}')
    def remove_culture_photo(request: Request, identifier: UUID, photo_id: UUID):
        require_session(request, mutation=True)
        return domain_call(lambda: delete_photo(require_storage(), str(identifier), str(photo_id)))

    async def read_photo_body(request):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_PHOTO_BYTES:
                raise HTTPException(413, 'Choose a photo up to 20 MiB.')
            data.extend(chunk)
        return data

    async def upload_photo(request, identifier, photo_id, observation_id, *, flush_id=None, harvest_id=None,
                           caption=None, captured_at=None, **record_access):
        require_session(request, mutation=True)
        storage = require_storage()
        data = await read_photo_body(request)
        try:
            metadata = None
            if any(value is not None for value in (flush_id, harvest_id, caption, captured_at)):
                metadata = PhotoMetadata(flush_id=flush_id, harvest_id=harvest_id,
                                         caption=caption, captured_at=captured_at)
            return await run_in_threadpool(domain_call, lambda: save_photo(
                storage, str(identifier), str(photo_id), str(observation_id) if observation_id else None,
                data, metadata=metadata, **record_access
            ))
        except InvalidPhoto as error:
            raise HTTPException(422, str(error)) from error

    @app.put('/api/v1/cultures/{identifier}/cover/{photo_id}')
    def set_cover(request: Request, identifier: UUID, photo_id: UUID):
        require_session(request, mutation=True)
        return domain_call(lambda: choose_cover(require_storage(), str(identifier), str(photo_id)))

    @app.get('/api/v1/culture-photos/{photo_id}')
    def culture_photo(request: Request, photo_id: UUID, thumbnail: bool = False):
        require_session(request, image=True)
        path, mime = domain_call(lambda: read_photo(require_storage(), str(photo_id), thumbnail))
        return FileResponse(path, media_type=mime)

    @app.get('/api/v1/preferences/cultures/{tab}')
    def culture_preference(request: Request, tab: CultureTab):
        require_session(request)
        value, revision = require_storage().get_setting('culture_library', tab, CulturePreferences().model_dump())
        return {**value, 'revision': revision}

    @app.put('/api/v1/preferences/cultures/{tab}')
    def update_culture_preference(request: Request, tab: CultureTab, body: CulturePreferenceUpdate):
        require_session(request, mutation=True)
        value = body.model_dump(exclude={'revision'})
        revision = domain_call(lambda: require_storage().set_setting('culture_library', tab, value, body.revision))
        return {**value, 'revision': revision}

    @app.get("/api/v1/health", response_model=Health)
    def health() -> Health:
        return Health()

    @app.get('/api/v1/storage')
    def storage():
        if database is None or not database.ready:
            raise HTTPException(503, 'Opa TEK storage is unavailable. Check the deployment and persistent data volume.')
        summary = database.summary()
        summary['deployment'] = 'docker'
        return summary

    @app.get('/r/{identifier}', include_in_schema=False)
    def desktop_record_link(identifier: UUID):
        kind = physical_record_kind(require_storage(), identifier)
        if kind == 'culture':
            target = f'/#/cultures?record={identifier}'
        elif kind == 'container':
            target = f'/#/grows?container={identifier}'
        else:
            raise HTTPException(404, 'Record not found.')
        return RedirectResponse(target, status_code=303, headers={'Cache-Control': 'no-store'})

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        page = frontend_dist / "index.html"
        if not page.is_file():
            raise HTTPException(503, "Frontend has not been built. See README.md.")
        return FileResponse(page, headers={"Cache-Control": "no-cache"})

    assets = frontend_dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")
    return app


app = create_app()
