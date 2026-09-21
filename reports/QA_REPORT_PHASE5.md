# Atlas AI — Phase 5 Independent QA Report

## 1. القرار التنفيذي

**Overall: FAIL — Phase 5 غير جاهزة للقبول.** ثبتت 11 مجموعات عيوب مرتبطة بالعقد، أبرزها تجاوز ميزانية TEST في بوابات الحفظ، اعتماد مقاييس ومراجع يحددها المستدعي دون إثباتها من السجل، وترتيب development كأنه validation، وعدم حتمية الترتيب تحت Decimal context مختلف. تكررت إخفاقات Phase 5 في التشغيل المحلي وداخل Linux Docker. لا توجد نتيجة Critical مثبتة ولا تنفيذ مالي حقيقي مثبت؛ درجة High هنا تخص صحة البحث وسلامة الأدلة وقرار الاختيار.

**كل تنفيذات pytest الفعلية المحفوظة، بما فيها المحاولات الأولى: 4111 تنفيذًا = 3918 PASS + 193 FAIL؛ إضافة إلى 21 SKIP و0 BLOCKED.**

**مصفوفة التحقق النهائية: 3281 تنفيذًا = 3174 PASS + 107 FAIL؛ إضافة إلى 13 SKIP و0 BLOCKED.** الفرق محاولات سابقة محفوظة: 744 PASS / 86 FAIL / 8 SKIP. لم يُحوّل فشل أو skip إلى PASS. الوحدة هي ظهور testcase فعلي في JUnit، وليست أسماء فريدة؛ التكرار عبر المضيف والحاوية أو إعادة تشغيل مكتملة يُحسب كل مرة. أخطاء setup/collection/teardown تُحسب FAIL في الخام. أوامر الترحيل والبناء والفحوص التنفيذية غير مضافة إلى عد pytest.

**PostgreSQL 16، البناء النظيف، pip check، صحة Compose، الترحيل، HTTP/TCP، وإعادة التشغيل/استمرار البيانات: تم تنفيذها.** نجاح البنية لا يعوّض إخفاقات عقد Phase 5. لا يلزم BLOCKED لتفسير قرار الرفض.

## 2. النسخة والمرجع المعتمد

| البند | القيمة المتحققة |
|---|---|
| HEAD المختبر | `2b342d7afeee053cfc63532d6f70ec63582b8332` |
| Implementation SHA | `f0b7f4b9e7558d1e74a5f9ff5460203cfbb240b7` |
| Scope-contract SHA | `852a7a8083f7a5ae709c189072214d1316003f83` |
| Phase 4 baseline المعتمد في الطلب | `9b013221b95f0406115dec3cdf0937abc459308f` |
| الفرع | `fix/phase1-qa-remediation` |
| التنفيذ → HEAD | `docs/QA_HANDOFF.md` فقط؛ لا تغيير app/tests/migration/dependencies/Docker/runtime |
| المصدر | snapshot من git archive؛ 144 ملفًا تحقق SHA-256 النهائي منها |
| اختبارات QA السابقة | 24 ملفًا مطابقًا حرفيًا للدليل السابق، مع reports/qa_tests من الالتزام |

قرأت docs/phase-5.md وQA_HANDOFF.md وarchitecture.md، والترحيل `0afe4998f42d`، ووحدات tracking/evaluation الجديدة، وAPI وCLI والنماذج والاختبارات. العقد سبق التنفيذ. تغييرات §20 الموثقة (النسخ الاختيارية، دور evaluation، وتكرار النافذة) أخذت كجزء من العقد ولم أعد فتح سلوك قبله العقد صراحة.

التغيير المعماري يضيف طبقة قراءة لسجلات Phases 2–4، ودوال حسابية، وجدولي analysis_reports/selection_decisions الملحقين فقط، وتسعة GET routes. فصل الحساب عن الحفظ جيد، لكن حدود الثقة لم تُغلق في الخدمات التي تحول القيم المحسوبة إلى أدلة دائمة. الكود القديم للجامع والمحاكاة والبحث لم يُستبدل.

ملاحظة أرشيفية: ملف QA_REPORT_PHASE4_ACCEPTED.md الموجود ما زال يصف d0521a5 وFAIL؛ دليل `phase4_hypothesis_acceptance/version-verification.json` يطابق 9b013221، وهو baseline الذي عيّنه المستخدم صراحة. استُخدمت اختبارات ذلك الدليل الأحدث كاملة، بما فيها إصلاح هوية الفرضية، ولم يُستخدم عنوان التقرير القديم دليل قبول.

الأصول: [التحقق من النسخة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/version-verification.json>)، [فروق التنفيذ](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/implementation.diff>)، [فروق العقد](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/scope.diff>)، [التطابق النهائي وعدم تعديل المصدر](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/final-verification.json>)، [بصمات الاختبارات القديمة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/original-tests-verification.json>).

البيئة الفعلية: Python 3.11.9 / Windows build 26200؛ PostgreSQL 16.10 محلي مؤقت؛ الصورة Python 3.12 وPostgreSQL 16-alpine. تفاصيل الإصدارات وبصمة الصورة محفوظة في [environment.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/environment.json>) و[صورة Docker](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/final-verification.json>). كل قواعد البيانات التي أجريت عليها اختبارات حذف/ترحيل أنشأتها هذه المراجعة؛ لا قاعدة مستخدم ولا قاعدة إنتاج.

## 3. النتائج الفعلية بحسب المجموعة

| ملف JUnit النهائي | PASS | FAIL | SKIP | BLOCKED |
|---|---:|---:|---:|---:|
| [boundaries.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/boundaries.xml>) | 12 | 1 | 0 | 0 |
| [container-phase5-project.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/container-phase5-project.xml>) | 79 | 0 | 0 | 0 |
| [container-phase5.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/container-phase5.xml>) | 156 | 52 | 4 | 0 |
| [container-remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/container-remediation.xml>) | 617 | 1 | 0 | 0 |
| [corrected-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/corrected-review.xml>) | 70 | 0 | 0 | 0 |
| [decimal-stored.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/decimal-stored.xml>) | 2 | 0 | 0 | 0 |
| [decimal-zero.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/decimal-zero.xml>) | 4 | 0 | 0 | 0 |
| [determinism.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/determinism.xml>) | 95 | 0 | 0 | 0 |
| [final-matrix.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/final-matrix.xml>) | 46 | 0 | 0 | 0 |
| [hypothesis-trust.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/hypothesis-trust.xml>) | 68 | 0 | 0 | 0 |
| [independent.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/independent.xml>) | 73 | 1 | 0 | 0 |
| [live-http.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/live-http.xml>) | 5 | 0 | 0 | 0 |
| [lossless.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/lossless.xml>) | 62 | 0 | 0 | 0 |
| [migration-backfill.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/migration-backfill.xml>) | 2 | 0 | 0 | 0 |
| [network.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/network.xml>) | 7 | 0 | 0 | 0 |
| [phase2-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase2-review.xml>) | 42 | 0 | 3 | 0 |
| [phase3-collection.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase3-collection.xml>) | 10 | 0 | 0 | 0 |
| [phase3-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase3-followup.xml>) | 7 | 0 | 0 | 0 |
| [phase3-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase3-review.xml>) | 56 | 0 | 2 | 0 |
| [phase4-followup.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase4-followup.xml>) | 15 | 0 | 0 | 0 |
| [phase4-review.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase4-review.xml>) | 170 | 0 | 0 | 0 |
| [phase5-boundary.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase5-boundary.xml>) | 28 | 6 | 4 | 0 |
| [phase5-independent.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase5-independent.xml>) | 128 | 46 | 0 | 0 |
| [postgres-executed.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/postgres-executed.xml>) | 107 | 0 | 0 | 0 |
| [project.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/project.xml>) | 1204 | 0 | 0 | 0 |
| [remediation.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/remediation.xml>) | 75 | 0 | 0 | 0 |
| [zero-acceptance.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/zero-acceptance.xml>) | 34 | 0 | 0 | 0 |

المجموع الآلي والتفاصيل الفردية والاستثناءات: [QA_REPORT_PHASE5.json](<C:/Users/ABDULRAHMAN/AiBot/reports/QA_REPORT_PHASE5.json>)، [جميع أوامر التنفيذ وexit codes](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/commands.json>)، [نتائج JUnit المختصرة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/test-results.json>).

ثلاثة FAIL غير مثبتة كعيوب منتج جديدة في المصفوفة النهائية: اختبار raw Decimal التشخيصي مرتين (host وDocker)، واختبار `test_no_order_routes` القديم مرة. الأول هو اختلاف TypeError مقابل StatementError عند إدخال Decimal خام إلى JSON، وهو نفس التشخيص المصنف سابقًا خارج العقد المدعوم؛ لم يُعد تصنيفه PASS. الثاني يتوقع حصر المسارات حرفيًا في /health و/health/ready و/info، فيفشل بسبب GET /research الموثقة في Phase 5؛ لا يثبت ظهور order endpoint. حُفظ دون تعديل، وتحقق جديد أثبت GET-only ورفض POST والمحاكاة فقط. بقية إخفاقات المصفوفة النهائية هي الشواهد الحالية المبينة أدناه.

SKIP لها أسباب محفوظة في JUnit: حالات dialect قديمة وثماني حالات عبر المضيف والحاوية تفحص raw PostgreSQL triggers على SQLite؛ هذه ليست ضمانًا يقدمه العقد لـSQLite، وقد نُفذت ORM mutation guards عليه. اختبار PostgreSQL restart الأصلي فُعّل ونُفذ؛ لا يُحتسب نجاح غير منفذ.

المحاولات الأولى محفوظة في authoring_attempt_01 وauthoring_attempt_02 وinfrastructure_attempt_01. صُححت أخطاء تجهيز QA الجديدة: SQLite in-memory عبر thread مختلف، قراءة ORM id بعد expunge، افتراض حد نهاية غير صحيح، HTTP status متوقع غير موثق، اسم dialect، وعدم نسخ tests/ داخل صورة الإنتاج. التصحيح لم يمس اختبار QA قديمًا أو assertion لعيب مؤكد. صورة الإنتاج تستبعد tests عمدًا؛ نسخها أثناء QA لا يغير التطبيق. لا أعتمد هذه الأخطاء دليل عيب في Claude. المحاولة الأولى احتوت أيضًا اختبارات مكتملة ونتائج حقيقية؛ كلها باقية في العد الخام، وليست مستبدلة بصمت.

## 4. ما ثبت نجاحه وحدوده

| المجال | الدليل والنتيجة |
|---|---|
| Full project | 1204 PASS، exit 0؛ Phase 5 developer tests ضمنها |
| PostgreSQL integration | 107 PASS، exit 0، بما فيها 9 Phase 5 واختبار restart المفعّل |
| Public exchange | 7 PASS، exit 0؛ طلبات سوق عامة منفصلة عن صحة Phase 5 الحتمية |
| Ruff / pip check | exit 0 على المضيف؛ pip check داخل الصورة exit 0؛ lock مطابق للمنصة |
| TEST ledger | عدّ الاشتراكات من السجل يطابق الشروط؛ budget=0/1/3؛ rejected/invalid/missing/incomplete/hash mismatch لا يزيد العدد؛ الحارس الصريح يرفض قبل الكتابة |
| TEST ranking المباشر | رفض test criterion وtest metric وtest-only/mixed aggregates؛ validation=None يبقى UNRANKABLE. فجوة development slot موثقة منفصلة |
| Comparability | الحقول التسعة الإلزامية ترفض الاختلاف؛ فجوة النسخ الاختيارية مع None-first موثقة |
| النوافذ | مجاورة، تداخل بار واحد، تداخل، عكس المدخلات، فجوات، تكرار نافذة وتجربة؛ لا عيب نصف مفتوح مؤكد في aggregate؛ افتراض المراجع الأول صُحح بعد قراءة أن period_end هو زمن الإغلاق |
| الحساب | .1 ثم -.1 = -.01؛ benchmark=.0608؛ excess=.08 ثم -.14 => -.0712؛ mean=-.03، population stdev=.11، sign=.5، halves=.08/-.14. None Sharpe بقي None؛ hostile contexts لا تغير aggregate أو flags |
| الترتيب الطبيعي | جميع مستويات فك التعادل الخمسة ومستقل عن عكس المدخلات في القيم المختبرة؛ سياق الدقة المنخفضة يفشل كما في P5-04 |
| Suitability | succeeded/warning/partial/rejected/failed تعمل في الحالات المباشرة؛ لا إصلاح بيانات أو تخمين delisting؛ حدود النافذة/تغطيتها والتكامل مع API تفشل |
| التقارير السليمة | fresh Session/process على SQLite/PostgreSQL، restart فعلي وDocker: البايتات والhash ثابتان؛ generated_at خارج الهوية؛ تغيّر as_of يغير hash؛ ترتيب مفاتيح dict لا يغيره؛ تكرار التقرير يولّد صفًا جديدًا بنفس hash |
| القرارات | promoted/held/retired، system بلا approver، human ببيانات/دونها: PASS؛ system+approver يرفض؛ المصدر قابل لإعادة البناء في المسار السليم مع report_id اختياري |
| Append-only | ORM update/delete على المحركين، وSQL UPDATE/DELETE على الجدولين في PostgreSQL: رفض؛ FK/RESTRICT PostgreSQL واختبار rollback الأصلي PASS؛ فجوة SQLite pre-insert منفصلة |
| Read-only API/CLI | التسعة GET، pagination/IDs الغائبة أو غير الصالحة، TEST aggregate query، POST: نتائج آمنة متوقعة في الحالات المختبرة؛ HTTP حقيقي وCLI smoke داخل Docker. لا شرط auth أو approval بشري أضيف إلى العقد |
| Simulation/security | انحدارات التسجيل القديمة، /info dry_run_only، public exchange interface بلا credential/account/order methods؛ لا تسريب لكلمات مرور الاختبار في السجلات/health؛ لا إضافة شبكة/تداول/Telegram إلى Phase 5 |

## 5. العيوب القابلة لإعادة الإنتاج

لتكرار الاختبارات بأمان من جذر المستودع استخدم runner المراجع؛ ينشئ cluster/port/قاعدة مؤقتة بنفسه ويغلقها، ولا يقرأ DATABASE_URL لقاعدة مستخدم:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5_independent/run_phase5_postgres.py
.venv/Scripts/python.exe reports/evidence/phase5_independent/run_phase5_boundary.py
```

الأول ينفذ test_phase5_independent.py على SQLite وPostgreSQL، والثاني boundary_matrix. يوجد الأمر pytest الدقيق وبيئة النسخة في manifests. exit=1 لهذه المجموعات متوقع حاليًا بسبب failures أدناه؛ نجاح runner في تنظيف بيئته ليس نجاح الاختبارات. الاختبارات في [المصفوفة الأساسية](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/test_phase5_independent.py>) و[مصفوفة الحدود](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/test_phase5_boundary_matrix.py>)؛ سجل الإثبات [Phase 5 log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase5_database/phase5-independent.log>) و[Boundary log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase5_boundary_database/phase5-boundary.log>) و[Docker log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/docker-phase5-independent.log>).

### P5-01 — ميزانية TEST اختيارية عند الحفظ، وعدد الاستشارات قد يصبح قديمًا

- **Severity:** High. **العقد:** §10، §16.6، §19.1؛ فحص الميزانية من السجل قبل كل كتابة تعتمد على TEST.
- **الموضع:** [app/evaluation/report.py:273](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:273>), [app/evaluation/selection.py:555](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:555>), [app/evaluation/selection.py:619](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:619>).
- **الشواهد:** `test_test_evidence_cannot_bypass_budget_at_persistence`, `test_persisted_evidence_is_authoritative[sqlite-stale_count]`.
- **الخطوات:** أنشئ development وvalidation حقيقيين، ثم نفّذ TEST عبر evaluate_specification. تأكد أن consultation_budget.used=1. كوّن Aggregate من TEST ومرره إلى persist_report دون uses_test_evidence، أو مع True وhash غير متعلق بالأدلة. وللقرار: أنشئ Ranking صالحًا ثم مرر Candidate يحمل TEST إلى record_decision دون العلم. اختبر كذلك Candidate التقط used=0 قبل تنفيذ TEST.
- **المتوقع:** رفض الاستخدام المتجاوز قبل كتابة report/decision؛ ربط الميزانية بهوية الأدلة الحقيقية؛ إعادة قراءة العدد عند القرار.
- **الفعلي:** تنجح الكتابات دون الاستثناء المطلوب. يمكن تغيير hash المفحوص مع بقاء أدلة TEST الأصلية. القرار من Candidate قديم يخزن test_consultations=0 بينما السجل يعيد 1.
- **الإصلاح المطلوب:** استخرج أدوار الأدلة وhash من السجلات المحمّلة عند الحفظ، وافرض الحارس تلقائيًا على كل مصدر TEST. أعد قراءة عدد الاستشارات داخل معاملة القرار؛ لا تثق بعلم أو عداد يقدمه المستدعي.

### P5-02 — حفظ مقاييس وهويات ومراجع غير مثبتة من السجل

- **Severity:** High. **العقد:** §5.3، §16.2، وقاعدة trusted identity الموروثة؛ إعادة اشتقاق الأرقام من الصفوف المشار إليها.
- **الموضع:** [app/evaluation/report.py:287](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:287>), [app/evaluation/selection.py:293](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:293>), [app/evaluation/selection.py:603](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:603>), [app/evaluation/aggregate.py:181](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/aggregate.py:181>).
- **الشواهد:** `test_persisted_evidence_is_authoritative`, `test_evaluation_of_one_experiment_cannot_vouch_for_another`.
- **الخطوات:** ابدأ بأدلة محفوظة سليمة. استبدل compounded_excess_return في Aggregate بالقيمة 999 ثم احفظ التقرير بنفس IDs. جرّب override cited_experiment_ids بمعرف development بينما payload يشير إلى validation. غيّر Candidate.specification_hash مع إبقاء handles الصحيحة، أو مرر experiment من development مع evaluation الخاص بـvalidation إلى aggregate_runs ثم احفظ الناتج.
- **المتوقع:** رفض التناقض، أو إعادة الاشتقاق من السجل قبل اعتماده؛ تطابق التقييم والتجربة والمواصفة والمقاييس والمراجع.
- **الفعلي:** تُحفظ القيمة 999 مع مراجع المقاييس الأصلية، وتُقبل أعمدة citations المتناقضة مع payload، ويُحفظ hash مزيف للقرار. يقبل التقرير زوج experiment/evaluation غير متطابق. صحة report_hash هنا تثبت بايتات المحتوى فقط ولا تثبت أصل الرقم.
- **الإصلاح المطلوب:** أضف بوابة خدمة تحمل وتطابق الصفوف وتعيد حساب Aggregate/Ranking، وتحصر الحفظ في ناتجها. تحقّق من الروابط المركبة وIDs والhash والأدوار والمقاييس، ومن تطابق أعمدة الاستشهادات مع المحتوى.

### P5-03 — يمكن ترتيب development تحت اسم validation

- **Severity:** High. **العقد:** §9 و§19.7: لا fallback إلى development؛ غياب validation الصحيح يجعل المرشح UNRANKABLE.
- **الموضع:** [app/evaluation/selection.py:293](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:293>), [app/evaluation/selection.py:430](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:430>).
- **الشواهد:** `test_only_genuine_validation_can_rank`.
- **الخطوات:** خذ Aggregate أصليًا من development ومرره في الوسيط validation إلى candidate_from_hash، ثم rank_candidates.
- **المتوقع:** رفض الدليل ذي الدور المختلف أو إرجاع UNRANKABLE، حتى لو كان اسم الوسيط validation.
- **الفعلي:** ينتج مرشح مرتب بالقيمة التشخيصية للتطوير. الحارس يرفض وجود test لكنه لا يثبت أن الدليل المحدد للمعيار هو validation.
- **الإصلاح المطلوب:** طابق أدوار التقييمات المحفوظة مع validation، ولا تستنتج الدور من اسم الوسيط. حافظ على رفض TEST المباشر والمختلط الذي نجح حاليًا.

### P5-04 — ترتيب المرشحين يتغير مع Decimal context ويمكن أن يرفع Inexact

- **Severity:** High. **العقد:** §9، §16.1 و§16.13؛ ترتيب كلي حتمي مع عدم تغيير سياق المستدعي.
- **الموضع:** [app/evaluation/selection.py:463](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:463>).
- **الشواهد:** `test_rank_order_and_payload_are_context_free`, `test_ranking_does_not_trigger_callers_inexact_trap`.
- **الخطوات:** قارن .1234567891111 للhash a… مع .1234567892222 للhash b…. أعد الترتيب عند prec=6/ROUND_FLOOR ثم prec=9/ROUND_CEILING، وعند prec=6 مع Inexact trap.
- **المتوقع:** المرشح b… أولًا دائمًا، بلا تعديل flags أو إطلاق trap بسبب الحساب الداخلي.
- **الفعلي:** النفي الأحادي للـDecimal في sort key يجري خارج deterministic context، فيقرب القيم ويحوّل اختلافها إلى تعادل، فيتقدم a…؛ ومع trap يحدث decimal.Inexact.
- **الإصلاح المطلوب:** ابنِ مفاتيح المقارنة دون عمليات تعتمد على السياق، أو داخل السياق الحتمي المعتمد. اختبر كل عناصر فك التعادل مع قيم متقاربة، واحفظ flags للمستدعي.

### P5-05 — غياب النسخة في أول عنصر يخفي عدم توافق النسخ الأخرى

- **Severity:** High. **العقد:** §6 و§20.1: None ليس اختلافًا، لكن نسختين معلنتين مختلفتين يجب رفضهما، مستقلًا عن ترتيب الصفوف.
- **الموضع:** [app/evaluation/aggregate.py:510](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/aggregate.py:510>).
- **الشواهد:** `test_missing_optional_version_does_not_mask_two_different_stated_versions`.
- **الخطوات:** كوّن ثلاثة أعضاء متطابقين في المفتاح الإلزامي: الأول بلا evaluation، والثاني validator/compiler=v1، والثالث=v2. اجمعها ثم اعكس ترتيبها.
- **المتوقع:** comparability_mismatch في كل ترتيب، قبل كتابة أي تقرير.
- **الفعلي:** عندما يكون الأول None يقارن كل عنصر به فقط، فيسمح بالتجميع ويختار أول نسخة معلنة. وجود نسخة معلنة أولًا يؤدي إلى الرفض؛ نفس المجموعة لا تعطي الحكم نفسه.
- **الإصلاح المطلوب:** اجمع القيم المعلنة لكل حقل اختياري وارفض أكثر من قيمة مميزة، ثم اشتق مفتاح المجموعة بصورة مستقلة عن ترتيب المدخلات.

### P5-06 — provenance مكتمل رغم روابط شموع ناقصة أو سلسلة لا تخص التقرير

- **Severity:** High. **العقد:** §12، §16.9؛ إكمال السلسلة أو incomplete_provenance، دون تخمين روابط.
- **الموضع:** [app/tracking/provenance.py:138](<C:/Users/ABDULRAHMAN/AiBot/app/tracking/provenance.py:138>), [app/tracking/provenance.py:171](<C:/Users/ABDULRAHMAN/AiBot/app/tracking/provenance.py:171>), [app/evaluation/report.py:176](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:176>).
- **الشواهد:** `test_provenance_completeness_matches_actual_links`, `test_complete_provenance_must_cover_the_cited_aggregate`.
- **الخطوات:** اربط شموع التجربة بـCollectionRun ثم اجعل رابط شمعة واحدة NULL أو احذف شمعة من قاعدة الاختبار. اطلب resolve_provenance. وفي الحالة الأخرى مرر سلسلة development المكتملة إلى تقرير validation ذي الروابط الناقصة مع require_complete_provenance=True.
- **المتوقع:** complete=false مع السبب، ورفض التقرير الذي يطلب سلسلة كاملة لجميع أدلته.
- **الفعلي:** وجود بعض run_ids يكفي لcomplete=true رغم unlinked>0؛ وجود بعض الشموع يكفي رغم فقد أخرى. شرط التقرير يقبل أي سلسلة مكتملة دون إثبات تغطيتها للـIDs المستشهد بها.
- **الإصلاح المطلوب:** تحقق من اكتمال مجموعة الشموع التي كوّنت التجربة ومن روابط كل شمعة، وطابق السلسلة مع جميع استشهادات التقرير. لا تعتبر سلسلة صحيحة لرقم آخر إثباتًا لهذا الرقم.

### P5-07 — تصنيف suitability يخالف حدود النافذة وتغطيتها

- **Severity:** Medium. **العقد:** §8: نافذة نصف مفتوحة؛ النافذة غير المغطاة UNUSABLE؛ لا استنتاج لسبب غياب السوق.
- **الموضع:** [app/evaluation/suitability.py:145](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/suitability.py:145>), [app/evaluation/suitability.py:229](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/suitability.py:229>).
- **الشواهد:** `test_suitability_issue_at_exclusive_end_belongs_to_next_window`, `test_suitability_window_not_covered_is_unusable`.
- **الخطوات:** ضع REJECTED issue عند window_end بالضبط لبيانات سابقة سليمة. وفي حالة مستقلة اطلب نافذة 30 يومًا على بيانات لا تتجاوز ساعات مع CollectionRun ناجح.
- **المتوقع:** المشكلة عند الحد النهائي تخص النافذة التالية؛ النافذة غير المغطاة لا تُعلن USABLE.
- **الفعلي:** الاختبار <= window_end يدخل المشكلة في النافذة السابقة. اختبار candles==0 وحده يسمح بوصف نافذة 30 يومًا بأنها usable لمجرد وجود بعض الشموع.
- **الإصلاح المطلوب:** استخدم الحد النهائي الحصري، وتحقق من التغطية المطلوبة دون تصنيع شموع أو استنتاج outage/delisting. هذا ليس طلب threshold إحصائي جديدًا.

### P5-08 — API يجمع أدلة UNUSABLE ويسقط تقييمات ناقصة دون احتساب الاستبعاد

- **Severity:** High. **العقد:** §7–8 و§16.4؛ كل عنصر مطابق يدخل الحساب أو يظهر مستبعدًا بسبب ومعرف.
- **الموضع:** [app/api/routes/research.py:283](<C:/Users/ABDULRAHMAN/AiBot/app/api/routes/research.py:283>), [app/api/routes/research.py:298](<C:/Users/ABDULRAHMAN/AiBot/app/api/routes/research.py:298>), [app/evaluation/aggregate.py:304](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/aggregate.py:304>).
- **الشواهد:** `test_api_does_not_silently_drop_invalid_evaluation_without_experiment`, `test_api_unusable_data_is_an_accounted_exclusion`, `test_exclusions_cannot_omit_source_id_accounting`.
- **الخطوات:** أضف تقييم validation من نوع INVALID_DATA بلا experiment بجوار تقييم صالح ثم GET /research/aggregates. وبحالة مستقلة أضف CollectionRun FAILED لنفس السلسلة. جرّب أيضًا حذف IDs من exclusion مع إبقاء count=1.
- **المتوقع:** التقييم الناقص محسوب في الاستبعاد، وUNUSABLE مستبعد أو التجميع مرفوض، ولا يمكن حذف نسب الاستبعاد.
- **الفعلي:** API يعيد candidate_count=1 بدل 2، ويعيد included_count=1 رغم FAILED collection. مُنشئ Aggregate يتحقق من المجاميع العددية فقط ويقبل exclusion بلا IDs.
- **الإصلاح المطلوب:** احمل كامل مجموعة التقييمات قبل التصفية، وصنّف suitability ثم مرر الاستبعادات. أضف سببًا محددًا للأدلة الغائبة وثبّت تكامل العدد والأسباب وIDs في constructor/persistence.

### P5-09 — حدود الترميز canonical لا تفرض UTC أو منع float عند الحفظ

- **Severity:** Medium. **العقد:** §11 و§16.1؛ RFC3339 UTC +00:00، Decimal نصي، no float.
- **الموضع:** [app/evaluation/report.py:81](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:81>), [app/evaluation/report.py:220](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:220>), [app/evaluation/report.py:288](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:288>).
- **الشواهد:** `test_canonical_report_timezone_and_null`, `test_mutated_report_payload_cannot_persist_float`.
- **الخطوات:** ابنِ التقرير للّحظة نفسها مرة UTC ومرة +03:00. وفي تقرير سليم غيّر قيمة رقمية داخل body إلى float 0.25 ثم persist_report.
- **المتوقع:** تطبيع التوقيت إلى UTC وإنتاج هوية واحدة؛ رفض float في بوابة الحفظ.
- **الفعلي:** isoformat يحافظ على +03:00 فينتج hash مختلفًا. ReportPayload.body قابل للتعديل، وjson.dumps لا يستدعي default للـfloat المحدود، فيُحفظ دون رفض.
- **الإصلاح المطلوب:** طبّع جميع الأزمنة التعاقدية إلى UTC، وأعد التحقق العميق من نوع القيم في نقطة الحفظ/canonical_json، مع حماية نسخة المحتوى من التغيير بعد التحقق.

### P5-10 — تقرير الترتيب يمكن أن يستشهد بمستقبل as_of

- **Severity:** High. **العقد:** §11 و§15: منع as-of/data-revision leakage.
- **الموضع:** [app/evaluation/report.py:161](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:161>), [app/evaluation/selection.py:430](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:430>).
- **الشواهد:** `test_ranking_report_cannot_claim_as_of_before_its_evidence`.
- **الخطوات:** كوّن Ranking من validation محفوظ، لكن عيّن as_of قبل بداية النافذة بيوم. مرره إلى build_payload(kind=selection_ranking, ranking=...) ثم persist_report دون قائمة aggregates منفصلة.
- **المتوقع:** as_of_precedes_evidence قبل الكتابة.
- **الفعلي:** نجاح الحفظ؛ حساب latest يفحص aggregates فقط ولا يفحص نوافذ ranking.
- **الإصلاح المطلوب:** اجمع حدود الأدلة من جميع أقسام التقرير والمرشحين، وافرض as_of بعد آخر دليل في بوابة الترتيب والحفظ.

### P5-11 — غياب pre-insert check للمراجع المركبة على SQLite

- **Severity:** High. **العقد:** §16.17: FK في PostgreSQL وpre-insert check على المحركين.
- **الموضع:** [app/evaluation/selection.py:603](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:603>), [app/database/models.py:1056](<C:/Users/ABDULRAHMAN/AiBot/app/database/models.py:1056>).
- **الشواهد:** `test_nonexistent_composite_reference_is_rejected_by_service_on_each_engine`.
- **الخطوات:** من Candidate صالح غيّر hypothesis_version أو specification_version إلى 999 ثم record_decision على SQLite بالإعداد الافتراضي المعتمد؛ أعد الاختبار على PostgreSQL.
- **المتوقع:** رفض الإصدار غير الموجود على كلا المحركين قبل اعتماد القرار.
- **الفعلي:** SQLite يحفظ القرار اليتيم؛ PostgreSQL يرفضه بالـFK كما ينبغي. لا يوجد فحص وجود مكافئ في record_decision.
- **الإصلاح المطلوب:** تحقق من مراجع الإصدارات والعلاقة والhash من الصفوف قبل الإدراج على كل المحركات، مع إبقاء قيود PostgreSQL وRESTRICT.

## 6. البنية والترحيل وإعادة التشغيل

الأوامر الفعلية لا تعتمد على قاعدة سابقة:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5_independent/run_regressions.py
.venv/Scripts/python.exe reports/evidence/phase5_independent/run_phase5_restart.py
.venv/Scripts/python.exe reports/evidence/phase5_independent/run_sqlite_process.py
.venv/Scripts/python.exe reports/evidence/phase5_independent/run_docker_acceptance.py
```

داخل snapshot استخدمت الأوامر الآتية؛ المسارات الكاملة وexit لكل استدعاء في commands.json:

```text
python -m pytest --junitxml=../evidence/phase5_independent/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase5_independent/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase5_independent/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase5_independent/network.xml
python -m ruff check .
python -m pip check
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
docker build --no-cache --progress=plain -t <recorded-image> .
docker compose --project-name <isolated-project> --file <snapshot/docker-compose.yml> up -d --build --wait --wait-timeout 180
```

تم بناء `atlas-qa-p2-7ea5dc2d:2b342d7` نظيفًا في المحاولة الأولى؛ سجل [clean build](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/infrastructure_attempt_01/docker-build.log>) و[ربط الصورة بالالتزام](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/clean-build-image.json>). أُعيد استخدام تلك الصورة نفسها للفحوص التكميلية بعد تصحيح تجهيز QA، وCompose أخذ المصدر نفسه دون تعديل. ليست إعادة استخدام نتيجة اختبار مطوّر. تحقق lock/Linux markers، pip check، non-root atlas، صحة API/PostgreSQL، الترحيلات، collector signed zero وPhase 3 replay وPhase 4 lifecycle، ثم Phase 5 suites/CLI وTCP/provenance/report/decision. تفاصيل exit الحقيقية في [Docker gates](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/docker-acceptance.json>)؛ سجل pytest exit=1 لا يوصف بأنه PASS.

اختبار الترحيل المستقل زرع بيانات Phases 2–4 عند d28f2cabc5e3، وقارن جميع قيم الصفوف قبل وبعد ترقية Phase 5 والتراجع لPhase 4 وإعادة الترقية. حقن تصادم جدول في قاعدة مؤقتة أدى إلى `alembic upgrade head` exit=1 مقصود، وأثبت غياب الجدول الجزئي وبقاء revision السابقة والصفوف كما هي، ثم نجحت الترقية النظيفة واستعادة triggers. أما `downgrade base` المدمر فاقتصر على قواعد فارغة/مؤقتة؛ لم يُدّع بقاء البيانات عند حذف مخططها كاملًا.

نجح إعادة اشتقاق payload وranking وprovenance من السجلات بعد PostgreSQL restart فعلي وبعد restart لـapi/postgres في Compose. ليست المقارنة مجرد إعادة قراءة report_hash المخزّن. الأدلة: [migration survival/atomicity](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase5_restart_database/phase5-migration-survival.log>)، [PG restart/reconstruction](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase5_restart_database/phase5-reconstruct-after-restart.log>)، [SQLite fresh process](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase5-sqlite-fresh-process.log>)، [Docker restart/reconstruction](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/docker-phase5-restart-reconstruction.log>)، [HTTP SQLite](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/phase5-sqlite-http.log>)، [HTTP Docker/PostgreSQL](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_independent/docker-phase5-http.log>).

أغلق runner جميع clusters الخاصة به وأزال حاويات/volumes Compose الخاصة بالمراجعة، وأزيل .env المؤقت. التحقق النهائي يوثق ذلك. لا تعديل إعدادات repository أو credentials للمستخدم ولا push ولا merge.

## 7. القيود والمخاطر المتبقية

- هذه اختبارات حتمية وبيانات اصطناعية صغيرة، مع فحص شبكة عامة منفصل؛ لا تثبت أداء السوق أو الربحية أو سعة تشغيل إنتاجية، وهذه ليست متطلبات قبول جديدة.
- لم تُجرَ مراجعة exhaustive لكل نص حر يمكن أن يخزنه شخص يدويًا داخل JSON. نتائج تسريب الأسرار تخص عقود التسجيل والأسطح والبيانات الاصطناعية المختبرة. public exchange wrapper ليس sandbox لمن يستدعي مكتبة ccxt الداخلية خارج الواجهة المدعومة.
- عدم تحقق هوية الأدلة يحد من معنى التقرير حتى عندما يجتاز checksum وappend-only: منع التعديل بعد الحفظ لا يثبت صحة الإدخال الأول.
- الإخفاقات الحالية لا تعيد فتح إصلاحات Phases 1–4 التي نجحت، ولا تضيف متطلبات ربح أو بوابة موافقة بشرية أو authentication أو Phase 6.
- لم يُطلب تشغيل GitHub Actions في هذا الطلب؛ لا يوجد ادعاء CI PASS. التحقق هنا تنفيذ مستقل محلي وحاويات حقيقية.
- لم تُرسل رسالة Telegram ولم يُشغّل delivery/scheduler؛ هذه مرحلة 6 مستبعدة من نطاق الطلب الحالي.

## 8. إجراءات Claude المطلوبة وقرار الإصدار

1. أصلح P5-01 وP5-02 وP5-03 وP5-11 في حد الخدمة قبل الكتابة: الأدلة والهويات والأدوار والميزانية والمراجع تُشتق من الصفوف المعتمدة.
2. أصلح سياق Decimal والترتيب وas_of والترميز (P5-04/P5-09/P5-10)، وأعد الاختبارات بالقيم المتقاربة وtraps وبأدلة تأتي من ranking فقط.
3. أصلح تجميع النسخ الاختيارية، اكتمال provenance، وحدود suitability، واحتساب الاستبعادات وتكامل API (P5-05…P5-08).
4. أعد المصفوفتين المستقلتين كما هما على SQLite/PostgreSQL وفي الصورة النظيفة، ثم كامل الانحدار. احتفظ بالإخفاقات التشخيصية القديمة في العد الخام ولا تخفها بتعديل الاختبارات.

**القرار النهائي: FAIL.** بوابات البنية قابلة للتنفيذ وقد تحققت، لكن معايير mandatory مثبتة الإخفاق في صحة الاختيار وسلامة الأدلة وحتمية الترتيب. لا أوصي بالقبول الرسمي لـPhase 5 أو بدء Phase 6 قبل المعالجة ومراجعة مستقلة لاحقة. لم أعدل تنفيذ Claude أو أدمج أي فرع.
