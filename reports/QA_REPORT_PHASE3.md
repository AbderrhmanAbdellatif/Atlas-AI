# Atlas AI — Independent Phase 3 QA Report

## 1. القرار التنفيذي

**Overall: FAIL — لا أوصي بقبول Phase 3 في الالتزام المختبر.**

نجحت اختبارات المشروع والمراحل المقبولة والبنية التحتية. لكن المراجعة المستقلة أثبتت **أربعة عيوب** مرتبطة بالمتطلبات الموثقة: اعتماد القرارات والمقاييس على سياق Decimal المحيط، تجاوز فحص warm-up في نوافذ walk-forward، التنفيذ قبل إغلاق شمعة الإشارة عند وجود توقيت شمعة غير متسق، وتجاهل تعارضات الجمع المرفوضة عند حدود الفترة المطلوبة.

**987 حالة pytest منفذة: 976 PASS، و11 FAIL، و5 SKIP إضافية، و0 BLOCKED.** مجموع الحالات المحددة 992؛ الإخفاقات الـ11 تمثل العيوب الأربعة، وليست 11 عيبًا مستقلًا. الشدة: 3 High و1 Medium؛ لا عيب Critical مؤكد في هذه الجولة.

Docker وPostgreSQL وRuff وpip check **PASS**. نجاح البنية لا يلغي إخفاقات صحة المحاكاة وسياسة البيانات. لا حاجة لإعادة فتح إصلاحات Phase 1 أو Phase 2 الناجحة؛ العيب المتعلق بتعارضات الجمع يقع في فحص Phase 3 اللاحق لها.

## 2. النسخة والبيئة والأدلة

- **SHA المختبر:** `56ed4a5f74b67cf129227875798163713cbc651b`.
- **الفرع:** `fix/phase1-qa-remediation`.
- **خط أساس Phase 2 المقبول:** `3941250cf2ec178d3a2c8798797ee4a48256ce87`.
- قُرئت `docs/phase-3.md` و`docs/QA_HANDOFF.md` و`docs/architecture.md`، ووحدات Phase 3 للمحاكي والتنفيذ والمحفظة والبيانات والتقسيمات والتخزين والخدمة والاستراتيجيات والمقاييس، وSignedExactDecimal والنماذج والترحيل `687b325adec0` وتعديلات الإعدادات والسجلات.
- المصدر منفذ من لقطة `git archive` ثابتة في `reports/phase3_snapshot`. مطابقة الملفات وبصماتها في `source-manifest.json`، ومسار الوحدة المستوردة فعليًا في `environment.json`. فرق النسختين محفوظ في `implementation.diff`.
- جميع اختبارات المراجع السابقة المنسوخة بقيت مطابقة بايتًا؛ راجع `preserved-tests.json`. لم أعدل التنفيذ أو الاختبارات السابقة، ولم أنفذ push أو merge أو أبدأ Phase 4. ظل HEAD عند SHA المطلوب وفحص تغييرات ملفات التطبيق المتتبعة نظيفًا.
- Windows/Python 3.11.9 محليًا، وPython 3.12.14 داخل الصورة؛ SQLAlchemy 2.0.54، psycopg 3.3.6، CCXT 4.5.81. PostgreSQL مؤقت 16.10 محليًا، و16.15 داخل Compose.

**الأدلة:** `reports/evidence/phase3_independent/`. **النتائج الآلية:** `reports/QA_REPORT_PHASE3.json`، متضمنة اسم كل حالة وحكمها. أرقام Claude في handoff لم تُستخدم بديلًا عن التنفيذ المستقل.

## 3. الاختبارات المنفذة

| الحزمة | منفذ | PASS | FAIL | SKIP | BLOCKED | exit | الدليل |
|---|---:|---:|---:|---:|---:|---:|---|
| المشروع الافتراضي، Phase 1+2+3 | 689 | 689 | 0 | 0 | 0 | 0 | `project.log/xml` |
| PostgreSQL الأصلي، مع تفعيل restart | 59 | 59 | 0 | 0 | 0 | 0 | `postgres-executed.log/xml` |
| بيانات عامة حية، اختيارية | 7 | 7 | 0 | 0 | 0 | 0 | `network.log/xml` |
| Phase 1، الاختبارات المستقلة السابقة | 74 | 74 | 0 | 0 | 0 | 0 | `independent.log/xml` |
| HTTP/TCP السابقة | 5 | 5 | 0 | 0 | 0 | 0 | `live-http.log/xml` |
| Phase 2، المراجعة المستقلة الأصلية | 42 | 42 | 0 | 3 | 0 | 0 | `phase2-review.log/xml` |
| P2F-01، الاختبارات الأصلية | 4 | 4 | 0 | 0 | 0 | 0 | `decimal-zero.log/xml` |
| مصفوفة قبول الصفر السابقة | 34 | 34 | 0 | 0 | 0 | 0 | `zero-acceptance.log/xml` |
| Phase 3، الاختبارات المستقلة الرئيسية | 56 | 51 | 5 | 2 | 0 | 1 | `phase3-review.xml`، `review_database/phase3-review.log` |
| Phase 3، EXIT والمقاييس والأمن وORM | 7 | 5 | 2 | 0 | 0 | 1 | `phase3-followup.xml`، `followup_database/phase3-followup.log` |
| ربط جمع PARTIAL بسياسة الاختبار الخلفي | 10 | 6 | 4 | 0 | 0 | 1 | `phase3-collection.xml`، `collection_database/phase3-collection.log` |
| **الإجمالي** | **987** | **976** | **11** | **5** | **0** | — | — |

SKIP: ثلاثة حراس تزامن SQLite من الاختبارات القديمة، وحارسان جديدان لعدم انطباق trigger PostgreSQL والتزامن المتعدد على SQLite. نُفذت النظائر المقابلة على PostgreSQL ونجحت. الـ66 حالة المستبعدة بالـmarkers في الأمر الافتراضي نُفذت لاحقًا: 59 integration و7 network؛ لم تُحسب مرتين. اختبارات Phase 1/2 داخل المشروع مشمولة في 689، ولا يُعاد جمع أعدادها الفرعية.

فحوص إضافية منفصلة عن عدّ pytest:

| الفحص | النتيجة الفعلية |
|---|---|
| Ruff | PASS، exit 0؛ `All checks passed!` |
| pip check المحلي وداخل الصورة | PASS، exit 0؛ `No broken requirements found.` |
| ترحيلات PostgreSQL upgrade/check/downgrade/upgrade | PASS، exit 0 في البيئات المؤقتة |
| Docker/Compose النهائي | PASS؛ 31 سجل أمر/تحقق ناجح، يشمل الإعداد والتنظيف |
| فحص واجهة المنصة داخل الصورة | PASS، exit 0؛ `docker-security.log/exit` |

محاولة Docker الأولى خرجت 1 **قبل بدء البناء** بسبب قفل ملف `desktop-linux/.../meta.json` بواسطة عملية أخرى. حُفظت تحت `docker_initial/`؛ نجحت إعادة البناء النظيف دون تغيير التنفيذ أو إعدادات المستودع. هذا عارض بيئة موثق، وليس عيب تطبيق أو بوابة محجوبة متبقية.

## 4. Look-ahead وتوقيت التنفيذ

**نجح المسار المعتاد على شموع سليمة.** اختبارات مستقلة غيرت كل حقول OHLCV في T+1 أو شموع لاحقة، وأثبتت ثبات القرارات والتنفيذ الأسبق. جُربت الفهارس الأمامية والخلفية، والتكرار، والشرائح، و`bars(10000)` و`closes(10000)`؛ لم تُرجع واجهات BarHistory العامة بيانات بعد المؤشر. الفهرس غير المرئي يرفع LookAheadError، والشرائح تُحصر في السجل المرئي.

عُكست ترتيبات إدراج قاعدة البيانات، ثم تغيرت صفوف خارج نهاية الطلب: بقيت النتيجة ثابتة والترتيب زمنيًا. راقب الاختبار SQL خلال استدعاءات الاستراتيجية ولم يحدث استعلام داخل `decide`. المحمّل يجلب كامل نافذة البحث أولًا؛ العزل لكل لحظة تنفذه BarHistory، وليس استعلامًا جديدًا لكل إشارة. الاستراتيجية تستقبل Bar وPositionView غير قابلين للتعديل، دون Session أو exchange أو محفظة قابلة للكتابة.

في حالات ENTER وEXIT السليمة كان التنفيذ على الشمعة التالية، واختبارات الإشارة الأخيرة أثبتت انتهاءها دون fill. قيد قاعدة البيانات يرفض `execution_bar_open_time == signal_bar_open_time`. ينفذ الانزلاق على سعر open الخاص بشمعة التنفيذ، وتُخصم الرسوم مرة واحدة لكل طرف، وفق الأمثلة اليدوية أدناه.

**الضمان الكامل لا يمر:** P3-03 يثبت أن شمعة مخزنة بإغلاق متأخر غير متسق تمر من المحمّل، ثم تُستخدم لإشارة تُنفذ قبل وقت إغلاقها الفعلي. هذا ليس وصولًا متعمدًا إلى سمات Python الخاصة، بل مسار البيانات والخدمة العادي.

## 5. المحاسبة والمقاييس

أعدت الحساب على بيانات اصطناعية صغيرة، دون اعتماد على أرقام تنفيذ Claude كقيمة متوقعة:

| المثال | الحساب المستقل | النتيجة |
|---|---|---|
| صفقة رابحة | رأس مال 1000؛ رسوم 1% وانزلاق 10%؛ شراء 90 بسعر 11: notional=990 وfee=9.90 وcash=0.10؛ بيع بسعر 13.5: proceeds قبل الرسوم=1215 وfee=12.15؛ equity=1202.95 وPnL=202.95 وfees=22.05 | PASS |
| صفقة خاسرة | الدخول نفسه؛ الخروج بسعر 4.5: notional=405 وfee=4.05؛ equity=401.05 وPnL=-598.95 وfees=13.95 | PASS |
| لا صفقات | cash=equity=1000، quantity=0، fees=0، ولا orders/trades | PASS |
| مركز مفتوح | دون رسوم/انزلاق: 100 وحدة بسعر 10، وآخر close=12؛ equity=1200 وunrealized PnL=200، دون اختلاق خروج | PASS |
| صفقتان متتاليتان | 100 وحدة 10→12 ثم 150 وحدة 8→9؛ PnL=200 ثم 150، والنقد النهائي 1350 | PASS |
| خسارتان متتاليتان | 10→8 مرتين؛ equity=640، trades=2، losses=2، wins=0، average return=-0.2 وtotal return=-0.36 وdrawdown=0.36 | PASS |

للمثال الرابح كانت المنحنيات اليدوية `[1000,1080.1,1260.1,1202.95]`. طابقت المقاييس الصيغ المستقلة: total return=0.20295، benchmark return=0.3501، excess=-0.14715، صفقة واحدة رابحة، exposure=0.5، turnover=2.205، fees=22.05. أُعيد حساب drawdown من القمة 1260.1، ومتوسط عوائد الفترات وانحرافها العيني n−1 وعامل السنوية `sqrt(8760)`، ثم قورنت الأرقام بعد التقريب الموثق. اختُبر benchmark أيضًا عبر الخدمة الفعلية.

نجحت الحالات صفر صفقات، وصفقة واحدة، وكلها خسائر، والمنحنى المسطح والتقلب الصفري والمركز المفتوح. استُبعد unrealized PnL من wins/losses، وكانت Sharpe غير معرفة (`None`) عند تقلب صفر. يحمل payload عبارة صريحة بأن النتائج تاريخية وليست تنبؤًا.

**قيد النتيجة:** الحسابات المعتادة ناجحة، لكن قيم volatility/Sharpe ليست مستقلة عن السياق العشري المحيط، ضمن P3-01. لا يُعتمد نجاح المثال المعتاد دليلًا على ثبات كل سياق.

## 6. SignedExactDecimal

**PASS ضمن المجال الموثق، على SQLite وPostgreSQL كلٍ على حدة.** أُدخلت القيم السالبة والموجبة، ±1e-18، وأربعة تمثيلات للصفر، والحدان ±`99999999999999999999.999999999999999999`، وقورنت النتائج في SQL.

حافظ round-trip على كل قيمة؛ ترتيب ORDER BY عبر الصفر صحيح، ومساواة الصفر أعادت التمثيلات الأربعة، و`>=0` و`<0` أعادا المجموعتين المتوقعتين. عدد القيم الخام المختلفة 7 من 10 صفوف لأن صيغ الصفر الأربع تمثل قيمة واحدة؛ لم يحدث تصادم عند الطرفين. رُفض تجاوز ±1e20 والمقياس الزائد وNaN وInfinity، وتغطي اختبارات المشروع أيضًا -Infinity. لا أستنتج تكافؤ SQL aggregate arithmetic من اختبارات الترميز والترتيب؛ المقاييس هنا محسوبة في Python Decimal وفق العقد.

اختبارات ExactDecimal وsigned zero المقبولة في Phase 2 بقيت ناجحة دون تعديل.

## 7. العيوب القابلة للتكرار

### P3-01 — High: القرارات والمقاييس تتغير بتغير سياق Decimal المحيط

- **الموقع:** `app/strategies/baselines.py:100`؛ و`app/evaluation/metrics.py:193`.
- **صلة العقد:** يثبت `app/backtest/config.py` دقة حساب 60 ويصرح بأن النتيجة لا تعتمد على السياق الذي ضبطه المستدعي؛ ويعد Phase 3 بنتائج حتمية لنفس البيانات والاستراتيجية والإعدادات.
- **التكرار 1:** `test_builtin_strategy_does_not_depend_on_ambient_decimal_precision`. استخدم SMA fast=1/slow=2 وأربع شموع، أول اثنتين بسعر `10000000000.000000000000000000`، ثم `10000000000.000000000000000001` و`10000000000.000000000000000002`. نفّذ الإعدادات نفسها تحت `localcontext().prec=28` ثم 60.
- **المتوقع:** الإشارة نفسها؛ الفروق السعرية ضمن الدقة المخزنة والمدعومة.
- **الفعلي:** الإشارة عند index=2 هي HOLD تحت 28، وENTER تحت 60. `sum()/division` في استراتيجية المتوسطات يستخدمان السياق الخارجي ويمحوان فرقًا صالحًا.
- **التكرار 2:** `test_metrics_do_not_depend_on_ambient_decimal_precision` يعيد حساب المقاييس لنفس BacktestResult تحت precision=6 ثم 60.
- **الفعلي:** volatility=`12.315954108451` مقابل `12.315950378511`، وتتغير Sharpe أيضًا؛ `annualiser` محسوب قبل دخول localcontext المحدد.
- **الإصلاح المقترح:** فرض السياق الموثق على حساب المؤشرات والمقاييس كاملًا، بما فيه عامل السنوية، ومراجعة حدود الاستدعاءات الحسابية؛ الإبقاء على التقريب المعلن. لا تجعل اختيار سياق Python غير المسجل جزءًا خفيًا من الاستراتيجية.

### P3-02 — Medium: نوافذ walk-forward تتجاوز شرط warm-up

- **الموقع:** `app/backtest/service.py:178` و`:290`.
- **التكرار:** `test_walk_forward_enforces_warmup_per_slice`. مرر Dataset سليمة من 12 شمعة إلى MovingAverageCrossover fast=1/slow=3، ثم `run_walk_forward(train=2, validation=2, test=2, persist=False)`.
- **المتوقع:** كل نافذة من شمعتين INVALID لأنها أقصر من warmup=3 زائد min_bars=2، كما تنص سياسة البيانات.
- **الفعلي:** تُرجع النوافذ نتائج COMPLETED، مع HOLD طوالها، رغم أن الاستراتيجية لم تبلغ مرحلة القرار.
- **السبب:** `run_experiment(dataset=...)` يتجاوز التحقق، اعتمادًا على أن Dataset الأب سبق التحقق منها؛ صلاحية الأب لا تثبت كفاية كل نافذة للاستراتيجية.
- **الإصلاح المقترح:** التحقق من الحد الأدنى وwarm-up لكل Dataset فعلية ستُقيَّم، بما فيها النوافذ الممررة مباشرة، وإرجاع INVALID بسبب واضح دون إجراء المحاكاة غير الكافية.

### P3-03 — High: توقيت شمعة غير متسق يسمح بتنفيذ ENTER وEXIT قبل إغلاق الإشارة

- **الموقع:** `app/backtest/dataset.py:382`، ثم استهلاك شمعة التنفيذ في `app/backtest/engine.py:213`.
- **التكرار:** على قاعدة اختبار فقط، أدخل خمس شموع 1h متتالية. غيّر close_time لشمعة 00:00 إلى 02:00، ثم شغّل إشارة ENTER عندها. في حالة EXIT غيّر close_time لشمعة 02:00 إلى 04:00، مع دخول سابق وإشارة EXIT عند 02:00.
- **الاختبارات:** `test_invalid_candle_duration_cannot_enable_execution_before_close` و`test_exit_cannot_execute_before_signal_candle_close`، على المحركين.
- **المتوقع:** رفض Dataset غير المتسقة؛ لا تنفيذ يستخدم نتيجة شمعة قبل أن تغلق.
- **الفعلي:** النتيجة COMPLETED؛ شراء عند 01:00 اعتمادًا على شمعة تغلق 02:00، وبيع عند 03:00 اعتمادًا على شمعة تغلق 04:00. تمر الشموع من قيد DB الحالي `close_time > open_time`.
- **السبب:** يُقارن الإغلاق بساعة تقييم الاختبار فقط، دون التحقق من مطابقته للـtimeframe أو عدم تجاوزه open الشمعة التي سيحدث عليها التنفيذ. قيد الأمر `execution_open > signal_open` لا يثبت أن إغلاق الإشارة قد وقع.
- **النطاق:** إعادة الإنتاج تتطلب شمعة مخزنة غير سليمة؛ لم يثبت تسرب مستقبل عبر BarHistory على بيانات Phase 2 السليمة. لكنها تُهزم عبر مسار التحميل العادي، وهو مكلف برفض البيانات غير الصالحة وإعادة التحقق من الإغلاق.
- **الإصلاح المقترح:** التحقق من اتساق أوقات جميع الشموع مع إطارها، وإضافة تحقق زمني في مسار التنفيذ يمنع fill قبل إغلاق شمعة الإشارة. لا تكفِ مقارنة وقتَي open وحدهما.

### P3-04 — High: تعارض مرفوض عند أول/آخر الفترة المطلوبة يُسقط من سياسة الجودة

- **الموقع:** `app/backtest/dataset.py:416` و`:440`؛ ينطبق تضييق النطاق أيضًا على warnings عند `:453`.
- **التكرار:** `test_partial_collection_quality_is_honored_over_requested_range`، حالتا `conflict_first` و`conflict_last` على SQLite وPostgreSQL. اجمع بواسطة خدمة Phase 2 شموع 00:00 و01:00 و02:00، مع نسختين متعارضتين للفترة الأولى أو الأخيرة، موجودتين فعليًا ضمن الصفحات المقروءة. اطلب backtest للفترة 00:00..02:00 بالسياسة الافتراضية.
- **المتوقع:** INVALID؛ هناك DataQualityIssue بدرجة REJECTED داخل الفترة المطلوبة، والسياسة الموثقة ترفضها دائمًا افتراضيًا.
- **الفعلي:** جامع Phase 2 يتصرف صحيحًا: PARTIAL، و4 شموع مستلمة، و2 مخزنة، وفترة متعارضة مرفوضة وموثقة. لكن Phase 3 يعيد COMPLETED، لأن نطاق فحص المشكلات أصبح أول وآخر **صف متبقٍ**؛ فيخرج التعارض الطرفي من الاستعلام.
- **الإصلاح المقترح:** فحص المشكلات على حدود الطلب عند وجودها، مع تعريف واضح للحدود المفتوحة؛ لا تضيق فحص الجودة تلقائيًا إلى الصفوف التي نجت من الرفض. احتفظ بتمييز الفترة المطلوبة والفعلية دون تحويل بيانات مرفوضة إلى تجربة مقبولة.
- **حالات ضابطة ناجحة:** فجوة داخلية أو تعارض في الوسط ينتج INVALID، وتحذير ترتيب المصدر ينتج تجربة مكتملة مع التحذير مسجلًا. العيب خاص بفقد دليل الجودة عند الأطراف، وليس طلب رفض كل جمع PARTIAL دون تمييز.

## 8. قاعدة البيانات والثبات والهوية

استُخدمت clusters PostgreSQL 16 جديدة داخل مجلدات مؤقتة ومنافذ loopback عشوائية، بأدوار وكلمات مرور اصطناعية تخص الاختبار. لم تُستخدم قاعدة المستخدم على 55432. أدوات QA تحفظ المسار والمنفذ والأوامر في `postgres-disposable.json` ونظائره تحت `review_database/` و`followup_database/` و`collection_database/`. جميع الخوادم المملوكة للاختبار أُوقفت في النهاية.

نجحت الترحيلات upgrade → check → downgrade → upgrade مرة أخرى. نُفذت الاختبارات المبنية على الترحيلات الفعلية في PostgreSQL، وليس create_all بديلًا عنها. نجح insert للتجارب والأوامر والصفقات، ورفض تكرار experiment_id، ورفض التنفيذ في شمعة الإشارة، وrollback لجميع نتائج المحاولة غير الملتزم بها.

إعادة التجربة بالإعدادات نفسها أنشأت UUID جديدًا مع config_hash وdataset_fingerprint متطابقين ونتائج متساوية في السياق الثابت. تغيير رأس المال أو الرسوم أو الانزلاق أو حجم المركز أو إصدار الاستراتيجية غيّر هوية الإعدادات، وتغيير البيانات غيّر fingerprint. إنشاء تجربتين متزامنتين للهوية نفسها اكتمل دون deadlock؛ حُفظت تجربتان وأربعة أوامر وصفقتان، دون فرض uniqueness غير موثق على زوج الـhashes.

على PostgreSQL، جُربت **UPDATE وDELETE مباشرة** ضد كل من experiments وsimulated_orders وsimulated_trades؛ رفضت قاعدة البيانات المحاولات الست بـSQLSTATE `23001`. نجحت أيضًا اختبارات منع تعديل وحذف الأنواع الثلاثة عبر ORM على المحركين. عدم وجود trigger SQL على SQLite قيد موثق، ولم أعتبره عيبًا جديدًا.

## 9. Docker والأمن

البناء النهائي النظيف `--no-cache` للصورة `atlas-qa-p2-0d990650:56ed4a5` نجح خلال **93.94 ثانية**. نجح pip check، وتطابقت 59 حزمة lock مع Linux دون drift، والمستخدم التشغيلي `atlas` غير الجذر. أصبحت API وPostgreSQL healthy، ونجحت الترحيلات في الاتجاهين وفحوص HTTP.

داخل الحاوية شُغّل جامع Phase 2 حتميًا، وحُفظت الصيغ الأربع للصفر مع قيمة 1e-18، ثم تكرر الجمع بعدادات صحيحة. شُغلت تجربة Phase 3 مرتين عبر الخدمة وقاعدة Compose؛ قورنت JSON النتائج كاملة بعد ترتيب المفاتيح، والمقاييس وconfig_hash وdataset_fingerprint، مع UUID مختلف. نجحت المحاولتان وتم رفض تعديل النتائج مباشرة في SQL.

بعد restart بقيت **تجربتان، و4 أوامر، وصفقتان**، مع مقاييس وبصمات متطابقة؛ كما بقيت شموع Phase 2 ومحاولات جمعها. الأدلة `docker-phase3.log` و`docker-phase3-persistence.log` و`docker-zero-persistence.log`. أُزيل مشروع Compose مع وحدات تخزينه المملوكة للاختبار فقط.

لم تظهر كلمة مرور Compose الاصطناعية في السجلات المفحوصة قبل الجمع وبعده وبعد restart. ظلت `dry_run_only=true` و`live_trading_supported=false`. فُحص المصدر وواجهة المنصة المثبتة محليًا وداخل الصورة: لا تعرض الواجهة المدعومة create_order أو cancel_order أو withdraw أو deposit أو transfer أو set_leverage أو وظائف الحساب/المراكز، وحقول مفاتيح المنصة فارغة. **Freqtrade غير مثبت** في runtime المحلي أو الصورة.

مكتبة CCXT العامة نفسها تتضمن قدرات تداول؛ لا أدعي اختفاء كل رمز تداول من كل اعتماد. العقد المتحقق منه هو واجهة Atlas العامة المقيدة دون اعتماد منصة أو مسار تداول مدعوم. لا يُقدَّم ذلك كـPython sandbox ضد كود خبيث يتعمد تجاوز السمات الخاصة. لم يُنفذ أي طلب مالي أو وصول لحساب مصادق خلال المراجعة.

## 10. الأوامر وإعادة الإنتاج

المفسر المحلي: `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe`. من جذر المستودع شُغلت الأدوات التالية، التي تعمل على اللقطة وتضبط قواعدها المؤقتة بنفسها:

```powershell
python reports/evidence/phase3_independent/run_local.py
python reports/evidence/phase3_independent/run_disposable_postgres.py
python reports/evidence/phase3_independent/run_review_postgres.py
python reports/evidence/phase3_independent/run_followup_postgres.py
python reports/evidence/phase3_independent/run_collection_postgres.py
python reports/evidence/phase3_independent/run_docker_acceptance.py
```

الأوامر الفعلية التالية من `C:/Users/ABDULRAHMAN/AiBot/reports/phase3_snapshot`، باستخدام المفسر أعلاه بدل `python`:

```powershell
python -m pytest --junitxml=../evidence/phase3_independent/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase3_independent/coverage.json
python -m pytest reports/qa_tests/test_independent.py ../evidence/phase3_independent/test_release_edges.py ../evidence/phase3_independent/test_additional_edges.py ../evidence/phase3_independent/test_security_review.py ../evidence/phase3_independent/test_logging_contract.py ../evidence/phase3_independent/test_binary_boundaries.py ../evidence/phase3_independent/test_exception_contract.py -c pyproject.toml --junitxml=../evidence/phase3_independent/independent.xml
python -m pytest ../evidence/phase3_independent/test_live_http.py -c pyproject.toml --junitxml=../evidence/phase3_independent/live-http.xml
python -m ruff check .
python -m pip check
$env:ATLAS_ALLOW_NETWORK_TESTS='1'
python -m pytest -m network -rs --junitxml=../evidence/phase3_independent/network.xml
```

داخل بيئات PostgreSQL المؤقتة فقط:

```powershell
python -m pytest -m integration -rs --junitxml=../evidence/phase3_independent/postgres-executed.xml
python -m pytest ../evidence/phase3_independent/test_phase2_review.py -c pyproject.toml --junitxml=../evidence/phase3_independent/phase2-review.xml
python -m pytest ../evidence/phase3_independent/test_decimal_zero.py -c pyproject.toml --junitxml=../evidence/phase3_independent/decimal-zero.xml
python -m pytest ../evidence/phase3_independent/test_zero_acceptance.py -c pyproject.toml --junitxml=../evidence/phase3_independent/zero-acceptance.xml
python -m pytest ../evidence/phase3_independent/test_phase3_review.py -c pyproject.toml --junitxml=../evidence/phase3_independent/phase3-review.xml
python -m pytest ../evidence/phase3_independent/test_phase3_followup.py -c pyproject.toml --junitxml=../evidence/phase3_independent/phase3-followup.xml
python -m pytest ../evidence/phase3_independent/test_phase3_collection_boundary.py -c pyproject.toml --junitxml=../evidence/phase3_independent/phase3-collection.xml
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

أمر البناء النهائي:

```powershell
& 'C:/Program Files/Docker/Docker/resources/bin/docker.exe' build --no-cache --progress=plain -t atlas-qa-p2-0d990650:56ed4a5 .
```

الحجج الكاملة لـDocker وCompose وPostgreSQL وأكواد الخروج محفوظة في ملفات JSON للأدوات، وpayload كل `python -` محفوظ في ملفات `docker_*.py`. لإعادة عيب منفرد استخدم اسم الاختبار المذكور مع `-k`، أو شغّل أداة قاعدته المؤقتة. خروج أداة إدارة البيئة 0 يعني إكمال جمع الأدلة والتنظيف؛ أكواد pytest الفاشلة **1** محفوظة منفصلة في مجلد الحزمة، ولا تُفسر كنجاح.

**شفافية بيانات اختبار الحدود:** في المسبار الأول وُضعت النسخة المتعارضة لآخر شمعة على صفحة بعد وصول collector إلى الحاضر، فلم يتحقق شرط وقوع التعارض أصلًا. حُفظت النسخة والسجلات في `collection_initial/`؛ ثم عُدل توزيع بيانات المسبار الجديد بحيث تُقرأ النسختان فعلًا في الصفحة نفسها، دون تغيير أي assertion. الأرقام النهائية تخص هذه البيانات المصححة. لم يتغير اختبار سابق مستقل أو اختبار Claude، ولم يُنسب هذا الخطأ في إعداد المسبار إلى Phase 2.

## 11. القيود وطلبات التصحيح وRelease Gate

القيود الموثقة باقية: spot وlong-only ورمز واحد ومركز واحد لكل محاكاة، تنفيذ بدقة الشموع دون intrabar أو partial fills، رسم taker ثابت وانزلاق نسبي ثابت، دون تمويل أو اقتراض، وbenchmark buy-and-hold دون تحسين أو بحث معاملات. عزل الاستراتيجيات واجهة استخدام سليمة لا sandbox. عدم وجود trigger SQLite موثق. لا تشترط هذه المراجعة ميزات Phase 4 أو تغييرات خارج عقد Phase 3.

لم تُنفذ GitHub Actions في هذه الجولة ولا أدعي نجاحها؛ بوابات البنية المطلوبة نُفذت محليًا. الطلبات العامة نجحت وقت الفحص فقط، ولا تجعل الحزمة الافتراضية معتمدة على توفر المنصة. لم يثبت عيب جديد في أمن Phase 1 أو جمع Phase 2 ضمن الاختبارات السابقة.

المطلوب من Claude، دون توسيع المرحلة:

1. معالجة P3-01 بعزل السياق العشري، وإعادة اختباري تغير الدقة مع ثبات القرارات والمقاييس.
2. تطبيق شرط warm-up على كل نافذة فعلية، وإعادة اختبار P3-02.
3. رفض الشموع غير المتسقة زمنيًا ومنع التنفيذ قبل إغلاق الإشارة، مع إعادة حالات ENTER وEXIT على المحركين.
4. إبقاء التعارضات المرفوضة عند حدود الطلب ضمن قرار جودة Dataset، وإعادة ربط حالات الجمع PARTIAL بالاختبار الخلفي دون إضعاف سياسة رفض التعارض.

**قرار Phase 3: FAIL.** لا يُعتمد الإصدار حتى تُعالج هذه الإخفاقات الإلزامية وتُعاد الاختبارات المستقلة. حُفظ التقرير والأدلة محليًا؛ لم يُرسل إشعار خارجي، ولم يُدمج الفرع أو تبدأ Phase 4.
