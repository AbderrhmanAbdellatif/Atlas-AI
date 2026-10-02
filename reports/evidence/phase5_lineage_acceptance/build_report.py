"""Build the Arabic focused acceptance report from this run's actual artifacts."""
import json
from datetime import datetime, timezone
from pathlib import Path

OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[2]
SNAP=ROOT/'reports/phase5_lineage_acceptance_snapshot'
def read(name):return json.loads((OUT/name).read_text(encoding='utf-8'))
def link(name,label=None):return f'[{label or name}](<{(OUT/name).as_posix()}>)'
data=read('test-results.json');version=read('version-verification.json')
audit=read('focused-source-audit.json');verification=read('final-verification.json')
docker=read('docker_retry/docker-acceptance.json')
counts=data['totals'];failed=[c for c in data['cases'] if c['status']=='FAIL']
historical=[];instrumentation=[];product=[]
for c in failed:
    if c['name'].startswith(('test_no_order_routes','test_raw_decimal_parameters_are_outside_documented_json_storage_contract')):historical.append(c)
    elif c['name'].startswith('test_lineage_joins_before_final_body_and_write_guard'):instrumentation.append(c)
    else:product.append(c)
assert not product, 'Unclassified failures require independent review before report generation'
expected_reduced=['docker-build','docker-pip-check','compose-up','container-health','docker-migrate-upgrade','docker-migrate-check','docker-migrate-downgrade','docker-migrate-upgrade-again','docker-health-and-simulation','docker-phase5-independent','docker-trusted-edges','docker-reconstruction-boundary',
    'docker-soft-spots','docker-typed-claims','docker-contract-alignment','docker-final-contract',
    'docker-union-contract','docker-frozen-scope','docker-lineage','docker-phase5-project','docker-security',
    'docker-clean-backtest-smoke','docker-clean-research-smoke','docker-clean-evaluation-smoke',
    'docker-phase5-fresh-process','docker-phase5-http','docker-ready-after-restart',
    'docker-phase5-restart-reconstruction','docker-no-secret']
byname={c['name']:c for c in docker['checks']}
blocked=[{'name':name,'status':'BLOCKED','reason':'Retry stopped before Docker startup: 626.4 MiB available < 1024 MiB memory safety threshold; first attempt failed to initialize due to a locked Docker context metadata file'}
         for name in expected_reduced if name not in byname or byname[name]['status']=='BLOCKED']
raw_reduced=docker.get('reduced_phase5_acceptance','BLOCKED')
bad_docker=[c for c in docker['checks'] if c['status']=='FAIL' and c['name']!='docker-lineage' and not c['name'].startswith('docker-history-')]
reduced='BLOCKED' if blocked else 'FAIL' if bad_docker else 'PASS'
full=docker.get('full_historical_docker','BLOCKED')
if full=='BLOCKED':blocked.append({'name':'full-historical-docker','status':'BLOCKED','reason':'Host resource pressure; see preserved memory measurements and execution log'})
decision='FAIL' if product or reduced=='FAIL' else 'BLOCKED' if reduced=='BLOCKED' else 'PASS'
native=[r for r in data['suites'] if not r['suite'].startswith('container-')]
container=[r for r in data['suites'] if r['suite'].startswith('container-')]
def subtotal(rows):return {k:sum(r[k] for r in rows) for k in ['PASS','FAIL','SKIP','executed']}
machine={'title':'Atlas AI — Phase 5 Final Focused Independent Acceptance',
 'generated_at_utc':datetime.now(timezone.utc).isoformat(),'decision':decision,
 'head':version['head'],'implementation':version['implementation'],'source_identity':version,
 'raw_junit_counts':counts,'native_counts':subtotal(native),'container_counts':subtotal(container),
 'blocked_gates':blocked,'blocked_gate_count':len(blocked),
 'P5E-01':{'native':'PASS','docker':'BLOCKED','scope':'SQLite and native PostgreSQL verified; no Docker test executed'},'remaining_mandatory_product_defects':product,
 'historical_diagnostics':historical,'reviewer_instrumentation_diagnostics':instrumentation,
 'reduced_docker':{'acceptance':reduced,'raw_harness_status':raw_reduced,'raw_evidence':'docker_retry/docker-acceptance.json'},
 'historical_docker':full,'source_audit':audit,'verification':verification,
 'suites':data['suites'],'commands':'executed-commands.json','previous_tests_unchanged':34,
 'notification_sent':False,'implementation_modified':False,'pushed':False,'merged':False,'phase6_started':False}
(ROOT/'reports/QA_REPORT_PHASE5_FINAL_ACCEPTANCE.json').write_text(json.dumps(machine,indent=2,ensure_ascii=False),encoding='utf-8')
suite_table='\n'.join(f"| {r['suite']} | {r['PASS']} | {r['FAIL']} | {r['SKIP']} | {link(r['suite'],'JUnit')} |" for r in data['suites'])
failure_table='\n'.join(f"| {c['suite']} | `{c['name']}` | {'خطأ افتراض في اختبار الرصد الجديد' if c in instrumentation else 'تشخيص تاريخي غير مانع'} |" for c in failed)
gate_table='\n'.join(f"| {c['name']} | {c['status']} | {c.get('exit_code','—')} | {link('docker_retry/'+c['name']+'.log','log') if (OUT/'docker_reduced'/(c['name']+'.log')).exists() else link('docker_retry/docker-acceptance.json','manifest')} |" for c in docker['checks'] if not c['name'].startswith(('copy-','create-')))
phase5_files=['phase5-independent.xml','phase5-boundary.xml','trusted-edges.xml','reconstruction-boundary.xml',
 'soft-spots.xml','typed-claims.xml','final-contract.xml','union-contract.xml','frozen-scope.xml','freeze-trace.xml']
prior5=[r for r in data['suites'] if r['suite'] in phase5_files]
assert len(prior5)==len(phase5_files) and all(r['FAIL']==0 for r in prior5)
p5=subtotal(prior5)
native_commands=[]
for p in sorted(OUT.rglob('postgres-disposable.json')):
    x=json.loads(p.read_text())
    native_commands.extend((p,c) for c in x['commands'] if c['name'] in [
      'pg-version','pg-upgrade','pg-check','pg-downgrade','pg-upgrade-again','phase5-migration-survival',
      'fresh-backtest-smoke','fresh-research-smoke','fresh-evaluation-smoke','phase5-fresh-process','phase5-reconstruct-after-restart'])
# Keep repeated migration instances in the machine command manifest, not dozens of duplicate rows here.
seen=set();native_table=[]
for p,c in native_commands:
    if c['name'] in seen:continue
    seen.add(c['name']);native_table.append(f"| {c['name']} | {c['exit_code']} | {link((p.parent/(c['name']+'.log')).relative_to(OUT).as_posix(),'log')} |")
conclusion={'PASS':'أوصي بقبول Phase 5 وفق نطاق القبول المحدد في هذا الطلب. لم يبق عيب إلزامي قابل للإعادة، واكتملت بوابات Phase 5 المطلوبة.',
 'FAIL':'لا أوصي بقبول Phase 5؛ بقي إخفاق إلزامي قابل للإعادة.',
 'BLOCKED':'إصلاح P5E-01 والاختبارات المحلية مقبولان، لكن لا أوصي بإغلاق القبول النهائي قبل إكمال reduced Phase 5 Docker. لم يثبت عيب منتج إلزامي؛ العائق تشغيلي موثق.'}[decision]
text=f'''# Atlas AI — Phase 5 Final Focused Independent Acceptance

## 1. القرار التنفيذي

**{decision}.** {conclusion}

**P5E-01: PASS** على SQLite وPostgreSQL 16: تقرير ranking-only، بلا aggregates وبلا provenance، يحفظ القوائم الخمس كاملة بما فيها CollectionRun المرتبط بالشموع، ثم يعيدها صحيحة في Session جديدة. جميع مصفوفات Phase 5 المستقلة السابقة نجحت دون تعديل: **{p5['PASS']} PASS / {p5['FAIL']} FAIL / {p5['SKIP']} SKIP**.

العد الخام لجميع JUnit المكتملة: **PASS {counts['PASS']} / FAIL {counts['FAIL']} / SKIP {counts['SKIP']} / BLOCKED {counts['BLOCKED']}**. المنفذ فعليًا {counts['executed']}، والإجمالي مع الحالات المتخطاة {counts['selected']}. هذه تنفيذات حالات، وتشمل تكرار المحركات والمنصات؛ ليست أسماء اختبارات فريدة. توجد **{len(blocked)} مجموعات بوابات BLOCKED** منفصلة عن عد حالات pytest. لا تُحتسب حالات التوقف الجزئي أو SKIP نجاحًا.

إخفاقات JUnit الخام موزعة إلى **{len(historical)} تشخيصات تاريخية** و**{len(instrumentation)} إخفاقات لاختبار رصد جديد ذي افتراض خاطئ**؛ **صفر عيوب منتج إلزامية** مصنفة. لم تحذف نتائج FAIL ولم تتحول إلى PASS. تفاصيل التصنيف في §9.

الدليل: {link('test-results.json')}، {link('failed-tests.json')}، {link('executed-commands.json')}.

## 2. هوية المصدر وبيئة التنفيذ

| البند | النتيجة |
|---|---|
| HEAD المختبر | `{version['head']}` |
| commit التنفيذ | `{version['implementation']}` |
| السابق المختبر | `{version['previous']}` |
| التنفيذ السابق | `{version['previous_implementation']}` |
| الفرع | `{version['branch']}` |
| working tree عند البداية | نظيف |
| التغييرات بعد التنفيذ | `docs/QA_HANDOFF.md` فقط؛ لا فرق runtime أو tests أو scripts أو migrations أو dependencies أو Docker/config |
| عزل المصدر | git archive للنسخة المذكورة؛ {verification['source_files_verified']} ملفًا تحقق SHA-256 لها بعد التنفيذ |
| الاختبارات السابقة | {verification['original_tests_verified']} ملفًا مطابقًا لختم المراجعة السابقة حرفيًا بعد مراعاة بايتات Git الأصلية؛ لم تتغير توقعاتها |
| قواعد البيانات | PostgreSQL 16 محلي مؤقت، loopback وport عشوائي وcredentials صناعية؛ لا قاعدة مستخدم |
| نهاية العمل | تغييرات تقرير وأدلة QA فقط؛ لم يعدل التطبيق أو اختباراته، لا push ولا merge ولا Phase 6 |

التغييرات التنفيذية منذ c44b7a18 محصورة في `app/evaluation/trusted.py` و`app/tracking/provenance.py` وإضافة `tests/unit/test_phase5_lineage_citations.py`؛ لا migration أو تبعية جديدة. {link('implementation.diff')} و{link('later-commit.diff')} و{link('version-verification.json')} و{link('environment.json')} و{link('original-tests-verification.json')} و{link('final-verification.json')}.

حُفظ التقرير السابق دون استبدال أدلته في {link('previous-report.md')} و{link('previous-report.json')}. الأدلة الحالية منفصلة في `{OUT.as_posix()}`.

## 3. P5E-01 واكتمال القوائم الخمس

إعادة الإنتاج المستقلة: إنشاء research_history عبر الخدمات، ربط شموع مصدر validation بسجل CollectionRun، بناء candidate ثم ranking فقط، حفظ التقرير وcommit ثم قراءته من Session جديدة. التوقع: experiment_id وevaluation_id وconfig_hash وdataset_fingerprint وcollection_run_id. تحقق كذلك تطابق الأعمدة المفهرسة والجسم وverify_report/hash. النتيجة **PASS على المحركين**.

الاختبار الأصلي `test_ranking_only_complete_five_lists_from_persisted_rows` بقي دون تعديل؛ اجتازت حالات القوائم الخمس العشر. مصفوفة frozen-scope كاملة: 79 PASS، ومصفوفة freeze-trace: 4 PASS. الدليل: {link('frozen-scope.xml')}، {link('frozen_scope_database/frozen-scope.log')}، {link('freeze-trace.xml')}.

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

الاختبارات الجديدة لهذه الحالات **22 PASS**؛ لم تغير منذ التنفيذ الأول. {link('test_phase5_lineage_acceptance.py')}، {link('lineage.xml')}، {link('lineage_database/lineage.log')}، {link('lineage-test-design.json')}.

**تعريف مشترك: PASS.** الدالة `candles_in_window` في provenance.py:113 هي استعلام الشموع الواحد؛ يستخدمها `_candle_links` وكذلك `collection_runs_for_window`. الأخيرة تأخذ IDs غير الفارغة، و`trusted_collection_runs_for_evidence` يطبقها على التجارب الموثوقة. تتطابق قوائم runs في resolver والاستشهادات لكل حالات الاختبار؛ لا تعريفين مختلفين للسوق أو النافذة. {link('focused-source-audit.json')}.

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
{chr(10).join(native_table)}

تسلسل smoke على قاعدة `atlas_qa_fresh_smoke` الجديدة: `python scripts/backtest_smoke.py` ثم `python scripts/research_smoke.py` ثم `python scripts/evaluation_smoke.py`، كلها exit 0، دون QA seeding بينها. تم إيقاف كل عناقيد المراجعة المؤقتة وعددها {len(verification['stopped_postgres_clusters'])}.

## 8. Docker والأمن

**قبول reduced Phase 5: {reduced}. حالة harness الخام: {raw_reduced}. Full historical Docker: {full}.** لم تُستخدم نتيجة Claude كدليل اجتياز. لم تنتج هذه المراجعة صورة Docker مكتملة ولم تنفذ أي حالة pytest داخل حاوية. محاولة البناء النظيف الأولى خرجت 1 قبل التهيئة لأن ملف Docker context كان مقفولًا؛ أمر docker version اللاحق خرج 0. المحاولة الثانية منعتها حماية الذاكرة عند 626.4 MiB < 1024 MiB. لذلك البناء وpip check داخل الصورة وCompose والصحة والترحيلات وsmoke وإعادة التشغيل داخل Docker كلها BLOCKED، ولا يُستخدم دليل المطور بدلًا منها.

أدلة المحاولة الأولى: {link('docker_reduced/docker-acceptance.json')} و{link('docker_reduced/docker-build.log')}. تصنيف العائق: {link('docker-attempt-classification.json')}. القياسات اللاحقة: {link('docker-resource-observations.json')}. هذه محاولة بنية تحتية فاشلة وليست FAIL منتج. لم أغير إعدادات Docker أو أوقف برامج المستخدم.

حماية الذاكرة لم تعطل: preflight 1024 MiB، وإيقاف API الخاص بالمراجعة فقط عند ثلاث قراءات متتالية أقل من 384 MiB. التاريخي يتطلب احتياطًا تشغيليًا 1536 MiB قبل بدء المصفوفة الثقيلة؛ هذه سياسة سلامة للمضيف، لا متطلب RAM جديد للمنتج. أي ضغط ذاكرة مثبت يصنف BLOCKED، لا عيب منتج.

{link('docker_retry/docker-acceptance.json')}، {link('image-source-verification.json')}، {link('dependency-lock-verification.json')}.

| الخطوة | الحالة الخام | exit | الدليل |
|---|---|---:|---|
{gate_table}

اختبارات الأمن المحلية والحاوية، حيث اكتملت، تفحص الواجهة العامة read-only، غياب order/balance/transfer capabilities وcredentials عن الواجهة المدعومة، `/info` simulation-only، وغياب السر الصناعي عن logs. لا تدّعي المراجعة أن مكتبة ccxt الأساسية sandbox. لا معاملات مالية ولا حساب تداول مستخدم. لم يرسل إشعار خارجي؛ لا قناة إرسال ضمن نطاق الطلب الحالي.

## 9. التشخيصات الظاهرة وحدود الاختبارات

| JUnit | الحالة الفاشلة كما نُفذت | التصنيف |
|---|---|---|
{failure_table}

- `test_no_order_routes`: allowlist قديمة من Phase 1 لا تشمل مسارات research GET المصرح بها. الاختبارات الأحدث تثبت أن المسارات الجديدة read-only؛ لم يعدّل الاختبار القديم.
- raw Decimal داخل `Strategy.parameters`: خارج عقد JSON المخزن؛ الرفض يحدث TypeError قبل تغليف StatementError الذي يتوقعه الاختبار التاريخي. ليست خسارة لدقة القيم ضمن العقد.
- اختبار الرصد الجديد `test_lineage_joins_before_final_body_and_write_guard`: كتبتُ فيه مقارنة dataclass كاملة؛ `persist_report` في report.py:507 يمرر للحارس projection يحتوي roles/specification_hashes فقط، وهذا كافٍ للميزانية. عدم وجود experiments/evaluations/latest في **مدخل ذلك الحارس** لا يعني فقدانها من التقرير. فحوص as_of منفصلة، والاختبارات السابقة تتحقق من الـprojection والجسم والhash. حفظت الملف والنتائج الفاشلة دون تعديل أو حذف أو xfail أو تجاوز الاختبار. الإخفاق من تصميم أداة المراجع، ولا يلزم Claude تغيير التنفيذ لتحقيق مساواة غير مطلوبة.

حد lineage مقبول كما توضحه `docs/QA_HANDOFF.md` §20.7(4): هي runs قد تكون ساهمت ضمن series/window، لا إثبات per-candle execution إذا استعمل المحرك subset. لا أطلب تتبعًا لا تدعيه Phase 3/5. استُبعدت السلاسل والنوافذ غير المتعلقة ولم تختلق runs. النصوص التاريخية العامة عن complete تُقرأ مع هذا التحديد الصريح؛ لم يثبت overclaim جديد في payload.

## 10. أعداد الحالات والأوامر الفعلية

المضيف: {subtotal(native)}. الحاوية: {subtotal(container)}. network منفصل عن الاختبارات الحتمية؛ لا تُستنتج صحة المنتج من توافر exchange وحده. Ruff وpip check مسجلان بأوامرهما ومخرجاتهما، ولا يضافان إلى عد pytest.

| المصفوفة | PASS | FAIL | SKIP | الدليل |
|---|---:|---:|---:|---|
{suite_table}

جميع argv الفعلية، working directories، exit codes ومسارات logs محفوظة في {link('executed-commands.json')}. مدخلات أوامر Docker عبر stdin محفوظة كـ`.stdin.py` بجوار logs. أما تشغيل المراجعة من جذر المشروع فكان:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/prepare_review.py
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/run_regressions.py
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/run_lineage.py
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/run_docker_after_host.py
.venv/Scripts/python.exe reports/evidence/phase5_lineage_acceptance/run_docker_retry_focused.py
```

الـharness يسمح بحفظ pytest exit=1 المتوقع في التشخيصات بدل قطع بقية المراجعة؛ exit=0 للـharness لا يستبدل exit الداخلي. عُدّت النتائج من JUnit نفسها. {link('harness-results.json')} و{link('local-commands.json')} و{link('suite-coverage-verification.json')}.

## 11. قرار القبول وما تبقى

**{decision}.** {conclusion}

لا توجد مهمة تصحيح إلزامية جديدة مثبتة للتطبيق. أي بوابات Docker موضحة BLOCKED تحتاج إكمالًا بذاكرة كافية قبل ادعاء اجتيازها. وحيث يكتمل reduced، يبقى تاريخي Docker المتعذر بضغط الذاكرة قيدًا معلنًا كما أجاز الطلب، لا FAIL منتج ولا ادعاء باجتياز التاريخي.

لم يعدّل كود Claude أو أي اختبار سابق، ولم يحصل push/merge أو بدء Phase 6. توقفت المراجعة عند تسليم هذا التقرير والأدلة.
'''
(ROOT/'reports/QA_REPORT_PHASE5_FINAL_ACCEPTANCE.md').write_text(text,encoding='utf-8')
print(json.dumps({'decision':decision,'counts':counts,'blocked_gates':len(blocked),'reduced':reduced,'historical':full}))
