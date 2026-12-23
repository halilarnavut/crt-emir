# CRT v4 otomatik işlem botu (Binance USDⓈ-M)

Uygulama ve Excel ile aynı v4 kurallarını uygular:
- Günlük tarama 00:00 UTC'de (03:00 TR) yapılır.
- 15:00 ile 03:00 TR arasında saatlik 1h onay aranır.
- Giriş piyasa emriyle yapılır.
- Stop ve 2R hedef borsada koşullu emir olarak durur, bot kapansa bile pozisyon korunur.
- Zaman aşımı 7 gündür.

Güvenlik frenleri:
- Günde en fazla 3 işlem açılır, aynı anda en fazla 6 pozisyon tutulur.
- Günlük zarar limiti %2'dir.
- Kaldıraç üst sınırı vardır ve stop likidasyondan önce kalacak şekilde kaldıraç otomatik düşürülür.
- Acil dur komutu vardır.

Modlar sırayla kullanılır:
1. `kagit`: sahte para, anahtar gerekmez.
2. `demo`: Binance demo hesabı.
3. `gercek`: yalnızca `gercek_onay = EVET` yazılınca çalışır.

Önce en az 2–4 hafta kağıt ya da demo modunda çalıştır.

## Kurulum: iPhone'dan yönetilen küçük sunucu

Bilgisayar gerekmez. Her adım Safari ve bir SSH uygulamasıyla telefondan yapılır.

1. **Sunucu kirala.**
   - Avrupa'da bir bulut sağlayıcısında (ör. Hetzner Cloud) en küçük sunucuyu aç: Ubuntu 24.04, konum Almanya ya da Finlandiya. Aylık yaklaşık 4–5 euro tutar.
   - ABD konumu seçme, çünkü Binance ABD IP'lerini engeller.
   - Sunucunun **IP adresini** ve **root şifresini** not et.
2. **SSH uygulaması kur.** App Store'dan *Termius*'u (ücretsiz) indir. Yeni Host ekle: adres = sunucu IP'si, kullanıcı = root, şifre = root şifresi. Bağlan.
3. **Botu indir ve kur.** Aşağıdaki iki satırı Termius'a yapıştır:
   ```
   git clone https://github.com/halilarnavut/crt-emir.git
   bash crt-emir/bot/kur.sh
   ```
4. **Ayarları yap.**
   - `nano crt-emir/bot/config.ini` ile dosyayı aç ve ilk turda `mod = kagit` olarak bırak.
   - Kaydetmek için Ctrl+O ve Enter, çıkmak için Ctrl+X.
5. **Botu başlat.**
   ```
   sudo systemctl enable --now crt-bot
   ```
   - Bot artık sunucu yeniden başlasa bile kendiliğinden çalışır.
   - Durumu görmek için: `crt-emir/bot/.venv/bin/python crt-emir/bot/crt_bot.py --durum`
6. **Telegram bildirimi (isteğe bağlı).**
   - Telegram'da @BotFather'a `/newbot` yaz ve verdiği token'ı al.
   - Kendi botuna bir mesaj at.
   - Sonra `https://api.telegram.org/bot<TOKEN>/getUpdates` adresini Safari'de aç. Oradaki `chat.id` değerini al.
   - İkisini de config.ini içinde `[telegram]` bölümüne yaz.

## Demo ve gerçek moda geçiş

1. **API anahtarı oluştur.**
   - Demo için anahtarı demo.binance.com üzerinden, gerçek mod için de mümkünse yalnızca bu iş için açtığın bir **alt hesapta** oluştur.
   - İzinlerde sadece **Enable Futures** açık olsun. **Para çekme (Withdrawals) asla açık olmasın.**
   - **IP kısıtlamasına** sunucunun IP adresini yaz.
2. **Vadeli hesabı ayarla.** Binance vadeli ayarlarında pozisyon modu **One-way** (tek yönlü) olmalı.
3. **Anahtarı config.ini'ye yaz.**
   - Anahtarı ve secret'ı **sadece** config.ini içine yaz. Hiçbir sohbete, e-postaya ya da GitHub'a yazma.
   - Ardından `mod = demo` yap (gerçek mod için `mod = gercek` ve `gercek_onay = EVET`).
4. **Botu yeniden başlat:** `sudo systemctl restart crt-bot`

## Günlük kullanım

| İş | Komut |
|---|---|
| Durum ve sonuçlar | `crt-emir/bot/.venv/bin/python crt-emir/bot/crt_bot.py --durum` |
| ACİL DUR (tüm bot pozisyonlarını kapat, yeni işlem açma) | `crt-emir/bot/.venv/bin/python crt-emir/bot/crt_bot.py --kapat` |
| Acil durdan sonra devam | `crt-emir/bot/.venv/bin/python crt-emir/bot/crt_bot.py --devam` |
| Botu tamamen durdur | `sudo systemctl stop crt-bot` |
| Kayıtlar | `tail -50 crt-emir/bot/bot.log` |
| Güncelleme | `cd crt-emir && git pull && sudo systemctl restart crt-bot` |

## Bilinen sınırlar

- Backtest geçmiş veriye dayanır ve geleceği garanti etmez. Funding ücreti ve kayma (slippage) backtestte yoktu.
- Bot yalnızca kendi açtığı pozisyonları yönetir. Aynı alt hesapta elle işlem yapma.
- Hesaptaki USDT bakiyesi risk hesabının temelidir. Alt hesapta yalnızca kaybetmeyi göze aldığın parayı tut.
- OKX ve Bybit desteği henüz yok, Binance ile sorunsuz çalıştıktan sonra eklenecek.
