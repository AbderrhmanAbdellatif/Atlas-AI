# Atlas AI — Phase 1 Final Independent QA Report

## 1. الملخص التنفيذي وقرار الإصدار

**Overall status: FAIL — لا أعتمد إصدار المرحلة الأولى.**

نجحت جميع اختبارات المشروع القابلة للتنفيذ (107) والاختبارات المستقلة السابقة دون تعديل (15). لكن 7 حالات مستقلة إضافية فشلت، وكشفت استمرار/توسّع أربعة عيوب: حجب DSN، وحجب نصوص السجلات، وعزل قواعد البيانات بين التطبيقات، وأمر تثبيت اعتماديات Docker. نجاح اختبارات الانحدار القديمة لا يثبت اكتمال الإصلاحات.

نجحت 5 اختبارات عبر HTTP/TCP حقيقي، تشمل health وreadiness وinfo وإعادة تشغيل العملية ورفض DRY_RUN_ONLY=false عند بدء العملية. لا توجد عيوب Critical مثبتة؛ العيوب المفتوحة 3 High و1 Medium. PostgreSQL وDocker **BLOCKED**؛ لم يُنفذ أي اختبار حاوية أو قاعدة PostgreSQL ولا يصنف نجاحًا.

## 2. النسخة المختبرة وسلامة الأدلة

- **Git SHA:** `da4533d2e5930e988074f50b4274df182bf3be4d`.
- **التزام التنفيذ الأساسي:** `7fe55548af58cd311c234e7829d9fb5a99d4616c`؛ تلاه التزامان يحدّثان ملف التسليم.
- **الإصدار السابق:** `bce7e5bdb644eaed7423b39d0e6d6dfdc3acad7b`.
- **الفرع:** `fix/phase1-qa-remediation`؛ لم يُدمج ولم أبدّله أو أعدّل التنفيذ.
- **النطاق:** Phase 1 — Foundation v0.1.0 وفق `docs/QA_HANDOFF.md` المقروء بالكامل. SHA المذكور داخله يعود إلى التزام التنفيذ؛ SHA المختبر هنا هو رأس الفرع الأحدث.
- **بيئة التشغيل:** Windows-10-10.0.26200-SP0؛ Python 3.11.9؛ SQLite محلية مؤقتة؛ لا Docker أو psql في PATH ولا ATLAS_TEST_DATABASE_URL.
- **لقطة التنفيذ:** `C:/Users/ABDULRAHMAN/AiBot/reports/final_snapshot`؛ الأرشيف `reports/evidence/final/source.zip` وبصمات الملفات `source-manifest.json`. قورنت الملفات مع Git بعد تطبيع LF/CRLF.
- **المقارنة:** `reports/evidence/final/implementation.diff` للتنفيذ والاختبارات و`changed-files.txt` لكامل قائمة التغييرات منذ النسخة السابقة.
- **حفظ الأدلة:** لم يتغير QA_REPORT.md أو QA_REPORT.json أو ملف الاختبارات القديم؛ تحققت بصماتها وحُفظت في `preserved-artifact-hashes.json`، ولم تُستبدل أدلة الجولة السابقة أو أدلة Claude.
- **بصمة الاختبارات السابقة:** `93934131a3b8f534a869adf6b46ea980a351561a626e67dc22856944d1710122`، مطابقة لقيمة المراجعة السابقة وملف التسليم.

التغييرات على الاختبارات الأصلية راجعتها: أزيل ترقيع الإعدادات من fixture، أضيف تحقق request-id إلى اختبار 500، ونُقل استيراد دالة حجب URL. لم أجد حذفًا لحالة من الحالات الأصلية الـ35 أو إضعافًا لتلك التحققات؛ أعيد تنفيذها ضمن مجموعة المشروع.

## 3. أعداد الاختبارات والنتائج الفعلية

| المجموعة | نُفذ | PASS | FAIL | BLOCKED / لم ينفذ |
|---|---:|---:|---:|---:|
| اختبارات المشروع الكاملة | 107 | 107 | 0 | 15 PostgreSQL |
| QA السابقة دون تعديل | 15 | 15 | 0 | 0 |
| اختبارات الحواف المستقلة الجديدة | 7 | 0 | 7 | 0 |
| التشغيل الحقيقي عبر TCP | 5 | 5 | 0 | 0 |
| إجمالي الحالات الآلية الفريدة | **134** | **127** | **7** | **15** |
| بوابتا Docker: build وstartup | 0 | 0 | 0 | **2** |

الإجمالي المحجوب **17**: 15 حالة آلية و2 بوابة نشر. عدد الحالات الآلية المحددة 149 = 134 منفذة + 15 محجوبة. تشغيل PostgreSQL منفصلًا أعاد تخطي الحالات الـ15 نفسها، فلا تُعد مرتين. Ruff وpip check وفحص أمر pip والأدلة الساكنة ليست حالات pytest إضافية. إعادة تشغيل فحص الحواف للتحقق من ثبات النتيجة لا تضاعف العدد.

تغطية أسطر اختبارات المشروع: 454/485 = 93.61% (يعرضها pytest مقربة إلى 94%). لا تمثل branch coverage أو اكتمال المتطلبات. ظهر تحذير إهمال من Starlette/AnyIO في TestClient؛ ليس فشلًا.

## 4. حالة العيوب السابقة QA-001 إلى QA-010

| العيب | الحالة | دليل التحقق وحدوده |
|---|---|---|
| QA-001 | FAIL — أُعيد فتحه | نجح اختبار query password السابق؛ فشلت حالتا كلمة مرور تتضمن # أو / يقبلهما SQLAlchemy. انظر F-01. |
| QA-002 | PASS ضمن النطاق المنفذ | الاختبار السابق واختبارات readiness الجديدة أعادت 503 ووصفًا عامًا دون DSN أو تفاصيل driver. |
| QA-003 | PARTIAL / FAIL | اسم التطبيق والإعدادات الظاهرة أصبحت صحيحة؛ بقي المحرك عامًا بين التطبيقات، ما يجعل readiness تفحص قاعدة تطبيق آخر. F-03. |
| QA-004 | FAIL — أُعيد فتحه | نجحت الحالات القديمة المتداخلة والاستثناء password=value، لكن 3 صيغ شائعة تسرّب السر. F-02. |
| QA-005 | PASS ضمن النطاق المنفذ | stdlib أصبح JSON؛ اجتاز الاختبار المستقل واختبارات stdlib/extra fields في المشروع. |
| QA-006 | PASS ضمن النطاق المنفذ | نجح الاختبار المستقل و3 كلمات مرور مرمزة %40 و%25 و%23 في SQL offline؛ نجح اختبار فشل اتصال اصطناعي دون كشف DSN. PostgreSQL الفعلي محجوب. |
| QA-007 | PASS ضمن النطاق المنفذ | رفض 65536 والحدود غير الصالحة؛ اجتازت الحدود المقبولة والمهلات الاختبارات المتاحة. |
| QA-008 | PASS على SQLite؛ PostgreSQL BLOCKED | رفض ORM القيمة INVALID ورفضت قاعدة SQLite الكتابة المباشرة المخالفة؛ تم تنفيذ upgrade/check/downgrade. لا ادعاء تحقق قيد PostgreSQL. |
| QA-009 | PASS ضمن النطاق المنفذ | استجابة 500 تضم request-id في الترويسة والجسم؛ نجح اختبار QA السابق وحالتا المعرف المرسل والمولد. |
| QA-010 | FAIL — مسار البناء معطوب | أصبح lock مستخدمًا، لكن --require-hashes=false خيار غير صالح. الاختبارات النصية نجحت رغم فشل محلل pip الفعلي. F-04. |

كل PASS أعلاه يستند إلى اختبار منفذ، ويقتصر على النطاق المذكور. الاختبارات السابقة جميعها PASS، لكن QA-001 وQA-003 وQA-004 وQA-010 لا يمكن إغلاقها اعتمادًا على تلك الحالات المحدودة وحدها.

## 5. العيوب المثبتة في هذه الجولة

الأرقام F-01..F-04 تشير إلى حالات جديدة أو توسّع للعيوب السابقة وليست عدًّا مضاعفًا لها. كل الأسرار في الأدلة اصطناعية.

### F-01 — تباين محلل DSN يكشف كلمة المرور في /info وSettings

- **الشدة:** High؛ مرتبط بـ QA-001.
- **الموقع:** `app/redaction.py:78`.
- **خطوات إعادة الإنتاج:**

1. أنشئ DSN بقيمة postgresql+psycopg://atlas:prefix#QA_FINAL_SYNTHETIC_SECRET@localhost/atlas؛ كرر باستبدال # بـ /.
2. تحقق من make_url(url).password؛ يعيد كلمة المرور كاملة، لذا ليست الحالة مجرد نص لا يفهمه driver.
3. أنشئ Settings(database_url=url) ثم GET /info وrepr(settings) وsafe_dump دون الاتصال بالخادم.

- **المتوقع:** عدم ظهور QA_FINAL_SYNTHETIC_SECRET في أي مخرج.
- **الفعلي:** يظهر السر في HTTP 200 وفي repr وsafe_dump. urlsplit يفصل # أو / قبل اكتشاف @، ثم يعيد الرابط الأصلي.
- **الإصلاح المطلوب:** استخدم تحليلًا متوافقًا مع SQLAlchemy لروابط قاعدة البيانات، أو ارفض مبكرًا الصيغ غير القياسية مع حجب محافظ؛ لا ترجع DSN كما هو عند الالتباس.
- **اختبارات الإثبات:** `test_sqlalchemy_accepted_passwords_are_redacted[#]`, `test_sqlalchemy_accepted_passwords_are_redacted[/]`.
- **الأدلة:** `reports/evidence/final/edges.log` و`edges.xml`؛ ولـF-04 أيضًا `docker-pip-command.log` وخروج 2.

### F-02 — تسريب أسرار في الاقتباس المفرد وBearer والقيم ذات المسافات

- **الشدة:** High؛ مرتبط بـ QA-004.
- **الموقع:** `app/redaction.py:51`.
- **خطوات إعادة الإنتاج:**

1. هيئ configure_logging بصيغة JSON ومخرج StringIO.
2. سجل password='QA_FINAL_SYNTHETIC_SECRET'، ثم Authorization: Bearer QA_FINAL_SYNTHETIC_SECRET، ثم password="two words QA_FINAL_SYNTHETIC_SECRET".
3. افحص النص الناتج بعد logger.warning.

- **المتوقع:** حجب كامل قيمة الاعتماد في الحالات الثلاث.
- **الفعلي:** الأولى تبقى كاملة؛ الثانية تصبح Authorization: *** QA_FINAL_SYNTHETIC_SECRET؛ الثالثة تحجب two فقط وتترك بقية كلمة المرور.
- **الإصلاح المطلوب:** غطّ القيم المقتبسة والمسافات ومخططات Authorization كاملة؛ طبّق الحالات على نصوص الرسائل والاستثناءات وstdlib، وفضّل حقولًا منظمة بدل إدراج الأسرار في النص.
- **اختبارات الإثبات:** `test_log_redaction_common_credential_formats`.
- **الأدلة:** `reports/evidence/final/edges.log` و`edges.xml`؛ ولـF-04 أيضًا `docker-pip-command.log` وخروج 2.

### F-03 — readiness لتطبيق ثانٍ تستخدم قاعدة بيانات التطبيق الأول

- **الشدة:** Medium؛ مرتبط بـ QA-003.
- **الموقع:** `app/database/session.py:45`.
- **خطوات إعادة الإنتاج:**

1. أنشئ التطبيق Good باستخدام ملف SQLite مؤقت صالح وافتح lifespan له؛ readiness=200.
2. أنشئ التطبيق Bad باستخدام ملف تحت مجلد مؤقت غير موجود وافتحه بينما Good يعمل.
3. اطلب /health/ready من Bad.

- **المتوقع:** HTTP 503 لأن قاعدة Bad غير قابلة للفتح؛ إعدادات كل تطبيق مستقلة.
- **الفعلي:** HTTP 200 وdatabase.status=ok؛ get_engine يتجاهل Settings اللاحقة بمجرد وجود _engine.
- **الإصلاح المطلوب:** اربط engine وsession factory بدورة حياة التطبيق وإعداداته، أو امنع صراحة إعادة استخدام المحرك عند اختلاف DSN؛ اختبر تطبيقين بقواعد مختلفة، وليس app_name فقط.
- **اختبارات الإثبات:** `test_each_app_readiness_checks_its_own_database`.
- **الأدلة:** `reports/evidence/final/edges.log` و`edges.xml`؛ ولـF-04 أيضًا `docker-pip-command.log` وخروج 2.

### F-04 — أمر تثبيت اعتماديات الصورة يفشل قبل أي تثبيت

- **الشدة:** High؛ مرتبط بـ QA-010.
- **الموقع:** `Dockerfile:24`.
- **خطوات إعادة الإنتاج:**

1. شغّل python -m pip install --no-cache-dir --require-hashes=false -r requirements.lock.txt --dry-run --no-index باستخدام البيئة الحالية.
2. الخياران المضافان يمنعان التثبيت والوصول إلى الفهرس؛ بقية الخيارات من Dockerfile حرفيًا.

- **المتوقع:** قبول صياغة أمر pip ثم فحص الاعتماديات دون تثبيت.
- **الفعلي:** exit code 2: --require-hashes option does not take a value. لم يحتج الإثبات إلى Docker أو الشبكة.
- **الإصلاح المطلوب:** صحح صياغة خيار hash وفق قرار المشروع بشأن hashes، ثم شغّل build حقيقيًا من lock وpip check. لا تعتبر اختبار وجود النص -r دليل نجاح بناء.
- **اختبارات الإثبات:** `test_docker_pip_arguments_parse_without_installing`.
- **الأدلة:** `reports/evidence/final/edges.log` و`edges.xml`؛ ولـF-04 أيضًا `docker-pip-command.log` وخروج 2.

## 6. الأوامر المنفذة والأدلة

مجلد العمل لأوامر المجموعات: `C:/Users/ABDULRAHMAN/AiBot/reports/final_snapshot`. استُخدمت البيئة الموجودة دون تنزيل أو ترقية اعتماديات. ملفات `.exit` تحفظ خروج العملية الفعلي، لا خروج أمر عرض السجل.

**project**

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest --junitxml=../evidence/final/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/final/coverage.json
```

النتيجة: **107 PASS، 0 FAIL، 15 BLOCKED؛ exit=0**. الدليل: `reports/evidence/final/project.log` و`project.xml`.

**independent**

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest reports/qa_tests/test_independent.py --junitxml=../evidence/final/independent.xml
```

النتيجة: **15 PASS، 0 FAIL، 0 BLOCKED؛ exit=0**. الدليل: `reports/evidence/final/independent.log` و`independent.xml`.

**postgres**

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest -m integration --junitxml=../evidence/final/postgres.xml -rs
```

النتيجة: **0 PASS، 0 FAIL، 15 BLOCKED؛ exit=0؛ خروج 0 هنا يعكس skip وليس نجاح PostgreSQL**. الدليل: `reports/evidence/final/postgres.log` و`postgres.xml`.

**edges**

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest ../evidence/final/test_release_edges.py -c pyproject.toml --junitxml=../evidence/final/edges.xml
```

النتيجة: **0 PASS، 7 FAIL، 0 BLOCKED؛ exit=1**. الدليل: `reports/evidence/final/edges.log` و`edges.xml`.

**live-http**

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pytest ../evidence/final/test_live_http.py -c pyproject.toml --junitxml=../evidence/final/live-http.xml
```

النتيجة: **5 PASS، 0 FAIL، 0 BLOCKED؛ exit=0**. الدليل: `reports/evidence/final/live-http.log` و`live-http.xml`.

**ruff**

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m ruff check .
```

النتيجة: **All checks passed!؛ exit=0**. الدليل: `reports/evidence/final/ruff.log`.

**pip-check**

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pip check
```

النتيجة: **No broken requirements found.؛ exit=0**. الدليل: `reports/evidence/final/pip-check.log`.

**docker-pip-command**

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m pip install --no-cache-dir --require-hashes=false -r requirements.lock.txt --dry-run --no-index
```

النتيجة: **--require-hashes option does not take a value؛ exit=2**. الدليل: `reports/evidence/final/docker-pip-command.log`.

**الترحيلات والتشغيل الحقيقي:** نفذ fixture الموجود في `test_live_http.py` الأوامر التالية على DSN SQLite مؤقت فقط، وسجل النتائج:

```powershell
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m alembic upgrade head
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m alembic check
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m app.main
& "C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe" -m alembic downgrade base
```

ضُبط DATABASE_URL على ملف اختبار مؤقت وAPI_HOST=127.0.0.1 وAPI_PORT على منفذ شاغر. نجح upgrade وcheck (لا drift) وdowngrade، واجتازت المسارات الثلاثة HTTP 200 مع request-id. ثم أوقفت عملية الاختبار وأعيد تشغيلها وأصبحت readiness=200. هذا restart للعملية مع SQLite؛ لا ادعاء اختبار shutdown رشيق أو restart لـPostgreSQL. كل العمليات الفرعية التي أنشأها الاختبار أُوقفت.

أدلة الترحيلات: `http-migration-upgrade.log` و`http-migration-check.log` و`http-migration-downgrade.log`. أدلة الخادم: `tcp-server.log` و`tcp-server-restarted.log`. تشغيل `python -m app.main` ببيئة DRY_RUN_ONLY=false فشل بـValidationError قبل فتح الخدمة؛ الدليل `dry-run-only-startup.log`.

**الاعتماديات:** نجح pip check، وقورنت جميع بنود requirements.lock.txt بالإصدارات المركبة ولم توجد فروق (`lock-installed-comparison.json`). هذا لا يثبت بناء صورة Linux/Python 3.12 أو خلو الحزم من CVE. لم أجر مسح CVE خارجيًا ولم أدّع ذلك.

## 7. Docker وPostgreSQL وقيود المحاكاة

- **Docker build — BLOCKED:** محاولة استدعاء `docker compose build` لم تجد executable؛ لا Docker في PATH ولا في المسار المعتاد لـDocker Desktop. لا صورة بنيت.
- **Docker startup — BLOCKED:** محاولة استدعاء `docker compose up -d` لم تجد executable؛ لا حاويات شُغلت أو health checks للحاويات. التفاصيل في `docker-availability.json`.
- **PostgreSQL — BLOCKED:** لا psql أو إعداد قاعدة اختبار؛ حالات integration الـ15 تخطت التنفيذ بسبب ATLAS_TEST_DATABASE_URL غير المضبوط. لم أعد توجيهها إلى قاعدة المستخدم أو أنفذ downgrade على قاعدة غير مؤقتة.
- **تمييز مهم:** عيب صياغة أمر pip مثبت بفحص CLI محلي مستقل رغم حجب تشغيل Docker. لا أصنف build منفذًا وفاشلًا؛ بوابة build محجوبة، وأمرها نفسه ثبت عدم قبوله.
- **Simulation-only — PASS في النطاق الحالي:** رفض البيئة false في الاختبار المستقل وفي عملية حقيقية؛ /info أعاد dry_run_only=true وlive_trading_supported=false؛ مخطط API لا يحوي مسارات أوامر؛ فحص app والإعدادات والاعتماديات لا يظهر CCXT أو مفاتيح حساب تداول أو تنفيذ أوامر مالية. توجد /health/live كمسار alias مخفي وOpenAPI/docs بحسب البيئة، دون وظائف تداول.
- **الاستماع والصلاحيات:** اجتازت الفحوص الساكنة loopback لمنافذ Compose وUSER atlas؛ التشغيل المحلي الفعلي جرى على loopback. لا توجد مصادقة /info، وهو بند معروف في التسليم. لا تثبت المراجعة عزلًا شبكيًا ضد تعديل مستقبلي للكود.

## 8. مطابقة القبول والمخاطر المتبقية

| معيار التسليم | النتيجة |
|---|---|
| A1 حجب بيانات الاعتماد | FAIL — F-01 |
| A2 تفاصيل readiness الآمنة | PASS في الاختبارات المنفذة |
| A3 اتساق إعدادات التطبيق | جزئي؛ بيانات /info صحيحة لكن قاعدة readiness مشتركة — F-03 |
| A4 عدم تسرب الأسرار في السجلات | FAIL — F-02 |
| A5 JSON موحد لـstdlib | PASS في الاختبارات المنفذة |
| A6 كلمات المرور المرمزة والترحيلات | PASS للـoffline وSQLite والفشل الاصطناعي؛ PostgreSQL BLOCKED |
| A7 الحدود الرقمية | PASS في الاختبارات المنفذة |
| A8 validator وCHECK | PASS على SQLite؛ PostgreSQL BLOCKED |
| A9 request-id على 500 | PASS |
| A10 تثبيت صورة قابلة للتكرار | FAIL لصياغة pip؛ build الحقيقي BLOCKED |
| B1..B5 المحاكاة وغياب حسابات التداول وloopback/non-root | PASS ضمن التنفيذ الحالي والفحوص الساكنة/المحلية؛ لا تحقق حاوية فعلي |
| C1 الحالات الأصلية | PASS ضمن 107 اختبارات |
| C2 الاختبارات المستقلة غير المعدلة | PASS — 15 وبصمة مطابقة |
| C3 Ruff على المصدر | PASS؛ reports مستثنى وفق إعداد المشروع |
| C4 upgrade/check/downgrade | PASS على SQLite فقط؛ PostgreSQL BLOCKED |

مخاطر وحدود لا تغيّر إلى PASS بالاستنتاج:

- PostgreSQL JSONB وtimestamptz وقيد CHECK وpool recovery وإعادة تشغيل الخادم غير مختبرة. اختبارات integration تسجل skip أيضًا عند تعذر الاتصال؛ ينبغي ألا يسمح gate الإنتاج باعتبار skip نجاحًا عند توفير الخادم.
- مراجعة ساكنة لاختبار pool recovery تشير إلى ضرورة استخدام اتصال إداري منفصل لقتل backend؛ قد يعاد أخذ الاتصال نفسه من pool. لم أنفذ هذه الحالة على PostgreSQL، لذلك لا أسجلها هنا عيبًا معاد الإنتاج أو اختبارًا ناجحًا.
- lock بلا hashes، وصورة الأساس غير مثبتة digest، وبناء الحزمة يستخدم build isolation لاعتماديات البناء؛ إصلاح خيار pip وحده لا يثبت إعادة إنتاج ثنائية مطابقة للصورة عبر الزمن.
- /info غير موثق بمصادقة، وreadiness تتحقق من SELECT 1 لا من إصدار المخطط، وسجل audit append-only بالاتفاق فقط. هذه حدود معلنة وليست إصلاحات تحققت آليًا.
- لم تُختبر Python 3.12 أو Linux أو Docker، ولم ينفذ مسح CVE أو اختبارات تحميل. CI خارج نطاق التسليم الحالي. حسابات backtesting وLLM وTelegram وجمع السوق خارج المرحلة الأولى؛ لا تعتبر ناجحة أو فاشلة لغيابها.

## 9. قرار القبول والإجراءات المطلوبة من Claude

**المرحلة الأولى لا تستوفي معايير القبول الحالية؛ Release Gate = FAIL.** توجد حالات فشل مثبتة، لذلك لا يكفي تصنيف النتيجة العامة BLOCKED رغم حجب البنية التحتية. لا أوافق على الإصدار أو الدمج.

1. أصلح F-01 وF-02 مع حالات الحجب الجديدة، وأضف تحققًا من عدم تسريب الاعتماديات على /info وrepr وsafe_dump والسجلات والاستثناءات.
2. أصلح F-03 بعزل موارد قاعدة البيانات أو رفض الإعدادات المتعارضة؛ أعد اختبار تطبيقين بقواعد مختلفة دون monkeypatch.
3. أصلح F-04 ثم نفّذ Docker build فعليًا من lock، وpip check داخل الصورة، وCompose startup وhealth وrestart. احتفظ بالمخرجات وإصدارات الحزم.
4. وفّر PostgreSQL 16 بقاعدة اختبار قابلة للإتلاف، وشغّل الحالات الـ15 دون skip مع upgrade/check/downgrade وpool recovery؛ راجع آلية إنهاء backend في اختبار recovery.
5. أعد تشغيل الاختبارات الـ15 السابقة والـ7 الجديدة ومجموعة المشروع وTCP. سلّم SHA ثابتًا جديدًا وملف handoff يميز بين النتائج المنفذة والمحجوبة.

## 10. حفظ التقرير والإشعار

التقرير محفوظ في `reports/QA_REPORT_FINAL.md`، والنتائج الآلية التفصيلية في `reports/QA_REPORT_FINAL.json`، وجميع الأدلة الجديدة في `reports/evidence/final/`. الاختبارات الأصلية والتنفيذ وأدلة المراجعة السابقة محفوظة دون تغيير. لا commit أو merge نفذته المراجعة.

**Telegram غير مهيأ وغير مفعّل في البيئة المفحوصة؛ لم يُرسل أي إشعار ولا يوجد تأكيد تسليم.** لم تُعرض أو ترسل رموز وصول حقيقية؛ الأمثلة في الأدلة مصطنعة.
