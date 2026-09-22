# Atlas AI — Phase 5 Final Focused Independent Acceptance

## 1. القرار التنفيذي

**BLOCKED.** إصلاح P5E-01 والاختبارات المحلية مقبولان، لكن لا أوصي بإغلاق القبول النهائي قبل إكمال reduced Phase 5 Docker. لم يثبت عيب منتج إلزامي؛ العائق تشغيلي موثق.

**P5E-01: PASS** على SQLite وPostgreSQL 16: تقرير ranking-only، بلا aggregates وبلا provenance، يحفظ القوائم الخمس كاملة بما فيها CollectionRun المرتبط بالشموع، ثم يعيدها صحيحة في Session جديدة. جميع مصفوفات Phase 5 المستقلة السابقة نجحت دون تعديل: **532 PASS / 0 FAIL / 4 SKIP**.

العد الخام لجميع JUnit المكتملة: **PASS 2788 / FAIL 6 / SKIP 9 / BLOCKED 0**. المنفذ فعليًا 2794، والإجمالي مع الحالات المتخطاة 2803. هذه تنفيذات حالات، وتشمل تكرار المحركات والمنصات؛ ليست أسماء اختبارات فريدة. توجد **30 مجموعات بوابات BLOCKED** منفصلة عن عد حالات pytest. لا تُحتسب حالات التوقف الجزئي أو SKIP نجاحًا.

إخفاقات JUnit الخام موزعة إلى **2 تشخيصات تاريخية** و**4 إخفاقات لاختبار رصد جديد ذي افتراض خاطئ**؛ **صفر عيوب منتج إلزامية** مصنفة. لم تحذف نتائج FAIL ولم تتحول إلى PASS. تفاصيل التصنيف في §9.

الدليل: [test-results.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/test-results.json>)، [failed-tests.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/failed-tests.json>)، [executed-commands.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/executed-commands.json>).

## 2. هوية المصدر وبيئة التنفيذ

| البند | النتيجة |
|---|---|
| HEAD المختبر | `2122b289f796c3480202a8eafc887de729d87d3a` |
| commit التنفيذ | `c7ece660daba45adb75931a9e1fc2048f90953e6` |
| السابق المختبر | `fb895565e75b49c282391ed05257b455f79eb7dd` |
| التنفيذ السابق | `c44b7a187afcb6eab7b9db8f5aa343b7d53fd632` |
| الفرع | `fix/phase1-qa-remediation` |
| working tree عند البداية | نظيف |
| التغييرات بعد التنفيذ | `docs/QA_HANDOFF.md` فقط؛ لا فرق runtime أو tests أو scripts أو migrations أو dependencies أو Docker/config |
| عزل المصدر | git archive للنسخة المذكورة؛ 150 ملفًا تحقق SHA-256 لها بعد التنفيذ |
| الاختبارات السابقة | 34 ملفًا مطابقًا لختم المراجعة السابقة حرفيًا بعد مراعاة بايتات Git الأصلية؛ لم تتغير توقعاتها |
| قواعد البيانات | PostgreSQL 16 محلي مؤقت، loopback وport عشوائي وcredentials صناعية؛ لا قاعدة مستخدم |
| نهاية العمل | تغييرات تقرير وأدلة QA فقط؛ لم يعدل التطبيق أو اختباراته، لا push ولا merge ولا Phase 6 |

التغييرات التنفيذية منذ c44b7a18 محصورة في `app/evaluation/trusted.py` و`app/tracking/provenance.py` وإضافة `tests/unit/test_phase5_lineage_citations.py`؛ لا migration أو تبعية جديدة. [implementation.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/implementation.diff>) و[later-commit.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/later-commit.diff>) و[version-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/version-verification.json>) و[environment.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/environment.json>) و[original-tests-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/original-tests-verification.json>) و[final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/final-verification.json>).

حُفظ التقرير السابق دون استبدال أدلته في [previous-report.md](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/previous-report.md>) و[previous-report.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/previous-report.json>). الأدلة الحالية منفصلة في `C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance`.

## 3. P5E-01 واكتمال القوائم الخمس

إعادة الإنتاج المستقلة: إنشاء research_history عبر الخدمات، ربط شموع مصدر validation بسجل CollectionRun، بناء candidate ثم ranking فقط، حفظ التقرير وcommit ثم قراءته من Session جديدة. التوقع: experiment_id وevaluation_id وconfig_hash وdataset_fingerprint وcollection_run_id. تحقق كذلك تطابق الأعمدة المفهرسة والجسم وverify_report/hash. النتيجة **PASS على المحركين**.

الاختبار الأصلي `test_ranking_only_complete_five_lists_from_persisted_rows` بقي دون تعديل؛ اجتازت حالات القوائم الخمس العشر. مصفوفة frozen-scope كاملة: 79 PASS، ومصفوفة freeze-trace: 4 PASS. الدليل: [frozen-scope.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/frozen-scope.xml>)، [frozen_scope_database/frozen-scope.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/frozen_scope_database/frozen-scope.log>)، [freeze-trace.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/freeze-trace.xml>).

## 4. تصفية lineage وتعريف المصدر المشترك

| الحالة المطلوبة | النتيجة المحلية على SQLite وPostgreSQL |
|---|---|
| A: تجربة وCollectionRun مطابق واحد | PASS؛ معرّف حقيقي محفوظ بعد fresh Session |
| B: عدة runs داخل النافذة | PASS؛ جميعها موجودة |
| C: مراجع مكررة | PASS؛ sorted/deduplicated، أرقام IDs تبقى integers |
| D: شموع لسوق/رمز/timeframe مختلف | PASS؛ اختبار كل محور بسجل شمعة آخر فعلي، لا run فارغ فقط |
| E: شموع قبل start أو بعد end | PASS؛ مستبعدة |
| F: شمعة عند end تمامًا | PASS؛ مستبعدة؛ النافذة نصف مفتوحة |
| G: غياب collection_run_id عن الشموع | PASS؛ قائمة فارغة، لا معرّف مختلق |
| H: معرّف run حقيقي لكن غير متعلق يقدمه المستدعي | PASS؛ citations_disagree وصفر AnalysisReport محفوظ |

الاختبارات الجديدة لهذه الحالات **22 PASS**؛ لم تغير منذ التنفيذ الأول. [test_phase5_lineage_acceptance.py](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/test_phase5_lineage_acceptance.py>)، [lineage.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/lineage.xml>)، [lineage_database/lineage.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/lineage_database/lineage.log>)، [lineage-test-design.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/lineage-test-design.json>).

**تعريف مشترك: PASS.** الدالة `candles_in_window` في provenance.py:113 هي استعلام الشموع الواحد؛ يستخدمها `_candle_links` وكذلك `collection_runs_for_window`. الأخيرة تأخذ IDs غير الفارغة، و`trusted_collection_runs_for_evidence` يطبقها على التجارب الموثوقة. تتطابق قوائم runs في resolver والاستشهادات لكل حالات الاختبار؛ لا تعريفين مختلفين للسوق أو النافذة. [focused-source-audit.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/focused-source-audit.json>).

## 5. دورة التجميد و§27.2

تتبع المصدر والتنفيذ يثبت التسلسل: إعادة بناء aggregate/ranking → التقاط provenance_scope من الأقسام → إدخال صفوف provenance → اكتشاف عكسي **مرة واحدة** → اشتقاق lineage → تثبيت final evidence وTrustedCitations → الجسم والاستشهادات → القيم المفهرسة والحراس والhash. لا مصدر محفوظ مأخوذ من snapshot سابق للاكتشاف.

الاختبار السابق الذي اعترض على استدعائي discovery ينجح الآن دون تعديل. اختبارات frozen-scope وfreeze-trace تتحقق كذلك من TEST roles/specification hashes في الحارس ومن تطابق الجسم والأعمدة والhash بعد Session جديدة. الرصد الجديد أثبت دخول collection_run_ids قبل بناء الجسم؛ افتراضه الإضافي بأن الحارس يتلقى dataclass كاملًا غير مطلوب وخاطئ كما في §9.

§27.2 باقٍ كما هو: نطاق **تغطية سلسلة provenance** يخص ما تستند إليه أقسام التقرير، بينما citations وbudget وas_of تقرأ الاتحاد النهائي بما فيه المكتشف عكسيًا. لا نعيد تعريف complete كضمان لتتبع تنفيذ كل شمعة. `TrustedReport.citations` نسخة قيم من citation block وليست نفس Python object حرفيًا؛ الاختبارات تثبت تطابق القيم المحفوظة، فلا اختلاف بيانات مثبت.

## 6. الإصلاحات السابقة وحدود الثقة

| العيب/الخاصية | النتيجة والدليل الحالي |
|---|---|
| P5A-01…P5A-06 | PASS؛ reconstruction-boundary، اختبارات إخفاء TEST وملكية المصدر/المرشح والنافذة وsmoke |
| P5B-01…P5B-03 | PASS؛ soft-spots وtyped-claims: exact experiment window، provenance budget/as_of، typed canonical JSON |
| P5C-01 | PASS؛ final-contract: اتحاد المراجع، ترتيب النقل، حتمية الهوية |
| P5D-01…P5D-03 | PASS؛ union-contract وfrozen-scope: الجسم والأعمدة، config/dataset، القوائم الخمس كمجموعات |
| P5E-01 | PASS؛ إعادة الإنتاج الأصلية واختبارات lineage المركزة |
| TEST budget / as_of | PASS؛ الحارس يقرأ roles/hash الموثوقين، وTEST المكتشف لا يختفي بحذف handle |
| ملكية specification/candidate/ranking | PASS؛ trusted-edge وreconstruction-boundary والرفض دون صفوف عند الخلاف |
| code_version | PASS؛ fallback/set/replace/remove لا يرث cache الخاص بـPhase 3 |
| report hash / ترتيب النقل | PASS؛ الحتمية عبر Session/process/restart؛ sorting لا يبدل ترتيب ranking.ranked الدلالي |

هذه إغلاق لحالات قابلة للتنفيذ وفق العقد؛ لا إعادة تصميم أو متطلبات قبول جديدة.

## 7. PostgreSQL وsmoke

اختبارات التكامل الأصلية شغّلت مع `ATLAS_PG_ALLOW_RESTART=1`. البيانات والحسابات اختُبرت على PostgreSQL نفسه، وليس استنتاجًا من SQLite. تحقق migration up/check/down/up، append-only، composite FK وRESTRICT وrollback، وبقاء بيانات المراحل السابقة، وإعادة بناء التقرير والتحقق من hash في عملية جديدة وبعد restart.

| الأمر/البوابة | exit | الدليل |
|---|---:|---|
| pg-version | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/boundaries_database/pg-version.log>) |
| pg-upgrade | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/boundaries_database/pg-upgrade.log>) |
| pg-check | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/boundaries_database/pg-check.log>) |
| pg-downgrade | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/boundaries_database/pg-downgrade.log>) |
| pg-upgrade-again | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/boundaries_database/pg-upgrade-again.log>) |
| phase5-migration-survival | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase5_restart_database/phase5-migration-survival.log>) |
| phase5-fresh-process | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase5_restart_database/phase5-fresh-process.log>) |
| phase5-reconstruct-after-restart | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase5_restart_database/phase5-reconstruct-after-restart.log>) |
| fresh-backtest-smoke | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/version_startup_database/fresh-backtest-smoke.log>) |
| fresh-research-smoke | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/version_startup_database/fresh-research-smoke.log>) |
| fresh-evaluation-smoke | 0 | [log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/version_startup_database/fresh-evaluation-smoke.log>) |

تسلسل smoke على قاعدة `atlas_qa_fresh_smoke` الجديدة: `python scripts/backtest_smoke.py` ثم `python scripts/research_smoke.py` ثم `python scripts/evaluation_smoke.py`، كلها exit 0، دون QA seeding بينها. تم إيقاف كل عناقيد المراجعة المؤقتة وعددها 30.

## 8. Docker والأمن

**قبول reduced Phase 5: BLOCKED. حالة harness الخام: BLOCKED. Full historical Docker: BLOCKED.** لم تُستخدم نتيجة Claude كدليل اجتياز. لم تنتج هذه المراجعة صورة Docker مكتملة ولم تنفذ أي حالة pytest داخل حاوية. محاولة البناء النظيف الأولى خرجت 1 قبل التهيئة لأن ملف Docker context كان مقفولًا؛ أمر docker version اللاحق خرج 0. المحاولة الثانية منعتها حماية الذاكرة عند 626.4 MiB < 1024 MiB. لذلك البناء وpip check داخل الصورة وCompose والصحة والترحيلات وsmoke وإعادة التشغيل داخل Docker كلها BLOCKED، ولا يُستخدم دليل المطور بدلًا منها.

أدلة المحاولة الأولى: [docker_reduced/docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/docker_reduced/docker-acceptance.json>) و[docker_reduced/docker-build.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/docker_reduced/docker-build.log>). تصنيف العائق: [docker-attempt-classification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/docker-attempt-classification.json>). القياسات اللاحقة: [docker-resource-observations.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/docker-resource-observations.json>). هذه محاولة بنية تحتية فاشلة وليست FAIL منتج. لم أغير إعدادات Docker أو أوقف برامج المستخدم.

حماية الذاكرة لم تعطل: preflight 1024 MiB، وإيقاف API الخاص بالمراجعة فقط عند ثلاث قراءات متتالية أقل من 384 MiB. التاريخي يتطلب احتياطًا تشغيليًا 1536 MiB قبل بدء المصفوفة الثقيلة؛ هذه سياسة سلامة للمضيف، لا متطلب RAM جديد للمنتج. أي ضغط ذاكرة مثبت يصنف BLOCKED، لا عيب منتج.

[docker_retry/docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/docker_retry/docker-acceptance.json>)، [image-source-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/image-source-verification.json>)، [dependency-lock-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/dependency-lock-verification.json>).

| الخطوة | الحالة الخام | exit | الدليل |
|---|---|---:|---|
| memory-preflight | BLOCKED | — | [manifest](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/docker_retry/docker-acceptance.json>) |

اختبارات الأمن المحلية والحاوية، حيث اكتملت، تفحص الواجهة العامة read-only، غياب order/balance/transfer capabilities وcredentials عن الواجهة المدعومة، `/info` simulation-only، وغياب السر الصناعي عن logs. لا تدّعي المراجعة أن مكتبة ccxt الأساسية sandbox. لا معاملات مالية ولا حساب تداول مستخدم. لم يرسل إشعار خارجي؛ لا قناة إرسال ضمن نطاق الطلب الحالي.

## 9. التشخيصات الظاهرة وحدود الاختبارات

| JUnit | الحالة الفاشلة كما نُفذت | التصنيف |
|---|---|---|
| boundaries.xml | `test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]` | تشخيص تاريخي غير مانع |
| independent.xml | `test_no_order_routes` | تشخيص تاريخي غير مانع |
| lineage.xml | `test_lineage_joins_before_final_body_and_write_guard[sqlite-False]` | خطأ افتراض في اختبار الرصد الجديد |
| lineage.xml | `test_lineage_joins_before_final_body_and_write_guard[sqlite-True]` | خطأ افتراض في اختبار الرصد الجديد |
| lineage.xml | `test_lineage_joins_before_final_body_and_write_guard[postgres-False]` | خطأ افتراض في اختبار الرصد الجديد |
| lineage.xml | `test_lineage_joins_before_final_body_and_write_guard[postgres-True]` | خطأ افتراض في اختبار الرصد الجديد |

- `test_no_order_routes`: allowlist قديمة من Phase 1 لا تشمل مسارات research GET المصرح بها. الاختبارات الأحدث تثبت أن المسارات الجديدة read-only؛ لم يعدّل الاختبار القديم.
- raw Decimal داخل `Strategy.parameters`: خارج عقد JSON المخزن؛ الرفض يحدث TypeError قبل تغليف StatementError الذي يتوقعه الاختبار التاريخي. ليست خسارة لدقة القيم ضمن العقد.
- اختبار الرصد الجديد `test_lineage_joins_before_final_body_and_write_guard`: كتبتُ فيه مقارنة dataclass كاملة؛ `persist_report` في report.py:507 يمرر للحارس projection يحتوي roles/specification_hashes فقط، وهذا كافٍ للميزانية. عدم وجود experiments/evaluations/latest في **مدخل ذلك الحارس** لا يعني فقدانها من التقرير. فحوص as_of منفصلة، والاختبارات السابقة تتحقق من الـprojection والجسم والhash. حفظت الملف والنتائج الفاشلة دون تعديل أو حذف أو xfail أو تجاوز الاختبار. الإخفاق من تصميم أداة المراجع، ولا يلزم Claude تغيير التنفيذ لتحقيق مساواة غير مطلوبة.

حد lineage مقبول كما توضحه `docs/QA_HANDOFF.md` §20.7(4): هي runs قد تكون ساهمت ضمن series/window، لا إثبات per-candle execution إذا استعمل المحرك subset. لا أطلب تتبعًا لا تدعيه Phase 3/5. استُبعدت السلاسل والنوافذ غير المتعلقة ولم تختلق runs. النصوص التاريخية العامة عن complete تُقرأ مع هذا التحديد الصريح؛ لم يثبت overclaim جديد في payload.

## 10. أعداد الحالات والأوامر الفعلية

المضيف: {'PASS': 2788, 'FAIL': 6, 'SKIP': 9, 'executed': 2794}. الحاوية: {'PASS': 0, 'FAIL': 0, 'SKIP': 0, 'executed': 0}. network منفصل عن الاختبارات الحتمية؛ لا تُستنتج صحة المنتج من توافر exchange وحده. Ruff وpip check مسجلان بأوامرهما ومخرجاتهما، ولا يضافان إلى عد pytest.

| المصفوفة | PASS | FAIL | SKIP | الدليل |
|---|---:|---:|---:|---|
| boundaries.xml | 12 | 1 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/boundaries.xml>) |
| corrected-review.xml | 70 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/corrected-review.xml>) |
| decimal-stored.xml | 2 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/decimal-stored.xml>) |
| decimal-zero.xml | 4 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/decimal-zero.xml>) |
| determinism.xml | 95 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/determinism.xml>) |
| final-contract.xml | 52 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/final-contract.xml>) |
| final-matrix.xml | 46 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/final-matrix.xml>) |
| freeze-trace.xml | 4 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/freeze-trace.xml>) |
| frozen-scope.xml | 79 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/frozen-scope.xml>) |
| hypothesis-trust.xml | 68 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/hypothesis-trust.xml>) |
| independent.xml | 73 | 1 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/independent.xml>) |
| lineage.xml | 22 | 4 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/lineage.xml>) |
| live-http.xml | 5 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/live-http.xml>) |
| lossless.xml | 62 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/lossless.xml>) |
| migration-backfill.xml | 2 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/migration-backfill.xml>) |
| network.xml | 7 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/network.xml>) |
| phase2-review.xml | 42 | 0 | 3 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase2-review.xml>) |
| phase3-collection.xml | 10 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase3-collection.xml>) |
| phase3-followup.xml | 7 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase3-followup.xml>) |
| phase3-review.xml | 56 | 0 | 2 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase3-review.xml>) |
| phase4-followup.xml | 15 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase4-followup.xml>) |
| phase4-review.xml | 170 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase4-review.xml>) |
| phase5-boundary.xml | 34 | 0 | 4 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase5-boundary.xml>) |
| phase5-independent.xml | 174 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/phase5-independent.xml>) |
| postgres-executed.xml | 108 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/postgres-executed.xml>) |
| project.xml | 1265 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/project.xml>) |
| reconstruction-boundary.xml | 38 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/reconstruction-boundary.xml>) |
| remediation.xml | 75 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/remediation.xml>) |
| soft-spots.xml | 60 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/soft-spots.xml>) |
| trusted-edges.xml | 46 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/trusted-edges.xml>) |
| typed-claims.xml | 10 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/typed-claims.xml>) |
| union-contract.xml | 35 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/union-contract.xml>) |
| version-startup.xml | 6 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/version-startup.xml>) |
| zero-acceptance.xml | 34 | 0 | 0 | [JUnit](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/zero-acceptance.xml>) |

جميع argv الفعلية، working directories، exit codes ومسارات logs محفوظة في [executed-commands.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/executed-commands.json>). مدخلات أوامر Docker عبر stdin محفوظة كـ`.stdin.py` بجوار logs. أما تشغيل المراجعة من جذر المشروع فكان:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/prepare_review.py
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/run_regressions.py
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/run_lineage.py
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/run_docker_after_host.py
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/run_docker_retry_focused.py
```

الـharness يسمح بحفظ pytest exit=1 المتوقع في التشخيصات بدل قطع بقية المراجعة؛ exit=0 للـharness لا يستبدل exit الداخلي. عُدّت النتائج من JUnit نفسها. [harness-results.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/harness-results.json>) و[local-commands.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/local-commands.json>) و[suite-coverage-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_lineage_acceptance/suite-coverage-verification.json>).

## 11. قرار القبول وما تبقى

**BLOCKED.** إصلاح P5E-01 والاختبارات المحلية مقبولان، لكن لا أوصي بإغلاق القبول النهائي قبل إكمال reduced Phase 5 Docker. لم يثبت عيب منتج إلزامي؛ العائق تشغيلي موثق.

لا توجد مهمة تصحيح إلزامية جديدة مثبتة للتطبيق. أي بوابات Docker موضحة BLOCKED تحتاج إكمالًا بذاكرة كافية قبل ادعاء اجتيازها. وحيث يكتمل reduced، يبقى تاريخي Docker المتعذر بضغط الذاكرة قيدًا معلنًا كما أجاز الطلب، لا FAIL منتج ولا ادعاء باجتياز التاريخي.

لم يعدّل كود Claude أو أي اختبار سابق، ولم يحصل push/merge أو بدء Phase 6. توقفت المراجعة عند تسليم هذا التقرير والأدلة.
