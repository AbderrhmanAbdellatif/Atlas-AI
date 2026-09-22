# Atlas AI — Phase 5 Independent Acceptance Report

## 1. النتيجة التنفيذية

**FAIL — لا أوصي بالقبول الرسمي لـPhase 5.** اجتازت إصلاحات P5A-01…P5A-06 حالاتها الأصلية دون تعديل الاختبارات. لكن التدقيق المطلوب لنطاق الصلاحية وحدود المصادر أثبت **ثلاثة عيوب حالية**: تحسين الحكم بتضييق نافذة التجربة، عدم احتساب أدلة provenance في TEST/as_of، وقبول أنواع JSON مخالفة للعدادات المشتقة.

**pytest:** PASS **2946**، FAIL **98**، SKIP **13**، BLOCKED **0**؛ المنفذ **3044**، والمجموع مع SKIP **3057**. هذه أعداد تنفيذ حالات عبر منصات متعددة، وليست أسماء اختبارات فريدة. منها **96** إخفاقًا للعيوب الحالية و**2** إخفاقات تاريخية غير مانعة. أوامر البنية ليست حالات pytest؛ **عدد بوابات التحقق الإلزامية المتبقية BLOCKED: 1**، وتفصيلها أدناه. لا يُفسّر صفر BLOCKED في ملفات JUnit على أنه اكتمال كل بوابات Docker.

Reduced Phase 5 Docker: **FAIL بسبب العيوب نفسها**؛ جميع المصفوفات السابقة وتسلسل النشر وrestart نجحت. Full historical Docker: **BLOCKED**. BLOCKED بسبب حد الذاكرة الفعلي؛ لم تُحسب أي حالة غير منفذة PASS. العطل المثبت في التطبيق يجعل القرار FAIL بصرف النظر عن عائق الموارد.

## 2. النسخة وهوية المصدر

| البند | النتيجة |
|---|---|
| Tested HEAD | `37b740d01abdcaf0a1e53d19fd108d2648ee0148` |
| Implementation SHA | `a552a55d05301cbe2d2318b1f88b0989655339c1` |
| النسخة السابقة المختبرة | `09ecff79d59593b3c68d940c68ed55ae5772bb82` |
| الفرع | `fix/phase1-qa-remediation` |
| شجرة العمل قبل التجارب | نظيفة؛ [السجل الأصلي](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/initial-git-status.txt>) |
| implementation → HEAD | 37 ملفًا تحت docs وreports/evidence فقط، ومنها مساعد QA باسم run_reduced_docker.py؛ لا اختلاف runtime/application |
| app/tests/scripts/migrations/pyproject/lock/Dockerfile/Compose | لا اختلاف بعد implementation؛ شمل الفحص إعدادات runtime وCI أيضًا |
| التغييرات الفعلية للإصلاح | trusted.py وreport.py وselection.py وevaluation_smoke.py واختبار integration جديد ووثيقتان |

قورنت النسخ عبر Git واختُبر snapshot مستقل صادر من `git -c core.autocrlf=false archive` للـHEAD المحدد. الـ**147** ملفًا الملتقط تشمل التنفيذ والاختبارات والإعدادات؛ هوية **79** ملف runtime/build داخل الصور تحققت بالـSHA256. الأدلة: [النسخة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/version-verification.json>)، [الملفات اللاحقة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/later-changed-files.txt>)، [diff التنفيذ اللاحق](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/later-runtime-diff.log>)، [فرق الإصلاح](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/implementation.diff>)، [هوية الصور](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/image-source-verification.json>).

قُرئ العقد والتسليم والتقرير السابق ووثائق §23. حفظت نسخة التقرير السابق قبل استبدال المسار المطلوب: [التقرير السابق](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/previous-accepted-report.md>). كل **28 ملف QA سابق** أُعيد بلا تغيير ويطابق ختم الجولة السابقة، ومنها reconstruction-boundary SHA256=`e06507df1cd4d7c2f5456b75caeff24b70c2590fe791b9a0c1bb6e348f7a62c3`؛ عولج اختلاف CRLF/LF عند التحقق فقط. [مطابقة الملفات](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/original-tests-verification.json>).

## 3. الاختبارات والأعداد

| المجموعة | النتيجة الفعلية |
|---|---|
| كامل المشروع الافتراضي | 1240 PASS، exit=0؛ 115 deselected نُفذت منفصلة |
| PostgreSQL integration | 108 PASS، exit=0، منها restart وتكامل سكربتات النشر الجديد |
| الشبكة العامة المنفصلة | 7 PASS، صفر FAIL/SKIP، ATLAS_ALLOW_NETWORK_TESTS=1 |
| Phase 5 الأصليتان | محليًا 208 PASS +4 SKIP؛ Docker 208 PASS +4 SKIP |
| trusted-edge السابقة | 46 PASS محليًا و46 PASS داخل Docker |
| reconstruction-boundary السابقة | 38 PASS محليًا و38 PASS داخل Docker |
| soft spots الجديدة | 20 PASS /40 FAIL محليًا، والمثل داخل Docker |
| أنواع JSON | 2 PASS /8 FAIL محليًا، والمثل داخل Docker |
| Phase 5 project داخل Docker | 115 PASS |
| Ruff / pip check | exit=0 محليًا؛ pip check داخل الصورة exit=0 |

الاختبارات الإضافية منفصلة: [soft spots](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/test_phase5_soft_spots.py>) و[أنواع JSON](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/test_phase5_typed_claims.py>). تقبل اختبارات التقرير الرفض أو تخزين القيم المعاد بناؤها الصحيحة، وتقرأ النتائج بعد commit وSession جديدة. توجد ضوابط ناجحة لحكم النافذة الكامل والmetadata والميزانية وإعادة بناء القرار؛ لم تُغيّر توقعات الاختبارات القديمة.

| نتائج JUnit | PASS | FAIL | SKIP | الدليل |
|---|---:|---:|---:|---|
| boundaries.xml | 12 | 1 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/boundaries.xml>) |
| container-phase5-project.xml | 115 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/container-phase5-project.xml>) |
| container-phase5.xml | 208 | 0 | 4 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/container-phase5.xml>) |
| container-reconstruction.xml | 38 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/container-reconstruction.xml>) |
| container-soft-spots.xml | 20 | 40 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/container-soft-spots.xml>) |
| container-trusted-edges.xml | 46 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/container-trusted-edges.xml>) |
| container-typed-claims.xml | 2 | 8 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/container-typed-claims.xml>) |
| corrected-review.xml | 70 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/corrected-review.xml>) |
| decimal-stored.xml | 2 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/decimal-stored.xml>) |
| decimal-zero.xml | 4 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/decimal-zero.xml>) |
| determinism.xml | 95 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/determinism.xml>) |
| final-matrix.xml | 46 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/final-matrix.xml>) |
| hypothesis-trust.xml | 68 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/hypothesis-trust.xml>) |
| independent.xml | 73 | 1 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/independent.xml>) |
| live-http.xml | 5 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/live-http.xml>) |
| lossless.xml | 62 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/lossless.xml>) |
| migration-backfill.xml | 2 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/migration-backfill.xml>) |
| network.xml | 7 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/network.xml>) |
| phase2-review.xml | 42 | 0 | 3 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase2-review.xml>) |
| phase3-collection.xml | 10 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase3-collection.xml>) |
| phase3-followup.xml | 7 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase3-followup.xml>) |
| phase3-review.xml | 56 | 0 | 2 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase3-review.xml>) |
| phase4-followup.xml | 15 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase4-followup.xml>) |
| phase4-review.xml | 170 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase4-review.xml>) |
| phase5-boundary.xml | 34 | 0 | 4 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase5-boundary.xml>) |
| phase5-independent.xml | 174 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase5-independent.xml>) |
| postgres-executed.xml | 108 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/postgres-executed.xml>) |
| project.xml | 1240 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/project.xml>) |
| reconstruction-boundary.xml | 38 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/reconstruction-boundary.xml>) |
| remediation.xml | 75 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/remediation.xml>) |
| soft-spots.xml | 20 | 40 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/soft-spots.xml>) |
| trusted-edges.xml | 46 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/trusted-edges.xml>) |
| typed-claims.xml | 2 | 8 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/typed-claims.xml>) |
| zero-acceptance.xml | 34 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/zero-acceptance.xml>) |

الـ13 SKIP لفروع SQLite لاختبارات خاصة بـPostgreSQL (SQL triggers/concurrency)؛ نظائر PostgreSQL نُفذت. لا يحسب deselected أو التجهيز أو محاولة Docker المنقطعة كنجاح. العد الخام الكامل: [كل حالة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/test-results.json>) و[الفشل وأدلته](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/failed-tests.json>)؛ الأوامر وأكوادها: [فهرس الأوامر](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/command-index.json>).

## 4. إصلاحات P5A-01 إلى P5A-06

| العيب السابق | النتيجة | الدليل |
|---|---|---|
| P5A-01 | PASS | كل حالات حذف evaluation handle وإخفاء TEST في development اجتازت budgets=0/1/3 مع رفض قبل كتابة القرار وصفر صفوف. |
| P5A-02 | PASS | تُرفض نسبة مقاييس الاستراتيجية A إلى specification B الحقيقية؛ ملكية evidence مفحوصة قبل الحفظ. |
| P5A-03 | PASS | المرشح بنفس hash وبلا validation يُرفض؛ يُختار المرشح المعاد بناؤه وتُكتب أدلته، لا بيانات transport المعدّلة. |
| P5A-04 | PASS للحالات السابقة | الحقول الستة المعدلة في المصفوفة الأصلية تُرفض. هذا لا يغلق فجوات النطاق، واكتشاف مصادر provenance، وأنواع JSON الجديدة P5B-01…03. |
| P5A-05 | PASS | API وفحص الاستبعاد يستخدمان [start,end) دون إضافة timeframe؛ اختبارات غياب الشمعة التالية/issue عند end اجتازت. |
| P5A-06 | PASS | تسلسل backtest_smoke → research_smoke → evaluation_smoke خرج 0 على قاعدة PostgreSQL جديدة، داخل التكامل وعلى Docker؛ الإصلاح اشتق key من validation أو aggregate نفسه. |

P5-01…P5-11 وP5F-01…P5F-08 نجحت في صيغ اختباراتها السابقة: الدقة العشرية، comparability والنسخ الاختيارية، exclusion accounting، رفض float، validation-only، prechecks، حتمية UTC وhash، provenance الحالي، النسخ المركبة وas_of. لا تعني هذه النتائج أن المسارات الجديدة الموثقة أدناه قد غُطيت بتلك الأمثلة؛ لم يُعد فتح عيب بمجرد التخمين.

## 5. العيوب الحالية القابلة للإعادة

### P5B-01 — نافذة صلاحية يحددها المستدعي تخفي عيوب التجربة المستشهدة

- الخطورة: **High**. المواضع: [app/evaluation/trusted.py:1241](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1241>)، [app/evaluation/trusted.py:1274](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1274>)، [app/evaluation/trusted.py:1406](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1406>).
- الأساس: القسم 11 من طلب المراجعة يوجب أن تحدد أدلة التجربة نافذة الصلاحية المقبولة؛ وعقد Phase 5 §§8،16،23.1 يربط أحكام الصلاحية بالأدلة.
- الإعادة: ابنِ تجربة validation محفوظة لنافذة [06:00,12:00) وست شمعات. سجّل WARNING أو REJECTED عند 06:00، أو احذف شمعة 06:00 من قاعدة QA. تحقق أن الحكم الكامل IMPERFECT أو UNUSABLE. غيّر قسم suitability وحده إلى الحكم الحقيقي لنافذة [07:00,12:00) أو [07:00,13:00)، مع إبقاء aggregate/ranking وfilters والاستشهادات للتجربة الأصلية. استدع persist_report، ثم commit وSession جديدة.
- المتوقع: رفض عدم تطابق نطاق الحكم مع أدلة التجربة، أو إعادة الحكم من النافذة المحفوظة الكاملة. يجب ألا يُحسن المستدعي صلاحية التجربة بتضييق أو إزاحة النافذة.
- الفعلي: يُحفظ USABLE بلا استشهاد بمشكلة البيانات، وتبقى experiment/evaluation IDs الأصلية، ويجتاز verify_report. أعيدت الحالات الثلاث عبر نافذتين وشكلي التقرير aggregate/ranking-only على المحركين وداخل Docker.
- الأثر المحدد: الحكم صحيح للنافذة الأصغر، لكنه لا يصف التجربة الكاملة التي يبني عليها التقرير أرقامه. لم تُصطنع شمعات، ولم تُغيّر عوائد التجربة؛ الخلل في ربط نطاق حكم الصلاحية بأدلتها.
- الاختبارات: `test_suitability_window_cannot_flatter_the_same_persisted_experiment`؛ **48 FAIL** عبر المحركين والتنفيذين المحلي والحاوية.
- المطلوب من Claude: اربط كل حكم suitability بالتجربة/التقييم الذي يصفه، واشتق series و[start,end) من الصفوف. أبقِ الاستعلام المستقل عن نافذة حرة واضحًا ومنفصلًا عن الحكم على تجربة أخرى.

### P5B-02 — أدلة provenance لا تدخل في ميزانية TEST أو حد as_of

- الخطورة: **High**. المواضع: [app/evaluation/trusted.py:985](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:985>)، [app/evaluation/trusted.py:991](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:991>)، [app/evaluation/trusted.py:1004](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1004>)، [app/evaluation/trusted.py:1290](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1290>)، [app/evaluation/trusted.py:1407](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1407>).
- الأساس: عقد Phase 5 §10 يرفض تقريرًا يعتمد على TEST عند استنفاد الميزانية؛ §§11 و22 وطلب تدقيق جميع الأقسام يوجبان حصر الزمن والأدوار من كل الأدلة المحفوظة.
- الإعادة: أنشئ تقييم TEST مؤهلًا محفوظًا، واستنفد budget=0/1/3. حلّ provenance كاملًا لتقييم validation وتقييم TEST؛ السلسلة تحمل split_role=test وverdict وperiod_end. أنشئ تقريرًا بvalidation aggregate وهذه السلاسل، ثم تقرير provenance-only، ومرر uses_test_evidence=False. اختبر أيضًا ميزانية 100 وas_of=12:00 مع تضمين TEST المنتهي عند 18:00. احفظ ثم اقرأ في Session جديدة.
- المتوقع: رفض test_budget_exceeded قبل INSERT في حالات الميزانية؛ ورفض as_of_precedes_evidence في الحالة الزمنية، وصفر صفوف جديدة.
- الفعلي: تُحفظ تقارير تحتوي تفاصيل تقييم TEST ونتيجته رغم استنفاد الميزانية. كما يُحفظ تقرير مؤرخ 12:00 يتضمن نتيجة تنتهي 18:00. verify_report=True؛ الاستشهادات العليا لا تشمل IDs الموجودة في سلسلة TEST. اكتشاف العلاقات يجمع aggregates وranking فقط، بينما إعادة حل provenance لا تُضيف مصادرها إلى roles/hashes/latest_evidence_at.
- الأثر المحدد: تجاوز مؤكد لسياسة ميزانية الأدلة ولصدق التاريخ المسجل، حتى مع وجود سجل TEST الحقيقي. ليس ادعاء أن مجرد قراءة endpoint provenance يجب أن تزيد عدادًا؛ الإعادة تخص كتابة تقرير يعتمد على النتيجة.
- الاختبارات: `test_held_out_provenance_evidence_cannot_escape_report_budget`, `test_provenance_evidence_bounds_report_as_of`؛ **32 FAIL** عبر المحركين والتنفيذين المحلي والحاوية.
- المطلوب من Claude: أدخل مصادر كل سلسلة provenance المحلولة في TrustedEvidence قبل التحقق من الميزانية والزمن، ووسّع العلاقات العكسية من التجارب. وحّد الاستشهادات مع المصادر الفعلية، ثم تحقق من عدم كتابة أي صف عند الرفض.

### P5B-03 — المساواة بين قواميس Python تسمح بتغيير أنواع العدادات في JSON

- الخطورة: **Medium**. المواضع: [app/evaluation/trusted.py:424](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:424>)، [app/evaluation/trusted.py:975](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:975>)، [app/evaluation/report.py:417](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:417>).
- الأساس: عقد Phase 5 §§11 و23.1 يطلب payload canonical مطابقًا للأدلة وإعادة تجميع هيئة التقرير، لا مجرد hash صحيح فوق claim مختلف.
- الإعادة: ابنِ تقريرًا حقيقيًا ثم بدّل candidate_count أو included_count من 1 إلى True، أو excluded_count من 0 إلى False؛ واختبر candidates_compared= True في تقرير ranking. assert أن القاموسين متساويان في Python وأن canonical_json مختلف. احفظ واقرأ من Session جديدة.
- المتوقع: رفض نوع الحقل غير المطابق، أو تخزين العدد الصحيح المعاد بناؤه فقط.
- الفعلي: تُحفظ true/false بدل 1/0، ويتغير canonical JSON والhash عن التقرير المشتق الصحيح بينما verify_report=True. السبب أن True==1 وFalse==0 تجعل مقارنات dict تتجاوز اختلاف النوع. نجح اختبار التحكم للقرار: rebinding يكتب int الصحيح فيه.
- الأثر المحدد: خلل مؤكد في نوع العدادات والحتمية وصحة عقد JSON؛ لا ندّعي تغيير مقدار العائد أو ترتيب المرشحين بهذه الحالة.
- الاختبارات: `test_reconstruction_preserves_exact_json_types_not_python_loose_equality`؛ **16 FAIL** عبر المحركين والتنفيذين المحلي والحاوية.
- المطلوب من Claude: اكتب الهيئة المعاد بناؤها أو قارن canonical JSON/بنية صارمة الأنواع بعد التحقق من الحقول. لا تكتفِ بمساواة dict حين يجب التمييز بين bool وint.


سجلات الإعادة المحلية: [soft spots](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/soft_spots_database/soft-spots.log>) و[JSON types](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/typed_claims_database/typed-claims.log>). إعادة الحاوية: [soft spots Docker](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/docker_reduced_retry/docker-soft-spots.log>) و[JSON Docker](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/docker_reduced_retry/docker-typed-claims.log>). الحالات الفاشلة الحالية نفسها تكررت على SQLite/PostgreSQL محليًا وداخل الحاوية؛ بياناتها اصطناعية.

## 6. تدقيق reconstruction والحقول التي يحددها المستدعي

مسارا الكتابة الإنتاجيان هما [app/evaluation/report.py:503](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:503>) و[app/evaluation/selection.py:791](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/selection.py:791>)؛ يستدعيان reconstruct_report/reconstruct_decision قبل add/flush. لم يُكتشف مسار إنتاجي ثالث يكتب الجدولين دون استدعاء reconstruction. جرى حصر **37 حقلًا mapped** ومصدر كل منها في [تدقيق جميع حقول الجدولين](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/trusted-boundary-audit.json>).

المعالجة الصحيحة: القرار يكتشف تقييمات التجارب بالعلاقات العكسية، يتحقق من ملكية الأدلة، يقارن المرشح بعنصر الترتيب ويعيد ربط المتغيرين بالمخرجات الموثوقة. التقرير يعيد تجميع الجسم، والأحكام والسلاسل يعاد قراءتها. ما بقي غير مكتمل: نطاق حكم suitability ما زال اختيار المستدعي، ومصادر السلاسل لا تصل إلى accumulator، ومساواة dict ليست مقارنة JSON صارمة.

| الحقل/المجموعة | النتيجة المحددة |
|---|---|
| top-level filters وversions.code_version | PASS كـmetadata خاملة: تغييرات تحمل قيمًا مضللة لـrole/count/ranking لم تغير metrics/ranking/suitability/provenance/citations أو قراءة ledger؛ قد تغير الوصف والhash فقط كما هو موثق |
| overrides الخاصة بأعمدة filters/code_version | بقيت metadata؛ لم تغير المصادر أو الحسابات في الاختبار |
| decision metadata | system/human وreason_note شبيه JSON لم يغيّر الأدلة أو criterion/selection_hash/count؛ القرار نفسه فعل caller-owned موثق، وليس مقياسًا مشتقًا |
| uses_test_evidence | التصريح الصريح يُحترم، وmetadata لا تعطل رفض TEST المكتشف؛ العيب P5B-02 في اكتشاف قسم مختلف |
| suitability window | FAIL: النافذة الأصغر أو المزاحة حسنت الحكم مع إبقاء أدلة التجربة؛ P5B-01 |
| provenance | تفاصيل السلسلة يعاد حلها، لكن مصادرها غائبة عن حساب الأدوار/الزمن؛ P5B-02 |
| payload/hash | hash يثبت اتساق الجسم المخزّن مع نفسه؛ لا يثبت توافقه مع المصدر أو أنواع الحقول؛ P5B-03 |

هذه النتائج تخص خدمات Python المدعومة وكتابة التقارير. لا تدّعي endpoint كتابة عامًا، أو تجارة حقيقية، أو تزويرًا في الأسعار الأصلية. الاستعلام المستقل عن صلاحية نافذة حرة يظل ميزة مشروعة؛ الخلل عندما تُستعمل نافذة مختلفة للحكم على نفس التجربة المستشهدة.

## 7. الأوامر وPostgreSQL

البيئة: Windows/Python 3.11.9، PostgreSQL 16.10 محليًا على loopback؛ نسخة الصورة PostgreSQL 16.15 وPython 3.12.14 متحققة في سجلات version. كل قواعد البيانات والـclusters أُنشئت لهذه المراجعة وحدها. لم تُستعمل قاعدة مستخدم أو production.

شُغلت أوامر الاختبارات من snapshot، وأوامر الإدارة من جذر المستودع. runners تضبط DATABASE_URL وATLAS_TEST_DATABASE_URL لقواعدها القابلة للإتلاف. أمثلة وأسماء التنفيذ الدقيقة محفوظة في command-index؛ الأوامر القابلة للإعادة:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5_reacceptance/run_regressions.py
.venv/Scripts/python.exe reports/evidence/phase5_reacceptance/run_soft_spots.py
.venv/Scripts/python.exe reports/evidence/phase5_reacceptance/run_typed_claims.py
```

```text
python -m pytest --junitxml=../evidence/phase5_reacceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase5_reacceptance/coverage.json
python -m ruff check .
python -m pip check
python -m pytest -m network -rs --junitxml=../evidence/phase5_reacceptance/network.xml
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

المشروع وRuff وpip/network والترحيلات خرجت 0. soft-spots وtyped-claims خرجا 1 بسبب assertions الموثقة؛ exit=0 للـrunner يعني اكتمال الجمع والتنظيف ولا يحول pytest FAIL إلى PASS. يُفضّل نسخ أدوات QA إلى مجلد أدلة جديد قبل إعادة التنفيذ حتى تبقى الأدلة الحالية محفوظة.

PostgreSQL: نجحت 108 حالات integration، chain up/check/down/up، append-only وFK/RESTRICT وrollback والمراجع المركبة. أثبتت فحوص migration بقاء بيانات المراحل السابقة وذرية فشل migration المحقون عمدًا (exit=1 المتوقع ثم نجاح إعادة الترقية). نجحت إعادة تكوين payload/hash والقرار بعد Session وعملية جديدة وrestart فعلي. الأدلة: [integration](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/postgres-executed.xml>)، [survival/atomicity](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase5_restart_database/phase5-migration-survival.log>)، [restart](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase5_restart_database/phase5-reconstruct-after-restart.log>)، [HTTP/TCP SQLite](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/phase5-sqlite-http.log>).

## 8. Docker والذاكرة

بُنيت الصورة `atlas-qa-p2-db326971:37b740d` من snapshot الدقيق **بـ--no-cache**؛ exit=0 في 98.59 ثانية. نجحت pip check وlock consistency وLinux markers وnon-root atlas وCompose health والترحيلات. [سجل البناء](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/docker-build.log>) و[المحاولة الأولى](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/docker-first-attempt.json>).

```text
docker build --no-cache --progress=plain -t atlas-qa-p2-db326971:37b740d .
docker run --rm atlas-qa-p2-db326971:37b740d pip check
docker compose --project-name atlas-qa-p2-e0daab61 --file <exact-snapshot/docker-compose.yml> up -d --build --wait --wait-timeout 180
```

المحاولة الأولى توقفت عند docker-phase5-independent: **112.3 MiB** أقل ذاكرة حرة، وثلاث قراءات متتالية أقل من384 MiB، ثم حاجز QA أوقف حاوية API وحدها وخرج الأمر137. لا نصنف ذلك فشلًا في المنتج؛ لا JUnit مكتمل لتلك المحاولة، ولا نجاح مفترض من نقاط التقدم. لم نُعطّل أي آلية حماية للمضيف.

بعد اكتمال المضيف وتعافي الذاكرة أُنشئ مشروع Compose جديد واستُعملت الصورة التي بُنيت نظيفًا نفسها. فُصلت السجلات في [المحاولة المخففة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/docker_reduced_retry/docker-acceptance.json>). اجتازت المصفوفات السابقة، وتسلسل النشر على قاعدة جديدة (الأوامر الثلاثة exit=0)، وHTTP/TCP وrestart/reconstruction وغياب كلمة المرور الاصطناعية في logs/health/info. أعادت الاختبارات الجديدة **48 FAIL** داخل الحاوية، ولذلك reduced acceptance FAIL. [evaluation smoke](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/docker_reduced_retry/docker-clean-evaluation-smoke.log>)، [restart](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/docker_reduced_retry/docker-phase5-restart-reconstruction.log>)، [logs](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/docker_reduced_retry/docker-final-logs.log>).

**Full historical Docker: BLOCKED.** BLOCKED بسبب حد الذاكرة الفعلي؛ لم تُحسب أي حالة غير منفذة PASS. القرار المتعلق بتشغيلها اتخذ بعد فحوص Phase 5 من قياس الذاكرة الحالية، ومحفوظ في manifest؛ لم نستعمل نتائج المطور أو جولة سابقة بدل تشغيل حالي. نتائج Phase 1–4 الكاملة على المضيف موجودة، وفحوص collector/Phase 3 القصيرة في محاولة Docker الأولى ليست بديلًا عن المجموعة التاريخية الكاملة.

توضح [سياسة التشغيل والذاكرة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/docker-orchestration-note.txt>) الترتيب والحدود؛ الفهرس الموحد يحفظ كل command/exit والمشروع ومسار السجل. جميع حاويات وأحجام Compose التابعة للمراجعة أزيلت، وجميع clusters أوقفت و.env المؤقت أزيل: [الفحص النهائي](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/final-verification.json>).

## 9. الانحدار السابق والأمن والقيود

Phase 1–4: اجتازت ضوابط logging/redaction وHTTP، وmarket data/ExactDecimal/SignedExactDecimal وsigned zero، وdeterminism/look-ahead، وhypothesis/specification trust وTEST lifecycle وappend-only؛ التشخيصات التاريخية أدناه ظلت FAIL خامًا. التغطية العامة 92%، وهي وصف للقياس لا برهان على كفاية حد الثقة.

التشخيصات التاريخية الحالية عددها **2**:

- raw-Decimal في JSON: TypeError بدل StatementError المتوقعة في اختبار سابق؛ مسارات backtest والstrategy لم تتغير من النسخة السابقة، وليس عيب Phase 5 جديدًا.
- test_no_order_routes: افتراض قديم لثلاث routes فقط؛ الواجهات المضافة GET موثقة، وفحوص الواجهة read-only مستقلة. لا نعتبره إتاحة تداول.

التفصيل والنسبة للكود السابق: [الأدلة التاريخية](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/historical-diagnostic-attribution.json>). النظام في الأسطح المختبرة simulation-only؛ الفحص المستقل لا يجد order/cancel/withdraw/transfer أو حقول اعتماد في facade العامة. اختبارات الشبكة السبعة عامة/read-only بلا credentials أو معاملات. [فحص الأمان](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/security-static-runtime.log>) و[الشبكة](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_reacceptance/network.log>).

حدود التقرير: بيانات اصطناعية صغيرة؛ ليس اختبار أداء أو إثبات ربح. لا نضيف authentication أو human approval أو delivery أو scheduling كشروط جديدة. التقرير لا يوافق على Phase 6؛ لم نرسل Telegram أو نشغّل CI ولم ندّع نجاحهما. حالة المجموعة التاريخية الكاملة داخل Docker مذكورة صراحة ولا تُستبدل بنتائج المضيف.

## 10. الإجراءات المطلوبة وقرار الإصدار

على Claude معالجة P5B-01…03 بالخطوات المحددة، وإعادة الاختبارات القديمة والجديدة دون تغيير توقعاتها. يجب ربط نافذة الصلاحية بالأدلة، وإدخال مصادر provenance في جميع ضوابط الميزانية والزمن والاستشهادات، ومنع مساواة bool/int من تمرير اختلاف canonical JSON. بعد ذلك يلزم إكمال أي بوابة Docker ما زالت BLOCKED على مضيف بذاكرة كافية.

**القرار النهائي: FAIL.** إصلاح الأمثلة الستة السابقة مثبت، لكن حدود الثقة ما زالت تسمح بحفظ تقارير تخالف معايير Phase 5. لم يُعدل تنفيذ Claude أو الاختبارات السابقة، ولم يُدفع أو يُدمج أي فرع. كُتب التقرير والأدلة فقط، والتقرير السابق محفوظ.
