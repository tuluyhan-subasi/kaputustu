"""yakit.json kayıttan önce kontrol edilir; bozuk veri uygulamaya gitmesin.

Kullanım: python scripts/yakit_kontrol.py yakit.json [onceki.json]
Çıkış kodu 0: veri kaydedilebilir. 1: hata var, kayıt yapılmamalı.
"""
import datetime as dt
import json
import statistics
import sys

YAKITLAR = ("benzin", "motorin", "lpg")
MUTLAK = {"benzin": (20, 250), "motorin": (20, 250), "lpg": (8, 150)}  # TL/litre
MEDYANDAN_SAPMA = 0.25   # bir il ülke medyanından %25'ten fazla saparsa ayrıştırma hatasıdır
GUNLUK_SICRAMA = 0.20    # bir önceki kayda göre %20'den büyük değişim
IL_SAYISI = 81


def main(argv):
    hatalar, uyarilar = [], []
    try:
        veri = json.load(open(argv[1], encoding="utf-8"))
    except (OSError, ValueError, IndexError) as e:
        print(f"HATA: yakit.json okunamadı: {e}")
        return 1
    onceki = {}
    if len(argv) > 2:
        try:
            onceki = json.load(open(argv[2], encoding="utf-8")).get("iller", {})
        except (OSError, ValueError):
            uyarilar.append("Önceki kayıt okunamadı, sıçrama kontrolü atlandı")

    try:
        dt.datetime.strptime(veri["guncelleme"], "%Y-%m-%dT%H:%M:%SZ")
    except (KeyError, ValueError, TypeError):
        hatalar.append("guncelleme alanı eksik ya da bozuk")

    iller = veri.get("iller")
    if not isinstance(iller, dict):
        print("HATA: iller alanı yok")
        return 1
    if len(iller) != IL_SAYISI:
        hatalar.append(f"İl sayısı {len(iller)}, {IL_SAYISI} olmalı")

    medyan = {}
    for y in YAKITLAR:
        degerler = [v[y] for v in iller.values() if isinstance(v.get(y), (int, float))]
        if len(degerler) < IL_SAYISI * 0.8:
            hatalar.append(f"{y}: yalnızca {len(degerler)} ilde fiyat var")
        if degerler:
            medyan[y] = statistics.median(degerler)

    bugun = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).date()
    bayat = 0
    for plaka, il in iller.items():
        ad = il.get("ad", plaka)
        for y in YAKITLAR:
            f = il.get(y)
            if f is None:
                continue
            if not isinstance(f, (int, float)):
                hatalar.append(f"{ad} {y}: sayı değil ({f!r})")
                continue
            alt, ust = MUTLAK[y]
            if not alt <= f <= ust:
                hatalar.append(f"{ad} {y}: {f} TL mantıksız")
            elif y in medyan and abs(f - medyan[y]) / medyan[y] > MEDYANDAN_SAPMA:
                hatalar.append(f"{ad} {y}: {f} TL, ülke medyanı {medyan[y]:.2f}")
            eski = (onceki.get(plaka) or {}).get(y)
            if isinstance(eski, (int, float)) and eski > 0 and abs(f - eski) / eski > GUNLUK_SICRAMA:
                hatalar.append(f"{ad} {y}: {eski} → {f} TL, %{GUNLUK_SICRAMA*100:.0f}'den büyük sıçrama")
        try:
            if (bugun - dt.date.fromisoformat(il.get("tarih", ""))).days > 2:
                bayat += 1
        except ValueError:
            hatalar.append(f"{ad}: tarih bozuk")
    if bayat:
        uyarilar.append(f"{bayat} ilin verisi 2 günden eski (kaynak alınamamış olabilir)")

    for h in hatalar:
        print("HATA:", h)
    for u in uyarilar:
        print("UYARI:", u)
    print(f"Sonuç: {len(iller)} il, {len(hatalar)} hata, {len(uyarilar)} uyarı")
    return 1 if hatalar else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
