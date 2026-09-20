# Atlas AI — Independent QA Report — Phase 4

## 1. القرار التنفيذي

**Overall: FAIL — Phase 4 غير مقبولة للإصدار.** البنية التحتية عملت فعليًا: PostgreSQL 16 وDocker والبناء النظيف والترحيلات وفحوص الصحة والحفظ بعد إعادة التشغيل نجحت. سبب الرفض عيوب قابلة لإعادة الإنتاج في أمان أخطاء التحقق، وحدود نوافذ البحث، وربط التقييم بالمواصفة المقبولة، وحماية فترة TEST.

العدّ الفعلي من ملفات JUnit: **2230 تنفيذًا للاختبارات = 2184 PASS + 46 FAIL**، إضافة إلى **5 SKIP**، و**0 BLOCKED**. المجموع المحدد 2235 حالة. تتضمن الأعداد إعادة بعض الحالات على Windows وداخل Linux/Docker؛ ليست 2230 اختبارًا فريدًا. لم أعدّ SKIP أو deselected نجاحًا، ولم أضف أوامر البناء والفحوص المساعدة إلى عدد pytest.

**44 تنفيذًا فاشلًا ترتبط بسبع مشكلات Phase 4** موضحة أدناه. الفشلان الآخران إعادة لاختبار تشخيصي قديم يفترض نوع استثناء خاصًا لمدخل Decimal خام خارج عقد JSON المدعوم؛ أبقيته دون تعديل وأعرض نتيجته FAIL كما حدثت، ولا أعيد فتح قبول Phase 3 بسببه.

## 2. الإصدار والبيئة وسلامة المراجعة

| البند | القيمة |
|---|---|
| SHA المختبر | `b386577a74ad1535a9b4258e32e8ac3e034fe64d` |
| خط أساس Phase 3 المقبول | `a1f593d131112942cb0364d771431eb99c6a8b40` |
| الفرع | `fix/phase1-qa-remediation` |
| تاريخ التنفيذ | 2026-09-20، Europe/Istanbul |
| المضيف | Windows build 26200، Python 3.11.9 داخل `.venv` |
| PostgreSQL المحلي | 16.10، عناقيد مؤقتة مستقلة على loopback ومنافذ عشوائية |
| Docker | Engine 29.8.0 / Docker Desktop 4.91.0 / Compose v5.5.1، Linux/WSL2 |
| Python داخل الصورة | Python 3.12.14 |
| الصورة المختبرة | `atlas-qa-p2-7a764ce5:b386577` |
| Snapshot المصدر | [phase4_qa_snapshot](<C:/Users/ABDULRAHMAN/AiBot/reports/phase4_qa_snapshot>) |

قُرئت وثائق `phase-4.md` و`QA_HANDOFF.md` و`architecture.md`، وملفات schema/validator/compiler/research/evaluation/persistence والترحيل الجديد، ومقارنة الكود مع خط الأساس. الدليل: [implementation.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/implementation.diff>) و[changed-files.txt](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/changed-files.txt>). تغييرات app/tests/docs/scripts: 28 ملفًا، 6671 إضافة و278 حذفًا؛ قائمة Git الكاملة تشمل أيضًا تقارير وأدلة سابقة.

اختُبرت نسخة أرشيف من SHA المحدد. تحقق ختامي من **127 ملف مصدر** ومن تطابق **19 ملف QA مستقل سابق** حرفيًا مع بصماتها السابقة، إضافة إلى اختبار `reports/qa_tests/test_independent.py` المنقول مع المصدر. لا تغييرات في تنفيذ Claude أو اختباراته أو وثائقه أو الاختبارات السابقة؛ كل إضافاتي تحت `reports/`. لا push ولا merge ولا Phase 5. أدلة السلامة: [final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/final-verification.json>)، [original-tests-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/original-tests-verification.json>)، [protected-working-tree-diff.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/protected-working-tree-diff.log>).

## 3. الاختبارات المنفذة والأعداد

المتوقع للاختبارات الداخلة في العقد: نجاح assertions دون خطأ. النتيجة الفعلية وexit موضحان هنا؛ تفاصيل كل حالة ورسالة فشلها في [test-results.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/test-results.json>)، والفشل فقط في [failed-tests.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/failed-tests.json>).

| المجموعة ودليل JUnit | PASS | FAIL | SKIP | BLOCKED | exit للـ pytest |
|---|---:|---:|---:|---:|---:|
| المشروع: الوحدات والتكامل الافتراضي — [project.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/project.xml>) | 1038 | 0 | 0 | 0 | 0 |
| كل تكامل PostgreSQL للمشروع — [postgres-executed.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/postgres-executed.xml>) | 85 | 0 | 0 | 0 | 0 |
| الشبكة العامة، منفصلة — [network.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/network.xml>) | 7 | 0 | 0 | 0 | 0 |
| Phase 1: QA والأمن والتسجيل — [independent.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/independent.xml>) | 74 | 0 | 0 | 0 | 0 |
| HTTP/TCP حي — [live-http.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/live-http.xml>) | 5 | 0 | 0 | 0 | 0 |
| Phase 2: المراجعة الأصلية — [phase2-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/phase2-review.xml>) | 42 | 0 | 3 | 0 | 0 |
| الصفر الموقّع الأصلي — [decimal-zero.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/decimal-zero.xml>) | 4 | 0 | 0 | 0 | 0 |
| قبول الصفر والدقة — [zero-acceptance.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/zero-acceptance.xml>) | 34 | 0 | 0 | 0 | 0 |
| Phase 3: المراجعة الأصلية — [phase3-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/phase3-review.xml>) | 56 | 0 | 2 | 0 | 0 |
| Phase 3: المتابعة — [phase3-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/phase3-followup.xml>) | 7 | 0 | 0 | 0 | 0 |
| تكامل الجمع والمحاكاة — [phase3-collection.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/phase3-collection.xml>) | 10 | 0 | 0 | 0 | 0 |
| حتمية Decimal — [determinism.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/determinism.xml>) | 95 | 0 | 0 | 0 | 0 |
| قبول معالجة Phase 3 — [remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/remediation.xml>) | 75 | 0 | 0 | 0 | 0 |
| Decimal عبر التخزين — [decimal-stored.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/decimal-stored.xml>) | 2 | 0 | 0 | 0 | 0 |
| ترحيل بيانات Phase 3 السابقة — [migration-backfill.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/migration-backfill.xml>) | 2 | 0 | 0 | 0 | 0 |
| التمثيل canonical دون فقد — [lossless.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/lossless.xml>) | 62 | 0 | 0 | 0 | 0 |
| حدود العقد السابقة — [boundaries.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/boundaries.xml>) | 12 | 1 | 0 | 0 | 1 |
| Phase 4: الاختبارات المستقلة الجديدة — [phase4-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/phase4-review.xml>) | 153 | 17 | 0 | 0 | 1 |
| Phase 4: متابعة العيوب والترحيل — [phase4-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/phase4-followup.xml>) | 10 | 5 | 0 | 0 | 1 |
| إعادة اختبارات مختارة داخل Docker — [container-remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/container-remediation.xml>) | 411 | 23 | 0 | 0 | 1 |
| **المجموع** | **2184** | **46** | **5** | **0** | — |


كل **1130 اختبارًا تابعًا للمشروع** نجح: 1038 افتراضيًا، و85 PostgreSQL، و7 شبكة. تشغيل الاختبارات الافتراضي استبعد 92 حالة بالـ markers؛ نُفذت هذه الحالات لاحقًا في المجموعتين المنفصلتين. بلغت تغطية الأسطر في التشغيل الافتراضي نحو 95%، لكنها لا تكفي لإثبات معايير القبول كما تظهر العيوب المستقلة.

حالات SKIP الخمس هي فروع SQLite لاختبارات تزامن PostgreSQL أو حماية SQL غير الموعودة على SQLite. نُفذت نظائرها على PostgreSQL ونجحت. لم يُتجاوز اختبار بسبب غياب PostgreSQL أو Docker.

الاختبار القديم `test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]` فشل على المضيف وفي Docker: البيانات الخام غير القابلة لتسلسل JSON تُرفض، لكن الاستثناء الفعلي `TypeError` بدل `StatementError` الذي يتوقعه الاختبار. هذا التمييز موثق في المراجعة السابقة؛ ليس قبولًا لبيانات فاسدة ولا تراجعًا مثبتًا في Phase 4.

### الأوامر الفعلية وإعادة التنفيذ

كل `argv` وcwd وexit محفوظ في [command-index.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/command-index.json>)، مع سجل مستقل `.log` و`.exit`. أوامر pytest التالية شُغلت من snapshot، باستخدام `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe`. متغيرات اتصال PostgreSQL ضُبطت فقط داخل مشغلات إنشاء البيئة المؤقتة؛ لا ينبغي توجيهها إلى قاعدة موجودة.

```powershell
# من C:/Users/ABDULRAHMAN/AiBot
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_local.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_disposable_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_review_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_determinism_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_followup_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_collection_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_remediation_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_decimal_stored_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_migration_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_lossless_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_boundaries_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_phase4_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_phase4_followup_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_research_restart.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_docker_acceptance.py
```

المشغلات تنشئ البيئة وتجمع الأدلة ثم تنظف التشغيل حتى عندما ترجع اختبارات العيوب exit=1؛ **exit للمشغل ليس بديلًا عن exit للـ pytest**. أمرَي الاختبارات الجديدة الفعليين:

```text
python -m pytest ../evidence/phase4_independent/test_phase4_independent.py -c pyproject.toml --junitxml=../evidence/phase4_independent/phase4-review.xml
python -m pytest ../evidence/phase4_independent/test_phase4_followup.py -c pyproject.toml --junitxml=../evidence/phase4_independent/phase4-followup.xml
```

نتيجتهما **153 PASS / 17 FAIL، exit=1** و**10 PASS / 5 FAIL، exit=1**. النسخ الأصلية الجديدة محفوظة ولم تُعدّل للحصول على PASS. اختبار سجل PostgreSQL في الملف الأول لم يعزل إعداد logger السابق، لذلك نجاحه وحده لا يثبت الأمان؛ أُضيف اختبار مستقل `force=True` يتحقق أولًا من وجود الحدث، وفشل على المحركين. لم يُعدّل الاختبار الأول.

## 4. نتائج المراجعة الوظيفية والمعمارية

| المجال | النتيجة المستقلة |
|---|---|
| خط الأساس والاستيراد | PASS للاختبارات السابقة الداخلة في العقد؛ 9 حالات استيراد بعملية Python جديدة تغطي الوحدات الثلاث منفردة وجميع ترتيباتها وlazy re-exports. لم تظهر تبعية على استيراد سابق. TYPE_CHECKING والتأجيل يغيران رسم الاستيراد، دون تراجع محاكاة مثبت. |
| schema المغلق | PASS ضمن واجهة المستندات المدعومة: حقول exec/eval/expression/command/module/url في المواقع المختبرة مرفوضة؛ discriminator غير معروف، callable، أشجار غير صالحة، SQL/shell في مواضع الأرقام، والإزاحات المستقبلية مرفوضة. لا تنفيذ تعبيري أو استيراد ديناميكي للمستند. description نص خامل مسموح عمدًا. |
| النظر إلى المستقبل داخل compiler | PASS للإزاحات 0 و1 و5000، ورفض القيم السالبة/المشوهة/5001؛ تغيير الشموع بعد T لم يغير القرار عند T لكل أنواع الشروط والمعاملات المختبرة. هذا منفصل عن تسرب **حد الفترة** P4-02. |
| validator | يرفض ولا يصلح صامتًا؛ تعدد الأخطاء والتكرار حتميان في المدخلات المختبرة. **FAIL لأمان path/detail والسجل: P4-01**. |
| compiler والحساب | نتائج يدوية لـ SMA/stdev/highest/lowest/sum، مصادر OHLCV، المقارنات الست، boolean/crossing، وحتمية Decimal نجحت؛ **P4-06** عند NOT لنافذة غير مكتملة. |
| الهوية canonical | إعادة ترتيب القاموس والتمثيل العددي المكافئ لا تغير hash؛ اختلاف عند الجزء 1e-60 محفوظ؛ السياق العددي العدائي لا يغير النتيجة أو سياق المستدعي. **ربط الهوية بالتقييم يفشل: P4-03**. |
| الإصدارات وعدم التعديل | إضافة نسخ للحالة، بقاء النسخ القديمة، changed/unchanged specification، ومنع ORM UPDATE/DELETE نجحت. PostgreSQL يرفض SQL UPDATE/DELETE لكل الجداول الأربعة. توجد فجوة مراجع P4-05. |
| evidence | الأنواع الأربعة محفوظة؛ FACT مع URL/paper/research_note مرفوض؛ الأنواع والمحددات المشوهة وغياب provenance للمؤلف model مرفوضة. تكرار نفس المرجع محفوظ كسجلين متسلسلين؛ لا عقد يفرض حذف المكرر الدلالي. لا يتم جلب locator أو التحقق من صدق العلم الذي يصفه. |
| النموذج وLLM | دورة البحث تعمل دون مفتاح أو مزود أو SDK خارجي؛ مخرجات نموذج عدائية تمر بالـ validator وتُرفض دون تجربة. **النموذج الافتراضي يغير القاعدة بين الفرضية والمواصفة: P4-07**. |
| أدوار النوافذ | رفض role مجهول، نافذة خارج الدور وTEST على DRAFT نجح. **FAIL لنهاية الفترة P4-02 ولدورة TEST المباشرة P4-04**. اسم التدريب في التنفيذ development؛ full دور صريح موثق ولم أعتبره عيبًا بذاته. |
| تكامل Phase 3 | تكرار المسار الصحيح أعاد النتائج الكاملة والإشارات والأوامر والتداولات والمقاييس وdataset fingerprint وconfig hash نفسها، قبل وبعد restart. حماية T/T+1 والرسوم والانزلاق واختبارات Decimal السابقة نجحت. |

راجعت أصناف `IssueCode` الاثني عشر. فحص المدخلات سجل تسعة أصناف فعلية؛ `unsupported_indicator` و`future_data` و`arbitrary_code` أسماء معلنة، لكن mapper يصنف أمثلتها ضمن `malformed_expression` و`invalid_parameter` و`unknown_field`. `entry=never` يولد `ambiguous_timing` و`impossible_lookback`. هذا تصنيف خشن صريح في الكود، لا دليل على تجاوز التحقق، ولم أجعله شرط إصدار جديدًا. الدليل [contract-audit.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/contract-audit.json>).

## 5. العيوب القابلة لإعادة الإنتاج

| ID | الخطورة | المشكلة | تنفيذات الفشل |
|---|---|---|---:|
| P4-01 | Medium | ظهور المدخل المرفوض في أخطاء التحقق والسجل النهائي | 20 |
| P4-02 | High | تجاوز الحد نصف المفتوح وقراءة شمعة من الفترة التالية | 4 |
| P4-03 | High | تسجيل بصمة مواصفة لا تطابق القاعدة المنفذة وقبول سجل مرفوض في التقييم | 8 |
| P4-04 | High | دورة واحدة تنشئ قاعدة جديدة وتقيّمها مباشرة على TEST | 4 |
| P4-05 | Medium | حفظ مواصفة مقبولة مرتبطة بنسخة فرضية غير موجودة | 4 |
| P4-06 | Medium | NOT يحوّل نافذة مؤشر غير مكتملة إلى إشارة دخول | 2 |
| P4-07 | Medium | النموذج الحتمي الافتراضي يقترح قاعدة مختلفة عن الفرضية التي كتبها | 2 |


الفشل في أكثر من محرك وداخل Docker محسوب كتنفيذات متعددة للمشكلة نفسها، لا كعيوب جديدة. لجميع خطوات إعادة الإنتاج التالية استخدم مشغلَي Phase 4 المؤقتين أعلاه؛ اسم الاختبار يحدد الـ reproducer الكامل المحفوظ.

### P4-01 — المدخل المرفوض يظهر في الأخطاء والسجل

**الخطورة: Medium.** المواقع: [app/strategies/validator.py:132](<C:/Users/ABDULRAHMAN/AiBot/app/strategies/validator.py:132>)، [app/strategies/validator.py:206](<C:/Users/ABDULRAHMAN/AiBot/app/strategies/validator.py:206>)، [app/strategies/validator.py:224](<C:/Users/ABDULRAHMAN/AiBot/app/strategies/validator.py:224>)، [app/research/repository.py:261](<C:/Users/ABDULRAHMAN/AiBot/app/research/repository.py:261>)، [app/research/repository.py:291](<C:/Users/ABDULRAHMAN/AiBot/app/research/repository.py:291>).

1. جهّز payload صالحًا من fixture `payload()`.
2. ضع العلامة الصناعية `QA_RAW_HOSTILE` في schema_version أو timeframe أو symbol غير صالح أو discriminator أو اسم حقل إضافي.
3. نفذ `parse_specification()` واقرأ `ValidationReport.as_dict()`؛ ولـ timeframe نفذ `submit_specification()` ثم اقرأ `validation_issues` والسجل JSON النهائي بعد `configure_logging(..., force=True)`.

**المتوقع:** معلومات خطأ ثابتة وآمنة ومسار لا يعيد المدخل العدائي؛ لا يُسجل timeframe مرفوض. **الفعلي:** echo للعلامة في الرسالة أو المسار، وحفظها في error payload؛ والسجل النهائي يتضمن `"event_type":"specification_recorded", "status":"rejected", "timeframe":"QA_RAW_HOSTILE"`.

الاختبارات: `test_rejection_issues_never_echo_hostile_values`، `test_json_rejection_persists_without_echo_in_errors`، `test_force_isolated_rejected_timeframe_log`. تكرر الأثر على SQLite وPostgreSQL وفي Docker. هذه **إعادة بث نص غير موثوق مثبتة**؛ ليست ادعاء تسريب بيانات اعتماد حقيقية. حفظ المستند المرفوض نفسه في document جزء مقصود من التدقيق وليس هذا العيب.

**الإجراء المطلوب:** رسائل ثابتة بحسب نوع الخطأ بدل `msg` الخام أو `repr` للمدخل؛ ترميز آمن لمواضع المفاتيح غير المعروفة؛ تسجيل timeframe فقط بعد نجاح التحقق أو استخدام قيمة ثابتة للمرفوض. المحافظة على المستند الأصلي في قناة التدقيق المخصصة. العقد: docs/phase-4.md §4.

### P4-02 — نهاية الفترة تشمل أول شمعة من الدور التالي

**الخطورة: High.** المواقع: [app/research/service.py:317](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:317>) و[app/research/service.py:334](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:334>).

1. خزّن 20 شمعة اصطناعية كل ساعة بدءًا من `2026-01-01T00:00:00Z`.
2. أعلن development `[00:00,06:00)` وvalidation `[06:00,12:00)`.
3. قيّم المواصفة بالدور الافتراضي development وافحص Experiment.period_end وdataset_rows.

**المتوقع:** 6 شموع تنتهي عند 06:00 دون شمعة تفتح 06:00. **الفعلي:** **7 شموع، period_end=07:00** مقابل حد الفرضية 06:00. مرّر service الحد نصف المفتوح كما هو إلى loader ذي end شامل لوقت فتح الشمعة. حارس الدور قَبِل الحد ثم تجاوزته البيانات الفعلية.

الاختبار: `test_research_half_open_window_excludes_next_role_boundary`، فشل على المحركين والمضيف والحاوية. **الإجراء المطلوب:** مواءمة استعلام Phase 4 مع `[start,end)` والتحقق من بيانات التجربة وmetadata معًا، دون كسر العقد الشامل المقبول في Phase 3. هذا يمنع عزلًا صحيحًا لـ development/validation/test وفق §11.

### P4-03 — التقييم لا يربط المواصفة المنفذة بالسجل المقبول

**الخطورة: High.** المواقع: [app/research/service.py:265](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:265>)، [app/research/service.py:349](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:349>)، [app/research/service.py:355](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:355>).

1. احفظ مواصفة A بشرط close > 5.
2. أنشئ مواصفة B صالحة بشرط close > 999.
3. مرّر StoredSpecification الخاصة بـ A وspecification الخاصة بـ B إلى `evaluate_specification()`، ثم commit واقرأ التقييم.
4. في reproducer الثاني مرّر StoredSpecification مرفوضة مع مواصفة صالحة منفصلة.

**المتوقع:** رفض عدم التطابق والسجل المرفوض قبل التنفيذ، أو تحميل المواصفة المقبولة مباشرة من السجل الموثوق. **الفعلي:** تشغيل B مع تسجيل hash الخاصة بـ A؛ وفي الحالة الثانية evaluation_hash فارغة مع `validation_status="accepted"`.

```text
claimed  = 09e5aa674f085106eb9e0baff2052e1ad8cac8cf4722c3ecaa3a2df7bd4df842
executed = 2de67c6ff01083b2da92c08179338681307c023ff7720285340e2e4473dcbea1
```

الاختباران: `test_evaluation_refuses_mismatched_specification_identity` و`test_rejected_record_cannot_be_evaluated_as_accepted`. لا يحتاج reproducer إلى تعديل SQL أو تجاوز Pydantic؛ يستخدم واجهة الخدمة وأنواعًا عادية. **الإجراء المطلوب:** التحقق من وجود الصف وقبوله وانتمائه للفرضية/الإصدار وتطابق hash، والأفضل اشتقاق التنفيذ من canonical المحفوظ نفسه. الأثر: سجل غير صحيح لإعادة الإنتاج، مخالف §9.

### P4-04 — تجاوز قاعدة تجميد المواصفة قبل TEST

**الخطورة: High.** المواقع: [app/research/service.py:403](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:403>) و[app/research/service.py:440](<C:/Users/ABDULRAHMAN/AiBot/app/research/service.py:440>)؛ العقد الصريح في بداية الملف عند السطر 17.

1. نموذج حتمي يرجع فرضية جديدة ومواصفة صالحة، مع نوافذ development/validation/test.
2. استدعِ `run_research_cycle(..., split_role="test")` مرة واحدة.

**المتوقع:** رفض تقييم قاعدة أُنشئت للتو على النافذة المحجوزة للحكم النهائي. **الفعلي:** تُنشأ الفرضية والمواصفة، تُرفع الحالة إلى VALIDATED بمجرد قبول schema، ثم ينفذ TEST في الاستدعاء نفسه. لا يرفع `PeriodGuardError`.

الاختبار: `test_new_model_rule_cannot_immediately_evaluate_test_window`؛ تكرر على المحركين وداخل Docker. نجاح حارس TEST على DRAFT مباشرة لا يغطي هذا المسار. **الإجراء المطلوب:** فصل إنشاء/اقتراح القاعدة عن تقييم TEST، وربط TEST بمواصفة مقبولة ومجمّدة سابقًا وفق دورة الحياة الموثقة؛ لا يكفي تحويل enum في الاستدعاء نفسه.

### P4-05 — مرجع فرضية يتيم يُقبل ويُحفظ

**الخطورة: Medium.** المواقع: [app/database/models.py:739](<C:/Users/ABDULRAHMAN/AiBot/app/database/models.py:739>) و[app/research/repository.py:211](<C:/Users/ABDULRAHMAN/AiBot/app/research/repository.py:211>).

مرّر إلى `record_specification()` تقرير تحقق صالحًا، وhypothesis_id عشوائية غير موجودة وhypothesis_version=999، ثم commit. **المتوقع:** رفض المرجع غير الموجود؛ **الفعلي:** سجل مواصفة accepted محفوظ. `test_database_rejects_orphan_specification_reference` أثبت ذلك على PostgreSQL الحقيقي وكذلك SQLite وفي Docker.

**الإجراء المطلوب:** تحقق مرجعي صريح داخل repository أو قيد مركب مناسب إلى `(hypothesis_id,version)`؛ راجع ارتباطات evaluations المماثلة. لا أزعم أن كل جدول يخلو من FK: evidence يرتبط بصف الفرضية، وevaluation يرتبط بالتجربة. العيب المثبت هو رابط specification→hypothesis. هذه ملاحظة سلامة بيانات مرتبطة بقابلية تتبع البحث، ولا أجعل وجود FK بعينه شرطًا جديدًا للقبول.

### P4-06 — NOT لنافذة غير مكتملة ينتج ENTER

**الخطورة: Medium، والأثر محدود بحماية warmup.** الموقع: [app/strategies/compiler.py:143](<C:/Users/ABDULRAHMAN/AiBot/app/strategies/compiler.py:143>).

استخدم شرطًا `not(compare(SMA(period=3), ...))` مع تاريخ من شمعة واحدة، ثم استدعِ `CompiledStrategy.decide()` مع position فارغة. **المتوقع وفق عقد unavailable:** HOLD حتى اكتمال المدخل؛ **الفعلي:** المقارنة غير المتاحة تعود False ثم تقلبها NOT إلى True فيصدر ENTER.

الاختبار `test_not_of_unavailable_window_remains_unavailable` فشل على المضيف والحاوية. **لم أثبت صفقة مبكرة عبر محرك Phase 3 المعتاد** لأن effective_warmup يمنع ذلك هناك. **الإجراء المطلوب:** نقل unavailable خلال التركيبات boolean أو فرض اكتمال lookback في واجهة compiler، مع إبقاء حماية المحرك. لا أعتمد على هذه الملاحظة وحدها لرفض الإصدار.

### P4-07 — فرضية SMA 2/16 تتحول إلى مواصفة SMA 6/10

**الخطورة: Medium.** المواقع: [app/research/model.py:136](<C:/Users/ABDULRAHMAN/AiBot/app/research/model.py:136>) و[app/research/model.py:190](<C:/Users/ABDULRAHMAN/AiBot/app/research/model.py:190>).

أنشئ `DeterministicResearchModel()` دون تثبيت fast/slow، وResearchContext ببيانات fixture الافتراضية. استدعِ `generate_hypothesis(context)` ثم `propose_specification(hypothesis)`.

**المتوقع:** المواصفة تختبر القاعدة التي تصفها الفرضية وprovenance. **الفعلي:** hypothesis parameters هي `{"fast":2,"slow":16}` بينما specification parameters هي `{"fast":6,"slow":10}`. السبب اشتقاق الأولى من context.fingerprint والثانية من hypothesis.content_hash. تكرار كل مرحلة حتمي لكنه حتمي لقاعدتين مختلفتين.

الاختبار `test_default_model_proposes_the_rule_its_hypothesis_describes` فشل على المضيف وداخل Docker. **الإجراء المطلوب:** تحديد نافذتي SMA مرة واحدة وحفظهما في مصدر واضح للفرضية ثم استعمالهما في المواصفة؛ اختبر المسار الافتراضي دون fast/slow مثبتين. fixture المثبتة في smoke لا تكشف هذا العيب.

## 6. PostgreSQL والترحيلات وDocker

**PostgreSQL والبنية التشغيلية: PASS. قبول المنتج داخل Docker: FAIL بسبب الاختبارات أعلاه.** لا يوجد blocker للبنية المحلية.

استُخدمت 13 بيئة PostgreSQL محلية مؤقتة، إضافة إلى cluster خاص بـ Compose باسم `atlas-qa-p2-7a764ce5` وقواعد QA منفصلة للـ regressions والـ restart والـ research. لم أستخدم قاعدة مستخدم أو إنتاج. أُوقفت العناقيد الـ13، وأُزيلت حاويات وvolumes مشروع Compose الخاص بهذه المراجعة، وأُزيل ملف `.env` المؤقت. بقيت الصورة والأدلة للمراجعة.

| الفحص | الأمر/المسار الفعلي | النتيجة والدليل |
|---|---|---|
| PostgreSQL project integration | `python -m pytest -m postgres ...` داخل runner المؤقت | 85 PASS / exit=0، [postgres-executed.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/postgres-executed.xml>) |
| سلسلة الترحيلات الست | `python -m alembic upgrade head` ثم `check` ثم `downgrade base` ثم `upgrade head` | كلها exit=0؛ [phase4_database/pg-upgrade.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/phase4_database/pg-upgrade.log>)، [phase4_database/pg-check.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/phase4_database/pg-check.log>) |
| إبقاء بيانات Phase 3 | downgrade إلى `9f2c41d7ba85`، زرع experiment، upgrade/downgrade مرتين والمقارنة | PASS، [phase4-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/phase4-followup.xml>) |
| atomic failure للترحيل الجديد | جدول تصادمي داخل قاعدة QA فقط، فشل upgrade متوقع ثم rollback | PASS: revision بقيت السابقة ولم يبق جدول جزئي؛ إزالة التصادم ثم upgrade ناجح |
| SQL UPDATE/DELETE | كل من research_hypotheses وstrategy_specifications وresearch_evidence وhypothesis_evaluations | الرفض وrollback نجحا؛ ORM على المحركين، triggers على PostgreSQL |
| بناء نظيف | `docker build --no-cache --progress=plain -t atlas-qa-p2-7a764ce5:b386577 .` | exit=0، [docker-build.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-build.log>) |
| الاعتماديات بالصورة | `docker run --rm atlas-qa-p2-7a764ce5:b386577 pip check` ومقارنة pip freeze بالقفل وعلامات Linux | exit=0، No broken requirements found؛ [docker-pip-check.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-pip-check.log>)؛ lock مطابق |
| التشغيل دون root | `docker run --rm atlas-qa-p2-7a764ce5:b386577 whoami` | atlas / exit=0، [docker-user.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-user.log>) |
| Compose والصحة | `docker compose --project-name atlas-qa-p2-7a764ce5 --file <snapshot>/docker-compose.yml up -d --build --wait --wait-timeout 180` | postgres وapi healthy؛ HTTP health/ready=ok، [compose-ps.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/compose-ps.log>) |
| Phase 2 داخل الحاوية | docker_zero_collect.py ثم verify بعد restart | PASS، [docker-zero-collect.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-zero-collect.log>) و[docker-zero-persistence.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-zero-persistence.log>) |
| Phase 3 داخل الحاوية | docker_phase3.py وdeep_replay_seed/verify | PASS قبل/بعد restart، [docker-deep-replay.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-deep-replay.log>) |
| Phase 4 داخل الحاوية | تشغيل scripts/research_smoke.py عبر runpy في قاعدة atlas_qa_research | 9 checks PASS / exit=0، [docker-research-smoke.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-research-smoke.log>) |
| QA الموسع داخل الحاوية | pytest لثمانية ملفات، argv والنص المرسل محفوظان في runner | 411 PASS / 23 FAIL / exit=1، [docker-remediation-tests.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-remediation-tests.log>) |
| حفظ نسخ الفرضية والجداول الأربعة | research_restart_seed.py ثم restart فعلي ثم research_restart_verify.py | PASS محليًا وفي الحاوية، [research_restart_database/deep-replay-verify.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/research_restart_database/deep-replay-verify.log>) و[docker-research-replay.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-research-replay.log>) |

السلسلة: `1087bf9d32ee → 2a4f1c9b7d10 → 446507b390b4 → 687b325adec0 → 9f2c41d7ba85 → b17a83531441`. نُفذت صعودًا ونزولًا، واستعادة triggers والتحقق من atomic rollback عمليًا؛ وجود ملف الترحيل لم يُستخدم دليل نجاح.

سجل Docker يحوي **57 عملية/بوابة ناجحة وواحدة فاشلة** هي batch الاختبارات المستقلة. هذا عدّ أوامر وعمليات إعداد ونسخ أيضًا، وليس 58 اختبار pytest إضافيًا. تقرير Docker النهائي نفسه FAIL وصحيح؛ لا أسمي نجاح build قبولًا للمنتج. تفاصيل commands والصورة وhealth: [docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-acceptance.json>).

## 7. الأمن والسجلات وحدود المحاكاة

اختبارات Phase 1 المستقلة الـ74 نجحت، بما فيها bytes المتداخلة وLogRecord.msg/args وIPv6 DSN وrepr/JSON والتسجيل المنظم والاستثناءات. طلبات HTTP/TCP الحية نجحت. لم يظهر سر قاعدة QA الاصطناعي في سجلات التشغيل أو /info. لا استخدام لاعتمادات حقيقية في المدخلات الهجومية.

`app/errors.py` وSAFE_DIAGNOSTIC_FIELDS **لم يتغيرا أصلًا منذ خط أساس Phase 3**؛ الحقول التسعة المذكورة في الطلب موجودة قبل Phase 4. تدقيق المصدر:

| الحقل | المصدر/الحد الفعلي |
|---|---|
| experiment_id | UUID ينشئه النظام |
| strategy | ثابت Phase 3 أو اسم specification مطابق regex وبحد 64 حرفًا؛ تعليق class constant لا يصف مصدر Phase 4 بالكامل |
| symbol | يحتوي `/`، وليس تحقق عضوية لدى البورصة؛ لا يصح وصفه كقائمة موثوقة شاملة |
| timeframe | قيمة متحققة في المسار المقبول؛ **نص مرفوض مقتطع في مسار record_specification، P4-01** |
| status | enums للحالة/الحكم |
| reason | reason codes ثابتة في log call sites الخاصة بـ Phase 4؛ نص سبب الانتقال محفوظ في قاعدة البيانات ولا يسجَّل كرسالة حرة |
| bars / trades / orders | أعداد صحيحة |

لا يزيل نجاح redaction مسؤولية منع إدخال النص غير الموثوق إلى السجل. P4-01 خرق مؤكد لهذا العقد، مع التمييز بين echo العلامة الصناعية وتسريب credential مثبت.

فحص واجهة PublicExchange على المضيف والحاوية لم يجد مسارًا مدعومًا لـ create_order/cancel_order/withdraw/deposit/transfer/set_leverage/fetch_balance/fetch_positions؛ ولا حقول اعتماد مفعّلة، ولا freqtrade. بقيت `/info` تُظهر dry_run_only=true وlive_trading_supported=false. compilation يصل إلى محاكي Phase 3 فقط، بلا eval/exec أو شبكة/نظام ملفات يوجهها المستند. الدليل [security-static-runtime.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/security-static-runtime.log>) و[docker-security.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/docker-security.log>).

هذا تحقق لواجهة البحث والبيانات العامة المدعومة، **وليس sandbox ضد شيفرة Python خبيثة خارجها**؛ مكتبة ccxt نفسها أوسع من wrapper. لم تُنفذ أي معاملة مالية أو وصول إلى حساب تداول موثّق.

## 8. القيود والملاحظات غير المانعة بذاتها

- الشبكة العامة اختُبرت منفصلة: 7 PASS؛ لم تُربط اختبارات الوحدات بحالة بورصة خارجية. هذا يثبت الإتاحة أثناء التنفيذ فقط.
- لا external LLM adapter في النطاق، ولا اختبار مزود غائب. الدورة الحتمية بلا مفاتيح عملت. لا optimisation أو Phase 5.
- SQLite تعتمد حارس ORM فقط؛ لم أطلب حماية SQL triggers مماثلة كشرط إضافي. التزامن وSQL immutability اختُبرا على PostgreSQL الحقيقي.
- evidence تخزن ادعاء المصدر ولا تثبت صحته؛ URLs نصوص خاملة وdescription يسمح نثرًا بما فيه نص يشبه الكود. لم تُصنف هذه الحدود المقصودة كتنفيذ تعسفي.
- fuzz محدود إلى حالات موثقة، وليس إثباتًا رياضيًا لكل مدخل؛ لا استنتاج أمان عام من التغطية المرتفعة.
- لم تُشغّل GitHub Actions؛ المهمة الحالية طلبت البنية المحلية وقد نُفذت. لا أدعي نجاح CI، ولا أضيفه blocker جديدًا. بقيت ملاحظتا /info غير الموثق والقفل دون hashes كما في الوثائق.
- فحص contract_audit المساعد واجه خطأ تجهيز أولًا: helper `payload(entry=[])` استبدل القائمة الفارغة بشرط افتراضي. حُفظت المحاولة في contract-audit-attempt1.log وcontract_audit_attempt1.py، ثم جرى تمرير القائمة مباشرة في **المسبار الجديد فقط**. لا خطأ منتج ولا تغيير اختبار سابق؛ نتائج pytest لم تتأثر.
- لم يُرسل إشعار Telegram ضمن هذه المراجعة؛ التقارير والأدلة محفوظة محليًا. لا ادعاء تسليم إشعار.

## 9. الإجراءات المطلوبة من Claude Code وRelease Gate

1. عالج P4-01 في **مصدر التشخيص**، وأعد الاختبارات التي تثبت عدم echo في path/detail/validation_issues والسجل النهائي المعزول.
2. عالج P4-02 بحدود نصف مفتوحة متسقة في الاستعلام والـ metadata، واختبار شمعة الحد على PostgreSQL.
3. اربط execution بالمواصفة المخزنة المقبولة وهويتها وملكيتها وإصدارها؛ ارفض mismatch وrejected record قبل المحاكاة — P4-03.
4. امنع اقتراح قاعدة جديدة والحكم عليها مباشرة في TEST ضمن نفس دورة البحث — P4-04، وفق قاعدة frozen specification الحالية.
5. ارفض المرجع اليتيم في P4-05؛ حافظ على append-only والـ rollback والبيانات السابقة أثناء أي ترحيل جديد.
6. صحح انتشار unavailable خلال NOT في P4-06 مع المحافظة على warmup المحرك.
7. استعمل مجموعة معلمات واحدة للفرضية والمواصفة في النموذج الافتراضي — P4-07.
8. أعد الملفات المستقلة نفسها دون تخفيف assertions، ثم كامل regression وPostgreSQL وDocker. لا يكفي نجاح مجموعة المشروع الحالية أو smoke مثبت المعلمات.

**قرار القبول النهائي: FAIL.** لا أوصي بقبول Phase 4 رسميًا قبل معالجة عيوب العقد الإلزامي وإعادة إثبات النتائج. لا أعيد فتح P1/P2/P3 بلا دليل جديد، ولا أبني القرار على حقول غير مدعومة أو شروط إصدار مخترعة. لم أعدّل التنفيذ ولم أدمج الفرع.

النتائج المقروءة آليًا: [QA_REPORT_PHASE4.json](<C:/Users/ABDULRAHMAN/AiBot/reports/QA_REPORT_PHASE4.json>). الأدلة الكاملة وبصماتها: [evidence-sha256.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase4_independent/evidence-sha256.json>).
