"""Tell a requester what's happening: Discord DM from the bot (DISCORD_TOKEN), or email if they
haven't linked Discord in Seerr. Once a request is filed in Seerr, Seerr's own
notifications (approved, available) take over."""
import logging
import smtplib
from email.message import EmailMessage

from . import config, dm, seerr

log = logging.getLogger("notify")


def _email(to, subject, text):
    if not (config.SMTP_HOST and config.SMTP_FROM and to):
        return False
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = config.SMTP_FROM, to, subject
    msg.set_content(text)
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
        s.starttls()
        if config.SMTP_LOGIN:
            s.login(config.SMTP_LOGIN, config.SMTP_PASSWORD)
        s.send_message(msg)
    return True


def tell(seerr_id, title, text, image=None, url=None):
    """Best effort; never raises."""
    if config.DRY_RUN:
        log.info("[dry run] to %s: %s — %s", seerr_id, title, text)
        return
    try:
        discord, email = seerr.contact(seerr_id)
        if discord and config.DISCORD_TOKEN:
            e = {"title": title[:256], "description": text, "color": 0x7C6CF6,
                 "footer": {"text": config.APP_NAME}}
            if url:
                e["url"] = url
            if image:
                e["thumbnail"] = {"url": image}
            dm.send_user(discord, embed=e)
            return
        if _email(email, f"{config.APP_NAME}: {title}", f"{text}\n\n{config.SITE_URL}/"):
            return
        log.info("No way to reach Seerr user %s about %s", seerr_id, title)
    except Exception:
        log.exception("Notifying Seerr user %s failed", seerr_id)
