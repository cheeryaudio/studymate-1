"""Quick probe for Bing/Baidu free translate endpoints."""

from __future__ import annotations

import hashlib
import re

import httpx

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def test_bing() -> None:
    with httpx.Client(
        timeout=20, headers={"User-Agent": UA}, follow_redirects=True
    ) as c:
        for host in ("https://cn.bing.com", "https://www.bing.com"):
            r = c.get(f"{host}/translator")
            m = re.search(r'IG:"([^"]+)"', r.text) or re.search(
                r'"IG":"([^"]+)"', r.text
            )
            ig = m.group(1) if m else None
            print("bing host", host, "ig", ig, "cookies", list(c.cookies.keys()))
            if not ig:
                continue
            r2 = c.post(
                f"{host}/ttranslatev3?isVertical=1&IG={ig}&IID=translator.5023.1",
                data={
                    "fromLang": "en",
                    "to": "zh-Hans",
                    "text": "Hello world",
                    "tryFetchingTranslationAgain": "false",
                },
            )
            print("bing status", r2.status_code, r2.text[:400])


def test_bing_met() -> None:
    with httpx.Client(timeout=30, headers={"User-Agent": UA}) as c:
        tok = c.get("https://edge.microsoft.com/translate/auth").text.strip()
        r = c.post(
            "https://api.cognitive.microsofttranslator.com/translate",
            params={"api-version": "3.0", "from": "en", "to": "zh-Hans"},
            headers={"Authorization": f"Bearer {tok}"},
            json=[{"Text": "Hello world"}],
        )
        print("bing met", r.status_code, r.text[:300])


def test_baidu() -> None:
    with httpx.Client(
        timeout=20, headers={"User-Agent": UA}, follow_redirects=True
    ) as c:
        r = c.get("https://fanyi.baidu.com/")
        token_m = (
            re.search(r"token:\s*'([^']+)'", r.text)
            or re.search(r'token":"([^"]+)"', r.text)
            or re.search(r"window\.token\s*=\s*'([^']+)'", r.text)
        )
        gtk_m = (
            re.search(r"gtk:\s*'([^']+)'", r.text)
            or re.search(r'gtk":"([^"]+)"', r.text)
            or re.search(r"window\.gtk\s*=\s*'([^']+)'", r.text)
        )
        token = token_m.group(1) if token_m else ""
        gtk = gtk_m.group(1) if gtk_m else ""
        print("baidu token", token[:16], "gtk", gtk[:16])
        q = "Hello world"
        if token and gtk:
            sign = str(int(hashlib.md5((gtk + q + token).encode()).hexdigest(), 16))
            r2 = c.post(
                "https://fanyi.baidu.com/v2transapi",
                data={
                    "from": "en",
                    "to": "zh",
                    "query": q,
                    "transtype": "realtime",
                    "simple_means_flag": "3",
                    "sign": sign,
                    "token": token,
                },
            )
            print("baidu v2 status", r2.status_code, r2.text[:300])
        r3 = c.get(
            "https://fanyi.baidu.com/sug",
            params={"kw": q, "from": "en", "to": "zh"},
        )
        print("baidu sug", r3.status_code, r3.text[:200])
        r4 = c.post(
            "https://fanyi.baidu.com/basetrans",
            data={"query": q, "from": "en", "to": "zh"},
            headers={"Referer": "https://fanyi.baidu.com/"},
        )
        print("baidu basetrans", r4.status_code, r4.text[:300])
        # second visit for token in page
        r5 = c.get("https://fanyi.baidu.com/")
        for name in ("gtk", "token"):
            idx = r5.text.find(name)
            if idx >= 0:
                print(name, "ctx", r5.text[idx : idx + 80].replace("\n", " "))


def test_baidu_transapi() -> None:
    with httpx.Client(
        timeout=30, headers={"User-Agent": UA}, follow_redirects=True
    ) as c:
        c.get("https://www.baidu.com/")
        c.get("https://fanyi.baidu.com/")
        for ck in (
            "APPGUIDE_10_0_2",
            "REALTIME_TRANS_SWITCH",
            "FANYI_WORD_SWITCH",
            "HISTORY_SWITCH",
        ):
            c.cookies.set(ck, "1", domain="fanyi.baidu.com")
        r = c.post(
            "https://fanyi.baidu.com/transapi",
            data={"from": "en", "to": "zh", "query": "Hello world", "source": "txt"},
            headers={
                "Origin": "https://fanyi.baidu.com",
                "Referer": "https://fanyi.baidu.com/",
                "X-Requested-With": "XMLHttpRequest",
            },
        )
        print("baidu transapi", r.status_code, r.text[:400])


if __name__ == "__main__":
    test_bing()
    test_bing_met()
    test_baidu()
    test_baidu_transapi()
