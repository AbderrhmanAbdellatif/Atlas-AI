"""Build Arabic acceptance report exclusively from this round's completed evidence."""
import json
from datetime import datetime,timezone
from pathlib import Path
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[2]
R=json.loads((OUT/'test-results.json').read_text());T=R['totals'];S={r['suite']:r for r in R['suites']}
V=json.loads((OUT/'version-verification.json').read_text());F=json.loads((OUT/'final-verification.json').read_text())
manifests=sorted(OUT.glob('docker_*/docker-acceptance.json'))
D=[json.loads(p.read_text()) for p in manifests]
failures={'P5E-01':[],'instrumentation_diagnostic':[],'historical':[]}
for row in R['cases']:
 if row['status']!='FAIL':continue
 n=row['name']
 if n.startswith('test_ranking_only_complete_five_lists_from_persisted_rows') and 'collection_run_ids' in n:kind='P5E-01'
 elif n.startswith('test_final_freeze_follows_discovery_and_drives_write_guards_and_hash'):kind='instrumentation_diagnostic'
 elif n.startswith(('test_no_order_routes','test_raw_decimal_parameters_are_outside_documented_json_storage_contract')):kind='historical'
 else:raise AssertionError('Unclassified failure: '+repr(row))
 failures[kind].append(row)
assert failures['P5E-01']
assert S['union-contract.xml']['PASS']==35 and S['union-contract.xml']['FAIL']==0
assert S['final-contract.xml']['PASS']==52 and S['final-contract.xml']['FAIL']==0
assert S['freeze-trace.xml']['PASS']==4 and S['freeze-trace.xml']['FAIL']==0
assert F['protected_source_unchanged']
assert all(h['exit_code']==0 for h in json.loads((OUT/'harness-results.json').read_text()))
required=['docker-phase5-independent','docker-trusted-edges','docker-reconstruction-boundary','docker-soft-spots','docker-typed-claims','docker-contract-alignment','docker-final-contract','docker-union-contract','docker-frozen-scope','docker-phase5-project','docker-security','docker-clean-backtest-smoke','docker-clean-research-smoke','docker-clean-evaluation-smoke','docker-phase5-fresh-process','docker-phase5-http','docker-ready-after-restart','docker-phase5-restart-reconstruction','docker-no-secret']
completed={c['name']:c for d in D for c in d['checks'] if c['status'] in ('PASS','FAIL')}
pending=[n for n in required if n not in completed]
blocked=[{'name':n,'status':'BLOCKED','reason':'Docker corpus stopped by host memory protection (337.3 MiB available, below 384 MiB for three samples); no completed result for this gate.'} for n in pending]
full='BLOCKED' if 'container-remediation.xml' not in S else ('FAIL' if S['container-remediation.xml']['FAIL'] else 'PASS')
if full=='BLOCKED':blocked.append({'name':'historical-docker','status':'BLOCKED','reason':'Historical corpus did not complete within available infrastructure/resources; see manifest.'})
blocked_events=[dict(c,project=d['project']) for d in D for c in d['checks'] if c['status']=='BLOCKED']
reduced='BLOCKED' if pending else 'FAIL' if S.get('container-frozen-scope.xml',{}).get('FAIL') else 'PASS'
docker_assessment=('لم تكتمل المصفوفات بسبب حماية ذاكرة المضيف؛ لا يُنسب العيب الجديد إلى Docker دون تنفيذ اختباراته هناك. العيب مثبت على SQLite وPostgreSQL الأصليين.' if pending else 'المصفوفة الموسعة أعادت P5E-01، مع فصل تشخيص رصد الأحداث غير المانع عنه.')
now=datetime.now(timezone.utc).isoformat()
def link(n,label=None):return '['+(label or n)+'](<' +(OUT/n).as_posix()+'>)'
def src(n,line):return '['+n+':'+str(line)+'](<' +(ROOT/n).as_posix()+':'+str(line)+'>)'
def count(n):
 r=S.get(n);return 'BLOCKED — لا JUnit مكتمل' if r is None else f"{r['PASS']} PASS / {r['FAIL']} FAIL / {r['SKIP']} SKIP"
parts=[f'''# Atlas AI — Phase 5 Final Independent Acceptance

## 1. القرار التنفيذي

**FAIL — لا أوصي بالقبول الرسمي لـPhase 5 بعد.** ثبت إصلاح **P5D-01 وP5D-02 بصيغته الأصلية وP5D-03**، وإصلاح cache إصدار التشغيل. جميع اختبارات union-contract السابقة الـ35 نجحت دون تعديل. بقي نقص واحد إلزامي **P5E-01**: تقرير ranking-only لا يستشهد بـcollection runs المعروفة المرتبطة بشموع مصادره. بذلك لا يحقق شرط القوائم الخمس الكامل في طلب القبول، رغم إصلاح config hashes وdataset fingerprints.

**العد الخام: PASS {T['PASS']} / FAIL {T['FAIL']} / SKIP {T['SKIP']} / BLOCKED 0 داخل JUnit المكتمل.** نُفّذت **{T['executed']}** حالة، والإجمالي مع SKIP هو **{T['selected']}**. توجد بشكل منفصل **{len(blocked)} بوابات BLOCKED متبقية**. هذه أعداد تنفيذات، وتشمل تكرار المحرك/المنصة؛ لا تعني عدد أسماء اختبارات فريدة. لا تُحتسب الأعمال المقطوعة أو غير المنفذة PASS.

الإخفاقات موزعة إلى **{len(failures['P5E-01'])}** تنفيذات للعيب الإلزامي، **{len(failures['instrumentation_diagnostic'])}** إخفاقات لافتراض غير صحيح في أداة رصد جديدة، و**{len(failures['historical'])}** تشخيصات تاريخية غير مانعة. لم تحوّل أي FAIL إلى PASS، ولم يعدّل أو يضعف أي اختبار بعد تشغيله. لم يثبت تجاوز TEST budget أو as_of، ولا مسار تداول حقيقي.

جُمعت الأدلة في `{now}`. الأعداد: {link('test-results.json')}؛ الإخفاقات: {link('failed-tests.json')}؛ الأوامر ورموزها: {link('executed-commands.json')}. التقرير السابق محفوظ: {link('previous-report.md')} و{link('previous-report.json')}.

## 2. النسخة والبيئة وسلامة المصدر

| البند | النتيجة |
|---|---|
| HEAD المختبر | `{V['head']}` |
| implementation | `{V['implementation']}` |
| HEAD السابق | `{V['previous']}` |
| implementation السابق | `{V['previous_implementation']}` |
| الفرع | `{V['branch']}` |
| الشجرة عند أول فحص | نظيفة؛ سجل initial-git-status المحفوظ أثناء التحضير يظهر ملف المراجع الجديد فقط |
| التغيير بعد implementation | docs/QA_HANDOFF.md فقط |
| app/tests/scripts/migrations/dependencies/Docker/runtime/CI بعد implementation | لا اختلاف |
| التغيير التنفيذي منذ الجولة السابقة | report.py وtrusted.py فقط؛ لا تغيير في اختبارات المشروع أو scripts أو migrations أو dependencies |
| مصدر التنفيذ | snapshot مجمد من git archive؛ {F['source_files_verified']} ملفًا تحقق توقيعه |
| اختبارات QA السابقة | {F['original_tests_verified']} ملفًا مطابقًا للبايتات المختومة؛ نُفّذت كلها على المضيف |
| المراجعة | تقرير وأدلة وsnapshot فقط؛ لا تعديل للتنفيذ أو اختبارات سابقة، ولا push/merge/Phase 6 |

البيئة الفعلية محفوظة في {link('environment.json')}؛ المضيف Python 3.11.9/PostgreSQL 16.10، والصورة Python 3.12 مع PostgreSQL 16 وفق سجلات إصدارها الحالية. لا قاعدة مستخدم أو إنتاج.

الإثبات: {link('version-verification.json')}، {link('implementation.diff')}، {link('later-commit.diff')}، {link('original-tests-verification.json')}، {link('suite-coverage-verification.json')}، {link('image-source-verification.json')}، {link('final-verification.json')}، {link('final-git-status.log')}.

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

المصفوفة السابقة union-contract: **{count('union-contract.xml')}**؛ final-contract: **{count('final-contract.xml')}**. فحوص العقد الموسعة: {link('test_phase5_frozen_scope.py')}، {link('frozen-scope.xml')}، {link('frozen_scope_database/frozen-scope.log')}. نتائج الحاوية تفصل أدناه ولا تستنتج من المضيف.

## 4. P5E-01 — ranking-only يسقط collection_run_ids المتاحة

**الشدة Medium. الحالة FAIL.** الموضع: {src('app/evaluation/trusted.py',1700)}، مع حلقة citations في `build_payload` التي تستخرج run IDs من suitability/provenance فقط. يرتبط مباشرة بطلب القبول §5: اكتمال القوائم الخمس لتقرير ranking-only وcollection_run_ids حيث تكون متاحة، وبمبدأ الاتحاد الكامل في docs/phase-5.md §27.1.

خطوات الإعادة باستخدام قواعد مؤقتة وبيانات مصطنعة:

1. إنشاء experiment وevaluation validation عبر الخدمة المدعومة، وإنشاء CollectionRun وربط شموع فترة التجربة به.
2. التحقق بأن `resolve_provenance(evaluation_id=...)` يعطي سلسلة كاملة؛ أي أن run ليس مجهولًا أو معلومة خارجية ناقصة.
3. إنشاء candidate وranking ثم `ReportKind.SELECTION_RANKING` من ranking فقط، دون إضافة aggregate أو provenance section.
4. حفظ التقرير وcommit ثم فتح Session جديدة.
5. experiment_ids/evaluation_ids/config_hashes/dataset_fingerprints صحيحة، وhash/verify_report وتطابق الأعمدة ناجحة؛ لكن **collection_run_ids == []** بدل معرف CollectionRun المرتبط فعليًا بالشموع.

الاختبار: `test_ranking_only_complete_five_lists_from_persisted_rows[*-collection_run_ids]`. الدليل `RANKING_FIVE` يسجل expected/actual بعد القراءة الجديدة؛ فشل على SQLite وPostgreSQL. نتيجة الملف الموسع داخل Docker: **{count('container-frozen-scope.xml')}**. فهرس كل إخفاق يحدد المنصة بدقة.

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

اختبارات: `test_section_scope_is_distinct_from_reverse_discovered_guard_evidence`، `test_reverse_discovered_test_row_with_later_end_still_binds_guards`، `test_explicit_evaluation_subject_cannot_omit_its_chain`، و`test_directly_inserted_foreign_row_is_visible_in_final_accounting`، على المحركين. شواهد `COVERAGE_SCOPE` و`FOREIGN_DATABASE_ROW` في {link('frozen_scope_database/frozen-scope.log')}، مع 23 شاهدًا منظمًا في {link('scope-and-freeze-observations.json')}.

**لم تثبت هذه الحالات تناقضًا جديدًا مع اكتمال provenance كما يعرّفه §27.2.** قبول صف علاقة مصطنع أُدخل مباشرة يحدد حد الثقة في الصفوف المحفوظة؛ لا يُقدّم كمسار تزوير متاح للطالب عبر الواجهات المدعومة. فحوص ownership للمسار المدعوم ما زالت ناجحة. عرض نطاق التغطية صراحةً يمكن أن يحسن وضوح التقرير، لكنه ليس شرط إصدار إضافيًا في هذه المراجعة.

## 6. تدقيق توقيت freeze وcode_version

المواضع: {src('app/evaluation/trusted.py',1053)} لالتقاط coverage scope، {src('app/evaluation/trusted.py',1070)} للاتحاد النهائي، و{src('app/evaluation/trusted.py',1082)} لأخذ citation block من body النهائي؛ الكتابة في {src('app/evaluation/report.py',622)}. snapshot المبكر الوحيد هو **نطاق coverage**، ولا يستخدم لملء الأعمدة أو body أو budget أو hash.

الرصد الصحيح أثبت: كل استدعاءات discovery تسبق بناء body، ثم budget يرى نفس الأدوار والمواصفات، ثم الأعمدة وhash من body النهائي؛ fresh Session وverify_report ناجحان. `TrustedReport.citations` نسخة من **قيم** citation block وليست نفس مرجع Python، خلاف التعبير الحرفي «same object» في التوثيق؛ لم يثبت اختلاف في القيمة أو مسار تبديل لاحق قبل الكتابة.

تفصيل تشخيص الرصد: الملف الجديد الأول افترض تسلسلًا بثلاثة أحداث فقط. فعليًا `provenance_sources` يستدعي discovery ثم يستدعيه `reconstruct_report` مرة أخرى، وكلاهما قبل freeze. لذلك فشل assertion عدد الأحداث، بعد أن نجح الحفظ وتطابق الأعمدة وverify_report. **بقي الاختبار دون تعديل وFAIL في العد الخام.** أضيف رصد مستقل للخاصية المطلوبة نفسها، مع وبدون chain: **{count('freeze-trace.xml')}**. الدليل {link('test_phase5_freeze_trace.py')} و{link('freeze_trace_database/freeze-trace.log')} و{link('freeze-test-design.json')}.

إصدار التشغيل: {src('app/evaluation/report.py',96)} يستخدم cache مخصصًا لنتيجة Git فقط، و{src('app/evaluation/report.py',118)} يقرأ البيئة كل مرة. الاختبار سمّم Phase 3 memo بقيمة synthetic قديمة ثم نفذ A/B/C/D في العملية نفسها؛ لم تنتقل القيمة القديمة إلى report resolver. اختبارات spoofing في builder/body/keyword بقيت ناجحة، والـhash حتمي. cache Git يفترض checkout ثابتًا أثناء حياة العملية؛ لم يُفرض hot reload للمستودع.

تدقيق الحقول ومساري الكتابة: **37 عمودًا** مصنفًا في {link('trusted-boundary-audit.json')}؛ {link('production-write-search.log')}. metrics/ranking/suitability/provenance/roles/specification/counters من reconstruction والصفوف؛ filters/kind/as_of وبيانات فعل القرار ضمن metadata الموثقة وقيودها. لم يثبت caller-evidence ثالث غير مصنف؛ P5E-01 اشتقاق ناقص من المصدر الموثوق.

## 7. الأوامر والاختبارات الفعلية

مجلد pytest: `{ROOT.as_posix()}/reports/phase5_frozen_acceptance_snapshot`. المفسر: `{ROOT.as_posix()}/.venv/Scripts/python.exe`. جميع argv الفعلية، cwd، رموز الخروج وملفات السجل محفوظة في {link('executed-commands.json')}.

```powershell
& .venv/Scripts/python.exe reports/evidence/phase5_frozen_acceptance/run_regressions.py
& .venv/Scripts/python.exe reports/evidence/phase5_frozen_acceptance/run_frozen_scope.py
& .venv/Scripts/python.exe reports/evidence/phase5_frozen_acceptance/run_freeze_trace.py
& .venv/Scripts/python.exe reports/evidence/phase5_frozen_acceptance/run_docker_final.py
```

الـwrappers تحفظ أوامر pytest الأصلية وبيئة قواعدها المؤقتة؛ wrapper exit 0 لا يحول pytest exit 1 إلى PASS. شُغّل `python -m pytest` للمشروع، `pytest -m integration -rs` مع PostgreSQL، جميع ملفات QA القديمة، `python -m ruff check .`، `python -m pip check`، و`pytest -m network -rs` منفصلًا مع ATLAS_ALLOW_NETWORK_TESTS=1. expected لكل قبول وظيفي هو اجتياز assertions؛ exceptions المتوقعة مُختبرة داخل pytest. التشخيصات القديمة والجديدة موضحة ولا تحذف من العد.

| JUnit suite | PASS | FAIL | SKIP | المنفذ | الدليل |
|---|---:|---:|---:|---:|---|
''']
for r in R['suites']:parts.append(f"| {r['suite']} | {r['PASS']} | {r['FAIL']} | {r['SKIP']} | {r['executed']} | {link(r['suite'],'XML')} |\n")
parts.append(f'''
Project: **{count('project.xml')}**؛ PostgreSQL integration: **{count('postgres-executed.xml')}**؛ network: **{count('network.xml')}**. Ruff وpip check على المضيف exit 0. ملفات suites القديمة بقيت مطابقة للبصمات، والملفان الجديدان لم يتغيرا بعد أول تشغيل؛ {link('new-test-design.json')} و{link('freeze-test-design.json')}.

## 8. PostgreSQL والترحيلات وsmoke/restart

استُخدمت بنية disposable فقط. أوامر كل cluster: `alembic upgrade head` ثم `alembic check` ثم `alembic downgrade base` ثم `alembic upgrade head`. اختبارات append-only triggers وFK/RESTRICT وrollback وreconstruction للقرار والتقرير والمصادر الجديدة بقيت في المصفوفات المنفذة. `ATLAS_PG_ALLOW_RESTART=1` فَعّل اختبار restart المشروع؛ لا PASS لاستدعاء متجاوز.

على قاعدة جديدة مخصصة شُغّلت البرامج `backtest_smoke.py` ثم `research_smoke.py` ثم `evaluation_smoke.py` بالتسلسل، دون QA seeding بينها؛ كلها exit 0. الأدلة: {link('version_startup_database/postgres-disposable.json')}، {link('version_startup_database/fresh-backtest-smoke.log')}، {link('version_startup_database/fresh-research-smoke.log')}، {link('version_startup_database/fresh-evaluation-smoke.log')}.

جرى تحقق fresh Session/process ثم إعادة تشغيل الخادم ومقارنة bytes/hash والقرار المحفوظ. التحقق الختامي يثبت إيقاف **{len(F['stopped_postgres_clusters'])} clusters** أصلية وحذف موارد Compose الخاصة بالمراجع؛ {link('final-verification.json')}. نجاح البنية لا يلغي P5E-01 الذي أعيد على PostgreSQL نفسه.

## 9. Docker

البناء النظيف `--no-cache` موثق في manifests، مع فحص SHA-256 لمصدر الصورة قبل الاختبارات، وpip check وفحص dependencies/lock وnon-root. Compose يستخدم الصورة التي بناها المراجع، ثم health/readiness وmigration up/check/down/up و`/info` simulation-only. لا تُستخدم نتائج Claude كإثبات.

حالة reduced Phase 5: **{reduced}**. {docker_assessment} union-contract القديمة داخل الصورة: **{count('container-union-contract.xml')}**؛ final-contract: **{count('container-final-contract.xml')}**؛ الموسعة: **{count('container-frozen-scope.xml')}**.

حالة historical Docker الخام: **{full}**؛ **{count('container-remediation.xml')}**. نطاقها 11 ملفًا من الحزمة التاريخية Phase 2–4، مسجلة في argv، وجميع الملفات المستقلة الـ32 نُفّذت على المضيف. إخفاق raw Decimal التاريخي لا يعاد اعتباره عيب Phase 5. لو قُطعت محاولة بضغط الذاكرة، تُسجل BLOCKED ولا يُحتسب تقدمها الجزئي PASS؛ بقيت حماية المضيف مفعلة. عدد أحداث BLOCKED عبر المحاولات: **{len(blocked_events)}**؛ البوابات المتبقية: **{len(blocked)}**.

التعذر الفعلي: بدأت المحاولة الأولى عند 1119.1 MiB متاحة، ثم أوقفت الحماية مصفوفة Phase 5 الأصلية بخروج 137 عند 337.3 MiB بعد ثلاث عينات تحت 384 MiB. لا JUnit مكتمل لها؛ لم تحتسب النقاط المطبوعة PASS. أُزيلت موارد Compose. عند محاولة استخدام الصورة النظيفة نفسها مجددًا كانت الذاكرة 1485 MiB، أقل من هامش إعادة المحاولة 1536 MiB؛ فتوقفت قبل تشغيل أي حاوية جديدة. هذا هامش تشغيلي للمراجع بعد الانقطاع، وليس متطلب RAM جديدًا للمنتج. لم تُضعف حماية الإيقاف الأصلية ولم توقف برامج المستخدم. قراءة الموارد بعد التنظيف محفوظة في {link('resource-after-cleanup.json')}.

الأدلة: {', '.join(link(p.relative_to(OUT).as_posix()) for p in manifests)}، {link('image-source-verification.json')}، {link('dependency-lock-verification.json')}.

| البوابة | الحالة | exit |
|---|---|---:|
''')
for n in ['docker-build','frozen-source-before-tests','docker-pip-check','compose-up','container-health','docker-health-and-simulation','docker-migrate-upgrade','docker-migrate-check','docker-migrate-downgrade','docker-migrate-upgrade-again',*required,'docker-remediation-tests']:
 c=completed.get(n)
 parts.append(f"| {n} | {c['status'] if c else 'BLOCKED'} | {c.get('exit_code','—') if c else 'لم يكتمل'} |\n")
parts.append(f'''
Smoke/restart/log leakage نتائجها الفعلية في الجدول، ولا تستنتج من ملف workflow. إذا بقيت بوابات متعذرة، أسبابها في JSON المرافق؛ لا إعدادات مستودع أو CI تغيّرت.

## 10. الأمان والشبكة والتشخيصات والحدود

شبكة opt-in منفصلة: **{count('network.xml')}**، استدعاءات عامة read-only وcredential-free وغير مالية. لا حساب تداول مصادق عليه. فحص supported PublicExchange منع إتاحة create_order/cancel/withdraw/balance وغيرها من الواجهة المسموحة؛ {link('security-static-runtime.log')}. ليس الادعاء أن Python/ccxt صندوق عزل أمني؛ النتيجة تخص الواجهة المدعومة ومسارات التطبيق. Phase 1 logging/security وHTTP/TCP أُعيدت دون تعديل.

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
''')
report=ROOT/'reports/QA_REPORT_PHASE5_FINAL_ACCEPTANCE.md';report.write_text(''.join(parts),encoding='utf-8')
payload={'title':'Atlas AI — Phase 5 Final Independent Acceptance','generated_at_utc':now,'decision':'FAIL','head':V['head'],'implementation':V['implementation'],'source_identity':V,'raw_junit_counts':T,'remaining_blocked_gate_count':len(blocked),'blocked_gates':blocked,'blocked_attempt_events':blocked_events,'failure_classification':failures,'mandatory_defects':['P5E-01'],'previous_fixes':{'P5D-01':'PASS','P5D-02_original_config_dataset':'PASS','P5D-02_all_five_lists':'FAIL/P5E-01','P5D-03':'PASS','P5C-01':'PASS','code_version_cache':'PASS'},'provenance_scope_contract':'PASS within docs 27.2; section scope is not global union coverage','freeze_invariant':'PASS supplementary instrumented test; old new-test cardinality assertion remains raw FAIL','reduced_docker':reduced,'full_historical_docker_raw':full,'suites':R['suites'],'evidence_directory':str(OUT),'report':str(report),'implementation_modified':False,'independent_tests_weakened':False,'merged':False,'phase6_started':False,'notification_sent':False}
report.with_suffix('.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'report':str(report),'decision':'FAIL','counts':T,'blocked_gates':len(blocked)}))
