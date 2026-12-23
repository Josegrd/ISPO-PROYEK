"""Membaca User-Agent browser secara kasar: (perangkat, browser, sistem). Tanpa pustaka tambahan; cukup untuk statistik."""
from __future__ import annotations


def baca_agen(agen: str) -> tuple[str, str, str]:
    a = (agen or "").lower()
    if not a:
        return "Tidak diketahui", "Tidak diketahui", "Tidak diketahui"
    if "ipad" in a or "tablet" in a or ("android" in a and "mobile" not in a):
        perangkat = "Tablet"
    elif "mobile" in a or "iphone" in a or "android" in a:
        perangkat = "HP"
    else:
        perangkat = "Komputer"
    if "edg/" in a or "edge/" in a:
        browser = "Edge"
    elif "opr/" in a or "opera" in a:
        browser = "Opera"
    elif "firefox" in a or "fxios" in a:
        browser = "Firefox"
    elif "chrome" in a or "crios" in a:
        browser = "Chrome"
    elif "safari" in a:
        browser = "Safari"
    else:
        browser = "Lainnya"
    if "iphone" in a or "ipad" in a or "ios" in a:
        sistem = "iOS"
    elif "android" in a:
        sistem = "Android"
    elif "windows" in a:
        sistem = "Windows"
    elif "mac os" in a or "macintosh" in a:
        sistem = "macOS"
    elif "linux" in a or "cros" in a:
        sistem = "Linux"
    else:
        sistem = "Lainnya"
    return perangkat, browser, sistem
