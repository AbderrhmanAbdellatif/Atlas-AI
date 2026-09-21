# Atlas AI — Phase 4 Corrected Final Independent Acceptance

## 1. القرار التنفيذي وتصحيح نطاق الإصدار

**Overall: FAIL.** هذا الحكم مبني على تنفيذ جديد على **`c2ae2b18c362b9e40cd188045eb0d0bd2dbc0e0b`**، وليس على التقرير السابق. نجحت الاختبارات المستقلة الأصلية الـ185 كلها، وثبت إصلاح المسارات الأصلية لـ P4-01…P4-07. لكن الحالات الإضافية المطلوبة صراحة في هذه المراجعة كشفت **فجوتين باقيتين في P4-03 وP4-04**، تكررتا على SQLite وPostgreSQL، ثم داخل Docker.

التقرير السابق `QA_REPORT_PHASE4.md` يخص **`b386577a74ad1535a9b4258e32e8ac3e034fe64d` فقط**؛ لا أستخدم نتيجة FAIL السابقة دليلًا على فشل المعالجة الحالية، ولم أعد طلب إصلاح العيوب السبعة بصيغتها القديمة.

الأعداد الفعلية: **2436 تنفيذًا = 2422 PASS + 14 FAIL**، إضافة إلى **5 SKIP**، و**0 BLOCKED**. المجموع المحدد 2441. يشمل العد إعادة حالات على المضيف وداخل الحاوية، ولا يمثل اختبارات فريدة. لم تُحسب SKIP أو deselected كنجاح، ولم تُضف أوامر البناء إلى عدد pytest.

من حالات الفشل، **12** تنفيذًا للفجوتين الحاليتين، و**2** إعادة لاختبار تشخيصي قديم خارج عقد JSON المدعوم، موضح أدناه. **Docker وPostgreSQL متاحان واجتازا البوابات التشغيلية**؛ سبب الرفض وظيفي في عقد البحث والتدقيق، وليس عائق بنية تحتية.

## 2. تثبيت النسخة قبل الاختبارات

| البند | ما تحقق فعليًا |
|---|---|
| HEAD المطلوب والمختبر | `c2ae2b18c362b9e40cd188045eb0d0bd2dbc0e0b` |
| SHA تنفيذ المعالجة | `ae46fa255635a51a07804d5e3ab965f6c3e692a0` |
| الفرع | `fix/phase1-qa-remediation` |
| النسخة السابقة للمقارنة | `b386577a74ad1535a9b4258e32e8ac3e034fe64d` |
| b386577 → ae46fa25 | تغييرات validator/compiler/research، ثلاثة composite FK وترحيل d28f2cabc5e3، اختبارات المعالجة والوثائق |
| ae46fa25 → c2ae2b18 | **docs/QA_HANDOFF.md فقط**: استبدال placeholder بمرجع SHA وتنويه بأن tip هو الالتزام التالي؛ لا تغيير إنتاج أو اختبار أو dependency |
| تاريخ التنفيذ | 2026-09-21، Europe/Istanbul |

أُجري `git rev-parse HEAD` قبل QA وجرى التأكيد مرة أخرى في النهاية. لم يلزم WRONG_VERSION لأن الرأس مطابق. أُنشئت snapshot مباشرة بـ `git archive` من SHA المطلوب، وتحقق ختامي من **129 ملفًا**، ومن تطابق **21 ملف QA سابقًا حرفيًا** مع أدلته السابقة. يتضمن ذلك ملفي Phase 4 الأصليين دون تعديل. اختبار `reports/qa_tests/test_independent.py` محفوظ كذلك ضمن snapshot المصدر.

أدلة المقارنة: [version-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/version-verification.json>)، [implementation.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/implementation.diff>)، [tip.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/tip.diff>)، [original-tests-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/original-tests-verification.json>)، [final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/final-verification.json>). التنفيذ الفعلي استورد app من [snapshot](<C:/Users/ABDULRAHMAN/AiBot/reports/phase4_final_acceptance_snapshot>). لا تعديل لكود Claude أو الاختبارات القديمة، ولا push أو merge أو Phase 5. الإضافات محصورة في التقارير والأدلة والاختبارات المستقلة الجديدة.

البيئة: Python 3.11.9 على Windows build 26200، PostgreSQL **16.10** محليًا، Docker Engine 29.8.0 / Compose v5.5.1؛ Python داخل الصورة **Python 3.12.14**. التفاصيل وبصمة الصورة في [environment.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/environment.json>) و[final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/final-verification.json>).

## 3. حالة P4-01 حتى P4-07

| العيب | الاختبارات الأصلية | التحقق الإضافي المطلوب | الحالة النهائية |
|---|---|---|---|
| P4-01 | PASS | hostile schema_version/timeframe/symbol/unknown key/discriminator، قيم متداخلة ونص code-like؛ report/detail/path وexception وvalidation_issues وJSON log بلا العلامة؛ document يحتفظ بالأصل | **PASS** |
| P4-02 | PASS | development→validation وvalidation→test؛ 6 شموع لكل نافذة `[0,6)` و`[6,12)`؛ open_time=end غير موجود؛ dataset والـ Experiment والـ evaluation متسقة | **PASS** |
| P4-03 | PASS | التنفيذ من السجل المحمّل، رفض specification مختلفة وسجل rejected وhypothesis/version خاطئة، fresh Session ناجح؛ **wrong hash أو version متناقضة داخل StoredSpecification تفسد الهوية المسجلة** | **FAIL جزئي — P4F-01** |
| P4-04 | PASS | رفض دورة جديدة على TEST وhash أخرى؛ السماح بعد development/validation الصحيحة؛ version جديدة بنفس hash مقبولة وتغيير hash يحتاج تاريخًا جديدًا؛ **صف سابق rejected يفتح TEST** | **FAIL جزئي — P4F-02** |
| P4-05 | PASS | pre-check للمراجع، ثلاثة FK مركبة وRESTRICT؛ raw SQL على PostgreSQL يرفض النسخ اليتيمة بـ SQLSTATE 23503؛ rollback ناجح؛ ترحيل بيانات بحث موجودة دون فقد | **PASS** |
| P4-06 | PASS | Kleene، bool(UNAVAILABLE) يرفع TypeError، decide لا يتحرك إلا عند `is True` للدخول والخروج؛ 1 وNone وFalse وUNKNOWN لا تولد إشارة | **PASS** |
| P4-07 | PASS | النموذج الافتراضي دون fast/slow مثبتة، ثم حفظ وإعادة تحميل HypothesisDraft في Session جديدة؛ provenance وperiods المقترحة تطابق الأصل | **PASS** |

لا أعيد فتح P4-01 أو P4-02 أو P4-05 أو P4-06 أو P4-07. كما لا أدعي أن reproducer القديم لـ P4-03/P4-04 ما زال يفشل؛ **الفشل الحالي في حالات حدية محددة طلبها المستخدم**، بعد نجاح السيناريوهات القديمة.

### تفاصيل أمن التشخيص

اختبر المسبار الجديد سبع هجمات على محركين: 14 PASS، مع وجود الحدث النهائي في stream قبل تأكيد غياب العلامة الصناعية `QA_P4F_HOSTILE_PAYLOAD`. استُخدمت `force=True` لعزل إعداد logger. فُحص نص `SpecificationRejected` أيضًا، ولم يُكتفَ بنتيجة parser.

مراجعة call sites الحالية في research لا تجد مسارًا يسجل `record.document`؛ يُقرأ لإعادة التحقق أو التنفيذ، ويُحفظ في قناة التدقيق. السجل عند الرفض يستخدم قيمة ثابتة للـ timeframe. نجاح ذلك لا يشمل كودًا مستقبليًا أو Python خبيثة خارج الواجهة الموثقة.

### تفاصيل Kleene

نُفذت NOT U=U، T AND U=U، F AND U=F، T OR U=T، F OR U=U، وترتيب المعاملات المعكوس وNOT متداخلة. نجحت جميعها. كما نجحت حالات decide للدخول والخروج، بما فيها كائن UNKNOWN وTrue حرفيًا و1 العددي. الاختبارات الأصلية ما زالت تغطي عدم قراءة المستقبل وحتمية الحسابات.

## 4. جميع نتائج الاختبارات

| المجموعة ودليل JUnit | PASS | FAIL | SKIP | BLOCKED | pytest exit |
|---|---:|---:|---:|---:|---:|
| المشروع الافتراضي — [project.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/project.xml>) | 1097 | 0 | 0 | 0 | 0 |
| تكامل PostgreSQL للمشروع — [postgres-executed.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/postgres-executed.xml>) | 92 | 0 | 0 | 0 | 0 |
| الشبكة العامة منفصلة — [network.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/network.xml>) | 7 | 0 | 0 | 0 | 0 |
| Phase 1 QA والأمن — [independent.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/independent.xml>) | 74 | 0 | 0 | 0 | 0 |
| HTTP/TCP حي — [live-http.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/live-http.xml>) | 5 | 0 | 0 | 0 | 0 |
| Phase 2 QA الأصلي — [phase2-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/phase2-review.xml>) | 42 | 0 | 3 | 0 | 0 |
| الصفر الموقّع الأصلي — [decimal-zero.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/decimal-zero.xml>) | 4 | 0 | 0 | 0 | 0 |
| قبول دقة الأرقام والصفر — [zero-acceptance.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/zero-acceptance.xml>) | 34 | 0 | 0 | 0 | 0 |
| Phase 3 QA الأصلي — [phase3-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/phase3-review.xml>) | 56 | 0 | 2 | 0 | 0 |
| Phase 3 متابعة — [phase3-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/phase3-followup.xml>) | 7 | 0 | 0 | 0 | 0 |
| الجمع والمحاكاة — [phase3-collection.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/phase3-collection.xml>) | 10 | 0 | 0 | 0 | 0 |
| حتمية Decimal — [determinism.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/determinism.xml>) | 95 | 0 | 0 | 0 | 0 |
| معالجة Phase 3 — [remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/remediation.xml>) | 75 | 0 | 0 | 0 | 0 |
| Decimal المخزّن — [decimal-stored.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/decimal-stored.xml>) | 2 | 0 | 0 | 0 | 0 |
| ترحيل بيانات Phase 3 — [migration-backfill.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/migration-backfill.xml>) | 2 | 0 | 0 | 0 | 0 |
| canonical دون فقد — [lossless.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/lossless.xml>) | 62 | 0 | 0 | 0 | 0 |
| حدود العقد السابقة — [boundaries.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/boundaries.xml>) | 12 | 1 | 0 | 0 | 1 |
| Phase 4 الأصلي — 170 حالة — [phase4-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/phase4-review.xml>) | 170 | 0 | 0 | 0 | 0 |
| Phase 4 الأصلي — 15 حالة — [phase4-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/phase4-followup.xml>) | 15 | 0 | 0 | 0 | 0 |
| حالات الطلب المصحح — إضافات مستقلة — [corrected-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/corrected-review.xml>) | 64 | 6 | 0 | 0 | 1 |
| إعادة QA داخل Docker — [container-remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/container-remediation.xml>) | 497 | 7 | 0 | 0 | 1 |
| **الإجمالي** | **2422** | **14** | **5** | **0** | — |


**المشروع وحده: 1196 PASS** = 1097 افتراضيًا + 92 تكامل PostgreSQL + 7 شبكة. اختلاف رقم PostgreSQL عن claim الـhandoff (91 PASS و1 SKIP) سببه أنني فعّلت اختبار إعادة تشغيل خادم QA وأجريته فعليًا؛ لا SKIP في مجموعة PostgreSQL الحالية. الاختبارات الأصلية Phase 4: **170+15=185 PASS على المضيف**، وأُعيدت جميعها داخل الحاوية بنجاح.

الملف الجديد [test_corrected_acceptance.py](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/test_corrected_acceptance.py>) يضم **70 حالة**: 64 PASS و6 FAIL على المضيف؛ failures موزعة على محركين لثلاثة reproducers تخص مشكلتين. نُفذ الملف نفسه داخل الحاوية دون تغيير. جميع أسماء الحالات والنتائج والأزمنة في [test-results.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/test-results.json>)، وإخفاقاتها في [failed-tests.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/failed-tests.json>).

حالات SKIP الخمس قديمة ومعلنة: ثلاث حالات تزامن Phase 2 خاصة بـ PostgreSQL تحت parameter SQLite؛ وحماية SQL والتزامن لـ Phase 3 تحت SQLite. نُفذت نظائر PostgreSQL ونجحت. لم يُخفَ فشل بإضافة skip.

الاختبار القديم `test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]` فشل على المضيف وفي الحاوية: يُرفض Decimal الخام داخل JSON، لكن actual exception هي TypeError بدل StatementError المتوقع في التشخيص القديم. هذا خارج عقد parameters القابل للتسلسل JSON، ومصنف كذلك في المراجعة السابقة. بقي الاختبار نفسه دون تخفيف، والنتيجتان **FAIL عدديًا**؛ لا أعتمد عليهما لرفض Phase 4.

Ruff: **PASS، exit=0، All checks passed!** — [ruff.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/ruff.log>). pip check على المضيف: **PASS، exit=0، No broken requirements found.** — [pip-check.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/pip-check.log>). اختبارات الشبكة العامة منفصلة وأثبتت الإتاحة وقت التنفيذ فقط.

## 5. الفجوات المتبقية — بأدلة الإصدار الصحيح

### P4F-01 — التنفيذ من قاعدة صحيحة، لكن metadata من مقبض غير متطابق

**Severity: High. متعلق بـ P4-03.** المواقع: [app/research/service.py:310](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:310>) ثم [app/research/service.py:531](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:531>) و[app/research/service.py:568](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:568>).

`load_accepted_specification()` يحمّل الصف باستخدام row_id ويتحقق من document وhash المخزنة، وهذا أصلح السيناريو القديم. لكن `evaluate_specification()` يعود ويكتب specification_id/version/hash من **المعامل stored_specification**، وليس الصف الذي تحقق منه. لا يُفحص اتساق حقول هذا المعامل مع row_id.

**إعادة الإنتاج الأولى — wrong hash المطلوبة في §5:**

1. أنشئ فرضية وبيانات اصطناعية ومواصفة صالحة `close > 5` عبر repository/service.
2. انسخ StoredSpecification بـ `dataclasses.replace(..., specification_hash='0'*64)`؛ أبقِ row_id وبقية الهوية كما هي.
3. نفذ `evaluate_specification(..., stored_specification=wrong)` دون specification اختيارية، ثم commit.
4. قارن HypothesisEvaluation.specification_hash وEvaluationResult.specification_hash مع Experiment.strategy_parameters.specification_hash.

**Expected:** رفض المقابض غير المتسقة، أو استخدام الهوية الموثوقة من الصف في جميع النتائج. **Actual:** التنفيذ hash A، لكن التقييم والنتيجة يعرضان 64 صفرًا:

```text
executed = 09e5aa674f085106eb9e0baff2052e1ad8cac8cf4722c3ecaa3a2df7bd4df842
recorded = 0000000000000000000000000000000000000000000000000000000000000000
returned = 0000000000000000000000000000000000000000000000000000000000000000
```

**إعادة الإنتاج الثانية — version موجودة لكن متناقضة:** احفظ نسخة 2 صحيحة لنفس specification_id بقاعدة `close > 999`. مرّر row_id للنسخة 1 مع version/hash للنسخة 2. تُنفذ القاعدة الأولى، ويُنسب التقييم إلى النسخة 2:

```text
cited_version = 2
cited_hash    = 2de67c6ff01083b2da92c08179338681307c023ff7720285340e2e4473dcbea1
executed_hash = 09e5aa674f085106eb9e0baff2052e1ad8cac8cf4722c3ecaa3a2df7bd4df842
```

الاختباران: `test_wrong_hash_in_handle_never_corrupts_evaluation_identity` و`test_existing_but_conflicting_handle_version_cannot_misattribute_run`. فشلا على SQLite وPostgreSQL وعلى المضيف وداخل Docker: **8 تنفيذات FAIL**. الدليل [corrected_database/corrected-review.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/corrected_database/corrected-review.log>) و[docker-remediation-tests.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-remediation-tests.log>).

لا يتطلب reproducer تعديل قاعدة البيانات أو تعطيل trigger أو تغيير كود الإنتاج؛ إنه تمرير بيانات غير متسقة إلى API الخدمة كما طلب اختبار wrong hash. ليس ادعاء ثغرة عن بُعد أو تداول فعلي؛ الأثر هو فساد نسب نتيجة البحث، مخالف docs/phase-4.md §9 وطلب أن الهوية المسجلة تطابق القاعدة المنفذة دائمًا.

**الإجراء المطلوب:** استخدم specification_id/version/hash من SpecificationRecord المحمّل في record_evaluation وEvaluationResult، وارفض عدم تطابق حقول StoredSpecification إذا كانت جزءًا من عقد المدخل. اختبر handle مختلفة وصالحة جزئيًا وكذلك النسخة الموجودة ذات hash مختلفة. نجاح FK وحده لا يحمي المعنى.

### P4F-02 — سجل rejected سابق يحتسب فحصًا صالحًا لفتح TEST

**Severity: High. متعلق بـ P4-04.** المواقع: [app/research/service.py:391](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:391>) و[app/research/service.py:423](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:423>)، والاستعلام في [app/research/repository.py:494](<C:/Users/ABDULRAHMAN/AiBot/app/research/repository.py:494>).

1. احفظ فرضية ومواصفة مقبولتين، وانقل الفرضية إلى VALIDATED.
2. من خلال `repository.record_evaluation()` احفظ صفًا لنفس hash، split_role=development، **validation_status=rejected، verdict=invalid_data، experiment_id=None**، ثم commit. لا توجد تجربة سابقة تفحص القاعدة.
3. استدعِ `evaluate_specification(..., split_role='test')`.

**Expected وفق حالة rejected in-sample المطلوبة في §6:** LifecycleError وعدم تشغيل TEST. **Actual:** الخدمة تفتح TEST وتُنشئ تجربة. الحارس يرشح بـ hash والدور فقط؛ لا يرفض الحالة rejected أو غياب التجربة السابقة.

الاختبار `test_rejected_prior_evaluation_does_not_unlock_test` فشل على المحركين والمضيف والحاوية: **4 تنفيذات FAIL**. لا يستخدم SQL مباشرًا أو تحديث سجل immutable؛ الصف أُضيف عبر repository API الحالي. حدود الأثر: المسار الطبيعي evaluate_specification يكتب validation_status=accepted، لكن الحارس يثق بأي صف سابق تُرجعه repository، وهو بالضبط حد الثقة المطلوب اختباره في الطلب المصحح.

**الإجراء المطلوب:** تعريف وتطبيق شرط أهلية واضح للتقييم السابق، يستبعد rejected والسجل الذي لا يثبت فحص القاعدة، مع المحافظة على شرط نفس hash والدور in-sample. أضف الاختبار الحالي إلى ضمانات الخدمة. **لا أطلب أن تكون الاستراتيجية رابحة**، ولا أجعل الربح أو SUPPORTED_IN_SAMPLE شرطًا لفتح TEST؛ المطلوب أن يكون الفحص السابق مؤهلًا فعلًا وفق دورة الحياة.

## 6. PostgreSQL والمراجع والترحيلات

**نتيجة البنية وقواعد المراجع: PASS.** استُخدمت قواعد قابلة للتخلص منها فقط، على PostgreSQL 16.10. عدد العناقيد المحلية المتوقفة بعد العمل: **14**. لكل منها مسار وميناء خاصان، ولا اتصال بقاعدة مستخدم أو إنتاج.

نجحت السلسلة ذات **7 revisions**:

```text
1087bf9d32ee → 2a4f1c9b7d10 → 446507b390b4 → 687b325adec0
→ 9f2c41d7ba85 → b17a83531441 → d28f2cabc5e3
```

نُفذت `alembic upgrade head` و`alembic check` و`alembic downgrade base` ثم `upgrade head` على قواعد QA. شُغلت أيضًا تجربة مستقلة ببيانات Phase 4 **موجودة قبل d28f2cabc5e3**، صعودًا ونزولًا مرتين مع مقارنة كل صف في الجداول الأربعة، وظهور القيود الثلاثة بعد الصعود. لم تُفقد البيانات.

القيود `specification_hypothesis_version` و`evaluation_hypothesis_version` و`evaluation_specification_version` موجودة مركبة وبـ RESTRICT. تجاوز repository باستخدام INSERT مباشر إلى PostgreSQL لنسخ غير موجودة رُفض فعليًا بـ **23503**، ثم rollback واستمرار الاستخدام. على SQLite ثبت pre-check، ولم أستنتج حماية raw SQL حين foreign_keys غير مفعّل.

فحوص ORM/SQL append-only الأصلية وترحيل بيانات Phase 3 وatomic rollback السابقة ما زالت ناجحة. إعادة التشغيل المحلية أبقت الجداول الأربعة ونسخ الفرضية ونتائج المحاكاة والمقاييس وhashes نفسها. دليل النسخ وإعادة التشغيل: [research_restart_database/deep-replay-verify.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/research_restart_database/deep-replay-verify.log>).

## 7. Docker والبنية التشغيلية

الصورة `atlas-qa-p2-d3db9859:c2ae2b1` بُنيت **--no-cache** من snapshot المطابقة لـ `c2ae2b18c362b9e40cd188045eb0d0bd2dbc0e0b`. لا اعتماد على image أو دليل Claude السابق. مشروع Compose المؤقت `atlas-qa-p2-d3db9859` منفصل، بقواعد خاصة للتراجع وresearch وreplay.

| البوابة | النتيجة والدليل |
|---|---|
| clean image build | PASS، exit=0 — [docker-build.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-build.log>) |
| pip check داخل الصورة | PASS، exit=0، No broken requirements found — [docker-pip-check.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-pip-check.log>) |
| القفل وعلامات Linux | PASS، pip freeze يطابق requirements.lock.txt ومطابقة uvloop/Linux — [docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-acceptance.json>) |
| non-root | PASS، whoami=atlas — [docker-user.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-user.log>) |
| Compose startup والصحة | PASS؛ api وpostgres healthy، وhealth/ready=ok — [compose-ps.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/compose-ps.log>) |
| الترحيلات | upgrade/check/downgrade/upgrade كلها exit=0 — [docker-migrate-check.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-migrate-check.log>) |
| Phase 2 | جمع الصفر الموقّع وحفظه ثم قراءته بعد restart: PASS — [docker-zero-persistence.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-zero-persistence.log>) |
| Phase 3 | حتمية وإعادة إنتاج canonical قبل/بعد restart: PASS — [docker-deep-replay.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-deep-replay.log>) |
| Phase 4 full flow | smoke، رفض مستند عدائي، append-only، نسخ الفرضية وإعادة إنتاج النتائج: PASS — [docker-research-smoke.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-research-smoke.log>) و[docker-research-replay.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-research-replay.log>) |
| كل reproducers الأصلية P4-01…P4-07 | 185 PASS داخل الحاوية دون تعديل — [container-remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/container-remediation.xml>) |
| الحالات الإضافية والتراجع | ثبت P4F-01 وP4F-02 مجددًا؛ pytest batch exit=1 — [docker-remediation-tests.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-remediation-tests.log>) |
| الأسرار والمحاكاة فقط | السر الاصطناعي غائب عن السجلات و/info، dry_run_only=true وlive_trading_supported=false — [docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-acceptance.json>) |
| التنظيف | توقف وإزالة حاويات وvolumes مشروع QA وإزالة .env المؤقت — [final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/final-verification.json>) |

التمييز مهم: **بوابات البنية PASS، والقبول الكلي داخل Docker FAIL** بسبب العيوب الوظيفية المثبتة. سجل التشغيل يحوي {'PASS': 58, 'FAIL': 1} كعدّ أوامر/بوابات، وليس عدد pytest إضافيًا.

## 8. الأوامر والأدلة القابلة لإعادة التشغيل

المتوقع لكل اختبار ضمن العقد: assertions ناجحة، ولكل gate ناجح exit=0. نتائج كل test case وexit للـ pytest محفوظة؛ قد ينتهي **مشغل حفظ الأدلة** بـ0 مع pytest فاشل لأنه ينظف قاعدة QA بعد حفظ الفشل. لم أستعمل exit المشغل لإعلان PASS.

قائمة argv الفعلية وcwd وexit وروابط السجلات: [command-index.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/command-index.json>). هذا يشمل أوامر كل suite، وPostgreSQL، وDocker. النصوص المرسلة إلى `python -` داخل الحاوية محفوظة في [run_docker_acceptance.py](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/run_docker_acceptance.py>) ومساعديه.

```powershell
# من C:/Users/ABDULRAHMAN/AiBot؛ كل runner ينشئ بيئته المؤقتة الخاصة
& .venv/Scripts/python.exe reports/evidence/phase4_final_acceptance/run_regressions.py
& .venv/Scripts/python.exe reports/evidence/phase4_final_acceptance/run_corrected_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_final_acceptance/run_docker_acceptance.py
```

الأوامر الداخلية الرئيسية، من snapshot وبواسطة `.venv/Scripts/python.exe`:

```text
python -m pytest --junitxml=../evidence/phase4_final_acceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase4_final_acceptance/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase4_final_acceptance/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase4_final_acceptance/network.xml
python -m pytest ../evidence/phase4_final_acceptance/test_phase4_independent.py -c pyproject.toml --junitxml=../evidence/phase4_final_acceptance/phase4-review.xml
python -m pytest ../evidence/phase4_final_acceptance/test_phase4_followup.py -c pyproject.toml --junitxml=../evidence/phase4_final_acceptance/phase4-followup.xml
python -m pytest ../evidence/phase4_final_acceptance/test_corrected_acceptance.py -c pyproject.toml --junitxml=../evidence/phase4_final_acceptance/corrected-review.xml
python -m ruff check .
python -m pip check
```

اختبار الشبكة استُدعي مع `ATLAS_ALLOW_NETWORK_TESTS=1`. PostgreSQL استُدعي بمتغيرات DATABASE_URL/ATLAS_TEST_DATABASE_URL لعنقود جديد ينشئه runner؛ **لا تُوجَّه هذه الاختبارات المدمرة إلى قاعدة موجودة**. متغير إعادة التشغيل opt-in فُعّل للعنقود الخاص فقط. أعداد التغطية الجيدة لا تلغي نتائج الفشل المستقلة.

## 9. الأمن والقيود وقرار القبول

نجحت Phase 1 QA الـ74، بما فيها حماية bytes وLogRecord والـ DSNs وrepr وJSON والاستثناءات، ونجح HTTP/TCP. لم تُقدَّم أسرار حقيقية في المسبارات. فحص الواجهة العامة على المضيف والحاوية لا يجد create_order/cancel_order/withdraw/deposit/transfer/set_leverage أو وصول حساب تداول؛ compiler لا يضيف I/O أو تنفيذ نموذج. الأدلة: [security-static-runtime.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/security-static-runtime.log>) و[docker-security.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/docker-security.log>).

لا يُستنتج sandbox ضد أي Python خارج الواجهة المدعومة. لا external LLM adapter ضمن هذه المرحلة ولا اختبار مزود غير موجود؛ النموذج الحتمي وإعادة تحميله عملا دون مفتاح. لا تحسين استراتيجيات أو Phase 5. بقيت الحدود الموثقة: SQLite ORM guard، evidence غير متحقق من صدقها، description خامل، /info غير موثق والقفل دون hashes. لم تتحول هذه الملاحظات إلى شروط إصدار جديدة.

لم أشغّل GitHub Actions ولم أدّع نجاحه؛ البنية المحلية المطلوبة شُغلت بالفعل. لم يُرسل Telegram؛ النتائج محفوظة محليًا. لا blocker بيئي في نطاق هذه المراجعة.

**الإجراء المطلوب محدد في نقطتين فقط:** معالجة مصدر الهوية النهائي في P4F-01، وأهلية التقييم السابق في P4F-02، ثم إعادة الملف الجديد والملفين الأصليين والبوابات المتأثرة دون تعديل assertions. لا طلب لإعادة إصلاح الخمسة التي اجتازت كل حالات هذا الطلب.

**القرار النهائي: FAIL — لا تُقبل Phase 4 رسميًا بعد.** تؤكد المراجعة نجاح معالجة السيناريوهات الأصلية على SHA الصحيح، لكنها لا تستطيع اعتماد الإصدار مع بقاء فساد هوية نتيجة البحث وتجاوز حارس TEST في الحالتين المثبتتين. لا تعديل تنفيذ، لا دمج، ولا بدء Phase 5.

النتائج الآلية: [QA_REPORT_PHASE4_FINAL_ACCEPTANCE.json](<C:/Users/ABDULRAHMAN/AiBot/reports/QA_REPORT_PHASE4_FINAL_ACCEPTANCE.json>). بصمات الأدلة: [evidence-sha256.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_final_acceptance/evidence-sha256.json>).
