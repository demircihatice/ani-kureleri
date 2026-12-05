# EmotiEffLib seed kararlılığı

İki ağırlıklandırma için seed 123 ve 2026 ile dört yeni eğitim tamamlandı. Seed 42 checkpoint’leri yeniden değerlendirildi. Her deneyde aynı dondurulmuş özellikler, örnekler ve Macro-F1 model seçim kuralı kullanıldı. 4.693 özellik salt okunur önbellekten alındı. Önbellek özeti, örnek kimlikleri ve altı checkpoint özeti doğrulandı.

EmotiEffLib satırları üç seed’in ortalaması ± örneklem standart sapmasıdır. A22 ve LibreFace satırları mevcut seed 42 checkpoint’lerine aittir. Top-2 Accuracy örnek bazında doğruluğu, Macro Top-2 Recall ise her sınıfın ilk iki öneriye girme oranının eşit ağırlıklı ortalamasını gösterir.

## Aynı 1.017 yüz

| Yöntem | Macro-F1 | Balanced Accuracy | Accuracy | Top-2 Accuracy | Macro Top-2 Recall |
| --- | ---: | ---: | ---: | ---: | ---: |
| A22 | 0,2099 | 0,2124 | 0,7807 | 0,8869 | 0,3530 |
| LibreFace | 0,2347 | 0,2864 | 0,6903 | 0,7876 | 0,4461 |
| EmotiEffLib inverse-sqrt | 0,2587 ± 0,0047 | 0,2782 ± 0,0042 | 0,8135 ± 0,0108 | 0,8771 ± 0,0094 | 0,4455 ± 0,0069 |
| EmotiEffLib effective-number | 0,2507 ± 0,0054 | 0,3039 ± 0,0109 | 0,7263 ± 0,0162 | 0,8079 ± 0,0159 | 0,4498 ± 0,0081 |

### Sınıf bazında F1 ve Top-2 Recall

Hücreler sırasıyla F1 ve Top-2 Recall değerlerini gösterir.

| Sınıf | Örnek | A22 | LibreFace | Inverse-sqrt | Effective-number |
| --- | ---: | ---: | ---: | ---: | ---: |
| Öfke | 12 | 0,2353 / 0,1667 | 0,1250 / 0,3333 | 0,2669 ± 0,0645 / 0,4722 ± 0,0481 | 0,2430 ± 0,0443 / 0,5556 ± 0,0481 |
| Utanç | 15 | 0,0000 / 0,0667 | 0,0556 / 0,3333 | 0,0000 ± 0,0000 / 0,1111 ± 0,0385 | 0,0084 ± 0,0146 / 0,1778 ± 0,0770 |
| Neşe | 891 | 0,8862 / 0,9719 | 0,8398 / 0,8429 | 0,9122 ± 0,0049 / 0,9454 ± 0,0091 | 0,8638 ± 0,0089 / 0,8672 ± 0,0183 |
| Tiksinti | 26 | 0,1250 / 0,5000 | 0,1089 / 0,5769 | 0,2760 ± 0,0293 / 0,3846 ± 0,0666 | 0,1903 ± 0,0373 / 0,4231 ± 0,0000 |
| Üzüntü | 34 | 0,1687 / 0,3529 | 0,3038 / 0,4412 | 0,2903 ± 0,0150 / 0,6176 ± 0,0294 | 0,2921 ± 0,0111 / 0,4608 ± 0,0170 |
| Şaşkınlık | 18 | 0,0000 / 0,2222 | 0,1266 / 0,5000 | 0,0365 ± 0,0070 / 0,3333 ± 0,0556 | 0,0677 ± 0,0099 / 0,3148 ± 0,0321 |
| Korku | 21 | 0,0541 / 0,1905 | 0,0833 / 0,0952 | 0,0290 ± 0,0502 / 0,2540 ± 0,0727 | 0,0894 ± 0,0332 / 0,3492 ± 0,0550 |

### Seed bazında sonuçlar

| Yöntem | Seed | En iyi epoch / toplam | Macro-F1 | Balanced Accuracy | Accuracy | Top-2 Accuracy | Macro Top-2 Recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| EmotiEffLib inverse-sqrt | 42 | 5 / 8 | 0,2541 | 0,2789 | 0,8073 | 0,8682 | 0,4396 |
| EmotiEffLib inverse-sqrt | 123 | 3 / 6 | 0,2585 | 0,2737 | 0,8073 | 0,8761 | 0,4437 |
| EmotiEffLib inverse-sqrt | 2026 | 3 / 6 | 0,2635 | 0,2821 | 0,8260 | 0,8869 | 0,4530 |
| EmotiEffLib effective-number | 42 | 4 / 7 | 0,2518 | 0,3085 | 0,7384 | 0,8161 | 0,4571 |
| EmotiEffLib effective-number | 123 | 3 / 6 | 0,2448 | 0,2915 | 0,7080 | 0,7896 | 0,4411 |
| EmotiEffLib effective-number | 2026 | 4 / 7 | 0,2554 | 0,3116 | 0,7325 | 0,8181 | 0,4511 |

## Tam doğrulama · 2.106 örnek

Yüzü kullanılamayan 1.089 örnekte her hibrit için aynı A22 tahminleri kullanıldı.

| Yöntem | Macro-F1 | Balanced Accuracy | Accuracy | Top-2 Accuracy | Macro Top-2 Recall |
| --- | ---: | ---: | ---: | ---: | ---: |
| A22 | 0,1927 | 0,2052 | 0,7678 | 0,8808 | 0,3624 |
| LibreFace + A22 | 0,2039 | 0,2419 | 0,7241 | 0,8329 | 0,4072 |
| EmotiEffLib inverse-sqrt + A22 | 0,2183 ± 0,0034 | 0,2424 ± 0,0024 | 0,7836 ± 0,0052 | 0,8761 ± 0,0045 | 0,4127 ± 0,0048 |
| EmotiEffLib effective-number + A22 | 0,2193 ± 0,0021 | 0,2562 ± 0,0058 | 0,7415 ± 0,0078 | 0,8427 ± 0,0077 | 0,4149 ± 0,0048 |

### Sınıf bazında F1 ve Top-2 Recall

Hücreler sırasıyla F1 ve Top-2 Recall değerlerini gösterir.

| Sınıf | Örnek | A22 | LibreFace + A22 | Inverse-sqrt + A22 | Effective-number + A22 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Öfke | 19 | 0,1379 / 0,1053 | 0,0714 / 0,2105 | 0,1891 ± 0,0340 / 0,2982 ± 0,0304 | 0,1874 ± 0,0260 / 0,3509 ± 0,0304 |
| Utanç | 40 | 0,0000 / 0,0500 | 0,0308 / 0,1500 | 0,0000 ± 0,0000 / 0,0667 ± 0,0144 | 0,0062 ± 0,0107 / 0,0917 ± 0,0289 |
| Neşe | 1858 | 0,8772 / 0,9591 | 0,8554 / 0,8972 | 0,8898 ± 0,0025 / 0,9464 ± 0,0044 | 0,8665 ± 0,0041 / 0,9089 ± 0,0088 |
| Tiksinti | 43 | 0,0972 / 0,4651 | 0,0977 / 0,5116 | 0,1429 ± 0,0110 / 0,3953 ± 0,0403 | 0,1258 ± 0,0176 / 0,4186 ± 0,0000 |
| Üzüntü | 62 | 0,1714 / 0,4516 | 0,2339 / 0,5000 | 0,2342 ± 0,0085 / 0,5968 ± 0,0161 | 0,2327 ± 0,0056 / 0,5108 ± 0,0093 |
| Şaşkınlık | 41 | 0,0185 / 0,3659 | 0,0833 / 0,4878 | 0,0332 ± 0,0031 / 0,4146 ± 0,0244 | 0,0482 ± 0,0035 / 0,4065 ± 0,0141 |
| Korku | 43 | 0,0465 / 0,1395 | 0,0548 / 0,0930 | 0,0388 ± 0,0212 / 0,1705 ± 0,0355 | 0,0680 ± 0,0133 / 0,2171 ± 0,0269 |

### Seed bazında sonuçlar

| Yöntem | Seed | En iyi epoch / toplam | Macro-F1 | Balanced Accuracy | Accuracy | Top-2 Accuracy | Macro Top-2 Recall |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| EmotiEffLib inverse-sqrt | 42 | 5 / 8 | 0,2145 | 0,2422 | 0,7806 | 0,8718 | 0,4089 |
| EmotiEffLib inverse-sqrt | 123 | 3 / 6 | 0,2192 | 0,2402 | 0,7806 | 0,8756 | 0,4109 |
| EmotiEffLib inverse-sqrt | 2026 | 3 / 6 | 0,2210 | 0,2449 | 0,7896 | 0,8808 | 0,4181 |
| EmotiEffLib effective-number | 42 | 4 / 7 | 0,2192 | 0,2596 | 0,7474 | 0,8466 | 0,4197 |
| EmotiEffLib effective-number | 123 | 3 / 6 | 0,2172 | 0,2496 | 0,7327 | 0,8338 | 0,4102 |
| EmotiEffLib effective-number | 2026 | 4 / 7 | 0,2214 | 0,2594 | 0,7445 | 0,8476 | 0,4148 |

## Utanç sınıfı

Eğitimdeki 99 utanç kişi örneğinin 54’ü uygun hizalanmış yüze sahipti. 28 örnekte yüz bulunamadı, 13’ünde yüzün kime ait olduğu belirsizdi, 4’ünde hizalama başarısız oldu. Bu 54 yüz, 3.676 eğitim yüzünün %1,47’sini oluşturdu. Neşe için 3.094 uygun yüz vardı. Doğrulamada 40 utanç örneğinin 15’i yüz alt kümesinde yer aldı.

Tabloda Top-1 karışmaları yalnızca gerçek etiketi utanç olan 15 yüzde gösterilir. Az örnek ve neşe ağırlığı gözlenen hatayla uyumlu. Bu deney, sınıf dengesizliği ile yüz özelliklerinin ayırt ediciliğinin etkilerini birbirinden ayırmıyor.

| Yöntem | Seed | Öfke | Utanç | Neşe | Tiksinti | Üzüntü | Şaşkınlık | Korku | Utanç ilk iki · yüz | Utanç ilk iki · tam |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| EmotiEffLib inverse-sqrt | 42 | 1 | 0 | 9 | 1 | 4 | 0 | 0 | 2/15 | 3/40 |
| EmotiEffLib inverse-sqrt | 123 | 0 | 0 | 9 | 1 | 4 | 1 | 0 | 2/15 | 3/40 |
| EmotiEffLib inverse-sqrt | 2026 | 0 | 0 | 10 | 1 | 4 | 0 | 0 | 1/15 | 2/40 |
| EmotiEffLib effective-number | 42 | 2 | 0 | 8 | 1 | 3 | 0 | 1 | 2/15 | 3/40 |
| EmotiEffLib effective-number | 123 | 1 | 0 | 5 | 1 | 3 | 2 | 3 | 2/15 | 3/40 |
| EmotiEffLib effective-number | 2026 | 2 | 1 | 8 | 1 | 3 | 0 | 0 | 4/15 | 5/40 |

LibreFace’in seed 42 sonucu utancı 1/15 örnekte ilk, 5/15 örnekte ilk iki sıraya aldı. A22’nin karşılıkları 0/15 ve 1/15 oldu. EmotiEffLib’de yalnız effective-number seed 2026 utancı bir kez ilk sırada buldu.

## Mobil aday ve yüz–kişi birleşimi

İki önerili akış için EmotiEffLib inverse-sqrt ve yüz kullanılamadığında A22 fallback tercih edilir. Tam doğrulamada A22’ye yakın Top-2 Accuracy ile daha yüksek Macro-F1 ve Macro Top-2 Recall sağladı. Effective-number tam doğrulamada Balanced Accuracy’yi artırdı, ancak Macro Top-2 Recall kazancı 0,0022 iken Top-2 Accuracy 0,0334 düştü. Karar aynı validation örneklerindeki üç seed’e dayanır.

Inverse-sqrt ile eşleştirilmiş yüzlerde seed’e göre 53–71 örnekte doğru duygu yalnız A22’nin, 52–54 örnekte yalnız yüz modelinin ilk iki önerisindeydi. Her seed’de A22 utanç için yüz modelinin kaçırdığı bir ek örneği ilk ikiye aldı. Bu farklar birleştirmeyi değerlendirmeye değer kılıyor. İki listenin birleşimi iki öneriden uzun olabileceği için bu sayılar iki önerili birleşik modelin başarısını ölçmez. İleride sabit iki öneri bütçesinde kalibre edilmiş skor birleştirme veya güvene dayalı seçim ayrı bir doğrulama protokolüyle ölçülebilir.

Model birleştirme, yeni özellik çıkarımı, veri indirme, fine-tuning, test split değerlendirmesi ve Android işlemleri yapılmadı. Mevcut modeller korunuyor.
