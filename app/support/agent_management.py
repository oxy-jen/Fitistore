from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timedelta
from secrets import token_urlsafe
from urllib.parse import urlparse

from email_validator import EmailNotValidError, validate_email
from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db, socketio
from app.models import (
    AdminUser,
    SupportAgentInvitation,
    SupportAgentNameChangeRequest,
    SupportAgentPresence,
    SupportAuditEvent,
    SupportConversation,
)
from app.services.customer_mail import queue_email
from app.services.product_images import ImageStorageError, upload_image_bytes
from app.services.support_chat import current_admin, presence_is_fresh

logger = logging.getLogger(__name__)
support_team_bp = Blueprint("support_team", __name__, url_prefix="/admin/support")
support_agents_public_bp = Blueprint("support_agents", __name__, url_prefix="/support")
INVITATION_LIFETIME = timedelta(hours=48)
PROFILE_IMAGE_LIMIT = 2 * 1024 * 1024


@support_team_bp.after_request
def prevent_support_team_caching(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _require_support_user() -> AdminUser:
    admin = current_admin()
    if (
        not admin
        or admin.role not in {"owner", "admin", "support_agent"}
        or admin.support_knowledge_only
    ):
        abort(403)
    return admin


def _require_support_manager() -> AdminUser:
    admin = _require_support_user()
    if admin.role != "owner" and not (
        admin.role == "admin" and admin.can_manage_support_agents
    ):
        abort(403)
    return admin


def _require_owner() -> AdminUser:
    admin = _require_support_user()
    if admin.role != "owner":
        abort(403)
    return admin


def _normalized_name(value: object, *, limit: int = 100) -> str:
    return " ".join(str(value or "").split())[:limit]


def _audit(
    event_type: str,
    *,
    actor: AdminUser,
    target: AdminUser | None = None,
    details: str = "",
) -> None:
    db.session.add(
        SupportAuditEvent(
            actor_admin_id=actor.id,
            target_admin_id=target.id if target else None,
            event_type=event_type,
            details=details[:1000],
        )
    )


def _agent_status_payload(admin: AdminUser, active_counts: dict, resolved_counts: dict, ratings: dict) -> dict:
    presence = db.session.get(SupportAgentPresence, admin.id)
    online = bool(
        presence
        and presence.status in {"available", "busy"}
        and presence_is_fresh(presence.heartbeat_at)
    )
    return {
        "id": admin.id,
        "username": admin.username,
        "email": admin.email,
        "display_name": admin.display_name or admin.username,
        "biography": admin.biography,
        "profile_image_url": admin.profile_image_url,
        "active": admin.active,
        "activated": admin.email_verified_at is not None,
        "status": (
            presence.status
            if presence and (presence.status != "available" or online)
            else "away"
        ),
        "online": online,
        "active_conversations": active_counts.get(admin.id, 0),
        "resolved_conversations": resolved_counts.get(admin.id, 0),
        "average_rating": ratings.get(admin.id),
    }


def _new_invitation(admin_user: AdminUser, inviter: AdminUser):
    token = token_urlsafe(32)
    invitation = SupportAgentInvitation(
        admin_user_id=admin_user.id,
        invited_by_admin_id=inviter.id,
        token_hash=hashlib.sha256(token.encode("utf-8")).hexdigest(),
        expires_at=datetime.utcnow() + INVITATION_LIFETIME,
    )
    db.session.add(invitation)
    db.session.flush()
    base_url = (current_app.config.get("PUBLIC_BASE_URL") or "https://fitystore.top").rstrip("/")
    invitation_url = base_url + url_for("support_agents.accept_invitation", token=token)
    login_url = base_url + url_for("support_agents.agent_login")
    knowledge_only = admin_user.support_knowledge_only
    landing_url = base_url + url_for(
        "support_admin.knowledge" if knowledge_only else "support_admin.dashboard"
    )
    from html import escape

    safe_name = escape(admin_user.display_name or admin_user.username)
    safe_url = escape(invitation_url, quote=True)
    safe_login_url = escape(login_url, quote=True)
    safe_landing_url = escape(landing_url, quote=True)
    if knowledge_only:
        subject = "You’re invited to help train the FityStores support bot"
        html_body = (
            f"<p>Hello {safe_name},</p>"
            "<p>You have been invited to help maintain and train the FityStores support bot.</p>"
            f"<p>Your login username is <strong>{escape(admin_user.username)}</strong>.</p>"
            f'<p><a href="{safe_url}">Accept your invitation and set your password</a></p>'
            "<p>This single-use link expires in 48 hours.</p>"
            "<p>Your account is limited to the support bot knowledge workspace. It cannot "
            "access customer conversations, team management, or store administration.</p>"
            f'<p>After activation, <a href="{safe_login_url}">sign in at /support</a>. '
            f'You will be taken to the <a href="{safe_landing_url}">bot knowledge workspace</a>.</p>'
        )
        text_body = (
            f"Hello {admin_user.display_name or admin_user.username},\n\n"
            "You have been invited to help maintain and train the FityStores support bot.\n"
            f"Your login username is: {admin_user.username}\n"
            f"Accept your invitation and set your password: {invitation_url}\n\n"
            "This single-use link expires in 48 hours.\n\n"
            "Your account is limited to the support bot knowledge workspace. It cannot access "
            "customer conversations, team management, or store administration.\n"
            f"After activation, sign in at /support: {login_url}\n"
            f"Bot knowledge workspace: {landing_url}\n"
        )
    else:
        subject = "You’re invited to join FityStores Support"
        html_body = (
            f"<p>Hello {safe_name},</p>"
            "<p>You have been invited to join the FityStores customer-support team.</p>"
            f"<p>Your login username is <strong>{escape(admin_user.username)}</strong>.</p>"
            f'<p><a href="{safe_url}">Accept your invitation and set your password</a></p>'
            "<p>This single-use link expires in 48 hours.</p>"
            "<p>Your account is limited to a focused Support Inbox dashboard and cannot access "
            "store management or unrelated admin pages.</p>"
            f'<p>After activation, <a href="{safe_login_url}">sign in at /support with your username and password</a>. '
            f'Your <a href="{safe_landing_url}">Support Inbox dashboard</a> shows all customer conversations. '
            "Chats assigned to another agent are read-only; claim a waiting chat before replying.</p>"
            "<p>Use Profile in your dashboard to upload a JPEG, PNG, or WEBP profile image "
            "(up to 2 MB), or request a display-name change for manager approval.</p>"
        )
        text_body = (
            f"Hello {admin_user.display_name or admin_user.username},\n\n"
            "You have been invited to join the FityStores customer-support team.\n"
            f"Your login username is: {admin_user.username}\n"
            f"Accept your invitation and set your password: {invitation_url}\n\n"
            "This single-use link expires in 48 hours.\n\n"
            "Your account is limited to a focused Support Inbox dashboard. You cannot access "
            "store management or unrelated admin pages.\n"
            f"After activation, sign in at /support with your username and password: {login_url}\n"
            f"Your Support Inbox dashboard: {landing_url}\n"
            "The inbox shows all customer conversations. Chats assigned to another agent are "
            "read-only; claim a waiting chat before replying.\n\n"
            "Use Profile in your dashboard to upload a JPEG, PNG, or WEBP profile image "
            "(up to 2 MB), or request a display-name change for manager approval."
        )
    email = queue_email(
        admin_user.email,
        subject,
        "support_agent_invitation",
        f"support_agent_invitation:{invitation.id}",
        html_body=html_body,
        text_body=text_body,
        commit=False,
    )
    return invitation, email


def _safe_support_next(value: str) -> str:
    parsed = urlparse(value)
    if (
        not value.startswith("/")
        or value.startswith("//")
        or parsed.scheme
        or parsed.netloc
        or parsed.path not in {"/admin/support", "/admin/support/"}
        or "\\" in parsed.path
        or any(part in {".", ".."} for part in parsed.path.split("/"))
    ):
        return url_for("support_admin.dashboard")
    return value


@support_agents_public_bp.get("", strict_slashes=False)
def support_portal():
    return redirect(url_for("support_agents.agent_login"))


@support_agents_public_bp.route("/login", methods=["GET", "POST"])
def agent_login():
    next_url = _safe_support_next((request.values.get("next") or "").strip())
    admin = current_admin()
    if admin and admin.role in {"owner", "admin", "support_agent"}:
        if admin.support_knowledge_only:
            return redirect(url_for("support_admin.knowledge"))
        return redirect(next_url)

    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        user = AdminUser.query.filter(
            func.lower(AdminUser.username) == username
        ).first()
        if user and user.failed_logins >= 8:
            flash("Too many failed login attempts. Reset the password from the server.", "error")
        elif (
            user
            and user.active
            and user.deleted_at is None
            and user.role in {"owner", "admin", "support_agent"}
            and check_password_hash(user.password_hash, request.form.get("password", ""))
        ):
            user.failed_logins = 0
            db.session.commit()
            login_user(user)
            if user.support_knowledge_only:
                return redirect(url_for("support_admin.knowledge"))
            return redirect(next_url)
        else:
            if user:
                user.failed_logins += 1
                db.session.commit()
            flash("Invalid username or password.", "error")

    return render_template(
        "admin/support_agent_login.html",
        title="Support team sign in",
        next_url=next_url,
    )


def _dispatch_invitation(app, email_id: int) -> None:
    from app.support.routes import _dispatch_support_notice

    _dispatch_support_notice(app, email_id)


@support_team_bp.get("/team")
@login_required
def team_dashboard():
    _require_support_manager()
    return render_template("admin/support_team.html", title="Support team")


@support_team_bp.get("/api/agents")
@login_required
def list_agents():
    _require_support_manager()
    agents = AdminUser.query.filter_by(
        role="support_agent",
    ).filter(
        AdminUser.deleted_at.is_(None),
        AdminUser.support_knowledge_only.is_(False),
    ).order_by(
        AdminUser.display_name.asc(),
        AdminUser.username.asc(),
    ).all()
    active_rows = db.session.query(
        SupportConversation.assigned_admin_id,
        func.count(SupportConversation.id),
    ).filter(
        SupportConversation.status == "assigned",
        SupportConversation.assigned_admin_id.is_not(None),
    ).group_by(SupportConversation.assigned_admin_id).all()
    resolved_rows = db.session.query(
        SupportConversation.assigned_admin_id,
        func.count(SupportConversation.id),
    ).filter(
        SupportConversation.status == "closed",
        SupportConversation.assigned_admin_id.is_not(None),
    ).group_by(SupportConversation.assigned_admin_id).all()
    rating_rows = db.session.query(
        SupportConversation.assigned_admin_id,
        func.avg(SupportConversation.customer_rating),
    ).filter(
        SupportConversation.customer_rating.is_not(None),
        SupportConversation.assigned_admin_id.is_not(None),
    ).group_by(SupportConversation.assigned_admin_id).all()
    active_counts = dict(active_rows)
    resolved_counts = dict(resolved_rows)
    ratings = {
        admin_id: round(float(value), 2)
        for admin_id, value in rating_rows
        if value is not None
    }
    now = datetime.utcnow()
    invitations = SupportAgentInvitation.query.options(
        selectinload(SupportAgentInvitation.admin_user)
    ).filter(
        SupportAgentInvitation.admin_user.has(AdminUser.deleted_at.is_(None)),
        SupportAgentInvitation.admin_user.has(AdminUser.role == "support_agent"),
        SupportAgentInvitation.admin_user.has(
            AdminUser.support_knowledge_only.is_(False)
        ),
        SupportAgentInvitation.accepted_at.is_(None),
        SupportAgentInvitation.revoked_at.is_(None),
        SupportAgentInvitation.expires_at > now,
    ).order_by(SupportAgentInvitation.created_at.desc()).all()
    pending_changes = SupportAgentNameChangeRequest.query.options(
        selectinload(SupportAgentNameChangeRequest.admin_user)
    ).filter(
        SupportAgentNameChangeRequest.admin_user.has(AdminUser.deleted_at.is_(None)),
        SupportAgentNameChangeRequest.admin_user.has(
            AdminUser.support_knowledge_only.is_(False)
        ),
        SupportAgentNameChangeRequest.status == "pending",
    ).order_by(
        SupportAgentNameChangeRequest.created_at.asc()
    ).all()
    return jsonify(
        {
            "agents": [
                _agent_status_payload(agent, active_counts, resolved_counts, ratings)
                for agent in agents
            ],
            "invitations": [
                {
                    "id": invitation.id,
                    "email": invitation.admin_user.email,
                    "username": invitation.admin_user.username,
                    "display_name": invitation.admin_user.display_name,
                    "expires_at": invitation.expires_at.isoformat() + "Z",
                }
                for invitation in invitations
            ],
            "name_change_requests": [
                {
                    "id": change.id,
                    "agent_id": change.admin_user_id,
                    "agent_name": change.admin_user.display_name,
                    "current_name": change.current_name,
                    "requested_name": change.requested_name,
                    "created_at": change.created_at.isoformat() + "Z",
                }
                for change in pending_changes
            ],
            "administrators": [
                {
                    "id": admin.id,
                    "name": admin.display_name or admin.username,
                    "username": admin.username,
                    "can_manage_support_agents": admin.can_manage_support_agents,
                }
                for admin in (
                    AdminUser.query.filter_by(role="admin")
                    .order_by(AdminUser.username.asc())
                    .all()
                    if current_user.role == "owner"
                    else []
                )
            ],
        }
    )


@support_team_bp.post("/api/agents/invitations")
@login_required
def invite_agent():
    inviter = _require_support_manager()
    payload = request.get_json(silent=True) or {}
    name = _normalized_name(payload.get("name"))
    username = str(payload.get("username") or "").strip().lower()
    raw_email = str(payload.get("email") or "").strip()
    if not name or not username or not raw_email:
        return jsonify({"error": "Enter the agent’s full name, login username, and email address."}), 400
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,79}", username):
        return jsonify(
            {"error": "Use a 3–80 character username with letters, numbers, dots, underscores, or hyphens."}
        ), 400
    if AdminUser.query.filter(func.lower(AdminUser.username) == username).first():
        return jsonify({"error": "That login username is already in use."}), 409
    try:
        email = validate_email(raw_email, check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        return jsonify({"error": "Enter a valid email address."}), 400
    existing_email_account = AdminUser.query.filter(
        func.lower(AdminUser.email) == email,
        AdminUser.deleted_at.is_(None),
    ).first()
    if existing_email_account:
        if existing_email_account.role == "support_agent":
            if existing_email_account.support_knowledge_only:
                return jsonify(
                    {"error": "A bot trainer already uses this email address."}
                ), 409
            return jsonify(
                {
                    "error": (
                        "A support agent already uses this email address. Remove that "
                        "agent from the team before inviting them with the updated rules."
                    )
                }
            ), 409
        return jsonify(
            {"error": "An administrator account already uses this email address."}
        ), 409

    admin_user = AdminUser(
        username=username,
        password_hash=generate_password_hash(token_urlsafe(32)),
        email=email,
        role="support_agent",
        active=False,
        display_name=name,
    )
    try:
        db.session.add(admin_user)
        db.session.flush()
        invitation, queued_email = _new_invitation(admin_user, inviter)
        _audit("agent_invited", actor=inviter, target=admin_user)
        db.session.commit()
    except (SQLAlchemyError, ValueError):
        db.session.rollback()
        logger.exception("support_agent_invitation_failed")
        return jsonify({"error": "The agent invitation could not be queued. Please try again."}), 503

    if queued_email.status == "queued":
        try:
            socketio.start_background_task(
                _dispatch_invitation,
                current_app._get_current_object(),
                queued_email.id,
            )
        except Exception:
            logger.exception("support_agent_invitation_dispatch_start_failed invitation_id=%s", invitation.id)
    return jsonify(
        {
            "agent": {
                "id": admin_user.id,
                "username": admin_user.username,
                "email": admin_user.email,
                "display_name": admin_user.display_name,
                "active": admin_user.active,
            },
            "invitation": {
                "id": invitation.id,
                "status": queued_email.status,
                "expires_at": invitation.expires_at.isoformat() + "Z",
            },
        }
    ), 201


@support_team_bp.post("/knowledge/trainers/invitations")
@login_required
def invite_knowledge_trainer():
    inviter = _require_support_manager()
    name = _normalized_name(request.form.get("name"))
    username = str(request.form.get("username") or "").strip().lower()
    raw_email = str(request.form.get("email") or "").strip()
    if not name or not username or not raw_email:
        flash("Enter the trainer’s name, login username, and email address.", "error")
        return redirect(url_for("support_admin.knowledge"))
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,79}", username):
        flash(
            "Use a 3–80 character username with letters, numbers, dots, underscores, or hyphens.",
            "error",
        )
        return redirect(url_for("support_admin.knowledge"))
    if AdminUser.query.filter(func.lower(AdminUser.username) == username).first():
        flash("That login username is already in use.", "error")
        return redirect(url_for("support_admin.knowledge"))
    try:
        email = validate_email(raw_email, check_deliverability=False).normalized.lower()
    except EmailNotValidError:
        flash("Enter a valid email address.", "error")
        return redirect(url_for("support_admin.knowledge"))
    if AdminUser.query.filter(
        func.lower(AdminUser.email) == email,
        AdminUser.deleted_at.is_(None),
    ).first():
        flash("An active account already uses that email address.", "error")
        return redirect(url_for("support_admin.knowledge"))

    trainer = AdminUser(
        username=username,
        password_hash=generate_password_hash(token_urlsafe(32)),
        email=email,
        role="support_agent",
        active=False,
        support_knowledge_only=True,
        display_name=name,
    )
    try:
        db.session.add(trainer)
        db.session.flush()
        invitation, queued_email = _new_invitation(trainer, inviter)
        _audit("knowledge_trainer_invited", actor=inviter, target=trainer)
        db.session.commit()
    except (SQLAlchemyError, ValueError):
        db.session.rollback()
        logger.exception("support_knowledge_trainer_invitation_failed")
        flash("The trainer invitation could not be created. Please try again.", "error")
        return redirect(url_for("support_admin.knowledge"))

    if queued_email.status == "queued":
        try:
            socketio.start_background_task(
                _dispatch_invitation,
                current_app._get_current_object(),
                queued_email.id,
            )
        except Exception:
            logger.exception(
                "support_knowledge_trainer_invitation_dispatch_start_failed "
                "invitation_id=%s",
                invitation.id,
            )
        flash(
            "Trainer invitation queued. The single-use activation link expires in 48 hours.",
            "success",
        )
    else:
        flash(
            "The trainer account was created, but its invitation email was not queued. "
            "Check email delivery before relying on activation.",
            "error",
        )
    return redirect(url_for("support_admin.knowledge"))


def _knowledge_trainer_or_404(trainer_id: int) -> AdminUser:
    return AdminUser.query.filter_by(
        id=trainer_id,
        role="support_agent",
        support_knowledge_only=True,
    ).filter(
        AdminUser.deleted_at.is_(None),
    ).first_or_404()


@support_team_bp.post("/knowledge/trainers/<int:trainer_id>/active")
@login_required
def set_knowledge_trainer_active(trainer_id: int):
    actor = _require_support_manager()
    trainer = _knowledge_trainer_or_404(trainer_id)
    requested = request.form.get("active")
    if requested not in {"true", "false"}:
        flash("Choose whether the trainer account should be active.", "error")
        return redirect(url_for("support_admin.knowledge"))
    active = requested == "true"
    if active and not trainer.email_verified_at:
        flash("The trainer must accept the invitation and set a password first.", "error")
        return redirect(url_for("support_admin.knowledge"))
    if trainer.active == active:
        flash("The trainer account already has that status.", "info")
        return redirect(url_for("support_admin.knowledge"))
    try:
        trainer.active = active
        _audit(
            "knowledge_trainer_activated" if active else "knowledge_trainer_deactivated",
            actor=actor,
            target=trainer,
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_knowledge_trainer_status_update_failed id=%s", trainer_id)
        flash("The trainer account status could not be updated.", "error")
    else:
        flash(
            "Trainer access enabled." if active else "Trainer access disabled.",
            "success",
        )
    return redirect(url_for("support_admin.knowledge"))


@support_team_bp.post("/knowledge/trainers/<int:trainer_id>/resend")
@login_required
def resend_knowledge_trainer_invitation(trainer_id: int):
    actor = _require_support_manager()
    trainer = _knowledge_trainer_or_404(trainer_id)
    if trainer.active or trainer.email_verified_at:
        flash("This trainer has already activated their account.", "error")
        return redirect(url_for("support_admin.knowledge"))
    now = datetime.utcnow()
    try:
        for invitation in SupportAgentInvitation.query.filter_by(
            admin_user_id=trainer.id,
            accepted_at=None,
            revoked_at=None,
        ).with_for_update().all():
            invitation.revoked_at = now
        invitation, queued_email = _new_invitation(trainer, actor)
        _audit("knowledge_trainer_invitation_resent", actor=actor, target=trainer)
        db.session.commit()
    except (SQLAlchemyError, ValueError):
        db.session.rollback()
        logger.exception(
            "support_knowledge_trainer_invitation_resend_failed id=%s",
            trainer_id,
        )
        flash("The trainer invitation could not be resent.", "error")
        return redirect(url_for("support_admin.knowledge"))
    if queued_email.status == "queued":
        try:
            socketio.start_background_task(
                _dispatch_invitation,
                current_app._get_current_object(),
                queued_email.id,
            )
        except Exception:
            logger.exception(
                "support_knowledge_trainer_invitation_dispatch_start_failed "
                "invitation_id=%s",
                invitation.id,
            )
        flash("A new trainer invitation was queued for email delivery.", "success")
    else:
        flash("The invitation could not be queued for email delivery.", "error")
    return redirect(url_for("support_admin.knowledge"))


@support_team_bp.post("/knowledge/trainer-invitations/<int:invitation_id>/revoke")
@login_required
def revoke_knowledge_trainer_invitation(invitation_id: int):
    actor = _require_support_manager()
    invitation = SupportAgentInvitation.query.filter_by(
        id=invitation_id,
        accepted_at=None,
        revoked_at=None,
    ).with_for_update().first_or_404()
    trainer = invitation.admin_user
    if (
        trainer.role != "support_agent"
        or not trainer.support_knowledge_only
        or trainer.deleted_at is not None
    ):
        abort(404)
    now = datetime.utcnow()
    invitation.revoked_at = now
    trainer.active = False
    trainer.support_knowledge_only = False
    trainer.can_manage_support_agents = False
    trainer.email = None
    trainer.username = f"removed-trainer-{trainer.id}-{token_urlsafe(6).lower()}"
    trainer.password_hash = generate_password_hash(token_urlsafe(32))
    trainer.biography = ""
    trainer.profile_image_url = ""
    trainer.can_manage_support_agents = False
    trainer.email_verified_at = None
    trainer.deleted_at = now
    trainer.failed_logins = 0
    _audit("knowledge_trainer_invitation_revoked", actor=actor, target=trainer)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception(
            "support_knowledge_trainer_invitation_revocation_failed id=%s",
            invitation_id,
        )
        flash("The trainer invitation could not be revoked.", "error")
    else:
        flash("Trainer invitation revoked.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_team_bp.post("/knowledge/trainers/<int:trainer_id>/remove")
@login_required
def remove_knowledge_trainer(trainer_id: int):
    actor = _require_support_manager()
    trainer = AdminUser.query.with_for_update().filter_by(
        id=trainer_id,
        role="support_agent",
        support_knowledge_only=True,
    ).filter(AdminUser.deleted_at.is_(None)).first_or_404()
    now = datetime.utcnow()
    released_conversations = SupportConversation.query.filter_by(
        assigned_admin_id=trainer.id,
        status="assigned",
    ).all()
    try:
        for invitation in SupportAgentInvitation.query.filter_by(
            admin_user_id=trainer.id,
            accepted_at=None,
            revoked_at=None,
        ).with_for_update().all():
            invitation.revoked_at = now
        for conversation in released_conversations:
            conversation.assigned_admin_id = None
            conversation.status = "waiting"
            conversation.updated_at = now
        _audit(
            "knowledge_trainer_removed",
            actor=actor,
            target=trainer,
            details="Trainer login and contact details were removed; existing records were retained.",
        )
        trainer.active = False
        trainer.support_knowledge_only = False
        trainer.email = None
        trainer.username = f"removed-trainer-{trainer.id}-{token_urlsafe(6).lower()}"
        trainer.password_hash = generate_password_hash(token_urlsafe(32))
        trainer.biography = ""
        trainer.profile_image_url = ""
        trainer.email_verified_at = None
        trainer.deleted_at = now
        trainer.failed_logins = 0
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_knowledge_trainer_removal_failed id=%s", trainer_id)
        flash("The trainer account could not be removed.", "error")
        return redirect(url_for("support_admin.knowledge"))
    for conversation in released_conversations:
        socketio.emit(
            "queue_update",
            {"conversation_id": conversation.public_id, "status": "waiting"},
            to="support-agents",
            namespace="/support",
        )
    flash("Trainer removed. Their email and username can be used again.", "success")
    return redirect(url_for("support_admin.knowledge"))


@support_agents_public_bp.route("/agent-invitations/<token>", methods=["GET", "POST"])
def accept_invitation(token: str):
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    invitation = SupportAgentInvitation.query.with_for_update().filter_by(
        token_hash=token_hash
    ).first_or_404()
    now = datetime.utcnow()
    if (
        invitation.accepted_at
        or invitation.revoked_at
        or invitation.expires_at <= now
        or invitation.admin_user.active
        or invitation.admin_user.role != "support_agent"
        or invitation.admin_user.deleted_at is not None
    ):
        return render_template(
            "admin/support_agent_invitation.html",
            title="Support invitation",
            invitation=None,
            error="This invitation has expired or has already been used.",
        ), 410

    error = ""
    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("password_confirmation", "")
        if not password:
            error = "Choose a password."
        elif (
            not invitation.admin_user.support_knowledge_only
            and len(password) < 12
        ):
            error = "Choose a password with at least 12 characters."
        elif password != confirmation:
            error = "The password confirmation does not match."
        else:
            agent = invitation.admin_user
            agent.password_hash = generate_password_hash(password)
            agent.active = True
            agent.email_verified_at = now
            invitation.accepted_at = now
            _audit("agent_invitation_accepted", actor=agent, target=agent)
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                logger.exception("support_agent_activation_failed invitation_id=%s", invitation.id)
                error = "Your account could not be activated. Please try again."
            else:
                logout_user()
                flash(
                    (
                        "Your bot trainer account is active. Sign in to open the knowledge workspace."
                        if agent.support_knowledge_only
                        else "Your support account is active. Sign in with your username and password."
                    ),
                    "success",
                )
                return redirect(url_for("support_agents.agent_login"))

    return render_template(
        "admin/support_agent_invitation.html",
        title=(
            "Join the FityStores bot training team"
            if invitation.admin_user.support_knowledge_only
            else "Join FityStores Support"
        ),
        invitation=invitation,
        error=error,
    )


@support_team_bp.post("/api/agents/<int:agent_id>/resend-invitation")
@login_required
def resend_agent_invitation(agent_id: int):
    inviter = _require_support_manager()
    agent = AdminUser.query.filter_by(
        id=agent_id,
        role="support_agent",
    ).filter(
        AdminUser.deleted_at.is_(None),
        AdminUser.support_knowledge_only.is_(False),
    ).first_or_404()
    if agent.active:
        return jsonify({"error": "This agent has already activated their account."}), 409
    if agent.email_verified_at:
        return jsonify({"error": "This account was already activated. Reactivate it instead."}), 409
    now = datetime.utcnow()
    try:
        for invitation in SupportAgentInvitation.query.filter_by(
            admin_user_id=agent.id,
            accepted_at=None,
            revoked_at=None,
        ).all():
            invitation.revoked_at = now
        invitation, queued_email = _new_invitation(agent, inviter)
        _audit("agent_invitation_resent", actor=inviter, target=agent)
        db.session.commit()
    except (SQLAlchemyError, ValueError):
        db.session.rollback()
        logger.exception("support_agent_invitation_resend_failed agent_id=%s", agent.id)
        return jsonify({"error": "The invitation could not be resent. Please try again."}), 503
    if queued_email.status == "queued":
        try:
            socketio.start_background_task(
                _dispatch_invitation,
                current_app._get_current_object(),
                queued_email.id,
            )
        except Exception:
            logger.exception("support_agent_invitation_dispatch_start_failed invitation_id=%s", invitation.id)
    return jsonify({"status": queued_email.status, "expires_at": invitation.expires_at.isoformat() + "Z"})


@support_team_bp.post("/api/invitations/<int:invitation_id>/revoke")
@login_required
def revoke_agent_invitation(invitation_id: int):
    actor = _require_support_manager()
    invitation = SupportAgentInvitation.query.filter_by(
        id=invitation_id,
        accepted_at=None,
        revoked_at=None,
    ).first_or_404()
    if (
        invitation.admin_user.role != "support_agent"
        or invitation.admin_user.support_knowledge_only
    ):
        abort(404)
    invitation.revoked_at = datetime.utcnow()
    _audit("agent_invitation_revoked", actor=actor, target=invitation.admin_user)
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_invitation_revocation_failed invitation_id=%s", invitation_id)
        return jsonify({"error": "The invitation could not be revoked."}), 503
    return jsonify({"status": "revoked"})


@support_team_bp.post("/api/agents/<int:agent_id>/active")
@login_required
def set_agent_active(agent_id: int):
    actor = _require_support_manager()
    agent = AdminUser.query.filter_by(
        id=agent_id,
        role="support_agent",
    ).filter(
        AdminUser.deleted_at.is_(None),
        AdminUser.support_knowledge_only.is_(False),
    ).first_or_404()
    payload = request.get_json(silent=True) or {}
    active = payload.get("active")
    if not isinstance(active, bool):
        return jsonify({"error": "Choose whether this agent account should be active."}), 400
    if agent.active == active:
        return jsonify({"agent": {"id": agent.id, "active": agent.active}})
    try:
        agent.active = active
        released_conversations = []
        if not active:
            presence = db.session.get(SupportAgentPresence, agent.id)
            if presence:
                presence.status = "away"
                presence.heartbeat_at = datetime.utcnow()
            assigned = SupportConversation.query.filter_by(
                assigned_admin_id=agent.id,
                status="assigned",
            ).all()
            for conversation in assigned:
                conversation.assigned_admin_id = None
                conversation.status = "waiting"
                conversation.updated_at = datetime.utcnow()
            released_conversations = assigned
        _audit(
            "agent_activated" if active else "agent_deactivated",
            actor=actor,
            target=agent,
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_status_update_failed agent_id=%s", agent.id)
        return jsonify({"error": "The agent status could not be updated."}), 503
    for conversation in released_conversations:
        socketio.emit(
            "queue_update",
            {"conversation_id": conversation.public_id, "status": "waiting"},
            to="support-agents",
            namespace="/support",
        )
    return jsonify({"agent": {"id": agent.id, "active": agent.active}})


@support_team_bp.delete("/api/agents/<int:agent_id>")
@login_required
def remove_agent(agent_id: int):
    actor = _require_support_manager()
    agent = AdminUser.query.with_for_update().filter_by(
        id=agent_id,
        role="support_agent",
    ).filter(
        AdminUser.deleted_at.is_(None),
        AdminUser.support_knowledge_only.is_(False),
    ).first_or_404()
    if agent.id == actor.id:
        return jsonify({"error": "You cannot remove your own account."}), 409

    now = datetime.utcnow()
    released_conversations = SupportConversation.query.filter_by(
        assigned_admin_id=agent.id,
        status="assigned",
    ).all()
    try:
        for invitation in SupportAgentInvitation.query.filter_by(
            admin_user_id=agent.id,
            accepted_at=None,
            revoked_at=None,
        ).all():
            invitation.revoked_at = now
        for name_change in SupportAgentNameChangeRequest.query.filter_by(
            admin_user_id=agent.id,
            status="pending",
        ).all():
            name_change.status = "rejected"
            name_change.reviewed_at = now

        presence = db.session.get(SupportAgentPresence, agent.id)
        if presence:
            presence.status = "away"
            presence.heartbeat_at = now
        for conversation in released_conversations:
            conversation.assigned_admin_id = None
            conversation.status = "waiting"
            conversation.updated_at = now

        _audit(
            "agent_removed",
            actor=actor,
            target=agent,
            details="Agent login and contact details were removed; existing records were retained.",
        )
        agent.active = False
        agent.can_manage_support_agents = False
        agent.email = None
        agent.username = f"removed-agent-{agent.id}-{token_urlsafe(6).lower()}"
        agent.password_hash = generate_password_hash(token_urlsafe(32))
        agent.biography = ""
        agent.profile_image_url = ""
        agent.email_verified_at = None
        agent.deleted_at = now
        agent.failed_logins = 0
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_removal_failed agent_id=%s", agent_id)
        return jsonify({"error": "The support agent could not be removed. Please try again."}), 503

    for conversation in released_conversations:
        socketio.emit(
            "queue_update",
            {"conversation_id": conversation.public_id, "status": "waiting"},
            to="support-agents",
            namespace="/support",
        )
    return jsonify({"removed": True})


@support_team_bp.post("/api/agents/<int:agent_id>/name-change-requests/<int:request_id>")
@login_required
def review_agent_name_change(agent_id: int, request_id: int):
    actor = _require_support_manager()
    name_change = SupportAgentNameChangeRequest.query.filter_by(
        id=request_id,
        admin_user_id=agent_id,
        status="pending",
    ).first_or_404()
    decision = str((request.get_json(silent=True) or {}).get("decision") or "").lower()
    if decision not in {"approved", "rejected"}:
        return jsonify({"error": "Choose approve or reject."}), 400
    agent = name_change.admin_user
    try:
        name_change.status = decision
        name_change.reviewed_by_admin_id = actor.id
        name_change.reviewed_at = datetime.utcnow()
        if decision == "approved":
            agent.display_name = name_change.requested_name
        _audit(
            "agent_name_change_" + decision,
            actor=actor,
            target=agent,
            details=name_change.requested_name,
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_name_change_review_failed request_id=%s", request_id)
        return jsonify({"error": "The name-change request could not be reviewed."}), 503
    return jsonify({"status": name_change.status, "display_name": agent.display_name})


@support_team_bp.post("/api/admins/<int:admin_id>/support-management")
@login_required
def set_support_management_permission(admin_id: int):
    actor = _require_owner()
    admin = AdminUser.query.filter_by(id=admin_id, role="admin").first_or_404()
    allowed = (request.get_json(silent=True) or {}).get("allowed")
    if not isinstance(allowed, bool):
        return jsonify({"error": "Choose whether this administrator can manage support agents."}), 400
    admin.can_manage_support_agents = allowed
    _audit(
        "support_management_permission_changed",
        actor=actor,
        target=admin,
        details=str(allowed).lower(),
    )
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_management_permission_update_failed admin_id=%s", admin.id)
        return jsonify({"error": "The administrator permission could not be updated."}), 503
    return jsonify({"admin_id": admin.id, "allowed": admin.can_manage_support_agents})


@support_team_bp.get("/api/agent/profile")
@login_required
def agent_profile():
    admin = _require_support_user()
    presence = db.session.get(SupportAgentPresence, admin.id)
    return jsonify(
        {
            "id": admin.id,
            "username": admin.username,
            "email": admin.email,
            "role": admin.role,
            "display_name": admin.display_name or admin.username,
            "biography": admin.biography,
            "profile_image_url": admin.profile_image_url,
            "can_manage_support_agents": admin.can_manage_support_agents,
            "status": presence.status if presence else "away",
        }
    )


@support_team_bp.patch("/api/agent/profile")
@login_required
def update_agent_profile():
    admin = _require_support_user()
    payload = request.get_json(silent=True) or {}
    biography = " ".join(str(payload.get("biography") or "").split())[:500]
    admin.biography = biography
    if admin.role != "support_agent" and "display_name" in payload:
        display_name = _normalized_name(payload.get("display_name"))
        if not display_name:
            return jsonify({"error": "Enter a display name."}), 400
        admin.display_name = display_name
    try:
        _audit("agent_profile_updated", actor=admin, target=admin)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_profile_update_failed admin_id=%s", admin.id)
        return jsonify({"error": "Your profile could not be updated."}), 503
    return jsonify(
        {
            "display_name": admin.display_name or admin.username,
            "biography": admin.biography,
        }
    )


@support_team_bp.post("/api/agent/profile-image")
@login_required
def upload_agent_profile_image():
    admin = _require_support_user()
    uploaded = request.files.get("image")
    if not uploaded or not uploaded.filename:
        return jsonify({"error": "Choose a profile image to upload."}), 400
    image_data = uploaded.stream.read(PROFILE_IMAGE_LIMIT + 1)
    if not image_data or len(image_data) > PROFILE_IMAGE_LIMIT:
        return jsonify({"error": "Profile images must be smaller than 2 MB."}), 413
    try:
        from PIL import Image
        from io import BytesIO

        with Image.open(BytesIO(image_data)) as image:
            if image.format not in {"JPEG", "PNG", "WEBP"}:
                return jsonify({"error": "Upload a JPEG, PNG, or WEBP profile image."}), 400
            image.verify()
        result = upload_image_bytes(
            image_data,
            f"fity/support-agents/agent-{admin.id}",
            overwrite=True,
        )
    except (OSError, ValueError):
        return jsonify({"error": "The selected file is not a valid supported image."}), 400
    except ImageStorageError:
        logger.exception("support_agent_profile_image_upload_failed admin_id=%s", admin.id)
        return jsonify({"error": "Profile image storage is unavailable. Please try again."}), 503
    admin.profile_image_url = str(result.get("secure_url") or "")
    if not admin.profile_image_url:
        return jsonify({"error": "The profile image could not be stored."}), 503
    try:
        _audit("agent_profile_image_updated", actor=admin, target=admin)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_profile_image_save_failed admin_id=%s", admin.id)
        return jsonify({"error": "Your profile image could not be saved."}), 503
    return jsonify({"profile_image_url": admin.profile_image_url})


@support_team_bp.post("/api/agent/name-change-requests")
@login_required
def request_agent_name_change():
    actor = _require_support_user()
    if actor.role != "support_agent":
        return jsonify({"error": "Only support agents need name-change approval."}), 409
    admin = AdminUser.query.with_for_update().filter_by(
        id=actor.id,
        active=True,
        role="support_agent",
    ).first_or_404()
    requested_name = _normalized_name(
        (request.get_json(silent=True) or {}).get("requested_name")
    )
    if not requested_name:
        return jsonify({"error": "Enter the name you would like to request."}), 400
    current_name = admin.display_name or admin.username
    if requested_name == current_name:
        return jsonify({"error": "The requested name is already assigned to your profile."}), 409
    pending = SupportAgentNameChangeRequest.query.filter_by(
        admin_user_id=admin.id,
        status="pending",
    ).first()
    if pending:
        return jsonify({"error": "You already have a pending name-change request."}), 409
    name_change = SupportAgentNameChangeRequest(
        admin_user_id=admin.id,
        current_name=current_name,
        requested_name=requested_name,
    )
    try:
        db.session.add(name_change)
        db.session.flush()
        _audit(
            "agent_name_change_requested",
            actor=admin,
            target=admin,
            details=requested_name,
        )
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_name_change_request_failed admin_id=%s", admin.id)
        return jsonify({"error": "Your name-change request could not be saved."}), 503
    return jsonify({"request_id": name_change.id, "status": name_change.status}), 201


@support_team_bp.post("/api/agent/password")
@login_required
def change_agent_password():
    admin = _require_support_user()
    payload = request.get_json(silent=True) or {}
    current_password = str(payload.get("current_password") or "")
    new_password = str(payload.get("new_password") or "")
    confirmation = str(payload.get("password_confirmation") or "")
    if not check_password_hash(admin.password_hash, current_password):
        return jsonify({"error": "The current password is incorrect."}), 403
    if len(new_password) < 12:
        return jsonify({"error": "Choose a password with at least 12 characters."}), 400
    if new_password != confirmation:
        return jsonify({"error": "The password confirmation does not match."}), 400
    admin.password_hash = generate_password_hash(new_password)
    try:
        _audit("agent_password_changed", actor=admin, target=admin)
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        logger.exception("support_agent_password_change_failed admin_id=%s", admin.id)
        return jsonify({"error": "Your password could not be changed."}), 503
    return jsonify({"status": "updated"})
