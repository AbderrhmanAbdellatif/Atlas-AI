# Atlas AI — Independent Phase 3 Acceptance Report

## 1. القرار التنفيذي

**Overall: PASS — أوصي بقبول Phase 3 رسميًا عند الالتزام المختبر.**

أُغلق **P3A-01** بالتحقق المستقل: نجحت الحالات الثلاث التي كانت تفشل في ملف المراجع الأصلي، دون تعديل هذا الملف. يحتفظ التنفيذ الجديد بالحد `10 + 10^-60` كاملًا، ويُنتج له نصًا وبصمة مختلفين عن `10`. بقي اختلاف قرار التنفيذ محفوظًا بعد التخزين وإعادة تشغيل PostgreSQL وإعادة التحميل وإعادة التجربة، محليًا وداخل Docker.

**النتائج النهائية: 1653 PASS، و0 FAIL، و5 SKIP، و0 BLOCKED.** نُفذت 1653 حالة، وإجمالي الحالات المحددة 1658. يتضمن العدد **236 إعادة اختبار داخل الحاوية**؛ دون تكرار البيئة توجد **1417 PASS و5 SKIP**. لا تُحسب الحالات المتخطاة نجاحًا ولا تُجمع assertions داخل الحالة كاختبارات مستقلة.

**البنية التحتية PASS:** PostgreSQL 16، الترحيلات، البناء النظيف، الصحة، الاستمرارية وإعادة التجارب. نجحت سجلات تحقق Docker الـ48. لا يوجد عيب إلزامي متبقٍ قابل لإعادة الإنتاج ضمن نطاق المراجعة المحدد. لم يُعدّل التنفيذ، ولم يحدث push أو merge أو بدء Phase 4.

## 2. النسخة والنطاق واستقلالية الأدلة

- **SHA المختبر بالضبط:** `a1f593d131112942cb0364d771431eb99c6a8b40`.
- الفرع: `fix/phase1-qa-remediation`؛ النسخة السابقة المختبرة: `3cf97a4cdeed1d6832a895484e126f306ca57b13`.
- قُرئت `docs/phase-3.md` و`docs/QA_HANDOFF.md` و`reports/QA_REPORT_PHASE3_FINAL.md` والتقرير الذي كشف P3A-01. أُرشف تقرير القبول السابق وJSON قبل استبدالهما: `previous-QA_REPORT_PHASE3_ACCEPTED.md/.json` في مجلد أدلة هذه الجولة.
- روجع فرق الالتزام وكل الاختبارات الدائمة الجديدة. **ملف الإنتاج الوحيد المتغير هو `app/backtest/config.py`، والدالة المتغيرة `canonical_decimal_text()` عند السطر 126.** لم تتغير خوارزمية تنفيذ الأوامر أو الترحيلات أو سياسات البيانات أو واجهات الحفظ/التحميل/البصمة. تغيّرت الوثائق، وأُضيفت 61 حالة دائمة؛ نُفذت جميعها ونجحت.
- التنفيذ من لقطة ثابتة مستخرجة بـ`git archive` عند SHA المطلوب في `reports/phase3_p3a_snapshot`. تحقق ختامي من بصمات **110 ملفات** أصلية ومسار `app` المستورد أثبت استعمال هذه النسخة، ومن نظافة فرق ملفات التطبيق والاختبارات والوثائق المتتبعة.
- بقيت ملفات المراجع السابقة **17/17 مطابقة بايتًا وبصمة SHA-256** للنسخة السابقة ولـ`evidence-sha256.json` السابق. الدليل: `original-tests-verification.json`. اختبار Phase 1 المتتبع داخل اللقطة داخل تحقق المصدر أيضًا.
- أُضيفت اختبارات QA مستقلة فقط في مجلد الأدلة. ملاحظة تصحيح أداة الفحص الجديدة موضحة في القسم 11؛ لم تُعدّل اختبارات المراجع الأصلية أو اختبارات المطور.
- البيئة: Windows 10 build 26200، Python **3.11.9**، PostgreSQL **16.10** مؤقت؛ Docker Engine **29.8.0**، Compose **5.5.1**، Python **3.12.14** داخل الصورة. تفاصيل الحزم ومسار الاستيراد في `environment.json`.

**الأدلة:** [phase3_p3a_acceptance](C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase3_p3a_acceptance).
**النتائج الآلية الكاملة:** [QA_REPORT_PHASE3_ACCEPTED.json](C:/Users/ABDULRAHMAN/AiBot/reports/QA_REPORT_PHASE3_ACCEPTED.json).
جميع أسماء الأدلة المختصرة أدناه نسبية إلى هذا المجلد.

## 3. الاختبارات الفعلية وأكواد الخروج

| الحزمة | PASS | FAIL | SKIP | BLOCKED | exit | دليل pytest |
|---|---:|---:|---:|---:|---:|---|
| المشروع الافتراضي | 877 | 0 | 0 | 0 | 0 | `project.xml` |
| PostgreSQL الأصلي، مع restart | 65 | 0 | 0 | 0 | 0 | `postgres-executed.xml` |
| البيانات العامة الحية، منفصلة | 7 | 0 | 0 | 0 | 0 | `network.xml` |
| Phase 1 المستقلة والأمن | 74 | 0 | 0 | 0 | 0 | `independent.xml` |
| HTTP/TCP المستقلة | 5 | 0 | 0 | 0 | 0 | `live-http.xml` |
| Phase 2 المستقلة | 42 | 0 | 3 | 0 | 0 | `phase2-review.xml` |
| signed zero الأصلية | 4 | 0 | 0 | 0 | 0 | `decimal-zero.xml` |
| مصفوفة قبول الصفر السابقة | 34 | 0 | 0 | 0 | 0 | `zero-acceptance.xml` |
| Phase 3 المستقلة الرئيسية | 56 | 0 | 2 | 0 | 0 | `phase3-review.xml` |
| Phase 3 المتابعة | 7 | 0 | 0 | 0 | 0 | `phase3-followup.xml` |
| حدود جودة الجمع | 10 | 0 | 0 | 0 | 0 | `phase3-collection.xml` |
| اختبارات إصلاح الحتمية السابقة | 75 | 0 | 0 | 0 | 0 | `remediation.xml` |
| هوية البيانات المخزنة السابقة | 2 | 0 | 0 | 0 | 0 | `decimal-stored.xml` |
| ترحيل البيانات والتراجع الذري | 2 | 0 | 0 | 0 | 0 | `migration-backfill.xml` |
| ملف المراجع الأصلي، وفيه P3A-01 | 95 | 0 | 0 | 0 | 0 | `determinism.xml` |
| مصفوفة الدقة والسياقات الجديدة | 62 | 0 | 0 | 0 | 0 | `lossless.xml` |
| إعادة الحزم المعنية داخل Docker | 236 | 0 | 0 | 0 | 0 | `container-remediation.xml` |
| **الإجمالي النهائي عبر البيئتين** | **1653** | **0** | **5** | **0** | — | — |

المشروع وحده **949 PASS** = 877 في التشغيل الافتراضي +65 PostgreSQL +7 network. الحالات المستبعدة بالـmarkers نُفذت في التشغيلات المنفصلة، دون عدّها مرتين. اختبار إعادة تشغيل PostgreSQL الاختياري نُفذ بالفعل؛ لا يُنقل تخطيه من نتيجة المطور إلى هذه النتيجة.

SKIP الخمسة حراس لهجة SQLite في الاختبارات السابقة: ثلاثة للتزامن في Phase 2، واثنان للـtrigger والتزامن في Phase 3. نجحت نظائر PostgreSQL المطلوبة. أسماء الحالات وأسباب تخطيها محفوظة في XML وJSON. لا يوجد فحص إلزامي متعذر التنفيذ.

Ruff: **PASS، exit=0، `All checks passed!`**. فحص التبعيات محليًا وداخل الصورة: **PASS، exit=0، `No broken requirements found.`**. تغطية التشغيل الافتراضي وحده 2679/2842 سطرًا، أي **94.26%**؛ ليست هذه نسبة تغطية مجمّعة لكل تشغيلات PostgreSQL والحاوية.

### الأوامر الدقيقة

من `C:\Users\ABDULRAHMAN\AiBot` شُغلت البرامج المحفوظة التالية؛ كلها انتهت بـexit=0، وفُحصت نتائج أوامرها الداخلية أيضًا:

```powershell
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_local.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_disposable_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_review_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_followup_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_collection_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_remediation_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_decimal_stored_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_migration_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_determinism_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_lossless_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_docker_acceptance.py
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/final_verify.py
```

أوامر subprocess الفعلية، بالمسارات والمعاملات وأكواد الخروج، في `local-commands.json` و`postgres-disposable.json` وكل `*_database/postgres-disposable.json` و`docker-acceptance.json` وJSON النهائي. مدخلات أوامر `python -` داخل الحاوية محفوظة في runner وملفات Python المرافقة. لكل حزمة XML وسجل نصي وملف `.exit`.

الأوامر الأساسية، من مجلد اللقطة، وبمتغيرات قاعدة الاختبار التي ينشئها runner:

```text
python -m pytest --junitxml=../evidence/phase3_p3a_acceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase3_p3a_acceptance/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase3_p3a_acceptance/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase3_p3a_acceptance/network.xml
python -m pytest ../evidence/phase3_p3a_acceptance/test_final_determinism.py -c pyproject.toml --junitxml=../evidence/phase3_p3a_acceptance/determinism.xml
python -m pytest ../evidence/phase3_p3a_acceptance/test_lossless_canonical.py -c pyproject.toml --junitxml=../evidence/phase3_p3a_acceptance/lossless.xml
python -m ruff check .
python -m pip check
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

المتوقع لجميع أوامر الاختبار الإيجابي: نجاح assertions وخروج 0. الفعلي مطابق. اختبارات الشبكة شُغلت مع `ATLAS_ALLOW_NETWORK_TESTS=1`، وتشغيل PostgreSQL مع `ATLAS_PG_ALLOW_RESTART=1` على عنقود أنشأه المراجع فقط. لا تستخدم أوامر الترحيل هذه ضد قاعدة موجودة؛ runner يضبط `DATABASE_URL` و`ATLAS_TEST_DATABASE_URL` على القاعدة المؤقتة نفسها.

## 4. تحقق P3A-01 — PASS

كانت النسخة السابقة تستخدم `normalize()` تحت precision=60، فتُقرب حدًا مقبولًا إلى `10`؛ نتج تصادم config_hash وتغيّر قرار إعادة التجربة. الإصلاح يعالج السبب: لا توجد عملية Decimal حسابية أثناء بناء النص.

أُعيد **`test_final_determinism.py` الأصلي دون تعديل: 95 PASS، exit=0**، وكان 92 PASS و3 FAIL. الحالات الثلاث نفسها داخل Docker **PASS** أيضًا:

| الحالة الأصلية | النتيجة |
|---|---|
| `test_canonical_config_does_not_collapse_a_distinct_accepted_threshold` | PASS |
| `test_persisted_configuration_replays_the_same_order_decision[sqlite]` | PASS |
| `test_persisted_configuration_replays_the_same_order_decision[postgres]` | PASS |

إعادة الإنتاج المستقلة الحالية استخدمت `A=Decimal("10")` و`B=Decimal("10." + "0"*59 + "1")`، ورأس مال 10 ورسومًا وانزلاقًا صفرًا، مع قرار ENTER. **A != B**، والنصان مختلفان، والبصمتان مختلفتان؛ A ينفذ `filled` وB يبقى `skipped_min_notional`، قبل الحفظ وبعده.

| العنصر | A | B |
|---|---|---|
| النص canonical | `10` | `10.000000000000000000000000000000000000000000000000000000000001` |
| القرار | `filled` | `skipped_min_notional` |
| الرصيد النهائي في تجربة restart، بأسعار 10 ثم 10 ثم 20 | `20` | `10` |
| config_hash | `66f8cd8819c8cc738bc18eb750de3e36e700a2a0f4df75b060043d53b8939528` | `e450d22c7d885b85b33547a208a20afc4539faeb583145eec81b67af5b9c0ab4` |

بصمة البيانات متساوية للتجربتين: `faff685f9f847eb3897ad3e7642baccf86a3d029a2c88c859e2b1f2368cbe511`. التغيير في القرار ناتج عن اختلاف الإعداد المقبول وحده. B قيمة إعداد محفوظة في JSON؛ لم تُحشر في حقل OHLCV ذي NUMERIC(38,18).

## 5. مراجعة الخوارزمية، الدقة والسياقات — PASS

فحص المصدر والـAST أثبت أن المسار يقرأ `is_finite()` و`as_tuple()`، ثم يعالج أرقام المعامل والأس كأعداد Python صحيحة ويبني سلسلة نصية. لا `normalize()` ولا `quantize()` ولا unary plus ولا جمع/طرح/ضرب/قسمة على قيمة Decimal، ولا وصول إلى سياق المستدعي أو تنسيق Decimal لإنتاج النص المقبول. جمع الأس وضرب النص بالأصفار عمليتان صحيحتان/نصيتان ولا تُقربان العدد.

ملف المراجع الجديد `test_lossless_canonical.py`: **62 PASS** محليًا وداخل الحاوية. يتضمن 30 حالة للسياقات، و30 حالة للبصمة المتداخلة، وفحص المصدر، ورفض non-finite دون تغيير flags.

اختُبرت **274 قيمة** داخل كل سياق: 24 قيمة حدودية صريحة و250 قيمة مولدة ببذرة ثابتة `319260`؛ لا يُضاف عدد المقارنات إلى عداد pytest. شملت المصفوفة:

- تكافؤ `10 / 10.0 / 1E+1` و`1000 / 1E+3` وكل أشكال الصفر الموقّع، بما فيها صفر بأس موجب/سالب كبير.
- اختلافات بعد 28 و60 و100 منزلة، و`1E-18` و`1E-60`، وأرقام ذات 120 خانة صحيحة و120 عشرية، وأصفار لاحقة وقيم موجبة وسالبة.
- أسس حتى `+10000/-10000`، وأرقام عشوائية حتى 179 خانة. قورنت النتائج بمرجع CPython fixed-point مستقل، وبالشرط المباشر `Decimal(text) == value`، وبغياب أي تصادم بين قيم مختلفة في المصفوفة.
- `NaN` و`sNaN` و±Infinity رُفضت بـValueError دون تغيير flags.

السياقات الثلاثون = prec **1/6/9/28/60** × **HALF_EVEN/FLOOR/CEILING** × capitals **0/1**؛ جميعها مع `Emin=Emax=0` و`clamp=1`، وtraps لـInexact/Rounded/InvalidOperation، وflags سابقة لـFloatOperation/Rounded. بقي النص والبصمة مطابقين للمرجع، ولم تتغير القيمة أو إعدادات السياق أو flags/traps. اختُبرت سلامة السياق بعد كل canonicalization، وعند نهاية تسلسل بناء الإعداد والبصمة.

اختُبرت Decimal داخل **dict/list/tuple متداخلة**: التمثيلات العددية المتكافئة لها الهوية نفسها، وتغيير قيمة عميقة من B إلى A يغيّر الهوية. `from_canonical(canonical(config))` استعاد الإعداد الدقيق. هذا تحقق لعقد الهوية؛ لا يضيف ادعاء دعم كائنات Python غير القابلة لتسلسل JSON في جميع حقول التخزين.

## 6. PostgreSQL والحفظ وإعادة التشغيل — PASS

استُخدمت عناقيد **PostgreSQL 16.10 مؤقتة منفصلة** بمجلدات ومنافذ loopback عشوائية، بكلمات مرور اصطناعية. لم يُستخدم خادم المستخدم الموجود أو قاعدة إنتاج. اختبارات المشروع الـ65 نجحت، بما فيها restart الاختياري، إضافة إلى اختبارات QA الأصلية على محرك PostgreSQL الحقيقي.

في اختبار مستقل إضافي حُفظت تجربتا A وB والتُزمت المعاملة، ثم نُفذ **`pg_ctl ... -m fast -w restart`** فعليًا. بعد إعادة التشغيل حُمّلت الصفوف الأصلية وأُعيد بناء BacktestConfig من JSON المخزن ثم شُغلت تجربتان جديدتان. النتيجة:

- بقاء كل قيمة canonical كاملة وconfig_hash وdataset_fingerprint دون تغيير.
- بقاء اختلاف A/B، وإعادة إنتاج الأوامر والصفقات والمقاييس وكامل payload للنتيجة مقارنة بالأصل؛ اختلف معرف التجربة الجديدة كما يقتضي الحفظ غير القابل للاستبدال.
- الدليل: `lossless_database/deep-replay-seed.log`، و`pg-restart.log`، و`deep-replay-verify.log`، و`deep-replay-state.json`. السجل النهائي: `reloaded_and_replayed: 2` و`same_decisions_orders_trades_metrics_full_result: true`.

**الترحيلات:** upgrade head → check → downgrade base → upgrade head نجحت. اختبار البيانات الموجودة أعاد دورتين، وحافظ على **42 أمرًا عبر 14 timeframe**، منها 14 أمرًا منتهيًا، مع توليد أزمنة إغلاق الإشارة الصحيحة. قيود SQLSTATE `23514` ومنع تعديل النتائج `23001` نجحت.

اختبار ترحيل بيانات قديمة غير صالحة أعاد exit=1 **كما هو متوقع**، ثم أكد التراجع الذري وعدم ترك schema جزئية. لذلك `atomic-upgrade-expected-rejection.exit=1` دليل نجاح الحالة السلبية، وليس إخفاق قبول مُخفى. الحالة نفسها في `migration-backfill.xml` PASS.

## 7. Docker — PASS

الصورة: `atlas-qa-p2-6e0d1436:a1f593d`؛ مشروع Compose المنعزل: `atlas-qa-p2-6e0d1436`. بُنيت من اللقطة المثبتة بالأمر:

```text
docker build --no-cache --progress=plain -t atlas-qa-p2-6e0d1436:a1f593d .
docker run --rm atlas-qa-p2-6e0d1436:a1f593d pip check
docker compose --project-name atlas-qa-p2-6e0d1436 --file C:\Users\ABDULRAHMAN\AiBot\reports\phase3_p3a_snapshot\docker-compose.yml up -d --build --wait --wait-timeout 180
```

جميع أكواد الخروج 0؛ الأوامر الكاملة بملف Docker التنفيذي المطلق محفوظة في `docker-acceptance.json`.

| بوابة Docker | النتيجة والدليل |
|---|---|
| البناء النظيف وتثبيت التبعيات | PASS؛ `docker-build.log`، مع مطابقة **59 حزمة Linux** للـlock دون انحراف |
| pip check والاستيراد | PASS؛ `docker-pip-check.log` و`docker-import.log` |
| تشغيل دون root | PASS؛ المستخدم `atlas` |
| Compose وصحة API وPostgreSQL | PASS؛ الخدمتان `healthy`، و`/health` و`/health/ready` ناجحان |
| الترحيل up/check/down/up | PASS؛ سجلات `docker-migrate-*` |
| جمع Phase 2 والصفر الموقّع | PASS؛ أول جمع حفظ 5، والتكرار حفظ 0 وحسب 5 duplicates؛ المقارنات والقيم باقية بعد restart |
| backtest حتمي والنتائج غير القابلة للتعديل | PASS؛ تجربتان لهما المقاييس والبصمات نفسها؛ رفض 6 محاولات SQL UPDATE/DELETE |
| اختبارات P3A-01 والمصفوفة الدقيقة | PASS؛ **236 passed** داخل الصورة، منها كل حالات الملف الأصلي والملف الجديد |
| تجربتا الدقة العميقة ثم restart/reload/replay | PASS؛ قاعدة منفصلة `atlas_qa_deep`، وقرارا `filled`/`skipped_min_notional` وبصماتهما ثابتة |
| الأمان والاستمرارية | PASS؛ dry_run_only=true وlive_trading_supported=false، وكلمة المرور الاصطناعية غائبة عن سجلات الخدمات و/info قبل وبعد restart |
| الإزالة بعد الفحص | PASS؛ `compose down -v --remove-orphans` للمشروع المؤقت فقط؛ لا حاويات أو volumes تخصه متبقية |

الأدلة الإضافية: `docker-deep-seed.log` و`docker-deep-replay.log` و`docker-deep-replay-state.json`، و`docker-phase3-persistence.log` الذي أكد بقاء **2 experiments / 4 orders / 2 trades** في قاعدة التجربة الأساسية. قواعد اختبارات الحذف والتزامن منفصلة عن قاعدة أدلة الاستمرارية.

## 8. استمرار الإصلاحات السابقة والأمن — PASS

| العيب السابق | التحقق الحالي |
|---|---|
| P3-01 | قرارات الاستراتيجية والمقاييس ثابتة عبر السياقات؛ الاختبارات الأصلية والدائمة PASS |
| P3R-01 | حكم فجوات البيانات بالأعداد الدقيقة مستقل عن السياق وعن النص البشري للنسبة؛ PASS |
| P3R-02 | تحميل OHLCV والبصمة من SQLite/PostgreSQL تحت السياقات المقيدة؛ PASS |
| P3R-03 | capitals والتمثيلات المتكافئة لا تغير config_hash؛ PASS |
| P3-02 | warm-up مفروض في كل شريحة walk-forward؛ PASS |
| P3-03 | رفض مدد الشموع غير الصحيحة وعدم تنفيذ ENTER/EXIT قبل إغلاق الإشارة؛ PASS |
| P3-04 | قضايا الجودة عند أول وآخر الفترة المطلوبة تؤخذ في الحكم؛ PASS |
| P3A-01 | نص canonical دون تقريب وهوية وحفظ وإعادة تجربة دقيقان؛ PASS |

بالإضافة إلى الحالات الثلاث أعلاه، أعيدت الحالات الست التي فشلت في مراجعة الحتمية السابقة؛ نتائجها الحالية:

| حالة فاشلة سابقًا | النتيجة الحالية |
|---|---|
| `test_canonical_config_does_not_collapse_a_distinct_accepted_threshold` | PASS |
| `test_persisted_configuration_replays_the_same_order_decision[sqlite]` | PASS |
| `test_persisted_configuration_replays_the_same_order_decision[postgres]` | PASS |
| `test_fingerprint_and_service_independent_of_ambient_exponent_limit` | PASS |
| `test_configuration_hash_independent_of_decimal_capitals` | PASS |
| `test_gap_quality_verdict_is_independent_of_ambient_context[sqlite]` | PASS |
| `test_gap_quality_verdict_is_independent_of_ambient_context[postgres]` | PASS |
| `test_valid_stored_prices_remain_loadable_under_another_decimal_context[sqlite]` | PASS |
| `test_valid_stored_prices_remain_loadable_under_another_decimal_context[postgres]` | PASS |

حزم Phase 3 الأصلية بقيت **73 PASS و2 SKIP**. حزمة إصلاح الحتمية مع مسار البيانات المخزنة **77 PASS**، والملف الأصلي التالي **95 PASS**. لم يُفتح عيب مقبول سابقًا دون دليل جديد.

الأمن: اختبارات Phase 1 المستقلة **74 PASS** وفحوص HTTP/TCP **5 PASS**؛ بقيت الحماية من تسرب كلمات المرور وBearer وDSNs وbytes والاستثناءات في المخرجات النهائية. فحص الواجهة العامة محليًا وفي الصورة أكد غياب الطرق المعتمدة لوضع/إلغاء أوامر أو سحب/تحويل أموال أو قراءة رصيد/مراكز حساب، وغياب بيانات اعتماد exchange. Freqtrade غير مثبت. هذه نتيجة لواجهة Atlas المدعومة؛ المكتبة الأساسية ccxt ليست sandbox ضد شيفرة Python تعسفية.

اختبارات الشبكة العامة **7 PASS** وقت التشغيل؛ تُسجل توفر الخدمة الخارجي منفصلًا عن صحة التنفيذ. الاختبارات المحددة للمنطق تستعمل بيانات مضبوطة ولا تعتمد على اتصال المنصة.

## 9. العيوب المتبقية والقيود الموثقة

**لا عيب جديد قابل لإعادة الإنتاج ضمن حدود canonicalization/hash/persistence/replay، ولا خلل إلزامي متبقٍ يمنع القبول.**

حدود النتيجة، دون تحويلها إلى شروط إصدار جديدة:

1. طول النص fixed-point يتناسب مع الأس؛ اختُبرت ±10000، ولا يُدّعى ضمان موارد غير محدودة لكل أس ممكن. موثق في §10 من Phase 3.
2. ربط ExactDecimal/SignedExactDecimal عند الكتابة تحت Emax متطرف يبقى حدًا موثقًا من Phase 2. اختبارات SQLite الأصلية تمارس الحساب والهوية تحت السياق المقيد ثم تحفظ بالسياق المعتاد؛ PostgreSQL ومسارات canonical JSON اختُبرت أيضًا. لم يُغيّر هذا السلوك أو يُخفَ بتعديل الاختبارات.
3. منع التعديل المباشر بالـtriggers خاص بـPostgreSQL؛ SQLite يعتمد على ORM كما وثّق التصميم. اختبارات PostgreSQL الفعلية أُجريت ولم يُستنتج نجاحها من SQLite.
4. المحاكاة spot/long-only لرمز واحد، وتنفيذ market عند افتتاح الشمعة التالية، بلا partial fills أو intrabar أو تمويل أو بحث معاملات. ليست ميزات مطلوبة لهذه الجولة.
5. قضايا الجودة series-level بلا open_time تبقى خارج مطابقة الفترة كما ورد في الوثيقة. لا تغيّر لهذه السياسة في الالتزام الحالي.
6. اختبارات توفر API تمثل وقت التنفيذ فقط. لم تُشغّل GitHub Actions في هذه الجولة ولم يُدّعَ نجاح CI بعيد؛ أدلة القبول من تشغيل Windows وDocker Linux الفعليين المطلوبين.

## 10. بوابة القبول

| المعيار المطلوب | الحالة |
|---|---|
| تطابق الالتزام واستقلال اختبارات المراجع | PASS |
| canonicalization دون Decimal arithmetic ودون فقد الدقة | PASS |
| تكافؤ التمثيلات وتمييز القيم والبصمات عبر السياقات | PASS |
| حفظ وتحميل وإعادة تجربة دقيقة بعد restart فعلي | PASS |
| عدم تراجع إصلاحات الحتمية وجودة البيانات وتوقيت التنفيذ | PASS |
| suite كاملة وPhase 1/2/3 وRuff وpip check | PASS |
| PostgreSQL 16 والترحيلات والقيود والاستمرارية | PASS |
| Docker نظيف وصحة وأمان وإعادة تنفيذ الاختبارات المعنية | PASS |

**Phase 3 مقبولة عند `a1f593d131112942cb0364d771431eb99c6a8b40`.** لا إجراء تصحيحي إلزامي مطلوب من Claude لهذه الجولة. قبول المرحلة لا يبدأ Phase 4 ولا ينفذ نشرًا أو دمجًا.

## 11. حفظ الأدلة وشفافية المنهج

اكتشف التشغيل الأول **خطأ في فاحص AST الجديد الذي كتبه المراجع لهذه الجولة**: عامل `not value.is_finite()` المنطقي عُدّ خطأ عملية Decimal حسابية، فكانت نتيجته 61 PASS و1 FAIL. صُحح تصنيف العمليات الأحادية الحسابية إلى UAdd/USub/Invert فقط؛ فحص منع Decimal arithmetic وبقية assertions لم يُحذفا. أُعيد الملف: **62 PASS** محليًا وداخل Docker.

لم يُعدّل ملف مراجع سابق أو تنفيذ للمطور. النسخة الأولية من هذا الفاحص الجديد وXML والسجل كاملًا محفوظة في `reviewer_ast_initial/`. الأعداد في القسم 3 تخص النتائج النهائية للنسخة الصحيحة من الفاحص، ولا تُخفي عيب تطبيق فاشل أو تُعد التشغيل الأول نجاحًا.

تحقق ختامي من إيقاف **10 عناقيد PostgreSQL أنشأتها هذه المراجعة**، بما فيها تشغيل الفاحص الأولي، ومن غياب ملفات postmaster.pid لها. أزيل مشروع Compose وvolumes التابعة له فقط، وحُذف ملف البيئة المؤقت من اللقطة. احتُفظ بصورة الاختبار وبالأدلة والتقارير وبصماتها. لم تُلمس قاعدة مستخدم موجودة.

لم يُرسل إشعار خارجي. حُفظ التقرير محليًا، وانتهت المراجعة دون تعديل التنفيذ أو push أو merge أو بدء المرحلة التالية.
