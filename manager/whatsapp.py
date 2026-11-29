#!/usr/bin/env python3
"""
WhatsApp Business Cloud API client for the Manager (stdlib urllib only).

OFFICIAL API ONLY -- https://graph.facebook.com -- no unofficial
whatsapp-web libraries, no QR-code hacks. Those get business numbers
banned; this module never touches them.

Secrets: the API bearer token lives in the vault
(agentworkstation:whatsapp:token), with WHATSAPP_TOKEN env as fallback
(handy for tests and the webhook relay). The phone_number_id lives in
config.json under connectors.whatsapp.phone_number_id (not secret).

RULE: nothing here sends on its own. send_message()/send_image() are only
called from an approved inbox action or an explicitly enabled auto-FAQ
thread. The module never logs message text or tokens.
"""

import json
import os
import uuid
import urllib.parse
import urllib.request

import vault  # noqa: E402

GRAPH_VERSION = "v21.0"
GRAPH_BASE = "https://graph.facebook.com/" + GRAPH_VERSION
VAULT_TOKEN_TARGET = "agentworkstation:whatsapp:token"
VAULT_VERIFY_TARGET = "agentworkstation:whatsapp:verify"


class WAError(Exception):
    pass


def api_token():
    """Bearer token: vault first, WHATSAPP_TOKEN env as fallback."""
    try:
        _user, secret = vault.vault_get(VAULT_TOKEN_TARGET)
    except Exception:
        secret = ""
    if not secret:
        secret = os.environ.get("WHATSAPP_TOKEN", "")
    if not secret:
        raise WAError(
            "no WhatsApp API token configured -- save it in the "
            "Connectors view or set WHATSAPP_TOKEN")
    return secret


def verify_token():
    """Webhook verify token: vault first, WHATSAPP_VERIFY_TOKEN fallback."""
    try:
        _user, secret = vault.vault_get(VAULT_VERIFY_TARGET)
    except Exception:
        secret = ""
    if not secret:
        secret = os.environ.get("WHATSAPP_VERIFY_TOKEN", "")
    return secret


def _api_post(path, token, payload, timeout=25):
    url = GRAPH_BASE + path
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise WAError("WhatsApp API %s: %s" % (e.code, detail or e.reason))
    except (urllib.error.URLError, OSError) as e:
        raise WAError("could not reach WhatsApp API: %s" % str(e)[:150])


def _api_get(path, token, timeout=25):
    url = GRAPH_BASE + path
    req = urllib.request.Request(
        url, headers={"Authorization": "Bearer " + token}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raise WAError("WhatsApp API %s" % e.code)
    except (urllib.error.URLError, OSError) as e:
        raise WAError("could not reach WhatsApp API: %s" % str(e)[:150])


def send_message(phone_number_id, to, text):
    """Send a text message. Returns the provider message id."""
    token = api_token()
    text = (text or "").strip()
    if not text:
        raise WAError("message text is required")
    if len(text) > 4000:
        text = text[:3997] + "..."
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": text, "preview_url": False},
    }
    result = _api_post("/%s/messages" % phone_number_id, token, payload)
    msgs = result.get("messages") or []
    return {"ok": True, "provider_id": msgs[0].get("id") if msgs else ""}


def _multipart(fields, files):
    """Encode multipart/form-data with stdlib only. files: {name: (filename, bytes, ctype)}."""
    boundary = "----ManagerForm" + uuid.uuid4().hex
    body = b""
    for name, value in fields.items():
        body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                 % (boundary, name, value)).encode("utf-8")
    for name, (filename, content, ctype) in files.items():
        body += ("--%s\r\nContent-Disposition: form-data; name=\"%s\"; "
                 "filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                 % (boundary, name, filename, ctype)).encode("utf-8")
        body += content + b"\r\n"
    body += ("--%s--\r\n" % boundary).encode("utf-8")
    return body, "multipart/form-data; boundary=" + boundary


def upload_media(phone_number_id, image_path):
    """Upload an image, return the provider media id."""
    token = api_token()
    with open(image_path, "rb") as f:
        content = f.read()
    if len(content) > 16 * 1024 * 1024:
        raise WAError("image too large for WhatsApp upload (16MB cap)")
    name = os.path.basename(image_path).lower()
    ctype = "image/jpeg"
    if name.endswith(".png"):
        ctype = "image/png"
    elif name.endswith(".webp"):
        ctype = "image/webp"
    body, ctype_hdr = _multipart(
        {"messaging_product": "whatsapp"},
        {"file": (os.path.basename(image_path), content, ctype)},
    )
    req = urllib.request.Request(
        GRAPH_BASE + "/%s/media" % phone_number_id, data=body,
        headers={"Authorization": "Bearer " + token,
                 "Content-Type": ctype_hdr},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            result = json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raise WAError("WhatsApp media upload %s" % e.code)
    except (urllib.error.URLError, OSError) as e:
        raise WAError("could not reach WhatsApp API: %s" % str(e)[:150])
    mid = result.get("id")
    if not mid:
        raise WAError("media upload returned no id")
    return mid


def send_image(phone_number_id, to, image_path, caption=""):
    """Upload then send an image. Returns the provider message id."""
    token = api_token()
    mid = upload_media(phone_number_id, image_path)
    payload = {
        "messaging_product": "whatsapp",
        "to": to,
        "type": "image",
        "image": {"id": mid, "caption": (caption or "")[:1000]},
    }
    result = _api_post("/%s/messages" % phone_number_id, token, payload)
    msgs = result.get("messages") or []
    return {"ok": True, "provider_id": msgs[0].get("id") if msgs else ""}


def verify_handshake(mode, token, challenge):
    """Meta's GET webhook verification. Returns the challenge to echo,
    or None when the token does not match."""
    expected = verify_token()
    if mode == "subscribe" and challenge and expected and token == expected:
        return challenge
    return None


def parse_webhook(payload):
    """Normalize a Cloud API webhook payload into a list of messages:
    [{wa_id, name, type: text|image|other, text, media_id, timestamp}].
    Unknown shapes are skipped, never raised."""
    out = []
    try:
        entries = payload.get("entry") or []
    except AttributeError:
        return out
    for entry in entries:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name", "")
                        for c in (value.get("contacts") or [])}
            for msg in value.get("messages") or []:
                wa_id = msg.get("from", "")
                mtype = msg.get("type", "")
                item = {
                    "wa_id": wa_id,
                    "name": contacts.get(wa_id, ""),
                    "type": "other",
                    "text": "",
                    "media_id": "",
                    "timestamp": msg.get("timestamp", ""),
                }
                if mtype == "text":
                    item["type"] = "text"
                    item["text"] = ((msg.get("text") or {}).get("body") or "")
                elif mtype == "image":
                    item["type"] = "image"
                    img = msg.get("image") or {}
                    item["media_id"] = img.get("id", "")
                    item["text"] = img.get("caption") or ""
                if wa_id:
                    out.append(item)
    return out


def media_url(media_id):
    """Resolve a media id to a downloadable URL (short-lived)."""
    token = api_token()
    result = _api_get("/%s" % media_id, token)
    url = result.get("url", "")
    if not url:
        raise WAError("media lookup returned no url")
    return url


def test_connection(phone_number_id):
    """Light check: token + number id accepted by the API."""
    token = api_token()
    result = _api_get("/%s" % phone_number_id, token)
    # A business phone-number object echoes its id back on success.
    if result.get("id"):
        return {"ok": True, "phone_number_id": result["id"]}
    return {"ok": False, "error": "unexpected API response"}
