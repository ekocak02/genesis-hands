# Yerel grafik odalar

Her oda ayrı Xvfb ekranı, TWM, uygulama profili, VTE terminali, X11 panosu ve geçici görev diziniyle başlar. Aynı Linux ana makinesi üzerinde iki oda birlikte çalışabilir. Yerel örnekte A bir GTK metin editörü, B yalnız gömülü yerel taslağı açan bir WebKitGTK görünümüdür. VM karşılaştırması için iki oda da GTK editörü olarak açılabilir.

## Gereken çalışma ortamı

Linux, kullanıcı namespace’i desteği, bubblewrap, güvenilir çağıranın seçtiği yerel Xvfb ve TWM ikilileri ve sistemin Python 3 GTK3, GdkX11, VTE ve WebKitGTK 4.1 bağları gerekir. Yerel kabulde Xvfb 21.1.12, TWM 1.0.10, bubblewrap 0.9.0 ve WebKitGTK 2.52.6 kullanıldı. Ürün ikilileri kendiliğinden kurmaz. Ubuntu paketleri ayrı laboratuvar dizininde SHA-256 ile doğrulanıp açıldı. [Xvfb](https://manpages.debian.org/bookworm/xvfb/Xvfb.1.en.html) · [bubblewrap](https://github.com/containers/bubblewrap) · [WebKitGTK 4.1](https://webkitgtk.org/reference/webkit2gtk/stable/)

## İki odayı aç

Önceden hazırlanmış yerel ikili yollarını ve sahip olduğun bir kanıt dizinini kullan.

```sh
python3 -IB examples/rooms_demo.py \
  --xvfb /absolute/runtime/usr/bin/Xvfb \
  --wm /absolute/runtime/usr/bin/twm \
  --directory /absolute/local-room-output --viewer
```

Terminalde yazan yerel adresi tarayıcıda aç. İlk görünüm izleme kipindedir. **Devral** düğmesi seçili odanın insan kontrolünü açar. Ekrana tıklayıp metin konumunu seç, klavyeyi kullan veya **Odaya yaz** alanından Türkçe metni aktar. **Kaydet** odanın yapılandırılmış kısayolunu çalıştırır ve kaydedilen metin yeniden okunur. **Geri ver** sonrasında ajan yeni gözleme göre ilerler. Sekme kapanırsa veya kalp atışı kesilirse ilgili oda askıya alınır. İzin anahtarı tek çalışma süresince geçerlidir ve yerel adresteki parça olarak taşınır.

Aynı komutu `--viewer` olmadan çalıştırırsan komutları terminalden verebilirsin. `show a` ve `show b` odaların PNG görüntüsünü ilgili kanıt dizinine yazar. `take a`, `show a`, `human a Türkçe ek`, `show a`, `save a`, `release a` örnek bir insan devri. `--demo` sabit sentetik akışı çalıştırır. Örnek ilk açılışta yalnız eksik oda tercihlerini oluşturur.

Terminalde `terminal a list`, `terminal a show draft`, `terminal a count saved` ve `terminal a status` işlemleri kullanılabilir. Bunlar gerçek PTY’deki sabit işlem ailesidir. `draft` ve `saved`, odanın kendi çalışma alanındaki iki metin adıdır. Kullanıcıdan gelen serbest kabuk komutu çalıştırılmaz.

## Yetki ve kapsam

`Rooms` oturum sahipliği güvenilir çağırana aittir ve aynı Python sürecinde kullanıcı kimlik doğrulaması sağlamaz. `room.viewer.observe()` bir PNG ve metin durumunu okur. Ajan ve insan tutamaçları ayrı yetkilidir. Devir, kaydetme, pano ve belge değişimi gözlem neslini ilerletir. Önceki nesille yeni giriş reddedilir. Kontrol geri verilene kadar ajan girişi askıdadır. Bir odanın devri diğer odanın tutamaçlarını etkilemez.

Bu sağlayıcı ana makinenin çekirdeğini paylaşır. Oda başına özel Xauthority, ayrı PID, mount, user, IPC ve ağ namespace’i kullanılır. Odaya yalnız kurulu sistem araçları salt okunur, güvenilir ikililer ve kendi görev dizini bağlanır. Ana oturumun ekranı, panosu, tarayıcı profili ve oturum soketleri paylaşılmaz. Tarayıcı görünümü sabit HTML ile ağsız çalışır. Dış bubblewrap sınırı çalışırken WebKit’in iç sandbox’ı, iç içe kullanıcı namespace’i kapalı olduğu için devre dışıdır. Bu kurulum sabit uygulamalar ve izinli yerel iş yükü içindir.

Görüntüleyici yalnız 127.0.0.1’de dinler. Ekran istekleri oturum anahtarı, giriş istekleri ayrıca doğru Host ve Origin ile kontrol edilir. Ajan tutamacına yerel X soketi veya bu anahtar verilmemelidir. Görüntüleyiciyi dış ağa yönlendirme kapsam dışındadır.

Taslak ekleme çağrıları adım başına 128 yazdırılabilir karakter ve oda başına 4096 karakter kabul eder. Türkçe giriş oda içindeki geçici X panosu üzerinden gerçek klavye yapıştırması kullanır. Odanın önceki pano içeriği döndürülür. Kapatıldığında geçici taslaklar, uygulama profili ve ekran süreçleri temizlenir. Yalnız terminal etiketi, düzen, vurgu rengi ve kaydetme kısayolu kalıcı oda profilindedir. Odanın tekrar açılması bu tercihleri yükler ve boş görev alanı oluşturur.
