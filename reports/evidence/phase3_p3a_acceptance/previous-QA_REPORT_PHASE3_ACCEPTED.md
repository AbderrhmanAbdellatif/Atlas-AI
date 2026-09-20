# Atlas AI — Independent Phase 3 Acceptance Report

## 1. القرار التنفيذي

**Overall: FAIL — لا أوصي بقبول Phase 3 عند الالتزام المختبر.**

**نجحت الإخفاقات السابقة الستة، وبقيت الإخفاقات الأصلية الـ11 ناجحة دون تعديل اختباراتها.** أصلحت النسخة اعتماد قرار الفجوات وبصمة البيانات وconfig hash على سياق Decimal في حالات المراجعة السابقة، وبقيت P3-02/P3-03/P3-04 ناجحة.

لكن المراجعة المحدودة للتغيير الجديد أثبتت **عيبًا واحدًا جديدًا P3A-01**: `canonical_decimal_text()` يستخدم `normalize()` داخل دقة 60، فيقرّب إعدادًا يقبله التطبيق بدل أن يحفظ قيمته الدقيقة. قد يصبح إعدادان مختلفان بالبصمة نفسها، وتعيد الإعدادات المخزنة قرار **FILLED** بدل **SKIPPED_MIN_NOTIONAL**. تكرر العيب على SQLite وPostgreSQL وعلى المضيف والحاوية، وثبت غيابه في الالتزام السابق. هذا إخفاق في شرط الهوية وإعادة الإنتاج الموثق، لا اشتراط ميزة جديدة.

**1468 حالة pytest منفذة عبر البيئتين: 1462 PASS، و6 FAIL، و5 SKIP إضافية، و0 BLOCKED.** عدد الحالات المحددة 1473. دون تكرار الحاوية: **1294 منفذة، 1291 PASS، و3 FAIL، و5 SKIP**. الحاوية تعيد 174 حالة: 171 PASS و3 FAIL. الإخفاقات الستة هي ثلاث حالات للعيب نفسه نُفذت في بيئتين، وليست ستة عيوب.

البنية التحتية والترحيلات وRuff وpip check **PASS**؛ قبول التطبيق ككل **FAIL** بسبب P3A-01.

## 2. النسخة والبيئة والأدلة

- **SHA المختبر:** `3cf97a4cdeed1d6832a895484e126f306ca57b13`.
- الفرع: `fix/phase1-qa-remediation`؛ المقارنة مع `fc2c734787a4d1e017f3550a7ae82888cc3e1fa3`.
- قُرئ التقرير السابق `reports/QA_REPORT_PHASE3_FINAL.md`، ووثيقتا Phase 3 وQA_HANDOFF، وفرق التنفيذ وكل الاختبارات الدائمة الجديدة. لم تُستخدم نتائج Claude بديلًا عن إعادة التنفيذ.
- فرق التطبيق أربعة ملفات فقط: `app/backtest/config.py` و`dataset.py` و`service.py` و`app/evaluation/metrics.py`. لم تتغير خوارزمية التنفيذ أو الإحماء أو الترحيل أو قيود توقيت الأوامر. الإصلاحات السابقة أُعيد اختبارها عمليًا أيضًا.
- المصدر من `git archive` عند SHA المطلوب، في `reports/phase3_accepted_snapshot`. `source-manifest.json` يثبت بصمات ملفات اللقطة، و`implementation.diff` يحفظ الفرق، و`environment.json` يثبت مسار الوحدة المستوردة والحزم.
- Windows/Python 3.11.9 محليًا، Python 3.12 داخل Docker، PostgreSQL 16.10 مؤقت محليًا وPostgreSQL 16 داخل Compose؛ 59 حزمة Linux من lock مطابقة للصورة.
- الاختبارات المستقلة السابقة مطابقة بايتًا وبصمةً للأدلة السابقة؛ `preserved-tests.json`. أُضيف ملف QA جديد منفصل ولم يُعدّل أي اختبار سابق أو تنفيذ أو وثيقة للمطور. لا push ولا merge ولا بدء Phase 4.

**الأدلة:** `C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase3_accepted/`.
**النتائج الآلية:** [QA_REPORT_PHASE3_ACCEPTED.json](C:/Users/ABDULRAHMAN/AiBot/reports/QA_REPORT_PHASE3_ACCEPTED.json).

## 3. النتائج الفعلية

| الحزمة | PASS | FAIL | SKIP | BLOCKED | exit | دليل pytest |
|---|---:|---:|---:|---:|---:|---|
| المشروع الافتراضي | 816 | 0 | 0 | 0 | 0 | `project.xml` |
| PostgreSQL الأصلي مع restart | 65 | 0 | 0 | 0 | 0 | `postgres-executed.xml` |
| الشبكة العامة، منفصلة | 7 | 0 | 0 | 0 | 0 | `network.xml` |
| Phase 1 المستقلة | 74 | 0 | 0 | 0 | 0 | `independent.xml` |
| HTTP/TCP المستقلة | 5 | 0 | 0 | 0 | 0 | `live-http.xml` |
| Phase 2 المستقلة | 42 | 0 | 3 | 0 | 0 | `phase2-review.xml` |
| signed zero الأصلية | 4 | 0 | 0 | 0 | 0 | `decimal-zero.xml` |
| مصفوفة قبول الصفر | 34 | 0 | 0 | 0 | 0 | `zero-acceptance.xml` |
| Phase 3 المستقلة الرئيسية | 56 | 0 | 2 | 0 | 0 | `phase3-review.xml` |
| Phase 3 المتابعة | 7 | 0 | 0 | 0 | 0 | `phase3-followup.xml` |
| حدود جودة الجمع | 10 | 0 | 0 | 0 | 0 | `phase3-collection.xml` |
| اختبارات إصلاح الجولة السابقة | 75 | 0 | 0 | 0 | 0 | `remediation.xml` |
| بصمة البيانات المخزنة السابقة | 2 | 0 | 0 | 0 | 0 | `decimal-stored.xml` |
| الترحيل والتراجع الذري | 2 | 0 | 0 | 0 | 0 | `migration-backfill.xml` |
| مصفوفة الحتمية المستقلة الجديدة | 92 | 3 | 0 | 0 | 1 | `determinism.xml` |
| إعادة حزم Decimal والترحيل داخل الحاوية | 171 | 3 | 0 | 0 | 1 | `container-remediation.xml` |
| **الإجمالي عبر البيئتين** | **1462** | **6** | **5** | **0** | — | — |

المشروع وحده **888 PASS** = 816 افتراضيًا +65 integration +7 network. الحالات المستبعدة بالـmarkers في التشغيل الأول نُفذت منفصلة ولم تُحسب مرتين. SKIP الخمسة هي حراس SQLite السابقة للتزامن والـtrigger الخاص بـPostgreSQL؛ نُفذت نظائر PostgreSQL، ولا يُحسب SKIP نجاحًا.

هذه أعداد pytest، ولا تشمل أوامر الإعداد والتنظيف أو فحوص shell كأنها اختبارات إضافية. سجل Docker يحتوي **41 PASS و1 FAIL** للأوامر والتحقق؛ الفشل هو pytest الذي أثبت العيب الجديد. خروج runner بـ0 يعني اكتمال التسجيل والتنظيف، وليس نجاح اختباراته الداخلية ذات exit=1.

### الأوامر الدقيقة والأدلة

شُغلت البرامج الآتية من `C:\Users\ABDULRAHMAN\AiBot`، وهي محفوظة وتحتوي كامل الأوامر ومعاملات pytest وإنشاء قواعد الاختبار:

```powershell
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_local.py
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_disposable_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_review_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_followup_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_collection_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_remediation_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_decimal_stored_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_migration_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_determinism_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_accepted/run_docker_acceptance.py
```

أوامر subprocess الفعلية بمساراتها المطلقة وأكواد الخروج محفوظة في `local-commands.json` و`postgres-disposable.json` وكل `*_database/postgres-disposable.json` و`docker-acceptance.json` ومجمعة في JSON النهائي. لكل حزمة سجل `.log` وملف `.exit` وXML. تشمل الأوامر `pytest -m integration -rs` و`pytest -m network -rs` و`ruff check .` و`pip check` و`alembic upgrade head/check/downgrade base/upgrade head`.

مثال الاختبار الجديد، من مجلد اللقطة وبعد أن ينشئ runner قاعدة الاختبار الخاصة به:

```text
C:\Users\ABDULRAHMAN\AiBot\.venv\Scripts\python.exe -m pytest ../evidence/phase3_accepted/test_final_determinism.py -c pyproject.toml --junitxml=../evidence/phase3_accepted/determinism.xml
```

المتوقع: assertions ناجحة لجميع شروط الحتمية. الفعلي: **92 passed, 3 failed**، exit=1. داخل الحاوية، الحزم السابقة والجديدة معًا: **171 passed, 3 failed**، exit=1. الأدلة الإيجابية الأخرى: `816 passed`، و`65 passed`، و`All checks passed!`، و`No broken requirements found.`.

## 4. إعادة الحالات السابقة دون تعديل

| الحالة السابقة التي كانت تفشل | النتيجة الحالية |
|---|---|
| `test_fingerprint_and_service_independent_of_ambient_exponent_limit` | PASS |
| `test_configuration_hash_independent_of_decimal_capitals` | PASS |
| `test_gap_quality_verdict_is_independent_of_ambient_context[sqlite]` | PASS |
| `test_gap_quality_verdict_is_independent_of_ambient_context[postgres]` | PASS |
| `test_valid_stored_prices_remain_loadable_under_another_decimal_context[sqlite]` | PASS |
| `test_valid_stored_prices_remain_loadable_under_another_decimal_context[postgres]` | PASS |
| `test_builtin_strategy_does_not_depend_on_ambient_decimal_precision` | PASS |
| `test_metrics_do_not_depend_on_ambient_decimal_precision` | PASS |
| `test_walk_forward_enforces_warmup_per_slice` | PASS |
| `test_invalid_candle_duration_cannot_enable_execution_before_close[sqlite]` | PASS |
| `test_invalid_candle_duration_cannot_enable_execution_before_close[postgres]` | PASS |
| `test_exit_cannot_execute_before_signal_candle_close[sqlite]` | PASS |
| `test_exit_cannot_execute_before_signal_candle_close[postgres]` | PASS |
| `test_partial_collection_quality_is_honored_over_requested_range[sqlite-conflict_first]` | PASS |
| `test_partial_collection_quality_is_honored_over_requested_range[sqlite-conflict_last]` | PASS |
| `test_partial_collection_quality_is_honored_over_requested_range[postgres-conflict_first]` | PASS |
| `test_partial_collection_quality_is_honored_over_requested_range[postgres-conflict_last]` | PASS |

الحزمتان اللتان احتوتا الإخفاقات الستة أصبحتا **77 PASS**؛ الحزم الأصلية الثلاث للمرحلة الثالثة بقيت **73 PASS و2 SKIP**. كذلك نجحت جميع الاختبارات الدائمة الجديدة الـ74 ضمن حزمة المشروع.

## 5. تحقق P3R-01 — PASS

راجعت التنفيذ: المقارنة أصبحت `missing * denominator > numerator * expected` بأعداد Python الصحيحة، اعتمادًا على نسبة Decimal الدقيقة؛ لا قسمة عشرية في الحكم.

اختُبرت 15 حالة سياق مستقلة: prec=6/9/28/60 × HALF_EVEN/FLOOR/CEILING، مع ثلاث حالات إضافية لحدود Emax/Emin المقيدة حتى صفر، وcapitals=0، وclamp=1، وtraps لـInvalidOperation/Inexact/Rounded، وflags مبدئية لاختبار عدم تغيير المستدعي.

لكل سياق، قارنت النتائج بمرجع مستقل `fractions.Fraction`، بما فيه missing=1/expected=3/threshold=0.3333333، والمساواة 1/4 مع 0.25، وحدّا 0.249999999999999999 و0.250000000000000001، وصفر موقّع، وتسامح صفر وواحد، وأعداد فترات حتى 10^100. تطابقت النتائج وظل السياق كاملًا دون تغيير.

اختبار الخدمة على المحركين استبدل **في الاختبار فقط** النص البشري للنسبة بصفر، وأثبت بقاء القرار الصحيح: INVALID عند 0.3333333 وCOMPLETED عند 0.34. التنسيق لا يدخل في الحكم، والملفات التطبيقية لم تُعدّل.

## 6. تحقق P3R-02 — PASS

أُدخلت البيانات مرة واحدة بالسياق العادي ثم حُمّلت تحت السياقات الـ15 على SQLite وPostgreSQL. شملت القيم `1E-18` و`2E-18` و`1E+3` و`10000000000.000000000000000001` والحد `99999999999999999999.999999999999999999`.

النتائج: نفس OHLCV، وبصمة واحدة بين البيانات المبنية مباشرة والمخزنة، ودون InvalidOperation أو تسرب flags/traps أو تغيير سياق المستدعي. تغيير قيمة شمعة واحدة من 1E-18 إلى 2E-18 غيّر البصمة، مما يؤكد أن الثبات ليس تصادمًا بين بيانات مختلفة. الاختبارات القديمة الستة تضمنت أيضًا المسار الذي كان يفشل بعد تحميل بيانات صحيحة مخزنة؛ أصبح ناجحًا على المحركين.

هذه النتيجة تخص تحميل البيانات والبصمة في المجال الموثق. لم أغيّر قيد binding المعروف في أنواع قاعدة البيانات المقبولة سابقًا.

## 7. تحقق P3R-03 — أصل المشكلة PASS، وارتداد جديد FAIL

نجحت مقارنة config hash عبر السياقات الـ15، ومساواة `1000` و`1E+3`، و`0.00000001` و`1E-8`، وصيغ الصفر الموقّعة وغير الموقّعة حيث يسمح الإعداد بذلك. اختُبرت Decimal داخل معاملات استراتيجية متداخلة في dict/list عبر مسار hashing، وبقيت بصمتها قانونية وثابتة. التغييرات العددية العادية حتى 1e-18 ومعامل استراتيجية مختلف أنتجت بصمات مختلفة. ظل سياق المستدعي دون تغيير.

لكن **إزالة التمثيل الأُسي ليست عملية دقيقة في التنفيذ الحالي لكل القيم التي يقبلها الإعداد**: `normalize()` يقرّب إلى precision=60 أولًا. حالات التطبيع العادية ناجحة، بينما حد الدقة الجديد يكسر حفظ القيمة وإعادة الإنتاج كما يثبت P3A-01.

## 8. العيب الجديد P3A-01

**الشدة: High. الموضع: `app/backtest/config.py:157`، ضمن `canonical_decimal_text()`، ويصل أثره إلى `canonical()` و`config_hash()` وتخزين config JSON.**

### إعادة الإنتاج الدقيقة

1. استخدم رأس مال 10، ورسومًا وانزلاقًا صفرًا، وquantity_precision=0، وثلاث شموع بسعر 10، واستراتيجية ENTER عند الشمعة الأولى.
2. أنشئ إعدادًا بحد أدنى `Decimal("10")`، وآخر بحد أدنى `Decimal("10." + "0" * 59 + "1")`، أي **10 + 10^-60، وله 62 رقمًا معنويًا**.
3. كلاهما مقبول من `BacktestConfig` ومن `Settings.backtest_min_order_quote`. لا يوجد حد مقياس/دقة معلن أو مطبق على هذا الحقل؛ يُخزن ضمن JSON، وليس حقل OHLCV من نوع NUMERIC(38,18). الدليل المستقل `settings-threshold.log`.
4. شغّل الإعدادين. الأول ينتج FILLED، والثاني SKIPPED_MIN_NOTIONAL لأن notional=10 أقل من حده الفعلي. هذه مقارنة دقيقة في `app/backtest/execution.py:222`.
5. قارن config hash: **متطابق**، لأن canonical للحد الأعلى صار النص `"10"`.
6. احفظ تجربة الحد الأعلى، واقرأ config من DB، وابنِ `BacktestConfig.from_canonical(stored.config)` ثم أعد التجربة: الأمر يصبح **FILLED** بدل **SKIPPED_MIN_NOTIONAL** رغم أن الهوية المسجلة لم تتغير.

**المتوقع:** حفظ القيمة المقبولة كاملة، وبصمتان مختلفتان لإعدادين مختلفين يغيران قرار المحاكي؛ إعادة التشغيل من config المحفوظ تعيد القرار الأصلي.

**الفعلي:** تقريب صامت أثناء إنشاء الهوية والتخزين. الاختبار يثبت الفرق في القرار والصفقة/المركز، ولا يدعي تغير حقوق الملكية في مثال السعر الثابت؛ قيمتها النهائية 10 في كلا التشغيلين.

### الأدلة والسبب والنطاق

- `test_canonical_config_does_not_collapse_a_distinct_accepted_threshold` — FAIL.
- `test_persisted_configuration_replays_the_same_order_decision[sqlite]` — FAIL.
- `test_persisted_configuration_replays_the_same_order_decision[postgres]` — FAIL.
- الثلاثة تكررت داخل Docker. الأدلة: `determinism_database/determinism.log`، و`determinism.xml`، و`docker-remediation-tests.log`، و`container-remediation.xml`.
- المقارنة المستقلة بنفس المدخلات على اللقطتين: `canonical-comparison-previous.log` و`canonical-comparison-submitted.log`. عند `fc2c734` احتُفظ بالحد كاملًا، واختلفت البصمتان، وبقي replay=skipped_min_notional. عند `3cf97a4` أصبح الحد `10`، وتساوت البصمتان، وreplay=filled. العيب أُدخل في التغيير الحالي وليس إعادة فتح عيب قديم خارج النطاق.
- **النطاق الدقيق:** يحتاج المثال قيمة إعداد مقبولة تتجاوز دقة 60. لا دليل على تصادم في قيم أسعار Phase 2 ذات الدقة الموثقة 38؛ نجحت اختبارات مجالها كاملًا. مع ذلك فالسلوك الحالي لا يرفض إعداد الـ62 رقمًا، بل يستخدم قيمته الأصلية في المحاكاة ثم يخزن قيمة أخرى؛ لذلك لا يجوز اعتباره تنسيقًا تجميليًا أو مدخلًا مرفوضًا.

**الإصلاح المطلوب:** جعل التمثيل القانوني يحافظ على القيمة دون أي عملية حسابية مقربة، مثل تنسيق fixed-point الدقيق مع معالجة الأصفار نصيًا أو اعتماد tuple القيمة. حافظ على سياسة توحيد التمثيلات المكافئة والصفر، وعلى اختلاف القيم الفعلية. إعادة الاختبارات الثلاثة كما هي ثم مصفوفة الحتمية والانحدار؛ لا إصلاح صامت من QA.

## 9. الحتمية الكاملة والتخزين

نجحت 30 حالة خدمة كاملة في المصفوفة الجديدة، 15 لكل محرك، باستراتيجية SMA وبيانات متحركة ورسوم وانزلاق كسريين. قورنت الإشارات والأوامر والصفقات والكميات والرسوم والنقد والمنحنى وحقوق الملكية وكل المقاييس، وبصمتا config/dataset، وmetrics JSON. أُهملت فقط UUID/وقت التنفيذ اللذان يتغيران عمدًا.

- **PostgreSQL:** نُفذ run_experiment مع persist=True، ثم commit وإعادة تحميل الهوية وmetrics/config تحت السياق المقيد نفسه، مع التحقق من عدم تغيير السياق.
- **SQLite:** نُفذت المحاكاة والتحميل والهوية تحت السياق المقيد، ثم التخزين وإعادة التحميل بعد استعادة سياق binding العادي؛ هذا هو الحد المعروف المصرح به في الوثائق، وليس ادعاء نجاح الكتابة تحت Emax شديد التقييد. لم تُخفَّف الاختبارات السابقة، ولم يُجر تعديل على ExactDecimal/SignedExactDecimal.

نجحت أمثلة المحاسبة القديمة: صفقة رابحة وخاسرة ولا صفقات ومركز مفتوح وصفقات متعاقبة، والرسوم مرة لكل طرف والانزلاق وrealized/unrealized PnL والدوران والتراجع والتعرض. بقي عزل look-ahead والتوقيت والإحماء وحدود الجودة ناجحًا. الحالة الجديدة P3A-01 خارج نجاح هذه الأمثلة الاعتيادية، وتمنع تعميمه إلى جميع الإعدادات المقبولة.

## 10. PostgreSQL والترحيلات — PASS

استُخدمت عناقيد PostgreSQL 16 مؤقتة جديدة لكل مجموعة، بمجلدات بيانات خاصة ومنافذ loopback متاحة وكلمات مرور اصطناعية. لم يُستخدم خادم المستخدم على 55432 ولا قاعدة إنتاج أو قاعدة موجودة. manifests تسجل جميع الأوامر؛ **جميع الخوادم التي أنشأها المراجع توقفت** بعد الاختبار.

نجحت upgrade → check → downgrade base → upgrade head، واختبارات restart/persistence. أُعيد اختبار ترحيل `9f2c41d7ba85` دون تعديل: 42 أمرًا موجودًا في 14 إطارًا زمنيًا، منها 14 أمرًا منتهيًا دون fill؛ دورتا downgrade/upgrade مع حفظ الصفوف كاملًا واشتقاق signal close من timeframe كل تجربة. رفض SQL التنفيذ المبكر بـ23514، ورفض UPDATE/DELETE بـ23001 مع بقاء triggers.

اختبار بيانات قديمة غير صالحة رفض upgrade عمدًا وتحقق من rollback ذري: بقي revision السابق ولم يظهر عمود جزئي وبقي trigger. exit=1 في `atomic-upgrade-expected-rejection.exit` هو النتيجة المتوقعة لهذا الاختبار السلبي؛ حالتا migration-backfill كلتاهما PASS، محليًا وداخل الحاوية.

## 11. Docker — البنية PASS، اختبارات التطبيق FAIL

- بناء نظيف `--no-cache --progress=plain` من اللقطة المحددة: **PASS**، exit=0، **95.5 ثانية**؛ الصورة `atlas-qa-p2-8344cc2d:3cf97a4`.
- pip check داخل الصورة، تطابق lock لحزم Linux، مستخدم `atlas` غير root: PASS.
- Compose API/PostgreSQL healthy، `/health` و`/health/ready` و`/info`، وترحيلات up/check/down/up: PASS.
- جامع Phase 2 والصفر الموقّع وإعادة الجمع، وتجربتا Phase 3 المتكررتان، وحراس immutability: PASS.
- نُفذت حزم Decimal السابقة والجديدة والترحيل داخل الحاوية على **قاعدة منفصلة مؤقتة `atlas_qa_edges`** لحماية سجلات فحص الاستمرارية من fixtures التدميرية: **171 PASS، 3 FAIL**. أصل P3R-01/02/03 نجح، والعيب الجديد نفسه تكرر.
- إعادة تشغيل API وPostgreSQL، ثم تحقق الجاهزية وبقاء الشموع ونتائج الجمع والتجارب والأوامر والصفقات والمقاييس والبصمات: PASS.
- لا ظهور لكلمة مرور الاختبار الاصطناعية في السجلات المفحوصة أو معلومات التطبيق؛ simulation-only=true وlive-trading=false؛ لا واجهة مدعومة لتنفيذ أمر مالي أو حساب تداول موثق؛ Freqtrade غير مثبت.
- أزيل مشروع Compose الخاص بالجولة وحجومه، وحُذف `.env` الاصطناعي للّقطة. لا بيانات مستخدم مستهدفة. لا ادعاء بأن Python sandbox؛ الفحص يخص واجهة Atlas المدعومة.

## 12. الحدود المتبقية والانضباط

1. البيانات الشبكية العامة نجحت منفصلة وقت الاختبار، ولا تعتمد عليها اختبارات الوحدة الحتمية. لا ضمان توفر المنصة مستقبلًا.
2. قيود spot/long-only ورمز واحد، والرسوم والانزلاق الثابتين، وعدم التحسين أو البحث في المعاملات، وعدم دعم calendar-month، كلها باقية وفق الوثائق ولم تتحول إلى متطلبات جديدة.
3. مشكلة جودة بلا open_time خارج استعلام النطاق وفق الحد الموثق. SQLite لا يفرض triggers immutability مثل PostgreSQL. قيود Decimal binding الشديدة بقيت معلنة وخارج تعديل هذه الجولة، مع بيان أثرها على طريقة الاختبار أعلاه.
4. معاملات Strategy المخزنة مطالبة بأن تكون JSON-serializable وفق العقد؛ اختبار Decimal المتداخل هنا يثبت دعم **hashing** المطلوب، وليس ادعاء أن كل كائن Python قابل للتخزين المباشر.
5. لا ادعاء بنجاح GitHub Actions؛ بوابات البنية المطلوبة نُفذت فعليًا محليًا وفي Docker. لا BLOCKED متبقٍ في هذه الجولة.
6. الاختبار الإضافي السابق لمسار البيانات المخزنة شُغّل بترتيب تحميل التطبيق المعتاد `import app.backtest` كما في runner المحفوظ السابق، دون تعديل ملفه. لم تُعد فتح ملاحظة import cycle السابقة خارج هذا النطاق.

## 13. بوابة الإصدار وإجراءات المطور

**FAIL.** الإصلاحات السابقة اجتازت إعادة التحقق، لكن P3A-01 يخالف مباشرة شرط عدم دمج إعدادات عددية مختلفة، وشرط إعادة إنتاج التجربة من config المخزن. اسم الملف المطلوب `QA_REPORT_PHASE3_ACCEPTED.md` لا يعني أن النتيجة قبول.

المطلوب من Claude: إصلاح canonicalization بحيث لا يقرب القيم المقبولة، ثم إعادة حالات التصادم وإعادة التشغيل الثلاث دون تعديل، والمحافظة على نجاح الـ17 حالة السابقة والمصفوفة والانحدار والترحيلات. لا حاجة إلى Phase 4 أو إعادة تصميم المرحلة الثانية لإصلاح هذا الحد.

لم يُعدّل التنفيذ، ولم تُضعف الاختبارات، ولم يحدث push أو merge أو بدء Phase 4. حُفظ التقرير والأدلة محليًا ولم تُرسل إشعارات خارجية.
