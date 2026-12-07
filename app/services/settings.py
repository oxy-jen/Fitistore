from flask import current_app
from flask_login import current_user

from app.extensions import db
from app.models import CustomerAccount, CustomerNotification, ShopSettings
from app.services.category_thumbnails import SHOP_CATEGORY_GROUPS
from .formatting import money, split_options
from .whatsapp import LOCAL_CONTACT_NUMBER, build_general_message, whatsapp_text_link

def current_settings():
    settings = ShopSettings.query.first()
    if not settings:
        settings = ShopSettings(shop_name="FityStores", tagline="FityStores")
    else:
        changed = False
        if settings.shop_name.strip().upper() in {"FITY", "BEI FITS"}:
            settings.shop_name = "FityStores"
            changed = True
        if settings.tagline.strip().lower() == "bei fity, fits poa.":
            settings.tagline = "FityStores"
            changed = True
        if changed:
            db.session.commit()
    return settings


def customer_unread_notification_count():
    account = (
        current_user._get_current_object()
        if current_user.is_authenticated
        else None
    )
    if (
        not isinstance(account, CustomerAccount)
        or current_app.extensions.get("customer_notification_schema_ready") is False
    ):
        return 0
    return CustomerNotification.query.filter_by(
        account_id=account.id,
        read_at=None,
    ).count()


def inject_helpers(app):
    @app.context_processor
    def helpers():
        return {
            "settings": current_settings(),
            "money": money,
            "split_options": split_options,
            "header_category_groups": SHOP_CATEGORY_GROUPS,
            "local_contact_number": LOCAL_CONTACT_NUMBER,
            "build_general_message": build_general_message,
            "whatsapp_text_link": whatsapp_text_link,
            "customer_unread_notification_count": customer_unread_notification_count(),
        }
