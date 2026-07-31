"""Test Baidu v2transapi with gtk/token."""

from __future__ import annotations

import re

import httpx

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Referer": "https://fanyi.baidu.com/",
    "Origin": "https://fanyi.baidu.com",
    "X-Requested-With": "XMLHttpRequest",
}


def baidu_sign(string: str, gtk: str) -> str:
    if len(string) > 30:
        center = len(string) // 2
        string = string[:10] + string[center - 5 : center + 5] + string[-10:]
    p, q = map(int, gtk.split("."))
    g = p
    for b in string.encode("utf-8"):
        g += b
        g = (g + (g << 10)) & 0xFFFFFFFF
        g ^= g >> 6
    g = (g + (g << 3)) & 0xFFFFFFFF
    g ^= g >> 11
    g = ((g + (g << 15)) & 0xFFFFFFFF) ^ q
    if g <= 0:
        g = (0x7FFFFFFF & g) + 0x80000000
    g %= 1_000_000
    return f"{g}.{g ^ p}"


def main() -> None:
    with httpx.Client(timeout=30, headers=HEADERS, follow_redirects=True) as c:
        c.get("https://www.baidu.com/")
        c.get("https://hector.baidu.com/a.js")
        page = c.get("https://fanyi.baidu.com/")
        gtk_m = re.search(r'window\.gtk *= *"(.+?)"', page.text)
        token_m = re.search(r"token: *'(.+?)',", page.text)
        print("gtk", gtk_m.group(1) if gtk_m else None)
        print("token", token_m.group(1)[:24] if token_m else None)
        if not gtk_m or not token_m:
            return
        q = "Hello world"
        data = {
            "from": "en",
            "to": "zh",
            "query": q,
            "transtype": "translang",
            "simple_means_flag": "3",
            "sign": baidu_sign(q, gtk_m.group(1)),
            "token": token_m.group(1),
            "domain": "common",
        }
        r = c.post(
            "https://fanyi.baidu.com/v2transapi",
            params={"from": "en", "to": "zh"},
            data=data,
        )
        print("status", r.status_code, r.text[:500])


if __name__ == "__main__":
    main()
