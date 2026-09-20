# Atlas AI — Independent Phase 3 Final QA Report

## 1. القرار التنفيذي

**Overall: FAIL — لا أوصي بقبول Phase 3 في الالتزام المختبر.**

**نجحت الاختبارات الـ11 التي كانت تفشل في المراجعة السابقة، دون تعديلها.** نجحت إصلاحات P3-02 وP3-03 وP3-04. لكن **P3-01 لم يُغلق بالكامل**: الاختبارات المستقلة الإضافية أثبتت ثلاث صور متبقية لاعتماد القرار/الهوية على سياق Decimal المحيط، وتكررت النتائج نفسها داخل Docker. أوضحها أن البيانات نفسها تُقبل تحت precision=6 وتُرفض تحت 9/28/60 عند حد سياسة الفجوات؛ هذا إخفاق فعلي في الحتمية الموثقة وليس مطلب إصدار إضافيًا.

**الإجمالي الفعلي: 1204 حالات pytest منفذة؛ 1192 PASS، و12 FAIL، و5 SKIP إضافية، و0 BLOCKED.** المحدد 1209 حالات. يتضمن الإجمالي إعادة 79 حالة في الحاوية: 73 PASS و6 FAIL. دون تكرار البيئة: **1125 منفذة، 1119 PASS و6 FAIL و5 SKIP**. الإخفاقات الستة تتكرر على نظامين وتمثل ثلاث ملاحظات، وليست 12 عيبًا مختلفًا.

**البنية التحتية PASS:** PostgreSQL 16، البناء النظيف، Compose، الصحة، الترحيلات، إعادة التشغيل والاستمرارية. **بوابة صحة التطبيق داخل Docker FAIL** بسبب إخفاقات Decimal نفسها. Ruff وpip check المحلي وداخل الصورة PASS.

## 2. النسخة والنطاق واستقلالية المراجعة

- **SHA المختبر:** `fc2c734787a4d1e017f3550a7ae82888cc3e1fa3`؛ الفرع `fix/phase1-qa-remediation`.
- النسخة السابقة الفاشلة: `56ed4a5f74b67cf129227875798163713cbc651b`. بقي خط أساس Phase 2 المقبول `3941250cf2ec178d3a2c8798797ee4a48256ce87` دون إعادة فتح عيوبه المقبولة.
- قُرئ التقرير السابق، و`docs/phase-3.md` و`docs/QA_HANDOFF.md`، وفرق التنفيذ والاختبارات، والترحيل `9f2c41d7ba85`، وجميع الاختبارات الجديدة للمطور. لم تُعتمد نتائج handoff بديلًا عن التنفيذ.
- التنفيذ من لقطة `git archive` ثابتة: `reports/phase3_final_snapshot`. قائمة الملفات وبصماتها: `source-manifest.json`؛ الفرق: `implementation.diff` و`changed-files.txt`؛ مسار الاستيراد الفعلي: `environment.json`.
- الاختبارات المستقلة السابقة نُسخت بايتًا وبقيت مطابقة للبصمات السابقة؛ الدليل `preserved-tests.json`. الاختبارات الجديدة محفوظة منفصلة داخل مجلد أدلة هذه الجولة، وليست تعديلات على اختبارات Claude أو المراجع السابقة.
- لا تعديل للتنفيذ أو الوثائق أو الاختبارات المتتبعة، ولا push أو merge أو بدء Phase 4. تحقق HEAD ونظافة فرق ملفات التطبيق أُعيدا عند إصدار التقرير.
- البيئة: Windows/Python 3.11.9 محليًا، Python 3.12 داخل الصورة؛ PostgreSQL 16.10 محليًا وPostgreSQL 16 داخل Compose. أرقام الحزم الفعلية في `environment.json` و`docker-freeze.log`.

**التقرير الآلي:** [QA_REPORT_PHASE3_FINAL.json](C:/Users/ABDULRAHMAN/AiBot/reports/QA_REPORT_PHASE3_FINAL.json). **الأدلة:** `C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase3_final/`.

## 3. الاختبارات والأعداد وأكواد الخروج

| الحزمة | PASS | FAIL | SKIP | BLOCKED | exit الفعلي | الدليل |
|---|---:|---:|---:|---:|---:|---|
| المشروع الافتراضي | 742 | 0 | 0 | 0 | 0 | `project.xml` |
| PostgreSQL الأصلي، مع restart | 65 | 0 | 0 | 0 | 0 | `postgres-executed.xml` |
| بيانات عامة حية، منفصلة | 7 | 0 | 0 | 0 | 0 | `network.xml` |
| Phase 1 المستقلة السابقة | 74 | 0 | 0 | 0 | 0 | `independent.xml` |
| HTTP/TCP السابقة | 5 | 0 | 0 | 0 | 0 | `live-http.xml` |
| Phase 2 المستقلة | 42 | 0 | 3 | 0 | 0 | `phase2-review.xml` |
| signed-zero الأصلية | 4 | 0 | 0 | 0 | 0 | `decimal-zero.xml` |
| مصفوفة قبول الصفر السابقة | 34 | 0 | 0 | 0 | 0 | `zero-acceptance.xml` |
| Phase 3 المستقلة الرئيسية | 56 | 0 | 2 | 0 | 0 | `phase3-review.xml` |
| Phase 3 متابعة المحاسبة والأمن | 7 | 0 | 0 | 0 | 0 | `phase3-followup.xml` |
| Phase 3 حدود جودة الجمع | 10 | 0 | 0 | 0 | 0 | `phase3-collection.xml` |
| اختبارات حدود الإصلاح الجديدة | 71 | 4 | 0 | 0 | 1 | `remediation.xml` |
| ترحيل بيانات موجودة والتراجع الذري | 2 | 0 | 0 | 0 | 0 | `migration-backfill.xml` |
| مسار البيانات المخزنة وحدود Decimal | 0 | 2 | 0 | 0 | 1 | `decimal-stored.xml` |
| إعادة الاختبارات الجديدة داخل الحاوية | 73 | 6 | 0 | 0 | 1 | `container-remediation.xml` |
| **الإجمالي عبر البيئتين** | **1192** | **12** | **5** | **0** | — | — |

المشروع وحده: **814 PASS** = 742 افتراضيًا +65 PostgreSQL +7 network، دون عدّ الحالات المستبعدة بالـmarkers مرتين. SKIP الخمسة هي حراس SQLite السابقة: ثلاثة للتزامن في Phase 2 واثنان للتزامن/trigger PostgreSQL في Phase 3؛ نُفذت نظائر PostgreSQL ونجحت. لا تُحسب SKIP كنجاح.

فحوص shell والترحيل وDocker ليست حالات pytest إضافية، ولا تدخل في الرقم أعلاه. سجل Docker النهائي يحتوي **40 PASS و1 FAIL** لسجلات الأوامر والتحقق، بما فيها الإعداد والتنظيف؛ سجل FAIL هو أمر pytest المستقل داخل الحاوية. خروج runner بـ0 يعني أنه أكمل التسجيل والتنظيف، **ولا يحوّل pytest exit=1 إلى PASS**.

### الأوامر الفعلية وإعادة التنفيذ

نفذت الأوامر التالية من `C:\Users\ABDULRAHMAN\AiBot`؛ تشغّل البرامج المحفوظة الاختبارات من اللقطة المحددة وتبني بيئات PostgreSQL/Compose جديدة معزولة:

```powershell
.venv/Scripts/python.exe reports/evidence/phase3_final/run_local.py
.venv/Scripts/python.exe reports/evidence/phase3_final/run_disposable_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_final/run_review_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_final/run_followup_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_final/run_collection_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_final/run_remediation_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_final/run_migration_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_final/run_decimal_stored_postgres.py
.venv/Scripts/python.exe reports/evidence/phase3_final/run_docker_acceptance.py
```

الأوامر الداخلية الدقيقة، بمسارات المفسر ومعاملات pytest وملفات XML وأكواد الخروج، محفوظة في `local-commands.json`، و`postgres-disposable.json` وكل مجلد `*_database/postgres-disposable.json`، و`docker-acceptance.json`، ومجمّعة في التقرير الآلي. تشمل:

```text
python -m pytest --junitxml=../evidence/phase3_final/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase3_final/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase3_final/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase3_final/network.xml
python -m ruff check .
python -m pip check
docker build --no-cache --progress=plain -t atlas-qa-p2-05e6306d:fc2c734 .
docker compose --project-name atlas-qa-p2-05e6306d --file <snapshot>/docker-compose.yml up -d --build --wait --wait-timeout 180
```

`python` و`docker` في المقتطف الأخير اختصار عرض لمساريهما المطلقين المسجلين في manifests، و`<snapshot>` هو المسار الكامل للّقطة أعلاه. تفعيل `ATLAS_ALLOW_NETWORK_TESTS=1` كان محصورًا بأمر الشبكة؛ `ATLAS_PG_ALLOW_RESTART=1` استُخدم فقط مع الخادم المؤقت الذي أنشأه المراجع.

المتوقع لكل اختبار صحة هو تحقق assertions دون فشل. الفعلي موثق في `.log/.xml/.exit`. الأدلة الإيجابية: `742 passed`، و`65 passed`، و`All checks passed!`، و`No broken requirements found.`. الأدلة السلبية الجديدة: `4 failed, 71 passed`، ثم `2 failed`، وداخل الحاوية `6 failed, 73 passed`.

## 4. إعادة الاختبارات الـ11 الأصلية

| الاختبار الأصلي، دون تعديل | النتيجة الجديدة |
|---|---|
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

مجموع الحزم المستقلة القديمة للمرحلة الثالثة: **73 PASS و2 SKIP**. هذه نتيجة متحققة، لكن نجاح عينات P3-01 الأصلية لا يثبت عزل كل عمليات Decimal.

## 5. تحقق الإصلاحات

### P3-01 — تحسن مثبت، والإغلاق النهائي FAIL

نجحت 24 تركيبة مستقلة للخدمة الكاملة: precision **6، 9، 28، 60** × التقريب HALF_EVEN/FLOOR/CEILING × التحجيم النسبي/الثابت. تمت المقارنة على القرارات والأوامر والصفقات والكميات والرسوم والسيولة والمنحنى وحقوق الملكية وكل المقاييس وvolatility وSharpe وconfig hash وdataset fingerprint. نجح اختبار إضافي عند precision=1 مع traps لـInexact/Rounded. بقي سياق المستدعي، بما فيه flags وtraps، مطابقًا بعد هذه التشغيلات.

تغطي العينات رسومًا وانزلاقًا كسريين، وتؤكد أن جمع notional+fee في فحص القدرة على الدفع أصبح محميًا. SMA وعامل السنوية والتقريب النهائي نجحت اختباراتهم الأصلية والجديدة. لكن `dataset.py` ومسار التمثيل النصي للإعدادات بقيا خارج العزل الكامل؛ التفاصيل القابلة للتكرار في القسم التالي.

### P3-02 — PASS

اختُبرت أطوال **2،3،4،5،6** لكل train/validation/test، مع warm-up=3 وmin_bars=2، ونوافذ متعددة وأب صالح. الأطوال 2/3/4 أعادت INVALID مع `insufficient_warmup` وresult=None، وأثبت spy عدم استدعاء المحاكي. الأطوال 5/6 أكملت طبيعيًا. حُفظت نتائج النوافذ وأعدادها على SQLite وPostgreSQL؛ لا تعتمد صلاحية الابن على صلاحية الأب.

### P3-03 — PASS في الطبقات الثلاث

- المحمّل: تمديد أو تقليص أول/وسط/آخر شمعة بمقدار ثانية واحدة يرفض البيانات بسبب `inconsistent_candle_duration`، دون كتابة أوامر، على SQLite وPostgreSQL. حالات ENTER/EXIT الأصلية نجحت.
- التنفيذ: اختُبرت جهتا ENTER/EXIT مباشرة مع شمعة الإشارة المعدّلة؛ يُرفض fill قبل close، دون fill_price. المساواة الدقيقة بين execution open وsignal close مسموحة وفق العقد. الإشارة الأخيرة تنتهي دون fill وفق اختبارات الانحدار الأصلية.
- قاعدة البيانات: الإدخال المباشر قبل close بثانية مرفوض بقيد `ck_simulated_orders_fill_after_signal_close`، والمساواة/بعده مقبولان. PostgreSQL أعاد SQLSTATE **23514** للقيد المقصود، وليس فشلًا بسبب قيد آخر. لا يصل المسار المخزن المعتاد إلى fill مبكر بعد الإصلاح.

### P3-04 — PASS

نجحت حالات الجمع الفعلية السابقة conflict_first/conflict_last/conflict_middle/internal gap/warning-only PARTIAL على المحركين. أضيفت مشكلات REJECTED عند **requested_start وrequested_end بالضبط**، مع حدود طلب أوسع من البيانات الفعلية: النتيجة INVALID. المشكلات خارج الطلب لا تؤثر، وWARNING داخل حدوده تُسجل وتسمح بالإكمال. الطلب الأوسع دون رفض داخل النطاق لا يصبح INVALID لمجرد نقص التاريخ الطرفي. ظلت requested bounds وactual bounds منفصلة في التخزين. فحص الفجوات نفسه له عيب Decimal منفصل ضمن P3R-01، لا يعيد فتح إصلاح استعلام حدود الجودة.

## 6. العيوب المتبقية القابلة لإعادة الإنتاج

### P3R-01 — High: قرار قبول الفجوات يعتمد على precision

- **الملف:** `app/backtest/dataset.py:465`؛ امتداد غير مغلق لـP3-01.
- **الإعداد:** شمعتان صحيحتان عند 00:00 و02:00؛ فترة الطلب المغلقة 00:00..02:00؛ NoTrade؛ `max_missing_fraction=Decimal("0.3333333")`. هناك فترة واحدة مفقودة من ثلاث، أي 1/3 أكبر من الحد المسموح.
- **التكرار:** شغّل `test_gap_quality_verdict_is_independent_of_ambient_context` عبر `run_remediation_postgres.py`. ينفذ الخدمة نفسها تحت precision=6،9،28،60 دون تعديل البيانات أو السياسة.
- **المتوقع:** INVALID/`missing_intervals` في كل سياق.
- **الفعلي:** **COMPLETED عند 6**؛ INVALID عند 9/28/60. عملية القسمة غير المحمية تحول 1/3 إلى 0.333333 عند 6، فتجتاز السياسة خطأً. تكرر ذلك على SQLite وPostgreSQL محليًا وداخل الحاوية.
- **الأثر:** محاكاة بيانات يجب رفضها وفق سياسة المستخدم، وقرار قبول غير قابل للإعادة من المدخلات المحفوظة وحدها. لا يظهر المثال عند السياسة الافتراضية صفر؛ يستخدم إعدادًا موثقًا ومسموحًا.
- **المطلوب:** عزل حساب نسبة الفجوات والمقارنة في السياق المعلن، أو مقارنة دقيقة لا تعتمد على السياق؛ الحفاظ على فشل/نجاح الحدود الصحيحين والاختبار المستقل دون تعديل.

### P3R-02 — Medium: بصمة البيانات ترث حدود الأس وتفشل على قيم صحيحة

- **الملف:** `app/backtest/dataset.py:140–142`؛ `localcontext()` يرفع precision فقط ويورث Emax/Emin/traps.
- **الإعداد:** خمس شموع صحيحة بسعر `10000000000.000000000000000001` ضمن المجال المدعوم؛ احفظها أولًا بالسياق المعتاد.
- **التكرار:** `test_valid_stored_prices_remain_loadable_under_another_decimal_context` على المحركين؛ تشغيل NoTrade من المخزن ينجح، ثم أعده داخل `localcontext` مع prec=6 وEmax=9 وEmin=-9. يوجد أيضًا اختبار مستقل لإنشاء Dataset نفسها.
- **المتوقع:** تحميل البيانات نفسها وبصمتها نفسها ونتيجة مطابقة، دون تغيير سياق المستدعي.
- **الفعلي:** `decimal.InvalidOperation` عند `value.quantize` داخل `_canonical_decimal`. في مسار البيانات المخزنة يخرج الاستثناء أثناء التحميل قبل إنتاج نتيجة تجربة جديدة. تكرر محليًا وداخل Docker.
- **الأثر:** بيانات صحيحة تُصبح غير قابلة للاختبار بسبب إعداد Python خارجي غير مسجل؛ لا يدل ذلك على تلف القيم المخزنة، ولا يفتح عيب دقة Phase 2 المقبول.
- **المطلوب:** استخدام السياق المعلن الكامل في إنشاء البصمة بدل نسخة السياق المحيط؛ مراجعة العمليات المساعدة التي تبني Dataset، مع الحفاظ على دقة 18 منزلة وهوية القيم.

### P3R-03 — Medium: config hash يتغير بتنسيق Decimal المحيط

- **الملف:** `app/backtest/config.py:196` وما يليها، ثم `config_hash` عند :235.
- **الإعداد:** الإعدادات نفسها وبكائن Decimal نفسه: initial_capital=`Decimal("1E+3")` وmin_order_quote=`Decimal("1E-8")`؛ خمس شموع ثابتة وNoTrade.
- **التكرار:** `test_configuration_hash_independent_of_decimal_capitals`؛ شغّل مرة مع `capitals=1` ومرة مع `capitals=0`.
- **المتوقع:** config hash ثابت لأن المدخلات العددية والاستراتيجية لم تتغير.
- **الفعلي:** `ef248aeb…a3fb2de3` مقابل `c66baf88…557880`؛ `str(Decimal)` يستخدم E أو e وفق السياق. النتيجة العددية والمقاييس نفسها، لكن هوية الإعدادات تختلف. البصمتان الكاملتان في XML وJSON.
- **الأثر:** هوية غير مستقرة للتجربة ومقارنات/إعادة إنتاج مبنية على بصمة مختلفة رغم ثبات المدخلات. لا أدعي تغير الربح في هذا المثال.
- **المطلوب:** تمثيل عشري قانوني ثابت لا يرث capitals؛ تغطية كل قيم Decimal التي تدخل هوية الإعدادات/الاستراتيجية، دون تغيير المدخلات أو إضعاف الاختبار.

## 7. الترحيل وPostgreSQL

**PASS.** استخدمت كل حزمة عنقود PostgreSQL 16 مؤقتًا جديدًا، ومجلد بيانات خاصًا ومنفذ loopback متاحًا وكلمة مرور اصطناعية. لم يُستخدم خادم المستخدم أو قاعدة موجودة على 55432. تُسجّل الأسماء والمنافذ والأوامر في manifests؛ **كل الخوادم التي أنشأتها توقفت** بعد الاختبار.

نفذ upgrade → alembic check → downgrade base → upgrade head. بالإضافة إلى ذلك:

1. أنشئ **42 أمرًا صالحًا** في 14 تجربة تغطي كل الأطر المدعومة، بما فيها 14 أمرًا منتهيًا دون execution time.
2. downgrade إلى `687b325adec0`، وتحقق أن العمود الجديد زال مع بقاء الصفوف وحارس عدم التعديل.
3. upgrade إلى `9f2c41d7ba85` وalembic check؛ تحقق من أن close = open + **timeframe كل تجربة**، وتطابق جميع الصفوف مع ما قبل الدورة.
4. كرر الدورة مرتين، وأثبت وجود القيدين وإعادة حارس immutability؛ SQLSTATE 23001 عند UPDATE/DELETE.
5. أدخل في المخطط القديم صفًا مبكرًا غير صالح وفق القيد الجديد. رفض upgrade متوقعًا، ثم تحقق أن العملية تراجعت ذريًا: revision بقي قديمًا، ولا عمود جزئي، والـtrigger القديم موجود. `atomic-upgrade-expected-rejection.exit=1` **نجاح لهذا الاختبار السلبي** وليس فشل ترحيل بيانات صالحة.

الأدلة: `migration-backfill.xml`، `backfill-evidence.json`، `backfill-*-*.log/exit`، و`atomic-*.log/exit`. أُعيد الاختباران كذلك داخل PostgreSQL الخاص بالحاوية ونجحا. اختبارات PostgreSQL الأصلية **65 PASS** تشمل قبول البيانات وJSONB والقيود والمحاسبة والاستمرارية والانحدار السابق.

## 8. Docker والتشغيل الفعلي

- بناء `--no-cache` من اللقطة المطابقة: **PASS**، exit=0، زمن السجل النهائي **86.59 ثانية**، الصورة `atlas-qa-p2-05e6306d:fc2c734`.
- تثبيت الاعتماديات ومطابقة الحزم المناسبة لـLinux مع lock وpip check داخل الصورة: PASS؛ uvloop موجود وwinloop غير مثبت.
- المستخدم غير root (`atlas`)، Compose API/PostgreSQL healthy، و`/health` و`/health/ready` و`/info`: PASS.
- الترحيلات upgrade/check/downgrade/upgrade: PASS؛ جامع Phase 2 وتخزين الصفر الموقّع وإعادة الجمع: PASS.
- تجربتا Phase 3 متكررتان تطابقتا في الأرقام والمقاييس وبصمتي البيانات والإعدادات؛ محاولات SQL الست لتعديل/حذف السجلات رفضتها triggers: PASS.
- نُقلت اختبارات المراجع الجديدة إلى `/tmp/qa` وشُغّلت على **قاعدة منفصلة `atlas_qa_edges` داخل عنقود Compose المؤقت نفسه**، لحماية سجلات تجربة الاستمرارية من fixtures التدميرية. النتيجة **73 PASS و6 FAIL**؛ حالات الإحماء والتوقيت وحدود الجودة والترحيل نجحت، وإخفاقات Decimal تطابقت مع المضيف.
- إعادة تشغيل API وPostgreSQL ثم تحقق جاهزية التطبيق وبقاء الشموع ونتائج الجمع وتجارب Phase 3 والأوامر والصفقات والمقاييس والبصمات: PASS.
- كلمة المرور الاصطناعية غائبة عن مخرجات التطبيق والسجلات المفحوصة؛ simulation-only=true، live-trading=false؛ منفذ PostgreSQL على loopback: PASS.
- أزيل مشروع Compose الخاص بهذه الجولة وحجومه بـ`down -v --remove-orphans`، وحُذف ملف `.env` الاصطناعي الخاص باللقطة. لا بيانات مستخدم مستهدفة.

## 9. المحاسبة والأمن والانحدار

نجحت دون تعديل أمثلة الربح والخسارة وعدم التداول والمركز المفتوح والصفقات المتعاقبة، وحساب الرسوم مرة لكل طرف والانزلاق على سعر التنفيذ وrealized/unrealized PnL وحقوق الملكية والدوران والتراجع والتعرض. من الأمثلة اليدوية المحفوظة: equity=1202.95 وPnL=202.95 وfees=22.05 للرابحة، وequity=401.05 وPnL=-598.95 وfees=13.95 للخاسرة، و1200 للمركز المفتوح، و1350 للصفقتين المتعاقبتين. اختبارات المقاييس اليدوية وlook-ahead والهوية وإعادة التشغيل السابقة بقيت PASS.

فحص المصدر وواجهة PublicExchange الفعلية على المضيف وداخل الصورة: لا create_order/cancel_order/withdraw/deposit/transfer/set_leverage أو حسابات وأرصدة/مراكز موثقة الهوية عبر الواجهة المدعومة؛ لا مفاتيح تبادل مطلوبة أو مضبوطة في الاختبار؛ **Freqtrade غير مثبت**. لم يُرسل أي أمر مالي. CCXT الكامن يحتوي إمكانات تداول، وPython ليس sandbox؛ الحكم يخص واجهة Atlas المدعومة، لا الوصول المتعمد إلى الخصائص الخاصة. اختبارات تسريب الأسرار والـlogging وHTTP السابقة نجحت.

## 10. حدود المراجعة وشفافية محاولات التشغيل

- بقيت الحدود الموثقة: spot/long-only ورمز واحد، تنفيذ على مستوى الشمعة، رسوم وانزلاق ثابتان، لا تحسين ولا بحث معاملات ولا Phase 4. حارس SQL لعدم التعديل خاص بـPostgreSQL؛ SQLite يعتمد حارس ORM.
- لا calendar-month timeframes. مشكلات الجودة series-level التي لا تحمل open_time خارج استعلام النطاق حسب الحد الموثق؛ لم أحوّل ذلك إلى مطلب قبول جديد.
- الشبكة العامة اختُبرت منفصلة ونجحت وقت التنفيذ، ولا يضمن ذلك توفر المنصة مستقبلًا. لا ادعاء بنجاح GitHub Actions؛ التحقق المطلوب هنا نُفذ محليًا وعلى Docker.
- **محاولة Docker الأولية محفوظة** في `docker_harness_initial/`: البناء والصحة نجحا، ثم أخطأ برنامج QA الجديد باستدعاء `get_secret_value()` على URL من نوع str قبل بدء pytest داخل الحاوية. صُحح برنامج التشغيل فقط، وأُعيد البناء النظيف والقبول كاملًا. لم يُغيّر التطبيق أو أي assertion، ولم تُحسب محاولة لم تبدأ اختباراتها كـPASS.
- **محاولة جمع ملف الاختبار الإضافي منفردًا محفوظة** في `decimal_stored_initial/`: ظهر circular import عند بدء الاستيراد من strategies قبل backtest. أُعيد إنتاجه في النسخة السابقة والجديدة (`isolated-import.json/log`)، فهو ليس ارتدادًا أحدثه هذا الإصلاح. شُغّلت الحالتان مع ترتيب تحميل التطبيق الطبيعي `import app.backtest` دون تعديل ملف الاختبار أو assertions؛ بعدها كشفَتا فشل بصمة البيانات المتوقع، وتكرر ذلك أيضًا ضمن حزمة Docker دون bootstrap إضافي. هذه ملاحظة تكامل سابقة منفصلة، ولم تُضف كشرط إصدار جديد خارج نطاق المراجعة المحدود.
- أعداد pytest تخص التشغيلات النهائية الموثقة؛ المحاولتان التمهيديتان أعلاه محفوظتان ولا تُخفيان نجاحًا أو فشلًا لحالة اختبار تنفيذية. لا اختبارات مستقلة سابقة حُذفت أو عُدّلت أو أُضعفت.

## 11. إجراءات المطور وبوابة القبول

1. إكمال P3-01 في حساب سياسة الفجوات، وإنشاء بصمة Dataset، والتمثيل النصي القانوني للإعدادات. الرجوع إلى P3R-01..03 وأسماء اختبارات المراجع وخطواتها أعلاه.
2. إعادة الاختبارات الجديدة الست الفاشلة دون تغييرها، محليًا وداخل الصورة، مع المحافظة على نجاح الاختبارات الأصلية الـ11 والمحاسبة والترحيل.
3. إبقاء معادلة القبول واضحة: نجاح البناء وPostgreSQL أو الاختبارات السابقة وحده لا يغلق عيب الحتمية المتبقي.

**القرار النهائي: FAIL.** إصلاحات P3-02/P3-03/P3-04 والترحيل والبنية التحتية مقبولة في نطاق ما اختُبر، لكن Phase 3 ككل لا تستوفي شرط الحتمية الموثق بعد. لا موافقة على بدء Phase 4. لم يُعدّل التنفيذ ولم تُدمج فروع، ولم تُرسل إشعارات خارجية.
