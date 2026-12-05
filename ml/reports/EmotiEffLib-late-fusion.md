# EmotiEffLib ve A22 late fusion

Sabit A22 seed 42 tahminleri, aynı 1.017 doğrulama yüzünde EmotiEffLib inverse-sqrt seed 42, 123 ve 2026 ile eşleştirildi. Üç yüz checkpoint’inin özeti ve doğrulama kimlikleri doğrulandı. Ortak sınıf sırası anger, shame, joy, disgust, sadness, surprise, fear. Yüz kullanılamayan 1.089 örnekte yöntemlerin tamamı A22 tahminini aynen korudu.

İki skor yönteminde EmotiEffLib logitlerine softmax uygulandı ve A22 olasılıklarıyla sırasıyla %50 ve %75 yüz ağırlığıyla ortalandı. Sıra yönteminde iki modelin ters sıra değerleri eşit ağırlıkla toplandı. Eşitlikte yüz sırası kullanıldı. Her yöntem en fazla iki skor sırasını değerlendirdi. Ağırlık taraması ve doğrulama verisi üzerinde kalibrasyon uydurması yapılmadı.

EmotiEffLib içeren satırlar üç seed’in ortalaması ± örneklem standart sapmasıdır. Aynı örnekler üç kez değerlendirildiği için seed sapması bağımsız veri belirsizliğini ölçmez.

## Aynı 1.017 yüz

| Yöntem | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Macro Top-2 Recall |
| --- | ---: | ---: | ---: | ---: |
| A22 | 0,2099 | 0,2124 | 0,8869 | 0,3530 |
| EmotiEffLib inverse-sqrt | 0,2587 ± 0,0047 | 0,2782 ± 0,0042 | 0,8771 ± 0,0094 | 0,4455 ± 0,0069 |
| %50 yüz / %50 kişi | 0,2578 ± 0,0026 | 0,2371 ± 0,0068 | 0,9138 ± 0,0006 | 0,4011 ± 0,0066 |
| %75 yüz / %25 kişi | 0,2744 ± 0,0111 | 0,2652 ± 0,0059 | 0,9145 ± 0,0017 | 0,4396 ± 0,0104 |
| Ters sıra toplamı | 0,2585 ± 0,0113 | 0,2480 ± 0,0107 | 0,9092 ± 0,0032 | 0,4360 ± 0,0127 |

### Sınıf bazında F1 ve Top-2 Recall

Hücreler sırasıyla F1 ve Top-2 Recall değerlerini gösterir.

| Sınıf | Örnek | A22 | EmotiEffLib | %50 yüz | %75 yüz | Ters sıra |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Öfke | 12 | 0,2353 / 0,1667 | 0,2669 ± 0,0645 / 0,4722 ± 0,0481 | 0,2730 ± 0,0110 / 0,3333 ± 0,0000 | 0,2833 ± 0,0289 / 0,5000 ± 0,0000 | 0,1807 ± 0,0552 / 0,4167 ± 0,0000 |
| Utanç | 15 | 0,0000 / 0,0667 | 0,0000 ± 0,0000 / 0,1111 ± 0,0385 | 0,0000 ± 0,0000 / 0,0000 ± 0,0000 | 0,0000 ± 0,0000 / 0,0889 ± 0,0385 | 0,0000 ± 0,0000 / 0,0889 ± 0,0385 |
| Neşe | 891 | 0,8862 / 0,9719 | 0,9122 ± 0,0049 / 0,9454 ± 0,0091 | 0,9340 ± 0,0006 / 0,9948 ± 0,0013 | 0,9355 ± 0,0004 / 0,9899 ± 0,0011 | 0,9275 ± 0,0034 / 0,9847 ± 0,0017 |
| Tiksinti | 26 | 0,1250 / 0,5000 | 0,2760 ± 0,0293 / 0,3846 ± 0,0666 | 0,2001 ± 0,0050 / 0,4359 ± 0,0222 | 0,2266 ± 0,0523 / 0,3974 ± 0,0444 | 0,3097 ± 0,0478 / 0,4615 ± 0,0385 |
| Üzüntü | 34 | 0,1687 / 0,3529 | 0,2903 ± 0,0150 / 0,6176 ± 0,0294 | 0,3142 ± 0,0029 / 0,5196 ± 0,0170 | 0,3604 ± 0,0133 / 0,6275 ± 0,0449 | 0,2831 ± 0,0046 / 0,5392 ± 0,0340 |
| Şaşkınlık | 18 | 0,0000 / 0,2222 | 0,0365 ± 0,0070 / 0,3333 ± 0,0556 | 0,0000 ± 0,0000 / 0,3333 ± 0,0556 | 0,0630 ± 0,0068 / 0,3148 ± 0,0849 | 0,0444 ± 0,0075 / 0,3704 ± 0,0849 |
| Korku | 21 | 0,0541 / 0,1905 | 0,0290 ± 0,0502 / 0,2540 ± 0,0727 | 0,0833 ± 0,0000 / 0,1905 ± 0,0825 | 0,0523 ± 0,0453 / 0,1587 ± 0,1100 | 0,0639 ± 0,0595 / 0,1905 ± 0,0825 |

### Seed bazında sonuçlar

| Seed | Yöntem | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Macro Top-2 Recall |
| ---: | --- | ---: | ---: | ---: | ---: |
| 42 | EmotiEffLib inverse-sqrt | 0,2541 | 0,2789 | 0,8682 | 0,4396 |
| 42 | %50 yüz / %50 kişi | 0,2608 | 0,2449 | 0,9145 | 0,4022 |
| 42 | %75 yüz / %25 kişi | 0,2630 | 0,2585 | 0,9135 | 0,4420 |
| 42 | Ters sıra toplamı | 0,2634 | 0,2544 | 0,9056 | 0,4219 |
| 123 | EmotiEffLib inverse-sqrt | 0,2585 | 0,2737 | 0,8761 | 0,4437 |
| 123 | %50 yüz / %50 kişi | 0,2559 | 0,2330 | 0,9135 | 0,3939 |
| 123 | %75 yüz / %25 kişi | 0,2850 | 0,2696 | 0,9135 | 0,4282 |
| 123 | Ters sıra toplamı | 0,2456 | 0,2357 | 0,9105 | 0,4464 |
| 2026 | EmotiEffLib inverse-sqrt | 0,2635 | 0,2821 | 0,8869 | 0,4530 |
| 2026 | %50 yüz / %50 kişi | 0,2567 | 0,2333 | 0,9135 | 0,4070 |
| 2026 | %75 yüz / %25 kişi | 0,2753 | 0,2674 | 0,9164 | 0,4486 |
| 2026 | Ters sıra toplamı | 0,2664 | 0,2538 | 0,9115 | 0,4396 |

## Tam doğrulama · 2.106 örnek

| Yöntem | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Macro Top-2 Recall |
| --- | ---: | ---: | ---: | ---: |
| A22 | 0,1927 | 0,2052 | 0,8808 | 0,3624 |
| EmotiEffLib inverse-sqrt | 0,2183 ± 0,0034 | 0,2424 ± 0,0024 | 0,8761 ± 0,0045 | 0,4127 ± 0,0048 |
| %50 yüz / %50 kişi | 0,2120 ± 0,0031 | 0,2178 ± 0,0043 | 0,8938 ± 0,0003 | 0,3899 ± 0,0034 |
| %75 yüz / %25 kişi | 0,2214 ± 0,0045 | 0,2334 ± 0,0037 | 0,8941 ± 0,0008 | 0,4111 ± 0,0052 |
| Ters sıra toplamı | 0,2110 ± 0,0066 | 0,2234 ± 0,0066 | 0,8916 ± 0,0015 | 0,4075 ± 0,0062 |

### Sınıf bazında F1 ve Top-2 Recall

Hücreler sırasıyla F1 ve Top-2 Recall değerlerini gösterir.

| Sınıf | Örnek | A22 | EmotiEffLib | %50 yüz | %75 yüz | Ters sıra |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Öfke | 19 | 0,1379 / 0,1053 | 0,1891 ± 0,0340 / 0,2982 ± 0,0304 | 0,1594 ± 0,0194 / 0,2105 ± 0,0000 | 0,1806 ± 0,0120 / 0,3158 ± 0,0000 | 0,1090 ± 0,0341 / 0,2632 ± 0,0000 |
| Utanç | 40 | 0,0000 / 0,0500 | 0,0000 ± 0,0000 / 0,0667 ± 0,0144 | 0,0000 ± 0,0000 / 0,0250 ± 0,0000 | 0,0000 ± 0,0000 / 0,0583 ± 0,0144 | 0,0000 ± 0,0000 / 0,0583 ± 0,0144 |
| Neşe | 1858 | 0,8772 / 0,9591 | 0,8898 ± 0,0025 / 0,9464 ± 0,0044 | 0,9012 ± 0,0003 / 0,9700 ± 0,0006 | 0,9018 ± 0,0002 / 0,9677 ± 0,0005 | 0,8977 ± 0,0018 / 0,9652 ± 0,0008 |
| Tiksinti | 43 | 0,0972 / 0,4651 | 0,1429 ± 0,0110 / 0,3953 ± 0,0403 | 0,1154 ± 0,0011 / 0,4264 ± 0,0134 | 0,1240 ± 0,0208 / 0,4031 ± 0,0269 | 0,1619 ± 0,0203 / 0,4419 ± 0,0233 |
| Üzüntü | 62 | 0,1714 / 0,4516 | 0,2342 ± 0,0085 / 0,5968 ± 0,0161 | 0,2313 ± 0,0009 / 0,5430 ± 0,0093 | 0,2570 ± 0,0060 / 0,6022 ± 0,0246 | 0,2213 ± 0,0016 / 0,5538 ± 0,0186 |
| Şaşkınlık | 41 | 0,0185 / 0,3659 | 0,0332 ± 0,0031 / 0,4146 ± 0,0244 | 0,0222 ± 0,0002 / 0,4146 ± 0,0244 | 0,0413 ± 0,0015 / 0,4065 ± 0,0373 | 0,0362 ± 0,0027 / 0,4309 ± 0,0373 |
| Korku | 43 | 0,0465 / 0,1395 | 0,0388 ± 0,0212 / 0,1705 ± 0,0355 | 0,0548 ± 0,0000 / 0,1395 ± 0,0403 | 0,0452 ± 0,0147 / 0,1240 ± 0,0537 | 0,0509 ± 0,0223 / 0,1395 ± 0,0403 |

### Seed bazında sonuçlar

| Seed | Yöntem | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Macro Top-2 Recall |
| ---: | --- | ---: | ---: | ---: | ---: |
| 42 | EmotiEffLib inverse-sqrt | 0,2145 | 0,2422 | 0,8718 | 0,4089 |
| 42 | %50 yüz / %50 kişi | 0,2156 | 0,2228 | 0,8941 | 0,3904 |
| 42 | %75 yüz / %25 kişi | 0,2164 | 0,2292 | 0,8936 | 0,4112 |
| 42 | Ters sıra toplamı | 0,2137 | 0,2267 | 0,8898 | 0,4007 |
| 123 | EmotiEffLib inverse-sqrt | 0,2192 | 0,2402 | 0,8756 | 0,4109 |
| 123 | %50 yüz / %50 kişi | 0,2101 | 0,2153 | 0,8936 | 0,3863 |
| 123 | %75 yüz / %25 kişi | 0,2252 | 0,2359 | 0,8936 | 0,4058 |
| 123 | Ters sıra toplamı | 0,2035 | 0,2158 | 0,8922 | 0,4126 |
| 2026 | EmotiEffLib inverse-sqrt | 0,2210 | 0,2449 | 0,8808 | 0,4181 |
| 2026 | %50 yüz / %50 kişi | 0,2104 | 0,2154 | 0,8936 | 0,3929 |
| 2026 | %75 yüz / %25 kişi | 0,2226 | 0,2350 | 0,8951 | 0,4162 |
| 2026 | Ters sıra toplamı | 0,2158 | 0,2277 | 0,8927 | 0,4093 |

## Kalibrasyon · 1.017 yüz

ECE, en yüksek güven ile gerçekleşen doğruluk arasındaki farkı 10 eşit genişlikli aralıkta ölçer. NLL ve Brier tüm sınıf dağılımını değerlendirir. Ters sıra toplamı olasılık üretmediği için bu tabloda yer almaz.

| Yöntem | ECE | NLL | Brier | Ortalama en yüksek skor |
| --- | ---: | ---: | ---: | ---: |
| A22 | 0,2031 | 0,8923 | 0,4035 | 0,5778 |
| EmotiEffLib inverse-sqrt | 0,2118 ± 0,0067 | 0,7952 ± 0,0217 | 0,3485 ± 0,0100 | 0,6019 ± 0,0107 |
| %50 yüz / %50 kişi | 0,2936 ± 0,0048 | 0,7714 ± 0,0094 | 0,3335 ± 0,0051 | 0,5727 ± 0,0058 |
| %75 yüz / %25 kişi | 0,2814 ± 0,0079 | 0,7650 ± 0,0145 | 0,3304 ± 0,0075 | 0,5816 ± 0,0085 |

## Mobil aday

%75 yüz / %25 kişi, iki önerili akış için en iyi validation adayı. Tam doğrulamada Top-2 Accuracy, mevcut yüz + fallback yaklaşımına göre her seed’de 1,4–2,2 yüzde puan arttı. Ortalama artış 1,8 puan. Macro-F1 üç seed’de de yükseldi. Balanced Accuracy ortalamada 0,90 puan ve Macro Top-2 Recall 0,16 puan düştü. Yüz alt kümesinde 75/25, NLL ve Brier’ı iyileştirirken ECE’yi 0,2118’den 0,2814’e çıkardı. Bu nedenle skorlar iki öneriyi sıralamak için adaydır. Güven eşiğinde kullanım için ayrı doğrulama gerekir.

Tam doğrulamada 75/25 yöntemi üzüntü F1’ını ve öfke Top-2 Recall’unu artırdı. Korku Top-2 Recall’u %17,1’den %12,4’e düştü. Tiksinti Top-2 Recall’u %39,5’ten %40,3’e çıktı, tiksinti F1’ı düştü. Utanç Top-1 isabeti bütün fusion yöntemlerinde sıfırdı. 75/25 ile utanç Top-2 Recall’u %6,7’den %5,8’e düştü. %50 yüz ağırlığı, 15 gerçek utanç yüzünün seed’e göre 14–15’ini ilk sırada neşe olarak sınıflandırdı.

Karşılaştırma aynı validation setindeki sınırlı üç yöntemi kapsıyor. Sonuçlar bağımsız test performansını ölçmüyor. Bu deneyde eğitim, veri indirme, özellik çıkarımı ve test split değerlendirmesi yapılmadı.

## Android kaynak entegrasyonu

- Sabit seçim inverse-sqrt **seed 42, epoch 5**. Seçim en yüksek validation sonucunu aramadan yapıldı. Üstteki üç seed ortalamaları deney özetidir. Android tek checkpoint kullanır.
- `ml/artifacts/emotieff_transfer/mobile/assets/edge-emotieff/` altında iki yerel FP32 dosya üretildi. `emotieff_b0_encoder.onnx` 1.280 yüz özelliği çıkarır. `emotieff_seed42_head.onnx` projede eğitilen yedi sınıfın logitlerini üretir. Yayıncının duygu katmanı encoder grafiğinden çıkarıldı. Dosya boyutları, SHA-256 ve girdi sözleşmesi üst dizindeki `model_manifest.json` içinde kayıtlı. Dosyalar Git tarafından yok sayılan dizinde kalır ve kişisel akademik Android derlemesinde yerel olarak paketlenir.
- Android, mevcut beş noktalı hizalama sonrası Python ile aynı 224×224 RGB, kanal sırası, piksel ölçeği ve ortalama/standart sapma değerlerini kullanır. Normalizasyon Python ile aynı şekilde son adımda FP32’ye çevrilir. Mobil sınıf sırası manifestle eşleşir. A22 kişi ve EmoSet sahne ön işlemleri mevcut akışı kullanır.
- Uygun yüzde iki modelin softmax çıktıları %75/%25 birleştirilir. İlk iki farklı geçerli uygulama duygusu önerilir. Birleşik skorlar sıralamada kullanılır. Eski güven eşikleri birleşik karara uygulanmaz. Kişi saptanmadığında EmoSet kullanılır. Yüz kullanılamadığında A22 devreye girer. Grup fotoğrafında baskın kişi önerisiyle başlanır ve soldan sıralı kişi seçimi yapılabilir. Son karar kullanıcı onayıyla kaydedilir.
- Yüz dosyaları kişisel APK’dan uygulamanın özel dizinine ilk ihtiyaçta boyut ve SHA-256 kontrolüyle kopyalanır. A22’ye sürüm düzeyinde dönmek için `EXPO_PUBLIC_EDGE_AI_EMOTIEFF=0` ve `EXPO_PUBLIC_EDGE_AI_LIBREFACE=0` kullanılır.

Toplu doğrulamada aynı hizalanmış yüz üzerinde Python ve Android piksel/tensör, logit ve ilk iki öneri karşılaştırılacak. Ardından temiz kurulum ve mevcut kurulumdan yükseltme, tek kişi, grup, sahne, eksik yüz modeli ve uçak modu senaryoları cihazda ölçülecek. Bu aşamada test, APK derleme ve fiziksel cihaz doğrulaması yapılmadı.
