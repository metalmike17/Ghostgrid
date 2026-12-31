"""GHOSTGRID IP and phone number intel.

Phone numbers are parsed fully offline with Google's libphonenumber data (the `phonenumbers` package).
IP lookups call ipwho.is (free, no key) and only run when the user presses LOOK UP; private and
reserved addresses are answered locally and never sent anywhere.
"""
import ipaddress

import requests

IP_API = "https://ipwho.is/"


class NetIntelError(Exception):
    pass


# ---------------------------------------------------------------- phone (offline)
def phone_info(raw: str, region: str = "") -> dict:
    import phonenumbers
    from phonenumbers import carrier, geocoder, timezone
    from phonenumbers.phonenumberutil import NumberParseException, PhoneNumberType as T

    raw = (raw or "").strip()[:40]
    region = (region or "").strip().upper()[:2] or None
    if not raw:
        raise NetIntelError("enter a phone number, e.g. +44 20 7946 0958")
    try:
        n = phonenumbers.parse(raw, region)
    except NumberParseException as e:
        msg = {NumberParseException.INVALID_COUNTRY_CODE: "unknown country code: start with + and the country code, or pick a default country"}
        raise NetIntelError(msg.get(e.error_type, "not a phone number"))

    types = {T.MOBILE: "mobile", T.FIXED_LINE: "landline", T.FIXED_LINE_OR_MOBILE: "landline or mobile", T.TOLL_FREE: "toll-free",
             T.PREMIUM_RATE: "premium rate", T.SHARED_COST: "shared cost", T.VOIP: "VoIP", T.PERSONAL_NUMBER: "personal number",
             T.PAGER: "pager", T.UAN: "company number (UAN)", T.VOICEMAIL: "voicemail", T.UNKNOWN: "unknown"}
    F = phonenumbers.PhoneNumberFormat
    cc = phonenumbers.region_code_for_number(n)
    return {
        "input": raw,
        "valid": phonenumbers.is_valid_number(n),
        "possible": phonenumbers.is_possible_number(n),
        "country_code": n.country_code,
        "region": cc,
        "country": geocoder.country_name_for_number(n, "en") or None,
        "area": geocoder.description_for_number(n, "en") or None,
        "carrier": carrier.name_for_number(n, "en") or None,
        "type": types.get(phonenumbers.number_type(n), "unknown"),
        "timezones": [z for z in timezone.time_zones_for_number(n) if z != "Etc/Unknown"],
        "e164": phonenumbers.format_number(n, F.E164),
        "international": phonenumbers.format_number(n, F.INTERNATIONAL),
        "national": phonenumbers.format_number(n, F.NATIONAL),
    }


# ---------------------------------------------------------------- IP (online, optional)
def ip_info(raw: str) -> dict:
    raw = (raw or "").strip().strip("[]")
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        raise NetIntelError("enter an IPv4 or IPv6 address, e.g. 8.8.8.8")
    if not ip.is_global:
        kind = ("loopback" if ip.is_loopback else "link-local" if ip.is_link_local else "multicast" if ip.is_multicast else
                "private (home/office network)" if ip.is_private else "reserved")
        return {"ip": str(ip), "version": ip.version, "local": True, "note": f"{kind} address: it has no public location, so it was not looked up"}
    try:
        r = requests.get(IP_API + str(ip), params={"fields": "ip,success,message,type,continent,country,country_code,region,city,"
                                                   "postal,latitude,longitude,connection,timezone"}, timeout=15)
        j = r.json()
    except (requests.RequestException, ValueError) as e:
        raise NetIntelError(f"IP lookup failed: {type(e).__name__}")
    if not j.get("success"):
        raise NetIntelError(f"IP lookup failed: {j.get('message') or 'HTTP ' + str(r.status_code)}")
    c, tz = j.get("connection") or {}, j.get("timezone") or {}
    return {
        "ip": j.get("ip"), "version": ip.version, "local": False,
        "country": j.get("country"), "country_code": j.get("country_code"), "region": j.get("region"),
        "city": j.get("city"), "postal": j.get("postal"), "continent": j.get("continent"),
        "lat": j.get("latitude"), "lon": j.get("longitude"),
        "asn": c.get("asn"), "org": c.get("org"), "isp": c.get("isp"), "domain": c.get("domain"),
        "timezone": tz.get("id"), "utc": tz.get("utc"),
        "source": "ipwho.is",
    }
