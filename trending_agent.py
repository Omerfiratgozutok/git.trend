# -*- coding: utf-8 -*-
"""
GitHub Trending Mail Ajanı
---------------------------
Her gün GitHub'ın trending (popüler) repolarını günlük / haftalık / aylık
olarak çeker, açıklamaları Türkçe'ye çevirir; lisans, star, arşiv durumu,
fork/issue sayısı, yeni repo rozeti ve bugünkü yıldız artışıyla birlikte
HTML formatında e-posta gönderir.

Gerekli ortam değişkenleri:
  GMAIL_USER          : Gönderen Gmail adresi
  GMAIL_APP_PASSWORD  : Gmail uygulama şifresi (normal şifre DEĞİL)
  MAIL_TO             : (Opsiyonel) Alıcı adres (varsayılan: GMAIL_USER)
  GITHUB_TOKEN        : (Opsiyonel) API limitini artırır
  GITHUB_USERNAME     : (Opsiyonel) Starladığı repoları raporda tekrar
                        göstermemek için kullanılan GitHub kullanıcı adı
                        (boşsa star filtresi atlanır)
  REPO_LIMIT          : (Opsiyonel) Her periyot için repo sayısı (varsayılan: 10)
  SEEN_REPOS_TTL_DAYS : (Opsiyonel) Starlanmamış ama daha önce gösterilmiş
                        bir repo kaç gün rapora tekrar girmesin (varsayılan: 5)
  NEW_REPO_DAYS       : (Opsiyonel) Repo kaç günden gençse "Yeni repo"
                        rozeti alsın (varsayılan: 30)

Not: Görülen repoları hatırlamak için repo köküne "seen_repos.json" yazılır;
bu dosyayı güncel tutmak için workflow, her çalıştırmadan sonra değişikliği
commit'leyip push'lar (bkz. .github/workflows/trending-mail.yml).
"""

import json
import os
import re
import smtplib
import sys
import time
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import requests
from bs4 import BeautifulSoup

try:
    from deep_translator import GoogleTranslator
    TRANSLATOR_AVAILABLE = True
except ImportError:
    TRANSLATOR_AVAILABLE = False

HEADERS = {"User-Agent": "Mozilla/5.0 (trending-mail-agent)"}
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GITHUB_USERNAME = os.environ.get("GITHUB_USERNAME", "")
REPO_LIMIT = int(os.environ.get("REPO_LIMIT", "10"))
SEEN_REPOS_TTL_DAYS = int(os.environ.get("SEEN_REPOS_TTL_DAYS", "5"))
SEEN_REPOS_FILE = Path(__file__).resolve().parent / "seen_repos.json"
NEW_REPO_DAYS = int(os.environ.get("NEW_REPO_DAYS", "30"))

# GitHub trending sayfasındaki "123 stars today" / "this week" / "this month"
# metnini yakalar; markup değişse bile bu regex satırda gezinerek bulur.
STARS_GAINED_RE = re.compile(r"([\d,]+)\s+stars?\s+(?:today|this week|this month)", re.IGNORECASE)
STARS_GAINED_LABEL = {"daily": "bugün", "weekly": "bu hafta", "monthly": "bu ay"}

# Google Translate rate-limitlediğinde veya engellediğinde, deep_translator
# hata fırlatmadan Google'ın "Error 500" HTML sayfasını çeviriymiş gibi
# döndürebiliyor. Bu imzalar görülürse orijinal metne düşülür.
GOOGLE_ERROR_MARKERS = (
    "Error 500 (Server Error)",
    "That's an error",
    "That's all we know",
)

PERIODS = [
    ("daily", "📅 Günlük Trendler"),
    ("weekly", "🗓️ Haftalık Trendler"),
    ("monthly", "📆 Aylık Trendler"),
]


def fetch_trending(period: str, limit: int = REPO_LIMIT) -> list:
    """GitHub trending sayfasını parse eder."""
    url = f"https://github.com/trending?since={period}"
    resp = requests.get(url, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    repos = []
    for row in soup.select("article.Box-row")[:limit]:
        link = row.select_one("h2 a")
        if not link:
            continue
        full_name = link["href"].strip("/")

        desc_el = row.select_one("p")
        description = desc_el.get_text(strip=True) if desc_el else ""

        star_el = row.select_one('a[href$="/stargazers"]')
        stars = star_el.get_text(strip=True) if star_el else "?"

        lang_el = row.select_one("span[itemprop=programmingLanguage]")
        language = lang_el.get_text(strip=True) if lang_el else "-"

        stars_gained = None
        for span in row.find_all("span"):
            m = STARS_GAINED_RE.search(span.get_text(" ", strip=True))
            if m:
                stars_gained = m.group(1)
                break

        repos.append({
            "full_name": full_name,
            "url": f"https://github.com/{full_name}",
            "description": description,
            "stars": stars,
            "language": language,
            "stars_gained": stars_gained,
            "stars_gained_label": STARS_GAINED_LABEL[period],
        })
    return repos


def fetch_repo_meta(full_name: str) -> dict:
    """GitHub API'den lisans, arşiv durumu, fork/issue sayısı ve oluşturulma
    tarihini tek istekte çeker (repos endpoint'i zaten bunları döndürüyor)."""
    default = {
        "license": "Bilinmiyor",
        "archived": False,
        "forks": None,
        "open_issues": None,
        "created_at": None,
    }
    headers = {"User-Agent": "trending-mail-agent",
               "Accept": "application/vnd.github+json"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    try:
        resp = requests.get(
            f"https://api.github.com/repos/{full_name}",
            headers=headers, timeout=30,
        )
        if resp.status_code != 200:
            return default
        data = resp.json() or {}
    except requests.RequestException:
        return default

    lic = data.get("license")
    license_name = (lic.get("spdx_id") or lic.get("name") or "Bilinmiyor") if lic else "Lisans yok"

    return {
        "license": license_name,
        "archived": bool(data.get("archived")),
        "forks": data.get("forks_count"),
        "open_issues": data.get("open_issues_count"),
        "created_at": data.get("created_at"),
    }


def is_new_repo(created_at: str, today) -> bool:
    """Repo NEW_REPO_DAYS günden gençse True döner."""
    if not created_at:
        return False
    try:
        created_date = datetime.strptime(created_at[:10], "%Y-%m-%d").date()
    except ValueError:
        return False
    return (today - created_date).days <= NEW_REPO_DAYS


def fetch_starred_repos(username: str) -> set:
    """Kullanıcının starladığı repoların tam adlarını (owner/repo, küçük
    harf) döner. Starlar herkese açık olduğu için token gerekmez."""
    if not username:
        return set()
    headers = {"User-Agent": "trending-mail-agent",
               "Accept": "application/vnd.github+json"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"

    starred = set()
    page = 1
    while page <= 20:  # 20 * 100 = 2000 star, güvenlik sınırı
        try:
            resp = requests.get(
                f"https://api.github.com/users/{username}/starred",
                headers=headers,
                params={"per_page": 100, "page": page},
                timeout=30,
            )
        except requests.RequestException:
            break
        if resp.status_code != 200:
            break
        batch = resp.json()
        if not batch:
            break
        starred.update(repo["full_name"].lower() for repo in batch)
        if len(batch) < 100:
            break
        page += 1
    return starred


def load_seen_repos() -> dict:
    """full_name (küçük harf) -> son gösterilme tarihi (YYYY-MM-DD)."""
    if not SEEN_REPOS_FILE.exists():
        return {}
    try:
        with open(SEEN_REPOS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def save_seen_repos(seen: dict) -> None:
    with open(SEEN_REPOS_FILE, "w", encoding="utf-8") as f:
        json.dump(seen, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def prune_seen_repos(seen: dict, today) -> dict:
    """SEEN_REPOS_TTL_DAYS süresi geçmiş kayıtları temizler."""
    pruned = {}
    for name, date_str in seen.items():
        try:
            last_seen = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            continue
        if (today - last_seen).days < SEEN_REPOS_TTL_DAYS:
            pruned[name] = date_str
    return pruned


def translate_tr(text: str) -> str:
    """Açıklamayı Türkçe'ye çevirir; hata olursa veya Google hata sayfası
    dönerse orijinal metni döner."""
    if not text:
        return "Açıklama bulunmuyor."
    if not TRANSLATOR_AVAILABLE:
        return text
    try:
        translated = GoogleTranslator(source="auto", target="tr").translate(text)
    except Exception:
        return text
    if not translated:
        return text
    if any(marker in translated for marker in GOOGLE_ERROR_MARKERS):
        return text
    return translated


def license_badge(license_id: str) -> str:
    if license_id == "MIT":
        return '<span style="background:#dcfce7;color:#166534;padding:2px 8px;border-radius:10px;font-size:12px;font-weight:bold;">✅ MIT Lisansı</span>'
    if license_id == "Lisans yok":
        return '<span style="background:#fee2e2;color:#991b1b;padding:2px 8px;border-radius:10px;font-size:12px;">❌ Lisans yok</span>'
    if license_id in ("Bilinmiyor", "NOASSERTION"):
        return '<span style="background:#f3f4f6;color:#374151;padding:2px 8px;border-radius:10px;font-size:12px;">❔ Lisans belirsiz</span>'
    return f'<span style="background:#dbeafe;color:#1e40af;padding:2px 8px;border-radius:10px;font-size:12px;">📄 {license_id} (MIT değil)</span>'


def archived_badge() -> str:
    return '<span style="background:#fee2e2;color:#991b1b;padding:2px 8px;border-radius:10px;font-size:12px;font-weight:bold;">🗄️ Arşivlenmiş</span>'


def new_repo_badge() -> str:
    return '<span style="background:#ede9fe;color:#5b21b6;padding:2px 8px;border-radius:10px;font-size:12px;">🆕 Yeni repo</span>'


def stats_badge(forks, open_issues) -> str:
    parts = []
    if forks is not None:
        parts.append(f"🍴 {forks}")
    if open_issues is not None:
        parts.append(f"🐛 {open_issues}")
    if not parts:
        return ""
    text = " &nbsp;•&nbsp; ".join(parts)
    return f'<span style="background:#f3f4f6;color:#374151;padding:2px 8px;border-radius:10px;font-size:12px;">{text}</span>'


def stars_gained_badge(stars_gained, label: str) -> str:
    if not stars_gained:
        return ""
    return f'<span style="background:#fff7ed;color:#c2410c;padding:2px 8px;border-radius:10px;font-size:12px;font-weight:bold;">🔥 +{stars_gained} {label}</span>'


def build_html(sections: dict) -> str:
    tr_now = datetime.now(timezone(timedelta(hours=3)))
    date_str = tr_now.strftime("%d.%m.%Y")

    html = f"""
    <html><body style="font-family:Arial,Helvetica,sans-serif;background:#f6f8fa;margin:0;padding:20px;">
    <div style="max-width:680px;margin:auto;">
      <div style="background:#24292f;color:#fff;padding:24px;border-radius:12px 12px 0 0;">
        <h1 style="margin:0;font-size:22px;">🔥 GitHub Trending Raporu</h1>
        <p style="margin:6px 0 0;color:#9ca3af;font-size:14px;">{date_str} — Günlük, haftalık ve aylık popüler repolar</p>
      </div>
      <div style="background:#fff;padding:8px 24px 24px;border-radius:0 0 12px 12px;">
    """

    if not any(sections.values()):
        html += """
        <p style="color:#6b7280;font-size:14px;text-align:center;padding:32px 0;">
          🎉 Bugün gösterecek yeni repo yok — trend olanların hepsi ya starlanmış
          ya da son birkaç günde zaten gösterilmiş.
        </p>
        """

    for title, repos in sections.items():
        if not repos:
            continue
        html += f'<h2 style="font-size:18px;border-bottom:2px solid #e5e7eb;padding-bottom:8px;margin-top:28px;">{title}</h2>'
        for i, repo in enumerate(repos, 1):
            badges = " ".join(filter(None, [
                license_badge(repo['license']),
                archived_badge() if repo.get('archived') else "",
                new_repo_badge() if repo.get('is_new') else "",
                stats_badge(repo.get('forks'), repo.get('open_issues')),
                stars_gained_badge(repo.get('stars_gained'), repo.get('stars_gained_label')),
            ]))
            html += f"""
            <div style="padding:14px 0;border-bottom:1px solid #f0f0f0;">
              <div style="font-size:15px;">
                <b>{i}.</b> <a href="{repo['url']}" style="color:#0969da;text-decoration:none;font-weight:bold;">{repo['full_name']}</a>
                &nbsp;<span style="color:#57606a;font-size:13px;">⭐ {repo['stars']} star &nbsp;•&nbsp; {repo['language']}</span>
              </div>
              <p style="margin:6px 0;color:#374151;font-size:14px;line-height:1.5;">{repo['description_tr']}</p>
              <div style="margin-top:6px;">{badges}</div>
            </div>
            """

    html += """
      <p style="color:#9ca3af;font-size:12px;margin-top:24px;text-align:center;">
        Bu mail GitHub Trending Mail Ajanı tarafından otomatik gönderilmiştir. 🤖
      </p>
      </div></div></body></html>
    """
    return html


def send_mail(html: str, subject: str):
    gmail_user = os.environ["GMAIL_USER"]
    gmail_pass = os.environ["GMAIL_APP_PASSWORD"]
    mail_to = os.environ.get("MAIL_TO") or gmail_user

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_user
    msg["To"] = mail_to
    msg.attach(MIMEText(html, "html", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, gmail_pass)
        server.sendmail(gmail_user, [mail_to], msg.as_string())
    print(f"✅ Mail gönderildi: {mail_to}")


def main():
    print(f"⭐ {GITHUB_USERNAME} kullanıcısının starladığı repolar çekiliyor...")
    starred = fetch_starred_repos(GITHUB_USERNAME)
    print(f"   → {len(starred)} starlı repo bulundu, bunlar rapordan hariç tutulacak.")

    tr_today = datetime.now(timezone(timedelta(hours=3))).date()
    seen_repos = prune_seen_repos(load_seen_repos(), tr_today)
    # Bu çalıştırma boyunca sabit kalan filtre kümesi: aynı repo bugün birden
    # fazla periyotta trend olursa, sadece bu run içinde tekrar görünmesini
    # engellememek için seen_repos'u aşağıda güncelleriz ama filtrelemeyi hep
    # bu anlık kopya (recently_shown) üzerinden yaparız.
    #
    # Not: Bu kural sadece "daily" periyoduna uygulanır. Haftalık/aylık
    # trend listeleri doğası gereği günden güne pek değişmiyor (aynı repo
    # haftalarca "bu hafta/ay trend" olarak kalabilir) — onlara da 5 günlük
    # gizleme uygularsak o bölümler art arda günlerce boş kalabilir.
    recently_shown = set(seen_repos.keys())
    print(f"   → Son {SEEN_REPOS_TTL_DAYS} günde gösterilmiş {len(recently_shown)} repo var, bunlar günlük bölümden hariç tutulacak.")

    sections = {}
    seen_meta = {}           # aynı repo birden fazla periyotta çıkarsa tekrar sorgulama
    seen_translations = {}  # aynı repo birden fazla periyotta çıkarsa tekrar çevirme

    for period, title in PERIODS:
        print(f"⏳ {period} trendleri çekiliyor...")
        candidates = fetch_trending(period)
        if period == "daily":
            repos = [
                r for r in candidates
                if r["full_name"].lower() not in starred
                and r["full_name"].lower() not in recently_shown
            ]
        else:
            repos = [r for r in candidates if r["full_name"].lower() not in starred]
        for repo in repos:
            name = repo["full_name"]
            if name not in seen_meta:
                seen_meta[name] = fetch_repo_meta(name)
                time.sleep(0.3)  # API'ye nazik davran
            meta = seen_meta[name]
            repo["license"] = meta["license"]
            repo["archived"] = meta["archived"]
            repo["forks"] = meta["forks"]
            repo["open_issues"] = meta["open_issues"]
            repo["is_new"] = is_new_repo(meta["created_at"], tr_today)

            if name not in seen_translations:
                seen_translations[name] = translate_tr(repo["description"])
                time.sleep(0.3)  # Google Translate'i rate-limit'e sokmamak için
            repo["description_tr"] = seen_translations[name]

            if period == "daily":
                seen_repos[name.lower()] = tr_today.isoformat()
        sections[title] = repos
        print(f"   → {len(repos)} repo alındı.")

    save_seen_repos(seen_repos)

    subject = f"🔥 GitHub Trending Raporu — {tr_today.strftime('%d.%m.%Y')}"
    html = build_html(sections)

    if "--dry-run" in sys.argv:
        with open("preview.html", "w", encoding="utf-8") as f:
            f.write(html)
        print("📝 Dry-run: mail gönderilmedi, preview.html oluşturuldu.")
    else:
        send_mail(html, subject)


if __name__ == "__main__":
    main()
