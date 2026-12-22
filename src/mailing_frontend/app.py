"""The mailing management frontend (mailing Spec 3, change 4): a small Flask app served by the ``mailing`` container.

Screens: Resumen (overview), Destinatarios, Configuración, Cambios, Vista previa y envío manual. Coddi admins only
(``access.resolve_admin``: the dashboard's signed session, same ``SECRET_KEY``); any other request gets ``403`` and no
data. Every change goes through the config store (validation, version check, audit entry naming the admin). On a
non-production machine the store keys are ``development``: production recipients cannot be changed from there.

``create_app()`` builds the app; ``src/mailing_frontend/__main__.py`` runs it with the mail schedulers.
"""

from __future__ import annotations

import secrets
from typing import Optional

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for

from src.mailing import config, config_store, state_store
from src.utils.logger import get_logger

from . import access, views

logger = get_logger(__name__)

CSRF_KEY = "mailing_frontend_csrf"


def _secret_key() -> str:
    from config.settings import get_settings

    return get_settings().secret_key


def create_app(secret_key: Optional[str] = None) -> Flask:
    app = Flask(__name__, template_folder="templates")
    app.secret_key = secret_key or _secret_key()
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

    @app.before_request
    def _guard():
        if request.endpoint in ("health", "static"):
            return None
        username = access.resolve_admin(None)
        if not username:
            logger.warning("mailing frontend: denied request to %s", request.path)
            return jsonify({"error": "forbidden"}), 403
        request.environ["mailing.admin"] = username
        if request.method == "POST":
            token = request.form.get("csrf_token", "")
            if not token or not secrets.compare_digest(token, session.get(CSRF_KEY, "")):
                abort(400)
        return None

    @app.context_processor
    def _common():
        if CSRF_KEY not in session:
            session[CSRF_KEY] = secrets.token_urlsafe(24)
        return {"csrf_token": session[CSRF_KEY], "admin": request.environ.get("mailing.admin"),
                "environment": config.environment_name(), "config_source": config_store.source(),
                "state_reads": state_store.read_source(), "weekdays": config.WEEKDAYS,
                "groups": {config.GROUP_CLIENT: "Cliente", config.GROUP_TECHNICAL: "Coddi Técnico",
                           config.GROUP_MANAGEMENT: "Coddi Gerencia"}}

    def _actor() -> str:
        return request.environ["mailing.admin"]

    def _user_data() -> dict:
        return {"username": _actor()}

    def _doc_or_none():
        try:
            return config_store.read_current()
        except Exception as exc:  # noqa: BLE001
            flash(f"No se pudo leer la configuración: {exc}", "error")
            return None

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "role": config.process_role(), "environment": config.environment_name()})

    @app.get("/")
    def overview():
        try:
            rows = views.overview_rows()
        except config_store.ConfigUnavailable as exc:
            rows = []
            flash(f"Configuración no disponible: {exc}", "error")
        found = _doc_or_none()
        return render_template("overview.html", rows=rows, seeded=bool(found))

    @app.post("/seed")
    def seed():
        created = config_store.initialize(_actor())
        flash("Configuración inicializada con los valores actuales." if created else "La configuración ya existía.", "info")
        return redirect(url_for("overview"))

    @app.get("/recipients")
    def recipients_page():
        found = _doc_or_none()
        if not found:
            return render_template("not_seeded.html")
        doc, _ = found
        lists = sorted(doc.get("recipients", {}))
        selected = request.args.get("list") or (lists[0] if lists else None)
        return render_template("recipients.html", doc=doc, lists=lists, selected=selected,
                               contacts=doc.get("recipients", {}).get(selected, []))

    @app.post("/recipients")
    def recipients_save():
        list_name = request.form.get("list", "")
        try:
            views.edit_recipients(list_name, request.form.get("action", ""), request.form,
                                  int(request.form.get("version", "0")), _actor())
            flash("Cambio guardado. Aplica al próximo envío que no haya comenzado.", "info")
        except config_store.ConfigConflict as exc:
            flash(f"{exc}", "error")
        except (config_store.ConfigError, views.EditError) as exc:
            flash(f"No se guardó: {exc}", "error")
        return redirect(url_for("recipients_page", list=list_name))

    @app.get("/settings")
    def settings_page():
        found = _doc_or_none()
        if not found:
            return render_template("not_seeded.html")
        return render_template("settings.html", doc=found[0], fixed=views.FIXED_SETTINGS,
                               kinds=views.FLEET_KIND_LABELS)

    @app.post("/settings")
    def settings_save():
        try:
            views.edit_settings(request.form, int(request.form.get("version", "0")), _actor())
            flash("Cambio guardado. Aplica a los envíos que aún no comienzan; revise el próximo envío en el Resumen.", "info")
        except config_store.ConfigConflict as exc:
            flash(f"{exc}", "error")
        except (config_store.ConfigError, views.EditError) as exc:
            flash(f"No se guardó: {exc}", "error")
        return redirect(url_for("settings_page"))

    @app.get("/changes")
    def changes():
        try:
            entries = config_store.audit_entries()
        except Exception as exc:  # noqa: BLE001
            entries = []
            flash(f"No se pudo leer el registro de cambios: {exc}", "error")
        return render_template("changes.html", entries=entries)

    @app.get("/send")
    def send_page():
        from src.mailing import service

        client = config.normalize_client(request.args.get("client") or "emin")
        preview = None
        try:
            preview = service.build_preview(client, _user_data())
        except Exception as exc:  # noqa: BLE001 - shown on the screen
            flash(f"No se pudo construir la vista previa: {getattr(exc, 'user_message', exc)}", "error")
        clients = sorted(config_store.weekly_schedules(include_disabled=True))
        return render_template("send.html", client=client, clients=clients, preview=preview,
                               contacts=views.allowed_manual_recipients(client))

    @app.post("/send")
    def send_now():
        from src.mailing import service

        client = config.normalize_client(request.form.get("client") or "")
        allowed = {c["email"].lower() for c in views.allowed_manual_recipients(client)}
        chosen = [email for email in request.form.getlist("emails") if email.lower() in allowed]
        try:
            result = service.send_manual(client, chosen, _user_data())
            level = "info" if result.get("ok") else ("warning" if result.get("status") == "unknown" else "error")
            flash(result.get("message") or result.get("status"), level)
        except Exception as exc:  # noqa: BLE001
            flash(f"No se envió: {getattr(exc, 'user_message', exc)}", "error")
        return redirect(url_for("send_page", client=client))

    return app
