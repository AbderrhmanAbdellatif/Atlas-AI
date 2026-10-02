# Atlas AI — Phase 5 Final Independent Acceptance

## 1. القرار التنفيذي

**FAIL — لا أوصي بالقبول الرسمي لـPhase 5 بعد.** ثبت إصلاح **P5D-01 وP5D-02 بصيغته الأصلية وP5D-03**، وإصلاح cache إصدار التشغيل. جميع اختبارات union-contract السابقة الـ35 نجحت دون تعديل. بقي نقص واحد إلزامي **P5E-01**: تقرير ranking-only لا يستشهد بـcollection runs المعروفة المرتبطة بشموع مصادره. بذلك لا يحقق شرط القوائم الخمس الكامل في طلب القبول، رغم إصلاح config hashes وdataset fingerprints.

**العد الخام: PASS 2755 / FAIL 6 / SKIP 9 / BLOCKED 0 داخل JUnit المكتمل.** نُفّذت **2761** حالة، والإجمالي مع SKIP هو **2770**. توجد بشكل منفصل **20 بوابات BLOCKED متبقية**. هذه أعداد تنفيذات، وتشمل تكرار المحرك/المنصة؛ لا تعني عدد أسماء اختبارات فريدة. لا تُحتسب الأعمال المقطوعة أو غير المنفذة PASS.

الإخفاقات موزعة إلى **2** تنفيذات للعيب الإلزامي، **2** إخفاقات لافتراض غير صحيح في أداة رصد جديدة، و**2** تشخيصات تاريخية غير مانعة. لم تحوّل أي FAIL إلى PASS، ولم يعدّل أو يضعف أي اختبار بعد تشغيله. لم يثبت تجاوز TEST budget أو as_of، ولا مسار تداول حقيقي.

جُمعت الأدلة في `2026-09-22T19:11:57.030123+00:00`. الأعداد: [test-results.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/test-results.json>)؛ الإخفاقات: [failed-tests.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/failed-tests.json>)؛ الأوامر ورموزها: [executed-commands.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/executed-commands.json>). التقرير السابق محفوظ: [previous-report.md](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/previous-report.md>) و[previous-report.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/previous-report.json>).

## 2. النسخة والبيئة وسلامة المصدر

| البند | النتيجة |
|---|---|
| HEAD المختبر | `fb895565e75b49c282391ed05257b455f79eb7dd` |
| implementation | `c44b7a187afcb6eab7b9db8f5aa343b7d53fd632` |
| HEAD السابق | `90c7157c9b3299ca61af6dc1f1969284796f28b4` |
| implementation السابق | `38637cf1cda289316901b1804afa3ee9f92d535d` |
| الفرع | `fix/phase1-qa-remediation` |
| الشجرة عند أول فحص | نظيفة؛ سجل initial-git-status المحفوظ أثناء التحضير يظهر ملف المراجع الجديد فقط |
| التغيير بعد implementation | docs/QA_HANDOFF.md فقط |
| app/tests/scripts/migrations/dependencies/Docker/runtime/CI بعد implementation | لا اختلاف |
| التغيير التنفيذي منذ الجولة السابقة | report.py وtrusted.py فقط؛ لا تغيير في اختبارات المشروع أو scripts أو migrations أو dependencies |
| مصدر التنفيذ | snapshot مجمد من git archive؛ 149 ملفًا تحقق توقيعه |
| اختبارات QA السابقة | 32 ملفًا مطابقًا للبايتات المختومة؛ نُفّذت كلها على المضيف |
| المراجعة | تقرير وأدلة وsnapshot فقط؛ لا تعديل للتنفيذ أو اختبارات سابقة، ولا push/merge/Phase 6 |

البيئة الفعلية محفوظة في [environment.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/environment.json>)؛ المضيف Python 3.11.9/PostgreSQL 16.10، والصورة Python 3.12 مع PostgreSQL 16 وفق سجلات إصدارها الحالية. لا قاعدة مستخدم أو إنتاج.

الإثبات: [version-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/version-verification.json>)، [implementation.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/implementation.diff>)، [later-commit.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/later-commit.diff>)، [original-tests-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/original-tests-verification.json>)، [suite-coverage-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/suite-coverage-verification.json>)، [image-source-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/image-source-verification.json>)، [final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/final-verification.json>)، [final-git-status.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/final-git-status.log>).

## 3. حالة العيوب السابقة والانحدار

| البند | النتيجة | الإثبات العملي |
|---|---|---|
| P5D-01 | PASS | التقييم المكتشف عكسيًا يظهر في body والأعمدة والاتحاد النهائي بعد commit وfresh Session، مع/دون chain |
| P5D-02 الأصلي | PASS | ranking-only يستمد config_hash وdataset_fingerprint من مصادره دون aggregates صورية؛ اكتمال collection runs ما زال FAIL/P5E-01 |
| P5D-03 | PASS | كل قائمة من الخمس، منفردة، اختبرت original/reverse/rotation/duplicates، بثلاث قيم فعلية مختلفة لكل قائمة؛ نفس body/hash |
| membership | PASS | إضافة قيمة غير مدعومة لكل واحدة من القوائم الخمس ترفض بـcitations_disagree مع صفر تقارير |
| P5C-01 | PASS | mixed/provenance-only مع validation وTEST الكاملتين يحفظان الاتحاد ضمن الميزانية؛ fresh Session وverify_report ناجحان |
| P5B-01 | PASS | exact experiment window فقط؛ narrower/wider/shifted ترفض؛ الاستعلام المستقل ما زال حر النافذة |
| P5B-02 | PASS | TEST evidence من provenance أو reverse discovery يبقى في budget/as_of؛ لا إسقاط للصفوف لتسهيل القبول |
| P5B-03 | PASS | strict typed JSON يحمي counters؛ bool لا يستبدل int، Decimal نص canonical وnull محفوظ، ولا float في body canonical |
| P5A-01 | PASS | اكتشاف TEST في decision development slot حتى مع حذف evaluation handle |
| P5A-02 | PASS | candidate لا يرتب metrics مواصفة أخرى تحت هويته |
| P5A-03 | PASS | candidate stripped/replaced لا يرث أدلة القرار من مطابقة hash فقط |
| P5A-04 | PASS للانحدار السابق | إعادة بناء metrics/suitability/provenance/comparability/citations؛ النقص الجديد في run IDs موضح مستقلًا |
| P5A-05 | PASS | استبعاد suitability يلتزم بالنافذة نصف المفتوحة، دون إضافة شمعة إلى end |
| P5A-06 | PASS على المضيف | برامج smoke الثلاثة على قاعدة جديدة، بالتسلسل، دون QA seeds بينها |
| ordering | PASS | aggregates/suitability/provenance reversal وduplicate chains لا تغير الهوية؛ ranking.ranked لم يعاد ترتيبه |
| trusted code_version | PASS | A: Git/None، B: تعيين stamp، C: استبداله، D: حذفه؛ cache Phase 3 لا يسمم fallback |

المصفوفة السابقة union-contract: **35 PASS / 0 FAIL / 0 SKIP**؛ final-contract: **52 PASS / 0 FAIL / 0 SKIP**. فحوص العقد الموسعة: [test_phase5_frozen_scope.py](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/test_phase5_frozen_scope.py>)، [frozen-scope.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/frozen-scope.xml>)، [frozen_scope_database/frozen-scope.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/frozen_scope_database/frozen-scope.log>). نتائج الحاوية تفصل أدناه ولا تستنتج من المضيف.

## 4. P5E-01 — ranking-only يسقط collection_run_ids المتاحة

**الشدة Medium. الحالة FAIL.** الموضع: [app/evaluation/trusted.py:1700](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1700>)، مع حلقة citations في `build_payload` التي تستخرج run IDs من suitability/provenance فقط. يرتبط مباشرة بطلب القبول §5: اكتمال القوائم الخمس لتقرير ranking-only وcollection_run_ids حيث تكون متاحة، وبمبدأ الاتحاد الكامل في docs/phase-5.md §27.1.

خطوات الإعادة باستخدام قواعد مؤقتة وبيانات مصطنعة:

1. إنشاء experiment وevaluation validation عبر الخدمة المدعومة، وإنشاء CollectionRun وربط شموع فترة التجربة به.
2. التحقق بأن `resolve_provenance(evaluation_id=...)` يعطي سلسلة كاملة؛ أي أن run ليس مجهولًا أو معلومة خارجية ناقصة.
3. إنشاء candidate وranking ثم `ReportKind.SELECTION_RANKING` من ranking فقط، دون إضافة aggregate أو provenance section.
4. حفظ التقرير وcommit ثم فتح Session جديدة.
5. experiment_ids/evaluation_ids/config_hashes/dataset_fingerprints صحيحة، وhash/verify_report وتطابق الأعمدة ناجحة؛ لكن **collection_run_ids == []** بدل معرف CollectionRun المرتبط فعليًا بالشموع.

الاختبار: `test_ranking_only_complete_five_lists_from_persisted_rows[*-collection_run_ids]`. الدليل `RANKING_FIVE` يسجل expected/actual بعد القراءة الجديدة؛ فشل على SQLite وPostgreSQL. نتيجة الملف الموسع داخل Docker: **BLOCKED — لا JUnit مكتمل**. فهرس كل إخفاق يحدد المنصة بدقة.

السبب: الإصلاح أضاف config/dataset من `evidence.experiments`، لكنه يكتفي بترتيب مجموعة run IDs التي أعادها builder. لا يستخرج روابط candle → collection run للمصادر عند غياب الأقسام المساعدة. **الأثر نقص lineage في الاستشهادات العليا؛ لم يثبت تغيير metrics أو ميزانية TEST، ولم يثبت فقدان السجلات الأصلية.** نجاح hash يثبت اتساق bytes المحفوظة ولا يثبت اكتمال المصادر.

الإصلاح المطلوب: اشتقاق run IDs المتاحة من روابط المصادر الموثوقة داخل حدود التجارب، ثم ضمها إلى citation block النهائي. لا تضف aggregates صورية، ولا تختلق معرفات عندما تكون الروابط غير متاحة. أعد هذا الاختبار على المحركين وفي الصورة.

## 5. التحليل العدائي لـ§27.2 — نطاق provenance

العقد الجديد يطلب من السلاسل شرح **مصادر أقسام التقرير**، ولا يطلب منها شرح كل تقييم أضافه الاكتشاف العكسي لاحقًا. اختُبر هذا النص نفسه، ولم يُفرض شرط أشد باسم المراجع.

| سؤال القبول | الإجابة التجريبية |
|---|---|
| هل يمكن أن يظهر evaluation في final citations دون chain تشرح ذلك evaluation؟ | نعم؛ تقرير aggregate للتجربة A وسلسلة subject=A يكتشف تقييم A2. chain.complete=True يخص A فقط، وليس اكتمال provenance لكل final union. هذا متوافق مع §27.2. |
| هل يؤثر ذلك التقييم في budget/as_of خارج coverage scope؟ | نعم؛ تقييم TEST يبقى في ledger والأدوار والاستشهادات. عند حد الميزانية يرفض الحفظ. صف اختبار مصطنع period_end لاحقًا يرفع latest ويمنع as_of المبكر مع صفر rows. |
| هل يمكن إلحاق مواصفة/نسخة مختلفة دون chain مقابلة؟ | نعم في تجربة إدخال صف evaluation غير متسق مباشرةً في قاعدة QA، مع specification/version موجودة فعلًا لكن experiment_id يشير إلى A. ظهر في union/hash-set/citations، ولم يعد coverage ملزمًا بسلسلة له. هذا فحص تحمل بيانات محفوظة مصطنعة؛ لم يُثبت أن خدمة Phase 4 أو واجهة مدعومة يمكنها إنتاج هذه العلاقة الخاطئة. |
| هل يمكن حذف evaluation عمدًا من provenance؟ | نعم إذا لم يسمه aggregate/ranking؛ يضاف لاحقًا ولا يهرب من الحراس. إذا سماه القسم صراحةً ثم قدم caller سلسلة experiment-only، يُرفض التقرير بـIncompleteProvenanceError. |
| هل يميز التقرير النوعين بوضوح؟ | لا يوجد حقل persisted باسم provenance_scope/discovery_origin. يمكن اشتقاق الفرق من accounting داخل aggregates/ranking وchain.subject مقابل final citations. التمييز ضمني ويحتاج معرفة العقد؛ لم يُفسّر complete الخاص بالسلسلة كضمان global. |

اختبارات: `test_section_scope_is_distinct_from_reverse_discovered_guard_evidence`، `test_reverse_discovered_test_row_with_later_end_still_binds_guards`، `test_explicit_evaluation_subject_cannot_omit_its_chain`، و`test_directly_inserted_foreign_row_is_visible_in_final_accounting`، على المحركين. شواهد `COVERAGE_SCOPE` و`FOREIGN_DATABASE_ROW` في [frozen_scope_database/frozen-scope.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/frozen_scope_database/frozen-scope.log>)، مع 23 شاهدًا منظمًا في [scope-and-freeze-observations.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/scope-and-freeze-observations.json>).

**لم تثبت هذه الحالات تناقضًا جديدًا مع اكتمال provenance كما يعرّفه §27.2.** قبول صف علاقة مصطنع أُدخل مباشرة يحدد حد الثقة في الصفوف المحفوظة؛ لا يُقدّم كمسار تزوير متاح للطالب عبر الواجهات المدعومة. فحوص ownership للمسار المدعوم ما زالت ناجحة. عرض نطاق التغطية صراحةً يمكن أن يحسن وضوح التقرير، لكنه ليس شرط إصدار إضافيًا في هذه المراجعة.

## 6. تدقيق توقيت freeze وcode_version

المواضع: [app/evaluation/trusted.py:1053](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1053>) لالتقاط coverage scope، [app/evaluation/trusted.py:1070](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1070>) للاتحاد النهائي، و[app/evaluation/trusted.py:1082](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1082>) لأخذ citation block من body النهائي؛ الكتابة في [app/evaluation/report.py:622](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:622>). snapshot المبكر الوحيد هو **نطاق coverage**، ولا يستخدم لملء الأعمدة أو body أو budget أو hash.

الرصد الصحيح أثبت: كل استدعاءات discovery تسبق بناء body، ثم budget يرى نفس الأدوار والمواصفات، ثم الأعمدة وhash من body النهائي؛ fresh Session وverify_report ناجحان. `TrustedReport.citations` نسخة من **قيم** citation block وليست نفس مرجع Python، خلاف التعبير الحرفي «same object» في التوثيق؛ لم يثبت اختلاف في القيمة أو مسار تبديل لاحق قبل الكتابة.

تفصيل تشخيص الرصد: الملف الجديد الأول افترض تسلسلًا بثلاثة أحداث فقط. فعليًا `provenance_sources` يستدعي discovery ثم يستدعيه `reconstruct_report` مرة أخرى، وكلاهما قبل freeze. لذلك فشل assertion عدد الأحداث، بعد أن نجح الحفظ وتطابق الأعمدة وverify_report. **بقي الاختبار دون تعديل وFAIL في العد الخام.** أضيف رصد مستقل للخاصية المطلوبة نفسها، مع وبدون chain: **4 PASS / 0 FAIL / 0 SKIP**. الدليل [test_phase5_freeze_trace.py](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/test_phase5_freeze_trace.py>) و[freeze_trace_database/freeze-trace.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/freeze_trace_database/freeze-trace.log>) و[freeze-test-design.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/freeze-test-design.json>).

إصدار التشغيل: [app/evaluation/report.py:96](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:96>) يستخدم cache مخصصًا لنتيجة Git فقط، و[app/evaluation/report.py:118](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:118>) يقرأ البيئة كل مرة. الاختبار سمّم Phase 3 memo بقيمة synthetic قديمة ثم نفذ A/B/C/D في العملية نفسها؛ لم تنتقل القيمة القديمة إلى report resolver. اختبارات spoofing في builder/body/keyword بقيت ناجحة، والـhash حتمي. cache Git يفترض checkout ثابتًا أثناء حياة العملية؛ لم يُفرض hot reload للمستودع.

تدقيق الحقول ومساري الكتابة: **37 عمودًا** مصنفًا في [trusted-boundary-audit.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/trusted-boundary-audit.json>)؛ [production-write-search.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/production-write-search.log>). metrics/ranking/suitability/provenance/roles/specification/counters من reconstruction والصفوف؛ filters/kind/as_of وبيانات فعل القرار ضمن metadata الموثقة وقيودها. لم يثبت caller-evidence ثالث غير مصنف؛ P5E-01 اشتقاق ناقص من المصدر الموثوق.

## 7. الأوامر والاختبارات الفعلية

مجلد pytest: `C:/Users/ABDULRAHMAN/AiBot/reports/phase5_frozen_acceptance_snapshot`. المفسر: `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe`. جميع argv الفعلية، cwd، رموز الخروج وملفات السجل محفوظة في [executed-commands.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/executed-commands.json>).

```powershell
& .venv/Scripts/python.exe reports/evidence/phase5_frozen_acceptance/run_regressions.py
& .venv/Scripts/python.exe reports/evidence/phase5_frozen_acceptance/run_frozen_scope.py
& .venv/Scripts/python.exe reports/evidence/phase5_frozen_acceptance/run_freeze_trace.py
& .venv/Scripts/python.exe reports/evidence/phase5_frozen_acceptance/run_docker_final.py
```

الـwrappers تحفظ أوامر pytest الأصلية وبيئة قواعدها المؤقتة؛ wrapper exit 0 لا يحول pytest exit 1 إلى PASS. شُغّل `python -m pytest` للمشروع، `pytest -m integration -rs` مع PostgreSQL، جميع ملفات QA القديمة، `python -m ruff check .`، `python -m pip check`، و`pytest -m network -rs` منفصلًا مع ATLAS_ALLOW_NETWORK_TESTS=1. expected لكل قبول وظيفي هو اجتياز assertions؛ exceptions المتوقعة مُختبرة داخل pytest. التشخيصات القديمة والجديدة موضحة ولا تحذف من العد.

| JUnit suite | PASS | FAIL | SKIP | المنفذ | الدليل |
|---|---:|---:|---:|---:|---|
| boundaries.xml | 12 | 1 | 0 | 13 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/boundaries.xml>) |
| corrected-review.xml | 70 | 0 | 0 | 70 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/corrected-review.xml>) |
| decimal-stored.xml | 2 | 0 | 0 | 2 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/decimal-stored.xml>) |
| decimal-zero.xml | 4 | 0 | 0 | 4 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/decimal-zero.xml>) |
| determinism.xml | 95 | 0 | 0 | 95 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/determinism.xml>) |
| final-contract.xml | 52 | 0 | 0 | 52 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/final-contract.xml>) |
| final-matrix.xml | 46 | 0 | 0 | 46 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/final-matrix.xml>) |
| freeze-trace.xml | 4 | 0 | 0 | 4 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/freeze-trace.xml>) |
| frozen-scope.xml | 75 | 4 | 0 | 79 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/frozen-scope.xml>) |
| hypothesis-trust.xml | 68 | 0 | 0 | 68 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/hypothesis-trust.xml>) |
| independent.xml | 73 | 1 | 0 | 74 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/independent.xml>) |
| live-http.xml | 5 | 0 | 0 | 5 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/live-http.xml>) |
| lossless.xml | 62 | 0 | 0 | 62 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/lossless.xml>) |
| migration-backfill.xml | 2 | 0 | 0 | 2 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/migration-backfill.xml>) |
| network.xml | 7 | 0 | 0 | 7 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/network.xml>) |
| phase2-review.xml | 42 | 0 | 3 | 42 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/phase2-review.xml>) |
| phase3-collection.xml | 10 | 0 | 0 | 10 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/phase3-collection.xml>) |
| phase3-followup.xml | 7 | 0 | 0 | 7 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/phase3-followup.xml>) |
| phase3-review.xml | 56 | 0 | 2 | 56 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/phase3-review.xml>) |
| phase4-followup.xml | 15 | 0 | 0 | 15 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/phase4-followup.xml>) |
| phase4-review.xml | 170 | 0 | 0 | 170 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/phase4-review.xml>) |
| phase5-boundary.xml | 34 | 0 | 4 | 34 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/phase5-boundary.xml>) |
| phase5-independent.xml | 174 | 0 | 0 | 174 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/phase5-independent.xml>) |
| postgres-executed.xml | 108 | 0 | 0 | 108 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/postgres-executed.xml>) |
| project.xml | 1258 | 0 | 0 | 1258 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/project.xml>) |
| reconstruction-boundary.xml | 38 | 0 | 0 | 38 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/reconstruction-boundary.xml>) |
| remediation.xml | 75 | 0 | 0 | 75 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/remediation.xml>) |
| soft-spots.xml | 60 | 0 | 0 | 60 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/soft-spots.xml>) |
| trusted-edges.xml | 46 | 0 | 0 | 46 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/trusted-edges.xml>) |
| typed-claims.xml | 10 | 0 | 0 | 10 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/typed-claims.xml>) |
| union-contract.xml | 35 | 0 | 0 | 35 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/union-contract.xml>) |
| version-startup.xml | 6 | 0 | 0 | 6 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/version-startup.xml>) |
| zero-acceptance.xml | 34 | 0 | 0 | 34 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/zero-acceptance.xml>) |

Project: **1258 PASS / 0 FAIL / 0 SKIP**؛ PostgreSQL integration: **108 PASS / 0 FAIL / 0 SKIP**؛ network: **7 PASS / 0 FAIL / 0 SKIP**. Ruff وpip check على المضيف exit 0. ملفات suites القديمة بقيت مطابقة للبصمات، والملفان الجديدان لم يتغيرا بعد أول تشغيل؛ [new-test-design.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/new-test-design.json>) و[freeze-test-design.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/freeze-test-design.json>).

## 8. PostgreSQL والترحيلات وsmoke/restart

استُخدمت بنية disposable فقط. أوامر كل cluster: `alembic upgrade head` ثم `alembic check` ثم `alembic downgrade base` ثم `alembic upgrade head`. اختبارات append-only triggers وFK/RESTRICT وrollback وreconstruction للقرار والتقرير والمصادر الجديدة بقيت في المصفوفات المنفذة. `ATLAS_PG_ALLOW_RESTART=1` فَعّل اختبار restart المشروع؛ لا PASS لاستدعاء متجاوز.

على قاعدة جديدة مخصصة شُغّلت البرامج `backtest_smoke.py` ثم `research_smoke.py` ثم `evaluation_smoke.py` بالتسلسل، دون QA seeding بينها؛ كلها exit 0. الأدلة: [version_startup_database/postgres-disposable.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/version_startup_database/postgres-disposable.json>)، [version_startup_database/fresh-backtest-smoke.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/version_startup_database/fresh-backtest-smoke.log>)، [version_startup_database/fresh-research-smoke.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/version_startup_database/fresh-research-smoke.log>)، [version_startup_database/fresh-evaluation-smoke.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/version_startup_database/fresh-evaluation-smoke.log>).

جرى تحقق fresh Session/process ثم إعادة تشغيل الخادم ومقارنة bytes/hash والقرار المحفوظ. التحقق الختامي يثبت إيقاف **29 clusters** أصلية وحذف موارد Compose الخاصة بالمراجع؛ [final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/final-verification.json>). نجاح البنية لا يلغي P5E-01 الذي أعيد على PostgreSQL نفسه.

## 9. Docker

البناء النظيف `--no-cache` موثق في manifests، مع فحص SHA-256 لمصدر الصورة قبل الاختبارات، وpip check وفحص dependencies/lock وnon-root. Compose يستخدم الصورة التي بناها المراجع، ثم health/readiness وmigration up/check/down/up و`/info` simulation-only. لا تُستخدم نتائج Claude كإثبات.

حالة reduced Phase 5: **BLOCKED**. لم تكتمل المصفوفات بسبب حماية ذاكرة المضيف؛ لا يُنسب العيب الجديد إلى Docker دون تنفيذ اختباراته هناك. العيب مثبت على SQLite وPostgreSQL الأصليين. union-contract القديمة داخل الصورة: **BLOCKED — لا JUnit مكتمل**؛ final-contract: **BLOCKED — لا JUnit مكتمل**؛ الموسعة: **BLOCKED — لا JUnit مكتمل**.

حالة historical Docker الخام: **BLOCKED**؛ **BLOCKED — لا JUnit مكتمل**. نطاقها 11 ملفًا من الحزمة التاريخية Phase 2–4، مسجلة في argv، وجميع الملفات المستقلة الـ32 نُفّذت على المضيف. إخفاق raw Decimal التاريخي لا يعاد اعتباره عيب Phase 5. لو قُطعت محاولة بضغط الذاكرة، تُسجل BLOCKED ولا يُحتسب تقدمها الجزئي PASS؛ بقيت حماية المضيف مفعلة. عدد أحداث BLOCKED عبر المحاولات: **2**؛ البوابات المتبقية: **20**.

التعذر الفعلي: بدأت المحاولة الأولى عند 1119.1 MiB متاحة، ثم أوقفت الحماية مصفوفة Phase 5 الأصلية بخروج 137 عند 337.3 MiB بعد ثلاث عينات تحت 384 MiB. لا JUnit مكتمل لها؛ لم تحتسب النقاط المطبوعة PASS. أُزيلت موارد Compose. عند محاولة استخدام الصورة النظيفة نفسها مجددًا كانت الذاكرة 1485 MiB، أقل من هامش إعادة المحاولة 1536 MiB؛ فتوقفت قبل تشغيل أي حاوية جديدة. هذا هامش تشغيلي للمراجع بعد الانقطاع، وليس متطلب RAM جديدًا للمنتج. لم تُضعف حماية الإيقاف الأصلية ولم توقف برامج المستخدم. قراءة الموارد بعد التنظيف محفوظة في [resource-after-cleanup.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/resource-after-cleanup.json>).

الأدلة: [docker_reduced/docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/docker_reduced/docker-acceptance.json>), [docker_retry/docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/docker_retry/docker-acceptance.json>)، [image-source-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/image-source-verification.json>)، [dependency-lock-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/dependency-lock-verification.json>).

| البوابة | الحالة | exit |
|---|---|---:|
| docker-build | PASS | 0 |
| frozen-source-before-tests | PASS | — |
| docker-pip-check | PASS | 0 |
| compose-up | PASS | 0 |
| container-health | PASS | — |
| docker-health-and-simulation | PASS | — |
| docker-migrate-upgrade | PASS | 0 |
| docker-migrate-check | PASS | 0 |
| docker-migrate-downgrade | PASS | 0 |
| docker-migrate-upgrade-again | PASS | 0 |
| docker-phase5-independent | BLOCKED | لم يكتمل |
| docker-trusted-edges | BLOCKED | لم يكتمل |
| docker-reconstruction-boundary | BLOCKED | لم يكتمل |
| docker-soft-spots | BLOCKED | لم يكتمل |
| docker-typed-claims | BLOCKED | لم يكتمل |
| docker-contract-alignment | BLOCKED | لم يكتمل |
| docker-final-contract | BLOCKED | لم يكتمل |
| docker-union-contract | BLOCKED | لم يكتمل |
| docker-frozen-scope | BLOCKED | لم يكتمل |
| docker-phase5-project | BLOCKED | لم يكتمل |
| docker-security | BLOCKED | لم يكتمل |
| docker-clean-backtest-smoke | BLOCKED | لم يكتمل |
| docker-clean-research-smoke | BLOCKED | لم يكتمل |
| docker-clean-evaluation-smoke | BLOCKED | لم يكتمل |
| docker-phase5-fresh-process | BLOCKED | لم يكتمل |
| docker-phase5-http | BLOCKED | لم يكتمل |
| docker-ready-after-restart | BLOCKED | لم يكتمل |
| docker-phase5-restart-reconstruction | BLOCKED | لم يكتمل |
| docker-no-secret | BLOCKED | لم يكتمل |
| docker-remediation-tests | BLOCKED | لم يكتمل |

Smoke/restart/log leakage نتائجها الفعلية في الجدول، ولا تستنتج من ملف workflow. إذا بقيت بوابات متعذرة، أسبابها في JSON المرافق؛ لا إعدادات مستودع أو CI تغيّرت.

## 10. الأمان والشبكة والتشخيصات والحدود

شبكة opt-in منفصلة: **7 PASS / 0 FAIL / 0 SKIP**، استدعاءات عامة read-only وcredential-free وغير مالية. لا حساب تداول مصادق عليه. فحص supported PublicExchange منع إتاحة create_order/cancel/withdraw/balance وغيرها من الواجهة المسموحة؛ [security-static-runtime.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_frozen_acceptance/security-static-runtime.log>). ليس الادعاء أن Python/ccxt صندوق عزل أمني؛ النتيجة تخص الواجهة المدعومة ومسارات التطبيق. Phase 1 logging/security وHTTP/TCP أُعيدت دون تعديل.

- `test_no_order_routes`: تشخيص قديم يفترض اقتصار المسارات على health/ready/info؛ يفشل مع واجهات القراءة اللاحقة، وليس دليل تداول.
- `test_raw_decimal_parameters_are_outside_documented_json_storage_contract`: Strategy.parameters يعيد Decimal خامًا خلاف عقد JSON؛ TypeError يسبق StatementError الذي يتوقعه الاختبار. خارج المسار المدعوم، وFAIL ظاهر.
- تشخيص instrumentation الجديد: افتراض عدد discovery calls غير صحيح؛ بقي كما هو. الخاصية الفعلية اختُبرت مستقلًا ونجحت.
- تجربة foreign evaluation تتطلب إدخال علاقة غير متسقة مباشرةً في قاعدة المراجع؛ لم يُثبت إنتاجها بواسطة الخدمة المعتمدة. يجب عدم تقديمها كاختراق provenance من مدخلات مستخدم عادية.
- لا حقل scope صريح في التقرير، لكن subject/accounting والفرق عن final citations محفوظة؛ هذا حد وضوح للعقد، لا شرط إصدار مخترع.

المخرجات محفوظة دون secrets إنتاجية؛ بيانات الاعتماد الوحيدة للاختبار synthetic. لا إشعار خارجي أُرسل، ولا Phase 6 بدأ. هذه مراجعة للـSHA المحدد، ولا تغطي تغييرات لاحقة.

## 11. الإجراءات المطلوبة وقرار القبول

1. إصلاح P5E-01 باستخراج collection-run IDs المتاحة لمصادر ranking-only من الروابط المحفوظة، وإدراجها في الاتحاد النهائي دون أقسام صورية أو بيانات مختلقة.
2. إعادة اختبارات P5D/union-contract الأصلية والمصفوفة الجديدة دون تعديل، خصوصًا حالة collection_run_ids على SQLite وPostgreSQL وDocker.
3. الحفاظ على §27.2 كما هو موثّق: تغطية الأقسام منفصلة عن final accounting، مع TEST/as_of لجميع الأدلة المكتشفة. لا حاجة لإعادة فتح العيوب التي ثبت إصلاحها بلا دليل جديد.
4. إكمال بوابات Docker المتعذرة بعد توفر ذاكرة كافية، مع إبقاء حماية المضيف؛ نجاح reduced مطلوب قبل القبول. البناء وبدء الخدمات وحدهما لا يثبتان نجاح مصفوفة القبول.

**القبول النهائي FAIL بسبب P5E-01 القابل للإعادة. العيوب P5D الأصلية وإصلاح cache ناجحة، ولم تثبت مشكلة إضافية في freeze أو شرط coverage الموثق. لم يُعدل التنفيذ، ولم يُدمج الفرع، وتنتهي المراجعة هنا.**
