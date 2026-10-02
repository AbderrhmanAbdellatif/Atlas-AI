"""Build the Arabic review from preserved machine-readable evidence."""
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
SNAP = ROOT / 'reports/phase4_qa_snapshot'
SHA = 'b386577a74ad1535a9b4258e32e8ac3e034fe64d'
BASE = 'a1f593d131112942cb0364d771431eb99c6a8b40'
results = json.loads((OUT/'test-results.json').read_text(encoding='utf-8'))
docker = json.loads((OUT/'docker-acceptance.json').read_text())
final = json.loads((OUT/'final-verification.json').read_text())
environment = json.loads((OUT/'environment.json').read_text())

commands = []
for item in json.loads((OUT/'local-commands.json').read_text()):
    commands.append(item | {'cwd':str(SNAP),'manifest':'local-commands.json','log':item['name']+'.log'})
for file in sorted(OUT.rglob('postgres-disposable.json')):
    for item in json.loads(file.read_text())['commands']:
        commands.append(item | {'cwd':str(SNAP),'manifest':file.relative_to(OUT).as_posix(),'log':(file.parent/(item['name']+'.log')).relative_to(OUT).as_posix()})
for item in docker['checks']:
    commands.append(item | {'cwd':str(SNAP),'manifest':'docker-acceptance.json','log':item['name']+'.log' if 'command' in item else None})
commands += final['commands']
commands.append({'name':'contract-audit','command':[environment['executable'],str(OUT/'contract_audit.py')],'cwd':str(ROOT),'env':{'PYTHONPATH':str(SNAP)},'exit_code':0,'log':'contract-audit.log'})
(OUT/'command-index.json').write_text(json.dumps(commands,indent=2,ensure_ascii=False),encoding='utf-8')

def link(label, path, line=None):
    file = Path(path)
    if not file.is_absolute():file = ROOT/file
    target = file.as_posix() + (f':{line}' if line else '')
    return f'[{label}](<{target}>)'

def evidence(name):return link(name,OUT/name)
def source(name,line):return link(name+':'+str(line),name,line)

bugs = [
    {'id':'P4-01','severity':'Medium','title':'ظهور المدخل المرفوض في أخطاء التحقق والسجل النهائي',
     'files':[{'path':'app/strategies/validator.py','line':132},{'path':'app/strategies/validator.py','line':206},{'path':'app/strategies/validator.py','line':224},{'path':'app/research/repository.py','line':261},{'path':'app/research/repository.py','line':291}],
     'test_prefixes':['test_rejection_issues_never_echo_hostile_values','test_json_rejection_persists_without_echo_in_errors','test_rejected_timeframe_never_enters_final_log','test_force_isolated_rejected_timeframe_log'],
     'acceptance_relationship':'مخالفة صريحة لعقد validator الآمن، docs/phase-4.md §4، وطلب حماية الأخطاء والسجلات.'},
    {'id':'P4-02','severity':'High','title':'تجاوز الحد نصف المفتوح وقراءة شمعة من الفترة التالية',
     'files':[{'path':'app/research/service.py','line':317},{'path':'app/research/service.py','line':334}],
     'test_prefixes':['test_research_half_open_window_excludes_next_role_boundary'],
     'acceptance_relationship':'مخالفة ResearchPeriod نصف المفتوح وعزل نوافذ البحث، §11.'},
    {'id':'P4-03','severity':'High','title':'تسجيل بصمة مواصفة لا تطابق القاعدة المنفذة وقبول سجل مرفوض في التقييم',
     'files':[{'path':'app/research/service.py','line':265},{'path':'app/research/service.py','line':349},{'path':'app/research/service.py','line':355}],
     'test_prefixes':['test_evaluation_refuses_mismatched_specification_identity','test_rejected_record_cannot_be_evaluated_as_accepted'],
     'acceptance_relationship':'مخالفة ربط المواصفة المقبولة بالتجربة وإعادة الإنتاج، §9.'},
    {'id':'P4-04','severity':'High','title':'دورة واحدة تنشئ قاعدة جديدة وتقيّمها مباشرة على TEST',
     'files':[{'path':'app/research/service.py','line':403},{'path':'app/research/service.py','line':440}],
     'test_prefixes':['test_new_model_rule_cannot_immediately_evaluate_test_window'],
     'acceptance_relationship':'مخالفة frozen-specification rule الموثقة في service.py:17–19 وحماية فترة الاختبار.'},
    {'id':'P4-05','severity':'Medium','title':'حفظ مواصفة مقبولة مرتبطة بنسخة فرضية غير موجودة',
     'files':[{'path':'app/database/models.py','line':739},{'path':'app/research/repository.py','line':211}],
     'test_prefixes':['test_database_rejects_orphan_specification_reference'],
     'acceptance_relationship':'خلل مرجعي فعلي في سجل البحث. لا يُفترض أن FK بعينه شرط إصدار مستقل؛ الأثر هو إمكان سجل يتيم عبر واجهة repository.'},
    {'id':'P4-06','severity':'Medium','title':'NOT يحوّل نافذة مؤشر غير مكتملة إلى إشارة دخول',
     'files':[{'path':'app/strategies/compiler.py','line':136},{'path':'app/strategies/compiler.py','line':143}],
     'test_prefixes':['test_not_of_unavailable_window_remains_unavailable'],
     'acceptance_relationship':'تعارض واجهة compiler مع بقاء النافذة غير المكتملة unavailable؛ حماية warmup في محرك Phase 3 تحد الأثر.'},
    {'id':'P4-07','severity':'Medium','title':'النموذج الحتمي الافتراضي يقترح قاعدة مختلفة عن الفرضية التي كتبها',
     'files':[{'path':'app/research/model.py','line':136},{'path':'app/research/model.py','line':190}],
     'test_prefixes':['test_default_model_proposes_the_rule_its_hypothesis_describes'],
     'acceptance_relationship':'تعارض فرضية → مواصفة ودقة provenance في النموذج المضمن؛ ليس عيبًا في مزود خارجي مؤجل.'},
]
for bug in bugs:
    bug['failed_executions']=[{'suite':c['suite'],'name':c['name']} for c in results['cases'] if c['status']=='FAIL' and any(c['name'].startswith(prefix) for prefix in bug['test_prefixes'])]
assert sum(len(b['failed_executions']) for b in bugs)==44
known = [c for c in results['cases'] if c['status']=='FAIL' and c['name'].startswith('test_raw_decimal_parameters_are_outside_documented_json_storage_contract')]
assert len(known)==2

document = {
    'title':'Atlas AI — Independent Phase 4 QA Report','language':'ar','generated_utc':datetime.now(timezone.utc).isoformat(),
    'tested_commit':SHA,'accepted_baseline':BASE,'branch':'fix/phase1-qa-remediation','overall':'FAIL','phase4_accepted':False,
    'counts':results['totals'],'counting_policy':results['counting_policy'],
    'suites':results['suites'],'bugs':bugs,'prior_known_diagnostic_failed_executions':2,
    'infrastructure':{'postgres16':'PASS','clean_docker_build':'PASS','compose_health':'PASS','migrations':'PASS','restart_persistence':'PASS','docker_acceptance_with_product_tests':'FAIL','docker_command_checks':dict(Counter(c['status'] for c in docker['checks'])),'blocked':0},
    'environment':environment,'evidence_directory':str(OUT),'command_index':str(OUT/'command-index.json'),'case_results':str(OUT/'test-results.json'),
    'source_unchanged':True,'old_qa_test_files_unchanged':19,'new_qa_test_cases_host':185,'notification_sent':False,
    'decision_ar':'لا تُقبل Phase 4. عزل النوافذ وربط القاعدة المنفذة بالمواصفة المقبولة وأمان الأخطاء بها إخفاقات قابلة لإعادة الإنتاج. البنية التحتية متاحة ومختبرة.'
}
(ROOT/'reports/QA_REPORT_PHASE4.json').write_text(json.dumps(document,indent=2,ensure_ascii=False),encoding='utf-8')

labels = {
 'project.xml':'المشروع: الوحدات والتكامل الافتراضي', 'postgres-executed.xml':'كل تكامل PostgreSQL للمشروع',
 'network.xml':'الشبكة العامة، منفصلة', 'independent.xml':'Phase 1: QA والأمن والتسجيل', 'live-http.xml':'HTTP/TCP حي',
 'phase2-review.xml':'Phase 2: المراجعة الأصلية', 'decimal-zero.xml':'الصفر الموقّع الأصلي', 'zero-acceptance.xml':'قبول الصفر والدقة',
 'phase3-review.xml':'Phase 3: المراجعة الأصلية', 'phase3-followup.xml':'Phase 3: المتابعة', 'phase3-collection.xml':'تكامل الجمع والمحاكاة',
 'determinism.xml':'حتمية Decimal', 'remediation.xml':'قبول معالجة Phase 3', 'decimal-stored.xml':'Decimal عبر التخزين',
 'migration-backfill.xml':'ترحيل بيانات Phase 3 السابقة', 'lossless.xml':'التمثيل canonical دون فقد', 'boundaries.xml':'حدود العقد السابقة',
 'phase4-review.xml':'Phase 4: الاختبارات المستقلة الجديدة', 'phase4-followup.xml':'Phase 4: متابعة العيوب والترحيل',
 'container-remediation.xml':'إعادة اختبارات مختارة داخل Docker'
}
order = ['project.xml','postgres-executed.xml','network.xml','independent.xml','live-http.xml','phase2-review.xml','decimal-zero.xml','zero-acceptance.xml','phase3-review.xml','phase3-followup.xml','phase3-collection.xml','determinism.xml','remediation.xml','decimal-stored.xml','migration-backfill.xml','lossless.xml','boundaries.xml','phase4-review.xml','phase4-followup.xml','container-remediation.xml']
table = '| المجموعة ودليل JUnit | PASS | FAIL | SKIP | BLOCKED | exit للـ pytest |\n|---|---:|---:|---:|---:|---:|\n'
for name in order:
    row = next(s for s in results['suites'] if s['suite']==name)
    table += f"| {labels[name]} — {evidence(name)} | {row['PASS']} | {row['FAIL']} | {row['SKIP']} | 0 | {1 if row['FAIL'] else 0} |\n"
table += '| **المجموع** | **2184** | **46** | **5** | **0** | — |\n'

bug_table = '| ID | الخطورة | المشكلة | تنفيذات الفشل |\n|---|---|---|---:|\n'
for b in bugs:bug_table += f"| {b['id']} | {b['severity']} | {b['title']} | {len(b['failed_executions'])} |\n"

report = f'''# Atlas AI — Independent QA Report — Phase 4

## 1. القرار التنفيذي

**Overall: FAIL — Phase 4 غير مقبولة للإصدار.** البنية التحتية عملت فعليًا: PostgreSQL 16 وDocker والبناء النظيف والترحيلات وفحوص الصحة والحفظ بعد إعادة التشغيل نجحت. سبب الرفض عيوب قابلة لإعادة الإنتاج في أمان أخطاء التحقق، وحدود نوافذ البحث، وربط التقييم بالمواصفة المقبولة، وحماية فترة TEST.

العدّ الفعلي من ملفات JUnit: **2230 تنفيذًا للاختبارات = 2184 PASS + 46 FAIL**، إضافة إلى **5 SKIP**، و**0 BLOCKED**. المجموع المحدد 2235 حالة. تتضمن الأعداد إعادة بعض الحالات على Windows وداخل Linux/Docker؛ ليست 2230 اختبارًا فريدًا. لم أعدّ SKIP أو deselected نجاحًا، ولم أضف أوامر البناء والفحوص المساعدة إلى عدد pytest.

**44 تنفيذًا فاشلًا ترتبط بسبع مشكلات Phase 4** موضحة أدناه. الفشلان الآخران إعادة لاختبار تشخيصي قديم يفترض نوع استثناء خاصًا لمدخل Decimal خام خارج عقد JSON المدعوم؛ أبقيته دون تعديل وأعرض نتيجته FAIL كما حدثت، ولا أعيد فتح قبول Phase 3 بسببه.

## 2. الإصدار والبيئة وسلامة المراجعة

| البند | القيمة |
|---|---|
| SHA المختبر | `{SHA}` |
| خط أساس Phase 3 المقبول | `{BASE}` |
| الفرع | `fix/phase1-qa-remediation` |
| تاريخ التنفيذ | 2026-09-20، Europe/Istanbul |
| المضيف | Windows build 26200، Python 3.11.9 داخل `.venv` |
| PostgreSQL المحلي | 16.10، عناقيد مؤقتة مستقلة على loopback ومنافذ عشوائية |
| Docker | Engine 29.8.0 / Docker Desktop 4.91.0 / Compose v5.5.1، Linux/WSL2 |
| Python داخل الصورة | {(OUT/'image-python.log').read_text().strip()} |
| الصورة المختبرة | `{docker['image']}` |
| Snapshot المصدر | {link('phase4_qa_snapshot',SNAP)} |

قُرئت وثائق `phase-4.md` و`QA_HANDOFF.md` و`architecture.md`، وملفات schema/validator/compiler/research/evaluation/persistence والترحيل الجديد، ومقارنة الكود مع خط الأساس. الدليل: {evidence('implementation.diff')} و{evidence('changed-files.txt')}. تغييرات app/tests/docs/scripts: 28 ملفًا، 6671 إضافة و278 حذفًا؛ قائمة Git الكاملة تشمل أيضًا تقارير وأدلة سابقة.

اختُبرت نسخة أرشيف من SHA المحدد. تحقق ختامي من **127 ملف مصدر** ومن تطابق **19 ملف QA مستقل سابق** حرفيًا مع بصماتها السابقة، إضافة إلى اختبار `reports/qa_tests/test_independent.py` المنقول مع المصدر. لا تغييرات في تنفيذ Claude أو اختباراته أو وثائقه أو الاختبارات السابقة؛ كل إضافاتي تحت `reports/`. لا push ولا merge ولا Phase 5. أدلة السلامة: {evidence('final-verification.json')}، {evidence('original-tests-verification.json')}، {evidence('protected-working-tree-diff.log')}.

## 3. الاختبارات المنفذة والأعداد

المتوقع للاختبارات الداخلة في العقد: نجاح assertions دون خطأ. النتيجة الفعلية وexit موضحان هنا؛ تفاصيل كل حالة ورسالة فشلها في {evidence('test-results.json')}، والفشل فقط في {evidence('failed-tests.json')}.

{table}

كل **1130 اختبارًا تابعًا للمشروع** نجح: 1038 افتراضيًا، و85 PostgreSQL، و7 شبكة. تشغيل الاختبارات الافتراضي استبعد 92 حالة بالـ markers؛ نُفذت هذه الحالات لاحقًا في المجموعتين المنفصلتين. بلغت تغطية الأسطر في التشغيل الافتراضي نحو 95%، لكنها لا تكفي لإثبات معايير القبول كما تظهر العيوب المستقلة.

حالات SKIP الخمس هي فروع SQLite لاختبارات تزامن PostgreSQL أو حماية SQL غير الموعودة على SQLite. نُفذت نظائرها على PostgreSQL ونجحت. لم يُتجاوز اختبار بسبب غياب PostgreSQL أو Docker.

الاختبار القديم `test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]` فشل على المضيف وفي Docker: البيانات الخام غير القابلة لتسلسل JSON تُرفض، لكن الاستثناء الفعلي `TypeError` بدل `StatementError` الذي يتوقعه الاختبار. هذا التمييز موثق في المراجعة السابقة؛ ليس قبولًا لبيانات فاسدة ولا تراجعًا مثبتًا في Phase 4.

### الأوامر الفعلية وإعادة التنفيذ

كل `argv` وcwd وexit محفوظ في {evidence('command-index.json')}، مع سجل مستقل `.log` و`.exit`. أوامر pytest التالية شُغلت من snapshot، باستخدام `C:/Users/ABDULRAHMAN/AiBot/.venv/Scripts/python.exe`. متغيرات اتصال PostgreSQL ضُبطت فقط داخل مشغلات إنشاء البيئة المؤقتة؛ لا ينبغي توجيهها إلى قاعدة موجودة.

```powershell
# من C:/Users/ABDULRAHMAN/AiBot
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_local.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_disposable_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_review_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_determinism_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_followup_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_collection_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_remediation_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_decimal_stored_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_migration_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_lossless_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_boundaries_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_phase4_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_phase4_followup_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_research_restart.py
& .venv/Scripts/python.exe reports/evidence/phase4_independent/run_docker_acceptance.py
```

المشغلات تنشئ البيئة وتجمع الأدلة ثم تنظف التشغيل حتى عندما ترجع اختبارات العيوب exit=1؛ **exit للمشغل ليس بديلًا عن exit للـ pytest**. أمرَي الاختبارات الجديدة الفعليين:

```text
python -m pytest ../evidence/phase4_independent/test_phase4_independent.py -c pyproject.toml --junitxml=../evidence/phase4_independent/phase4-review.xml
python -m pytest ../evidence/phase4_independent/test_phase4_followup.py -c pyproject.toml --junitxml=../evidence/phase4_independent/phase4-followup.xml
```

نتيجتهما **153 PASS / 17 FAIL، exit=1** و**10 PASS / 5 FAIL، exit=1**. النسخ الأصلية الجديدة محفوظة ولم تُعدّل للحصول على PASS. اختبار سجل PostgreSQL في الملف الأول لم يعزل إعداد logger السابق، لذلك نجاحه وحده لا يثبت الأمان؛ أُضيف اختبار مستقل `force=True` يتحقق أولًا من وجود الحدث، وفشل على المحركين. لم يُعدّل الاختبار الأول.

## 4. نتائج المراجعة الوظيفية والمعمارية

| المجال | النتيجة المستقلة |
|---|---|
| خط الأساس والاستيراد | PASS للاختبارات السابقة الداخلة في العقد؛ 9 حالات استيراد بعملية Python جديدة تغطي الوحدات الثلاث منفردة وجميع ترتيباتها وlazy re-exports. لم تظهر تبعية على استيراد سابق. TYPE_CHECKING والتأجيل يغيران رسم الاستيراد، دون تراجع محاكاة مثبت. |
| schema المغلق | PASS ضمن واجهة المستندات المدعومة: حقول exec/eval/expression/command/module/url في المواقع المختبرة مرفوضة؛ discriminator غير معروف، callable، أشجار غير صالحة، SQL/shell في مواضع الأرقام، والإزاحات المستقبلية مرفوضة. لا تنفيذ تعبيري أو استيراد ديناميكي للمستند. description نص خامل مسموح عمدًا. |
| النظر إلى المستقبل داخل compiler | PASS للإزاحات 0 و1 و5000، ورفض القيم السالبة/المشوهة/5001؛ تغيير الشموع بعد T لم يغير القرار عند T لكل أنواع الشروط والمعاملات المختبرة. هذا منفصل عن تسرب **حد الفترة** P4-02. |
| validator | يرفض ولا يصلح صامتًا؛ تعدد الأخطاء والتكرار حتميان في المدخلات المختبرة. **FAIL لأمان path/detail والسجل: P4-01**. |
| compiler والحساب | نتائج يدوية لـ SMA/stdev/highest/lowest/sum، مصادر OHLCV، المقارنات الست، boolean/crossing، وحتمية Decimal نجحت؛ **P4-06** عند NOT لنافذة غير مكتملة. |
| الهوية canonical | إعادة ترتيب القاموس والتمثيل العددي المكافئ لا تغير hash؛ اختلاف عند الجزء 1e-60 محفوظ؛ السياق العددي العدائي لا يغير النتيجة أو سياق المستدعي. **ربط الهوية بالتقييم يفشل: P4-03**. |
| الإصدارات وعدم التعديل | إضافة نسخ للحالة، بقاء النسخ القديمة، changed/unchanged specification، ومنع ORM UPDATE/DELETE نجحت. PostgreSQL يرفض SQL UPDATE/DELETE لكل الجداول الأربعة. توجد فجوة مراجع P4-05. |
| evidence | الأنواع الأربعة محفوظة؛ FACT مع URL/paper/research_note مرفوض؛ الأنواع والمحددات المشوهة وغياب provenance للمؤلف model مرفوضة. تكرار نفس المرجع محفوظ كسجلين متسلسلين؛ لا عقد يفرض حذف المكرر الدلالي. لا يتم جلب locator أو التحقق من صدق العلم الذي يصفه. |
| النموذج وLLM | دورة البحث تعمل دون مفتاح أو مزود أو SDK خارجي؛ مخرجات نموذج عدائية تمر بالـ validator وتُرفض دون تجربة. **النموذج الافتراضي يغير القاعدة بين الفرضية والمواصفة: P4-07**. |
| أدوار النوافذ | رفض role مجهول، نافذة خارج الدور وTEST على DRAFT نجح. **FAIL لنهاية الفترة P4-02 ولدورة TEST المباشرة P4-04**. اسم التدريب في التنفيذ development؛ full دور صريح موثق ولم أعتبره عيبًا بذاته. |
| تكامل Phase 3 | تكرار المسار الصحيح أعاد النتائج الكاملة والإشارات والأوامر والتداولات والمقاييس وdataset fingerprint وconfig hash نفسها، قبل وبعد restart. حماية T/T+1 والرسوم والانزلاق واختبارات Decimal السابقة نجحت. |

راجعت أصناف `IssueCode` الاثني عشر. فحص المدخلات سجل تسعة أصناف فعلية؛ `unsupported_indicator` و`future_data` و`arbitrary_code` أسماء معلنة، لكن mapper يصنف أمثلتها ضمن `malformed_expression` و`invalid_parameter` و`unknown_field`. `entry=never` يولد `ambiguous_timing` و`impossible_lookback`. هذا تصنيف خشن صريح في الكود، لا دليل على تجاوز التحقق، ولم أجعله شرط إصدار جديدًا. الدليل {evidence('contract-audit.json')}.

## 5. العيوب القابلة لإعادة الإنتاج

{bug_table}

الفشل في أكثر من محرك وداخل Docker محسوب كتنفيذات متعددة للمشكلة نفسها، لا كعيوب جديدة. لجميع خطوات إعادة الإنتاج التالية استخدم مشغلَي Phase 4 المؤقتين أعلاه؛ اسم الاختبار يحدد الـ reproducer الكامل المحفوظ.

### P4-01 — المدخل المرفوض يظهر في الأخطاء والسجل

**الخطورة: Medium.** المواقع: {source('app/strategies/validator.py',132)}، {source('app/strategies/validator.py',206)}، {source('app/strategies/validator.py',224)}، {source('app/research/repository.py',261)}، {source('app/research/repository.py',291)}.

1. جهّز payload صالحًا من fixture `payload()`.
2. ضع العلامة الصناعية `QA_RAW_HOSTILE` في schema_version أو timeframe أو symbol غير صالح أو discriminator أو اسم حقل إضافي.
3. نفذ `parse_specification()` واقرأ `ValidationReport.as_dict()`؛ ولـ timeframe نفذ `submit_specification()` ثم اقرأ `validation_issues` والسجل JSON النهائي بعد `configure_logging(..., force=True)`.

**المتوقع:** معلومات خطأ ثابتة وآمنة ومسار لا يعيد المدخل العدائي؛ لا يُسجل timeframe مرفوض. **الفعلي:** echo للعلامة في الرسالة أو المسار، وحفظها في error payload؛ والسجل النهائي يتضمن `"event_type":"specification_recorded", "status":"rejected", "timeframe":"QA_RAW_HOSTILE"`.

الاختبارات: `test_rejection_issues_never_echo_hostile_values`، `test_json_rejection_persists_without_echo_in_errors`، `test_force_isolated_rejected_timeframe_log`. تكرر الأثر على SQLite وPostgreSQL وفي Docker. هذه **إعادة بث نص غير موثوق مثبتة**؛ ليست ادعاء تسريب بيانات اعتماد حقيقية. حفظ المستند المرفوض نفسه في document جزء مقصود من التدقيق وليس هذا العيب.

**الإجراء المطلوب:** رسائل ثابتة بحسب نوع الخطأ بدل `msg` الخام أو `repr` للمدخل؛ ترميز آمن لمواضع المفاتيح غير المعروفة؛ تسجيل timeframe فقط بعد نجاح التحقق أو استخدام قيمة ثابتة للمرفوض. المحافظة على المستند الأصلي في قناة التدقيق المخصصة. العقد: docs/phase-4.md §4.

### P4-02 — نهاية الفترة تشمل أول شمعة من الدور التالي

**الخطورة: High.** المواقع: {source('app/research/service.py',317)} و{source('app/research/service.py',334)}.

1. خزّن 20 شمعة اصطناعية كل ساعة بدءًا من `2026-01-01T00:00:00Z`.
2. أعلن development `[00:00,06:00)` وvalidation `[06:00,12:00)`.
3. قيّم المواصفة بالدور الافتراضي development وافحص Experiment.period_end وdataset_rows.

**المتوقع:** 6 شموع تنتهي عند 06:00 دون شمعة تفتح 06:00. **الفعلي:** **7 شموع، period_end=07:00** مقابل حد الفرضية 06:00. مرّر service الحد نصف المفتوح كما هو إلى loader ذي end شامل لوقت فتح الشمعة. حارس الدور قَبِل الحد ثم تجاوزته البيانات الفعلية.

الاختبار: `test_research_half_open_window_excludes_next_role_boundary`، فشل على المحركين والمضيف والحاوية. **الإجراء المطلوب:** مواءمة استعلام Phase 4 مع `[start,end)` والتحقق من بيانات التجربة وmetadata معًا، دون كسر العقد الشامل المقبول في Phase 3. هذا يمنع عزلًا صحيحًا لـ development/validation/test وفق §11.

### P4-03 — التقييم لا يربط المواصفة المنفذة بالسجل المقبول

**الخطورة: High.** المواقع: {source('app/research/service.py',265)}، {source('app/research/service.py',349)}، {source('app/research/service.py',355)}.

1. احفظ مواصفة A بشرط close > 5.
2. أنشئ مواصفة B صالحة بشرط close > 999.
3. مرّر StoredSpecification الخاصة بـ A وspecification الخاصة بـ B إلى `evaluate_specification()`، ثم commit واقرأ التقييم.
4. في reproducer الثاني مرّر StoredSpecification مرفوضة مع مواصفة صالحة منفصلة.

**المتوقع:** رفض عدم التطابق والسجل المرفوض قبل التنفيذ، أو تحميل المواصفة المقبولة مباشرة من السجل الموثوق. **الفعلي:** تشغيل B مع تسجيل hash الخاصة بـ A؛ وفي الحالة الثانية evaluation_hash فارغة مع `validation_status="accepted"`.

```text
claimed  = 09e5aa674f085106eb9e0baff2052e1ad8cac8cf4722c3ecaa3a2df7bd4df842
executed = 2de67c6ff01083b2da92c08179338681307c023ff7720285340e2e4473dcbea1
```

الاختباران: `test_evaluation_refuses_mismatched_specification_identity` و`test_rejected_record_cannot_be_evaluated_as_accepted`. لا يحتاج reproducer إلى تعديل SQL أو تجاوز Pydantic؛ يستخدم واجهة الخدمة وأنواعًا عادية. **الإجراء المطلوب:** التحقق من وجود الصف وقبوله وانتمائه للفرضية/الإصدار وتطابق hash، والأفضل اشتقاق التنفيذ من canonical المحفوظ نفسه. الأثر: سجل غير صحيح لإعادة الإنتاج، مخالف §9.

### P4-04 — تجاوز قاعدة تجميد المواصفة قبل TEST

**الخطورة: High.** المواقع: {source('app/research/service.py',403)} و{source('app/research/service.py',440)}؛ العقد الصريح في بداية الملف عند السطر 17.

1. نموذج حتمي يرجع فرضية جديدة ومواصفة صالحة، مع نوافذ development/validation/test.
2. استدعِ `run_research_cycle(..., split_role="test")` مرة واحدة.

**المتوقع:** رفض تقييم قاعدة أُنشئت للتو على النافذة المحجوزة للحكم النهائي. **الفعلي:** تُنشأ الفرضية والمواصفة، تُرفع الحالة إلى VALIDATED بمجرد قبول schema، ثم ينفذ TEST في الاستدعاء نفسه. لا يرفع `PeriodGuardError`.

الاختبار: `test_new_model_rule_cannot_immediately_evaluate_test_window`؛ تكرر على المحركين وداخل Docker. نجاح حارس TEST على DRAFT مباشرة لا يغطي هذا المسار. **الإجراء المطلوب:** فصل إنشاء/اقتراح القاعدة عن تقييم TEST، وربط TEST بمواصفة مقبولة ومجمّدة سابقًا وفق دورة الحياة الموثقة؛ لا يكفي تحويل enum في الاستدعاء نفسه.

### P4-05 — مرجع فرضية يتيم يُقبل ويُحفظ

**الخطورة: Medium.** المواقع: {source('app/database/models.py',739)} و{source('app/research/repository.py',211)}.

مرّر إلى `record_specification()` تقرير تحقق صالحًا، وhypothesis_id عشوائية غير موجودة وhypothesis_version=999، ثم commit. **المتوقع:** رفض المرجع غير الموجود؛ **الفعلي:** سجل مواصفة accepted محفوظ. `test_database_rejects_orphan_specification_reference` أثبت ذلك على PostgreSQL الحقيقي وكذلك SQLite وفي Docker.

**الإجراء المطلوب:** تحقق مرجعي صريح داخل repository أو قيد مركب مناسب إلى `(hypothesis_id,version)`؛ راجع ارتباطات evaluations المماثلة. لا أزعم أن كل جدول يخلو من FK: evidence يرتبط بصف الفرضية، وevaluation يرتبط بالتجربة. العيب المثبت هو رابط specification→hypothesis. هذه ملاحظة سلامة بيانات مرتبطة بقابلية تتبع البحث، ولا أجعل وجود FK بعينه شرطًا جديدًا للقبول.

### P4-06 — NOT لنافذة غير مكتملة ينتج ENTER

**الخطورة: Medium، والأثر محدود بحماية warmup.** الموقع: {source('app/strategies/compiler.py',143)}.

استخدم شرطًا `not(compare(SMA(period=3), ...))` مع تاريخ من شمعة واحدة، ثم استدعِ `CompiledStrategy.decide()` مع position فارغة. **المتوقع وفق عقد unavailable:** HOLD حتى اكتمال المدخل؛ **الفعلي:** المقارنة غير المتاحة تعود False ثم تقلبها NOT إلى True فيصدر ENTER.

الاختبار `test_not_of_unavailable_window_remains_unavailable` فشل على المضيف والحاوية. **لم أثبت صفقة مبكرة عبر محرك Phase 3 المعتاد** لأن effective_warmup يمنع ذلك هناك. **الإجراء المطلوب:** نقل unavailable خلال التركيبات boolean أو فرض اكتمال lookback في واجهة compiler، مع إبقاء حماية المحرك. لا أعتمد على هذه الملاحظة وحدها لرفض الإصدار.

### P4-07 — فرضية SMA 2/16 تتحول إلى مواصفة SMA 6/10

**الخطورة: Medium.** المواقع: {source('app/research/model.py',136)} و{source('app/research/model.py',190)}.

أنشئ `DeterministicResearchModel()` دون تثبيت fast/slow، وResearchContext ببيانات fixture الافتراضية. استدعِ `generate_hypothesis(context)` ثم `propose_specification(hypothesis)`.

**المتوقع:** المواصفة تختبر القاعدة التي تصفها الفرضية وprovenance. **الفعلي:** hypothesis parameters هي `{{"fast":2,"slow":16}}` بينما specification parameters هي `{{"fast":6,"slow":10}}`. السبب اشتقاق الأولى من context.fingerprint والثانية من hypothesis.content_hash. تكرار كل مرحلة حتمي لكنه حتمي لقاعدتين مختلفتين.

الاختبار `test_default_model_proposes_the_rule_its_hypothesis_describes` فشل على المضيف وداخل Docker. **الإجراء المطلوب:** تحديد نافذتي SMA مرة واحدة وحفظهما في مصدر واضح للفرضية ثم استعمالهما في المواصفة؛ اختبر المسار الافتراضي دون fast/slow مثبتين. fixture المثبتة في smoke لا تكشف هذا العيب.

## 6. PostgreSQL والترحيلات وDocker

**PostgreSQL والبنية التشغيلية: PASS. قبول المنتج داخل Docker: FAIL بسبب الاختبارات أعلاه.** لا يوجد blocker للبنية المحلية.

استُخدمت 13 بيئة PostgreSQL محلية مؤقتة، إضافة إلى cluster خاص بـ Compose باسم `{docker['project']}` وقواعد QA منفصلة للـ regressions والـ restart والـ research. لم أستخدم قاعدة مستخدم أو إنتاج. أُوقفت العناقيد الـ13، وأُزيلت حاويات وvolumes مشروع Compose الخاص بهذه المراجعة، وأُزيل ملف `.env` المؤقت. بقيت الصورة والأدلة للمراجعة.

| الفحص | الأمر/المسار الفعلي | النتيجة والدليل |
|---|---|---|
| PostgreSQL project integration | `python -m pytest -m postgres ...` داخل runner المؤقت | 85 PASS / exit=0، {evidence('postgres-executed.xml')} |
| سلسلة الترحيلات الست | `python -m alembic upgrade head` ثم `check` ثم `downgrade base` ثم `upgrade head` | كلها exit=0؛ {evidence('phase4_database/pg-upgrade.log')}، {evidence('phase4_database/pg-check.log')} |
| إبقاء بيانات Phase 3 | downgrade إلى `9f2c41d7ba85`، زرع experiment، upgrade/downgrade مرتين والمقارنة | PASS، {evidence('phase4-followup.xml')} |
| atomic failure للترحيل الجديد | جدول تصادمي داخل قاعدة QA فقط، فشل upgrade متوقع ثم rollback | PASS: revision بقيت السابقة ولم يبق جدول جزئي؛ إزالة التصادم ثم upgrade ناجح |
| SQL UPDATE/DELETE | كل من research_hypotheses وstrategy_specifications وresearch_evidence وhypothesis_evaluations | الرفض وrollback نجحا؛ ORM على المحركين، triggers على PostgreSQL |
| بناء نظيف | `docker build --no-cache --progress=plain -t {docker['image']} .` | exit=0، {evidence('docker-build.log')} |
| الاعتماديات بالصورة | `docker run --rm {docker['image']} pip check` ومقارنة pip freeze بالقفل وعلامات Linux | exit=0، No broken requirements found؛ {evidence('docker-pip-check.log')}؛ lock مطابق |
| التشغيل دون root | `docker run --rm {docker['image']} whoami` | atlas / exit=0، {evidence('docker-user.log')} |
| Compose والصحة | `docker compose --project-name {docker['project']} --file <snapshot>/docker-compose.yml up -d --build --wait --wait-timeout 180` | postgres وapi healthy؛ HTTP health/ready=ok، {evidence('compose-ps.log')} |
| Phase 2 داخل الحاوية | docker_zero_collect.py ثم verify بعد restart | PASS، {evidence('docker-zero-collect.log')} و{evidence('docker-zero-persistence.log')} |
| Phase 3 داخل الحاوية | docker_phase3.py وdeep_replay_seed/verify | PASS قبل/بعد restart، {evidence('docker-deep-replay.log')} |
| Phase 4 داخل الحاوية | تشغيل scripts/research_smoke.py عبر runpy في قاعدة atlas_qa_research | 9 checks PASS / exit=0، {evidence('docker-research-smoke.log')} |
| QA الموسع داخل الحاوية | pytest لثمانية ملفات، argv والنص المرسل محفوظان في runner | 411 PASS / 23 FAIL / exit=1، {evidence('docker-remediation-tests.log')} |
| حفظ نسخ الفرضية والجداول الأربعة | research_restart_seed.py ثم restart فعلي ثم research_restart_verify.py | PASS محليًا وفي الحاوية، {evidence('research_restart_database/deep-replay-verify.log')} و{evidence('docker-research-replay.log')} |

السلسلة: `1087bf9d32ee → 2a4f1c9b7d10 → 446507b390b4 → 687b325adec0 → 9f2c41d7ba85 → b17a83531441`. نُفذت صعودًا ونزولًا، واستعادة triggers والتحقق من atomic rollback عمليًا؛ وجود ملف الترحيل لم يُستخدم دليل نجاح.

سجل Docker يحوي **57 عملية/بوابة ناجحة وواحدة فاشلة** هي batch الاختبارات المستقلة. هذا عدّ أوامر وعمليات إعداد ونسخ أيضًا، وليس 58 اختبار pytest إضافيًا. تقرير Docker النهائي نفسه FAIL وصحيح؛ لا أسمي نجاح build قبولًا للمنتج. تفاصيل commands والصورة وhealth: {evidence('docker-acceptance.json')}.

## 7. الأمن والسجلات وحدود المحاكاة

اختبارات Phase 1 المستقلة الـ74 نجحت، بما فيها bytes المتداخلة وLogRecord.msg/args وIPv6 DSN وrepr/JSON والتسجيل المنظم والاستثناءات. طلبات HTTP/TCP الحية نجحت. لم يظهر سر قاعدة QA الاصطناعي في سجلات التشغيل أو /info. لا استخدام لاعتمادات حقيقية في المدخلات الهجومية.

`app/errors.py` وSAFE_DIAGNOSTIC_FIELDS **لم يتغيرا أصلًا منذ خط أساس Phase 3**؛ الحقول التسعة المذكورة في الطلب موجودة قبل Phase 4. تدقيق المصدر:

| الحقل | المصدر/الحد الفعلي |
|---|---|
| experiment_id | UUID ينشئه النظام |
| strategy | ثابت Phase 3 أو اسم specification مطابق regex وبحد 64 حرفًا؛ تعليق class constant لا يصف مصدر Phase 4 بالكامل |
| symbol | يحتوي `/`، وليس تحقق عضوية لدى البورصة؛ لا يصح وصفه كقائمة موثوقة شاملة |
| timeframe | قيمة متحققة في المسار المقبول؛ **نص مرفوض مقتطع في مسار record_specification، P4-01** |
| status | enums للحالة/الحكم |
| reason | reason codes ثابتة في log call sites الخاصة بـ Phase 4؛ نص سبب الانتقال محفوظ في قاعدة البيانات ولا يسجَّل كرسالة حرة |
| bars / trades / orders | أعداد صحيحة |

لا يزيل نجاح redaction مسؤولية منع إدخال النص غير الموثوق إلى السجل. P4-01 خرق مؤكد لهذا العقد، مع التمييز بين echo العلامة الصناعية وتسريب credential مثبت.

فحص واجهة PublicExchange على المضيف والحاوية لم يجد مسارًا مدعومًا لـ create_order/cancel_order/withdraw/deposit/transfer/set_leverage/fetch_balance/fetch_positions؛ ولا حقول اعتماد مفعّلة، ولا freqtrade. بقيت `/info` تُظهر dry_run_only=true وlive_trading_supported=false. compilation يصل إلى محاكي Phase 3 فقط، بلا eval/exec أو شبكة/نظام ملفات يوجهها المستند. الدليل {evidence('security-static-runtime.log')} و{evidence('docker-security.log')}.

هذا تحقق لواجهة البحث والبيانات العامة المدعومة، **وليس sandbox ضد شيفرة Python خبيثة خارجها**؛ مكتبة ccxt نفسها أوسع من wrapper. لم تُنفذ أي معاملة مالية أو وصول إلى حساب تداول موثّق.

## 8. القيود والملاحظات غير المانعة بذاتها

- الشبكة العامة اختُبرت منفصلة: 7 PASS؛ لم تُربط اختبارات الوحدات بحالة بورصة خارجية. هذا يثبت الإتاحة أثناء التنفيذ فقط.
- لا external LLM adapter في النطاق، ولا اختبار مزود غائب. الدورة الحتمية بلا مفاتيح عملت. لا optimisation أو Phase 5.
- SQLite تعتمد حارس ORM فقط؛ لم أطلب حماية SQL triggers مماثلة كشرط إضافي. التزامن وSQL immutability اختُبرا على PostgreSQL الحقيقي.
- evidence تخزن ادعاء المصدر ولا تثبت صحته؛ URLs نصوص خاملة وdescription يسمح نثرًا بما فيه نص يشبه الكود. لم تُصنف هذه الحدود المقصودة كتنفيذ تعسفي.
- fuzz محدود إلى حالات موثقة، وليس إثباتًا رياضيًا لكل مدخل؛ لا استنتاج أمان عام من التغطية المرتفعة.
- لم تُشغّل GitHub Actions؛ المهمة الحالية طلبت البنية المحلية وقد نُفذت. لا أدعي نجاح CI، ولا أضيفه blocker جديدًا. بقيت ملاحظتا /info غير الموثق والقفل دون hashes كما في الوثائق.
- فحص contract_audit المساعد واجه خطأ تجهيز أولًا: helper `payload(entry=[])` استبدل القائمة الفارغة بشرط افتراضي. حُفظت المحاولة في contract-audit-attempt1.log وcontract_audit_attempt1.py، ثم جرى تمرير القائمة مباشرة في **المسبار الجديد فقط**. لا خطأ منتج ولا تغيير اختبار سابق؛ نتائج pytest لم تتأثر.
- لم يُرسل إشعار Telegram ضمن هذه المراجعة؛ التقارير والأدلة محفوظة محليًا. لا ادعاء تسليم إشعار.

## 9. الإجراءات المطلوبة من Claude Code وRelease Gate

1. عالج P4-01 في **مصدر التشخيص**، وأعد الاختبارات التي تثبت عدم echo في path/detail/validation_issues والسجل النهائي المعزول.
2. عالج P4-02 بحدود نصف مفتوحة متسقة في الاستعلام والـ metadata، واختبار شمعة الحد على PostgreSQL.
3. اربط execution بالمواصفة المخزنة المقبولة وهويتها وملكيتها وإصدارها؛ ارفض mismatch وrejected record قبل المحاكاة — P4-03.
4. امنع اقتراح قاعدة جديدة والحكم عليها مباشرة في TEST ضمن نفس دورة البحث — P4-04، وفق قاعدة frozen specification الحالية.
5. ارفض المرجع اليتيم في P4-05؛ حافظ على append-only والـ rollback والبيانات السابقة أثناء أي ترحيل جديد.
6. صحح انتشار unavailable خلال NOT في P4-06 مع المحافظة على warmup المحرك.
7. استعمل مجموعة معلمات واحدة للفرضية والمواصفة في النموذج الافتراضي — P4-07.
8. أعد الملفات المستقلة نفسها دون تخفيف assertions، ثم كامل regression وPostgreSQL وDocker. لا يكفي نجاح مجموعة المشروع الحالية أو smoke مثبت المعلمات.

**قرار القبول النهائي: FAIL.** لا أوصي بقبول Phase 4 رسميًا قبل معالجة عيوب العقد الإلزامي وإعادة إثبات النتائج. لا أعيد فتح P1/P2/P3 بلا دليل جديد، ولا أبني القرار على حقول غير مدعومة أو شروط إصدار مخترعة. لم أعدّل التنفيذ ولم أدمج الفرع.

النتائج المقروءة آليًا: {link('QA_REPORT_PHASE4.json','reports/QA_REPORT_PHASE4.json')}. الأدلة الكاملة وبصماتها: {evidence('evidence-sha256.json')}.
'''
(ROOT/'reports/QA_REPORT_PHASE4.md').write_text(report,encoding='utf-8')
manifest = {p.relative_to(OUT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.rglob('*')) if p.is_file() and '__pycache__' not in p.parts and p.name!='evidence-sha256.json'}
(OUT/'evidence-sha256.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
print(json.dumps({'report':str(ROOT/'reports/QA_REPORT_PHASE4.md'),'overall':'FAIL','counts':results['totals'],'bugs':len(bugs),'evidence_files':len(manifest)},indent=2))
