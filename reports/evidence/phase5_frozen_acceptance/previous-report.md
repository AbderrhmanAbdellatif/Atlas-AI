# Atlas AI — Phase 5 Final Independent Acceptance

## 1. القرار التنفيذي

**FAIL — لا أوصي بالقبول الرسمي لـPhase 5 بعد.** تم التحقق من إصلاح **P5C-01 في مساره الأصلي**: التقرير المختلط وprovenance-only ينجحان مع اتحاد المصادر الكامل، وتظل ميزانية TEST و`as_of` نافذتين. لكن ادعاء اتحاد واحد لجميع المسارات لا يزال غير صحيح: ثبتت ثلاثة عيوب متوسطة في اتساق الاستشهادات واكتمالها وترتيب نقلها. لا يوجد في هذه النتائج إثبات لتنفيذ تداول حقيقي أو تجاوز TEST budget أو حفظ metrics مزورة.

العد الخام من ملفات JUnit المكتملة: **PASS 3866 / FAIL 31 / SKIP 13 / BLOCKED 0 داخل JUnit**؛ نُفّذت **3897** حالة، والمجموع مع SKIP هو **3910**. وبشكل مستقل، توجد **0 بوابات تحقق BLOCKED** موضحة في قسم Docker. لا تجمع بوابات التشغيل مع حالات pytest وكأنهما الوحدة نفسها. الاختبارات التي قوطعت دون JUnit لا تُحتسب PASS ولا يُخمن عددها. إعادة التنفيذ على المحركات/المنصات تُحسب تنفيذات منفصلة، لا أسماء فريدة.

إخفاقات JUnit موزعة إلى **20** تنفيذًا للعيوب الإلزامية الثلاثة، **3** تشخيصات تاريخية، **5** توقعات قبول لا تحقق تغطية provenance الكاملة، و**3** حالة حذف متغير الإصدار بعد تخزينه في cache. تبقى جميعها FAIL في الأعداد الخام؛ تفسير الأثر لا يغير نتائج الاختبارات.

الأدلة الحالية فقط، جُمعت في `2026-09-22T17:47:05.084220+00:00`: [test-results.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/test-results.json>)، [failed-tests.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/failed-tests.json>)، [executed-commands.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/executed-commands.json>). التقرير السابق محفوظ قبل استبداله: [previous-report.md](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/previous-report.md>) و[previous-report.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/previous-report.json>).

## 2. هوية المصدر

| البند | النتيجة |
|---|---|
| HEAD المختبر | `90c7157c9b3299ca61af6dc1f1969284796f28b4` |
| implementation | `38637cf1cda289316901b1804afa3ee9f92d535d` |
| implementation السابق | `05a53c1bf8b83874f9e29d0a3d9cca67db68b62d` |
| HEAD المختبر سابقًا | `bbd6331657984f4fcdfa9aaed04bf4cdfa157123` |
| الفرع | `fix/phase1-qa-remediation` |
| الشجرة عند البداية | نظيفة |
| الفرق بعد implementation | سطر واحد في docs/QA_HANDOFF.md فقط |
| app/tests/scripts/migrations/dependencies/Docker/runtime/CI بعد implementation | لا اختلاف |
| مصدر التنفيذ | snapshot من git archive للـHEAD؛ 149 ملفًا تحققت بصمتها |
| الاختبارات القديمة | 31 ملف QA مطابق للبايتات المختومة سابقًا؛ جرى تنفيذها جميعًا على المضيف |
| تعديلات المراجع | التقرير والأدلة وsnapshot فقط؛ لا تعديل للتنفيذ أو الاختبارات القديمة؛ لا push/merge/Phase 6 |

قُرئت docs/phase-5.md وQA_HANDOFF والتقرير السابق. التغيير التنفيذي منذ implementation السابق محصور في `app/evaluation/report.py` و`app/evaluation/trusted.py`، مع اختبار مشروع جديد `test_phase5_citation_union.py` وتوثيق. أُضيف ملف مستقل واحد من 35 حالة لاختبار المخاطر المحددة؛ لم يعدل بعد أول تشغيل.

الإثبات: [version-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/version-verification.json>)، [implementation.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/implementation.diff>)، [later-commit.diff](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/later-commit.diff>)، [original-tests-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/original-tests-verification.json>)، [suite-coverage-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/suite-coverage-verification.json>)، [new-test-design.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/new-test-design.json>)، [final-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/final-verification.json>)، [final-git-status.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/final-git-status.log>).

## 3. نتائج شروط القبول

| الشرط | الحالة | الدليل/الحد |
|---|---|---|
| P5C-01 الأصلي | PASS | final-contract السابقة: 52 PASS على المضيف، بما فيها حالات provenance الثماني التي فشلت سابقًا |
| mixed/provenance-only واتحاد القوائم الخمس | PASS للحالات المحددة | validation + TEST، سلسلتان كاملتان، مجموعتا collection runs؛ fresh Session يتحقق من IDs/config/fingerprints/run IDs وhash وverify_report والميزانية |
| TEST budget وas_of | PASS | رفض الميزانية المستنفدة والتوقيت المبكر مع صفر AnalysisReport؛ TEST لا يسقط من الأدوار أو ledger أو latest evidence |
| اتحاد واحد عبر جميع مسارات التقرير | FAIL | P5D-01 وP5D-02 أدناه |
| عكس aggregates/suitability/provenance وتكرار chains | PASS | canonical body/hash لا يتغيران؛ chains المكررة تُدمج |
| ترتيب citation IDs | PASS | عكس experiment/evaluation IDs يُستبدل بالقيم الموثوقة المرتبة |
| ترتيب كل قوائم citation transport | FAIL | P5D-03؛ عكس القوائم الثلاث الأخرى يرفض نفس المصادر |
| ranking.ranked | محفوظ | لا يعاد ترتيبه في التعديل؛ ترتيب التصنيف الدلالي واختباراته السابقة باقية |
| code_version | PASS للمسار المطلوب؛ قيد منفصل | تعيين stamp بعد import واستبداله يعملان؛ spoofing لا يتحكم في القيمة؛ إزالة stamp قد تعيد cache قديمًا |
| P5B-01 suitability | PASS | exact window فقط للتجربة؛ narrower/wider/shifted ترفض؛ الاستعلام الحر يقبل نافذة حرة |
| typed JSON | PASS | counters تظل int؛ True/False لا تستبدل 1/0؛ Decimal strings وnull وفحص عدم float ضمن الانحدار؛ الحفظ من reconstructed body |
| reconstruction/write paths | تدقيق مكتمل مع عيوب citation | 37 عمودًا مصنفًا؛ لم يثبت مسار آخر لحفظ metrics أو roles مزورة |

الجديد: [test_phase5_union_contract.py](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/test_phase5_union_contract.py>)، [union_contract_database/union-contract.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/union_contract_database/union-contract.log>)، [union-contract.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/union-contract.xml>)، وإعادة SQLite المركزة [union-focused.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/union-focused.log>). تبقى نتائج التقرير القديم منفصلة؛ لم تُنقل أي PASS منه إلى هذه الجولة.

## 4. العيوب الإلزامية القابلة للإعادة

### P5D-01 — عمود تقييمات التقرير يخالف body بعد اكتشاف العلاقة

**Medium.** الموضع: [app/evaluation/trusted.py:1055](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1055>)، [app/evaluation/trusted.py:1083](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/trusted.py:1083>)، [app/evaluation/report.py:576](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:576>) و[app/evaluation/report.py:606](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:606>).

1. إنشاء experiment محفوظ له evaluation validation صالح.
2. بناء aggregate من `(experiment, None)` ثم تقرير من هذا aggregate دون provenance. هذا مسار مدعوم؛ الاكتشاف العكسي مسؤول عن العثور على evaluation.
3. `reconstruct_report` يجد evaluation في evidence؛ `persist_report` ينجح ثم commit.
4. قراءة التقرير من Session جديدة: **payload.citations.evaluation_ids = [evaluation_id]** بينما **cited_evaluation_ids = []**.

المتوقع: نفس الاتحاد في guard evidence وbody والأعمدة. الفعلي: snapshot للاستشهادات يُنشأ قبل `discover_related_evidence`، ثم body يُبنى من accumulator بعد توسيعه. أثره نقص metadata المفهرسة والتناقض في سجل التدقيق؛ body نفسه يتضمن المعرف. لم نثبت تجاوز ميزانية. لم يصل هذا الاختبار إلى assertion الأخير لـverify_report بعد إخفاق تطابق الأعمدة، ولذلك لا يُدّعى نجاح ذلك assertion.

اختبار الإعادة: `test_reverse_discovered_evaluations_have_identical_body_and_column_union` مع `with_chain=False`؛ SQLite وPostgreSQL فشلا. شاهد `UNION_WITNESS` يسجل body/column/guard IDs. المطلوب من المطور: تثبيت الاتحاد بعد اكتمال الاكتشاف، واشتقاق body والأعمدة والحراس منه دون snapshots زمنية مختلفة.

### P5D-02 — ranking-only يسقط config hashes وdataset fingerprints

**Medium.** الموضع: [app/evaluation/report.py:341](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:341>) و[app/evaluation/report.py:355](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:355>)؛ عقد docs/phase-5.md §26.1 يربط القوائم الخمس بنفس المصادر الموثوقة، ومنها ranking/candidates.

1. إنشاء candidate وranking من validation محفوظة لها config_hash وdataset_fingerprint معروفان.
2. بناء `ReportKind.SELECTION_RANKING` من ranking فقط، دون aggregate/provenance إضافي.
3. حفظ التقرير وقراءته من Session جديدة.
4. **citations.config_hashes == [] وcitations.dataset_fingerprints == []** رغم وجود القيم في مصادر التصنيف.

المتوقع: القيم الصحيحة في قوائم الاستشهادات العليا. الفعلي: حلقة ranking تضيف experiment/evaluation IDs فقط. الأثر نقص الاستشهادات العليا؛ لا أدعي فقدان المصدر الأصلي أو تزوير حساب التصنيف. اختبارا الحقلين: `test_ranking_only_report_cites_evidence_configuration_and_dataset`؛ شاهد `RANKING_CITATIONS`. المطلوب: اشتقاق جميع حقول الاستشهادات من الصفوف الموثوقة للتصنيف أيضًا، مع اختبارات ranking-only.

### P5D-03 — ترتيب نقل الاستشهادات يغيّر قابلية حفظ نفس التقرير

**Medium.** الموضع: [app/evaluation/report.py:530](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:530>) ومسار comparison للقوائم في reconstructed body.

1. بناء تقرير صحيح من validation وTEST مع مصادر كاملة وميزانية 100 وas_of صالح.
2. عكس ترتيب القوائم الخمس داخل `payload.body['citations']` دون تغيير أي قيمة أو أي قسم آخر.
3. محاولة حفظه: **TrustedEvidenceError: metrics_not_reproducible**.

المتوقع بحسب طلب القبول §7: نفس union/canonical payload/hash مهما تغير citation transport order. الفعلي: ID lists تُستبدل، أما fingerprint/run/config lists فتُقارن بترتيب JSON الوارد، فتُرفض نفس مجموعة المصادر. هذا رفض زائد، وليس قبول بيانات مزورة. الاختبار `test_order_changes_preserve_full_canonical_report[*-transport_all]`؛ الحالة الضابطة `transport_ids` ناجحة. يوثّق §26.3 المقارنة الصارمة للقوائم الثلاث، لكن ذلك لا يحقق مطلب ترتيب النقل الصريح في طلب المراجعة. المطلوب: التحقق من عضوية/أنواع القيم ثم التطبيع من الاتحاد الموثوق، دون إضعاف مقارنة metrics أو ترتيب ranking.ranked.

جميع خطوات الإعادة مصطنعة وتنفذها fixtures في قواعد مؤقتة. إعادة الملف الجديد داخل الصورة: **24 PASS / 11 FAIL / 0 SKIP**؛ النتائج لا تنسب للحاوية إلا بوجود JUnit المكتمل. فهرس الإخفاقات الكامل: [failed-tests.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/failed-tests.json>). تصنيف كل حالة آليًا محفوظ في JSON المرافق للتقرير.

## 5. التشخيصات والقيود غير المانعة منفردة

- **provenance experiment-only:** المتغير `with_chain=True` في الاختبار الجديد يفشل بتغطية `cited_evidence_not_covered`؛ اكتمال سلسلة experiment وحدها لا يغطي evaluation المكتشف. لا نعد هذا الرفض تجاوزًا أو عيب قبول جديدًا. بقي الاختبار كما كُتب وFAIL ظاهر، ولم يُضعف للحصول على PASS.
- **cache حذف الإصدار، Low:** إذا خزّن Phase 3 resolver القيمة `QA_OLD_BUILD` ثم حُذف ATLAS_CODE_VERSION، فإن `trusted_code_version()` يرجع القيمة القديمة من lru_cache بدل Git/None. التعيين بعد import واستبدال stamp غير الفارغ ينجحان. الموضع [app/evaluation/report.py:119](<C:/Users/ABDULRAHMAN/AiBot/app/evaluation/report.py:119>) و[app/backtest/repository.py:41](<C:/Users/ABDULRAHMAN/AiBot/app/backtest/repository.py:41>). حالة تغيير بيئة عملية جارية بحذف stamp مثبتة، لكن لا أضيف عقد hot reload جديدًا كشرط إصدار مستقل. يوصى بإزالة اعتماد fallback على stamp مخزن أو توثيق ثبات البيئة طوال حياة العملية.
- **تشخيص Phase 1 التاريخي:** `test_no_order_routes` يتوقع أن تقتصر كل المسارات على health/ready/info؛ يفشل لأن واجهات القراءة المشروعة للمراحل التالية توسعت. توجد اختبارات runtime/read-only مستقلة؛ لا دليل جديد على تداول حقيقي.
- **تشخيص Decimal التاريخي:** Strategy.parameters يعيد Decimal خامًا غير قابل لـJSON خلاف العقد الموثق. يظهر TypeError قبل StatementError الذي يتوقعه الاختبار؛ بقي FAIL الخام ظاهرًا، ولم يظهر انحدار جديد في المسار المدعوم.

## 6. تدقيق الحدود ومسارات الكتابة

حُصرت 15 خانة في AnalysisReport و22 في SelectionDecision. التصنيف الكامل مع المصادر: [trusted-boundary-audit.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/trusted-boundary-audit.json>)؛ البحث عن مسارات الإنشاء: [production-write-search.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/production-write-search.log>).

| المجال | المصدر الموثوق أو metadata الموثقة |
|---|---|
| metrics/ranking/counters/comparability key | إعادة حساب من experiment/evaluation/candidate؛ لا caller metric محفوظ مباشرة |
| suitability | إعادة الحكم من quality/candle rows والنافذة الدقيقة عند الارتباط بتجربة |
| provenance/citations | إعادة حل الصفوف والسلاسل؛ عيوب اكتمال/اتساق القوائم أعلاه تبقى رغم موثوقية الصفوف |
| roles/budget/specification/latest evidence | الصفوف المحفوظة والledger المشتق؛ caller flags لا تزيل TEST |
| code_version/versions/hash/simulated | النظام وإعادة البناء؛ hash من body المعاد بناؤه؛ قيد cache موضح |
| report filters/kind/as_of | filters وصف خامل، kind enum، as_of مقيد بالمصدر وبمطابقة body |
| decision fields | الهوية والأدلة والمقارنة والحساب يعاد بناؤها؛ decision/reason/actor/approval metadata فعل موثق لا مصدر metrics |
| IDs/audit times | مفاتيح مولدة أو handles خارجية مثبتة القيود؛ لا أدلة حسابية |

`persist_report` يعيد البناء قبل AnalysisReport/add/flush. `record_decision` يعيد بناء candidate/ranking ويعيد قراءة الاستشارات قبل الكتابة. لا توجد فئة evidence caller-controlled ثالثة مثبتة؛ المشكلة هي اشتقاق ناقص أو متناقض داخل المسار الموثوق نفسه. لا تعديل للتنفيذ أثناء المراجعة.

## 7. أوامر التنفيذ والأعداد الفعلية

مجلد التنفيذ هو snapshot المجمد `reports/phase5_union_acceptance_snapshot`، والمفسر `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe`. جميع argv الفعلية ورموز الخروج وأسماء السجلات محفوظة في [executed-commands.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/executed-commands.json>)؛ تفاصيل البيئة في [environment.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/environment.json>).

```powershell
& .venv/Scripts/python.exe reports/evidence/phase5_union_acceptance/run_regressions.py
& .venv/Scripts/python.exe reports/evidence/phase5_union_acceptance/run_union_contract.py
& .venv/Scripts/python.exe reports/evidence/phase5_union_acceptance/run_docker_final.py
& .venv/Scripts/python.exe reports/evidence/phase5_union_acceptance/run_docker_retry.py
```

هذه wrappers تحفظ الأوامر الداخلية: pytest full suite مع coverage، pytest لكل QA file، `python -m ruff check .`، `python -m pip check`، و`pytest -m network -rs` مع ATLAS_ALLOW_NETWORK_TESTS=1. نتيجة wrapper صفر لا تعني أن pytest داخله نجح؛ كل إخفاق داخلي محفوظ. لتكرار حالات الاتحاد فقط مع قواعد disposable وتشغيل migrations والتنظيف، استعمل `run_union_contract.py`. لا تعيّن عنوان قاعدة مستخدم لهذه الاختبارات.

| JUnit suite | PASS | FAIL | SKIP | المنفذ | الدليل |
|---|---:|---:|---:|---:|---|
| boundaries.xml | 12 | 1 | 0 | 13 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/boundaries.xml>) |
| container-contract-alignment.xml | 18 | 0 | 0 | 18 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-contract-alignment.xml>) |
| container-final-contract.xml | 52 | 0 | 0 | 52 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-final-contract.xml>) |
| container-phase5-project.xml | 115 | 0 | 0 | 115 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-phase5-project.xml>) |
| container-phase5.xml | 208 | 0 | 4 | 208 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-phase5.xml>) |
| container-reconstruction.xml | 38 | 0 | 0 | 38 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-reconstruction.xml>) |
| container-remediation.xml | 617 | 1 | 0 | 618 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-remediation.xml>) |
| container-soft-spots.xml | 60 | 0 | 0 | 60 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-soft-spots.xml>) |
| container-trusted-edges.xml | 46 | 0 | 0 | 46 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-trusted-edges.xml>) |
| container-typed-claims.xml | 10 | 0 | 0 | 10 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-typed-claims.xml>) |
| container-union-contract.xml | 24 | 11 | 0 | 35 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/container-union-contract.xml>) |
| corrected-review.xml | 70 | 0 | 0 | 70 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/corrected-review.xml>) |
| decimal-stored.xml | 2 | 0 | 0 | 2 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/decimal-stored.xml>) |
| decimal-zero.xml | 4 | 0 | 0 | 4 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/decimal-zero.xml>) |
| determinism.xml | 95 | 0 | 0 | 95 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/determinism.xml>) |
| final-contract.xml | 52 | 0 | 0 | 52 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/final-contract.xml>) |
| final-matrix.xml | 46 | 0 | 0 | 46 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/final-matrix.xml>) |
| hypothesis-trust.xml | 68 | 0 | 0 | 68 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/hypothesis-trust.xml>) |
| independent.xml | 73 | 1 | 0 | 74 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/independent.xml>) |
| live-http.xml | 5 | 0 | 0 | 5 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/live-http.xml>) |
| lossless.xml | 62 | 0 | 0 | 62 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/lossless.xml>) |
| migration-backfill.xml | 2 | 0 | 0 | 2 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/migration-backfill.xml>) |
| network.xml | 7 | 0 | 0 | 7 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/network.xml>) |
| phase2-review.xml | 42 | 0 | 3 | 42 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/phase2-review.xml>) |
| phase3-collection.xml | 10 | 0 | 0 | 10 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/phase3-collection.xml>) |
| phase3-followup.xml | 7 | 0 | 0 | 7 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/phase3-followup.xml>) |
| phase3-review.xml | 56 | 0 | 2 | 56 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/phase3-review.xml>) |
| phase4-followup.xml | 15 | 0 | 0 | 15 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/phase4-followup.xml>) |
| phase4-review.xml | 170 | 0 | 0 | 170 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/phase4-review.xml>) |
| phase5-boundary.xml | 34 | 0 | 4 | 34 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/phase5-boundary.xml>) |
| phase5-independent.xml | 174 | 0 | 0 | 174 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/phase5-independent.xml>) |
| postgres-executed.xml | 108 | 0 | 0 | 108 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/postgres-executed.xml>) |
| project.xml | 1258 | 0 | 0 | 1258 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/project.xml>) |
| reconstruction-boundary.xml | 38 | 0 | 0 | 38 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/reconstruction-boundary.xml>) |
| remediation.xml | 75 | 0 | 0 | 75 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/remediation.xml>) |
| soft-spots.xml | 60 | 0 | 0 | 60 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/soft-spots.xml>) |
| trusted-edges.xml | 46 | 0 | 0 | 46 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/trusted-edges.xml>) |
| typed-claims.xml | 10 | 0 | 0 | 10 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/typed-claims.xml>) |
| union-contract.xml | 24 | 11 | 0 | 35 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/union-contract.xml>) |
| union-focused.xml | 13 | 6 | 0 | 19 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/union-focused.xml>) |
| version-startup.xml | 6 | 0 | 0 | 6 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/version-startup.xml>) |
| zero-acceptance.xml | 34 | 0 | 0 | 34 | [XML](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/zero-acceptance.xml>) |

Project suite: **1258 PASS / 0 FAIL / 0 SKIP**؛ Ruff وpip check: exit 0. Phase 1–4 نُفّذت ملفاتها الأصلية مع بقاء التشخيصات التاريخية السابقة ظاهرة. مصفوفات Phase 5 السابقة الأصلية لم تعدل. Coverage المشروع محفوظ في [coverage.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/coverage.json>) وليس بديلًا عن اختبارات trust boundary.

## 8. PostgreSQL وmigrations وsmoke/restart

استُخدمت clusters محلية منفصلة PostgreSQL 16.10 وقواعد Docker PostgreSQL 16.15؛ لا قاعدة مستخدم أو إنتاج. كل harness أنشأ موارده بنفسه. التحقق الختامي يؤكد إيقاف **27 clusters** أصلية وحذف حاويات/volumes مشاريع Compose الخاصة بالمراجعة.

في القواعد المؤقتة نُفّذ `alembic upgrade head` ثم `alembic check` ثم `alembic downgrade base` ثم `alembic upgrade head`، مع الأوامر وexit codes في manifests `postgres-disposable.json`. اختبارات PostgreSQL للمشروع: **108 PASS / 0 FAIL / 0 SKIP**. فُعّل اختبار restart عبر ATLAS_PG_ALLOW_RESTART=1 على الخادم المؤقت، فلم يُتجاوز هذا الاختبار. أعيد تشغيل الخادم فعليًا أيضًا عبر harness مستقل، وثبتت persistence/fresh process/hash reconstruction.

الـappend-only triggers وFK/RESTRICT وrollback وإعادة البناء وTEST/as_of موجودة في مصفوفات Phase 5 الأصلية والحدود. التسلسل على قاعدة PostgreSQL جديدة تمامًا: `backtest_smoke.py` ثم `research_smoke.py` ثم `evaluation_smoke.py`، جميعها exit 0 دون QA seeding بين البرامج. الأدلة: [version_startup_database/postgres-disposable.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/version_startup_database/postgres-disposable.json>)، [version_startup_database/fresh-backtest-smoke.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/version_startup_database/fresh-backtest-smoke.log>)، [version_startup_database/fresh-research-smoke.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/version_startup_database/fresh-research-smoke.log>)، [version_startup_database/fresh-evaluation-smoke.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/version_startup_database/fresh-evaluation-smoke.log>).

نجاح البنية وقواعد المعاملات لا يحول عيوب citation في PostgreSQL إلى PASS؛ بقيت الإخفاقات الجديدة في [union_contract_database/union-contract.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/union_contract_database/union-contract.log>).

## 9. Docker: البناء والموارد والبوابات

البناء الأول **نظيف --no-cache وناجح**. pip check داخل الصورة exit 0، المصدر داخل الصورة طابق snapshot، التطبيق يعمل كمستخدم غير root، وفحص lock/markers محفوظ. Compose بدأ وأصبح api/postgres healthy؛ migration up/check/down/up وhealth/readiness و`/info` simulation-only نجحت في المحاولة الأولى.

نُفّذ reduced Phase 5 أولًا. المصفوفة الأصلية أكملت **208 PASS / 0 FAIL / 4 SKIP**. ثم قطعت حماية الذاكرة trusted-edge بعد انخفاض المتاح إلى **315.1 MiB**؛ قوطع الاختبار بخروج 137 دون JUnit مكتمل. هذه **BLOCKED بسبب المضيف** وليست product FAIL؛ لم تعطّل الحماية ولم توقف أي تطبيق للمستخدم. حُفظت المحاولة كاملة ونُظفت مواردها.

بعد انحدار المضيف أعيد الجزء غير المكتمل على الصورة النظيفة نفسها مع مشروع Compose جديد، وتحقق المصدر قبل الاختبارات. حالة reduced الإجمالية: **FAIL**؛ حالة full historical Docker الخام: **FAIL**، والنتيجة **617 PASS / 1 FAIL / 0 SKIP**. نطاق المصفوفة التاريخية للحاوية هو 11 ملفًا من حزمة Phase 2–4 السابقة، وأسماؤها محفوظة في argv؛ جميع ملفات QA السابقة الـ31 نُفّذت على المضيف. إخفاقها التاريخي هو تشخيص raw Decimal المحدد في التصنيف، ولا يُستعمل كعيب Phase 5 جديد. يوجد **1 حدث BLOCKED** محفوظ للمحاولة الأولى، وقد استُكملت البوابات في المحاولة الثانية. البوابات غير المكتملة نهائيًا أدناه منفصلة عن pytest.

الأدلة: [docker_reduced/docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/docker_reduced/docker-acceptance.json>)، [docker_retry/docker-acceptance.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/docker_retry/docker-acceptance.json>)، [image-source-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/image-source-verification.json>)، [dependency-lock-verification.json](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/dependency-lock-verification.json>).

| البوابة المتبقية | الحالة | السبب |
|---|---|---|
| لا توجد | — | جميع بوابات التشغيل اكتملت؛ تبقى نتائج pytest كما في الجدول |

تفاصيل المحاولة الثانية، بما فيها الرموز وعدم احتساب الأعمال غير المنفذة:

| الفحص | الحالة | exit |
|---|---|---:|
| memory-preflight | PASS | — |
| source-before-retry | PASS | — |
| docker-pip-check | PASS | 0 |
| compose-up | PASS | 0 |
| container-health | PASS | — |
| docker-trusted-edges | PASS | 0 |
| docker-reconstruction-boundary | PASS | 0 |
| docker-soft-spots | PASS | 0 |
| docker-typed-claims | PASS | 0 |
| docker-contract-alignment | PASS | 0 |
| docker-final-contract | PASS | 0 |
| docker-union-contract | FAIL | 1 |
| docker-phase5-project | PASS | 0 |
| docker-security | PASS | 0 |
| docker-clean-backtest-smoke | PASS | 0 |
| docker-clean-research-smoke | PASS | 0 |
| docker-clean-evaluation-smoke | PASS | 0 |
| docker-phase5-fresh-process | PASS | 0 |
| docker-phase5-http | PASS | 0 |
| docker-ready-after-restart | PASS | — |
| docker-phase5-restart-reconstruction | PASS | 0 |
| docker-no-secret | PASS | — |
| docker-remediation-tests | FAIL | 1 |

## 10. الشبكة والأمان والحدود

الشبكة نُفّذت منفصلة مع opt-in: **7 PASS / 0 FAIL / 0 SKIP**. هي استدعاءات market data عامة وصغيرة، read-only وcredential-free وغير مالية. دليل الأمر في local-commands؛ نجاح الخدمة الآن لا يضمن توافرها مستقبلًا ولا يُستخدم بدل الاختبارات deterministic.

Phase 1 logging/security regressions بقيت دون تعديل؛ probes للسماح بالواجهات العامة فقط و`/info` موثقة في [security-static-runtime.log](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/security-static-runtime.log>) و[live-http.xml](<C:/Users/ABDULRAHMAN/AiBot/reports/evidence/phase5_union_acceptance/live-http.xml>). لم يستخدم أي حساب تداول مصادق عليه أو اعتماد إنتاج. كلمات الاختبار المستخدمة synthetic فقط. نتائج حاوية الأمان/log leakage محددة حسب البوابة المنفذة في الجدول السابق؛ لا يُدّعى نجاح ما لم يكتمل.

حدود المراجعة: الجولات المكررة محسوبة منفصلة؛ اختبارات snapshot لا تتضمن أي تغييرات محلية مستقبلية؛ توقف Docker الجزئي لا يوفر نتائج للحالات غير المكتملة؛ تشخيص raw Decimal وقائمة المسارات القديمة لا يعاد تصنيفه كعيب إلزامي دون دليل جديد. لم تنفذ Phase 6 أو إرسال إشعارات خارجية في هذه الجولة.

## 11. إجراءات المطور وقرار القبول

1. توحيد snapshot النهائي للاستشهادات بعد reverse discovery، بحيث الأعمدة وbody والحراس تقرأ المصدر نفسه؛ إثبات P5D-01 على المحركين.
2. اشتقاق config/dataset citations لتقرير ranking-only من المصادر المحفوظة؛ إثبات الحقلين دون إضافة aggregates صورية؛ P5D-02.
3. جعل transport order غير مؤثر في القوائم الخمس مع صرامة الأنواع والمصادر والحسابات؛ الحفاظ على ترتيب ranking.ranked؛ P5D-03.
4. بعد الإصلاح، إعادة الاختبارات الأصلية والجديدة وDocker دون إضعافها أو تعطيل حماية الذاكرة. لا توجد بوابة بنية متبقية BLOCKED في هذه الجولة. معالجة cache fallback أو توثيق شرط ثبات stamp مسألة منفصلة محددة الأثر.

**القرار النهائي FAIL بسبب ثلاثة عيوب إلزامية قابلة للإعادة، وليس بسبب التشخيصات التاريخية أو نقص ذاكرة Docker. إصلاح P5C-01 الأصلي مثبت، لكن Phase 5 لا يستوفي بعد شرط اتحاد الاستشهادات المتسق والحتمي عبر جميع المسارات المطلوبة.** لم يُعدل التنفيذ أو يُدمج الفرع، وتنتهي المراجعة هنا.
