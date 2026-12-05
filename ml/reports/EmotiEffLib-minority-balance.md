# EMOTIC azınlık sınıfları ve logit düzeltmesi

## Eğitim etiketleri ve uygun yüzler

EMOTIC PAMI dosyasından yalnız train alanı okundu. Birden fazla desteklenen etiketi olan 298 kişi bulundu. A20’nin hazır görüntü yolu ve SHA-256 kayıtlarıyla 11 kişi dışlandı. Kalan 287 kişi 272 ayrı görüntüdeydi. Aynı görüntü kaydını, aynı kişi kutusunu ve aynı hizalanmış yüz özetini tekrar almamak için kontroller uygulandı. Görüntü benzerliği için yaklaşık kopya taraması bu aşamanın dışında kaldı.

YuNet ile 157 uygun yüz doğrulandı. 48 kişide yüz bulunamadı, 44’ünde yüzün sahibi belirsizdi ve 38’inde hizalama başarısız oldu. Sahiplik kontrolünde aynı görüntüdeki tüm geçerli kişi kutuları dikkate alındı. Etiket sayıları kişi sayısına toplanmaz çünkü her kişi birden çok etiket taşıyabilir.

| Duygu | Orijinal çok etiketli kişi | Ek kişi | Ek uygun yüz | Mevcut uygun yüz | Adayda pozitif yüz |
| --- | ---: | ---: | ---: | ---: | ---: |
| Öfke | 65 | 62 | 32 | 93 | 125 |
| Utanç | 54 | 53 | 23 | 54 | 77 |
| Neşe | 131 | 128 | 69 | 3094 | 3163 |
| Tiksinti | 65 | 63 | 39 | 77 | 116 |
| Üzüntü | 72 | 66 | 38 | 160 | 198 |
| Şaşkınlık | 163 | 159 | 89 | 138 | 227 |
| Korku | 68 | 63 | 34 | 60 | 94 |

Utançta 54 → 77, korkuda 60 → 94 ve tiksintide 77 → 116 pozitif yüz elde edilebilir. En sık ham çok etiketli eşleşmeler neşe–şaşkınlık (113), öfke–tiksinti (31) ve üzüntü–korku (21). Bunlar aday kişi kayıtlarının sayılarıdır. Özellikle şaşkınlık kazanımı neşeyle birlikte görülüyor.

## Sabit iki logit düzeltmesi

Dondurulmuş EmotiEffLib logitlerinden, softmax öncesi `τ × log(eğitim yüzü sınıf frekansı)` çıkarıldı. Yalnızca τ = 0,05 ve 0,10 denendi. τ = 0,00 mevcut %75 yüz / %25 A22 sonucunu üç seed’de birebir üretti. Yüz kullanılamayan 1.089 örnekte A22 tahmini aynen kullanıldı. Aşağıdaki sonuçlar yüzde olarak üç seed’in ortalaması ± örneklem standart sapmasıdır. Doğrulama aynı örnekler üzerinde yapıldı.

### 1.017 uygun yüz

| τ | Macro Top-2 Recall | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0,00 | 43,96 ± 1,04 | 27,44 ± 1,11 | 26,52 ± 0,59 | 91,45 ± 0,17 | 86,30 ± 0,25 |
| 0,05 | 44,42 ± 0,94 | 27,58 ± 1,92 | 27,22 ± 1,17 | 90,99 ± 0,32 | 85,41 ± 0,65 |
| 0,10 | 44,78 ± 1,17 | 27,34 ± 0,90 | 27,52 ± 0,65 | 90,49 ± 0,65 | 84,27 ± 0,78 |

Sınıf hücreleri sırasıyla Top-2 Recall ve F1 değerleridir.

| Duygu | Örnek | Mevcut | τ 0,05 | τ 0,10 |
| --- | ---: | ---: | ---: | ---: |
| Öfke | 12 | 50,00 ± 0,00 / 28,33 ± 2,89 | 50,00 ± 0,00 / 26,19 ± 4,12 | 50,00 ± 0,00 / 24,53 ± 2,69 |
| Utanç | 15 | 8,89 ± 3,85 / 0,00 ± 0,00 | 11,11 ± 3,85 / 0,00 ± 0,00 | 11,11 ± 3,85 / 0,00 ± 0,00 |
| Neşe | 891 | 98,99 ± 0,11 / 93,55 ± 0,04 | 98,39 ± 0,17 / 93,20 ± 0,19 | 97,76 ± 0,49 / 92,55 ± 0,24 |
| Tiksinti | 26 | 39,74 ± 4,44 / 22,66 ± 5,23 | 39,74 ± 4,44 / 24,66 ± 8,43 | 39,74 ± 4,44 / 26,44 ± 4,06 |
| Üzüntü | 34 | 62,75 ± 4,49 / 36,04 ± 1,33 | 62,75 ± 4,49 / 36,05 ± 0,27 | 62,75 ± 4,49 / 36,15 ± 2,00 |
| Şaşkınlık | 18 | 31,48 ± 8,49 / 6,30 ± 0,68 | 31,48 ± 8,49 / 5,46 ± 0,89 | 31,48 ± 8,49 / 4,92 ± 0,76 |
| Korku | 21 | 15,87 ± 11,00 / 5,23 ± 4,53 | 17,46 ± 9,91 / 7,48 ± 0,89 | 20,63 ± 7,27 / 6,76 ± 1,66 |

### 2.106 tam doğrulama

| τ | Macro Top-2 Recall | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Accuracy |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0,00 | 41,11 ± 0,52 | 22,14 ± 0,45 | 23,34 ± 0,37 | 89,41 ± 0,08 | 80,75 ± 0,12 |
| 0,05 | 41,30 ± 0,55 | 22,23 ± 0,80 | 23,74 ± 0,70 | 89,19 ± 0,15 | 80,33 ± 0,32 |
| 0,10 | 41,48 ± 0,66 | 22,19 ± 0,39 | 23,94 ± 0,38 | 88,95 ± 0,32 | 79,77 ± 0,38 |

Sınıf hücreleri sırasıyla Top-2 Recall ve F1 değerleridir.

| Duygu | Örnek | Mevcut | τ 0,05 | τ 0,10 |
| --- | ---: | ---: | ---: | ---: |
| Öfke | 19 | 31,58 ± 0,00 / 18,06 ± 1,20 | 31,58 ± 0,00 / 17,12 ± 1,84 | 31,58 ± 0,00 / 16,43 ± 1,24 |
| Utanç | 40 | 5,83 ± 1,44 / 0,00 ± 0,00 | 6,67 ± 1,44 / 0,00 ± 0,00 | 6,67 ± 1,44 / 0,00 ± 0,00 |
| Neşe | 1858 | 96,77 ± 0,05 / 90,18 ± 0,02 | 96,48 ± 0,08 / 89,99 ± 0,10 | 96,18 ± 0,23 / 89,66 ± 0,12 |
| Tiksinti | 43 | 40,31 ± 2,69 / 12,40 ± 2,08 | 40,31 ± 2,69 / 13,41 ± 3,51 | 40,31 ± 2,69 / 14,35 ± 1,87 |
| Üzüntü | 62 | 60,22 ± 2,46 / 25,70 ± 0,60 | 60,22 ± 2,46 / 25,93 ± 0,09 | 60,22 ± 2,46 / 26,07 ± 0,85 |
| Şaşkınlık | 41 | 40,65 ± 3,73 / 4,13 ± 0,15 | 40,65 ± 3,73 / 3,92 ± 0,25 | 40,65 ± 3,73 / 3,77 ± 0,23 |
| Korku | 43 | 12,40 ± 5,37 / 4,52 ± 1,47 | 13,18 ± 4,84 / 5,27 ± 0,23 | 14,73 ± 3,55 / 5,04 ± 0,52 |

### Mobilden seçilen seed 42 · tam doğrulama

| τ | Macro Top-2 Recall | Macro-F1 | Balanced Accuracy | Top-2 Accuracy | Accuracy | Utanç Top-2 | Korku Top-2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0,00 | 41,12 | 21,64 | 22,92 | 89,36 | 80,63 | 7,50 | 18,60 |
| 0,05 | 41,08 | 21,38 | 23,05 | 89,08 | 80,06 | 7,50 | 18,60 |
| 0,10 | 41,02 | 21,90 | 23,83 | 88,75 | 79,49 | 7,50 | 18,60 |

### Seed 42 karışıklık matrisi · tam doğrulama · τ 0,10

Satırlar gerçek sınıfı, sütunlar ilk öneriyi gösterir.

| Gerçek / tahmin | Öfke | Utanç | Neşe | Tiksinti | Üzüntü | Şaşkınlık | Korku |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Öfke | 3 | 0 | 10 | 2 | 2 | 2 | 0 |
| Utanç | 1 | 0 | 29 | 2 | 3 | 4 | 1 |
| Neşe | 13 | 8 | 1637 | 45 | 67 | 48 | 40 |
| Tiksinti | 2 | 0 | 22 | 7 | 7 | 4 | 1 |
| Üzüntü | 0 | 1 | 34 | 2 | 23 | 1 | 1 |
| Şaşkınlık | 1 | 0 | 32 | 1 | 3 | 2 | 2 |
| Korku | 1 | 0 | 32 | 3 | 3 | 2 | 2 |

τ 0,10 ortalamada Macro Top-2 Recall’u 0,37, korku Top-2 Recall’u 2,33 yüzde puan artırdı. Utanç kazanımı üç seed ortalamasında 0,83 puan ve yalnız seed 123’teki bir ek örnekten geldi. Öfke, tiksinti, üzüntü ve şaşkınlık Top-2 Recall’u tam doğrulamada değişmedi. Utanç Top-1 F1 sıfır kaldı. Genel Top-2 ve Accuracy sırasıyla 0,46 ve 0,98 puan düştü. Seed 42’de iki azınlık hedefi değişmedi ve Macro Top-2 Recall hafif düştü. Düzeltme mobil modele taşınmadı.

## Ayrı multi-label aday planı

3.676 mevcut yüz ile 157 yeni yüz için 3.833 satırlık train manifesti hazırlandı. Yedi boyutlu multi-hot hedefte bütün pozitif etiketler korunur. 1.280 boyutlu frozen özellik üzerine yedi çıkışlı bir sigmoid/BCEWithLogits sınıflandırıcı, aynı seed ve encoder ile önce mevcut 3.676 yüzde, sonra ek 157 yüzle karşılaştırılabilir. Bu eşleştirme loss değişiminin etkisini ek verinin etkisinden ayırır. Etikette görünmeyen sınıfların kesin negatif olmayabileceği, özellikle yoruma açık utanç sonuçları değerlendirilirken dikkate alınır. Mevcut özellikler tekrar kullanılır, ilk pilotta yalnızca 157 yeni yüz için özellik çıkarılır. Model seçimi aynı 1.017 yüz ve 2.106 tam validation üzerinde yapılır, A22 fallback aynı kalır.

Augmentation için ilk seçenek yalnız train üzerinde hafif parlaklık/kontrast değişikliği ve küçük ötelemedir. Bu işlem ek bağımsız yüz sayısı olarak sayılmaz. Azınlık sınıflarını aşırı örnekleyen eski A29 yaklaşımı tekrarlanmaz. Frozen adayın sınıf bazında kazancı seed’ler arasında tutarlı kalmazsa sonraki ayrı deneyde eğitim destekli ağırlıklarla yalnız son EfficientNet bloğu, düşük öğrenme hızı ve erken durmayla açılabilir. İlk adımda augmentation veya fine-tuning başlatılmadı.

## Ek veri setleri

| Veri seti | Dağılım ve katkı | Erişim ve boyut | Ön eğitim örtüşmesi |
| --- | --- | --- | --- |
| RAF-DB | 15.339 tek etiketli temel ifade, ayrıca bileşik ifade alt kümesi. Temel sınıflar nötr ve neşenin yanı sıra öfke, korku, tiksinti, üzüntü ve şaşkınlığı kapsıyor. Utanç yok. | Yazar üzerinden ticari olmayan araştırma erişimi raporlanmış. Resmî dağıtım sayfası ve kesin arşiv boyutu doğrulanamadı. | Mevcut EmotiEffLib ağırlığında RAF-DB kullanımı doğrulanmadı. Fotoğraf düzeyinde örtüşme bilinmiyor. [Kurucu makale](https://openaccess.thecvf.com/content_cvpr_2017/papers/Li_Reliable_Crowdsourcing_and_CVPR_2017_paper.pdf) · [Veri erişimi](https://www.nature.com/articles/s41598-026-38734-x) |
| FER2013 | 35.887 toplam. Öfke 4.953, korku 5.121, tiksinti 547, üzüntü 6.077, şaşkınlık 4.002, neşe 8.989, nötr 6.198. Utanç yok. 48×48 gri yüzler ile EMOTIC arasında görüntü alanı farkı var. | Kaggle yarışma koşullarına tabi. Veri paneli beş dosya için 698,34 MB listeliyor. Tek sıkıştırılmış arşivin güncel aktarım boyutu doğrulanamadı. | Mevcut ağırlıkta FER2013 kullanımı doğrulanmadı. Fotoğraf düzeyinde örtüşme bilinmiyor. [Kurucu makale](https://arxiv.org/abs/1307.0414) · [Kaggle verisi ve koşulları](https://www.kaggle.com/c/challenges-in-representation-learning-facial-expression-recognition-challenge/data) |
| AffectNet | Kurucu makale tablosunda öfke 28.130, korku 8.191, tiksinti 5.264, üzüntü 29.487, şaşkınlık 16.288, neşe 146.198, nötr 80.276, küçümseme 5.135. Utanç yok. Küçümseme utanca eşlenmez. | Üniversitenin akademik araştırma sözleşmesi ve yetkili başvuru gerektiriyor. Resmî arşiv boyutu açık kaynakta doğrulanamadı. | EmotiEffLib’in ifade ön eğitimi AffectNet kullanıyor. Bu nedenle AffectNet, mevcut encoder için bağımsız kıyas sayılmaz. [Sınıf dağılımı](https://arxiv.org/html/1708.03985) · [Başvuru](https://mohammadmahoor.com/pages/databases/affectnet/) · [Lisans](https://mohammadmahoor.com/wp-content/uploads/2024/06/AffectNet-Agreement-v2.1-10May2024.pdf) · [EmotiEffLib](https://github.com/sb-ai-lab/EmotiEffLib#details) |

Öncelik ek 157 EMOTIC yüzüyle küçük multi-label pilotu. Üç dış veri seti diğer azınlık sınıflarına yardımcı olabilir. Hiçbiri utanç için doğrudan yeni etiket sağlamıyor. RAF-DB veya FER2013 ileride kullanılırsa ön eğitim ve EMOTIC ile kopya/benzerlik kontrolü gerekir.

Ham ölçümler, üç seed’in ayrı sonuçları, iki validation kapsamının tüm karışıklık matrisleri ve aday manifestler `ml/artifacts/emotieff_transfer/minority_balance/` altında yerel olarak saklandı. Mobil model, doğrulama ayrımları ve checkpoint’ler korunuyor. Test split değerlendirilmedi. Yeni eğitim, veri indirme veya APK derleme yapılmadı.
