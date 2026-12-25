#!/usr/bin/env python3
"""Geçici ölçüm: Groq'un OTPM "Requested" değeri neye bağlı? (yanıt payı mı, hesabın geçmişi mi)

Küçücük bir istek ("tamam" yazdır) farklı max_completion_tokens değerleriyle art arda gönderilir; 413/429
iletisindeki sayılar ve başlıklar yazılır. Kuruluş kimliği ve anahtar yazılmaz. ~2 bin token."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
from lib import groq_client as gc  # noqa: E402

KISA = "Yalnızca şunu yaz: tamam"
UZUN = "Aşağıdaki listeyi okudum. " + "elma armut kiraz vişne üzüm incir nar ayva " * 60 + "\nYalnızca şunu yaz: tamam"


def ask(client, cap, text):
    try:
        raw = client.chat.completions.with_raw_response.create(
            model=gc.MODEL, messages=[{"role": "user", "content": text}],
            temperature=0, max_completion_tokens=cap, reasoning_effort="none")
        u = raw.parse().usage
        h = {k: v for k, v in raw.headers.items() if k.lower().startswith("x-ratelimit")}
        return f"geçti, istem {u.prompt_tokens}, yanıt {u.completion_tokens}", h
    except Exception as e:
        h = {}
        r = getattr(e, "response", None)
        if r is not None:
            h = {k: v for k, v in r.headers.items() if k.lower().startswith(("x-ratelimit", "retry-after"))}
        return f"{getattr(e, 'status_code', type(e).__name__)}{gc._numbers_note(e)}", h


def main():
    for c in gc.get_clients():
        client = c["client"].with_options(max_retries=0)
        print(f"== key {c['id']}", flush=True)
        for n, (cap, text) in enumerate([(3500, KISA), (3500, UZUN), (1800, KISA), (1024, KISA), (1000, KISA),
                                         (900, KISA), (300, KISA), (3500, KISA), (300, KISA), (300, KISA),
                                         (300, KISA), (3500, KISA)]):
            res, h = ask(client, cap, text)
            print(f"  pay {cap:4d} {'uzun' if text is UZUN else 'kısa'} → {res}", h if n in (0, 5, 11) else "", flush=True)
            time.sleep(1.5)


if __name__ == "__main__":
    main()
