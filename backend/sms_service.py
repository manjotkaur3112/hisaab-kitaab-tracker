"""Sends SMS to workers. Provider is chosen with SMS_PROVIDER in .env:

  twilio    -> needs TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM
  fast2sms  -> needs FAST2SMS_API_KEY   (popular in India)
  (empty)   -> demo mode: nothing is sent, the message is only saved in SMS history
"""
import os
import re


def normalize_phone(raw):
    """Return a 10-digit Indian mobile number as a string, or None."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits if len(digits) == 10 and digits[0] in "6789" else None


def provider():
    return (os.environ.get("SMS_PROVIDER") or "").strip().lower() or "demo"


def send_sms(phone, body):
    """Returns (status, detail). status is 'sent', 'failed' or 'demo'."""
    number = normalize_phone(phone)
    if not number:
        return "failed", "invalid phone number"
    p = provider()
    if p == "demo":
        return "demo", "SMS_PROVIDER not set"
    try:
        import requests
    except ImportError:
        return "failed", "requests package missing"
    try:
        if p == "twilio":
            sid, token = os.environ.get("TWILIO_ACCOUNT_SID"), os.environ.get("TWILIO_AUTH_TOKEN")
            sender = os.environ.get("TWILIO_FROM")
            if not (sid and token and sender):
                return "failed", "Twilio keys missing in .env"
            r = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                              auth=(sid, token), timeout=20,
                              data={"To": "+91" + number, "From": sender, "Body": body})
            return ("sent", "") if r.status_code in (200, 201) else ("failed", r.text[:180])
        if p == "fast2sms":
            key = os.environ.get("FAST2SMS_API_KEY")
            if not key:
                return "failed", "FAST2SMS_API_KEY missing in .env"
            data = {"route": "q", "message": body, "numbers": number, "flash": "0",
                    "language": "english" if body.isascii() else "unicode"}
            r = requests.post("https://www.fast2sms.com/dev/bulkV2", headers={"authorization": key},
                              data=data, timeout=20)
            ok = r.status_code == 200 and r.json().get("return") is True
            return ("sent", "") if ok else ("failed", r.text[:180])
        return "failed", f"unknown SMS_PROVIDER '{p}'"
    except Exception as e:  # network / JSON errors
        return "failed", str(e)[:180]


def send_whatsapp(phone, body):
    """WhatsApp message through Twilio (set TWILIO_WHATSAPP_FROM, e.g. whatsapp:+14155238886 for the sandbox).
    Returns (status, detail). Without Twilio keys it runs in demo mode."""
    number = normalize_phone(phone)
    if not number:
        return "failed", "invalid phone number"
    sid, token = os.environ.get("TWILIO_ACCOUNT_SID"), os.environ.get("TWILIO_AUTH_TOKEN")
    sender = os.environ.get("TWILIO_WHATSAPP_FROM")
    if not (sid and token and sender):
        return "demo", "WhatsApp provider not set"
    try:
        import requests
        r = requests.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                          auth=(sid, token), timeout=20,
                          data={"To": "whatsapp:+91" + number, "From": sender, "Body": body})
        return ("sent", "") if r.status_code in (200, 201) else ("failed", r.text[:180])
    except Exception as e:
        return "failed", str(e)[:180]
