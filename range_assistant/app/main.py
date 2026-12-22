"""HTTP API and the mobile web UI. Ingress is the front door; no host port is published."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from app import (
    attention,
    batteries,
    csv_import,
    drills,
    features,
    guides,
    ha_backup,
    ingress_guard,
    loaners,
    maintenance,
    price_watch,
    range_guide,
    range_plans,
    recalls,
    sessions,
    weather,
    wishlist,
)
from app.db import connect, current_version, migrate, prune_backups, transaction
from app.errors import AppError, BadInput, Conflict, NotFound
from app.exporting import export_zip, import_zip
from app.lock import data_lock
from app.mqtt_pub import MqttPublisher
from app.photos import resolve_stored, store_upload, thumb_or_original, unlink_stored
from app.pin import COOKIE as PIN_COOKIE
from app.pin import HEADER as PIN_HEADER
from app.pin import OPEN_PATHS as PIN_OPEN
from app.pin import TOKEN_TTL, Locked, PinStore
from app.recall_sources import NO_PAGE
from app.report import (
    REPORT_FIELDS,
    build_html,
    build_pdf,
    build_theft_pdf,
    parse_fields,
)
from app.repository import (
    add_cleaning,
    add_owner_photo,
    add_serial,
    adjust_ammo,
    create_accessory,
    create_ammo,
    create_firearm,
    create_firearm_note,
    create_license,
    create_location,
    create_range_day,
    create_round_adjustment,
    dashboard,
    delete_accessory,
    delete_ammo,
    delete_cleaning,
    delete_firearm,
    delete_firearm_note,
    delete_license,
    delete_location,
    delete_photo,
    delete_range_day,
    delete_round_adjustment,
    delete_serial,
    get_accessory,
    get_ammo,
    get_firearm,
    get_license,
    get_photo_row,
    get_range_day,
    list_accessories,
    list_ammo,
    list_firearms,
    list_licenses,
    list_locations,
    list_range_days,
    local_today,
    note_search_text,
    parse_today,
    set_status,
    update_accessory,
    update_ammo,
    update_cleaning,
    update_firearm,
    update_firearm_note,
    update_license,
    update_location,
    update_range_day,
    update_round_adjustment,
    update_serial,
)
from app.rounds import local_now_naive
from app.settings import Settings, load_settings
from app.suggestions import suggestions

log = logging.getLogger(__name__)
STATIC = Path(__file__).resolve().parent / "static"
_STATUS = {BadInput: 400, NotFound: 404, Conflict: 409, features.FeatureOff: 404}


def with_db(settings: Settings, fn):
    with data_lock:
        conn = connect(settings.db_path)
        try:
            return fn(conn)
        finally:
            conn.close()


def _today(settings: Settings):
    return parse_today(local_today())


def _asset_version(version: str) -> str:
    """Version plus a short fingerprint of the CSS and JS, so a webview never keeps stale files."""
    static = Path(__file__).parent / "static"
    stamp = 0
    for name in ("css/app.css", "js/app.js", "js/offline.js", "js/planqueue.js", "js/shottimer.js"):
        try:
            stamp ^= int((static / name).stat().st_mtime)
        except OSError:
            pass
    return f"{version}-{stamp % 1000000:06d}"


def _touch(request: Request) -> None:
    publisher = getattr(request.app.state, "mqtt", None)
    if publisher is not None:
        publisher.notify()


def _save_photo(settings: Settings, raw: bytes, kind: str, content_type: str | None, filename: str | None):
    return store_upload(settings, raw, kind, content_type, filename)


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings = load_settings()
        settings.ensure_dirs()
        app.state.settings = settings
        try:
            ha_backup.recover_on_start(settings.data_dir)
        except Exception:
            log.exception("Could not check the Home Assistant backup copy; starting normally")
        app.state.pin = PinStore(settings.data_dir)
        if settings.reset_pin and app.state.pin.enabled:
            app.state.pin.clear()
            log.warning("reset_pin is on: the app PIN was removed. Turn reset_pin off in the add-on options.")
        conn = connect(settings.db_path)
        try:
            version = migrate(conn, settings.backup_dir)
            prune_backups(settings.backup_dir)
        finally:
            conn.close()
        log.info("Schema version %s, data in %s", version, settings.data_dir)
        # A consistent copy for Home Assistant backups, so a stopped add-on always has a recent one.
        ha_backup.refresh(settings.data_dir, "startup")
        snapshot_timer = ha_backup.PeriodicSnapshot(settings.data_dir)
        snapshot_timer.start()
        publisher = None
        if settings.mqtt_enabled:
            try:
                publisher = MqttPublisher(settings)
                publisher.start()
            except Exception:
                log.exception("MQTT did not start; the app will keep running")
                publisher = None
        app.state.mqtt = publisher
        watcher = None
        if settings.recall_watch:
            try:
                watcher = recalls.DailyWatcher(
                    lambda fn: with_db(settings, fn),
                    settings.recall_notify,
                    on_done=lambda: publisher.notify() if publisher else None,
                    enabled=lambda: with_db(settings, lambda conn: features.is_on(conn, "recall_watch")),
                )
                watcher.start()
            except Exception:
                log.exception("Recall watch did not start; the app will keep running")
                watcher = None
        app.state.recall_watcher = watcher
        prices = None
        try:
            prices = price_watch.DailyWatcher(
                lambda fn: with_db(settings, fn),
                settings.price_notify or settings.recall_notify,
                enabled=lambda: with_db(settings, lambda conn: features.is_on(conn, "price_watch") and features.is_on(conn, "wishlist")),
                on_done=lambda: publisher.notify() if publisher else None,
            )
            prices.start()
        except Exception:
            log.exception("Price watch did not start; the app will keep running")
            prices = None
        yield
        if prices is not None:
            prices.stop()
        snapshot_timer.stop()
        ha_backup.refresh(settings.data_dir, "shutdown")
        if watcher is not None:
            watcher.stop()
        if publisher is not None:
            publisher.stop()

    app = FastAPI(title="Range Assistant", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(AppError)
    async def app_error(_request: Request, exc: AppError):
        return JSONResponse({"detail": str(exc)}, status_code=_STATUS.get(type(exc), 400))

    @app.middleware("http")
    async def cache_headers(request: Request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.middleware("http")
    async def feature_gate(request: Request, call_next):
        feature = features.gate_for(request.method, request.url.path)
        if feature is not None:
            settings = getattr(request.app.state, "settings", None)
            if settings is not None and not with_db(settings, lambda conn: features.is_on(conn, feature)):
                return JSONResponse({"detail": str(features.FeatureOff(feature))}, status_code=404)
        return await call_next(request)

    @app.middleware("http")
    async def pin_gate(request: Request, call_next):
        path = request.url.path
        store = getattr(request.app.state, "pin", None)
        if store is not None and path.startswith("/api/") and path not in PIN_OPEN and store.enabled:
            token = request.headers.get(PIN_HEADER) or request.cookies.get(PIN_COOKIE)
            if not store.token_ok(token):
                return JSONResponse({"detail": "Locked. Enter your PIN.", "locked": True}, status_code=401, headers={"Cache-Control": "no-store"})
        return await call_next(request)

    def _unlocked(request: Request) -> bool:
        store: PinStore = request.app.state.pin
        if not store.enabled:
            return True
        return store.token_ok(request.headers.get(PIN_HEADER) or request.cookies.get(PIN_COOKIE))

    @app.get("/api/pin/status")
    def pin_status(request: Request):
        store: PinStore = request.app.state.pin
        return {
            "enabled": store.enabled,
            "unlocked": _unlocked(request),
            "reset_pin_on": request.app.state.settings.reset_pin,
            "wait_seconds": store.wait_seconds(),
        }

    def _with_cookie(request: Request, body: dict) -> JSONResponse:
        store: PinStore = request.app.state.pin
        token = store.token()
        response = JSONResponse({**body, "token": token})
        ingress = request.headers.get("x-ingress-path", "").rstrip("/")
        response.set_cookie(PIN_COOKIE, token, max_age=TOKEN_TTL, path=(ingress or "") + "/", httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return response

    @app.post("/api/pin/unlock")
    def pin_unlock(request: Request, payload: dict = Body(...)):
        store: PinStore = request.app.state.pin
        if not store.enabled:
            return {"enabled": False, "unlocked": True, "token": None}
        try:
            ok = store.verify(str(payload.get("pin") or ""))
        except Locked as exc:
            return JSONResponse({"detail": f"Too many tries. Wait {exc.args[0]} seconds.", "wait_seconds": exc.args[0]}, status_code=429)
        if not ok:
            wait = store.wait_seconds()
            detail = f"Wrong PIN. Wait {wait} seconds." if wait else "Wrong PIN"
            return JSONResponse({"detail": detail, "wait_seconds": wait}, status_code=403)
        return _with_cookie(request, {"enabled": True, "unlocked": True})

    @app.post("/api/pin/lock")
    def pin_lock(request: Request):
        response = JSONResponse({"locked": request.app.state.pin.enabled})
        ingress = request.headers.get("x-ingress-path", "").rstrip("/")
        response.delete_cookie(PIN_COOKIE, path=(ingress or "") + "/")
        return response

    @app.put("/api/pin")
    def pin_set(request: Request, payload: dict = Body(...)):
        if request.app.state.settings.reset_pin:
            raise BadInput("Turn off reset_pin in the add-on options and restart before setting a PIN")
        store: PinStore = request.app.state.pin
        try:
            store.set_pin(str(payload.get("pin") or ""), payload.get("current_pin"))
        except Locked as exc:
            raise BadInput(f"Too many tries. Wait {exc.args[0]} seconds.") from exc
        return _with_cookie(request, {"enabled": True, "unlocked": True})

    @app.delete("/api/pin")
    def pin_remove(request: Request, payload: dict = Body(default={})):
        store: PinStore = request.app.state.pin
        try:
            store.remove(payload.get("current_pin"))
        except Locked as exc:
            raise BadInput(f"Too many tries. Wait {exc.args[0]} seconds.") from exc
        response = JSONResponse({"enabled": False})
        ingress = request.headers.get("x-ingress-path", "").rstrip("/")
        response.delete_cookie(PIN_COOKIE, path=(ingress or "") + "/")
        return response

    def _prefs(conn) -> dict:
        on = features.states(conn)
        row = conn.execute("SELECT value FROM app_settings WHERE key = 'privacy_mode'").fetchone()
        saved = bool(row and row[0] == "1")
        # The saved choice is kept while the controls are off, but nothing is masked.
        return {"privacy_mode": saved and on["privacy"], "features": on}

    @app.get("/api/prefs")
    def prefs_get(request: Request):
        return with_db(request.app.state.settings, _prefs)

    @app.patch("/api/prefs")
    def prefs_set(request: Request, payload: dict = Body(...)):
        def write(conn):
            if "privacy_mode" in payload:
                features.require(conn, "privacy")
                value = "1" if payload.get("privacy_mode") in (True, 1, "1", "true") else "0"
                with transaction(conn):
                    conn.execute(
                        "INSERT INTO app_settings (key, value) VALUES ('privacy_mode', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (value,),
                    )
            return _prefs(conn)

        return with_db(request.app.state.settings, write)

    @app.get("/api/features")
    def features_get(request: Request):
        settings: Settings = request.app.state.settings

        def read(conn):
            return {"features": features.listing(conn), "groups": list(features.GROUPS), "recall_daily_check": bool(settings.recall_watch)}

        return with_db(settings, read)

    @app.patch("/api/features")
    def features_set(request: Request, payload: dict = Body(...)):
        settings: Settings = request.app.state.settings

        def write(conn):
            with transaction(conn):
                features.set_states(conn, payload.get("features", payload) if isinstance(payload, dict) else payload)
            return {"features": features.listing(conn), "groups": list(features.GROUPS), "recall_daily_check": bool(settings.recall_watch)}

        result = with_db(settings, write)
        _touch(request)  # MQTT drops or restores the sensors of whatever changed
        return result

    @app.post("/api/import/csv")
    async def csv_import_route(
        request: Request,
        file: UploadFile = File(...),
        mapping: str = Form(""),
        dry_run: str = Form("true"),
    ):
        import json as _json

        settings: Settings = request.app.state.settings
        raw = await file.read()
        chosen = None
        if mapping.strip():
            try:
                chosen = _json.loads(mapping)
            except ValueError as exc:
                raise BadInput("Column mapping is not valid") from exc
            if not isinstance(chosen, dict):
                raise BadInput("Column mapping is not valid")
        apply_it = str(dry_run).strip().lower() in {"false", "0", "no"}
        today = local_today()

        def run(conn):
            result = csv_import.plan(conn, raw, chosen)
            out = csv_import.public(result)
            out["dry_run"] = not apply_it
            if apply_it:
                out["applied"] = csv_import.apply(conn, result, settings.backup_dir, today)
            return out

        out = with_db(settings, run)
        if apply_it:
            _touch(request)
        return out

    @app.get("/api/report/fields")
    def report_fields():
        return [{"key": key, "label": label} for key, label in REPORT_FIELDS.items()]

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index(request: Request):
        ingress = request.headers.get("x-ingress-path", "").rstrip("/")
        base_href = f"{ingress}/" if ingress else "/"
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        html = html.replace("__BASE_HREF__", base_href).replace("__INGRESS_BASE__", ingress)
        html = html.replace("__ASSET_VERSION__", _asset_version(request.app.state.settings.version))
        return HTMLResponse(html)

    @app.get("/api/health")
    def health(request: Request):
        settings: Settings = request.app.state.settings

        def read(conn):
            return current_version(conn)

        return {
            "ok": True,
            "version": settings.version,
            "schema": with_db(settings, read),
            "expiration_warning_days": settings.expiration_warning_days,
        }

    @app.get("/api/dashboard")
    def home(request: Request):
        settings: Settings = request.app.state.settings
        today = _today(settings)
        return with_db(settings, lambda conn: dashboard(conn, today, settings.expiration_warning_days))

    @app.post("/api/attention/firearms/{firearm_id}")
    def attention_dismiss(request: Request, firearm_id: int, payload: dict = Body(...)):
        """Swipe on Home: clear a gun from Needs attention, or snooze it for 30 days."""
        settings: Settings = request.app.state.settings
        today = _today(settings)

        def run(conn):
            raw = dashboard(conn, today, settings.expiration_warning_days, apply_dismissals=False)["needs_attention"]
            return attention.dismiss(conn, firearm_id, str(payload.get("action") or ""), raw, today)

        return _db_touch(request, run)

    @app.delete("/api/attention/firearms/{firearm_id}", status_code=204)
    def attention_undo(request: Request, firearm_id: int):
        with_db(request.app.state.settings, lambda conn: attention.undo(conn, firearm_id))
        _touch(request)

    @app.delete("/api/attention")
    def attention_restore(request: Request):
        restored = with_db(request.app.state.settings, attention.restore_all)
        _touch(request)
        return {"restored": restored}

    @app.get("/api/suggestions")
    def suggestion_list(request: Request, field: str):
        settings: Settings = request.app.state.settings
        return with_db(settings, lambda conn: suggestions(conn, field))

    @app.get("/api/locations")
    def locations(request: Request):
        return with_db(request.app.state.settings, list_locations)

    @app.post("/api/locations", status_code=201)
    def create_location_route(request: Request, payload: dict = Body(...)):
        result = with_db(request.app.state.settings, lambda conn: create_location(conn, payload))
        _touch(request)
        return result

    @app.patch("/api/locations/{location_id}")
    def update_location_route(request: Request, location_id: int, payload: dict = Body(...)):
        result = with_db(
            request.app.state.settings,
            lambda conn: update_location(conn, location_id, payload),
        )
        _touch(request)
        return result

    @app.delete("/api/locations/{location_id}", status_code=204)
    def delete_location_route(request: Request, location_id: int):
        with_db(request.app.state.settings, lambda conn: delete_location(conn, location_id))
        _touch(request)

    @app.get("/api/firearms")
    def firearms(request: Request, status: str = "owned"):
        def read(conn):
            guns = list_firearms(conn, status)
            log = note_search_text(conn)
            for gun in guns:
                # Lets the list search find words in notes. Never sent to MQTT.
                gun["notes_text"] = " ".join(part for part in (gun.get("notes") or "", log.get(gun["id"], "")) if part)
            return guns

        return with_db(request.app.state.settings, read)

    @app.post("/api/firearms/{firearm_id}/status")
    def firearm_status_route(request: Request, firearm_id: int, payload: dict = Body(...)):
        today = local_today()
        result = with_db(request.app.state.settings, lambda conn: set_status(conn, firearm_id, payload, today))
        _touch(request)
        return result

    @app.get("/api/firearms/{firearm_id}/theft-report.pdf")
    def theft_report_one(request: Request, firearm_id: int):
        return _theft_pdf(request, [firearm_id])

    @app.get("/api/theft-report.pdf")
    def theft_report_many(request: Request, ids: str = ""):
        try:
            chosen = [int(part) for part in ids.split(",") if part.strip()]
        except ValueError as exc:
            raise BadInput("ids must be firearm ids separated by commas") from exc
        if not chosen:
            raise BadInput("Pick at least one firearm")
        return _theft_pdf(request, chosen)

    def _theft_pdf(request: Request, chosen: list[int]):
        settings: Settings = request.app.state.settings
        today = _today(settings)
        blob = with_db(settings, lambda conn: build_theft_pdf(conn, settings.files_dir, today, chosen))
        return Response(
            blob,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="theft-report-{today.isoformat()}.pdf"'},
        )

    @app.get("/api/accessories")
    def accessories_list(request: Request):
        return with_db(request.app.state.settings, list_accessories)

    @app.post("/api/accessories", status_code=201)
    def create_accessory_route(request: Request, payload: dict = Body(...)):
        today = local_today()
        result = with_db(request.app.state.settings, lambda conn: create_accessory(conn, payload, today))
        _touch(request)
        return result

    @app.get("/api/accessories/{accessory_id}")
    def accessory_detail(request: Request, accessory_id: int):
        return with_db(request.app.state.settings, lambda conn: get_accessory(conn, accessory_id))

    @app.patch("/api/accessories/{accessory_id}")
    def update_accessory_route(request: Request, accessory_id: int, payload: dict = Body(...)):
        today = local_today()
        result = with_db(request.app.state.settings, lambda conn: update_accessory(conn, accessory_id, payload, today))
        _touch(request)
        return result

    @app.delete("/api/accessories/{accessory_id}", status_code=204)
    def delete_accessory_route(request: Request, accessory_id: int):
        with_db(request.app.state.settings, lambda conn: delete_accessory(conn, accessory_id))
        _touch(request)

    @app.post("/api/firearms", status_code=201)
    def create_firearm_route(request: Request, payload: dict = Body(...)):
        today = local_today()
        result = with_db(
            request.app.state.settings,
            lambda conn: create_firearm(conn, payload, today),
        )
        _touch(request)
        return result

    @app.post("/api/accessories/{accessory_id}/battery-changed", status_code=201)
    def battery_changed(request: Request, accessory_id: int, payload: dict = Body(default={})):
        today = local_today()

        def run(conn):
            batteries.record_change(conn, accessory_id, payload or {}, today)
            return get_accessory(conn, accessory_id)

        return _db_touch(request, run)

    @app.delete("/api/battery-changes/{change_id}")
    def battery_change_delete(request: Request, change_id: int):
        def run(conn):
            accessory_id = batteries.delete_change(conn, change_id)
            return get_accessory(conn, accessory_id)

        return _db_touch(request, run)

    # --- Recall watch -------------------------------------------------------
    @app.get("/api/recalls")
    def recalls_overview(request: Request):
        def run(conn):
            return {
                "status": recalls.status_summary(conn, recalls.is_running()),
                "hits": recalls.list_hits(conn),
                "no_page": list(NO_PAGE),
            }

        return _read(request, run)

    @app.post("/api/recalls/check", status_code=202)
    def recalls_check(request: Request):
        settings: Settings = request.app.state.settings
        started = recalls.start_check(
            lambda fn: with_db(settings, fn), settings.recall_notify, on_done=lambda: _touch(request)
        )
        return {"started": started, "running": recalls.is_running()}

    @app.post("/api/recalls/{hit_id}/{action}")
    def recall_action(request: Request, hit_id: int, action: str):
        status = {"dismiss": "dismissed", "not-mine": "not_mine", "restore": "new"}.get(action)
        if status is None:
            raise NotFound("Unknown action")
        return _db_touch(request, lambda conn: recalls.set_hit_status(conn, hit_id, status))

    @app.get("/api/firearms/{firearm_id}")
    def firearm_detail(request: Request, firearm_id: int):
        return with_db(request.app.state.settings, lambda conn: get_firearm(conn, firearm_id))

    # --- Round-count adjustments ------------------------------------------
    @app.post("/api/firearms/{firearm_id}/round-adjustments", status_code=201)
    def add_round_adjustment(request: Request, firearm_id: int, payload: dict = Body(...)):
        today = local_today()
        return _db_touch(request, lambda conn: create_round_adjustment(conn, firearm_id, payload, today))

    @app.patch("/api/round-adjustments/{adjustment_id}")
    def edit_round_adjustment(request: Request, adjustment_id: int, payload: dict = Body(...)):
        today = local_today()
        return _db_touch(request, lambda conn: update_round_adjustment(conn, adjustment_id, payload, today))

    @app.delete("/api/round-adjustments/{adjustment_id}", status_code=204)
    def remove_round_adjustment(request: Request, adjustment_id: int):
        _db_touch(request, lambda conn: delete_round_adjustment(conn, adjustment_id))

    # --- Notes ------------------------------------------------------------
    @app.post("/api/firearms/{firearm_id}/notes", status_code=201)
    def add_note(request: Request, firearm_id: int, payload: dict = Body(...)):
        today = local_today()
        return with_db(request.app.state.settings, lambda conn: create_firearm_note(conn, firearm_id, payload, today))

    @app.patch("/api/notes/{note_id}")
    def edit_note(request: Request, note_id: int, payload: dict = Body(...)):
        return with_db(request.app.state.settings, lambda conn: update_firearm_note(conn, note_id, payload))

    @app.delete("/api/notes/{note_id}", status_code=204)
    def remove_note(request: Request, note_id: int):
        settings: Settings = request.app.state.settings
        for name in with_db(settings, lambda conn: delete_firearm_note(conn, note_id)):
            unlink_stored(settings, name)

    @app.post("/api/notes/{note_id}/photos", status_code=201)
    async def note_photo(request: Request, note_id: int, file: UploadFile = File(...), caption: str = Form("")):
        settings: Settings = request.app.state.settings
        stored = await _accept_upload(settings, file, "note")
        try:
            photo, old = with_db(settings, lambda conn: add_owner_photo(conn, "note", note_id, "note", caption, stored))
        except Exception:
            unlink_stored(settings, stored["filename"])
            raise
        for name in old:
            unlink_stored(settings, name)
        return photo

    # --- Range Mode -------------------------------------------------------
    def _db_touch(request: Request, fn):
        result = with_db(request.app.state.settings, fn)
        _touch(request)
        return result

    @app.post("/api/firearms/{firearm_id}/magazines", status_code=201)
    def add_magazine(request: Request, firearm_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: sessions.create_magazine(conn, firearm_id, payload))

    # --- Range Guide and planned range days -----------------------------------
    @app.get("/api/range-guide")
    def range_guide_get(request: Request):
        return with_db(request.app.state.settings, range_guide.guide)

    @app.get("/api/range-plans")
    def range_plans_list(request: Request, when: str = "upcoming"):
        today = local_today()
        return with_db(request.app.state.settings, lambda conn: range_plans.list_plans(conn, when, today))

    @app.post("/api/range-plans", status_code=201)
    def range_plans_create(request: Request, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: range_plans.create_plan(conn, payload))

    @app.get("/api/range-plans/today")
    def range_plans_today(request: Request, today: str | None = None):
        day = today or local_today()
        return {"plan": with_db(request.app.state.settings, lambda conn: range_plans.plan_for_today(conn, day))}

    @app.get("/api/range-plans/{plan_id}")
    def range_plans_get(request: Request, plan_id: int):
        return with_db(request.app.state.settings, lambda conn: range_plans.get_plan(conn, plan_id))

    @app.patch("/api/range-plans/{plan_id}")
    def range_plans_update(request: Request, plan_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: range_plans.update_plan(conn, plan_id, payload))

    @app.delete("/api/range-plans/{plan_id}", status_code=204)
    def range_plans_delete(request: Request, plan_id: int):
        _db_touch(request, lambda conn: range_plans.delete_plan(conn, plan_id))

    @app.post("/api/range-plans/{plan_id}/todos", status_code=201)
    def range_plans_todo_add(request: Request, plan_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: range_plans.add_todo(conn, plan_id, payload))

    @app.patch("/api/range-plans/{plan_id}/todos/{todo_id}")
    def range_plans_todo_update(request: Request, plan_id: int, todo_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: range_plans.update_todo(conn, plan_id, todo_id, payload))

    @app.delete("/api/range-plans/{plan_id}/todos/{todo_id}", status_code=204)
    def range_plans_todo_delete(request: Request, plan_id: int, todo_id: int):
        _db_touch(request, lambda conn: range_plans.delete_todo(conn, plan_id, todo_id))

    @app.post("/api/range-plans/{plan_id}/checks", status_code=201)
    def range_plans_check_add(request: Request, plan_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: range_plans.add_check(conn, plan_id, payload))

    @app.patch("/api/range-plans/{plan_id}/checks/{check_id}")
    def range_plans_check_update(request: Request, plan_id: int, check_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: range_plans.update_check(conn, plan_id, check_id, payload))

    @app.delete("/api/range-plans/{plan_id}/checks/{check_id}", status_code=204)
    def range_plans_check_delete(request: Request, plan_id: int, check_id: int):
        _db_touch(request, lambda conn: range_plans.delete_check(conn, plan_id, check_id))

    # --- Shot timer and drills ------------------------------------------------
    @app.get("/api/drills")
    def drills_list(request: Request):
        return with_db(request.app.state.settings, drills.list_drills)

    @app.post("/api/drills", status_code=201)
    def drills_create(request: Request, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: drills.create_drill(conn, payload))

    @app.patch("/api/drills/{drill_id}")
    def drills_update(request: Request, drill_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: drills.update_drill(conn, drill_id, payload))

    @app.delete("/api/drills/{drill_id}", status_code=204)
    def drills_delete(request: Request, drill_id: int):
        _db_touch(request, lambda conn: drills.delete_drill(conn, drill_id))

    @app.get("/api/drill-runs")
    def drill_runs_list(
        request: Request,
        range_day_id: int | None = None,
        firearm_id: int | None = None,
        session_id: int | None = None,
        drill: str | None = None,
        limit: int = 50,
    ):
        return with_db(
            request.app.state.settings,
            lambda conn: drills.list_runs(conn, range_day_id=range_day_id, firearm_id=firearm_id, session_id=session_id, drill_key=drill, limit=limit),
        )

    @app.post("/api/drill-runs", status_code=201)
    def drill_runs_create(request: Request, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: drills.create_run(conn, payload))

    @app.patch("/api/drill-runs/{run_id}")
    def drill_runs_update(request: Request, run_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: drills.update_run(conn, run_id, payload))

    @app.delete("/api/drill-runs/{run_id}", status_code=204)
    def drill_runs_delete(request: Request, run_id: int):
        _db_touch(request, lambda conn: drills.delete_run(conn, run_id))

    @app.get("/api/firearms/{firearm_id}/drill-bests")
    def drill_bests(request: Request, firearm_id: int):
        return with_db(request.app.state.settings, lambda conn: drills.bests_for_gun(conn, firearm_id))

    # --- Wish list ----------------------------------------------------------
    def _read(request: Request, fn):
        return with_db(request.app.state.settings, fn)

    @app.post("/api/price-watch/links/{link_id}")
    def price_watch_set(request: Request, link_id: int, payload: dict = Body(...)):
        """Watch price on or off. Turning it on checks the page right away."""
        settings: Settings = request.app.state.settings
        on = price_watch.validate_watch(payload)

        def toggle(conn):
            features.require(conn, "wishlist")
            price_watch.set_watch(conn, link_id, on)

        with_db(settings, toggle)
        if on:
            price_watch.check_one(lambda fn: with_db(settings, fn), link_id)
        _touch(request)
        return with_db(settings, lambda conn: price_watch.link_view(conn, link_id))

    @app.post("/api/price-watch/links/{link_id}/check")
    def price_watch_check(request: Request, link_id: int):
        settings: Settings = request.app.state.settings
        with_db(settings, lambda conn: features.require(conn, "wishlist"))
        price_watch.check_one(lambda fn: with_db(settings, fn), link_id)
        _touch(request)
        return with_db(settings, lambda conn: price_watch.link_view(conn, link_id))

    @app.get("/api/price-watch/alerts")
    def price_watch_alerts(request: Request):
        return with_db(request.app.state.settings, price_watch.open_alerts)

    @app.post("/api/price-watch/alerts/{alert_id}/dismiss", status_code=204)
    def price_watch_dismiss(request: Request, alert_id: int):
        with_db(request.app.state.settings, lambda conn: price_watch.dismiss(conn, alert_id))
        _touch(request)

    @app.get("/api/wishlist")
    def wishlist_list(request: Request, kind: str | None = None, acquired: int = 0):
        return _read(request, lambda conn: wishlist.list_wishes(conn, kind or None, bool(acquired)))

    @app.post("/api/wishlist", status_code=201)
    def wishlist_create(request: Request, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: wishlist.create_wish(conn, payload))

    @app.get("/api/wishlist/{wish_id}")
    def wishlist_get(request: Request, wish_id: int):
        return _read(request, lambda conn: wishlist.get_wish(conn, wish_id))

    @app.patch("/api/wishlist/{wish_id}")
    def wishlist_update(request: Request, wish_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: wishlist.update_wish(conn, wish_id, payload))

    @app.delete("/api/wishlist/{wish_id}", status_code=204)
    def wishlist_delete(request: Request, wish_id: int):
        settings: Settings = request.app.state.settings
        names = with_db(settings, lambda conn: wishlist.delete_wish(conn, wish_id))
        for name in names:
            unlink_stored(settings, name)
        _touch(request)

    @app.post("/api/wishlist/{wish_id}/move")
    def wishlist_move(request: Request, wish_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: wishlist.move_wish(conn, wish_id, str(payload.get("direction") or "")))

    @app.post("/api/wishlist/{wish_id}/got-it")
    def wishlist_got_it(request: Request, wish_id: int):
        today = local_today()
        return _db_touch(request, lambda conn: wishlist.got_it(conn, wish_id, today))

    @app.post("/api/wishlist/{wish_id}/reopen")
    def wishlist_reopen(request: Request, wish_id: int):
        return _db_touch(request, lambda conn: wishlist.reopen(conn, wish_id))

    @app.post("/api/wishlist/{wish_id}/photo", status_code=201)
    async def wishlist_photo(request: Request, wish_id: int, file: UploadFile = File(...)):
        settings: Settings = request.app.state.settings
        stored = await _accept_upload(settings, file, "gallery")
        try:
            photo, old = with_db(settings, lambda conn: add_owner_photo(conn, "wish", wish_id, "gallery", "", stored))
        except Exception:
            unlink_stored(settings, stored["filename"])
            raise
        for name in old:
            unlink_stored(settings, name)
        _touch(request)
        return photo

    # --- Cleaning guides ----------------------------------------------------
    @app.get("/api/firearms/{firearm_id}/guides")
    def guides_list(request: Request, firearm_id: int):
        def read(conn):
            row = conn.execute("SELECT make, model FROM firearms WHERE id = ?", (firearm_id,)).fetchone()
            if row is None:
                raise NotFound("Firearm not found")
            return guides.firearm_guides(conn, firearm_id, row["make"], row["model"])

        return _read(request, read)

    @app.post("/api/firearms/{firearm_id}/guides", status_code=201)
    def guides_add(request: Request, firearm_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: guides.add_guide(conn, firearm_id, payload))

    @app.patch("/api/guides/{guide_id}")
    def guides_update(request: Request, guide_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: guides.update_guide(conn, guide_id, payload))

    @app.delete("/api/guides/{guide_id}", status_code=204)
    def guides_delete(request: Request, guide_id: int):
        _db_touch(request, lambda conn: guides.delete_guide(conn, guide_id))

    # --- Maintenance ------------------------------------------------------
    @app.patch("/api/cleanings/{cleaning_id}")
    def edit_cleaning(request: Request, cleaning_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: update_cleaning(conn, cleaning_id, payload))

    @app.delete("/api/cleanings/{cleaning_id}")
    def remove_cleaning(request: Request, cleaning_id: int):
        return _db_touch(request, lambda conn: delete_cleaning(conn, cleaning_id))

    @app.post("/api/firearms/{firearm_id}/parts", status_code=201)
    def add_part(request: Request, firearm_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: maintenance.create_part(conn, firearm_id, payload))

    @app.patch("/api/parts/{part_id}")
    def edit_part(request: Request, part_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: maintenance.update_part(conn, part_id, payload))

    @app.post("/api/parts/{part_id}/replace")
    def replace_part(request: Request, part_id: int, payload: dict = Body(default={})):
        return _db_touch(request, lambda conn: maintenance.replace_part(conn, part_id, payload or {}))

    @app.delete("/api/parts/{part_id}", status_code=204)
    def remove_part(request: Request, part_id: int):
        _db_touch(request, lambda conn: maintenance.delete_part(conn, part_id))

    @app.patch("/api/part-installs/{install_id}")
    def edit_install(request: Request, install_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: maintenance.update_install(conn, install_id, payload))

    @app.delete("/api/part-installs/{install_id}")
    def remove_install(request: Request, install_id: int):
        return _db_touch(request, lambda conn: maintenance.delete_install(conn, install_id))

    @app.get("/api/firearms/{firearm_id}/magazine-preview")
    def magazine_preview(request: Request, firearm_id: int, capacity: int = 15, style: str = "auto", baseplate: str = "auto"):
        return with_db(
            request.app.state.settings,
            lambda conn: sessions.preview_magazine(conn, firearm_id, {"capacity": capacity, "style": style, "baseplate": baseplate}),
        )

    @app.patch("/api/magazines/{mag_id}")
    def edit_magazine(request: Request, mag_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: sessions.update_magazine(conn, mag_id, payload))

    @app.delete("/api/magazines/{mag_id}", status_code=204)
    def remove_magazine(request: Request, mag_id: int):
        _db_touch(request, lambda conn: sessions.delete_magazine(conn, mag_id))

    @app.put("/api/firearms/{firearm_id}/quick-buttons")
    def gun_quick_buttons(request: Request, firearm_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: sessions.set_firearm_quick_buttons(conn, firearm_id, payload.get("buttons")))

    @app.get("/api/settings/quick-buttons")
    def get_quick_buttons(request: Request):
        return {"buttons": with_db(request.app.state.settings, sessions.global_quick_buttons)}

    @app.put("/api/settings/quick-buttons")
    def put_quick_buttons(request: Request, payload: dict = Body(...)):
        return {"buttons": _db_touch(request, lambda conn: sessions.set_global_quick_buttons(conn, payload.get("buttons")))}

    # --- Loaner guns (1.11.0) ------------------------------------------------
    @app.get("/api/loaners")
    def loaners_list(request: Request):
        return with_db(request.app.state.settings, loaners.list_all)

    @app.post("/api/loaners", status_code=201)
    def loaners_create(request: Request, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: loaners.create_loaner(conn, payload))

    @app.get("/api/loaners/{loaner_id}")
    def loaners_get(request: Request, loaner_id: int):
        return with_db(request.app.state.settings, lambda conn: loaners.get_loaner(conn, loaner_id))

    @app.patch("/api/loaners/{loaner_id}")
    def loaners_update(request: Request, loaner_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: loaners.update_loaner(conn, loaner_id, payload))

    @app.delete("/api/loaners/{loaner_id}", status_code=204)
    def loaners_delete(request: Request, loaner_id: int):
        _db_touch(request, lambda conn: loaners.delete_loaner(conn, loaner_id))

    @app.post("/api/loaners/{loaner_id}/convert")
    def loaners_convert(request: Request, loaner_id: int):
        return _db_touch(request, lambda conn: loaners.convert_loaner(conn, loaner_id))

    @app.post("/api/loaners/{loaner_id}/wishlist")
    def loaners_wishlist(request: Request, loaner_id: int):
        def run(conn):
            features.require(conn, "wishlist")
            return loaners.wish_from_loaner(conn, loaner_id)

        return _db_touch(request, run)

    @app.get("/api/sessions/active")
    def active_session(request: Request):
        def read(conn):
            session_id = sessions.active_session_id(conn)
            return {"session": sessions.get_session(conn, session_id) if session_id else None}

        return with_db(request.app.state.settings, read)

    @app.post("/api/sessions", status_code=201)
    def start_session(request: Request, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: sessions.start_session(conn, payload))

    @app.get("/api/sessions/{session_id}")
    def session_detail(request: Request, session_id: int):
        return with_db(request.app.state.settings, lambda conn: sessions.get_session(conn, session_id))

    @app.post("/api/sessions/{session_id}/taps")
    def session_tap(request: Request, session_id: int, payload: dict = Body(...)):
        def run(conn):
            if str(payload.get("kind") or "") == "malfunction":
                features.require(conn, "malfunctions")
            return sessions.add_tap(conn, session_id, payload)

        return _db_touch(request, run)

    @app.post("/api/sessions/{session_id}/undo")
    def session_undo(request: Request, session_id: int, payload: dict = Body(default={})):
        return _db_touch(request, lambda conn: sessions.undo_tap(conn, session_id, payload or {}))

    @app.post("/api/sessions/{session_id}/guns")
    def session_add_gun(request: Request, session_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: sessions.add_session_gun(conn, session_id, payload))

    @app.patch("/api/sessions/{session_id}/guns/{firearm_id}")
    def session_edit_gun(request: Request, session_id: int, firearm_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: sessions.update_session_gun(conn, session_id, firearm_id, payload))

    @app.delete("/api/sessions/{session_id}/guns/{firearm_id}")
    def session_remove_gun(request: Request, session_id: int, firearm_id: int):
        return _db_touch(request, lambda conn: sessions.remove_session_gun(conn, session_id, firearm_id))

    @app.patch("/api/sessions/{session_id}/plan/checks/{check_id}")
    def session_plan_check(request: Request, session_id: int, check_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: sessions.set_session_plan_item(conn, session_id, "check", check_id, payload))

    @app.patch("/api/sessions/{session_id}/plan/todos/{todo_id}")
    def session_plan_todo(request: Request, session_id: int, todo_id: int, payload: dict = Body(...)):
        return _db_touch(request, lambda conn: sessions.set_session_plan_item(conn, session_id, "todo", todo_id, payload))

    @app.post("/api/sessions/{session_id}/end")
    def session_end(request: Request, session_id: int, payload: dict = Body(default={})):
        payload = _autofill_weather(request, {**(payload or {}), "shot_date": local_now_naive()[:10]})
        payload.pop("shot_date", None)
        return _db_touch(request, lambda conn: sessions.end_session(conn, session_id, payload))

    @app.delete("/api/sessions/{session_id}", status_code=204)
    def session_discard(request: Request, session_id: int):
        _db_touch(request, lambda conn: sessions.discard_session(conn, session_id))

    @app.patch("/api/firearms/{firearm_id}")
    def update_firearm_route(request: Request, firearm_id: int, payload: dict = Body(...)):
        today = local_today()
        result = with_db(
            request.app.state.settings,
            lambda conn: update_firearm(conn, firearm_id, payload, today),
        )
        _touch(request)
        return result

    @app.delete("/api/firearms/{firearm_id}", status_code=204)
    def delete_firearm_route(request: Request, firearm_id: int):
        settings: Settings = request.app.state.settings
        names = with_db(settings, lambda conn: delete_firearm(conn, firearm_id))
        for name in names:
            unlink_stored(settings, name)
        _touch(request)

    @app.post("/api/firearms/{firearm_id}/serials", status_code=201)
    def create_serial_route(request: Request, firearm_id: int, payload: dict = Body(...)):
        result = with_db(
            request.app.state.settings,
            lambda conn: add_serial(conn, firearm_id, payload),
        )
        _touch(request)
        return result

    @app.patch("/api/serials/{serial_id}")
    def update_serial_route(request: Request, serial_id: int, payload: dict = Body(...)):
        result = with_db(
            request.app.state.settings,
            lambda conn: update_serial(conn, serial_id, payload),
        )
        _touch(request)
        return result

    @app.delete("/api/serials/{serial_id}", status_code=204)
    def delete_serial_route(request: Request, serial_id: int):
        settings: Settings = request.app.state.settings
        names = with_db(settings, lambda conn: delete_serial(conn, serial_id))
        for name in names:
            unlink_stored(settings, name)
        _touch(request)

    @app.post("/api/firearms/{firearm_id}/cleanings", status_code=201)
    def cleaning_route(request: Request, firearm_id: int, payload: dict = Body(...)):
        today = local_today()
        result = with_db(
            request.app.state.settings,
            lambda conn: add_cleaning(conn, firearm_id, payload, today),
        )
        _touch(request)
        return result

    @app.get("/api/range-days")
    def range_days(request: Request):
        return with_db(request.app.state.settings, list_range_days)

    def _autofill_weather(request: Request, payload: dict) -> dict:
        """Fill weather for a range day happening today, if a weather entity is set."""
        settings = request.app.state.settings
        if not settings.weather_entity or (payload.get("weather") or "").strip():
            return payload
        if not with_db(settings, lambda conn: features.is_on(conn, "weather")):
            return payload
        day = str(payload.get("shot_date") or payload.get("shot_at") or "")[:10]
        if day and day != local_now_naive()[:10]:
            return payload
        text, _status = weather.current_weather(settings.weather_entity)
        if text:
            payload = {**payload, "weather": text}
        return payload

    @app.get("/api/weather")
    def weather_now(request: Request):
        settings = request.app.state.settings
        if not with_db(settings, lambda conn: features.is_on(conn, "weather")):
            return {"configured": False, "weather": None, "status": "off"}
        text, status = weather.current_weather(settings.weather_entity)
        return {"configured": bool(settings.weather_entity), "weather": text, "status": status}

    @app.post("/api/range-days", status_code=201)
    def create_range_day_route(request: Request, payload: dict = Body(...)):
        payload = _autofill_weather(request, payload)
        result = with_db(request.app.state.settings, lambda conn: create_range_day(conn, payload))
        _touch(request)
        return result

    @app.get("/api/range-days/{day_id}")
    def range_day_detail(request: Request, day_id: int):
        return with_db(request.app.state.settings, lambda conn: get_range_day(conn, day_id))

    @app.patch("/api/range-days/{day_id}")
    def update_range_day_route(request: Request, day_id: int, payload: dict = Body(...)):
        result = with_db(
            request.app.state.settings,
            lambda conn: update_range_day(conn, day_id, payload),
        )
        _touch(request)
        return result

    @app.delete("/api/range-days/{day_id}", status_code=204)
    def delete_range_day_route(request: Request, day_id: int):
        settings: Settings = request.app.state.settings
        names = with_db(settings, lambda conn: delete_range_day(conn, day_id))
        for name in names:
            unlink_stored(settings, name)
        _touch(request)

    @app.get("/api/ammo")
    def ammo_list(request: Request):
        # With Ammo tracking off the list is empty, so every ammo picker and shortcut disappears on its own.
        return with_db(request.app.state.settings, lambda conn: list_ammo(conn) if features.is_on(conn, "ammo") else [])

    @app.post("/api/ammo", status_code=201)
    def create_ammo_route(request: Request, payload: dict = Body(...)):
        result = with_db(request.app.state.settings, lambda conn: create_ammo(conn, payload))
        _touch(request)
        return result

    @app.get("/api/ammo/{ammo_id}")
    def ammo_detail(request: Request, ammo_id: int):
        return with_db(request.app.state.settings, lambda conn: get_ammo(conn, ammo_id))

    @app.patch("/api/ammo/{ammo_id}")
    def update_ammo_route(request: Request, ammo_id: int, payload: dict = Body(...)):
        result = with_db(request.app.state.settings, lambda conn: update_ammo(conn, ammo_id, payload))
        _touch(request)
        return result

    @app.post("/api/ammo/{ammo_id}/adjust")
    def adjust_ammo_route(request: Request, ammo_id: int, payload: dict = Body(...)):
        result = with_db(request.app.state.settings, lambda conn: adjust_ammo(conn, ammo_id, payload))
        _touch(request)
        return result

    @app.delete("/api/ammo/{ammo_id}", status_code=204)
    def delete_ammo_route(request: Request, ammo_id: int):
        with_db(request.app.state.settings, lambda conn: delete_ammo(conn, ammo_id))
        _touch(request)

    @app.get("/api/licenses")
    def licenses(request: Request):
        settings: Settings = request.app.state.settings
        today = _today(settings)
        return with_db(
            settings,
            lambda conn: list_licenses(conn, today, settings.expiration_warning_days),
        )

    @app.post("/api/licenses", status_code=201)
    def create_license_route(request: Request, payload: dict = Body(...)):
        settings: Settings = request.app.state.settings
        today = _today(settings)
        result = with_db(
            settings,
            lambda conn: create_license(conn, payload, today, settings.expiration_warning_days),
        )
        _touch(request)
        return result

    @app.get("/api/licenses/{license_id}")
    def license_detail(request: Request, license_id: int):
        settings: Settings = request.app.state.settings
        today = _today(settings)
        return with_db(
            settings,
            lambda conn: get_license(conn, license_id, today, settings.expiration_warning_days),
        )

    @app.patch("/api/licenses/{license_id}")
    def update_license_route(request: Request, license_id: int, payload: dict = Body(...)):
        settings: Settings = request.app.state.settings
        today = _today(settings)
        result = with_db(
            settings,
            lambda conn: update_license(conn, license_id, payload, today, settings.expiration_warning_days),
        )
        _touch(request)
        return result

    @app.delete("/api/licenses/{license_id}", status_code=204)
    def delete_license_route(request: Request, license_id: int):
        settings: Settings = request.app.state.settings
        names = with_db(settings, lambda conn: delete_license(conn, license_id))
        for name in names:
            unlink_stored(settings, name)
        _touch(request)

    async def _accept_upload(settings: Settings, file: UploadFile, kind: str):
        raw = await file.read()
        return _save_photo(settings, raw, kind, file.content_type, file.filename)

    @app.post("/api/firearms/{firearm_id}/photos", status_code=201)
    async def firearm_photo(
        request: Request,
        firearm_id: int,
        file: UploadFile = File(...),
        kind: str = Form(...),
        caption: str = Form(""),
    ):
        settings: Settings = request.app.state.settings
        stored = await _accept_upload(settings, file, kind)
        try:
            photo, old = with_db(
                settings,
                lambda conn: add_owner_photo(conn, "firearm", firearm_id, kind, caption, stored),
            )
        except Exception:
            unlink_stored(settings, stored["filename"])
            raise
        for name in old:
            unlink_stored(settings, name)
        _touch(request)
        return photo

    @app.post("/api/serials/{serial_id}/photo", status_code=201)
    async def serial_photo(
        request: Request,
        serial_id: int,
        file: UploadFile = File(...),
        caption: str = Form(""),
    ):
        settings: Settings = request.app.state.settings
        stored = await _accept_upload(settings, file, "serial")
        try:
            photo, old = with_db(
                settings,
                lambda conn: add_owner_photo(conn, "serial", serial_id, "serial", caption, stored),
            )
        except Exception:
            unlink_stored(settings, stored["filename"])
            raise
        for name in old:
            unlink_stored(settings, name)
        _touch(request)
        return photo

    @app.post("/api/range-days/{day_id}/photos", status_code=201)
    async def range_photo(
        request: Request,
        day_id: int,
        file: UploadFile = File(...),
        caption: str = Form(""),
    ):
        settings: Settings = request.app.state.settings
        stored = await _accept_upload(settings, file, "target")
        try:
            photo, old = with_db(
                settings,
                lambda conn: add_owner_photo(conn, "range_day", day_id, "target", caption, stored),
            )
        except Exception:
            unlink_stored(settings, stored["filename"])
            raise
        for name in old:
            unlink_stored(settings, name)
        _touch(request)
        return photo

    @app.post("/api/licenses/{license_id}/photos", status_code=201)
    async def license_photo(
        request: Request,
        license_id: int,
        file: UploadFile = File(...),
        kind: str = Form(...),
        caption: str = Form(""),
    ):
        settings: Settings = request.app.state.settings
        stored = await _accept_upload(settings, file, kind)
        try:
            photo, old = with_db(
                settings,
                lambda conn: add_owner_photo(conn, "license", license_id, kind, caption, stored),
            )
        except Exception:
            unlink_stored(settings, stored["filename"])
            raise
        for name in old:
            unlink_stored(settings, name)
        _touch(request)
        return photo

    @app.delete("/api/photos/{photo_id}", status_code=204)
    def delete_photo_route(request: Request, photo_id: int):
        settings: Settings = request.app.state.settings
        name = with_db(settings, lambda conn: delete_photo(conn, photo_id))
        unlink_stored(settings, name)
        _touch(request)

    @app.get("/api/photos/{photo_id}/file")
    def photo_file(request: Request, photo_id: int):
        settings: Settings = request.app.state.settings
        row = with_db(settings, lambda conn: get_photo_row(conn, photo_id))
        path = resolve_stored(settings, row["filename"])
        return FileResponse(path, media_type=row["content_type"] or "application/octet-stream")

    @app.get("/api/photos/{photo_id}/thumb")
    def photo_thumb(request: Request, photo_id: int):
        settings: Settings = request.app.state.settings
        row = with_db(settings, lambda conn: get_photo_row(conn, photo_id))
        if row["content_type"] == "application/pdf" or str(row["filename"]).endswith(".pdf"):
            raise NotFound("No preview for this file")
        path, media = thumb_or_original(settings, row["filename"])
        if media == "application/octet-stream":
            media = row["content_type"] or media
        return FileResponse(path, media_type=media)

    @app.get("/api/backups/status")
    def backups_status(request: Request):
        settings: Settings = request.app.state.settings
        return with_db(settings, lambda conn: ha_backup.status(conn, settings.data_dir))

    @app.get("/api/export")
    def export_route(request: Request):
        settings: Settings = request.app.state.settings
        path = export_zip(settings)
        try:
            with_db(settings, ha_backup.record_export)
        except Exception:
            log.exception("Could not record the export time")
        filename = f"range-assistant-{local_today()}.zip"
        return FileResponse(
            path,
            media_type="application/zip",
            filename=filename,
            background=BackgroundTask(path.unlink, missing_ok=True),
        )

    @app.post("/api/import")
    async def import_route(request: Request, file: UploadFile = File(...)):
        settings: Settings = request.app.state.settings
        settings.ensure_dirs()
        dest = settings.data_dir / "tmp" / "upload-restore.zip"
        content = await file.read()
        if len(content) > 1024 * 1024 * 1024:
            raise BadInput("That backup is too large")
        dest.write_bytes(content)
        try:
            result = import_zip(settings, dest)
        finally:
            dest.unlink(missing_ok=True)
        _touch(request)
        return result

    @app.get("/api/report.pdf")
    def report_pdf(request: Request, ids: str = "", fields: str | None = None):
        settings: Settings = request.app.state.settings
        today = _today(settings)
        try:
            chosen = [int(part) for part in ids.split(",") if part.strip()] or None
        except ValueError as exc:
            raise BadInput("ids must be firearm ids separated by commas") from exc
        shown = parse_fields(fields)
        blob = with_db(settings, lambda conn: build_pdf(conn, settings.files_dir, today, chosen, shown))
        return Response(
            blob,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="range-assistant-{today.isoformat()}.pdf"'},
        )

    @app.get("/api/report.html")
    def report_html(request: Request):
        settings: Settings = request.app.state.settings
        today = _today(settings)
        body = with_db(settings, lambda conn: build_html(conn, settings.files_dir, today))
        return Response(
            body,
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="range-assistant-{today.isoformat()}.html"'},
        )

    return app


app = create_app()
if ingress_guard.enabled():
    app = ingress_guard.wrap(app)
