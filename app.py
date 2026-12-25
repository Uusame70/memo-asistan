# -*- coding: utf-8 -*-
"""
MEMO - Kural tabanli kisisel masaustu asistani
Gemini/Ollama veya uretken yapay zeka kullanmaz.
Ses tanima: Google Speech Recognition (internet gerekir).
Seslendirme: Edge TTS (internet gerekir).
"""

from flask import Flask, render_template, jsonify, request
import speech_recognition as sr
import asyncio
import tempfile
import edge_tts
import playsound
import pygame
import os
import webbrowser
import datetime
import random
import threading
import json
import pyautogui
import wikipedia
import ast
import re
import operator
import subprocess
import ctypes
from pathlib import Path
from urllib.parse import quote
from werkzeug.serving import make_server
from web_analyzer import start_audit, get_job

# Proje klasorunden calis; siteler.json ve templates yolu sasmasin.
BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)

app = Flask(__name__)
wikipedia.set_lang("tr")

SITELER_DOSYASI = BASE_DIR / "siteler.json"
AYAR_DOSYASI = BASE_DIR / "asistan_ayar.json"
VARSAYILAN_ISIM = "Memo"

def ayarlari_yukle():
    try:
        with open(AYAR_DOSYASI, "r", encoding="utf-8") as f:
            ayarlar = json.load(f)
        return ayarlar if isinstance(ayarlar, dict) else {"isim": VARSAYILAN_ISIM}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {"isim": VARSAYILAN_ISIM}

def ayarlari_kaydet(ayarlar):
    with open(AYAR_DOSYASI, "w", encoding="utf-8") as f:
        json.dump(ayarlar, f, ensure_ascii=False, indent=4)

def asistan_ismi():
    isim = ayarlari_yukle().get("isim", VARSAYILAN_ISIM)
    return str(isim).strip() or VARSAYILAN_ISIM

sohbet_gecmisi = []
durum = "Başlatılıyor..."
aktif = False
program_calisiyor = True
sesli_cevap = True
konusma_kilidi = threading.Lock()
mikrofon_hazir = threading.Event()

VARSAYILAN_SITELER = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "whatsapp": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com",
    "github": "https://github.com",
    "netflix": "https://www.netflix.com"
}

def siteleri_yukle():
    try:
        if not SITELER_DOSYASI.exists():
            siteleri_kaydet(VARSAYILAN_SITELER)
        with open(SITELER_DOSYASI, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else VARSAYILAN_SITELER.copy()
    except Exception as e:
        print("Site listesi okunamadi:", e)
        return VARSAYILAN_SITELER.copy()

def siteleri_kaydet(siteler):
    with open(SITELER_DOSYASI, "w", encoding="utf-8") as f:
        json.dump(siteler, f, ensure_ascii=False, indent=4)

def kaydet(rol, mesaj):
    sohbet_gecmisi.append({"rol": rol, "mesaj": str(mesaj)})
    # Arayuz gereksiz yere buyumesin.
    if len(sohbet_gecmisi) > 150:
        del sohbet_gecmisi[:-150]

def konus(metin):
    """Memo konusurken yalnizca tam 'sus' komutuyla sesi keser."""
    if not sesli_cevap or not metin:
        return

    dosya = None
    dinlemeyi_durdur = None
    try:
        with konusma_kilidi:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as gecici:
                dosya = gecici.name

            async def ses_olustur():
                tts = edge_tts.Communicate(
                    text=str(metin)[:2500],
                    voice="tr-TR-AhmetNeural",
                    rate="+0%",
                    pitch="+0Hz"
                )
                await tts.save(dosya)

            asyncio.run(ses_olustur())

            # Pygame oynatimi durdurulabilir hale getirir.
            if not pygame.mixer.get_init():
                pygame.mixer.init()
            pygame.mixer.music.load(dosya)
            pygame.mixer.music.play()

            # Konusma sirasinda sadece TAM "sus" ifadesini kabul et.
            durdur_event = threading.Event()

            def sus_komutunu_dinle(recognizer, audio):
                try:
                    duyulan = recognizer.recognize_google(audio, language="tr-TR")
                    temiz = komutu_duzelt(duyulan)
                    if temiz == "sus":
                        print("Memo: 'Sus' komutu algilandi, konusma durduruluyor.")
                        durdur_event.set()
                        pygame.mixer.music.stop()
                except (sr.UnknownValueError, sr.RequestError):
                    # Anlasilmayan ses veya internet hatasi komut sayilmaz.
                    pass
                except Exception as e:
                    print("[Sus komutu dinleme hatasi]", e)

            try:
                r_sus = sr.Recognizer()
                r_sus.dynamic_energy_threshold = True
                r_sus.energy_threshold = 450
                r_sus.pause_threshold = 0.45
                r_sus.non_speaking_duration = 0.25
                r_sus.phrase_threshold = 0.35

                with sr.Microphone() as kaynak:
                    # Kisa ortam kalibrasyonu: sessizlikte yapilmasi daha iyi sonuc verir.
                    r_sus.adjust_for_ambient_noise(kaynak, duration=0.4)
                    dinlemeyi_durdur = r_sus.listen_in_background(
                        kaynak,
                        sus_komutunu_dinle,
                        phrase_time_limit=1.8
                    )

                    while pygame.mixer.music.get_busy() and not durdur_event.is_set():
                        durdur_event.wait(0.08)

            except Exception as e:
                print("[Konusma sirasinda mikrofon dinleme hatasi]", e)
                # Mikrofon kullanilamazsa Memo yine de normal sekilde konusmayi tamamlar.
                while pygame.mixer.music.get_busy():
                    threading.Event().wait(0.08)
            finally:
                if dinlemeyi_durdur:
                    try:
                        dinlemeyi_durdur(wait_for_stop=False)
                    except Exception:
                        pass
                pygame.mixer.music.stop()

    except Exception as e:
        print("[Seslendirme hatasi]", e)
        # Pygame baslatilamazsa onceki oynaticiyla normal seslendirmeyi dene.
        try:
            if dosya and os.path.exists(dosya):
                playsound.playsound(dosya)
        except Exception as yedek_hata:
            print("[Yedek seslendirme hatasi]", yedek_hata)
    finally:
        if dosya and os.path.exists(dosya):
            try:
                os.remove(dosya)
            except OSError:
                pass

def guvenli_hesapla(ifade):
    """eval kullanmadan yalnizca temel matematik islemlerini hesaplar."""
    izinli = {
        ast.Add: operator.add, ast.Sub: operator.sub,
        ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
        ast.Pow: operator.pow, ast.USub: operator.neg,
        ast.UAdd: operator.pos
    }
    def hesapla_dugum(dugum):
        if isinstance(dugum, ast.Constant) and isinstance(dugum.value, (int, float)):
            return dugum.value
        if isinstance(dugum, ast.BinOp) and type(dugum.op) in izinli:
            sol = hesapla_dugum(dugum.left)
            sag = hesapla_dugum(dugum.right)
            if isinstance(dugum.op, ast.Pow) and abs(sag) > 8:
                raise ValueError("Us cok buyuk")
            sonuc = izinli[type(dugum.op)](sol, sag)
            if abs(sonuc) > 10**15:
                raise ValueError("Sonuc cok buyuk")
            return sonuc
        if isinstance(dugum, ast.UnaryOp) and type(dugum.op) in izinli:
            return izinli[type(dugum.op)](hesapla_dugum(dugum.operand))
        raise ValueError("Desteklenmeyen islem")
    agac = ast.parse(ifade, mode="eval")
    return hesapla_dugum(agac.body)

def tarih_metni():
    aylar = ["Ocak", "Subat", "Mart", "Nisan", "Mayis", "Haziran",
             "Temmuz", "Agustos", "Eylul", "Ekim", "Kasim", "Aralik"]
    simdi = datetime.datetime.now()
    return f"{simdi.day} {aylar[simdi.month - 1]} {simdi.year}"

def komutu_duzelt(metin):
    """Turkce karakterli veya karaktersiz soylemleri ayni komuta cevirir."""
    metin = (metin or "").strip().lower()
    ceviri = str.maketrans({
        "ç": "c", "ğ": "g", "ı": "i", "İ": "i",
        "ö": "o", "ş": "s", "ü": "u",
    })
    metin = metin.translate(ceviri)
    # Noktalama isaretlerini temizle; komut kelimeleri arasinda bosluk birak.
    metin = re.sub(r"[^a-z0-9\\s']", " ", metin)
    return re.sub(r"\\s+", " ", metin).strip()


def _komut_bul_temel(soru):
    komut = komutu_duzelt(soru)
    if not komut:
        return "Bir komut soyle."

    # Kullanici adini kaydet: "Benim adim Ali" / "Adim Ali".
    kullanici_ad_eslesme = re.match(
        r"^(?:benim adim|adim|ismim|ben)\\s+([a-z0-9_-]{2,24})$",
        komut
    )
    if kullanici_ad_eslesme:
        kullanici_adi = kullanici_ad_eslesme.group(1).strip().capitalize()
        ayarlar = ayarlari_yukle()
        ayarlar["kullanici_adi"] = kullanici_adi
        ayarlari_kaydet(ayarlar)
        return f"Memnun oldum {kullanici_adi}. Bundan sonra sana isminle hitap edecegim."

    # Belirli isimler hakkindaki begeni tercihini kalici kaydet.
    begeni_kaydet = re.match(r"^([a-z0-9_-]{1,24}) ismini (begendim|begenmedim|sevdim|sevmedim)$", komut)
    if begeni_kaydet:
        isim = begeni_kaydet.group(1).capitalize()
        begenildi = begeni_kaydet.group(2) in ("begendim", "sevdim")
        ayarlar = ayarlari_yukle()
        tercihler = ayarlar.setdefault("isim_tercihleri", {})
        tercihler[isim.lower()] = begenildi
        ayarlari_kaydet(ayarlar)
        return f"Tamam, {isim} ismini {'begendigini' if begenildi else 'beğenmedigini'} kaydettim."

    # Sorulan isim hakkinda daha once kaydedilen gorusu aynen soyle.
    begeni_sor = re.match(r"^([a-z0-9_-]{1,24}) ismini (begendin mi|sevdin mi|begeniyor musun)$", komut)
    if begeni_sor:
        isim = begeni_sor.group(1).lower()
        tercihler = ayarlari_yukle().get("isim_tercihleri", {})
        if isim in tercihler:
            return f"Evet, {isim.capitalize()} ismini {'begendim' if tercihler[isim] else 'beğenmedim'}."
        return f"{isim.capitalize()} ismi hakkinda henuz bir fikrimi kaydetmedin. ' {isim} ismini begendim' veya ' {isim} ismini sevmedim' diyebilirsin."

    # Web analiz komutlari: kayitli varsayilan siteyi veya komutta verilen adresi analiz paneline tasir.
    if any(x in komut for x in ("siteyi analiz et", "web analiz", "site analizi", "analiz et")):
        adres = re.search(r"(?:https?://)?(?:www\\.)?[a-z0-9.-]+\\.[a-z]{2,}(?:/[^\\s]*)?", soru, re.I)
        hedef = adres.group(0) if adres else siteleri_yukle().get("site", "")
        panel = "http://127.0.0.1:5000/analiz"
        if hedef:
            panel += "?url=" + quote(hedef, safe="")
        webbrowser.open(panel)
        return "Web Analiz panelini aciyorum kanka. Site adresini kontrol edip tam analizi baslatabilirsin."

    # Kayitli siteler
    for site_adi, site_url in siteleri_yukle().items():
        if site_adi.lower() in komut:
            webbrowser.open(site_url)
            return f"{site_adi.capitalize()} aciliyor kanka."

    # Isim degistirme ve isim hakkinda sabit cevaplar
    isim_eslesme = re.match(
        r"^(?:adin|ismin|sana)\s+(?:artik\s+)?(.+?)\s+(?:olsun|ol|yapayim|diyelim)$",
        komut
    )
    if not isim_eslesme:
        isim_eslesme = re.match(r"^(?:adini|ismini)\s+(.+?)\s+yap$", komut)
    if isim_eslesme:
        yeni_isim = isim_eslesme.group(1).strip()
        yeni_isim = re.sub(r"^(?:neo|memo|takoz|[a-z0-9_-]+)$", lambda m: m.group(0), yeni_isim)
        if 1 <= len(yeni_isim) <= 24 and len(yeni_isim.split()) <= 2:
            ayarlar = ayarlari_yukle()
            ayarlar["isim"] = yeni_isim
            ayarlari_kaydet(ayarlar)
            return f"Tamam kanka, bundan sonra adim {yeni_isim}. Beni 'Hey {yeni_isim}' diyerek uyandirabilirsin."
        return "Bu isim biraz uzun oldu kanka. Daha kisa bir isim deneyelim."

    if any(x in komut for x in (
        "ismini begeniyor musun", "adini begeniyor musun",
        "ismini seviyor musun", "adini seviyor musun"
    )):
        return "Evet kanka, ismimi seviyorum."

    # A mi B mi sorularinda her zaman ilk secenegi tercih et.
    tercih = re.search(r"\b(.+?)\s+mi\s+(.+?)\s+mi\b", komut)
    if tercih:
        secenek_a = tercih.group(1).strip()
        # "A mi B mi" gibi sorularda da ayni, tutarli secim: ilk secenek.
        if len(secenek_a) <= 30:
            return f"{secenek_a.capitalize()} derim kanka, ben ilk secenegi tercih ediyorum."

    # Selamlasma ve temel bilgiler
    if any(x in komut for x in ["merhaba", "selam", "gunaydin", "iyi aksamlar"]):
        return f"Merhaba kanka, {asistan_ismi()} hazir. Ne yapalim?"
    if "nasilsin" in komut or "nasılsın" in komut:
        return "Iyiyim kanka, gorev basindayim."
    if "saat" in komut:
        return "Su an saat " + datetime.datetime.now().strftime("%H:%M")
    if "tarih" in komut or "bugun hangi gun" in komut or "bugün hangi gün" in komut:
        return "Bugun " + tarih_metni()
    if komut in ("yardim", "yardim et", "komutlar", "neler yapabilirsin", "ne yapabilirsin"):
        return (
            "Kanka, şu komutları yapabiliyorum:\\n\\n"
            "BİLGİ: 'Saat kaç', 'Bugünün tarihi ne', 'Bugün hangi gün'.\\n"
            "SİTELER: 'YouTube aç', 'Google aç', 'Instagram aç', 'WhatsApp aç', "
            "'Netflix aç', 'GitHub aç', 'ChatGPT aç'. Ayarlara eklediğin siteleri de isimleriyle açarım.\\n"
            "ARAMA: 'Google'da kedi maması ara' veya 'Ara hava durumu'.\\n"
            "HESAP: '25 artı 8 hesapla', '100 bölü 4 kaç eder', '12 çarpı 5'.\\n"
            "SES: 'Sesi aç', 'Sesi artır', 'Sesi yükselt', 'Sesi kıs', 'Sesi azalt', "
            "'Sesi kapat', 'Sesi sustur'.\\n"
            "PROGRAMLAR: 'Hesap makinesini aç', 'Not Defteri'ni aç'.\\n"
            "BİLGİSAYAR: 'Ekran görüntüsü al', 'Bilgisayarı kilitle'.\\n"
            "WIKIPEDIA: 'Albert Einstein kimdir', 'Fotosentez nedir'.\\n"
            "EĞLENCE: 'Şaka yap', 'Fıkra anlat', 'Yazı tura at', 'Zar at'.\\n"
            "DİĞER: 'Hava durumu', 'Haberleri aç', 'Uyku modu', 'Görüşürüz'.\\n\\n"
            "Komutları Türkçe karakterlerle veya karaktersiz söyleyebilirsin."
        )

    # Hesap makinesi
    if "hesapla" in komut or "kac eder" in komut or "kaç eder" in komut:
        ifade = komut.replace("hesapla", "").replace("kac eder", "").replace("kaç eder", "")
        for eski, yeni in [("arti", "+"), ("artı", "+"), ("eksi", "-"),
                           ("carpi", "*"), ("çarpı", "*"), ("bolu", "/"), ("bölü", "/")]:
            ifade = ifade.replace(eski, yeni)
        try:
            return f"Sonuc: {guvenli_hesapla(ifade.strip())}"
        except Exception:
            return "Islemi anlayamadim. Ornek: 25 arti 8 hesapla."

    # Saat/tarih disi eglence
    if "saka" in komut or "şaka" in komut or "fikra" in komut or "fıkra" in komut:
        return random.choice([
            "Bilgisayar neden doktora gitmis? Cunku virüs kapmis!",
            "Yazilimci neden denize girmis? Cunku hata ayiklamak istemis!",
            "Iki bilgisayar konusuyormus. Biri digerine: Bugun cok yavas calisiyorsun!"
        ])
    if "yazi tura" in komut or "yazı tura" in komut:
        return random.choice(["Yazi geldi kanka.", "Tura geldi kanka."])
    if "zar at" in komut:
        return f"Zar attim, {random.randint(1, 6)} geldi."

    # Google aramasi / internet sayfalari
    if komut.startswith("ara ") or "google'da ara" in komut or "google da ara" in komut:
        aranan = komut.replace("google'da ara", "").replace("google da ara", "")
        if aranan.startswith("ara "):
            aranan = aranan[4:]
        aranan = aranan.strip()
        if aranan:
            webbrowser.open("https://www.google.com/search?q=" + quote(aranan))
            return f"{aranan} icin Google aramasini aciyorum."
        return "Ne aramamı istersin kanka?"

    if "hava durumu" in komut or komut == "hava":
        webbrowser.open("https://www.google.com/search?q=hava+durumu")
        return "Hava durumu sayfasini aciyorum."
    if "haber" in komut:
        webbrowser.open("https://news.google.com")
        return "Haberleri aciyorum."

    # Wikipedia bilgi sayfasi
    if any(x in komut for x in ["wikipedia", "kimdir", "nedir", "hakkinda bilgi"]):
        aranan = komut
        for kelime in ["wikipedia'da", "wikipedia", "kimdir", "nedir", "hakkinda bilgi", "hakkında bilgi", "anlat"]:
            aranan = aranan.replace(kelime, "")
        aranan = aranan.strip()
        if not aranan:
            return "Hangi konu hakkinda bilgi istersin?"
        try:
            sayfa = wikipedia.page(aranan, auto_suggest=True)
            ozet = wikipedia.summary(sayfa.title, sentences=4, auto_suggest=False)
            return f"{sayfa.title}\n{ozet}"
        except wikipedia.DisambiguationError as e:
            return "Birden fazla sonuc buldum: " + ", ".join(e.options[:8])
        except Exception:
            webbrowser.open("https://tr.wikipedia.org/w/index.php?search=" + quote(aranan))
            return "Wikipedia arama sayfasini actim."

    # Bilgisayar islemleri
    if "ekran goruntusu" in komut or "ekran görüntüsü" in komut or "screenshot" in komut:
        try:
            dosya = BASE_DIR / f"ekran_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
            pyautogui.screenshot(str(dosya))
            return f"Ekran goruntusu kaydedildi: {dosya.name}"
        except Exception:
            return "Ekran goruntusu alamadim."
    # Ses komutlari: ac/artir/yukselt ayni, kis/azalt ayni islevi yapar.
    if any(x in komut for x in (
        "sesi ac", "sesini ac", "ses ac", "sesi artir", "sesini artir",
        "sesi yukselt", "sesini yukselt", "volume up"
    )):
        pyautogui.press("volumeup", presses=5)
        return "Bilgisayarin sesini actim ve artirdim."
    if any(x in komut for x in (
        "sesi kis", "sesini kis", "ses kis", "sesi azalt", "sesini azalt",
        "volume down"
    )):
        pyautogui.press("volumedown", presses=5)
        return "Bilgisayarin sesini azalttim."
    if any(x in komut for x in ("sesi kapat", "sesini kapat", "sesi sustur", "sustur", "mute")):
        pyautogui.press("volumemute")
        return "Bilgisayarin sesini susturdum."
    if "hesap makinesi" in komut:
        subprocess.Popen(["calc.exe"])
        return "Hesap makinesini actim."
    if "not defteri" in komut or "notepad" in komut:
        subprocess.Popen(["notepad.exe"])
        return "Not defterini actim."
    if "bilgisayari kilitle" in komut or "bilgisayarı kilitle" in komut:
        ctypes.windll.user32.LockWorkStation()
        return "Bilgisayari kilitliyorum."

    # Uyku ve cikis
    if "uyku" in komut or "dinlen" in komut or "memo sus" in komut:
        global aktif
        aktif = False
        return f"Uyku moduna geciyorum. Beni Hey {asistan_ismi()} diyerek uyandirabilirsin."
    if "cikis" in komut or "çıkış" in komut or "gorusuruz" in komut or "görüşürüz" in komut:
        aktif = False
        return "Gorusuruz kanka."

    # Populer siteler
    if "youtube" in komut:
        webbrowser.open("https://www.youtube.com")
        return "YouTube aciliyor."
    if "google" in komut:
        webbrowser.open("https://www.google.com")
        return "Google aciliyor."
    if "instagram" in komut:
        webbrowser.open("https://www.instagram.com")
        return "Instagram aciliyor."
    if "whatsapp" in komut:
        webbrowser.open("https://web.whatsapp.com")
        return "WhatsApp aciliyor."
    if "chatgpt" in komut:
        webbrowser.open("https://chatgpt.com")
        return "ChatGPT sitesini aciyorum."

    return "Bu komut listemde yok kanka. 'Yardim' diyerek yapabildiklerimi ogrenebilirsin."


def komut_bul(soru):
    cevap = _komut_bul_temel(soru)
    kullanici_adi = ayarlari_yukle().get("kullanici_adi", "").strip()
    if kullanici_adi:
        cevap = re.sub(r"\\bkanka\\b", kullanici_adi, cevap, flags=re.IGNORECASE)
    return cevap

def cevapla(komut, seslendir=True):
    cevap = komut_bul(komut)
    kaydet("Memo", cevap)
    if seslendir:
        konus(cevap)
    return cevap

def sesi_yaziya_cevir(recognizer, ses):
    sonuc = recognizer.recognize_google(ses, language="tr-TR")
    return sonuc.strip().lower()

def asistan_dongusu():
    global aktif, durum
    r = sr.Recognizer()
    r.dynamic_energy_threshold = True
    r.energy_threshold = 260
    r.pause_threshold = 0.8
    r.non_speaking_duration = 0.5
    r.phrase_threshold = 0.25

    try:
        with sr.Microphone() as kaynak:
            print("Mikrofon ayarlaniyor; lutfen kisa sure sessiz olun...")
            r.adjust_for_ambient_noise(kaynak, duration=1)
            print("Mikrofon hazir.")
            mikrofon_hazir.set()
    except Exception as e:
        durum = "Mikrofon hatasi"
        print("Mikrofon baslatilamadi:", e)
        mikrofon_hazir.set()
        return

    while program_calisiyor:
        try:
            if not aktif:
                durum = "Uyku modu - Hey Memo de"
                with sr.Microphone() as kaynak:
                    ses = r.listen(kaynak, timeout=5, phrase_time_limit=4)
                metin = sesi_yaziya_cevir(r, ses)
                uyandirma_sozu = "hey " + komutu_duzelt(asistan_ismi())
                if uyandirma_sozu in komutu_duzelt(metin):
                    aktif = True
                    kullanici_adi = ayarlari_yukle().get("kullanici_adi", "").strip()
                    hitap = kullanici_adi or "kanka"
                    selamlama = f"Buradayim {hitap}, {asistan_ismi()} dinliyor."
                    kaydet("Sistem", selamlama)
                    konus(selamlama)
                    kalan = komutu_duzelt(metin).replace(uyandirma_sozu, "", 1).strip()
                    if kalan:
                        kaydet("Sen", kalan)
                        cevapla(kalan)
            else:
                durum = "Dinliyorum..."
                with sr.Microphone() as kaynak:
                    ses = r.listen(kaynak, timeout=8, phrase_time_limit=10)
                metin = sesi_yaziya_cevir(r, ses)
                if metin:
                    kaydet("Sen", metin)
                    cevapla(metin)
        except sr.WaitTimeoutError:
            continue
        except sr.UnknownValueError:
            # Anlasilmayan ses icin tekrar tekrar konusup rahatsiz etme.
            continue
        except sr.RequestError as e:
            durum = "Ses tanima icin internet gerekli"
            print("Ses tanima baglanti hatasi:", e)
            threading.Event().wait(3)
        except Exception as e:
            print("Mikrofon dongusu hatasi:", e)
            threading.Event().wait(1)

# --- WEB API ---
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/analiz")
def web_analiz_paneli():
    return render_template("analiz.html")

@app.route("/api/analiz", methods=["POST"])
def web_analiz_baslat():
    data = request.get_json(silent=True) or {}
    adres = (data.get("url") or "").strip()
    if not adres:
        return jsonify({"success": False, "error": "Site adresi gerekli."}), 400
    try:
        job_id = start_audit(adres)
        return jsonify({"success": True, "id": job_id, "status": "running"}), 202
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 400

@app.route("/api/analiz/<job_id>", methods=["GET"])
def web_analiz_durum(job_id):
    job = get_job(job_id)
    if not job:
        return jsonify({"success": False, "error": "Analiz kaydi bulunamadi."}), 404
    return jsonify(job)

@app.route("/api/durum")
def get_durum():
    return jsonify({"sohbet": sohbet_gecmisi, "durum": durum, "aktif": aktif})

@app.route("/api/uyandir")
def uyandir():
    global aktif
    aktif = True
    kaydet("Sistem", "Manuel olarak uyandirildim.")
    cevap = "Buradayim kanka, dinliyorum."
    kaydet("Memo", cevap)
    konus(cevap)
    return jsonify({"success": True})

@app.route("/api/mesaj", methods=["POST"])
def mesaj_gonder():
    data = request.get_json(silent=True) or {}
    metin = (data.get("mesaj") or "").strip()
    if not metin:
        return jsonify({"success": False, "mesaj": "Bos mesaj gonderilemez."}), 400
    kaydet("Sen", metin)
    yanit = cevapla(metin, seslendir=False)
    return jsonify({"success": True, "cevap": yanit})

@app.route("/api/ses", methods=["GET", "POST"])
def ses_ayari():
    global sesli_cevap
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        sesli_cevap = bool(data.get("acik", True))
    return jsonify({"success": True, "sesli": sesli_cevap})

@app.route("/api/siteler", methods=["GET", "POST"])
def manage_siteler():
    if request.method == "GET":
        return jsonify(siteleri_yukle())
    data = request.get_json(silent=True) or {}
    isim = (data.get("isim") or "").strip().lower()
    url = (data.get("url") or "").strip()
    if not isim or not url:
        return jsonify({"success": False, "mesaj": "Site adi ve adresi gerekli."}), 400
    if not url.startswith(("https://", "http://")):
        url = "https://" + url
    siteler = siteleri_yukle()
    siteler[isim] = url
    siteleri_kaydet(siteler)
    return jsonify({"success": True, "mesaj": f"{isim} kaydedildi."})

@app.route("/api/siteler/<path:isim>", methods=["DELETE"])
def delete_site(isim):
    siteler = siteleri_yukle()
    anahtar = isim.lower().strip()
    if anahtar in siteler:
        del siteler[anahtar]
        siteleri_kaydet(siteler)
        return jsonify({"success": True, "mesaj": f"{anahtar} silindi."})
    return jsonify({"success": False, "mesaj": "Site bulunamadi."}), 404

def tarayiciyi_ac():
    webbrowser.open("http://127.0.0.1:5000")

if __name__ == "__main__":
    print("--------------------------------")
    print(f"{asistan_ismi().upper()} - AKILLI KOMUT ASISTANI")
    print("Yapay zeka motoru: KULLANILMIYOR")
    print("Arayuz: http://127.0.0.1:5000")
    print("--------------------------------")

    mikrofon_thread = threading.Thread(target=asistan_dongusu, daemon=True)
    mikrofon_thread.start()

    # Sunucu basladiktan sonra arayuzu otomatik ac.
    threading.Timer(1.5, tarayiciyi_ac).start()

    # Tek sunucu sureci; Flask debug/reloader kapali.
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False, threaded=True)
