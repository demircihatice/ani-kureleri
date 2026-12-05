# EmotiEffLib çok etiketli pilot

İki deneyde de 1.280 → 7 doğrusal katman, aynı başlangıç seed’i, batch 32, AdamW (LR 0,001 ve weight decay 0,0001), BCEWithLogitsLoss, en çok 10 epoch ve patience 3 kullanıldı. Seçim ölçütü aynı 1.017 yüzde, sabit 75/25 pilot birleştirmesiyle Macro Top-2 Recall oldu. Pozitif ağırlıklar iki deney için aynı 3.676 train yüzünden sqrt(negatif / pozitif) ile hesaplandı ve 0,5 ile 6 aralığına kırpıldı.

Ağırlıklar sabit sınıf sırasıyla Öfke 6,0000, Utanç 6,0000, Neşe 0,5000, Tiksinti 6,0000, Üzüntü 4,6877, Şaşkınlık 5,0634, Korku 6,0000.

İlk deney mevcut 3.676 yüzü tek pozitif etiketli vektörler olarak kullandı. İkinci deney 157 gerçek çok etiketli yüz ekledi ve bütün desteklenen pozitif etiketleri korudu. Orijinal özellik önbelleği salt okunur kaldı. Yalnızca yeni yüzler için özellik çıkarıldı ve ayrı bir önbelleğe yazıldı. Ek yüzlerde orijinal kutu, kaynak görüntü ve hizalanmış yüz özeti doğrulandı.

**Değerlendirme.** BCE sigmoid skorları bağımsızdır. Karşılaştırma için her yüzün yedi sigmoid skoru kendi toplamına bölündü ve bu dağılıma %75, A22 softmax skoruna %25 ağırlık verildi. Bu işlem sıralamayı korur ve toplamı bire getirir. Kalibrasyon sağlamaz. 1.089 yüzsüz örnekte A22 tahmini aynen kullanıldı. Yüzü olan örneklerde birleşimsiz sigmoid sonuçları ham deney dosyalarında yer alıyor.

## Aynı 1.017 yüz

| Yöntem | Macro Top-2 Recall | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mobil · önceki üç seed ortalaması | 43,96 | 27,44 | 26,52 | 91,45 | 86,30 |
| Mobil · seed 42 | 44,20 | 26,30 | 25,85 | 91,35 | 86,04 |
| BCE · 3.676 yüz · seed 42 | 45,06 | 26,76 | 25,53 | 91,45 | 86,73 |
| BCE · 3.833 yüz · seed 42 | 43,91 | 28,41 | 27,94 | 90,86 | 85,94 |

Değerler yüzde. Sınıf hücreleri F1 / Top-2 Recall sırasındadır.

| Sınıf | Örnek | Mobil seed 42 | BCE · 3.676 yüz | BCE · 3.833 yüz |
| --- | ---: | ---: | ---: | ---: |
| Öfke | 12 | 25,00 / 50,00 | 42,11 / 50,00 | 32,00 / 50,00 |
| Utanç | 15 | 0,00 / 13,33 | 0,00 / 0,00 | 0,00 / 0,00 |
| Neşe | 891 | 93,59 / 98,88 | 93,65 / 98,65 | 93,36 / 98,20 |
| Tiksinti | 26 | 16,67 / 34,62 | 12,12 / 30,77 | 22,22 / 42,31 |
| Üzüntü | 34 | 34,67 / 61,76 | 32,00 / 76,47 | 38,36 / 67,65 |
| Şaşkınlık | 18 | 6,45 / 22,22 | 7,41 / 50,00 | 5,26 / 44,44 |
| Korku | 21 | 7,69 / 28,57 | 0,00 / 9,52 | 7,69 / 4,76 |

## Tam 2.106 validation

| Yöntem | Macro Top-2 Recall | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: |
| Mobil · önceki üç seed ortalaması | 41,11 | 22,14 | 23,34 | 89,41 | 80,75 |
| Mobil · seed 42 | 41,12 | 21,64 | 22,92 | 89,36 | 80,63 |
| BCE · 3.676 yüz · seed 42 | 41,63 | 22,20 | 22,84 | 89,41 | 80,96 |
| BCE · 3.833 yüz · seed 42 | 41,22 | 22,80 | 24,20 | 89,13 | 80,58 |

Değerler yüzde. Sınıf hücreleri F1 / Top-2 Recall sırasındadır.

| Sınıf | Örnek | Mobil seed 42 | BCE · 3.676 yüz | BCE · 3.833 yüz |
| --- | ---: | ---: | ---: | ---: |
| Öfke | 19 | 16,67 / 31,58 | 25,81 / 31,58 | 21,62 / 31,58 |
| Utanç | 40 | 0,00 / 7,50 | 0,00 / 2,50 | 0,00 / 2,50 |
| Neşe | 1858 | 90,20 / 96,72 | 90,24 / 96,61 | 90,08 / 96,39 |
| Tiksinti | 43 | 10,00 / 37,21 | 8,25 / 34,88 | 12,00 / 41,86 |
| Üzüntü | 62 | 25,15 / 59,68 | 23,95 / 67,74 | 26,67 / 62,90 |
| Şaşkınlık | 41 | 4,17 / 36,59 | 4,35 / 48,78 | 3,88 / 46,34 |
| Korku | 43 | 5,33 / 18,60 | 2,82 / 9,30 | 5,33 / 6,98 |

## Skor ölçeği · seed 42 · 1.017 yüz

| Yöntem | Normalize edilmemiş yüz skoru toplamı | Birleşim ECE (10 kutu) | Birleşim NLL | Birleşim Brier |
| --- | ---: | ---: | ---: | ---: |
| Mobil softmax | 1,0000 | 0,2785 | 0,7682 | 0,3316 |
| BCE · 3.676 yüz | 1,5018 (1,0000–3,4319) | 0,3279 | 0,8257 | 0,3598 |
| BCE · 3.833 yüz | 1,6271 (1,0024–3,8983) | 0,3383 | 0,8573 | 0,3760 |

BCE · 3.676 yüz için en iyi epoch 3, toplam epoch 6 oldu.

BCE · 3.833 yüz için en iyi epoch 5, toplam epoch 8 oldu.

## Karar

Her iki pilot tam validation Macro Top-2 Recall’da küçük artış gösterdi. Ek yüzlü pilot Macro-F1 ve Balanced Accuracy’yi yükseltti. Buna karşılık utanç Top-2 Recall’u %7,50’den %2,50’ye, korku %18,60’tan %6,98’e geriledi. Utanç F1 her üç yöntemde de sıfırdı. Bu hedef sınıflardaki kayıplar nedeniyle sonuç anlamlı iyileşme olarak değerlendirilmedi ve seed 123/2026 başlatılmadı. Mevcut %75 EmotiEffLib inverse-sqrt + %25 A22 mobil modeli tercih edilmeye devam ediyor.

Sonuçlar değişmeyen validation örneklerine aittir. Yeni veri seti, fine-tuning, test split ve APK işlemi kullanılmadı. Mobil entegrasyon ve dağıtım modelleri korunuyor.
