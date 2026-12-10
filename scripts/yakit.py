"""
Kaput Üstü – günlük akaryakıt fiyatları.

GitHub Actions her sabah bu betiği çalıştırır:
  1. Her il için Opet, Petrol Ofisi, Shell ve Aytemiz'in sitelerinde yayınladığı pompa fiyatlarını çeker.
  2. Benzin (kurşunsuz 95), motorin ve LPG için il fiyatını (ilçelerin ortancası) hesaplar.
  3. Sonucu depodaki yakit.json dosyasına yazar. Uygulama sadece bu dosyayı okur.

Bir kaynak çalışmazsa diğerinden gelen değer kullanılır. Hiçbiri çalışmazsa
o il için önceki günün değeri korunur (dosyada "tarih" alanı eski kalır).
debug/ klasörüne her kaynaktan örnek yanıtlar yazılır; bir şey bozulursa oradan bakılır.
Sadece Python standart kütüphanesi kullanılır.
"""

import datetime as dt
import gzip
import html
import json
import os
import re
import statistics
import time
import unicodedata
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "yakit.json")
DEBUG = os.path.join(ROOT, "debug")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/17.0 Safari/605.1.15")

# Plaka kodu: il adı
ILLER = {
    1: "Adana", 2: "Adıyaman", 3: "Afyonkarahisar", 4: "Ağrı", 5: "Amasya", 6: "Ankara", 7: "Antalya",
    8: "Artvin", 9: "Aydın", 10: "Balıkesir", 11: "Bilecik", 12: "Bingöl", 13: "Bitlis", 14: "Bolu",
    15: "Burdur", 16: "Bursa", 17: "Çanakkale", 18: "Çankırı", 19: "Çorum", 20: "Denizli", 21: "Diyarbakır",
    22: "Edirne", 23: "Elazığ", 24: "Erzincan", 25: "Erzurum", 26: "Eskişehir", 27: "Gaziantep", 28: "Giresun",
    29: "Gümüşhane", 30: "Hakkari", 31: "Hatay", 32: "Isparta", 33: "Mersin", 34: "İstanbul", 35: "İzmir",
    36: "Kars", 37: "Kastamonu", 38: "Kayseri", 39: "Kırklareli", 40: "Kırşehir", 41: "Kocaeli", 42: "Konya",
    43: "Kütahya", 44: "Malatya", 45: "Manisa", 46: "Kahramanmaraş", 47: "Mardin", 48: "Muğla", 49: "Muş",
    50: "Nevşehir", 51: "Niğde", 52: "Ordu", 53: "Rize", 54: "Sakarya", 55: "Samsun", 56: "Siirt", 57: "Sinop",
    58: "Sivas", 59: "Tekirdağ", 60: "Tokat", 61: "Trabzon", 62: "Tunceli", 63: "Şanlıurfa", 64: "Uşak",
    65: "Van", 66: "Yozgat", 67: "Zonguldak", 68: "Aksaray", 69: "Bayburt", 70: "Karaman", 71: "Kırıkkale",
    72: "Batman", 73: "Şırnak", 74: "Bartın", 75: "Ardahan", 76: "Iğdır", 77: "Yalova", 78: "Karabük",
    79: "Kilis", 80: "Osmaniye", 81: "Düzce",
}

DEBUG_SAMPLES = {47, 34, 6}  # Mardin, İstanbul, Ankara: ham yanıtları debug/ altına yaz


def ascii_slug(name: str) -> str:
    table = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
    s = name.translate(table).lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def norm(text: str) -> str:
    """Karşılaştırma için: küçük harf, Türkçe karakterler sadeleşmiş."""
    return ascii_slug(text).replace("-", " ")


def fetch(url: str, accept: str = "*/*", referer: str | None = None) -> tuple[int, str]:
    headers = {"User-Agent": UA, "Accept": accept, "Accept-Language": "tr-TR,tr;q=0.9",
               "Accept-Encoding": "gzip"}
    if referer:
        headers["Referer"] = referer
        headers["Origin"] = re.match(r"https?://[^/]+", referer).group(0)
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return r.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except Exception as e:  # ağ hatası
        return 0, f"{type(e).__name__}: {e}"


def save_debug(name: str, text: str) -> None:
    os.makedirs(DEBUG, exist_ok=True)
    with open(os.path.join(DEBUG, name), "w", encoding="utf-8") as f:
        f.write(text[:60000])


# ---------------------------------------------------------------- ürün eşleme

def classify(product: str) -> str | None:
    p = norm(product)
    if any(w in p for w in ("gazyag", "kalorifer", "fuel oil", "fuel-oil", "denizcilik", "bunker", "adblue")):
        return None
    if "lpg" in p or "otogaz" in p or "oto gaz" in p or re.search(r"\bpo gaz\b|\bgaz\b", p):
        return "lpg"
    if "motorin" in p or "diesel" in p or "dizel" in p:
        return "motorin"
    if ("benzin" in p or "kursunsuz" in p) and "97" not in p and "100" not in p:
        return "benzin"
    return None


def plausible(value: float) -> bool:
    return 5 < value < 500  # TL/litre için makul aralık


def to_float(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip().replace("₺", "").replace("TL", "").strip()
        if re.fullmatch(r"\d{1,3}([.,]\d{1,3})?", s):
            return float(s.replace(",", "."))
    return None


def walk_json(node, out: dict) -> None:
    """JSON içinde {ürün adı, fiyat} çiftlerini arar (alan adlarını bilmeden)."""
    if isinstance(node, dict):
        names = [v for k, v in node.items() if isinstance(v, str) and classify(v)]
        prices = [to_float(v) for k, v in node.items()
                  if re.search(r"amount|price|fiyat|value|tutar", k, re.I)]
        prices = [p for p in prices if p is not None and plausible(p)]
        if names and prices:
            kind = classify(names[0])
            out.setdefault(kind, []).append(prices[0])
        for v in node.values():
            walk_json(v, out)
    elif isinstance(node, list):
        for v in node:
            walk_json(v, out)


# ---------------------------------------------------------------- kaynaklar

def opet(plate: int) -> dict:
    url = (f"https://api.opet.com.tr/api/fuelprices/prices?ProvinceCode={plate}"
           f"&IncludeAllProducts=true")
    status, body = fetch(url, "application/json", "https://www.opet.com.tr/akaryakit-fiyatlari")
    if plate in DEBUG_SAMPLES:
        save_debug(f"opet_{plate}.txt", f"HTTP {status}\n{body}")
    if status != 200:
        return {}
    try:
        data = json.loads(body)
    except ValueError:
        return {}
    found: dict = {}
    walk_json(data, found)
    # Motorinde birden çok çeşit olabilir (standart / premium): en düşük olanlar standarttır.
    result = {}
    for kind, values in found.items():
        if kind == "motorin":
            values = sorted(values)[: max(1, len(values) // 2)]
        result[kind] = statistics.median(values)
    return result


def petrol_ofisi(plate: int) -> dict:
    slug = ascii_slug(ILLER[plate])
    url = f"https://www.petrolofisi.com.tr/akaryakit-fiyatlari/{slug}-akaryakit-fiyatlari"
    status, body = fetch(url, "text/html", "https://www.petrolofisi.com.tr/akaryakit-fiyatlari")
    if plate in DEBUG_SAMPLES:
        save_debug(f"po_{plate}.txt", f"HTTP {status}\n{body}")
    if status != 200 or not body:
        return {}
    # Tablodaki sütun başlıklarını ve satırları düz metne çevir.
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S | re.I)
    header_cells: list[str] = []
    found: dict = {}
    for row in rows:
        cells = [html.unescape(re.sub(r"<[^>]+>", " ", c)).strip()
                 for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S | re.I)]
        cells = [re.sub(r"\s+", " ", c) for c in cells]
        if not cells:
            continue
        if not header_cells and any(classify(c) for c in cells):
            header_cells = cells
            continue
        if header_cells:
            for name, cell in zip(header_cells, cells):
                kind = classify(name)
                m = re.search(r"\d{1,3}[.,]\d{2}", cell)
                if kind and m:
                    value = float(m.group(0).replace(",", "."))
                    if plausible(value):
                        found.setdefault(kind, []).append(value)
    return {k: statistics.median(v) for k, v in found.items()}


SOURCES = [("Opet", opet), ("Petrol Ofisi", petrol_ofisi)]


# Tüm Türkiye'yi tek seferde veren kaynaklar: {plaka: {benzin, motorin, lpg}}

SHELL_CODES = {"37": "benzin", "34": "motorin", "5": "lpg"}


def shell_parse(body: str) -> dict:
    data = json.loads(body)
    result = {}
    for group in data.get("groups", []):
        try:
            plate = int(str(group.get("cityCode", "")).strip())
        except ValueError:
            continue
        if plate not in ILLER:
            continue
        found: dict = {}
        for county in group.get("counties", []):
            for code, value in (county.get("prices") or {}).items():
                kind = SHELL_CODES.get(str(code).strip())
                v = to_float(value)
                if kind and v is not None and plausible(v):
                    found.setdefault(kind, []).append(v)
        if found:
            result[plate] = {k: statistics.median(v) for k, v in found.items()}
    return result


def shell_all() -> dict:
    status, body = fetch("https://pompafiyat.turkiyeshell.com/api/Public/prices", "application/json",
                         "https://pompafiyat.turkiyeshell.com/")
    save_debug("shell.txt", f"HTTP {status}\n{body[:3000]}")
    if status != 200:
        return {}
    try:
        return shell_parse(body)
    except ValueError:
        return {}


SLUG_TO_PLATE = {ascii_slug(name): plate for plate, name in ILLER.items()}


def aytemiz_parse(page: str, columns: dict) -> dict:
    """Satır: <a href=".../<il>-...">İl</a><td>fiyat<td>fiyat... columns: {sütun sırası: tür}"""
    result: dict = {}
    for row in re.split(r"<tr[^>]*>", page, flags=re.I):
        m = re.search(r'href="[^"]*/([a-z0-9-]+?)-(?:benzin|lpg|motorin)-fiyati', row)
        if not m:
            continue
        plate = SLUG_TO_PLATE.get(m.group(1))
        if not plate:
            continue
        cells = re.findall(r"<td[^>]*>\s*(\d{1,3},\d{2})", row)
        for index, kind in columns.items():
            if index < len(cells):
                v = float(cells[index].replace(",", "."))
                if plausible(v):
                    result.setdefault(plate, {})[kind] = v
    return result


def aytemiz_all() -> dict:
    base = "https://www.aytemiz.com.tr/akaryakit-fiyatlari/"
    result: dict = {}
    status, body = fetch(base + "benzin-fiyatlari", "text/html", base)
    save_debug("aytemiz.txt", f"HTTP {status}\n{body[:3000]}")
    if status == 200:
        result = aytemiz_parse(body, {0: "benzin", 1: "motorin"})
    status, body = fetch(base + "lpg-fiyatlari", "text/html", base)
    if status == 200:
        for plate, prices in aytemiz_parse(body, {0: "lpg"}).items():
            result.setdefault(plate, {}).update(prices)
    return result


BULK_SOURCES = [("Shell", shell_all), ("Aytemiz", aytemiz_all)]


# ---------------------------------------------------------------- şarj (elektrik)
# Şarj şirketlerinin kendi sitelerindeki kWh fiyatları (Türkiye geneli, KDV dahil).
# Siteler fiyatı çoğu zaman aralık olarak verir ("9,90 - 10,90"): en düşük ve en yüksek saklanır.
# (şirket, adres, [(etiket, tür)]): etiketten sonraki ilk fiyatlar o türe aittir.
CHARGERS = [
    ("ZES", "https://zes.net/tr/fiyatlandirma", [(r"Fiyatlandırma AC", "ac"), (r"DC-1", "dc")]),
    ("Trugo", "https://www.trugo.com.tr/price", [(r"AC cihazlar için", "ac"), (r"DC cihazlar için", "dc")]),
    ("OtoPriz", "https://otopriz.com.tr/uyelik-ve-tarifeler", [(r"AC Şarj Tarifeleri", "ac"), (r"DC Şarj Tarifeleri", "dc")]),
    ("Aksa Şarj", "https://www.aksasarj.com.tr/ucretler", [(r"Ücretler AC", "ac"), (r"TL / kWh DC", "dc")]),
    ("WAT Mobilite", "https://www.watmobilite.com/cozumler/kamusal-alanlar", [(r"AC Tarife AC:", "ac"), (r"DC Tarife DC:", "dc")]),
    ("Toger", "https://www.toger.co/", [(r"AC Sarj", "ac"), (r"DC Sarj", "dc")]),
]


def page_text(body: str) -> str:
    body = re.sub(r"<script.*?</script>|<style.*?</style>", " ", body, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", body))
    return re.sub(r"\s+", " ", text)


def charger_prices(text: str, labels: list) -> dict:
    result = {}
    for label, kind in labels:
        m = re.search(label, text)
        if not m:
            continue
        window = text[m.end(): m.end() + 220]
        # Bir sonraki etikete kadar (AC fiyatı DC'ninkine karışmasın)
        for other, other_kind in labels:
            if other_kind != kind:
                n = re.search(other, window)
                if n:
                    window = window[: n.start()]
        values = [float(v.replace(",", ".")) for v in re.findall(r"(?<![\d.,])(\d{1,2}[.,]\d{2})(?![.,]?\d)", window)]
        values = [v for v in values if 3 <= v <= 40]
        if values:
            result[kind] = [min(values), max(values)]
    return result


def chargers_all(previous: dict, today: str) -> dict:
    out = {}
    for name, url, labels in CHARGERS:
        status, body = fetch(url, "text/html", url)
        prices = charger_prices(page_text(body), labels) if status == 200 else {}
        old = previous.get(name)
        if prices.get("ac") or prices.get("dc"):
            entry = {"ac": prices.get("ac"), "dc": prices.get("dc"), "tarih": today, "kaynak": url}
            if old:
                if old.get("ac") and old.get("ac") != entry["ac"] and entry["ac"]:
                    entry["onceki_ac"] = old["ac"][0]
                elif old.get("onceki_ac"):
                    entry["onceki_ac"] = old["onceki_ac"]
                if old.get("dc") and old.get("dc") != entry["dc"] and entry["dc"]:
                    entry["onceki_dc"] = old["dc"][0]
                elif old.get("onceki_dc"):
                    entry["onceki_dc"] = old["onceki_dc"]
            out[name] = entry
            print(f"Şarj {name}: AC {entry['ac']} DC {entry['dc']}")
        elif old:
            out[name] = old  # bugün alınamadı: eski fiyat tarihiyle kalsın
            print(f"Şarj {name}: alınamadı (HTTP {status}), eski değer")
        else:
            print(f"Şarj {name}: alınamadı (HTTP {status})")
        time.sleep(0.4)
    return out


# ---------------------------------------------------------------- ana akış

def main() -> None:
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date().isoformat()
    try:
        with open(OUT, encoding="utf-8") as f:
            previous_file = json.load(f)
    except (OSError, ValueError):
        previous_file = {}
    previous = previous_file.get("iller", {})

    bulk = {}
    for source_name, func in BULK_SOURCES:
        try:
            bulk[source_name] = func()
        except Exception as e:
            bulk[source_name] = {}
            print(f"{source_name} hata: {e}")
        print(f"{source_name}: {len(bulk[source_name])} il")

    provinces = {}
    report = []
    for plate, name in ILLER.items():
        entry = {"ad": name, "tarih": today}
        sources = {}
        brands = {}
        for source_name, func in SOURCES:
            try:
                prices = func(plate)
            except Exception as e:
                report.append(f"{plate} {source_name} hata: {e}")
                prices = {}
            if prices:
                brands[source_name] = prices
            time.sleep(0.4)  # sitelere yük bindirmemek için
        for source_name, data in bulk.items():
            if data.get(plate):
                brands[source_name] = data[plate]

        # Eski alanlar (uygulamanın 1.1 sürümü bunları okur): Opet > PO > Shell > Aytemiz
        for source_name in ("Opet", "Petrol Ofisi", "Shell", "Aytemiz"):
            for kind in ("benzin", "motorin", "lpg"):
                if kind not in entry and kind in brands.get(source_name, {}):
                    entry[kind] = round(brands[source_name][kind], 2)
                    sources[kind] = source_name

        old = previous.get(str(plate)) or {}
        if not any(k in entry for k in ("benzin", "motorin", "lpg")):
            if old:
                provinces[str(plate)] = old  # bugün alınamadı: dünkü değer kalsın
            report.append(f"{plate} {name}: veri yok")
            continue
        entry["kaynak"] = sources

        # Marka marka fiyatlar ve değişim için bir önceki farklı değer
        old_brands = old.get("markalar", {})
        old_prev = old.get("onceki", {})
        markalar, onceki = {}, {}
        for brand, prices in brands.items():
            markalar[brand] = {k: round(v, 2) for k, v in prices.items() if k in ("benzin", "motorin", "lpg")}
            for kind, value in markalar[brand].items():
                before = old_brands.get(brand, {}).get(kind)
                if before is not None and abs(before - value) >= 0.005:
                    onceki.setdefault(brand, {})[kind] = before
                elif kind in old_prev.get(brand, {}):
                    onceki.setdefault(brand, {})[kind] = old_prev[brand][kind]
        # Bugün alınamayan marka: dünkü değeri tarihiyle kalsın
        for brand, prices in old_brands.items():
            if brand not in markalar:
                markalar[brand] = dict(prices, eski=prices.get("eski") or old.get("tarih"))
        entry["markalar"] = markalar
        if onceki:
            entry["onceki"] = onceki
        provinces[str(plate)] = entry
        report.append(f"{plate} {name}: " + ", ".join(f"{k}={entry.get(k)}" for k in ("benzin", "motorin", "lpg"))
                      + " | " + ", ".join(sorted(brands)))

    out = {
        "guncelleme": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "aciklama": "İl ortalaması (ilçelerin ortancası), TL/litre. Benzin: kurşunsuz 95, motorin: standart, LPG: otogaz. markalar: şirket şirket il fiyatı; onceki: bir önceki farklı değer; eski: o markanın son alınabildiği tarih.",
        "iller": provinces,
        "sarj": chargers_all(previous_file.get("sarj", {}), today),
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    save_debug("rapor.txt", "\n".join(report))
    print("\n".join(report))
    ok = sum(1 for v in provinces.values() if v.get("tarih") == today)
    print(f"\nBugün güncellenen il: {ok}/81")


if __name__ == "__main__":
    main()
