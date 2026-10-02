# Atlas AI — Phase 4 Final Independent Verification

## 1. الخلاصة وقرار القبول

**Overall: FAIL — لا تُقبل Phase 4 رسميًا في هذه النسخة.** ثبت إصلاح الحالتين الأصليتين **P4F-01 وP4F-02**، ونجحت الحالات الثلاث التي كانت تفشل سابقًا، دون تعديلها، على SQLite وPostgreSQL ثم داخل Docker. جميع اختبارات Phase 4 المستقلة السابقة **255 PASS على المضيف و255 PASS داخل الحاوية**.

بقي خلل محدد **P4FA-01** في التحقق من مقبض الفرضية: الخدمة تستخدم `StoredHypothesis.status` التي يمررها المستدعي. يمكنها تنفيذ TEST وتسجيله لنسخة محفوظة DRAFT أو ARCHIVED إذا أعلن المقبض VALIDATED. تكرر ذلك على المحركين وعلى Windows وداخل Linux Docker. هذا يخرق حارس VALIDATED القائم ومتطلب trusted hypothesis/version في الطلب الحالي؛ ليس اشتراط ربح أو مطلبًا جديدًا. لم أثبت أن هذا الالتزام أدخله، بل أثبت وجوده على الإصدار المطلوب.

**كل محاولات pytest الفعلية: 2600 تنفيذًا = 2584 PASS + 16 FAIL؛ إضافة إلى 5 SKIP و0 BLOCKED.** المجموع المحدد 2605. الأعداد تشمل التكرار بين البيئات وإعادة المصفوفة، وليست أسماء اختبارات فريدة. بوابات Docker وRuff والترحيل لا تُضاف إلى عدد pytest.

تفصيل FAIL: **12** تنفيذًا لخلل المنتج الواحد، **2** تنفيذًا للتشخيص القديم الخاص بـ raw Decimal، و**2** خطأ fixture للمراجع في المحاولة الأولى، محفوظين ومشروحين أدناه. بعد استبعاد تلك المحاولة المستبدلة كاملةً، نتائج التشغيل النهائي هي **2544 PASS / 10 FAIL / 5 SKIP / 0 BLOCKED**. لم يُحوّل أي فشل أو SKIP إلى PASS.

**PostgreSQL وDocker والبناء والصحة والترحيل وإعادة التشغيل: PASS.** الرفض سببه خلل دورة حياة البحث، وليس غياب البنية.

## 2. النسخة والمقارنة المعمارية

| البند | القيمة المتحققة |
|---|---|
| HEAD المختبر | `d0521a50e7fc43decee06605bdf83befce281485` |
| implementation SHA | `bb1c69b2084f4d372f3ec3f65326060e264eb962` |
| previous tested HEAD | `c2ae2b18c362b9e40cd188045eb0d0bd2dbc0e0b` |
| الفرع | `fix/phase1-qa-remediation` |
| bb1c69b → d0521a5 | `docs/QA_HANDOFF.md` فقط؛ لا تغيير سلوك إنتاج أو اختبار أو dependency |
| المصدر المختبر | snapshot مباشرة من git archive للرأس المطلوب؛ 130 ملفًا مطابقًا في التحقق الختامي |
| الاختبارات القديمة | 22 ملف QA مطابق SHA-256 حرفيًا لدليل المراجعة السابقة، إضافة إلى reports/qa_tests ضمن snapshot |

تغير كود الإنتاج في ثلاثة ملفات فقط: service يقارن حقول StoredSpecification بالصف المحمّل، ويكتب ويرجع هوية المواصفة من الصف، ويضيف id/version إلى EvaluationResult؛ repository يربط تقييم الأهلية بتجربة مكتملة ذات id وhash مطابقين؛ errors يسمح بحقلَي specification_hash/version في التشخيص. أضيفت حالات للمطور ووُضّحت الوثائق. تعديل fixture أهلية validation لدى المطور جعل النافذة صالحة فعليًا بدل INVALID_DATA وأضاف assertion لذلك؛ الاختبارات المستقلة القديمة بقيت كما هي. لا ترحيل أو تعديل dependency في هذه المعالجة.

الملاحظة المعمارية المتبقية: حماية StoredSpecification أصبحت من السجل، لكن مسار StoredHypothesis لا يطبق المطابقة المكافئة، ويظل مصدر حالة الحارس وحقول نسبة التقييم هو المقبض.

المراجع المقروءة: [QA_HANDOFF.md](<C:/Users/ABDULRAHMAN/AiBot/docs/QA_HANDOFF.md>)، [phase-4.md](<C:/Users/ABDULRAHMAN/AiBot/docs/phase-4.md>)، [التقرير السابق](<C:/Users/ABDULRAHMAN/AiBot/reports/QA_REPORT_PHASE4_FINAL_ACCEPTANCE.md>). المقارنة والأصول: [version-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/version-verification.json>)، [implementation.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/implementation.diff>)، [tip.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/tip.diff>)، [original-tests-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/original-tests-verification.json>)، [final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/final-verification.json>).

البيئة: Python 3.11.9 على Windows، PostgreSQL **16.10** محلي مع قواعد مؤقتة، وPython 3.12.14 في الصورة. التفاصيل الفعلية: [environment.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/environment.json>) و[docker-version.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-version.log>) و[docker-compose-version.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-compose-version.log>). استُورد app من snapshot، ولم يختبر الكود من checkout آخر.

## 3. نتائج P4F-01 وP4F-02 والاختبارات الأصلية

| الحالة الأصلية، دون تعديل | المضيف SQLite + PostgreSQL | Docker SQLite + PostgreSQL |
|---|---:|---:|
| test_wrong_hash_in_handle_never_corrupts_evaluation_identity | 2 PASS | 2 PASS |
| test_existing_but_conflicting_handle_version_cannot_misattribute_run | 2 PASS | 2 PASS |
| test_rejected_prior_evaluation_does_not_unlock_test | 2 PASS | 2 PASS |

**P4F-01 الأصلي: PASS.** wrong hash، wrong/existing-conflicting version، wrong specification_id، accepted=False وrow_id غير موجود تُرفض قبل أي Experiment أو HypothesisEvaluation. سجل accepted يُعاد تحميله وتتحقق document/hash؛ تطابقت هوية المواصفة المحفوظة مع evaluation والنتيجة، وhash/document مع معلمات التجربة. سجل JSON النهائي يحتوي hash/version الصحيحين دون document أو العلامة الصناعية الممررة. Experiment يحتفظ بالوثيقة وhash، وليس نسخة مستقلة من جميع حقول هوية البحث الخمسة؛ المقارنة تراعي schema الفعلية.

different hypothesis واختلاف محتوى hypothesis version يُرفضان في الحالات السابقة. اختلاف رقم النسخة بعد انتقال حالة مشروع بنفس content_hash جائز حسب الوثائق، ولم أفرض مساواة version بتلك المرتبطة بالمواصفة على نحو يكسر المسار المشروع. **لكن اكتمال الثقة في مقبض الفرضية نفسه FAIL بسبب P4FA-01** أدناه؛ نجاح إصلاح StoredSpecification لا يثبت سلامة StoredHypothesis.

**P4F-02 الأصلي: PASS.** المصفوفة الجديدة اختبرت 14 حالة على محركين: development/validation صحيحتان؛ NOT_SUPPORTED وINSUFFICIENT_DATA مؤهلتان؛ rejected وinvalid_data وnull experiment_id وnull row_id وid غير مطابق وhash مختلفة وhash تنفيذ مختلفة وtest/full وتجربة غير مكتملة غير مؤهلة. استُخدمت تجربة فعلية أنشأها محرك Phase 3، وSession جديدة لاستعلام الأهلية والتقييم. كما نُفذت تجربة غير رابحة فعلًا برسوم Decimal وأعادت NOT_SUPPORTED، ثم سُمِح TEST. لا شرط ربح مضاف.

| التراجع الأصلي | النتيجة |
|---|---|
| P4-01 التشخيص الآمن | PASS، malformed/hostile payload لا يظهر في exception/detail/validation_issues/log |
| P4-02 النوافذ نصف المفتوحة | PASS، حدود development/validation/test ومطابقة البيانات والتجربة |
| P4-03 تنفيذ المواصفة المخزّنة | PASS للحالات الأصلية؛ P4F-01 الخاص بهوية المواصفة أصلح؛ فجوة الفرضية موثقة منفصلة |
| P4-04 دورة TEST | PASS للحالات السابقة وP4F-02؛ تجاوز حالة الفرضية الجديد موثق منفصل |
| P4-05 المراجع المركبة | PASS، FK وpre-check وrollback |
| P4-06 Kleene UNKNOWN | PASS، decide يتطلب True حرفيًا ويحفظ دلالات UNKNOWN |
| P4-07 provenance | PASS، حفظ/تحميل فرضية النموذج الحتمي وفتراتها |

لم أعد فتح العيوب السبعة بصيغها القديمة. الدليل: [phase4-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/phase4-review.xml>)، [phase4-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/phase4-followup.xml>)، [corrected-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/corrected-review.xml>)، [final-matrix.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/final-matrix.xml>)، [container-remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/container-remediation.xml>).

## 4. النتائج الفعلية كاملة

| المجموعة ودليل JUnit | PASS | FAIL | SKIP | BLOCKED | pytest exit |
|---|---:|---:|---:|---:|---:|
| المشروع الافتراضي — [project.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/project.xml>) | 1120 | 0 | 0 | 0 | 0 |
| تكامل PostgreSQL للمشروع — [postgres-executed.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/postgres-executed.xml>) | 95 | 0 | 0 | 0 | 0 |
| الشبكة العامة — [network.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/network.xml>) | 7 | 0 | 0 | 0 | 0 |
| Phase 1 والأمن — [independent.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/independent.xml>) | 74 | 0 | 0 | 0 | 0 |
| HTTP/TCP حي — [live-http.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/live-http.xml>) | 5 | 0 | 0 | 0 | 0 |
| Phase 2 المستقل — [phase2-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/phase2-review.xml>) | 42 | 0 | 3 | 0 | 0 |
| الصفر الموقّع الأصلي — [decimal-zero.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/decimal-zero.xml>) | 4 | 0 | 0 | 0 | 0 |
| الدقة والصفر — [zero-acceptance.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/zero-acceptance.xml>) | 34 | 0 | 0 | 0 | 0 |
| Phase 3 الأصلي — [phase3-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/phase3-review.xml>) | 56 | 0 | 2 | 0 | 0 |
| Phase 3 متابعة — [phase3-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/phase3-followup.xml>) | 7 | 0 | 0 | 0 | 0 |
| الجمع والمحاكاة — [phase3-collection.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/phase3-collection.xml>) | 10 | 0 | 0 | 0 | 0 |
| حتمية Decimal — [determinism.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/determinism.xml>) | 95 | 0 | 0 | 0 | 0 |
| معالجة Phase 3 — [remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/remediation.xml>) | 75 | 0 | 0 | 0 | 0 |
| Decimal المخزّن — [decimal-stored.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/decimal-stored.xml>) | 2 | 0 | 0 | 0 | 0 |
| ترحيل بيانات Phase 3 — [migration-backfill.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/migration-backfill.xml>) | 2 | 0 | 0 | 0 | 0 |
| canonical دون فقد — [lossless.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/lossless.xml>) | 62 | 0 | 0 | 0 | 0 |
| حدود العقد السابقة — [boundaries.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/boundaries.xml>) | 12 | 1 | 0 | 0 | 1 |
| Phase 4 الأصلي: 170 — [phase4-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/phase4-review.xml>) | 170 | 0 | 0 | 0 | 0 |
| Phase 4 الأصلي: 15 — [phase4-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/phase4-followup.xml>) | 15 | 0 | 0 | 0 | 0 |
| Phase 4: حالات القبول السابقة 70 — [corrected-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/corrected-review.xml>) | 70 | 0 | 0 | 0 | 0 |
| المصفوفة الجديدة: المحاولة الأولى محفوظة — [final-matrix-initial.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/final-matrix-initial.xml>) | 40 | 6 | 0 | 0 | 1 |
| المصفوفة الجديدة: بعد تصحيح fixture QA — [final-matrix.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/final-matrix.xml>) | 42 | 4 | 0 | 0 | 1 |
| إعادة المجموعات داخل Docker — [container-remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/container-remediation.xml>) | 545 | 5 | 0 | 0 | 1 |
| **كل محاولات التنفيذ** | **2584** | **16** | **5** | **0** | — |


**مجموعة المشروع: 1222 PASS = 1120 افتراضيًا + 95 PostgreSQL + 7 شبكة.** جرى تشغيل restart الخاص بقاعدة QA فعلًا؛ لا SKIP في PostgreSQL. الشبكة العامة منفصلة عن اختبارات mock ولا تثبت استمرار الإتاحة لاحقًا. حالات SKIP الخمس هي حالات SQLite التي تشترط PostgreSQL: ثلاثة تزامن في Phase 2، وحماية SQL وتزامن في Phase 3. نظائرها على PostgreSQL نُفذت ونجحت.

Ruff: **PASS، exit=0، All checks passed!** — [ruff.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/ruff.log>). pip check المضيف: **PASS، exit=0، No broken requirements found.** — [pip-check.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/pip-check.log>). Phase 1 الأمن وHTTP/TCP ودقة Decimal وجودة البيانات وlook-ahead والحتمية والمحاسبة وعدم قابلية تعديل النتائج اجتازت الحالات المدعومة السابقة.

### شفافية محاولة fixture الأولى

في المصفوفة الجديدة التي كتبها المراجع لهذه الجولة، مررت `fee_bps=10` كـ int في حالتي اختبار عدم الربح؛ العقد يتطلب Decimal. فشلتا قبل اختبار الأهلية برسالة `fee_bps must be a finite Decimal`. حُفظ المصدر الأول [initial_matrix_source.py](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/initial_matrix_source.py>) وJUnit [final-matrix-initial.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/final-matrix-initial.xml>) وسجله [initial_matrix_database/final-matrix.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/initial_matrix_database/final-matrix.log>). صُحح إعداد **هذا الاختبار الجديد فقط** إلى `Decimal('10')` مع استدعاء الخدمة مباشرة، دون تغيير assertion أو أي ملف QA سابق. أعيدت كل الحالات الـ46 على عنقود جديد: 42 PASS و4 FAIL تخص P4FA-01، ثم النتيجة نفسها داخل Docker. هذان الخطآن ليسا عيبَي منتج، ولا أخفي نتيجتهما الأولى من عدّ المحاولات.

### تشخيص Decimal القديم

`test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]` ما زال **FAIL** على المضيف وداخل Docker: Decimal الخام في strategy_parameters يُرفض بـ TypeError بدل StatementError المتوقعة في التشخيص القديم. لم يتغير عقد JSON المدعوم ولا كود Phase 3 في هذه المعالجة. الاختبار لم يُعدّل أو يُتخطَّ؛ الفشلان ظاهرَان عدديًا، وهما **غير مانعين** حسب تصنيف التقرير السابق وتعليمات الطلب §9، ولا أعتمد عليهما في رفض Phase 4.

## 5. العيب الإلزامي المتبقي P4FA-01

**Severity: High — عدم التحقق من حالة وهوية مقبض الفرضية يتيح TEST لنسخة غير VALIDATED.**

المواقع: [app/research/service.py:418](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:418>) و[app/research/service.py:575](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:575>) و[app/research/service.py:581](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:581>)، ثم نسبة التقييم في [app/research/service.py:629](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:629>) والنتيجة في [app/research/service.py:673](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:673>). عند اختلاف version تُقارن content_hash للنسختين فقط؛ لا تتحقق الخدمة من أن row_id/version/status في StoredHypothesis تصف نفس السجل. الحارسان يأخذان `stored_hypothesis.status` مباشرة.

**إعادة الإنتاج، دون SQL مباشر أو تعطيل immutability:**

1. احفظ فرضية DRAFT v1 ومواصفة مقبولة وبيانات اصطناعية؛ نفذ development حقيقيًا والتزم به. هذا يضمن أهلية in-sample سليمة ولا يعتمد على P4F-02 القديم.
2. الحالة A: `supplied = dataclasses.replace(h, status=HypothesisStatus.VALIDATED)`؛ الصف المحفوظ ما زال DRAFT v1.
3. الحالة B: احفظ انتقالين شرعيين DRAFT v1 → VALIDATED v2 → ARCHIVED v3. خذ مقبض v2 وأنشئ `dataclasses.replace(validated_h, version=archived_h.version)`؛ row_id/status ما زالا لنسخة v2، والنسخة المدعاة v3 موجودة لكنها ARCHIVED.
4. افتح Session جديدة وتحقق أن النسخة المطلوبة DRAFT أو ARCHIVED، ثم استدعِ `evaluate_specification(..., stored_hypothesis=supplied, split_role='test')` واحفظ المعاملة.

**Expected:** رفض عدم تطابق المقبض/حالة النسخة الموثوقة قبل تشغيل TEST أو كتابة تجربة. **Actual:** ترجع الخدمة experiment_id وينجح commit؛ في الحالة A يسجل hypothesis_version=1 وفي B يسجل version=3 رغم أن النسختين المحفوظتين ليستا VALIDATED:

```text
SQLite / PostgreSQL, host / Docker:
persisted_status=draft,    claimed_status=validated, recorded_hypothesis_version=1
persisted_status=archived, claimed_status=validated, recorded_hypothesis_version=3
```

الاختبار: `test_claimed_hypothesis_status_cannot_override_persisted_version`، بمعلمتي draft/archived على محركين. **4 FAIL في كل تنفيذ للمصفوفة**؛ تكرر في المحاولة الأولى وبعد تصحيح fixture غير المتعلق به ثم في Docker. الأدلة: [test_final_identity_eligibility.py](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/test_final_identity_eligibility.py>)، [final_matrix_database/final-matrix.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/final_matrix_database/final-matrix.log>)، [docker-remediation-tests.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-remediation-tests.log>)، [failed-tests.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/failed-tests.json>).

**صلة العيب بمعيار القبول:** طلب §3 ينص على wrong hypothesis/version ورفض المقابض غير المتطابقة؛ docs §9 يعرّف السجل مصدرًا موثوقًا، و§11 وحارس الخدمة يشترطان VALIDATED. لا أطالب بأن تكون أحدث نسخة هي الوحيدة المقبولة، ولا أرفض status-only version المشروع. المثال B يمرر حقولًا متناقضة داخل مقبض واحد، والمثال A يعلن حالة لم تُحفظ قط. الأثر: تجاوز تسلسل البحث ونسبة اختبار held-out إلى نسخة لم تستوفِ شرطه. ليس ادعاء وصول عن بُعد أو تنفيذ أمر مالي.

**الإجراء المحدد للمطور:** حمّل HypothesisRecord المشار إليها، وتحقق من اتساق row_id/id/version/status/content_hash، ثم استعمل الهوية والحالة الموثوقتين في الحراس والكتابة والإرجاع. حافظ على انتقالات نفس content_hash الشرعية وعلى أهلية NOT_SUPPORTED وINSUFFICIENT_DATA. أعد الحالات الأربع الحالية دون تعديل توقعاتها، ثم اختبارات Phase 4 السابقة. لم أُصلح التطبيق ضمن هذه المراجعة.

## 6. PostgreSQL والترحيلات والاستمرارية

**PASS للبنية والترحيل والقيود.** جميع القواعد جديدة ومخصصة لهذه المراجعة، ولا اختبار ضد قاعدة مستخدم أو إنتاج. تحققت نهاية العمل من توقف **16 عنقودًا محليًا** وغياب postmaster.pid. بيانات الاختبارات مؤقتة، وحُفظت السجلات قبل إيقافها.

نُفذت على PostgreSQL 16 السلسلة ذات 7 revisions حتى d28f2cabc5e3: `upgrade head`، `alembic check`، `downgrade base`، ثم `upgrade head`، كلها exit=0. اختبارات البيانات السابقة للترحيل والترحيل الذري وrollback اجتازت. اختبارات المراجع المركبة الثلاثة رفضت الإحالات اليتيمة على PostgreSQL، ثم استمر استخدام المعاملة بعد rollback. حفظت إعادة تشغيل الخادم الجداول الأربعة للبحث ونسخ الفرضية وhashes والمقاييس، مع إعادة تنفيذ تعطي النتائج نفسها.

أدلة: [postgres-disposable.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/postgres-disposable.json>)، [pg-version.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/pg-version.log>)، [pg-check.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/pg-check.log>)، [migration_database/postgres-disposable.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/migration_database/postgres-disposable.json>)، [research_restart_database/deep-replay-verify.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/research_restart_database/deep-replay-verify.log>)، [corrected_database/corrected-review.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/corrected_database/corrected-review.log>)، [final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/final-verification.json>). نجاح قيود PostgreSQL لا يمنع P4FA-01؛ النسخ المتناقضة موجودة فعليًا، فالـ FK وحده لا يتحقق من صدق status في المقبض.

## 7. Docker

الصورة `atlas-qa-p2-b4848160:d0521a5` بُنيت `--no-cache` من snapshot للرأس `d0521a50e7fc43decee06605bdf83befce281485`. Compose استخدم مشروعًا منفصلًا `atlas-qa-p2-b4848160` ومنافذ loopback وقواعد خاصة للـ QA والـ replay والبحث، وأزيلت حاوياته وvolumes بعد حفظ الأدلة.

| البوابة | النتيجة والدليل |
|---|---|
| بناء نظيف | PASS، exit=0 — [docker-build.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-build.log>) |
| pip check داخل الصورة | PASS، exit=0 — [docker-pip-check.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-pip-check.log>) |
| dependency lock وعلامات Linux | PASS، القفل يطابق المثبت وuvloop صحيح — [docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-acceptance.json>) |
| مستخدم غير root | PASS، atlas — [docker-user.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-user.log>) |
| Compose والصحة | PASS، api وpostgres healthy وhealth/ready=ok — [compose-ps.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/compose-ps.log>) |
| migration upgrade/check/down/up | PASS، كل exit=0 — [docker-migrate-check.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-migrate-check.log>) |
| Phase 4 السابقة | 255 PASS، تتضمن الحالات الثلاث السابقة دون تعديل — [container-remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/container-remediation.xml>) |
| Phase 2 collector | PASS، صفر موقّع محفوظ ثم يُقرأ بعد restart — [docker-zero-persistence.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-zero-persistence.log>) |
| Phase 3 replay | PASS، نفس hashes/metrics بعد restart — [docker-deep-replay.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-deep-replay.log>) |
| Phase 4 research flow | PASS للمسار الصحيح ونسخ الفرضية وإعادة الإنتاج — [docker-research-smoke.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-research-smoke.log>) و[docker-research-replay.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-research-replay.log>) |
| المصفوفة الجديدة | 42 PASS و4 FAIL تخص P4FA-01 |
| log secrecy وsimulation-only | PASS للمسبارات المنفذة — [docker-security.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-security.log>) و[docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-acceptance.json>) |
| التنظيف | PASS، لا حاويات/volumes لهذا المشروع ولا .env مؤقتة في snapshot — [final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/final-verification.json>) |

مجموعة pytest داخل الصورة **545 PASS و5 FAIL**: أربعة للعيب الجديد وواحد لتشخيص Decimal السابق، exit=1. سجل أوامر/بوابات Docker يحوي **{'PASS': 59, 'FAIL': 1}**؛ هذه الأعداد ليست pytest إضافية. لهذا لا أصف القبول الكلي داخل الحاوية بأنه PASS رغم نجاح البنية التشغيلية.

## 8. الأوامر الدقيقة وحفظ الأدلة

سجل argv وcwd وexit لكل عملية: [command-index.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/command-index.json>). المتوقّع لاختبار مدعوم PASS وexit=0؛ النتائج أعلاه من JUnit وexit الحقيقي للـ pytest. بعض مشغلات الأدلة ترجع 0 بعد حفظ pytest فاشل وإغلاق قاعدة QA؛ لم أستخدم exit المشغل بدل نتيجة الاختبار.

```powershell
# من C:/Users/ABDULRAHMAN/AiBot، قواعد مؤقتة تنشئها المشغلات نفسها
& .venv/Scripts/python.exe reports/evidence/phase4_accepted/run_regressions.py
& .venv/Scripts/python.exe reports/evidence/phase4_accepted/run_final_matrix_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_accepted/run_docker_acceptance.py
```

الأوامر الداخلية الرئيسية من snapshot، وبمفسر .venv الخاص بالمشروع:

```text
python -m pytest --junitxml=../evidence/phase4_accepted/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase4_accepted/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase4_accepted/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase4_accepted/network.xml
python -m pytest ../evidence/phase4_accepted/test_phase4_independent.py -c pyproject.toml --junitxml=../evidence/phase4_accepted/phase4-review.xml
python -m pytest ../evidence/phase4_accepted/test_phase4_followup.py -c pyproject.toml --junitxml=../evidence/phase4_accepted/phase4-followup.xml
python -m pytest ../evidence/phase4_accepted/test_corrected_acceptance.py -c pyproject.toml --junitxml=../evidence/phase4_accepted/corrected-review.xml
python -m pytest ../evidence/phase4_accepted/test_final_identity_eligibility.py -c pyproject.toml --junitxml=../evidence/phase4_accepted/final-matrix.xml
python -m ruff check .
python -m pip check
```

مشغلات PostgreSQL تضبط DATABASE_URL وATLAS_TEST_DATABASE_URL لعنقود جديد فقط؛ ATLAS_PG_ALLOW_RESTART=1 خاص به. الشبكة فُعلت بـ ATLAS_ALLOW_NETWORK_TESTS=1. أوامر Docker الكاملة بأسماء المشروع والمنافذ والصورة محفوظة في JSON؛ نصوص stdin محفوظة في runner ومساعديه.

## 9. الأمن والقيود والقرار النهائي

نجحت اختبارات Phase 1 الخاصة بالسجلات وDSN وbytes وLogRecord والاستثناءات. فُحصت السجلات النهائية و/info بالسر الصناعي للعنقود، ولم يظهر. لا أمر مالي حي أو واجهة تداول موثقة أضيفت؛ dry_run_only=true وlive_trading_supported=false، والواجهة العامة لا تعرض create_order/cancel_order/withdraw/transfer أو حسابًا موثقًا. لم تُستخدم أسرار حقيقية. الدليل: [security-static-runtime.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/security-static-runtime.log>) و[docker-security.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/docker-security.log>).

لا أدعي sandbox لأي Python تعسفية، ولا أختبر مزود LLM خارجيًا غير موجود. حدود المرحلة الموثقة باقية: البحث محاكاة تاريخية، evidence تُحفظ ولا يُثبت صدقها، وSQLite لا يضمن SQL triggers المكافئة لـ PostgreSQL. لا ضمان توافر دائم للتبادل العام. لم أفرض شروط قبول جديدة لهذه الحدود. GitHub Actions لم يُشغّل في هذه الجولة ولم يُدّع نجاحه؛ البنية المحلية المطلوبة نُفذت. لم يُرسل إشعار Telegram؛ التقرير والأدلة محفوظة محليًا.

**القرار النهائي: FAIL.** أقرّ نجاح إصلاحي P4F-01/P4F-02 الأصليين و255 حالة Phase 4 السابقة في كل بيئة، لكن شرط التحقق من مقبض الفرضية ودورة TEST لا يكتمل مع P4FA-01 المثبت. المطلوب من Claude إصلاح هذه الفجوة المحددة ثم إعادة الاختبارات دون تخفيفها. لم أعدل التنفيذ أو الاختبارات القديمة، ولم أدفع أو أدمج فرعًا، ولم أبدأ Phase 5.

النتائج الآلية: [QA_REPORT_PHASE4_ACCEPTED.json](<C:/Users/ABDULRAHMAN/AiBot/reports/QA_REPORT_PHASE4_ACCEPTED.json>). جميع الحالات: [test-results.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/test-results.json>). بصمات الأدلة: [evidence-sha256.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_accepted/evidence-sha256.json>).
