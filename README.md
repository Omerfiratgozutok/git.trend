# 🔥 GitHub Trending Mail Ajanı

Her gece Türkiye saatiyle **00:30**'da GitHub'ın günlük trend repolarını sessizce biriktirir; **her pazar 10:00**'da haftanın tüm trend repolarını tek listede (**Bu Haftanın Popüler Repoları**) belirlediğin adrese HTML formatında mail atar. Önceki maillerde gelmiş repolar tekrar gelmez. Repoyu fork'layıp kendi secret'larını eklemen yeterli; sunucu gerekmez, GitHub Actions üzerinde çalışır.

Mailde her repo için şunlar yer alır:

- 🔗 Repo linki
- 🇹🇷 Türkçe'ye çevrilmiş açıklama
- ⭐ Star sayısı
- ✅ MIT lisansı olup olmadığı (MIT değilse hangi lisans olduğu)

## Kurulum

### 1. Gmail uygulama şifresi oluştur

Normal Gmail şifresi SMTP'de çalışmaz; "uygulama şifresi" gerekir.

1. Google hesabında **2 Adımlı Doğrulama**'yı aç: https://myaccount.google.com/security
2. https://myaccount.google.com/apppasswords adresine git
3. Yeni bir uygulama şifresi oluştur (ör. "trending-agent")
4. Çıkan 16 haneli şifreyi kopyala

### 2. Repoyu fork'la

Sağ üstteki **Fork** ile repoyu kendi hesabına kopyala. Fork'ta **Actions** sekmesine girip workflow'ları etkinleştir (fork'larda varsayılan olarak kapalıdır).

İstersen `weekly_pool.json` (haftalık havuz) ve `sent_repos.json` (gönderilmiş repolar) içeriğini `{}` yaparak sıfırdan başlayabilirsin.

### 3. Secrets ekle

Repo sayfasında: **Settings → Secrets and variables → Actions → New repository secret**

| Secret adı | Değer |
|---|---|
| `GMAIL_USER` | Gönderen Gmail adresi |
| `GMAIL_APP_PASSWORD` | 16 haneli uygulama şifresi |
| `MAIL_TO` | (Opsiyonel) Raporun gideceği adres. Boşsa `GMAIL_USER` adresine gider |

> `GITHUB_TOKEN` otomatik sağlanır, ayrıca eklemene gerek yok. Starladığın repolar rapordan otomatik hariç tutulur; kullanıcı adı repo sahibinden alınır.

### 4. Test et

Repo sayfasında **Actions → GitHub Trending Mail Ajanı → Run workflow** ile elle tetikleyebilirsin: `mode` = `send` maili hemen gönderir, `collect` sadece havuza ekler. Sonrasında her gece 00:30'da toplar, her pazar 10:00'da (TR saati) mail atar.

## Yerel test (mail göndermeden)

```bash
pip install -r requirements.txt
python trending_agent.py collect         # günlük trendleri havuza ekler
python trending_agent.py send --dry-run  # preview.html oluşturur, mail atmaz
```

## Ayarlar

- Trend sayfasından kaç repo alınacağını değiştirmek için workflow'a `REPO_LIMIT` ortam değişkeni ekle (varsayılan: 25, sayfanın tamamı).
- Saat değiştirmek için `trending-mail.yml` içindeki cron'u düzenle. GitHub Actions **UTC** kullanır; TR saati = UTC+3 (örn. 00:30 TR → `30 21 * * *`, pazar 10:00 TR → `0 7 * * 0`). Pazar cron'unu değiştirirsen workflow'daki `MODE` satırını da güncelle.

## Not

GitHub Actions'ın cron tetikleyicisi bazen birkaç dakika gecikebilir; bu GitHub'ın bilinen bir davranışıdır.
