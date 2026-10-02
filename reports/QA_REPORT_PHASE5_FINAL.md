# Atlas AI — Independent QA Report — Phase 5 Final

## 1. الخلاصة وقرار القبول

**النتيجة النهائية: FAIL. لا أوصي بالقبول الرسمي لـPhase 5.** اجتازت المعالجة جميع حالات المصفوفتين المستقلتين الأصليتين المنفذة، لكن التدقيق المطلوب لحد الأدلة الموثوقة كشف **8 مجموعات عيوب قابلة للإعادة** في نفس معايير القبول: ميزانية TEST، صحة ranking والاستشهادات والقرار، اكتمال provenance، حدود النافذة، حتمية UTC، as_of، وربط نسخة hypothesis.

البنية التحتية متاحة ومختبرة؛ النتيجة ليست BLOCKED بسبب Docker أو PostgreSQL. بناء الصورة والصحة والترحيلات وrestart نجحت. اختبارات التطبيق الإضافية أعادت نفس الإخفاقات داخل Docker. لم أعدّل تنفيذ Claude أو الاختبارات السابقة، ولم أدفع أو أدمج أي فرع، ولم أبدأ Phase 6.

**العد الخام لحالات pytest:** PASS **3366**، FAIL **79**، SKIP **13**، BLOCKED **0**. المنفّذ **3445** = PASS+FAIL، والمجموع مع SKIP **3458**. من الإخفاقات **76** تنفيذًا لعيوب Phase 5 أدناه و**3** إخفاقات تشخيصية تاريخية غير مانعة، ظلت في العد الخام.

العد هو **تنفيذ حالات** لا عدد أسماء اختبارات فريدة: إعادة الحالة على SQLite/PostgreSQL وداخل Docker تُحسب مستقلة. أوامر build/migrations/health وعمليات التجهيز ليست حالات pytest، وتُعرض بأكواد خروجها منفصلة. الملف [سجل كل حالة ونتيجتها](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/test-results.json>) و[فهرس الأوامر وأكواد الخروج](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/command-index.json>) يحفظان التفاصيل دون تحويل SKIP أو محاولة لم تنفذ إلى PASS.

## 2. النسخة والهوية

| البند | القيمة المتحققة |
|---|---|
| HEAD المختبر وimplementation SHA | `4773e035e7ccf570eb0b0f0c24cffc848afb30cd` |
| Parent | `2b342d7afeee053cfc63532d6f70ec63582b8332` |
| التنفيذ السابق المرفوض | `f0b7f4b9e7558d1e74a5f9ff5460203cfbb240b7` |
| Scope contract | `852a7a8083f7a5ae709c189072214d1316003f83` |
| الفرع | `fix/phase1-qa-remediation` |
| البداية | git status نظيف، مثبت في [السجل الأولي](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/initial-git-status.txt>) |
| مصدر التنفيذ | snapshot من `git -c core.autocrlf=false archive 4773e035e7ccf570eb0b0f0c24cffc848afb30cd`؛ فحص SHA256 لـ146 ملفًا |
| البيئة | Windows، Python 3.11.9 محليًا؛ PostgreSQL 16 مستقل؛ Python 3.12 وPostgreSQL 16 في Docker |

قُرئت docs/phase-5.md باعتبارها عقد القبول، وdocs/QA_HANDOFF.md والتقرير السابق reports/QA_REPORT_PHASE5.md. handoff ما زال يشير إلى تنفيذ Phase 5 القديم؛ لم يُستعمل بوصفه دليلًا على SHA الحالي أو نجاح الاختبارات. وصف الإصلاح الحالي في §21 من phase-5.md تمت مقارنته بالسلوك الفعلي، لا اعتماده كدليل نجاح.

الفرق يقتصر إلى 9 ملفات: سبعة ملفات app تشمل `trusted.py` الجديد، وdocs/phase-5.md، واختبارات المطور الجديدة tests/unit/test_phase5_regressions.py؛ 2208 أسطر مضافة و143 محذوفة. لم تتغير runtime config أو scripts أو migrations أو Dockerfile أو lockfile في المعالجة. الأدلة: [الملفات](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/changed-files.txt>)، [الفرق](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/implementation.diff>)، [الهوية](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/version-verification.json>)، [الفحص النهائي](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/final-verification.json>)، [مطابقة مصدر صورتي Docker للالتزام](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/image-source-verification.json>).

تمت مطابقة **26 ملف اختبار مستقل سابق** مع manifest الأدلة السابق بايتًا ببايت. CRLF/LF في النصوص الملتزمة قورنت وفق ملاحظة المستخدم، ولم يُغيّر أي توقع اختبار. أدلة [سلامة الاختبارات](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/original-tests-verification.json>) و[نهايات الأسطر](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/line-ending-verification.json>). الاختبار الإضافي الوحيد هو [test_phase5_trusted_edges.py](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/test_phase5_trusted_edges.py>)، محفوظ تحت reports فقط. النسخة المصدرية المختبرة لم تتغير بعد التشغيل؛ الملفات الجديدة في الشجرة النهائية هي مخرجات QA.

## 3. الاختبارات المنفذة والعد الخام

مجموعة المشروع الافتراضية: **1240 PASS**، و114 حالة deselected هي 107 PostgreSQL و7 network؛ شُغلت لاحقًا منفصلة ونجحت كلها. التغطية المبلّغ عنها من التنفيذ الفعلي 93% إجمالًا؛ لا تُعامل هذه النسبة دليلًا على سلامة مسارات الحفظ. اختبارات المطور الجديدة الـ36 دخلت هذا التنفيذ، وأعيدت داخل Docker أيضًا.

المصفوفتان الأصليتان: محليًا **208 PASS / 0 FAIL / 4 SKIP**، وداخل Docker **208 PASS / 0 FAIL / 4 SKIP**. الإخفاقات السابقة الأصلية P5-01…P5-11 زالت في أمثلتها الأصلية. المصفوفة المستقلة الإضافية: **8 PASS / 38 FAIL** محليًا، ونفس النتائج داخل Docker، دون SKIP. الحالات الناجحة الإضافية تشمل رفض تزوير التجميع العلوي (total/benchmark/excess) ومسار حفظ تقرير وقرار صحيحين؛ لذلك لا يختلط فشل تجهيز عام مع النتائج.

| ملف النتائج | PASS | FAIL | SKIP | BLOCKED | الدليل |
|---|---:|---:|---:|---:|---|
| boundaries.xml | 12 | 1 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/boundaries.xml>) |
| container-phase5-project.xml | 115 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/container-phase5-project.xml>) |
| container-phase5.xml | 208 | 0 | 4 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/container-phase5.xml>) |
| container-remediation.xml | 617 | 1 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/container-remediation.xml>) |
| container-trusted-edges.xml | 8 | 38 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/container-trusted-edges.xml>) |
| corrected-review.xml | 70 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/corrected-review.xml>) |
| decimal-stored.xml | 2 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/decimal-stored.xml>) |
| decimal-zero.xml | 4 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/decimal-zero.xml>) |
| determinism.xml | 95 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/determinism.xml>) |
| final-matrix.xml | 46 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/final-matrix.xml>) |
| hypothesis-trust.xml | 68 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/hypothesis-trust.xml>) |
| independent.xml | 73 | 1 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/independent.xml>) |
| live-http.xml | 5 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/live-http.xml>) |
| lossless.xml | 62 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/lossless.xml>) |
| migration-backfill.xml | 2 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/migration-backfill.xml>) |
| network.xml | 7 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/network.xml>) |
| phase2-review.xml | 42 | 0 | 3 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase2-review.xml>) |
| phase3-collection.xml | 10 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase3-collection.xml>) |
| phase3-followup.xml | 7 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase3-followup.xml>) |
| phase3-review.xml | 56 | 0 | 2 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase3-review.xml>) |
| phase4-followup.xml | 15 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase4-followup.xml>) |
| phase4-review.xml | 170 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase4-review.xml>) |
| phase5-boundary.xml | 34 | 0 | 4 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase5-boundary.xml>) |
| phase5-independent.xml | 174 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase5-independent.xml>) |
| postgres-executed.xml | 107 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/postgres-executed.xml>) |
| project.xml | 1240 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/project.xml>) |
| remediation.xml | 75 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/remediation.xml>) |
| trusted-edges.xml | 8 | 38 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/trusted-edges.xml>) |
| zero-acceptance.xml | 34 | 0 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/zero-acceptance.xml>) |

SKIP المتبقية تُقرأ أسبابها حرفيًا في JUnit: أربعة اختبارات SQL trigger خاصة بـPostgreSQL في فرع SQLite، محليًا وDocker، وثلاث حالات SQLite في مراجعة Phase 2 وحالتان SQLite في مراجعة Phase 3 لا ينطبق عليهما فحص PostgreSQL. نظائر PostgreSQL شُغلت، ولا توجد بوابة مطلوبة غير منفذة. اختبارات مكررة/مستبعدة بالـmarkers لا تدخل PASS تلقائيًا.

أُصلح **خطأ تجهيز QA واحد** أثّر في استدعاءين: استبدال اسم مجلد في runner غيّر اسم ملف الاختبار أيضًا، فأرجع pytest `exit=4: file not found` ولم ينفّذ حالات. حُفظت المحاولتان في [setup_attempts](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/setup_attempts>)، وصُحح المسار في runners فقط ثم أُعيد التشغيل. لا تعديل للاختبارات الأصلية ولا حذف لإخفاق منتج. العد أعلاه لا يضيف نجاحًا لمحاولة ذات صفر حالات.

أُضيف سكربت مشاهدة للصفوف بعد commit لتوثيق الإخفاقات المثبتة، خارج عد pytest. محاولته الأولى توقفت بسبب قراءة ORM detached في سكربت QA نفسه (exit=1)؛ حُفظت، وصُححت قراءة القيمة قبل إغلاق الجلسة. المحاولة النهائية exit=0 تعني اكتمال التوثيق، وتُسجل نتيجة المنتج FAIL، ولا تُضاف إلى PASS الاختبارات.

## 4. نتيجة كل هدف إصلاح

| الهدف | النتيجة النهائية | ما تحقق وما بقي |
|---|---|---|
| P5-01 | FAIL | نجحت الميزانيات 0/1/3، والعد الحالي، والعلم الكاذب وhash الخاطئ في المصفوفة الأصلية؛ بقي حذف evaluation وإخفاء TEST في ranking: P5F-01. |
| P5-02 | FAIL | إعادة حساب aggregates العليا ورفض التزوير المباشر والاقتران الخاطئ نجحت؛ ranking والاستشهادات العليا وبيانات القرار غير موثقة بالكامل: P5F-02/03. |
| P5-03 | FAIL | rank_candidates يرفض development/TEST في خانة validation، والغياب يبقى UNRANKABLE؛ record_decision لا يعيد فرض ذلك: P5F-03. |
| P5-04 | PASS | القيم المتقاربة وprec=6/9/28/60 وROUND_FLOOR/CEILING وInexact والتعادلات الخمسة نجحت؛ المقارن لا ينفذ حسابًا على Decimal. |
| P5-05 | PASS | validator_version/compiler_version: None لا يخفي v1/v2، ورفض المجموعة لا يعتمد على ترتيب المدخلات. |
| P5-06 | FAIL | كشف الشموع المفقودة والروابط NULL والنتيجة الخاطئة نجح في الأصل؛ بقي الحفظ بسلسلة قديمة وتغطية ranking-only: P5F-04. |
| P5-07 | FAIL | الدالة المباشرة أصلحت الحد الحصري وكشف نقص التغطية، لكن API يضيف شمعة للنهاية: P5F-05. |
| P5-08 | PASS للحساب، مع قيد تكامل | المجتمع المطابق وINVALID_DATA دون تجربة والمعرّفات وتوازن الاستبعادات نجحت. لا خلل جمع جديد؛ P5F-05 يجعل سبب الاستبعاد خاطئًا لنافذة سليمة في API، ولذلك لم تُقبل وظيفة التجميع كاملة. |
| P5-09 | FAIL | الfloat المعدّل بعد البناء وnull والترتيب وas_of العلوي نجحت؛ UTC داخل ranking وهويته بقي مختلفًا: P5F-06. |
| P5-10 | FAIL | build_payload وrank_candidates يرفضان التاريخ القديم في الاختبارات الأصلية؛ تغييره قبل persist_report يمر: P5F-07. |
| P5-11 | FAIL جزئي | النسخ المعدومة وhash الخاطئ والتقرير المفقود تُرفض. بقي إسناد specification إلى نسخة hypothesis موجودة لكنها غير النسخة المرتبطة: P5F-08. |

## 5. العيوب المتبقية القابلة للإعادة

كل الاختبارات التالية تعمل على بيانات اصطناعية في قواعد QA قابلة للإتلاف. لا تعتمد على سوق خارجي أو قواعد مستخدم. تفاصيل assertion وtraceback لكل حالة موجودة في [سجل الإخفاقات](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/failed-tests.json>)، والسجل الأصلي [محليًا](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/trusted_edges_database/trusted-edges.log>) و[داخل Docker](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/docker-trusted-edges.log>). ظهور `DID NOT RAISE` في حالات الرفض يعني أن دالة الحفظ عادت بعد `session.flush()` بلا المنع المتوقع؛ اختبارات API وUTC فشلت بمقارنة قيم فعلية.

تأكيد مستقل بعد **commit ثم Session جديدة** في SQLite: [شاهد الصفوف المحفوظة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/persisted-row-witness.json>) يثبت أن القيمة الحقيقية `-0.069203091439` صارت `999` داخل التقرير مع `hash_verified=true`، وأن تقرير TEST حُفظ عند used=budget=1 بعد حذف evaluation من الاستشهادات، وأن قرارًا بمعيار `test_excess_return` وعدد مقارنة `999` ثبت في القاعدة. كما يقارن hash مختلفين للحظة واحدة UTC/+03:00. هذه ليست مجرد assertions توقعت نوع استثناء مختلفًا.

### P5F-01 — ميزانية TEST تعتمد على الاستشهادات التي يختارها المتصل وعلى قسم واحد فقط

- الخطورة: **High**؛ مرتبط بـP5-01. المواضع: [app/evaluation/trusted.py:174](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:174>)، [app/evaluation/report.py:382](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:382>).
- الإعادة: أنشئ تاريخ research حقيقيًا ببيانات اصطناعية، ثم نفّذ held_out عبر خدمة Phase 4 حتى used=1 وbudget=1. مرّر تقريرًا من aggregate_runs([(test_experiment, None)]) مع uses_test_evidence=False وhash آخر؛ أو ضع تجميع TEST الحقيقي في ranking بجوار تجميع validation سليم أعلى التقرير.
- المتوقع: استعادة دور TEST وhash من السجلات المترابطة ورفض الحفظ بـtest_budget_exceeded قبل إنشاء أي صف.
- الفعلي: persist_report يعود دون استثناء وينفّذ flush. حذف evaluation من الاستشهادات يعطي roles فارغة رغم وجود التقييم الحقيقي في قاعدة البيانات؛ وعند وجود aggregates يتجاهل الفحص الأدلة الإضافية في ranking/citations.
- اختبارات الإعادة: `test_test_evidence_cannot_hide_by_omitting_evaluation_or_using_another_section`. عدد إخفاقاتها عبر التنفيذ المحلي وDocker: **8**.
- التصحيح المطلوب من Claude: حلّ الروابط العكسية للتجارب ذات التقييمات المسجلة، واجمع الأدلة من كل الأقسام قبل فحص الميزانية. لا تسمح بحذف evaluation أو نقل الدليل إلى قسم آخر لتغيير الدور الموثوق.
### P5F-02 — يمكن حفظ أرقام ranking زائفة واستشهادات لا تطابق التجميع

- الخطورة: **High**؛ مرتبط بـP5-02. المواضع: [app/evaluation/report.py:382](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:382>)، [app/evaluation/report.py:429](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:429>).
- الإعادة: ابنِ تقرير ranking صحيحًا، ثم غيّر criterion_value وvalidation.statistics.compounded_excess_return داخله إلى النص 999. أعد المحاولة مع aggregates وبدونها. وفي حالة أخرى أبقِ التجميع صحيحًا واستبدل citations.experiment_ids أو evaluation_ids بمعرّف development موجود.
- المتوقع: إعادة اشتقاق كل تجميع وكل رقم ranking، ومطابقة استشهادات الصف والتقرير والأقسام الفرعية مع الأدلة الفعلية؛ الرفض أو إعادة الحساب قبل الحفظ.
- الفعلي: الحالات الثماني لكل تشغيل لا ترفع استثناء. يعاد حساب hash للمحتوى المزوّر، لكن الأرقام في ranking لا يعاد حسابها. تُؤخذ أعمدة الاستشهادات من قائمة عليا لم تُطابق مع accounting الداخلي.
- اختبارات الإعادة: `test_ranking_metrics_are_recomputed_at_report_persistence`، `test_top_level_citations_cannot_disagree_with_verified_inner_aggregate`. عدد إخفاقاتها عبر التنفيذ المحلي وDocker: **16**.
- التصحيح المطلوب من Claude: تحقق من ranking وقيمه ومراجعه كجزء إلزامي من حد الحفظ، واشتق قوائم الاستشهادات من الأدلة التي تم التحقق منها بدل تصديق body["citations"].
### P5F-03 — record_decision يقبل Ranking غير موثّق وdevelopment تحت خانة validation

- الخطورة: **High**؛ مرتبط بـP5-02, P5-03. المواضع: [app/evaluation/selection.py:715](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:715>)، [app/evaluation/selection.py:797](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:797>)، [app/evaluation/trusted.py:485](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:485>).
- الإعادة: أنشئ Ranking صحيحًا ثم استخدم dataclasses.replace لتغيير criterion إلى test_excess_return، أو candidates_compared إلى 999، أو selection_hash إلى f×64، أو as_of إلى ما قبل الأدلة. استدع record_decision بمرشح حقيقي. وفي اختبار منفصل أبقِ الترتيب الصحيح وبدّل validation في المرشح إلى تجميع development حقيقي قبل تسجيل promoted.
- المتوقع: رفض معيار TEST والمرشح ذي الدور الخاطئ، وإعادة التحقق من الترتيب والعدد والهوية والتاريخ وارتباط المرشح به عند الكتابة.
- الفعلي: كل الحالات تُحفظ بلا رفض. verify_candidate يعيد حساب التجميع لكنه لا يفرض دوره في خانة validation، وحقول Ranking تُنسخ مباشرة. الدالة require_validation_evidence موجودة لكن لا يستدعيها أي مسار إنتاجي.
- اختبارات الإعادة: `test_decision_does_not_trust_unverified_ranking_metadata`، `test_decision_cannot_use_development_in_validation_slot_after_valid_ranking`. عدد إخفاقاتها عبر التنفيذ المحلي وDocker: **20**.
- التصحيح المطلوب من Claude: أعد بناء/تحقق Ranking كاملًا من مرشحين موثوقين، واستدع فحص validation-only عند الحفظ، وتحقق من عضوية المرشح والعدد والمعيار والhash وas_of. وجود تحقق في rank_candidates وحده لا يحمي record_decision.
### P5F-04 — شرط provenance الكامل لا يحمي ranking-only ولا يُعاد فحصه عند الحفظ

- الخطورة: **High**؛ مرتبط بـP5-06. المواضع: [app/evaluation/report.py:234](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:234>)، [app/evaluation/report.py:249](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:249>)، [app/evaluation/report.py:334](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:334>).
- الإعادة: ابنِ تقريرًا require_complete_provenance=True بسلسلة صحيحة، ثم اجعل collection_run_id لشمعة داخله NULL في قاعدة QA؛ أكد أن resolver أصبح complete=False واحفظ payload القديم. وفي حالة أخرى قدّم ranking validation مع سلسلة development كاملة تخص نتيجة أخرى.
- المتوقع: incomplete_provenance قبل الحفظ، مع تغطية جميع الأدلة بما فيها المرشحون وإعادة حل الروابط الحالية.
- الفعلي: تُقبل الحالتان على المحركين. شرط التغطية يحصي aggregates فقط، وrequire_complete_provenance لا يُحفظ كشرط لإعادة التحقق في persist_report؛ لذلك تمر السلسلة القديمة أو سلسلة نتيجة أخرى.
- اختبارات الإعادة: `test_complete_provenance_rechecked_at_persistence_after_link_is_lost`، `test_ranking_only_required_provenance_must_cover_ranking_candidates`. عدد إخفاقاتها عبر التنفيذ المحلي وDocker: **8**.
- التصحيح المطلوب من Claude: انقل التحقق النهائي إلى خدمة الحفظ، واحتفظ بمتطلب الاكتمال، واستخرج جميع المعرّفات من aggregates وranking ثم أعد resolve_provenance لكل نتيجة.
### P5F-05 — API يطلب شمعة إضافية خارج [start,end) ويستبعد نافذة سليمة

- الخطورة: **Medium**؛ مرتبط بـP5-07, P5-08. المواضع: [app/api/routes/research.py:320](<C:/Users/ABDULRAHMAN/AiBot/app/api/routes/research.py:320>)، [app/evaluation/trusted.py:403](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:403>).
- الإعادة: استخدم نافذة validation ذات ست شمعات وperiod_end مساويًا لنهاية PERIODS[1]. احذف فقط الشموع التي open_time>=end، أو أضف مشكلة REJECTED عند end بالضبط. judge_suitability(start,end) يعيد usable. اطلب GET /research/aggregates?specification_hash=<hash>.
- المتوقع: إدراج التجربة السليمة: included_count=1 وexcluded_count=0؛ المشكلة عند end تخص النافذة التالية.
- الفعلي: HTTP 200 لكن included_count=0 وexcluded_count=1 مع suitability_unusable. API يمرر period_end+timeframe_delta رغم أن period_end هو الحد الحصري أصلًا. نفس الإضافة موجودة في _require_unusable؛ إخفاق API هو المثبت بالتنفيذ.
- اختبارات الإعادة: `test_api_judges_actual_half_open_window_without_extra_bar`. عدد إخفاقاتها عبر التنفيذ المحلي وDocker: **8**.
- التصحيح المطلوب من Claude: مرّر period_end نفسه عند تقييم نوافذ التجارب، ووحّد تعريف النافذة مع §21.3. أبقِ اختبارات absent_next_bar وrejected_next_bar كتغطية تكامل.
### P5F-06 — تطبيع UTC لا يشمل as_of داخل Ranking وهويته

- الخطورة: **Medium**؛ مرتبط بـP5-09. المواضع: [app/evaluation/selection.py:429](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:429>)، [app/evaluation/selection.py:631](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:631>).
- الإعادة: أنشئ ranking وتقريرًا من نفس الأدلة عند AS_OF بتوقيت UTC، ثم باللحظة نفسها بتوقيت +03:00؛ قارن canonical_json وdigest.
- المتوقع: نفس التوقيت canonical +00:00، ونفس bytes وreport_hash.
- الفعلي: المقارنة تفشل على SQLite وPostgreSQL. root as_of مطبّع، لكن Ranking.as_dict وidentity المستخدم لحساب selection_hash يستعملان isoformat() مباشرة، فيبقى اختلاف العرض داخل الهوية.
- اختبارات الإعادة: `test_nested_ranking_same_instant_utc_and_offset_has_one_report_identity`. عدد إخفاقاتها عبر التنفيذ المحلي وDocker: **4**.
- التصحيح المطلوب من Claude: طبّع كل timestamp تعاقدي قبل بناء أي hash، بما فيه ranking.as_of وselection_hash والنوافذ والفلاتر المعرّفة؛ لا تكتفِ بالتاريخ أعلى التقرير.
### P5F-07 — يمكن تجاوز حد as_of بعد بناء ReportPayload وقبل الحفظ

- الخطورة: **High**؛ مرتبط بـP5-10. المواضع: [app/evaluation/report.py:366](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:366>)، [app/evaluation/report.py:411](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:411>).
- الإعادة: ابنِ تقرير aggregates أو ranking-only بتاريخ صحيح، ثم غيّر body["as_of"] وReportPayload.as_of إلى اليوم السابق لبداية نافذة الدليل، ثم استدع persist_report.
- المتوقع: as_of_precedes_evidence قبل إنشاء analysis_report، بعد مقارنة التاريخ بأحدث مصدر مستخدم في كل قسم.
- الفعلي: يحفظ التقرير بلا استثناء. أحدث وقت موجود في TrustedEvidence لا يُستخدم في فحص الحفظ، ويُنشأ الكائن المجمّع بـlatest_evidence_at=None. منع التاريخ القديم أثناء build/rank لا يمنع تغيير الكائن قبل الكتابة.
- اختبارات الإعادة: `test_as_of_is_revalidated_against_sources_when_payload_changes_before_save`. عدد إخفاقاتها عبر التنفيذ المحلي وDocker: **8**.
- التصحيح المطلوب من Claude: أعد مقارنة as_of بالتجارب والتقييمات والمراجع المستخدمة عند الحفظ، وطابق تاريخ الصف مع payload، بعد تحميل الأدلة الموثوقة كاملة.
### P5F-08 — فحص علاقة hypothesis/specification يغفل النسخة المرتبطة فعليًا

- الخطورة: **Medium**؛ مرتبط بـP5-11. المواضع: [app/evaluation/trusted.py:448](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:448>)، [app/evaluation/trusted.py:583](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:583>)، [app/evaluation/selection.py:388](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:388>).
- الإعادة: أنشئ تاريخًا طبيعيًا تكون فيه specification مرتبطة بـhypothesis v1 وتوجد v2 لنفس hypothesis_id. candidate_from_hash يعيد v1. بدّل فقط Candidate.hypothesis_version إلى v2 الموجودة، ثم سجّل القرار.
- المتوقع: الهوية المركبة المسجلة تعكس العلاقة المخزّنة في specification، أو يُرفض التبديل غير المطابق قبل الحفظ.
- الفعلي: تُقبل v2 على المحركين رغم بقاء specification.hypothesis_version=v1. فحص الوجود ينجح، وفحص الملكية يقارن hypothesis_id فقط. هذه علاقة نسخة خاطئة وليست ادعاء أن FK إلى نسخة معدومة ما زال يمر.
- اختبارات الإعادة: `test_reference_checks_compare_hypothesis_version_relationship_not_only_id`. عدد إخفاقاتها عبر التنفيذ المحلي وDocker: **4**.
- التصحيح المطلوب من Claude: قارن زوج (hypothesis_id,hypothesis_version) مع الزوج المخزّن في specification، في verify_reference وverify_candidate، أو اشتق الزوج الموثوق مباشرة بدل اعتماد قيمة المرشح.

هذه العيوب تقع في خدمات Python المدعومة وفي GET التجميع؛ لا ندّعي وجود API عام لكتابة تقرير مزوّر عن بُعد. أثرها المؤكد هو سلامة أدلة البحث والسجل المحلي عند استعمال الواجهات المدعومة، وهي معايير صريحة في §§5،8–12،16،21 من العقد ومهام المراجعة، وليست اشتراطات أمنية أو إحصائية جديدة.

## 6. مراجعة البنية والحد الموثوق

المعالجة حسّنت الحد الحقيقي: تحميل الصفوف بالمعرّفات، إعادة حساب aggregates العليا، إعادة قراءة عدّ TEST، فحص وجود المراجع، وفحص float عميق عند الحفظ. ترتيب Decimal أصبح مقارنات دقيقة دون negation؛ النسخ الاختيارية تُقارن كمجموعة؛ resolver يحصي روابط الشموع بصورة أفضل.

لكن `trusted.py` ليس حدًا شاملًا بعد: `persist_report` يعيد حساب `body["aggregates"]` فقط؛ ومع وجودها يتجاوز تحميل citations العليا، ولا يتحقق من أرقام ومرشحي ranking. دور التجربة قد يختفي إذا حذف المتصل evaluation من قائمته. `record_decision` يتحقق من المرشح لكن يصدق Ranking مستقلًا عنه، ولا يستدعي `require_validation_evidence`. حد as_of واكتمال provenance يُفحصان عند البناء ولا يُعاد فرضهما عند الكتابة. فحص الهوية المركبة يقارن ID الفرضية دون نسختها المرتبطة في specification. هذان مسارا كتابة Phase 5 الإنتاجيان الوحيدان المكتشفان، وكلاهما يحتاج استكمال الحد؛ لم يُختلق مسار ثالث أو شرط موافقة بشرية.

## 7. الأوامر، PostgreSQL، Docker، والشبكة

الأوامر المنفذة كاملة، cwd وexit codes والسجلات، في [command-index.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/command-index.json>). runners التالية تعيد إنشاء قواعد ومنافذ ومشاريع عشوائية مستقلة وتتوقف/تنظف في finally؛ أسماء الملفات المرجعية محفوظة مع الأدلة.

من جذر المستودع استُعمل Python `.venv/Scripts/python.exe` لتشغيل `run_regressions.py`، ثم `run_phase5_postgres.py` بعد تصحيح مسار QA، و`run_trusted_edges.py` و`run_docker_acceptance.py`، وكلها تحت `reports/evidence/phase5_final_independent/`. داخل snapshot كانت أوامر pytest الفعلية الأساسية:

```powershell
python -m pytest --junitxml=../evidence/phase5_final_independent/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase5_final_independent/coverage.json
python -m pytest ../evidence/phase5_final_independent/test_phase5_independent.py -c pyproject.toml --junitxml=../evidence/phase5_final_independent/phase5-independent.xml
python -m pytest ../evidence/phase5_final_independent/test_phase5_boundary_matrix.py -c pyproject.toml --junitxml=../evidence/phase5_final_independent/phase5-boundary.xml
python -m pytest ../evidence/phase5_final_independent/test_phase5_trusted_edges.py -c pyproject.toml --junitxml=../evidence/phase5_final_independent/trusted-edges.xml
python -m ruff check .
python -m pip check
$env:ATLAS_ALLOW_NETWORK_TESTS='1'
python -m pytest -m network -rs --junitxml=../evidence/phase5_final_independent/network.xml
```

الأول والثاني والثالث وRuff/pip/network: `exit=0`. مصفوفة trusted edges: `exit=1`، وهو فشل المنتج المثبت لا خطأ تجهيز. أوامر المراحل السابقة وPostgreSQL ترد بمعرّفات ملفاتها كاملة في الفهرس وrunners؛ لا يتطلب تكرارها لصق كلمة مرور، إذ ينشئ runner بيانات اتصال اصطناعية خاصة به. مثال إعادة العيوب بأمان من جذر المستودع:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5_final_independent/run_trusted_edges.py
```

خروج runner نفسه قد يكون 0 لأنه يحفظ pytest exit=1 ويكمل تنظيف القاعدة؛ لذلك المرجع هو `trusted_edges_database/trusted-edges.exit` وJUnit، لا خروج الغلاف.

**PostgreSQL: البنية PASS، وصحة التطبيق ليست PASS كاملة.** أُنشئت clusters PostgreSQL 16 جديدة على loopback بمنافذ منفصلة. نجحت 107 integration tests، والمصفوفتان الأصليتان، وسلسلة:

```text
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

كل أمر exit=0 على قواعد مخصصة. اختبار ترقية Phase 5 حافظ على بيانات Phases 2–4، وفحص FKs وRESTRICT وappend-only وrollback. حقن فشل ترحيل مقصود أعطى exit=1 المتوقع، وأثبت رجوع revision والبيانات وعدم بقاء جدول جزئي قبل إعادة الترقية النظيفة. لا يُعد هذا exit=1 عيبًا: نتيجة assertion التحقق من الذرية PASS. نجحت إعادة بناء التقارير من السجلات في جلسة وعملية جديدتين وبعد restart حقيقي، لا مجرد قراءة hash مخزّن.

أدلة [migration survival/atomicity](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase5_restart_database/phase5-migration-survival.log>)، [PG restart](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase5_restart_database/phase5-reconstruct-after-restart.log>)، [SQLite fresh process](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase5-sqlite-fresh-process.log>)، [HTTP/TCP SQLite](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/phase5-sqlite-http.log>)، [PostgreSQL integration](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/postgres-executed.xml>).

**Docker: البناء والتشغيل PASS، اختبارات قبول التطبيق FAIL.** الصورة النظيفة `atlas-qa-p2-3d21067f:4773e03` بُنيت من snapshot الالتزام نفسه:

```text
docker build --no-cache --progress=plain -t atlas-qa-p2-3d21067f:4773e03 .
docker run --rm atlas-qa-p2-3d21067f:4773e03 pip check
docker compose --project-name atlas-qa-p2-3d21067f --file <exact-snapshot/docker-compose.yml> up -d --build --wait --wait-timeout 180
```

أوامر البناء/pip/startup خرجت 0؛ clean build استغرق 102.13 ثانية. تحقق lockfile بما فيه Linux markers، والمستخدم غير الجذري `atlas`، وصحة api/postgres، والترحيلات، وفحوص collector وsigned zero، وPhase 3 replay، وPhase 4 trust/lifecycle، وPhase 5 CLI/TCP والتقرير/القرار، ثم restart/persistence. نُسخت أدوات QA وtests إلى الحاوية لتشغيلها؛ هذا تجهيز اختبار وليس عيبًا في صورة الإنتاج. تم فحص SHA256 لمصدر app/scripts/runtime في الصورة النظيفة وصورة Compose مقابل الالتزام، دون الاعتماد على اسم tag فقط.

داخل Docker: الاختبارات المستقلة السابقة 617 PASS و1 FAIL تشخيصي تاريخي؛ مصفوفتا Phase 5 الأصليتان 208 PASS و4 SKIP؛ اختبارات المطور الخاصة بالمرحلة 115 PASS؛ المصفوفة الإضافية 8 PASS و38 FAIL. خرج pytest=1 للمجموعتين ذواتي الإخفاقات، وأكمل الغلاف فحوص restart والتنظيف. لا يصح وصف هذا بأنه Docker acceptance PASS لمجرد أن الخدمات healthy.

أدلة [clean build](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/docker-build.log>)، [بوابات Docker](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/docker-acceptance.json>)، [HTTP/TCP في الحاوية](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/docker-phase5-http.log>)، [إعادة البناء بعد restart](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/docker-phase5-restart-reconstruction.log>)، [هوية الصورة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/image-source-verification.json>). أُزيلت حاويات وvolumes مشروع QA وحده، وأُوقفت clusters الخاصة بالاختبار، وأُزيل .env المؤقت؛ [التحقق النهائي](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/final-verification.json>) يثبت عدم بقاء عمليات قواعد QA أو تغيير التنفيذ.

**الشبكة العامة: 7 PASS / 0 FAIL / 0 SKIP / 0 BLOCKED، exit=0.** شُغلت كل network-marked tests منفصلة مع `ATLAS_ALLOW_NETWORK_TESTS=1`. واجهات public/read-only بلا credentials أو معاملات. نجاح الاتصال الخارجي مذكور مستقلًا عن صحة الخدمات الحتمية. لم تُحوَّل خدمة سوق غير متاحة إلى عيب في التطبيق.

## 8. الأمن والتشخيصات التاريخية والقيود

نجحت اختبارات حماية تسجيل Phase 1، وHTTP، وفحص public exchange المدعوم: لا واجهات create_order/cancel_order/withdraw/transfer/fetch_balance/fetch_positions متاحة فيه، ولا credentials مطلوبة، وFreqtrade غير مثبت، وdry_run_only=true وlive_trading_supported=false. لم تظهر كلمات المرور الاصطناعية في logs أو health/info المختبرة. Phase 5 لا يضيف network أو LLM أو delivery. الأدلة [فحص الواجهة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/security-static-runtime.log>) و[فحص الحاوية](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/docker-security.log>) و[انحدار الأمن](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/independent.xml>) و[السجل النهائي للحاويات](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/docker-zero-final-logs.log>).

الإخفاقات الثلاثة التاريخية بقيت **FAIL في العد الخام**:

1. `test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]` مرتان: محليًا وDocker. الاختبار يتوقع StatementError لكن psycopg يرفع TypeError عند محاولة JSON غير صالح يحوي Decimal. العقد يوجب JSON-serialisable parameters، والمسار ليس مدخلًا صالحًا. كود app/backtest لم يتغير مقارنة بمرجع Phase 4 المقبول، ونفس الاسم والخطأ موجودان في التقرير السابق.
2. `test_no_order_routes` مرة: يفرض حرفيًا ثلاث مسارات قديمة. Phase 5 يضيف تسعة GET موثقة في §13. فحوص مستقلة أثبتت read-only ورفض mutation وغياب trading، ولذلك فشل مجموعة المسارات القديمة لا يعني وجود أوامر مالية. الاختبار لم يُعدل.

دليل التصنيف [مقارنة التشخيصات السابقة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_final_independent/historical-diagnostic-verification.json>). أما 76 إخفاقًا الإضافية فمدخلاتها تقع ضمن خدمات Phase 5 وعقد الثقة المصرح به، وليست امتدادًا لهذا الاستثناء.

هذه مراجعة صحة وسلامة لعقد Phase 5، لا ضمان ربحية أو تدقيق أداء إنتاجي شامل. لم تُضف متطلبات human approval أو تصحيح إحصائي أو retention أو صلاحيات جديدة. من القيود الموروثة: الواجهات المحلية بلا authentication، والlock بلا hashes، والمكتبة الداخلية ccxt ليست sandbox ضد كود Python خارج الواجهة المدعومة. لا تُفتح هذه القيود كحواجز إصدار جديدة.

لم يُشغّل GitHub Actions في هذه المراجعة ولم يُدّع نجاح CI؛ التحقق المقدم تنفيذ محلي وحاويات حقيقية. **لم تُرسل أي رسالة Telegram** ولم يُنشّط scheduler أو delivery، وهي مؤجلة إلى Phase 6 في العقد الحالي.

## 9. إجراءات المطور وقرار الإصدار

1. استكمل حد الثقة في مساري report/decision ليغطي جميع أقسام الأدلة، الأدوار، المراجع، المقاييس، الترتيب، الميزانية والmetadata؛ لا تكتفِ بإعادة حساب قسم aggregates.
2. أعد التحقق من provenance وas_of عند الحفظ من السجلات الحالية، وأغلق حذف evaluation من الاستشهادات كوسيلة لإخفاء TEST.
3. وحّد حدود النافذة عند API/الحفظ مع [start,end)، وطبع timestamps قبل هويات التقرير والترتيب، وطابق نسخ المراجع المركبة مع العلاقة المخزنة.
4. أعد المصفوفتين الأصليتين والاختبارات الإضافية كما هي على SQLite وPostgreSQL وفي Docker، مع إبقاء التشخيصات التاريخية منفصلة في العد الخام.

**قرار Phase 5 النهائي: FAIL.** نجاح الأمثلة القديمة والبنية التحتية لا يثبت اكتمال المعالجة عند وجود الإخفاقات الإلزامية القابلة للإعادة أعلاه. أُعيدت المسائل إلى Claude للتصحيح؛ لم يُعدّل تنفيذها في هذه المراجعة، ولم يُبدأ Phase 6.
