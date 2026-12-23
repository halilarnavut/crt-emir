# CRT v4 otomatik işlem botu (Binance USDⓈ-M)

Uygulama ve Excel ile aynı v4 kurallarını uygular: günlük tarama (00:00 UTC), 15:00–03:00 TR arasında
saatlik 1h onay, piyasa emriyle giriş, stop ve 2R hedef borsada koşullu emir olarak durur, 7 gün zaman aşımı.

Güvenlik: günde en fazla 3 işlem, günlük zarar limiti, kaldıraç üst sınırı, acil dur (`python crt_bot.py --kapat`).
Anahtarlar yalnızca `config.ini` içinde durur; bu dosya GitHub'a yüklenmez.

Modlar: `kagit` (sahte para, anahtarsız) → `demo` (Binance demo hesabı) → `gercek`.
Önce en az 2–4 hafta kağıt/demo modunda çalıştır.

Kurulum kılavuzu: hazırlanıyor.
