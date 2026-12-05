# Anı Küreleri — Bağımsız ML ve EMOTIC altyapısı

7 sınıflı transfer learning model altyapısı ve veri hazırlama hattı hazırlandı.
Bu aşama gerçek eğitim, accuracy ölçümü veya çalışan duygu tahmini değildir.
Altyapı aşamalarında dataset/pretrained ağırlık indirilmedi. Mobil UI, FastAPI, Supabase ve cihazlarla
entegrasyon yoktur. A18.3 kişi bazlı şema uyumluluğu ve ön kontrol katmanıdır.

A19'da kullanıcının sağladığı gerçek EMOTIC PAMI verisi salt okunur incelendi.
Şema uyumlu; sıkı preflight veri kaynaklı geçersiz bbox'lar nedeniyle başarısızdır.
Politika gevşetilmedi, parser değiştirilmedi ve eğitim başlatılmadı.
Tam sayısal sonuçlar ve yeniden çalıştırma komutları: [A19 raporu](reports/A19.md).

## A20: derived clean manifest ve değerlendirme politikası

`data_quality.py` ve `clean_manifest.py` A19 parser'ından ayrı çalışır. Orijinal
annotation/görüntüler değişmez; mevcut parser'ın sıkı bbox politikası korunur.
Yalnız türetilmiş JSONL'de güvenli bbox clipping ve `test > val > train` hash
önceliği uygulanır. Görüntü hash'inin alt öncelikli splitteki **tüm kişileri**
çıkarılır; hiçbir kişi başka splite taşınmaz. Aynı split içindeki farklı kişiler
korunur. Üst splitte geçerli hedef etiketi bulunmasa bile hash alt splite geri verilmez.

```powershell
ml/.venv/Scripts/python.exe -u -m ani_kureleri_ml.clean_manifest --root C:/Users/hatic/Desktop/EMOTIC --output-dir ml/artifacts/A20 --workers 4 --beta 0.999
```

Kendi dataset yolunu kullan. Çıktı klasörü yeni olmalı; dataset içinde çıktı veya
mevcut dosya üzerine yazma reddedilir. `ml/artifacts/` zaten Git tarafından yok sayılır.
Çıktılar: `emotic_clean_manifest.jsonl`, `duplicate_groups.json`, `bbox_issues.json`,
`summary.json`. Son dosya yalnız yazılmış manifest bağımsız auditten geçtikten
sonra üretilir; yarım kalan çalışmanın manifestini hazır kabul etme.
JSONL bu aşamaya ait türetilmiş sözleşmedir; eski JSON adapter'ına verilmez.
Tekrar denetlemek için `audit_clean_manifest(path, dataset_root)` kullanılabilir.
Her satır bbox/original_bbox/cleaned_bbox, image hash/path, split, source, hedef
etiket, ham etiketler ve kişi kimliğini korur. Crop dosyası üretilmez.

Clipping için finite dört koordinat, pozitif alan ve gerçek görüntü boyutuyla
pozitif kesişim zorunludur. Geçersiz sıralama/zero-area kutu kurtarılmaz. Negatif
kenar veya sınır aşımı güvenli kesişime kırpılır. Keyfi bir taşma toleransı seçilmez;
bu geometrik güvenlik kontrolü, kişinin semantik olarak doğru kutulandığı garantisi değildir.
Gerçek dosya boyutu esas alınır, annotation boyutu ayrıca metadata'da korunur.

Mevcut ham accepted dataset'in yaklaşık **%84'ü joy** sınıfından oluştuğu için
**accuracy tek başına model performansını değerlendirmek için yeterli değildir.**
Gelecekte birincil metrik **Macro-F1**; ayrıca balanced accuracy, sınıf başına
precision/recall/F1 ve sabit yedi sınıf sırasıyla confusion matrix raporlanmalıdır.
Accuracy ikincil metriktir. Validation model/hiperparametre seçimi içindir;
test eğitim/karar seçimine dahil edilmeden son değerlendirmeye ayrılır.

A20 ağırlık adayları yalnız temiz **train** kişi sayılarından hesaplanır:
`1/n`, `1/sqrt(n)` ve `(1-beta)/(1-beta**n)` (`beta=0.999`, önceden seçili).
Her adayın yedi sınıf üzerindeki aritmetik ortalaması 1'e normalize edilir.
Ağırlıklar loss'a veya sampler'a uygulanmaz. Majority baseline sınıfı train'de
seçilir, test metrikleri analitik hesaplanır; eğitilmiş model sonucu değildir.
Gerçek sayımlar, ağırlıklar ve baseline: [A20 raporu](reports/A20.md).

## A21: training data contract ve smoke protokolü

Yeni eğitim girdisinin tek kaynağı A20 **clean JSONL manifest**tir.
`CleanManifestDataset` raw MAT/JSON fallback'i yapmaz. Tüm manifestte sınıf,
bbox, SHA-256 sahipliği ve split izolasyonu kontrol edilir; filtreleme sonra
yapılır. Her görüntü yüklemesinde gerçek byte hash'i doğrulanır. Bozuk/eksik,
değişmiş görüntü sessiz atlanmaz, açıklayıcı exception üretilir.

- **Person input:** cleaned bbox crop; RGB.
- **Context input:** aynı görüntünün tamamı; RGB. Kişi maskelenmez/blur edilmez.
- **Input size:** her ikisi için `[3,224,224]`, float32, ImageNet normalize.
- **Primary metric:** Macro-F1. Accuracy tek başına yeterli değildir.
- **Default initial class weighting candidate:** inverse-sqrt frequency.

`load_person_context` annotation'ın raw piksel eksenini korur; crop öncesi EXIF
transpose yapmaz. Bbox xyxy/yarı açık piksel sınırı olarak kullanılır; kesirli
kutuda sol/üst `ceil`, sağ/alt `floor` ile içe yuvarlanır. İçinde tam piksel
kalmayan crop reddedilir. Orijinal dosya ve koordinatlar değiştirilmez.
`original_bbox`, `cleaned_bbox` ve gerçek `crop_bbox` metadata'sı korunur;
orijinal alan yoksa `has_original_bbox=False` bunu belirtir. Metadata orijinal
görüntü eksenindedir; augment edilmiş 224×224 tensör üstüne doğrudan çizilmez.

Her item `person`, `context`, integer `label`, bbox metadata'sı, image path/hash,
split/source ve sample id döndürür. Batch label tipi int64'tür. `make_loaders`
manifesti bir kez doğrular; train shuffle=True, val/test shuffle=False,
drop_last=False. Başka splitten örnek yüklenmez.

Train: oranı koruyan bilinear resize + ortalanmış **letterbox** (ImageNet mean'e
yakın RGB padding), ortak %50 yatay flip, iki girdide bağımsız hafif ColorJitter
(brightness/contrast/saturation 0.1, hue 0.01), tensor ve normalize.
Context'i kaybettiren crop, rotation, perspective, grayscale yoktur. Person crop
da yeniden kesilmez. Val/test: aynı letterbox + tensor + normalize; random işlem yok.
Normalizasyon `config.GoruntuAyarlari` içinde merkezidir. Eski preprocessing
API'leri korunur; A21 eski `training_transform` hattını kullanmaz.

`input_model.create_input_model` ve `training_protocol.make_model(config)`:

- `mode="person"`: person → ResNet18 features (512) → 7 logits.
- `mode="person_context"`: person/context aynı ResNet18 backbone'unu paylaşır;
  feature concat (1024) → 7 logits.

Backbone paylaşımı iki ayrı ResNet'in ağırlık belleğini gerektirmez; ilk
karşılaştırma için daha basittir. Görünüm/context temsilleri aynı ağırlıkları
kullandığından bağımsız branch'ler kadar özelleşmez; bu bilinçli başlangıç kararıdır.
İki girdi tek batch'te backbone'dan geçirilir. Freeze modunda hem gradient'ler
hem BatchNorm istatistikleri sabittir; yalnız head eğitilebilir.

Merkezi config: `ml/configs/a21.json` / `TrainingConfig`. Seed, batch_size,
num_workers, learning_rate, weight_decay, epochs, image_size, model_mode,
class_weighting, freeze_backbone ve pretrained alanları bulunur. LR/weight-decay/
epoch değerleri **plan parametreleridir**, A21'de optimizer veya epoch döngüsü yoktur.
`none`, `inverse`, `inverse_sqrt`, `effective_number` seçilebilir; CrossEntropyLoss
ağırlıkları yalnız temiz train kişi sayılarından, sabit sınıf sırasıyla hesaplanır.
WeightedRandomSampler eklenmedi. `selection_metric=val_macro_f1`; accuracy seçimi
reddedilir, checkpoint üretilmez.

`classification_metrics` splitin tüm true/pred vektörlerinden sabit 7×7 confusion
matrix (satır gerçek, sütun tahmin), sınıf başına precision/recall/F1/support,
Macro-F1, balanced accuracy ve accuracy üretir. Macro-F1 yedi sınıfın ortalaması,
zero-division değeri 0'dır; balanced accuracy gerçek desteği olan sınıfların recall
ortalamasıdır. Batch Macro-F1'lerinin ortalamasını split metriği olarak kullanma.
A20 majority baseline referansı `metrics.A20_MAJORITY_BASELINE` içinde saklanır;
gerçek smoke'ta model performans metriği hesaplanmaz.

Reproducibility: Python/NumPy/PyTorch seed, split başına DataLoader generator,
worker seed, deterministic algorithms ve kapalı cuDNN benchmark. Windows'ta
default num_workers=0; worker fonksiyonları/transforms pickle edilebilir, çoklu
worker kullanırken modül girişindeki `if __name__ == "__main__"` korunmalıdır.
CUDA için CUBLAS workspace ayarı da hazırlanır; deterministik alternatifi olmayan
işlem hata verebilir. Farklı PyTorch/CUDA sürümü, platform veya CPU/GPU arasında
bit düzeyinde aynı sonuç garantisi yoktur; GPU smoke bu aşamada çalıştırılmadı.
[PyTorch 2.11 reproducibility açıklaması](https://docs.pytorch.org/docs/2.11/notes/randomness.html).

Yalnız teknik smoke (proje kökünden):

```powershell
ml/.venv/Scripts/python.exe -u -m ani_kureleri_ml.smoke --root C:/Users/hatic/Desktop/EMOTIC --manifest ml/artifacts/A20/emotic_clean_manifest.jsonl --config ml/configs/a21.json --output ml/artifacts/A21/smoke.json
```

Mevcut output üzerine yazılmaz; tekrar çalıştırırken yeni bir JSON yolu seç.
Smoke config'te `pretrained=False` zorunludur; ağırlık indirilmez. CPU'da bir
train/val/test batch'i yüklenir, iki modda aynı **tek train batch** ile forward,
weighted loss ve backward kontrol edilir. Optimizer step, epoch, checkpoint,
test tuning veya gerçek model accuracy/F1 yoktur. Sonuç: [A21 raporu](reports/A21.md).

## A22: ilk gerçek person-only baseline

`configs/a22.json` / `train.A22Config`: ImageNet pretrained ResNet18, person modu,
frozen backbone ve BatchNorm, yalnız 3591 head parametresi için AdamW,
lr=0.001, weight_decay=0.0001, inverse-sqrt weighted CE, seed=42, batch=32,
en çok 20 epoch. CUDA varsa kullanılır; bu makinedeki mevcut torch CPU build'idir.
CUDA batch probe OOM verirse örnekleri azaltmadan 16'ya düşüş config'e kaydedilir.
AMP kullanılmaz. A21 augmentasyonu/input sözleşmesi değiştirilmez.

```powershell
# ML ortamına grafik ekstra bağımlılığı:
python -m pip --python ml/.venv install -e "./ml[test,mat,train]"
ml/.venv/Scripts/python.exe -u -m ani_kureleri_ml.train --root C:/Users/hatic/Desktop/EMOTIC --manifest ml/artifacts/A20/emotic_clean_manifest.jsonl --audit ml/artifacts/A20/verification.json --config ml/configs/a22.json --output-dir ml/artifacts/A22
```

Çıktı klasörü yeni olmalı. Bu komut gerçek eğitim başlatır; A21 smoke komutundan
farklıdır. Pretrained ağırlık yalnız resmî torchvision mekanizmasıyla alınır;
indirme/yükleme başarısızsa random initialization fallback'i yoktur. Cache dosya
SHA-256 prefix'i ve tüm backbone parametreleri/BN istatistikleri resmî state ile
karşılaştırılır. Eski resmî checkpoint'te bulunmayan `num_batches_tracked`
sayaçlarının yalnız sıfır değerli başlangıcı kabul edilir. Cache
`ml/artifacts/pretrained/` altındadır, Git tarafından yok sayılır.
[Torchvision ResNet18 ağırlık sözleşmesi](https://docs.pytorch.org/vision/0.26/models/generated/torchvision.models.resnet18.html).

Train ve val loss/accuracy/Macro-F1/balanced accuracy her epoch hesaplanır;
validation sınıf başına precision/recall/F1 ve confusion matrix de history'ye yazılır.
Weighted CE epoch loss'u batch boyutu değil **hedef weight toplamıyla** birleştirilir.
En yüksek validation Macro-F1 checkpoint'i `best_model.pt` olarak saklanır.
Early stopping patience=5, min_delta=0.0001; min_delta checkpoint seçimindeki
küçük gerçek iyileşmeleri gizlemez, yalnız patience sıfırlamasını belirler.

Training sırasında test Dataset/DataLoader oluşturulmaz. Manifestte test
metadata'sı yalnız hash izolasyonu/toplam sayım kontrolü için okunur. En iyi
checkpoint kilitlendikten sonra validation yeniden doğrulanır, test loader ilk kez
oluşturulur ve **bir** final test değerlendirmesi yapılır. Sonuçlara göre yeniden
eğitim/tuning yapılmaz. Aynı output üstüne yeni deney başlatma reddedilir;
`test_evaluation_started.json` tek final test çağrısını ayrıca işaretler.

Teknik kesintide, test değerlendirmesi henüz başlamadıysa aynı komuta `--resume`
eklenebilir. Tek `best_model.pt` artık optimizer, Python/NumPy/PyTorch RNG,
DataLoader generator, selection/patience ve o epoch'a kadarki history durumunu da
taşır. Best epoch'tan sonraki kesilmiş/bad epoch'lar aynı durumdan yeniden oynatılır;
bu yöntem başka bir model checkpoint'i üretmez. Config/manifest/ortam değişmişse,
test başlamışsa veya eski checkpoint optimizer/RNG içermiyorsa resume reddedilir.
14 Kasım'daki ilk süreç 4. epoch validation sırasında kesildi; eski checkpoint
resume durumu içermediğinden çıktıları `ml/artifacts/A22_interrupted_20261114/`
altında korunup 15 Kasım'da aynı seed ve hyperparametrelerle teknik yeniden
başlatma yapıldı. Önceki test değerlendirmesi yoktu; sonuçlar tuning için kullanılmadı.
15 Kasım süreci 5 epoch tamamlandıktan sonra 6. epoch başında da kesildi.
16 Kasım'da 4. epoch best checkpoint'indeki tam optimizer/RNG durumundan devam
edildi; 5. epoch aynı durumla yeniden oynatılır. Önceki history
`history_before_resume_20261116.json` içinde korundu. Test hâlâ başlamamıştı.
16 Kasım öğlen kontrolünde süreç 10. epoch sırasında kesilmiş bulundu; test
başlamadığı için aynı deney 8. epoch best checkpoint'inden yeniden devam etti.
Bu devam olayının zamanı ve history yedeği `resume_events.jsonl` içinde kayıtlıdır.
16 Kasım akşam kontrolünde 14. epoch sırasında durmuş süreç, test başlamadan önce
13. epoch best checkpoint'indeki optimizer/RNG durumundan sürdürüldü.

Git'in yok saydığı A22 çıktıları: config snapshot, `progress.log`, `history.json`,
yalnız best checkpoint, `final_validation.json`, `final_test.json`, validation/test
confusion matrix PNG ve JSON dosyaları, `result.json`. Dataset dosyaları değişmez.
Sanity: 6366/2106/3771 kişi; doğrulanmış A20 manifest hash'i, sıfır leakage/bbox
hatası, merkezi sınıf sırası, gerçek pretrained state ve freeze kontrol edilir.
Final checkpoint/backbone, logits, loss ve gradient için NaN/Inf kontrolleri vardır.
16 Kasım 2026: deney **18 epoch** sonunda erken durdu; best epoch **13**.
Best validation Macro-F1 **0.19269334**, tek final test Macro-F1 **0.18568572**,
test balanced accuracy **0.18489230**. Majority baseline'a göre Macro-F1 farkı
**+0.05737517**; azınlık sınıflarında başarı sınırlı, shame için doğru pozitif yok.
ML testleri **206 passed**; önceki 177 test korundu. Kesintiler, tüm metrikler,
sınıf sonuçları ve artifact yolları [A22 raporunda](reports/A22.md) bulunur.

## A23: person+context validation karşılaştırması

`configs/a23.json` / `train_context.A23Config`: aynı ImageNet pretrained ResNet18
person crop ve full-image context için paylaşılır; iki 512 boyutlu feature
birleştirilir. Backbone ve BatchNorm frozen; yalnız 7175 head parametresi eğitilir.
A21 RGB / 224×224 / letterbox / normalization / hafif augmentation korunur.
A22 gibi seed=42, AdamW lr=0.001, weight_decay=0.0001, inverse-sqrt weighted CE,
max 20 epoch, patience=5, min_delta=0.0001, seçim validation Macro-F1 kullanılır.
Batch **16** seçildi; A22'nin 32 batch'inden farkı karşılaştırmanın bir sınırlamasıdır.

```powershell
ml/.venv/Scripts/python.exe -u -m ani_kureleri_ml.train_context --root C:/Users/hatic/Desktop/EMOTIC --manifest ml/artifacts/A20/emotic_clean_manifest.jsonl --audit ml/artifacts/A20/verification.json --a22-reference ml/artifacts/A22 --config ml/configs/a23.json --output-dir ml/artifacts/A23
```

Komut gerçek eğitim başlatır; çıktılar yeni `ml/artifacts/A23/` klasörüne yazılır.
Bu aşamada **test Dataset/DataLoader, test evaluation ve test confusion matrix
yoktur**. Tüm splitlerin manifest metadata'sı yalnız hash izolasyonu/sayım için
okunur. Loader ve epoch girişleri train/val dışındaki splitleri reddeder.
A22 referansı yalnız `config.json`, `history.json`, `final_validation.json`
dosyalarından alınır; A22 test metrikleri veya `result.json` okunmaz.

Başlangıçta device, torch/torchvision ve available RAM raporlanır. CPU'da iki
görünüm forward edildiğinden A22'den uzun sürebilir. Bilgisayarın açık ve şarjda
kalması önerilir. Kesintide aynı komuta `--resume` eklenebilir; best checkpoint'in
optimizer/RNG/loader/history durumu korunur, best sonrasındaki turlar yeniden
oynatılır. Tamamlanmış deneyin üstüne resume yapılmaz; config, veri hash'leri,
ortam ve A22 validation referansı değişirse devam reddedilir.

En yüksek validation Macro-F1 modeli `best_model.pt`, her epoch metrikleri
`history.json`, tam ayarlar `config.json`, son validation `final_validation.json`
ve yalnız validation confusion matrix PNG/JSON olarak kaydedilir. `result.json`
A22 validation farklarını, her sınıf precision/recall/F1 değişimini ve overfitting
gap karşılaştırmasını içerir. Bu dosyalar ve orijinal dataset Git'e eklenmez.

17 Kasım 2026: A23 **8 epoch** sonunda erken durdu; best epoch **3**.
Validation Macro-F1 **0.16688708**, balanced accuracy **0.19729819**, accuracy
**0.73076923**. A22 validation Macro-F1 farkı **-0.02580626**; context bu deneyde
genel başarıyı artırmadı. Test evaluation sayısı **0**. **228 test geçti**;
önceki 206 test korundu. Sınıf sonuçları, karşılaştırma sınırları ve artifact
yolları [A23 raporunda](reports/A23.md) bulunur.

## A24: person-only effective-number weighting

`configs/a24.json` / `train_effective.A24Config`, A22 person-only ResNet18 ve
training policy'sini korur. Tek deneysel fark `class_weighting=effective_number`,
beta=0.999'dur. Seed=42, batch=32, AdamW lr=0.001, weight_decay=0.0001,
max 20 epoch, patience=5, min_delta=0.0001, frozen backbone/BatchNorm ve A21
transformları aynıdır. Yalnız 3591 classification head parametresi eğitilir.

```powershell
ml/.venv/Scripts/python.exe -u -m ani_kureleri_ml.train_effective --root C:/Users/hatic/Desktop/EMOTIC --manifest ml/artifacts/A20/emotic_clean_manifest.jsonl --audit ml/artifacts/A20/verification.json --a22-reference ml/artifacts/A22 --config ml/configs/a24.json --output-dir ml/artifacts/A24
```

Gerçek eğitim başlatır. Başlangıçta A22 config'iyle farkların yalnız deney adı ve
weighting olduğu doğrulanır. A20 train sınıf sayılarından hesaplanan tam hassasiyetli
effective-number ağırlıkları, merkezi sınıf sırası ve istenen yuvarlanmış değerlerle
karşılaştırılır. Ağırlıklar float32 ve modelin device'ında olmalıdır.
Pretrained indirme başarısızlığında random initialization fallback'i yoktur.

A23'te doğrulanmış validation-only döngü, A22'nin person-only model/loss/optimizer
ve checkpoint yardımcılarını kullanır. Test Dataset/DataLoader/evaluation veya test
confusion matrix oluşturulmaz; tüm split metadata'sı yalnız izolasyon/sayım sanity
kontrolü içindir. A22 referansı config/history/final_validation ile sınırlıdır.

En yüksek validation Macro-F1 checkpoint'i, config snapshot, history, final validation,
validation confusion PNG/JSON ve A22 farkları `ml/artifacts/A24/` içine yazılır;
Git tarafından yok sayılır. Teknik kesintide aynı komuta `--resume` eklenebilir:
best checkpoint optimizer/RNG/loader durumundan devam edilir. Tamamlanmış deneyde
resume ve ayar/veri değişikliği reddedilir. Orijinal EMOTIC read-only kalır.
A22 ve A24 weighted loss'ları farklı ağırlık kullandığından doğrudan aynı objective
olarak karşılaştırılmaz; ana karar metriği validation Macro-F1'dır.

17 Kasım ilk A24 süreci 7. epoch sırasında kesildi. 20 Kasım best epoch 4
model/optimizer/RNG/loader durumundan aynı config ile devam edildi. Önceki history
yedeği ve devam kaydı artifact klasöründe korunur; bu aşamada test değerlendirilmez.

20 Kasım 2026: A24 **9 epoch** sonunda erken durdu; best epoch **4**.
Validation Macro-F1 **0.17462969**, balanced accuracy **0.19869311**, accuracy
**0.62678063**. A22'ye göre Macro-F1 farkı **-0.01806365**. Disgust, sadness ve
fear F1 artışları, joy/anger kayıplarını telafi etmedi; shame recall/F1 sıfır kaldı.
A22 daha iyi validation referansı olarak korunur. **250 test geçti**, önceki 228
test korundu; test evaluation sayısı **0**. Kesinti/resume, sınıf metrikleri ve
artifact yolları [A24 raporunda](reports/A24.md) bulunur.

## A25: A22 validation kararlılığı, seed 42 / 123 / 2026

A22 person-only / ImageNet / frozen backbone ve BatchNorm / inverse-sqrt policy
korunur. Batch=32, AdamW lr=0.001, weight_decay=0.0001, max 20 epoch, patience=5,
min_delta=0.0001, A21 transformları ve validation Macro-F1 seçimi aynıdır.
Tek değişken random seed'dir; Python/NumPy/PyTorch ve DataLoader seed'leri uygulanır.

```powershell
ml/.venv/Scripts/python.exe -u -m ani_kureleri_ml.train_seeds --root C:/Users/hatic/Desktop/EMOTIC --manifest ml/artifacts/A20/emotic_clean_manifest.jsonl --audit ml/artifacts/A20/verification.json --a22-reference ml/artifacts/A22 --config ml/configs/a25.json --output-dir ml/artifacts/A25
```

Seed 42 yeniden eğitilmez. A22 config, manifest/annotation hash'leri, A20 audit,
inverse-sqrt weights, checkpoint metadata/finite state ve best validation/history
uyumu doğrulanır. Pretrained cache hash'i kontrol edilir. Yalnız best checkpoint,
history ve validation çıktıları allowlist üzerinden `seed_42/` içine kopyalanır;
her kopya SHA-256 ile doğrulanır. Seed 42 checkpoint'i özgün A22 metadata'sını
korur; `seed_42/config.json` ve `result.json` kaynak/reuse bilgisini ayrıca saklar.
A22 `result.json` veya test çıktılarına erişilmez.

Seed 123 ve 2026 sırayla, bağımsız ImageNet başlangıçlarından eğitilir; A22'nin
eğitilmiş head'i devralınmaz. Mevcut resmî pretrained cache yeniden kullanılır.
Her seed'in best checkpoint, config, history, validation confusion ve sonucu
`ml/artifacts/A25/seed_<seed>/` altındadır; dosyalar Git tarafından yok sayılır.
Tamamlandığında `aggregate.json` üç seed için mean/std/min/max, per-class F1
mean/std ve shame recall/F1 değerlerini saklar. Std, **örnek standart sapmasıdır
(ddof=1, n=3)**. Kararlılık için sayısal bir eşik veya otomatik etiket üretilmez.

Bu aşamada test Dataset/DataLoader/evaluation yoktur. Tüm splitlerin manifest
metadata'sı yalnız izolasyon/sayım sanity kontrolleri için okunur. Teknik kesintide
aynı komuta `--resume` eklenir: tamamlanan seed'ler tekrar eğitilmez; kesilen seed
best optimizer/RNG/loader durumundan devam eder ve history yedeği korunur.
Config/veri/kaynak hash uyumsuzluğu ve test kullanımı açık hata üretir.

Eğitim bitip yalnız son validation kesilmişse `--resume`, tamamlanmış history'nin
sırasını, selection/patience durumunu ve best checkpoint prefix'ini doğrular;
eğitim epoch'larını tekrar çalıştırmadan final validation ve sonuç yazımını tamamlar.

A25 tamamlandı: seed 42 A22'den yeniden kullanıldı; seed 123 **11 epoch / best 6**,
seed 2026 **13 epoch / best 8** ile tamamlandı. Validation Macro-F1 ortalaması
**0.18968532**, örnek std **0.00360286** (ddof=1, n=3), min/max
**0.18569243 / 0.19269334**. Best validation Macro-F1 bakımından
**A22 performance appears stable**; sınıf bazındaki sonuçlar daha değişkendir.
Shame recall/F1 yalnız seed 2026'da sıfırdan farklıdır (0.025 / 0.02439024).
**286 test geçti**; önceki 250 test korundu. Test evaluation sayısı **0**.
Tüm seed/aggregate metrikleri, sınırlamalar ve kesinti kayıtları
[A25 raporunda](reports/A25.md) bulunur. A26 sonuçları aşağıdaki bölümdedir.

## A26: minority-class validation hata analizi

Bu aşama **training/fine-tuning yapmaz**. A25 seed 42/123/2026 best checkpoint'leri,
hash'leri doğrulandıktan sonra yalnız A20 clean manifestin 2106 validation kaydında
çalıştırılır. Train/test satırları split kontrolünde atlanır; bu görüntülerin yolu
çözümlenmez ve görüntüleri yüklenmez. A21 val transformu, person-only mimari ve
checkpoint parametreleri korunur. Eval + inference_mode, kapalı gradients ve
inference öncesi/sonrası state digest kontrolü kullanılır.

```powershell
ml/.venv/Scripts/python.exe -u -m ani_kureleri_ml.validation_errors --root C:/Users/hatic/Desktop/EMOTIC --manifest ml/artifacts/A20/emotic_clean_manifest.jsonl --models ml/artifacts/A25 --output-dir ml/artifacts/A26
```

`ml/artifacts/A26/` altında her seed için raw/row-normalized confusion PNG/JSON,
örnek bazında probability/confidence kayıtları, ortak doğru/yanlış grupları,
majority/no-consensus, bbox istatistikleri ve tüm 40 shame örneğinin CSV tablosu
üretilir. Üç farklı tahmin no-consensus olur; keyfi tie-break uygulanmaz.
Softmax max confidence kalibre edilmiş doğruluk olasılığı değildir. `>=0.90`
yalnız yüksek confidence hata raporu için sabit betimleyici eşiktir; modele veya
karar kuralına uygulanmaz. Confidence pooled istatistikleri sample-seed
kararlarıdır; aynı örnek üç kez yer aldığından bağımsız örnek sayılmaz.

Audit seçiminde her minority sınıfın tüm modellerce yanlış örneklerinden 5
(shame için 10), en az bir modelce doğru örneklerinden en çok 3 alınır. Seçim,
temiz bbox area-ratio sıralamasına eşit aralıklarla yayılır; küçük seçili audit
seti tüm veri için temsil gücü veya etiket hatası kanıtı sayılmaz. Gridlerde native
person crop ve konum gösteren context thumbnail bulunur; model yalnız person
girdisini kullanır. Dataset/annotation/model değiştirilmez, relabeling yapılmaz.
Görsel yorumlar yalnız doğrudan gözlemlenen özelliklere dayanır.

Kesintide aynı komuta `--resume` eklenebilir: provenance değişmemişse tamamlanmış
seed prediction kayıtları yeniden kullanılır. Ham EMOTIC ve büyük çıktıların
Git ignore kuralları korunur.

A26 tamamlandı: üç seed için 2106 validation tahmini A25 confusion sayımlarını
birebir yeniden üretti. 47 örnek / 13 grid görsel olarak incelendi. Shame
örneklerinin 39/40'ı üç modelde de yanlış; joy tahmin oranı seed sırasıyla
%75 / %80 / %85. Tam 40 örnek tablosu, sınıf bazında confidence/bbox/consensus
ve sınırlı nedensellik yorumu [A26 raporunda](reports/A26.md) bulunur.
**304 test geçti**; önceki 286 test korundu. Eğitim/test evaluation yapılmadı,
dataset ve checkpoint hash'leri değişmedi. A27 yalnız önerildi, başlatılmadı.

## A27: kontrollü layer4 fine-tuning

Her seed (42/123/2026) ImageNet ResNet18 başlangıcından, seed ile yeni başlatılmış
head ile eğitilir; A22/A25 checkpoint'leri başlangıç olarak yüklenmez. Yalnız
layer4 convolution parametreleri ve head trainable; diğer backbone parametreleri
ve tüm BatchNorm affine/running state frozen/eval kalır. AdamW iki grup kullanır:
head lr=0.001, layer4 lr=0.0001, weight decay=0.0001. Batch32, inverse_sqrt,
önceki transformlar, max20/patience5/min_delta0.0001 ve validation Macro-F1
seçimi korunur. Başka augmentation, sampler, loss veya mimari deneyi yapılmaz.

```powershell
ml/.venv/Scripts/python.exe -u -m ani_kureleri_ml.train_layer4 --root C:/Users/hatic/Desktop/EMOTIC --manifest ml/artifacts/A20/emotic_clean_manifest.jsonl --audit ml/artifacts/A20/verification.json --baseline ml/artifacts/A25 --output-dir ml/artifacts/A27
```

Yalnız train/val manifest kayıtları parse edilir; test kayıtları görüntü yolu
çözümlemesinden önce atlanır. Eğitim öncesi gerçek train batch'inde stepsiz
gradient kontrolü yapılır ve RNG/loader durumu geri yüklenir. Her epoch sonunda
frozen/BN hash'leri doğrulanır; layer4 ve head değişimi kontrol edilir.
`best_model.pt` validation seçimi içindir; `last_model.pt` son tamamlanan epoch'un
optimizer/RNG/loader state'ini tutar. Kesintide aynı komuta `--resume` eklenir;
tamamlanan seed tekrar eğitilmez, tamamlanmamış epoch son kayıt noktasından
yeniden işlenir. Başlangıç/protokol/hash uyuşmazlığında işlem durur.

`ml/artifacts/A27/seed_*/` altında config, gradient doğrulaması, history,
checkpoint, best validation ve raw/normalized confusion çıktıları saklanır.
`aggregate.json` ddof=1 sample std, per-class F1/recall ve A25 ile seed bazında
karşılaştırmaları içerir. Dataset/checkpointler Git ignore kapsamındadır.
Test değerlendirmesi ve A28 otomatik başlatılmaz.

## A28: uygulama inference MVP

Sabit A22 seed42 person-only checkpoint ile tek sefer yüklenen CPU inference
servisi ve JWT korumalı `POST /v1/ml/predict` hazırdır. Ham kişi kırpımı ve
`X-Input-Kind: person_crop` gerekir; tam sahne veya otomatik detector yoktur.
Görüntüye bağlı kalıcı prediction ve ayrı kullanıcı feedback uçları eklenmiştir.
DB migration, kurulum ve React Native/BLE sözleşmesi [A28 raporunda](reports/A28.md).
A27 sonucu beklenmez, A27 checkpoint kullanılmaz. A28 eğitim/test evaluation yapmaz.

## A29: dengeli örnekleme ve yerel fotoğraf karşılaştırması

A29, A20 train/validation verisinde yalnız seed 42 ile çalışır. Train
örnekleri ters sınıf frekansıyla ve yerine koyarak çekilir; CrossEntropy
ağırlıksızdır. Validation dağılımı korunur. Epoch kayıtları, en iyi
checkpoint ve sonuçlar `ml/artifacts/A29/` altında tutulur.

```powershell
ml/.venv/Scripts/python.exe -u -m ani_kureleri_ml.train_balanced --root C:/Users/hatic/Desktop/EMOTIC --manifest ml/artifacts/A20/emotic_clean_manifest.jsonl --output ml/artifacts/A29
```

A27 veya başka ağır eğitim çalışırken komutu başlatmayın. Aynı komut kesinti
sonrası son kaydedilen epoch'tan sürer. Tamamlanmış A29 yeniden eğitilmez.

Kişi kırpımlarını Git deposunun dışında bir klasöre koyun. Her dosyada ilgili
kişinin kırpıldığını kontrol ettikten sonra:

```powershell
ml/.venv/Scripts/python.exe -m ani_kureleri_ml.compare_photos "C:/yerel/kisi-kirpimlari" --person-crops
ml/.venv/Scripts/python.exe -m ani_kureleri_ml.compare_photos "C:/yerel/kisi.jpg" --person-crops --expected anger
```

A29 henüz tamamlanmadıysa A22 ile denemek için `--a22-only` eklenebilir.
Klasör için `--expected-json` ile örneğin `{"kisi.jpg":"anger"}` biçiminde
etiketler verilebilir. Her model bir kez yüklenir. Araç yedi skoru ve isteğe
bağlı etiketi Git dışında kalan `ml/artifacts/A29/` altındaki CSV'ye yazar;
fotoğraflar yerinde okunur ve eğitim verisine eklenmez.

Mobilde analiz ekranından kayıtlı fotoğrafı bul, galeriden aynı fotoğrafı
seç ve ilgili kişiyi kırp. Uygulama kırpımı göndermeden önce önizleme gösterir.
Güven skoru %60 altındaysa “Tahmin belirsiz” gösterilir. Bu geçici arayüz
eşiği kalibrasyon sonucu değildir. Kayıtlı tahmin ve kullanıcı onayı A28'in
fotoğraf endpoint'lerinde ayrı tutulur. Bir BLE aktarımı bağlandığında
`onaylananDuyguyuGonder` geri çağrısı yalnız kaydedilmiş seçimi büyük harfli
komut olarak alır. Bu projede çalışan bir BLE taşıyıcısı henüz bağlı değildir.

## Kurulum (proje kökünden, PowerShell)

Python 3.12–3.14 ile backend'den ayrı `ml/.venv` kullanılır. Bu makinede Python
3.13 ve CPU paketleri kurulmuştur; GPU gerekmez.

```powershell
python -m venv ml/.venv
ml/.venv/Scripts/python.exe -m pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cpu
ml/.venv/Scripts/python.exe -m pip install -e "./ml[test,mat,train]"
ml/.venv/Scripts/python.exe -m pytest ml/tests -q
```

Kurulum internete ihtiyaç duyar, testler duymaz. Windows Store Python ensurepip
geçici klasör izin hatasında yazılabilir geçici klasör veya sistem pip'inden
`python -m pip --python ml/.venv install pip` kullanılabilir.
`requirements-tested.txt` test edilen ortamın tam sürümlerini içerir.
SciPy yalnız isteğe bağlı `[mat]` ekstra bağımlılığıdır; MAT dosyalarını güvenilir
biçimde açmak için kullanılır. JSON yolu SciPy gerektirmez. Tüm testler için
`[test,mat,train]` kurulur. OpenCV/scikit-learn eklenmedi; backend ortamı değiştirilmedi.

## Merkezi sınıf sözleşmesi: emotions.py

| Index | Model | Türkçe | EMOTIC |
|---|---|---|---|
| 0 | anger | Öfke | Anger |
| 1 | shame | Utanç | Embarrassment |
| 2 | joy | Neşe | Happiness |
| 3 | disgust | Tiksinti | Aversion |
| 4 | sadness | Üzüntü | Sadness |
| 5 | surprise | Şaşkınlık | Surprise |
| 6 | fear | Korku | Fear |

Tuple ve MappingProxyType ile sabit tutulur. `alexithymia` model sınıfı değildir;
ileride backend fallback'i olabilir. Bu aşamada fallback üretilmez.
Embarrassment→shame ve Aversion→disgust proje etiket eşleştirmeleridir;
evrensel psikolojik eşdeğerlik iddiası değildir.

## Preprocessing ve ResNet18

Validation/inference: EXIF yönü → RGB → kısa kenar 256 bilinear resize → merkez
224×224 crop → float32 tensor → ImageNet mean `(0.485, 0.456, 0.406)` ve std
`(0.229, 0.224, 0.225)`. Validation random değildir. Training hattında ayrıca
RandomResizedCrop, yatay flip, ±8 derece dönüş ve hafif ColorJitter vardır.

`create_model(weights=None, freeze_backbone=True)` gerçek torchvision ResNet18'i
sarar, `fc` katmanını `Linear(512,7)` yapar. `model.fc` son katmana erişir;
state_dict anahtarları `backbone.*` ile başlar. Çıktı logits'tir, tahmin/güven
kararı değildir. `weights=None` çevrimdışı çalışır. İleride açıkça
`weights=ResNet18_Weights.IMAGENET1K_V1` seçilirse ImageNet ağırlığı kullanılabilir;
önbellekte yoksa torchvision indirebilir. Bu aşamada ağırlık indirilmedi.

Freeze=True: backbone gradient'leri kapalı, yeni fc eğitilebilir. `train()`
çağrısında da backbone BatchNorm istatistikleri sabittir. Freeze=False: tüm
parametreler eğitilebilir. `eval()` iki modda da korunur. Gerçek forward-pass
smoke testi rastgele `(2,3,224,224)` batch için `(2,7)` çıktıyı kontrol eder;
bu prediction veya accuracy değildir. Gradient testi de unit testtir; optimizer
adımı, eğitim döngüsü, checkpoint veya eğitilmiş model yoktur.

## Dataset adapter sözleşmesi ve sınırı

A18.1–A18.3 sırasında gerçek EMOTIC sağlanmamıştı. `ml/data` yalnız `.gitkeep` içerir ve Git'ten hariçtir;
dataset/annotation dosyalarını repoya commit etme. EMOTIC gerçek bağlam içeren
fotoğraflarla yedi sınıflı baseline hazırlamak için hedeflenmektedir.

A18.3 `emotic.py` iki katman içerir: `load_emotic_mat(path)` SciPy `loadmat` ile
`simplify_cells=True` kullanır; `parse_emotic(raw, dataset_root, strict=False)`
Python/Mapping/list/numpy kaplarını normalleştirir. MATLAB v7.3/HDF5 desteklenmez.
Yalnız açık named-field sözleşmesi desteklenir; positional indeks tahmin edilmez:

- Flat kayıt: `image_path`, `categories`, `split`, opsiyonel `bbox`.
- Split kökü: `train/val/validation/test` → `filename`, opsiyonel `folder`, `person`.
- Train kişi extraction: `annotations_categories` (veya basit `categories`) kullanılır.
  Yalnız eski minimal fixture uyumluluğu için tek `combined_categories` alanı da kabul edilir.
- Val/test: `combined_categories` varsa boş olsa bile belirleyicidir. Raw annotator
  listeleriyle birleştirilmez, yeni consensus uydurulmaz. Raw kategoriler metadata'da
  `annotator_labels` olarak saklanır. Önceden normalize `categories` basit fixture'ları
  korunur; yalnız raw annotator alanı olan val/test kaydı hata verir.
- `EmoticSample`: `image_path`, `label`, `split`, `bbox`, `raw_labels`, `skip_reason`.
  Koordinatlar `(x1,y1,x2,y2)` olarak değiştirilmeden saklanır, crop yapılmaz.
  Yeni metadata: `person_index`, `image_record_index`, `image_size`, `category_source`,
  `annotator_labels`. `raw_labels`, seçilen annotation kaynağının etiketleridir.
- `0 hedef → empty/unsupported skip`, `1 hedef → kabul`, `2+ → multilabel skip`.
  Case-sensitive mapping mevcut `emotions.py`dan gelir. Non-strict hedef dışı
  etiketleri sayar/atlar; strict mod bunlara anlamlı hata verir.
- `validation→val`, diğer split'ler aynı kalır. Random split veya shuffle yapılmaz.

```python
from ani_kureleri_ml.emotic import load_emotic_mat, parse_emotic_layout, export_manifest

samples = parse_emotic_layout(load_emotic_mat(annotation_path), dataset_root)
export_manifest(samples, dataset_root, output_manifest_path)
```

Bu argümanlar gerçek dosyalar sağlandığında verilir; kullanıcıya özel sabit yol yoktur.
Export kabul edilen her kişiyi ayrı JSON satırı olarak saklar. Aynı fotoğrafta farklı
bbox ve duygular geçerlidir; image conflict sayılmaz. `sample_level=person`, kimlikler
ve bbox korunur; mevcut çıktı üzerine yazılmaz. Model girdisinde kişi crop'u henüz
yapılmadığından eğitim öncesi kişi/context girdisi ayrıca kararlaştırılmalıdır.

Gerçek annotation şeması A19'da dosya üzerinden doğrulandı. Alan adları mevcut
sözleşmeyle uyumlu bulundu; bilinmeyen şema hata vermeye devam eder.

`EmoticDataset(root, annotations=None, split=None, transform=None)`:

- Varsayılan manifest `root/annotations.json`; alternatif JSON veya `.mat` yolu verilebilir.
- JSON liste içindeki nesne alanları: `image_path: str`, `labels: list[str]`,
  opsiyonel `split: train|val|test|unspecified`.
  Dönüştürücü ayrıca `label` ve `bboxes` yazar; adapter bbox'ları saklar, mevcut
  `labels` tabanlı hedef belirleme davranışı değişmez.
- Görüntü yolu dataset köküne göre relatiftir. Mutlak yol, `..` ve kök dışına
  çıkan symlink reddedilir. Etiket adları orijinal büyük/küçük harfleriyle kullanılır.
- Eski düz JSON'da görüntü/split birleştirmesi korunur. Yeni person manifesti ve MAT
  girişinde her kişi ayrı kalır; aynı sample kimliğiyle çelişen JSON satırı reddedilir.
  Eski açık `to_image_annotations()` özet helper'ı uyumluluk için durur; yeni
  dataset/audit/export akışı onu kullanmaz, `to_person_annotations()` kullanır.
- Tam bir benzersiz hedef varsa alınır; hedef dışı etiketler yanında tek hedef
  kabul edilir. Birden fazla hedef `ambiguous` raporlanıp dışlanır; sıfır hedef
  de dışlanır. Rastgele label/fallback yoktur, yüz/kişi crop'u üretilmez.
- Klasör/manifest/uygun görüntü yoksa DatasetNotReadyError; format bozuksa
  DatasetFormatError. Eksik dosya doluymuş gibi kabul edilmez.

Özgün split bilgileri korunur; kişi veya görüntü bazında yeniden bölme yapılmaz.

## Expected EMOTIC layout

```text
<root>/
├── emotic/
│   ├── ade20k/
│   ├── emodb_small/
│   ├── framesdb/
│   └── mscoco/
└── Annotations/
    └── Annotations.mat
```

`parse_emotic_layout(raw, root)` görüntüyü `root/emotic/folder/filename` olarak
çözer. Eski genel `parse_emotic(raw, image_root)` sözleşmesi korunur. MAT okuyan
dataset/audit, kökte `emotic/` ve `Annotations/` varsa standart layout'u tanır.
Mutlak kullanıcı yolu sabitlenmez; traversal ve kök dışı symlink reddedilir.

Image size `n_row/n_col` veya `width/height` adlı alanlardan, ayrıca açık `[width,height]`
vektör sözleşmesinden okunur. Bbox dört finite koordinat ve `x2>x1, y2>y1` gerektirir.
Bilinen image size dışına çıkan veya matris biçimindeki bbox hata verir, clamp edilmez.
Gerçek layout kişi kaydında bbox zorunludur; eski flat fixture'da opsiyonel kalır.

Gerçek veri geldiğinde ilk adım eğitim değildir:

```powershell
ml/.venv/Scripts/python.exe -m ani_kureleri_ml.dataset_audit --root ml/data/emotic --inspect
ml/.venv/Scripts/python.exe -m ani_kureleri_ml.dataset_audit --root ml/data/emotic --preflight
ml/.venv/Scripts/python.exe -m ani_kureleri_ml.dataset_audit --root ml/data/emotic --annotations ml/data/emotic/Annotations/Annotations.mat
```

Buradaki root'u gerçek dataset konumuyla değiştir. `inspect_emotic_mat(path)` yalnız
split/record/person sayıları ile ilk kayıtların alan adlarını döndürür, değerleri dump
etmez. `validate_emotic_layout(root)` dört kaynak klasörünü, annotation dosyasını,
train/val/test anahtarlarını, şema/bbox doğruluğunu ve en az bir parse edilebilir
kaydı kontrol eder. Eksik dosya sayısını raporlar; görüntü okunabilirliği sonraki
audit'te doğrulanır. Preflight başarısı eğitim/veri kalitesi onayı değildir.

## Audit ve duplicate/hash

```powershell
ml/.venv/Scripts/python.exe -m ani_kureleri_ml.dataset_audit --root ml/data/emotic
# Gerçek annotation geldiğinde: --annotations gerçek/Annotations.mat ekle.
```

Dataset yoksa `EMOTIC dataset bulunamadı.` ve exit code 2 döner. Audit dosya/etiket
değiştirmez, split oluşturmaz. Rapor alanları:

- `total_samples`: eski JSON'da görüntü/split; yeni MAT/person manifestinde kişi örnek sayısı.
- `class_counts`: tek hedefli annotation sayıları; `eligible_counts`: ayrıca
  dosyası okunabilen tek hedefli örnekler. `missing_classes`: eligible sayısı sıfır.
- `unmapped_labels`, `ambiguous_count`, `no_target_count`.
- `unreadable_image_count`, `unreadable_images`: eksik/bozuk görüntüler.
- `duplicate_groups`: dosya byte'ları için aynı SHA-256.
- `split_leakage`: aynı hash'in train/val/test'ten en az iki farklı split'te olması.

MAT girişinde ek `annotation_audit` kişi bazında toplam/kabul/skip sayıları,
multilabel/unsupported/empty skip nedenleri, tüm ve kabul edilen split sayıları,
sınıf sayıları, unsupported etiketler ve eksik image path sayısını içerir.
`audit_emotic_samples(samples)` aynı raporu doğrudan parser çıktısından üretir.
Yeni `total_image_records`, `total_person_annotations`, `accepted_person_samples`,
`skipped_person_samples` alanları görüntü ve kişi metriklerini ayırır. `invalid_bbox_count`
ve `schema_error_count` ayrı tutulur; bozuk image kaydında kişi sayısı uydurulmaz.
Audit `issues` toplayarak bozuk kayıtları raporlar; normal parser fail-fast kalır.
Kabul sayısı etiket uygunluğudur; dosya eksikliği ayrıca sayılır. Eski JSON audit
alanları ve API'si korunur; bu girişte `annotation_audit=None` olur.

Hash bloklar halinde hesaplanır; aynı dosya/kopya aynı hash'i verir. Yeniden
sıkıştırılmış yakın kopya tespiti/perceptual hash yoktur. `unspecified` leakage
kanıtı değildir; duplicate olarak kalır. Eksik sınıf, bozuk görüntü veya leakage
varsa exit code 1, temiz raporda 0. Bbox/schema hatası da exit code 1 üretir.
Aynı fotoğraftaki farklı kişiler duplicate sayılmaz; hash her path/split için
bir kez kaydedilir, farklı split'te aynı görüntü hâlâ leakage olarak işaretlenir.
Eğitimden önce rapor incelenmelidir.

Testte programatik PIL görüntüleri ve geçici parser girdileri yalnız unit test
içindir; EMOTIC annotation'ı veya eğitim seti olarak sunulmaz, `ml/data`ya yazılmaz.
Testler ağ/model ağırlığı indirme girişimini hata sayar.

## Aşama 18.1 doğrulama sonucu

25 Ekim 2026: **33 test geçti**, skip yok. Python 3.13, torch 2.11.0+cpu,
torchvision 0.26.0+cpu, Pillow 12.3.0, numpy 2.5.4, pytest 9.1.1 kullanıldı.
Gerçek forward-pass çıktı boyutu `(2,7)`; preprocessing `(3,224,224)` ve finite.
Dataset bulunamadı denetimi beklenen kontrollü hatayı verdi. Gerçek dataset
kullanılmadı, eğitim yapılmadı ve pretrained ağırlık indirilmedi.

A18.2 doğrulaması: **70 test geçti**, skip yok; önceki 33 test bu toplamda
korundu. SciPy 1.18.1 ile yalnız minimal sentetik MAT fixture'ları okundu;
gerçek EMOTIC şeması/dosyasıyla doğrulama ve eğitim henüz yapılmadı.

A18.3: **95 test geçti** (70 önceki senaryo + 25 yeni). Combined/raw union ve
image-conflict beklentileri istenen düzeltmeye uyarlandı. Nested object/structured
array, train/eval extraction, kişi manifest round-trip, inspection, preflight ve
audit hata kodları yalnız sentetik fixture'larla doğrulandı. Gerçek veri henüz yoktur.

## Kaynaklar

- [Resmî EMOTIC deposu](https://github.com/rkosti/emotic)
- [Resmî annotation açıklaması](https://s3.sunai.uoc.edu/emotic/annotations.html)
- [Resmî depodan bağlantı verilen MAT dönüşüm referansı](https://github.com/Tandon-A/emotic/blob/master/mat2py.py)
- [SciPy loadmat ve sürüm sınırları](https://docs.scipy.org/doc/scipy/reference/generated/scipy.io.loadmat.html)
- [ResNet18/preprocessing](https://docs.pytorch.org/vision/stable/models/generated/torchvision.models.resnet18.html)
- [PyTorch CPU sürümleri](https://pytorch.org/get-started/previous-versions/#v2110)
