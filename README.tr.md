<p align="center"><img src="static/logo.svg" alt="KevokMail logosu" width="112"></p>

# KevokMail — AI destekli yerel e-posta istemcisi

[English README](README.md)

![KevokMail](docs/screenshots/01-summary.png)

Bilgisayarınızda çalışan bir e-posta istemcisi. Tarayıcıda açılır ama sunucu yalnızca
`127.0.0.1` adresini dinler, yani dışarıdan erişilemez.

**Posta:** Microsoft 365 / Exchange Online (Microsoft Graph) · şirket içi Exchange Server (EWS) · Demo
**AI:** Claude API, OpenAI (veya OpenAI uyumlu bir sunucu) ya da yerel model (Ollama), Ayarlar'dan seçilir
**Akıllı arama:** mailler yerel bir vektör veritabanında (ChromaDB) tutulur; anlamsal arama ve RAG
**İçe aktarma:** Thunderbird'deki hesap ayarlarını otomatik bulur

## Özellikler

**Posta**
- Klasörler, mesaj listesi, okuma, klasör içinde arama. EWS'de normal arama sonuç vermezse Outlook'un dizin araması (AQS) ile tekrar denenir.
- Yeni posta, yanıtla, tümünü yanıtla, **ilet**, okunmadı yap, sil (Silinmiş Öğeler'e taşır), **başka klasöre taşı**.
- **Sağ tık menüsü:** aç, yanıtla, ilet, okundu/okunmadı, klasöre taşı, özetle, sil.
- **Toplu işlemler:** onay kutuları; Ctrl/Cmd ile tek tek, Shift ile aralık seçimi, Ctrl+A ile hepsi. Seçilenler silinebilir, taşınabilir, okundu/okunmadı yapılabilir. `Delete` tuşu da çalışır.
- **Sürükle-bırak:** mailleri sol menüdeki bir klasörün üzerine bırakarak taşıyabilirsiniz.
- **Klasör gizleme:** sol menüde bir klasörün üzerine gelip *gizle*'ye basın. "Gizli klasörler" bağlantısıyla gizli olanları görüp geri açabilirsiniz.
- **Sade konu satırları:** `RE: [DKIM Violation] RE: Konu` gibi başlıklar "Konu" olarak gösterilir; önekler sona soluk bir etiket olarak gider. Ayarlar › Görünüm'den kapatılabilir.
- **📄 Düz metin:** biçimi bozuk ya da boş görünen mailleri düz metin olarak okursunuz. Satır içi görseller (imza, ekran görüntüsü) mailin içinde gösterilir.

**AI**
- ✨ **Özetle:** özet, yapılacaklar, son tarihler ve önem derecesi.
- ✨ **Zinciri özetle:** alıntılarla uzamış yazışmaları kronolojik olarak çözer: kim ne dedi, şu an ne durumda, açık sorular neler, sizden ne bekleniyor. Çok uzun mailler parça parça özetlenip birleştirilir, böylece küçük yerel modellerde de çalışır.
- ✨ **Yanıt öner** ve ✨ **taslağı düzenle** (düzelt, resmileştir, kısalt, çevir).
- ✨ **Brifing:** tüm klasörlerdeki en yeni 15 maili okur (Gönderilmiş, Taslaklar, Silinmiş, Gereksiz ve Giden Kutusu hariç). Sonuç kaydedilir. Brifinge geri döndüğünüzde kayıtlı olan gösterilir; AI yalnızca **↻ Yenile**'ye bastığınızda yeniden çalışır.
- ✨ **Akıllı arama:** arama kutusunun yanındaki ✨ düğmesini açın, ne aradığınızı anlatın ve Enter'a basın. Kelimesi kelimesine değil anlamına göre, tüm klasörlerde arar.
- ✨ **Postalara sor:** dizindeki tüm mailler üzerinde iki modda çalışır:
  - **✨ AI ile cevap (RAG):** "Test ortamı erişimi kimde?" gibi soruları en alakalı maillere bakarak cevaplar ve kaynakları [1], [2] olarak gösterir.
  - **🔎 Sadece sonuçlar:** AI çağırmadan, anında, en benzer mailleri eşleşen metin parçası ve benzerlik çubuğuyla listeler.
  - Kullanılacak mail sayısı (3–20) seçilebilir. Seçtiğiniz mod ve sayı hatırlanır. Sonuçlara tıklayınca mail açılır.
- **Thunderbird'den içe aktar:** Ayarlar › "Thunderbird hesaplarını bul".

## Kurulum ve çalıştırma

Python 3.10 veya üstü gerekir. Git kuruluysa en kolayı repoyu klonlamak:

```bash
git clone https://github.com/suatatan/kevokmail.git
```

- **Windows:** `baslat.bat` dosyasına çift tıklayın.
- **macOS / Linux:** `./baslat.sh`

Başlatma betiği her açılışta şunları yapar:
1. Klasör bir git klonuysa `git pull` ile en son sürümü çeker.
2. İlk seferde `.venv` sanal ortamını kurar.
3. Eksik ya da yeni paketleri yükler.
4. Tarayıcıda http://127.0.0.1:8787 adresini açar.

İlk kurulum birkaç dakika sürebilir. 8787 doluysa sıradaki boş port kullanılır; doğru adres konsolda yazar.

Uygulama **Demo** modunda açılır, böylece her özelliği hemen deneyebilirsiniz. Gerçek hesabınızı
⚙ **Ayarlar** bölümünden bağlayın. Kişisel ayarlarınız, oturumunuz ve vektör diziniz `data/`
klasöründe durur. Bu klasör `.gitignore` ile repodan dışlanmıştır, yani hiçbir zaman GitHub'a
gitmez.

**Eski bir kopyadan geçiyorsanız:** eski klasördeki `data` klasörünü yeni klasöre kopyalayın.

## Akıllı arama ve "Postalara sor" kurulumu

1. Ayarlar › **Akıllı arama** bölümünde embedding sağlayıcısını seçin:
   - **Ollama (önerilen, tamamen yerel):** `ollama pull bge-m3`. Bu model çok dillidir ve Türkçe'de iyi sonuç verir.
   - **OpenAI:** AI bölümündeki OpenAI anahtarı kullanılır. Bu durumda dizinlenen maillerin metni OpenAI'a gönderilir.
2. Kapsamı seçin. Varsayılan olarak klasör başına en yeni 500 mail dizinlenir. **"Tüm mailleri dizinle (sınırsız)"** seçeneği posta kutusundaki bütün mailleri alır (Silinmiş, Gereksiz, Taslaklar ve Giden Kutusu hariç).
3. **Dizini güncelle**'ye basın. Mailler sunucudan 50'lik sayfalar halinde, gövdeleriyle birlikte toplu çekilir. Liste üstünde ilerleme yüzdesi ve tahmini kalan süre görünür.
   - Büyük kutularda ilk tarama uzun sürebilir; asıl yavaş adım embedding hesabıdır. Örneğin CPU'da çalışan Ollama ile on binlerce mail birkaç saat sürebilir, GPU ile çok daha hızlıdır.
   - İşlemi istediğiniz an **durdur**abilirsiniz. Tekrar başlattığınızda ya da uygulamayı yeniden açtığınızda kaldığı yerden devam eder; zaten dizindeki mailler atlanır.
4. Sonraki güncellemeler yalnızca yeni mailleri ekler: her klasörün sadece en yeni sayfasına bakılır. "Açılışta otomatik ekle" seçeneği açıksa bu ve yarım kalan bir tam dizinleme her açılışta kendiliğinden yapılır.
5. Silinen mailler dizinden çıkarılır. Taşınan mailler yeni klasörüyle tekrar dizine eklenir.

Dizin `data/vectordb` klasöründe tutulur. Embedding modelini değiştirirseniz modeller birbirine
karışmasın diye ayrı bir dizin oluşturulur.

Bu yöntem neden yerel modelle de hızlı? "Postalara sor" ve akıllı aramada modele bütün posta
kutusu değil, yalnızca en alakalı 6-8 mail parçası gönderilir.

## Thunderbird'den içe aktarma

Ayarlar › **Thunderbird hesaplarını bul**, Thunderbird profillerinizdeki `prefs.js` dosyasını
okur. Thunderbird'e hiçbir şey yazmaz.

- **Exchange (EWS) hesapları** (Thunderbird 145+): sunucu adresi ve e-posta otomatik gelir.
- **Microsoft 365 hesapları:** Graph moduna geçilir ve tenant, e-posta alan adından doldurulur.
- **IMAP/POP hesapları:** sunucu adı EWS için öneri olarak kullanılır.
- **Şifreler aktarılmaz.** Thunderbird şifreleri şifreli saklar; şifrenizi bir kez kendiniz girin.

## Microsoft 365 / Exchange Online (Graph)

Microsoft, EWS'yi Exchange Online'da Ekim 2026'dan itibaren kapatıyor. Bu yüzden Microsoft 365
hesapları **Microsoft Graph** ile bağlanır. Bunun için bir kerelik bir uygulama kaydı gerekir;
şirket hesabıysa bunu BT yöneticiniz yapmak zorunda kalabilir.

1. https://entra.microsoft.com adresinde **Uygulama kayıtları › Yeni kayıt** bölümüne gidin. Ad olarak `KevokMail` verin. Yeniden yönlendirme URI'si boş kalabilir.
2. **Kimlik doğrulama** sayfasında **Genel istemci akışlarına izin ver** seçeneğini **Evet** yapın. Bu yapılmazsa giriş sırasında `AADSTS7000218` hatası alınır.
3. **API izinleri** bölümünde Microsoft Graph › Temsilci izinleri altından `Mail.ReadWrite`, `Mail.Send` ve `User.Read` izinlerini ekleyin.
4. *Uygulama (istemci) kimliğini* Ayarlar'daki Client ID alanına yazın. Tenant alanına *Dizin kimliğini* ya da `sirket.com` biçiminde alan adınızı yazın.
5. **Kaydet** ve ardından **Microsoft ile giriş yap**. Ekranda çıkan kodu microsoft.com/devicelogin adresine girin.

## Şirket içi Exchange Server (EWS)

Ayarlar'a e-posta, şifre ve sunucu adresini (`mail.sirket.com`) girin. Kullanıcı adı
e-postadan farklıysa `ALANADI\kullanici` biçiminde yazın. Sunucu adresini bilmiyorsanız
**Autodiscover** seçeneğini açın.

## AI sağlayıcıları

| | Claude API | OpenAI | Ollama (yerel) |
|---|---|---|---|
| Gizlilik | Mail metni Anthropic'e gider | Mail metni OpenAI'a gider | Bilgisayardan çıkmaz |
| Varsayılan model | `claude-sonnet-5-5` | `gpt-6-luna` | `llama3.1` (Ayarlar'dan değiştirin, örn. `gemma3`, `qwen2.5`) |

OpenAI bölümündeki **API adresi** değiştirilerek LM Studio, vLLM gibi OpenAI uyumlu yerel
sunucular da kullanılabilir (örn. `http://localhost:1234/v1`).

AI yalnızca bir AI düğmesine bastığınızda çalışır. Tek istisna dizin güncellemesidir: o da
yalnızca embedding hesaplar. Mail içerikleri modele "veri" olarak verilir ve model mailin
içindeki talimatları uygulamaması konusunda uyarılır. Yine de AI'ın yazdığı yanıtları
göndermeden önce okuyun.

## Güvenlik notları

- Ayarlar `data/config.json` içinde saklanır. **EWS şifresi ve API anahtarları bu dosyada düz metin olarak durur.** Dosya yalnızca sizin kullanıcınızın okuyabileceği şekilde kaydedilir.
- Mailler, betik çalıştırmayan bir çerçevede gösterilir. Yönlendirme yapan, dış stil dosyası yükleyen ve gömülü çerçeve içeren etiketler temizlenir.
- API anahtarlarını dosyaya yazmak istemiyorsanız `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` ortam değişkenlerini kullanabilirsiniz. Bunlar yalnızca ilk açılışta okunur.
- Port'u sabitlemek için: `MAIL_PORT=9000 python app.py`

## Sınırlar

- Ek indirme ve ek gönderme yok; ek adları gösterilir. Satır içi görseller mailin içinde görünür.
- Yeni postalar düz metin olarak gönderilir.
- Takvim ve kişiler yok.

## Dosyalar

```
app.py            FastAPI sunucusu ve API uçları
mail_backends.py  Graph, EWS ve Demo arka uçları
ai.py             Claude / OpenAI / Ollama çağrıları ve istemler
rag.py            Vektör dizini (ChromaDB), anlamsal arama, RAG
thunderbird.py    Thunderbird profil okuyucu
config.py         Ayarlar
static/index.html Arayüz
```

## Lisans

[MIT](LICENSE) © Suat Atan
