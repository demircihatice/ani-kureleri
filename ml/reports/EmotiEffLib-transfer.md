# EmotiEffLib ile dondurulmuş yüz özellikleri

**Model** `enet_b0_8_best_vgaf` EfficientNet-B0 ONNX. Yayıncının kodu Apache 2.0 kapsamında. Deney kullanıcının bildirdiği akademik uyarlama ve transfer learning izniyle yürütüldü. Bildirilen cihaz izni kişisel Android kullanımını kapsıyor. [Yayıncı ve lisans açıklaması](https://github.com/sb-ai-lab/EmotiEffLib#license)

## Hazırlanan akış

- A20 manifesti ve A30 YuNet kayıtları doğrulanır. Yalnızca aynı hizalanmış **3.676 train ve 1.017 validation yüzü** kullanılır. Mevcut kırpımlar salt okunur alınır.
- Yerel ONNX dosyası SHA-256 ile doğrulanır. Grafik özgün sekiz sınıflı katmandan önce kesilir. Hizalanmış 224×224 RGB yüzlerden beklenen 1280 boyutlu özellikler dondurulmuş ONNX ile çıkarılır. Özellikler kırpım ve model parmak izleriyle önbelleğe alınır. Boyut ve grafik sözleşmesi çalıştırmada doğrulandı. [Yayıncının ONNX kodu](https://github.com/sb-ai-lab/EmotiEffLib/blob/main/emotiefflib/facial_analysis.py#L329)
- Projenin kendi doğrusal **1280 → 7** katmanı eğitilir. A30 ile eşleşen başlangıç ayarları seed 42, batch 32, AdamW, LR 0,001, weight decay 0,0001, en çok 10 epoch ve patience 3. Ağırlıklı cross entropy için inverse-sqrt ağırlıkları sadece train yüzlerinden hesaplanır. Seçim metriği validation Macro-F1.
- A22 ve LibreFace ile **aynı 1.017 yüzde** ve **2.106 örnekli tam validation’da** Macro-F1, Balanced Accuracy, Top-2 Accuracy ve sınıf F1 raporlanır. Tam validation hibritlerinde yüzü kullanılamayan 1.089 örnek için A22 tahminleri kullanılır. A29 karşılaştırması için mevcut EMOTIC kökü verildiğinde checkpoint yalnızca validation üzerinde çalıştırılır.

## Deney kapsamı

İlk deneyde A30 inverse-sqrt ağırlıkları kullanıldı. A29’da önceki tam validation Macro-F1 0,128353, A22’de 0,192693’tü. İkinci deney yalnızca sınıf ağırlıklarını değiştirdi. [A29](A29.md) · [A30.4](A30.4.md)


Yerel giriş noktası `python -m ani_kureleri_ml.emotieff_transfer`. `--weights` ile yerel dosya, `--sha256` ile beklenen özeti ver. Özellik çıkarma varsayılan aşama. Eğitim için `--fit`, aynı validation’da A29 ölçümü için ayrıca `--dataset-root` kullanılır. Çıktılar `ml/artifacts/emotieff_transfer/` altında saklanır.

## Validation sonuçları

Yayıncının 16.039.595 baytlık ONNX dosyası sabit GitHub revizyonundan alındı ve Git blob özeti doğrulandı. ONNX grafiğinin özgün sınıflandırıcıdan önceki 1.280 boyutlu çıktısı kullanıldı. **4.693** YuNet yüzünün özellik önbelleği yaklaşık **200 saniyede** hazırlandı. Frozen backbone üzerinde yalnızca 8.967 parametreli yeni katman eğitildi. İlk deneyde en iyi epoch **5**, erken durma epoch **8** oldu. Eğitim yüzlerinin 3.094’ü neşe (%84,2), 54’ü utançtı. [Doğrulanan ONNX revizyonu](https://github.com/sb-ai-lab/EmotiEffLib/blob/8de2d590c5d6174cd6c381848db64da54daff46f/models/affectnet_emotions/onnx/enet_b0_8_best_vgaf.onnx)

| Validation kapsamı | Yöntem, seed 42 | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Accuracy |
| --- | --- | ---: | ---: | ---: | ---: |
| Aynı 1.017 yüz | A22 | 0,2099 | 0,2124 | 0,8869 | 0,7807 |
| Aynı 1.017 yüz | LibreFace | 0,2347 | 0,2864 | 0,7876 | 0,6903 |
| Aynı 1.017 yüz | EmotiEffLib + kendi katmanımız | **0,2541** | 0,2789 | 0,8682 | **0,8073** |
| Aynı 1.017 yüz | EmotiEffLib effective-number | 0,2518 | **0,3085** | 0,8161 | 0,7384 |
| Tam 2.106 örnek | A22 | 0,1927 | 0,2052 | 0,8808 | 0,7678 |
| Tam 2.106 örnek | LibreFace + A22 fallback | 0,2039 | 0,2419 | 0,8329 | 0,7241 |
| Tam 2.106 örnek | EmotiEffLib + A22 fallback | 0,2145 | 0,2422 | 0,8718 | **0,7806** |
| Tam 2.106 örnek | EmotiEffLib effective-number + A22 fallback | **0,2192** | **0,2596** | 0,8466 | 0,7474 |

| Duygu | Validation yüzü | A22 F1 | LibreFace F1 | Inverse-sqrt F1 | Effective-number F1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Öfke | 12 | 0,2353 | 0,1250 | 0,1951 | 0,2174 |
| Utanç | 15 | 0,0000 | 0,0556 | 0,0000 | 0,0000 |
| Neşe | 891 | 0,8862 | 0,8398 | 0,9108 | 0,8706 |
| Tiksinti | 26 | 0,1250 | 0,1089 | 0,2703 | 0,2258 |
| Üzüntü | 34 | 0,1687 | 0,3038 | 0,2737 | 0,3043 |
| Şaşkınlık | 18 | 0,0000 | 0,1266 | 0,0417 | 0,0727 |
| Korku | 21 | 0,0541 | 0,0833 | 0,0870 | 0,0714 |

- **Utanç ve korku.** 15 utanç örneğinin 9’u neşe, 4’ü üzüntü olarak tahmin edildi. Korkuda 21 örneğin 11’i neşeye gitti.
- **Öfke.** Doğru sayısı A22’nin 2 ve LibreFace’in 1 örneğinden 4’e çıktı. 17 neşe örneği öfkeye atandığı için F1 A22’nin altında kaldı.
- **Tiksinti ve üzüntü.** Tiksintide LibreFace 11, EmotiEffLib 5 doğru tahmin yaptı. Tiksinti yanlış pozitifleri 165’ten 6’ya düştü ve F1 yükseldi. Üzüntüde 34 örneğin 13’ü doğru, 16’sı neşe tahmin edildi. LibreFace üzüntü F1’ında önde kaldı.

Validation, tek seed ve az sayıda azınlık sınıfı örneği içeriyor. Test split değerlendirilmedi. Sonuçlar ve checkpoint `ml/artifacts/emotieff_transfer/` altında saklanıyor.

Effective-number (β = 0,999) aynı özellik önbelleğini ve validation kimliklerini kullandı. En iyi epoch 4, erken durma epoch 7 oldu. Öfke, üzüntü, tiksinti ve korkudaki neşe tahminleri sırasıyla 4 → 3, 16 → 9, 9 → 5 ve 11 → 9 düştü. Daha fazla yanlış pozitif, tiksinti ve korku F1’ını düşürdü. Utançta iki varyant da 0/15 doğru verdi. İkinci deneyin sonuçları ve doğrulanmış checkpoint’i `ml/artifacts/emotieff_transfer/effective_number/` altında yer alıyor.

**Önerilen sonraki adım** Aynı önbellekle seed 123 ve 2026 üzerinde iki ağırlıklandırmayı karşılaştır. Yüz alt kümesi ve tam validation sonuçlarını ayrı raporla. Utanç F1 ve recall düşük kalırsa güvenilir eğitim ağırlıklarıyla son bloğu düşük öğrenme hızıyla açan kontrollü bir fine-tuning deneyi değerlendir. Bu aşamada fine-tuning yapılmadı.
