"""
eptran — scripts/consistency_report.py

Kitap bitip PR açıldığında (pr-check.yml, yalnızca "opened") bölümleri Gemini'ye
GRUPLAR halinde okutup TUTARSIZLIK RAPORU üretir ve PR'a yorum olarak bırakır:

  - aynı karakter/terimin farklı yazımları, sözlükten sapmalar
  - tek başına kalmış İngilizce kelime
  - belirgin anlam kayması / bölümler arası çelişki

SADECE DANIŞMANLIKTIR: hiçbir dosyayı değiştirmez, hiçbir şeyi engellemez (her zaman
çıkış kodu 0). Karar insana kalır; QA raporunun tam uygulanamaması sorunu böylece
yan etkisiz atlanır.

Kota: gruplar ~70K karakter, en fazla 8 istek (ücretsiz katman ~günde 20/proje).
Kota biterse o ana kadarki bulgularla kısmi rapor yazılır.

Kullanım:
    python scripts/consistency_report.py <slug> [--out rapor.md]
"""
import argparse
import glob
import json
import os
import re
import sys
import time

MARKER = "<!-- eptran-consistency-report -->"
GROUP_CHARS = 70_000
MAX_GROUPS = 8
MAX_ISSUES_PER_GROUP = 15
# Toplam süre bütçesi (sn): Gemini dakika-kotası hatalarında istemci 20-100 sn bekleyip
# yeniden dener; bütçe dolunca yeni grup başlatılmaz, o ana kadarki bulgularla kısmi
# rapor yazılır. (Workflow zaman aşımından önce temiz çıkmak için.)
DEFAULT_BUDGET_SECONDS = 240

_SYSTEM = """Sen bir Türkçe çeviri editörüsün. Sana bir kitabın Türkçe çevirisinden birkaç bölüm
ve (varsa) kitabın sözlüğü verilecek. Görevin YALNIZCA şu sorunları bulmak:

- TUTARSIZ_AD: aynı karakter/terim/yer adı bu bölümlerde farklı yazılmış ya da sözlükten sapıyor.
- INGILIZCE_KALINTI: çevrilmemiş, tek başına kalmış İngilizce kelime/ifade (sözlükteki özel
  adlar ve bilerek korunan isimler hariç).
- ANLAM: açık bir anlam hatası ya da bölümler arası çelişki (kim kimin neyi, kim konuşuyor).
- HITAP: sözlükteki hitap tablosuna aykırı sen/siz kullanımı (ör. tabloda "Maomao → Jinshi: siz"
  iken Maomao'nun Jinshi'ye "sen" demesi). Tabloda olmayan çiftleri işaretleme.

Kurallar:
- Sözlükteki karşılıklar DOĞRUDUR; onlara uyan kullanımı sorun sayma.
- Üslup/zevk tercihlerini işaretleme. Sadece emin olduğun, gerçek sorunları yaz.
- "alinti" alanı metinden BİREBİR ve en fazla 12 kelimelik bir parça olmalı.
- En fazla 15 bulgu. Sorun yoksa boş liste döndür.

SADECE şu JSON'u döndür:
{"issues": [{"bolum": 3, "tur": "TUTARSIZ_AD", "alinti": "metinden birebir parça",
"sorun": "kısa açıklama", "oneri": "önerilen düzeltme"}]}"""


def _read_chapters(slug: str) -> list:
    """[(no, başlık, metin)] — output/<slug>/NNN_<slug>.txt (çalışma ya da yayın biçimi)."""
    files = sorted(glob.glob(os.path.join("output", slug, f"[0-9][0-9][0-9]_{slug}.txt")))
    out = []
    for path in files:
        no = int(os.path.basename(path)[:3])
        with open(path, encoding="utf-8") as f:
            text = f.read().strip()
        lines = text.splitlines()
        title = lines[0].lstrip("# ").strip() if lines else ""
        out.append((no, title, text))
    return out


def _glossary_data(slug: str) -> tuple:
    """(karakterler, terimler, hitap) — kitabın hafızası + seri dosyası (seri kazanır)."""
    chars, terms, hitap = {}, {}, []
    mem_path = os.path.join("output", slug, "memory.json")
    if os.path.exists(mem_path):
        try:
            with open(mem_path, encoding="utf-8") as f:
                m = json.load(f)
            chars.update(m.get("characters", {}))
            terms.update(m.get("terms", {}))
        except (OSError, json.JSONDecodeError):
            pass
    status_path = "status.json"
    if os.path.exists(status_path):
        try:
            with open(status_path, encoding="utf-8") as f:
                series = json.load(f).get("series")
            if series:
                from lib import series as series_lib
                data = series_lib.load(series)
                chars.update(data.get("characters", {}))
                terms.update(data.get("terms", {}))
                hitap = data.get("hitap", [])
        except Exception:
            pass
    return chars, terms, hitap


def _glossary(slug: str) -> str:
    chars, terms, hitap = _glossary_data(slug)
    parts = []
    if chars:
        parts.append("Karakterler: " + "; ".join(f"{k} = {v}" for k, v in chars.items()))
    if terms:
        parts.append("Terimler: " + "; ".join(f"{k} = {v}" for k, v in terms.items()))
    if hitap:
        parts.append("Hitap (konuşan → dinleyen): " + "; ".join(
            f"{h['kim']} → {h['kime']}: {h['bicim']}" for h in hitap))
    return "\n".join(parts)


def deterministic_section(slug: str, chapters: list) -> str:
    """Kotasız sözlük denetimi (lib/glossary_check.py); Gemini olmasa da rapora girer."""
    from lib import glossary_check
    chars, terms, _ = _glossary_data(slug)
    if not chars and not terms:
        return ""
    return glossary_check.render(glossary_check.english_forms(chapters, chars, terms),
                                 glossary_check.variants(chapters, chars))


def _groups(chapters: list) -> list:
    total = sum(len(t) for _, _, t in chapters)
    budget = max(GROUP_CHARS, -(-total // MAX_GROUPS))  # en fazla MAX_GROUPS grup
    groups, cur, size = [], [], 0
    for ch in chapters:
        if cur and size + len(ch[2]) > budget:
            groups.append(cur)
            cur, size = [], 0
        cur.append(ch)
        size += len(ch[2])
    if cur:
        groups.append(cur)
    return groups


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def analyze(chapters: list, glossary: str, llm, budget: float = DEFAULT_BUDGET_SECONDS) -> tuple:
    """(bulgular, tamamlanan_grup, toplam_grup, durma_nedeni).

    durma_nedeni: False (hepsi tarandı), "quota" (Gemini günlük kotası bitti) ya da
    "time" (süre bütçesi doldu).
    """
    issues, done, quota_hit = [], 0, False
    groups = _groups(chapters)
    started = time.monotonic()
    for group in groups:
        if time.monotonic() - started >= budget:
            quota_hit = "time"
            break
        body = "\n\n".join(f"=== BÖLÜM {no} ===\n{text}" for no, _, text in group)
        user = (f"SÖZLÜK:\n{glossary or '(yok)'}\n\nBÖLÜMLER:\n{body}")
        raw = llm(_SYSTEM, user)
        if raw is None:
            quota_hit = "quota"
            break
        done += 1
        try:
            raw = raw.strip()
            if raw.startswith("```"):
                raw = raw.split("```")[1]
                if raw.startswith("json"):
                    raw = raw[4:]
            data = json.loads(raw)
        except (json.JSONDecodeError, IndexError):
            continue
        texts = {no: _norm(text) for no, _, text in group}
        for it in (data.get("issues") or [])[:MAX_ISSUES_PER_GROUP]:
            if not isinstance(it, dict):
                continue
            no, quote = it.get("bolum"), it.get("alinti")
            # Uydurma bulguları ele: alıntı gerçekten o bölümde geçmeli.
            if not (isinstance(no, int) and isinstance(quote, str) and quote.strip()):
                continue
            if no not in texts or _norm(quote) not in texts[no]:
                continue
            issues.append({"bolum": no, "tur": str(it.get("tur", ""))[:24],
                           "alinti": quote.strip(), "sorun": str(it.get("sorun", ""))[:300],
                           "oneri": str(it.get("oneri", ""))[:300]})
    seen, unique = set(), []
    for it in issues:
        key = (it["bolum"], _norm(it["alinti"]))
        if key not in seen:
            seen.add(key)
            unique.append(it)
    unique.sort(key=lambda i: i["bolum"])
    return unique, done, len(groups), quota_hit


def render(slug: str, issues: list, done: int, total_groups: int, quota_hit: bool) -> str:
    lines = [MARKER, f"### Gemini tutarlılık raporu — `{slug}`", "",
             "_Danışmanlıktır: hiçbir dosya değiştirilmedi, merge'i etkilemez._", ""]
    if quota_hit == "time":
        lines += [f"> Süre bütçesi doldu (Gemini yavaş/kota beklemesi): {total_groups} gruptan "
                  f"{done}'i tarandı, rapor kısmi.", ""]
    elif quota_hit:
        lines += [f"> Gemini günlük kotası doldu: {total_groups} gruptan {done}'i tarandı, "
                  "rapor kısmi.", ""]
    if not issues:
        lines.append("Taranan bölümlerde bulgu çıkmadı." if done else "Tarama yapılamadı.")
        return "\n".join(lines)
    lines.append(f"**{len(issues)} bulgu:**")
    lines.append("")
    for it in issues:
        lines.append(f"- **Bölüm {it['bolum']}** · {it['tur']} — “{it['alinti']}”  \n"
                     f"  {it['sorun']}" + (f" → _{it['oneri']}_" if it["oneri"] else ""))
    return "\n".join(lines)


def _default_llm():
    from lib import gemini_client as gem
    clients = gem.get_clients()
    if not clients:
        return None
    key_index = [0]

    def llm(system, user):
        try:
            return gem.call(clients, key_index, system, user, temperature=0.1)
        except gem.AllKeysExhausted:
            return None
    return llm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--out", default="consistency_report.md")
    args = ap.parse_args()

    chapters = _read_chapters(args.slug)
    if not chapters:
        print(f"output/{args.slug}/ altında bölüm bulunamadı, rapor atlandı.")
        return 0
    det = ""
    try:
        det = deterministic_section(args.slug, chapters)
    except Exception as e:  # danışmanlık: kotasız kısım da hiçbir şeyi bozmasın
        print(f"Uyarı: sözlük denetimi yapılamadı: {e}")
    # Kotasız ikinci bölüm: İngilizce aslıyla paragraf paragraf karşılaştırma (lib/source_checks.py).
    # Kaynak (input/.originals/<slug>.epub|.pdf) yoksa boş döner; hata da raporu bozmaz.
    try:
        from lib import source_checks
        src = source_checks.section(args.slug, chapters)
    except Exception as e:
        src = ""
        print(f"Uyarı: kaynak karşılaştırması yapılamadı: {e}")
    # Kotasız üçüncü bölüm: İngilizceden birebir geçen beş yapının sıklığı (lib/style_metrics.py).
    # Ciltler ve prompt değişiklikleri bu sayıyla karşılaştırılır.
    try:
        from lib import style_metrics
        sty = style_metrics.section(chapters)
    except Exception as e:
        sty = ""
        print(f"Uyarı: çeviri kalıbı ölçümü yapılamadı: {e}")
    det = "\n\n".join(part for part in (det, src, sty) if part)
    llm = _default_llm()
    if llm is None:
        if not det:
            print("Gemini anahtarı yok ve sözlük yok, rapor atlandı.")
            return 0
        report = "\n".join([MARKER, f"### Tutarlılık raporu — `{args.slug}`", "",
                             "_Gemini anahtarı yok; yalnızca kotasız denetimler (sözlük, kaynakla karşılaştırma, çeviri kalıpları)._", "", det])
    else:
        budget = float(os.environ.get("CONSISTENCY_BUDGET_SECONDS") or DEFAULT_BUDGET_SECONDS)
        issues, done, total, quota_hit = analyze(chapters, _glossary(args.slug), llm, budget=budget)
        report = render(args.slug, issues, done, total, quota_hit)
        if det:
            report += "\n\n" + det
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(report)
    print(report)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # danışmanlık adımı asla PR kontrolünü bozmamalı
        print(f"Uyarı: tutarlılık raporu üretilemedi: {e}")
        sys.exit(0)
