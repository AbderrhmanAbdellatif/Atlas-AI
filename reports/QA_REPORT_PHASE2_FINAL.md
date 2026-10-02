# Atlas AI — Phase 2 Final Independent Acceptance Report

## 1. القرار التنفيذي

**النتيجة النهائية: FAIL. لا أوصي بالقبول الرسمي لـPhase 2 في هذه النسخة.**

أُعيدت الاختبارات المستقلة الأصلية دون تعديل: **42 PASS و3 SKIP**، واختفت جميع الإخفاقات الـ21 المسجلة سابقًا. نجح كذلك البناء النظيف لـDocker وجميع فحوص البنية التحتية المطلوبة. لكن اختبارًا مستقلًا لحافة ضمن المجال العددي المدعوم كشف **P2F-01، شدة Medium**: يقبل التطبيق حجم الشمعة `Decimal('-0')` باعتباره صفرًا صحيحًا، ثم يرفضه SQLite بسبب ترميزه النصي، بينما يقبله PostgreSQL. هذا إخفاق فعلي في اتساق التخزين والمقارنة الموثق، وليس تعطل خدمة خارجية أو متطلبًا جديدًا.

**حالات pytest: 649 منفذة؛ 647 PASS، و2 FAIL، و3 SKIP إضافية، و0 BLOCKED.** الإخفاقان يمثلان عيبًا واحدًا. إجمالي الحالات المحددة 652. لا توجد عيوب Critical مؤكدة في هذه الجولة.

## 2. النسخة المختبرة واستقلال المراجعة

- **SHA:** `227e1bce1295a4082709537205955cd5c1c56ba0`.
- **الفرع:** `fix/phase1-qa-remediation`؛ بقي HEAD عند SHA نفسه في نهاية الفحص.
- **نسخة المقارنة:** `179476fb7bff99bd964dba917aa90118281f3b06`، وتقرير `reports/QA_REPORT_PHASE2.md`.
- قُرئت وثيقتا `docs/phase-2.md` و`docs/QA_HANDOFF.md`، وراجعت تغييرات الجمع والتحقق والتخزين والخدمة وExactDecimal والواجهة العامة وملف التبعيات والترحيلات.
- نُفذت الاختبارات من لقطة `git archive` في `reports/phase2_final_snapshot`. يثبت `source-manifest.json` مطابقة ملفات اللقطة للأرشيف بايتًا؛ و`preserved-tests.json` يثبت عدم تغيير الاختبارات المستقلة الثمانية المنسوخة. اختبارات `reports/qa_tests` محفوظة ضمن الأرشيف أيضًا.
- لم أعدل تنفيذ Claude أو اختباراته، ولم أُجرِ commit أو push أو merge، ولم أبدأ Phase 3. الإضافات أدوات QA وأدلة وتقرير فقط.
- البيئة المحلية: Windows، Python 3.11.9، SQLAlchemy 2.0.54، psycopg 3.3.6، CCXT 4.5.81. PostgreSQL المحلي المؤقت **16.10**؛ PostgreSQL داخل Compose **16.15** وفق سجل بدء الخادم، وكلاهما من الإصدار الرئيسي المطلوب 16.

الأدلة الجديدة: `reports/evidence/phase2_final/`. النتائج الآلية: `reports/QA_REPORT_PHASE2_FINAL.json`. الأدلة السابقة محفوظة دون استبدال.

## 3. الاختبارات ونتائجها الفعلية

| المجموعة | منفذ | PASS | FAIL | SKIP | BLOCKED | exit | الدليل داخل مجلد الأدلة |
|---|---:|---:|---:|---:|---:|---:|---|
| المشروع كاملًا دون markers الخارجية | 483 | 483 | 0 | 0 | 0 | 0 | `project.log/xml` |
| اختبارات Phase 1 المستقلة | 74 | 74 | 0 | 0 | 0 | 0 | `independent.log/xml` |
| HTTP/TCP المستقلة، ومنها إعادة التشغيل | 5 | 5 | 0 | 0 | 0 | 0 | `live-http.log/xml` |
| تكامل PostgreSQL مع تفعيل اختبار restart | 34 | 34 | 0 | 0 | 0 | 0 | `postgres-executed.log/xml` |
| الطلبات العامة الاختيارية للمنصة | 7 | 7 | 0 | 0 | 0 | 0 | `network.log/xml` |
| اختبارات Phase 2 المستقلة الأصلية | 42 | 42 | 0 | 3 | 0 | 0 | `phase2-review.log/xml` |
| حافة الصفر ذي الإشارة على المحركين | 4 | 2 | 2 | 0 | 0 | 1 | `decimal-zero.xml` و`edge_database/phase2-review.log` |
| **الإجمالي** | **649** | **647** | **2** | **3** | **0** | — | — |

حالات SKIP الثلاث حراس صريحون لاختبارات تزامن غير منطبقة على SQLite؛ نُفذت نظائرها على PostgreSQL ونجحت. الـ41 حالة المستبعدة في الأمر الافتراضي نُفذت لاحقًا: 34 integration و7 network، ولم تُحسب مرتين. تغطية المشروع 1466/1586، نحو 92.43%؛ ليست برهانًا على خلوه من العيوب.

فحوص منفصلة عن عدّ pytest:

- **Ruff: PASS، exit 0**؛ `All checks passed!`.
- **pip check المحلي: PASS، exit 0**؛ `No broken requirements found.`.
- **Docker/Compose: PASS**؛ 25 سجل تحقق/أمر في الأداة الأساسية و8 في تحقق استمرارية بيانات Phase 2، جميعها ناجحة. تشمل هذه السجلات التهيئة والتنظيف، لذلك ليست 33 حالة pytest إضافية.
- **الترحيلات المحلية:** upgrade/check/downgrade/upgrade، كلها exit 0؛ ثم إعادة تشغيل PostgreSQL والتحقق من بقاء البيانات، exit 0. تفاصيل الأوامر في `postgres-disposable.json`.

## 4. التحقق من P2-01 إلى P2-09

| العيب | الحكم المستقل | التنفيذ والدليل |
|---|---|---|
| P2-01 | **PASS** | يستخدم الإدراج `RETURNING id` وعدّ النتائج. نجحت `test_repeated_storage_counts_match_actual_rows` و`test_repeated_collection_reports_database_outcomes` على المحركين، و`test_concurrent_overlapping_storage_counts_match_database[postgres]`. في Compose كان الجمع الأول stored=2/duplicates=0، والثاني stored=0/duplicates=2، مع صفين فعليين فقط. |
| P2-02 | **PASS** | بناء `--no-cache` نجح، exit 0. تجاهل Linux حزمتَي winloop وcolorama المقيدتين بـWindows؛ uvloop مثبت وwinloop غائب. تطابق 59 اعتمادًا من lock مع البيئة المستهدفة دون اختلاف، وpip check داخل الصورة ناجح. |
| P2-03 | **PASS** | `test_short_page_does_not_silently_truncate_requested_history` نجح دون تعديل، وكذلك اختبار أحدث شمعة مغلقة والشمعة الجارية عند حدود الصفحات. لم تعد الصفحة القصيرة وحدها تنهي التصفح. |
| P2-04 | **PASS** | نجحت اختبارات التعارض وترتيب المصدر على SQLite وPostgreSQL؛ بقيت الأدلة حتى validation، وسُجل التعارض دون تخزين أي نسخة من الفترة المتعارضة أو اختلاق قيمة بديلة. |
| P2-05 | **PASS** | `test_gap_warning_marks_run_partial` نجح على المحركين. أكد تحقق Compose بقاء حالتي PARTIAL وسجلَي missing_interval بعد تكرار الجمع وإعادة إنشاء الحاويات. |
| P2-06 | **PASS** | نجحت حالات timestamp غير القابل للقراءة والقيمة العددية المشوهة على المحركين؛ المحاولة ذات حالة نهائية ودليل خطأ/جودة محفوظ. اختبارات المشروع الإضافية تغطي فشلًا غير متوقع وعزل السلاسل. |
| P2-07 | **PASS للحالات الأصلية؛ غير مكتمل على كامل المجال المعلن** | نجحت الحدود الأصلية والدقة والترتيب ورفض NaN/تجاوز المدى أو scale على المحركين. بقيت حافة الصفر ذي الإشارة **P2F-01** أدناه؛ لا يجوز استنتاج اكتمال اتساق المحركين من نجاح الحالات الأصلية فقط. |
| P2-08 | **PASS** | نجحت `test_concurrent_market_upsert_is_atomic[postgres]` و`test_concurrent_collection_of_new_market_completes[postgres]` دون تغيير الحواجز المتزامنة الأصلية، ولم يحدث deadlock أو UniqueViolation في التشغيل المقاس. المسار الجديد يستخدم ON CONFLICT مع RETURNING دون SELECT لاحق تحت قفل الإدراج. |
| P2-09 | **PASS** | `test_public_wrapper_does_not_expose_order_placement` ناجح؛ الواجهة المدعومة allow-list للبيانات العامة، ولا تعرض create_order. نجحت اختبارات المشروع لعدم قابلية ضبط الخصائص والعمليات غير المسموحة والاختبارات العامة دون بيانات اعتماد. |

نجح أيضًا اختبار المحاذاة الأسبوعية لنفس اللحظة المعبر عنها بإزاحة زمنية، وكان ملاحظة إضافية في الجولة السابقة. نجاح اختبارات التزامن يخص سيناريوهاتها المحددة، ولا يُقدَّم ضمانًا نظريًا بانعدام كل deadlock محتمل تحت كل حمل.

## 5. العيب المتبقي P2F-01

**الشدة: Medium. الحالة: OPEN.** عيب مكتشف في هذه المراجعة، ولا أدّعي أنه أُدخل لأول مرة في الالتزام الأخير.

- **الموقع:** `app/database/base.py:136`، مع قبول القيمة عند `:146` وإرجاعها دون توحيد تمثيل الصفر عند `:168`. يظهر الأثر في قيد `app/database/models.py:203`.
- **السبب:** `Decimal('-0') < 0` تساوي False؛ لذلك يقبله فحص المجال. يحافظ formatter الخاص بـSQLite على الإشارة ويخزنه نصًا مثل `-0000000000000000000.000000000000000000`. هذا النص لا يساوي تمثيل الصفر الموجب ويترتب قبله، رغم تساويهما عدديًا. PostgreSQL NUMERIC لا يُظهر هذا الاختلاف.
- **المتوقع:** كل صفر مقبول ضمن مجال الحجم غير السالب يجب أن يحتفظ بدلالة المقارنة مع صفر، وأن تُحفظ شمعة صحيحة حجمها صفر على كلا المحركين.
- **الفعلي:** استعلاما `value == Decimal('0')` و`value >= Decimal('0')` يرجعان `[2]` بدل `[1, 2]` لصفَّي -0 و0 في SQLite. حفظ شمعة OHLC=1 وحجمها -0 يفشل بـ`CHECK constraint failed: ck_ohlcv_candles_volume_not_negative`. الحالتان تمران على PostgreSQL.

**خطوات التكرار الدقيقة:**

1. استخدم اللقطة المحددة، دون قاعدة مستخدم. الاختبار ينشئ SQLite مؤقتة، وأداة PostgreSQL تنشئ cluster جديدًا بمنفذ عشوائي.
2. نفّذ `python -m pytest ../evidence/phase2_final/test_decimal_zero.py -c pyproject.toml -k sqlite` من جذر اللقطة: النتيجة المتوقعة لإعادة إنتاج العيب **2 failed، exit 1**.
3. لتنفيذ المقارنة الكاملة على المحركين، شغّل من جذر المستودع `python reports/evidence/phase2_final/run_edge_postgres.py`. تحفظ الأداة **2 failed و2 passed** في `decimal-zero.xml`؛ كود خروج pytest هو **1** في `edge_database/phase2-review.exit`. خروج أداة إدارة البنية نفسها 0 يعني إكمال الحفظ والتنظيف، وليس نجاح الاختبارات.
4. لتكرار الأثر عبر خدمة الجمع نفسها، نفّذ `python ../evidence/phase2_final/reproduce_signed_zero.py` من جذر اللقطة. يثبت السجل أن الشمعة تجتاز `check_candle` بلا مشاكل، ثم تُرجع الخدمة `FAILED / market_data_invalid` ولا تحفظ شمعة. يبقى سجل المحاولة FAILED محفوظًا. خروج هذه الأداة 0 يؤكد **إعادة إنتاج العيب** فقط.

الأدلة: `test_decimal_zero.py`، و`decimal-zero.xml`، و`edge_database/phase2-review.log`، و`signed-zero-reproduction.log`.

**الأثر الفعلي:** قيمة مصدر تمثل حجمًا صفريًا بصيغة `-0` أو `-0.0` قد تُفشل جمعًا سليمًا على SQLite، وتختلف دلالات المقارنة بين المحركين. لم يثبت وقوع ذلك في الرد الحي للمنصة، ولا يثبت العيب فقد بيانات موجبة عادية أو خللًا في PostgreSQL. الصلة بمعيار القبول مباشرة: توثيق ExactDecimal يَعِد بالحفاظ على المقارنة العددية للقيم غير السالبة؛ والصفر بهذه الصيغة يمر بالفعل عبر التحقق.

**الإصلاح المطلوب من Claude:** توحيد تمثيل كل صفر مقبول قبل ترميز SQLite، مع الإبقاء على سياسة رفض scale الزائد والقيم السالبة وغير المحدودة. اختبر -0 و-0.0 مع الحجم الصفري عبر validation والخدمة والتخزين والمقارنات على المحركين. لا تُحل المشكلة بإضعاف الاختبارات أو رفض صفر صحيح فقط لإخفاء اختلاف الترميز.

**شفافية الاختبار الجديد:** استُخدم أولًا مسبار OHLC صفري؛ وبما أن أسعار الصفر مرفوضة في validation، لم أعتمده دليلًا على فشل مسار جمع صالح. حُفظ في `edge_initial/` ثم استُبدل في الاختبار الجديد بسعر موجب وحجم صفري مشروع. الأعداد النهائية تخص الاختبار المصحح فقط. لم يتغير أي اختبار سابق مستقل أو اختبار مشروع.

## 6. PostgreSQL وDocker والاستمرارية

لم تُستخدم قاعدة المستخدم الموجودة على 55432، ولم تُنفذ عمليات حذف على قاعدة إنتاج. أداة `run_disposable_postgres.py` تنشئ data directory مؤقتًا ودورًا وقاعدة اختباريين وكلمة مرور اصطناعية ومنفذ loopback عشوائيًا؛ و`ATLAS_PG_STATE` يشير إلى هذه البنية فقط. الاختبارات التخريبية والترحيلات وrestart محصورة فيها. تؤكد سجلاتها إيقاف الخوادم المملوكة للاختبار.

شملت حالات PostgreSQL: سلسلة الترحيلات، أسماء القيود، NUMERIC(38,18)، JSONB وقابليته للاستعلام، timestamptz، الهوية الفريدة، قيود OHLC والوقت، الربط بمحاولة الجمع، مشكلات الجودة، rollback، والتكرار والتزامن في الاختبارات المستقلة. نجحت حدود `0` و`1e-18` و`0.1` و`99999999999999999999.999999999999999999`، والمقارنات وجمع عشر قيم 0.1، على كلا المحركين. رفضت الحالات الأصلية خارج المجال بصورة متسقة؛ الاستثناء المكتشف هو P2F-01.

الصورة النظيفة: `atlas-qa-p2-7b4753b7:227e1bc`، البناء **97.11 ثانية، exit 0**. شُغلت الحاويات بمستخدم التطبيق `atlas` غير الجذر، وكانت `api` و`postgres` healthy. نجحت `/health` و`/health/ready` و`/info`، والترحيلات داخل الصورة في الاتجاهين، ثم restart مع بقاء سجل الاختبار. منفذ PostgreSQL مربوط بـ127.0.0.1.

تحقق إضافي مستقل لبيانات Phase 2 أعاد استخدام الصورة النظيفة داخل مشروع Compose مؤقت آخر: جمع فترتين بينهما فجوة، ثم كرر الجمع، ثم أعاد إنشاء الحاويتين بـ`--force-recreate`. بقيت **شمعتان، ومحاولتا جمع، ومشكلتا جودة، وسوق واحد**، مع عدادات `(stored=2, duplicates=0)` ثم `(stored=0, duplicates=2)` وحالة PARTIAL للمحاولتين. الدليل `market_persistence/persistence-verify.log` و`collect-repeat.log`.

أزيل مشروعا Compose مع وحدات تخزينهما بأوامر محددة باسم المشروع. لا توجد بوابة Docker أو PostgreSQL محجوبة في هذه الجولة.

## 7. الأوامر والأدلة القابلة لإعادة التنفيذ

المفسر المستخدم محليًا: `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe`. الأوامر التالية من `C:/Users/ABDULRAHMAN/AiBot/reports/phase2_final_snapshot`، مع استبدال `python` بذلك المسار:

```powershell
python -m pytest --junitxml=../evidence/phase2_final/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase2_final/coverage.json
python -m pytest reports/qa_tests/test_independent.py ../evidence/phase2_final/test_release_edges.py ../evidence/phase2_final/test_additional_edges.py ../evidence/phase2_final/test_security_review.py ../evidence/phase2_final/test_logging_contract.py ../evidence/phase2_final/test_binary_boundaries.py ../evidence/phase2_final/test_exception_contract.py -c pyproject.toml --junitxml=../evidence/phase2_final/independent.xml
python -m pytest ../evidence/phase2_final/test_live_http.py -c pyproject.toml --junitxml=../evidence/phase2_final/live-http.xml
python -m ruff check .
python -m pip check
$env:ATLAS_ALLOW_NETWORK_TESTS='1'
python -m pytest -m network -rs --junitxml=../evidence/phase2_final/network.xml
```

داخل العمليات الفرعية الموصولة حصريًا بالبنية المؤقتة:

```powershell
python -m pytest -m integration -rs --junitxml=../evidence/phase2_final/postgres-executed.xml
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
python -m pytest ../evidence/phase2_final/test_phase2_review.py -c pyproject.toml --junitxml=../evidence/phase2_final/phase2-review.xml
python -m pytest ../evidence/phase2_final/test_decimal_zero.py -c pyproject.toml --junitxml=../evidence/phase2_final/decimal-zero.xml
```

أدوات الإدارة شُغلت من جذر المستودع:

```powershell
python reports/evidence/phase2_final/run_local.py
python reports/evidence/phase2_final/run_disposable_postgres.py
python reports/evidence/phase2_final/run_edge_postgres.py
python reports/evidence/phase2_final/run_docker_acceptance.py
python reports/evidence/phase2_final/run_market_persistence.py
```

أمر البناء الفعلي:

```powershell
& 'C:/Program Files/Docker/Docker/resources/bin/docker.exe' build --no-cache --progress=plain -t atlas-qa-p2-7b4753b7:227e1bc .
```

كل argv الفعلي، أسماء مشاريع Compose، المهلات، وكود الخروج محفوظ في `local-commands.json` و`postgres-disposable.json` و`edge_database/postgres-disposable.json` و`docker-acceptance.json` و`market_persistence/docker-acceptance.json`. ملفات `.log/.exit/.xml` تسجل النتائج؛ والكود المصدر لأدوات QA يحفظ أوامر stdin والتحققات الداخلية. لم أعد تشغيل حزم ناجحة لمجرد زيادة الأعداد؛ جولة قاعدة البيانات الإضافية تختص بالحافة الجديدة فقط.

## 8. الأمن والقيود وقرار القبول

نجحت 74 حالة Phase 1 المستقلة، ومنها تنقيح بيانات الاعتماد والحقول الثنائية والاستثناءات وواجهات التشخيص. لا اختلاف في ملفات أمن Phase 1/API/config بين الالتزامين محل المقارنة. كلمة المرور الاصطناعية لـCompose غائبة عن السجلات وردود التشخيص المفحوصة؛ `dry_run_only=true` و`live_trading_supported=false`. لا مفاتيح منصة مطلوبة، ولا استدعاء حساب مصادق أو تنفيذ أمر مالي في مسار الجمع المدعوم أو في هذه المراجعة.

واجهة PublicMarketDataClient تمنع الوصول العرضي لطرق التداول عبر واجهتها العامة؛ ليست sandbox ضد برنامج يتعمد الوصول إلى سمات Python الخاصة. هذا قيد موثق، وليس عيب تداول جديدًا. تحقق المنصة الحي **7 PASS** دليل توفر قراءة عامة وقت الاختبار فقط، والحزمة الافتراضية حتمية ولا تعتمد عليه.

لم تُنفذ GitHub Actions في هذه الجولة ولا أدعي نجاحها؛ أحدث طلب يطلب تحققًا محليًا، وقد نُفذت بوابات Docker/PostgreSQL فعليًا. الجدولة الدورية وواجهات HTTP لبيانات السوق وإعادة ملء الفجوات مؤجلة صراحة، ولا أجعلها شروط إصدار إضافية. أرقام الاختبارات القديمة في `docs/phase-2.md` تحتاج تحديثًا وثائقيًا ولا تمثل إخفاقًا وظيفيًا إضافيًا.

**التوصية النهائية: FAIL بسبب P2F-01؛ البنية التحتية PASS والاختبارات الأصلية للإصلاحات PASS.** المطلوب معالجة تمثيل الصفر ذي الإشارة ثم إعادة الاختبارات المستقلة الأصلية والجديدة والتحقق من اتساق SQLite/PostgreSQL قبل القبول الرسمي. لا حاجة لإعادة فتح العيوب الثمانية الأخرى الناجحة دون دليل جديد. حُفظ التقرير والأدلة محليًا، ولم يُرسل إشعار خارجي.
