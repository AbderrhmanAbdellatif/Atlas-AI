"""Assemble evidence-backed Arabic acceptance report for the requested SHA only."""
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
SNAP=ROOT/'reports/phase4_final_acceptance_snapshot'
SHA='c2ae2b18c362b9e40cd188045eb0d0bd2dbc0e0b'
IMPL='ae46fa255635a51a07804d5e3ab965f6c3e692a0'
OLD='b386577a74ad1535a9b4258e32e8ac3e034fe64d'
results=json.loads((OUT/'test-results.json').read_text(encoding='utf-8'))
docker=json.loads((OUT/'docker-acceptance.json').read_text())
final=json.loads((OUT/'final-verification.json').read_text())
assert docker.get('own_stack_removed') and final['commit']==SHA
env=json.loads((OUT/'environment.json').read_text())
totals=results['totals']
cases=results['cases']

commands=[]
for record in json.loads((OUT/'local-commands.json').read_text()):
    commands.append(record|{'cwd':str(SNAP),'log':record['name']+'.log','manifest':'local-commands.json'})
for file in sorted(OUT.rglob('postgres-disposable.json')):
    for record in json.loads(file.read_text())['commands']:
        commands.append(record|{'cwd':str(SNAP),'log':(file.parent/(record['name']+'.log')).relative_to(OUT).as_posix(),'manifest':file.relative_to(OUT).as_posix()})
for record in docker['checks']:
    commands.append(record|{'cwd':str(SNAP),'log':record['name']+'.log' if 'command' in record else None,'manifest':'docker-acceptance.json'})
commands.extend(final['commands'])
(OUT/'command-index.json').write_text(json.dumps(commands,indent=2,ensure_ascii=False),encoding='utf-8')

def link(label,path,line=None):
    path=Path(path)
    if not path.is_absolute():path=ROOT/path
    return f'[{label}](<{path.as_posix()}{":"+str(line) if line else ""}>)'
def ev(name):return link(name,OUT/name)
def src(name,line):return link(name+':'+str(line),name,line)

bug_defs=[
    {'id':'P4F-01','related':'P4-03','severity':'High','title':'هوية التقييم ما زالت تأتي من StoredSpecification الممررة بدل الصف المحمّل',
     'files':[{'path':'app/research/service.py','line':531},{'path':'app/research/service.py','line':568}],
     'prefixes':['test_wrong_hash_in_handle_never_corrupts_evaluation_identity','test_existing_but_conflicting_handle_version_cannot_misattribute_run'],
     'mandatory_basis':'طلب المراجعة §5: wrong hash وهوية السجل يجب أن تطابق القاعدة المنفذة؛ docs/phase-4.md §9.'},
    {'id':'P4F-02','related':'P4-04','severity':'High','title':'تقييم سابق rejected بلا تجربة يفتح نافذة TEST',
     'files':[{'path':'app/research/service.py','line':419},{'path':'app/research/repository.py','line':494}],
     'prefixes':['test_rejected_prior_evaluation_does_not_unlock_test'],
     'mandatory_basis':'طلب المراجعة §6: rejected in-sample evaluation؛ لا يكفي وجود صف مرفوض لإثبات فحص القاعدة قبل TEST.'},
]
for bug in bug_defs:
    bug['failed_cases']=[{'suite':c['suite'],'name':c['name']} for c in cases if c['status']=='FAIL' and any(c['name'].startswith(p) for p in bug['prefixes'])]
    assert bug['failed_cases']
known=[c for c in cases if c['status']=='FAIL' and c['name'].startswith('test_raw_decimal_parameters_are_outside_documented_json_storage_contract')]
new_failures=sum(len(b['failed_cases']) for b in bug_defs)
assert totals['FAIL']==new_failures+len(known)
for name in ['phase4-review.xml','phase4-followup.xml']:
    row=next(row for row in results['suites'] if row['suite']==name)
    assert row['FAIL']==row['SKIP']==0

statuses={
    'P4-01':{'original':'PASS','acceptance':'PASS'},
    'P4-02':{'original':'PASS','acceptance':'PASS'},
    'P4-03':{'original':'PASS','acceptance':'FAIL','remaining':'P4F-01'},
    'P4-04':{'original':'PASS','acceptance':'FAIL','remaining':'P4F-02'},
    'P4-05':{'original':'PASS','acceptance':'PASS'},
    'P4-06':{'original':'PASS','acceptance':'PASS'},
    'P4-07':{'original':'PASS','acceptance':'PASS'},
}
report_json={
    'title':'Atlas AI — Phase 4 Corrected Final Independent Acceptance',
    'generated_utc':datetime.now(timezone.utc).isoformat(),'tested_head':SHA,'implementation_remediation':IMPL,'previous_tested_commit':OLD,
    'branch':'fix/phase1-qa-remediation','version_gate':'PASS','tip_is_handoff_only':True,'overall':'FAIL','phase4_accepted':False,
    'counts':totals,'counting_policy':results['counting_policy'],'original_phase4_host':{'PASS':185,'FAIL':0,'SKIP':0,'BLOCKED':0},
    'original_defects':statuses,'remaining_defects':bug_defs,'known_prior_diagnostic_failed_executions':len(known),
    'suites':results['suites'],'postgres16':'PASS','docker_infrastructure':'PASS','docker_acceptance_with_regressions':docker['acceptance'],
    'docker_command_check_counts':dict(Counter(c['status'] for c in docker['checks'])),
    'environment':env,'source_files_verified':final['snapshot_files_verified'],'original_qa_files_verified':final['original_independent_files_verified'],
    'source_unchanged':True,'push_or_merge':False,'phase5_started':False,'notification_sent':False,
    'case_results':str(OUT/'test-results.json'),'command_index':str(OUT/'command-index.json'),'evidence_directory':str(OUT)
}
(ROOT/'reports/QA_REPORT_PHASE4_FINAL_ACCEPTANCE.json').write_text(json.dumps(report_json,indent=2,ensure_ascii=False),encoding='utf-8')

labels={
 'project.xml':'المشروع الافتراضي','postgres-executed.xml':'تكامل PostgreSQL للمشروع','network.xml':'الشبكة العامة منفصلة',
 'independent.xml':'Phase 1 QA والأمن','live-http.xml':'HTTP/TCP حي','phase2-review.xml':'Phase 2 QA الأصلي',
 'decimal-zero.xml':'الصفر الموقّع الأصلي','zero-acceptance.xml':'قبول دقة الأرقام والصفر','phase3-review.xml':'Phase 3 QA الأصلي',
 'phase3-followup.xml':'Phase 3 متابعة','phase3-collection.xml':'الجمع والمحاكاة','determinism.xml':'حتمية Decimal',
 'remediation.xml':'معالجة Phase 3','decimal-stored.xml':'Decimal المخزّن','migration-backfill.xml':'ترحيل بيانات Phase 3',
 'lossless.xml':'canonical دون فقد','boundaries.xml':'حدود العقد السابقة','phase4-review.xml':'Phase 4 الأصلي — 170 حالة',
 'phase4-followup.xml':'Phase 4 الأصلي — 15 حالة','corrected-review.xml':'حالات الطلب المصحح — إضافات مستقلة',
 'container-remediation.xml':'إعادة QA داخل Docker'}
table='| المجموعة ودليل JUnit | PASS | FAIL | SKIP | BLOCKED | pytest exit |\n|---|---:|---:|---:|---:|---:|\n'
for name,label in labels.items():
    row=next(r for r in results['suites'] if r['suite']==name)
    table+=f"| {label} — {ev(name)} | {row['PASS']} | {row['FAIL']} | {row['SKIP']} | {row['BLOCKED']} | {1 if row['FAIL'] else 0} |\n"
table+=f"| **الإجمالي** | **{totals['PASS']}** | **{totals['FAIL']}** | **{totals['SKIP']}** | **{totals['BLOCKED']}** | — |\n"

report=f'''# Atlas AI — Phase 4 Corrected Final Independent Acceptance

## 1. القرار التنفيذي وتصحيح نطاق الإصدار

**Overall: FAIL.** هذا الحكم مبني على تنفيذ جديد على **`{SHA}`**، وليس على التقرير السابق. نجحت الاختبارات المستقلة الأصلية الـ185 كلها، وثبت إصلاح المسارات الأصلية لـ P4-01…P4-07. لكن الحالات الإضافية المطلوبة صراحة في هذه المراجعة كشفت **فجوتين باقيتين في P4-03 وP4-04**، تكررتا على SQLite وPostgreSQL، ثم داخل Docker.

التقرير السابق `QA_REPORT_PHASE4.md` يخص **`{OLD}` فقط**؛ لا أستخدم نتيجة FAIL السابقة دليلًا على فشل المعالجة الحالية، ولم أعد طلب إصلاح العيوب السبعة بصيغتها القديمة.

الأعداد الفعلية: **{totals['executed']} تنفيذًا = {totals['PASS']} PASS + {totals['FAIL']} FAIL**، إضافة إلى **{totals['SKIP']} SKIP**، و**{totals['BLOCKED']} BLOCKED**. المجموع المحدد {totals['selected']}. يشمل العد إعادة حالات على المضيف وداخل الحاوية، ولا يمثل اختبارات فريدة. لم تُحسب SKIP أو deselected كنجاح، ولم تُضف أوامر البناء إلى عدد pytest.

من حالات الفشل، **{new_failures}** تنفيذًا للفجوتين الحاليتين، و**{len(known)}** إعادة لاختبار تشخيصي قديم خارج عقد JSON المدعوم، موضح أدناه. **Docker وPostgreSQL متاحان واجتازا البوابات التشغيلية**؛ سبب الرفض وظيفي في عقد البحث والتدقيق، وليس عائق بنية تحتية.

## 2. تثبيت النسخة قبل الاختبارات

| البند | ما تحقق فعليًا |
|---|---|
| HEAD المطلوب والمختبر | `{SHA}` |
| SHA تنفيذ المعالجة | `{IMPL}` |
| الفرع | `fix/phase1-qa-remediation` |
| النسخة السابقة للمقارنة | `{OLD}` |
| b386577 → ae46fa25 | تغييرات validator/compiler/research، ثلاثة composite FK وترحيل d28f2cabc5e3، اختبارات المعالجة والوثائق |
| ae46fa25 → c2ae2b18 | **docs/QA_HANDOFF.md فقط**: استبدال placeholder بمرجع SHA وتنويه بأن tip هو الالتزام التالي؛ لا تغيير إنتاج أو اختبار أو dependency |
| تاريخ التنفيذ | 2026-09-21، Europe/Istanbul |

أُجري `git rev-parse HEAD` قبل QA وجرى التأكيد مرة أخرى في النهاية. لم يلزم WRONG_VERSION لأن الرأس مطابق. أُنشئت snapshot مباشرة بـ `git archive` من SHA المطلوب، وتحقق ختامي من **{final['snapshot_files_verified']} ملفًا**، ومن تطابق **{final['original_independent_files_verified']} ملف QA سابقًا حرفيًا** مع أدلته السابقة. يتضمن ذلك ملفي Phase 4 الأصليين دون تعديل. اختبار `reports/qa_tests/test_independent.py` محفوظ كذلك ضمن snapshot المصدر.

أدلة المقارنة: {ev('version-verification.json')}، {ev('implementation.diff')}، {ev('tip.diff')}، {ev('original-tests-verification.json')}، {ev('final-verification.json')}. التنفيذ الفعلي استورد app من {link('snapshot',SNAP)}. لا تعديل لكود Claude أو الاختبارات القديمة، ولا push أو merge أو Phase 5. الإضافات محصورة في التقارير والأدلة والاختبارات المستقلة الجديدة.

البيئة: Python 3.11.9 على Windows build 26200، PostgreSQL **16.10** محليًا، Docker Engine 29.8.0 / Compose v5.5.1؛ Python داخل الصورة **{(OUT/'image-python.log').read_text().strip()}**. التفاصيل وبصمة الصورة في {ev('environment.json')} و{ev('final-verification.json')}.

## 3. حالة P4-01 حتى P4-07

| العيب | الاختبارات الأصلية | التحقق الإضافي المطلوب | الحالة النهائية |
|---|---|---|---|
| P4-01 | PASS | hostile schema_version/timeframe/symbol/unknown key/discriminator، قيم متداخلة ونص code-like؛ report/detail/path وexception وvalidation_issues وJSON log بلا العلامة؛ document يحتفظ بالأصل | **PASS** |
| P4-02 | PASS | development→validation وvalidation→test؛ 6 شموع لكل نافذة `[0,6)` و`[6,12)`؛ open_time=end غير موجود؛ dataset والـ Experiment والـ evaluation متسقة | **PASS** |
| P4-03 | PASS | التنفيذ من السجل المحمّل، رفض specification مختلفة وسجل rejected وhypothesis/version خاطئة، fresh Session ناجح؛ **wrong hash أو version متناقضة داخل StoredSpecification تفسد الهوية المسجلة** | **FAIL جزئي — P4F-01** |
| P4-04 | PASS | رفض دورة جديدة على TEST وhash أخرى؛ السماح بعد development/validation الصحيحة؛ version جديدة بنفس hash مقبولة وتغيير hash يحتاج تاريخًا جديدًا؛ **صف سابق rejected يفتح TEST** | **FAIL جزئي — P4F-02** |
| P4-05 | PASS | pre-check للمراجع، ثلاثة FK مركبة وRESTRICT؛ raw SQL على PostgreSQL يرفض النسخ اليتيمة بـ SQLSTATE 23503؛ rollback ناجح؛ ترحيل بيانات بحث موجودة دون فقد | **PASS** |
| P4-06 | PASS | Kleene، bool(UNAVAILABLE) يرفع TypeError، decide لا يتحرك إلا عند `is True` للدخول والخروج؛ 1 وNone وFalse وUNKNOWN لا تولد إشارة | **PASS** |
| P4-07 | PASS | النموذج الافتراضي دون fast/slow مثبتة، ثم حفظ وإعادة تحميل HypothesisDraft في Session جديدة؛ provenance وperiods المقترحة تطابق الأصل | **PASS** |

لا أعيد فتح P4-01 أو P4-02 أو P4-05 أو P4-06 أو P4-07. كما لا أدعي أن reproducer القديم لـ P4-03/P4-04 ما زال يفشل؛ **الفشل الحالي في حالات حدية محددة طلبها المستخدم**، بعد نجاح السيناريوهات القديمة.

### تفاصيل أمن التشخيص

اختبر المسبار الجديد سبع هجمات على محركين: 14 PASS، مع وجود الحدث النهائي في stream قبل تأكيد غياب العلامة الصناعية `QA_P4F_HOSTILE_PAYLOAD`. استُخدمت `force=True` لعزل إعداد logger. فُحص نص `SpecificationRejected` أيضًا، ولم يُكتفَ بنتيجة parser.

مراجعة call sites الحالية في research لا تجد مسارًا يسجل `record.document`؛ يُقرأ لإعادة التحقق أو التنفيذ، ويُحفظ في قناة التدقيق. السجل عند الرفض يستخدم قيمة ثابتة للـ timeframe. نجاح ذلك لا يشمل كودًا مستقبليًا أو Python خبيثة خارج الواجهة الموثقة.

### تفاصيل Kleene

نُفذت NOT U=U، T AND U=U، F AND U=F، T OR U=T، F OR U=U، وترتيب المعاملات المعكوس وNOT متداخلة. نجحت جميعها. كما نجحت حالات decide للدخول والخروج، بما فيها كائن UNKNOWN وTrue حرفيًا و1 العددي. الاختبارات الأصلية ما زالت تغطي عدم قراءة المستقبل وحتمية الحسابات.

## 4. جميع نتائج الاختبارات

{table}

**المشروع وحده: 1196 PASS** = 1097 افتراضيًا + 92 تكامل PostgreSQL + 7 شبكة. اختلاف رقم PostgreSQL عن claim الـhandoff (91 PASS و1 SKIP) سببه أنني فعّلت اختبار إعادة تشغيل خادم QA وأجريته فعليًا؛ لا SKIP في مجموعة PostgreSQL الحالية. الاختبارات الأصلية Phase 4: **170+15=185 PASS على المضيف**، وأُعيدت جميعها داخل الحاوية بنجاح.

الملف الجديد {ev('test_corrected_acceptance.py')} يضم **70 حالة**: 64 PASS و6 FAIL على المضيف؛ failures موزعة على محركين لثلاثة reproducers تخص مشكلتين. نُفذ الملف نفسه داخل الحاوية دون تغيير. جميع أسماء الحالات والنتائج والأزمنة في {ev('test-results.json')}، وإخفاقاتها في {ev('failed-tests.json')}.

حالات SKIP الخمس قديمة ومعلنة: ثلاث حالات تزامن Phase 2 خاصة بـ PostgreSQL تحت parameter SQLite؛ وحماية SQL والتزامن لـ Phase 3 تحت SQLite. نُفذت نظائر PostgreSQL ونجحت. لم يُخفَ فشل بإضافة skip.

الاختبار القديم `test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]` فشل على المضيف وفي الحاوية: يُرفض Decimal الخام داخل JSON، لكن actual exception هي TypeError بدل StatementError المتوقع في التشخيص القديم. هذا خارج عقد parameters القابل للتسلسل JSON، ومصنف كذلك في المراجعة السابقة. بقي الاختبار نفسه دون تخفيف، والنتيجتان **FAIL عدديًا**؛ لا أعتمد عليهما لرفض Phase 4.

Ruff: **PASS، exit=0، All checks passed!** — {ev('ruff.log')}. pip check على المضيف: **PASS، exit=0، No broken requirements found.** — {ev('pip-check.log')}. اختبارات الشبكة العامة منفصلة وأثبتت الإتاحة وقت التنفيذ فقط.

## 5. الفجوات المتبقية — بأدلة الإصدار الصحيح

### P4F-01 — التنفيذ من قاعدة صحيحة، لكن metadata من مقبض غير متطابق

**Severity: High. متعلق بـ P4-03.** المواقع: {src('app/research/service.py',310)} ثم {src('app/research/service.py',531)} و{src('app/research/service.py',568)}.

`load_accepted_specification()` يحمّل الصف باستخدام row_id ويتحقق من document وhash المخزنة، وهذا أصلح السيناريو القديم. لكن `evaluate_specification()` يعود ويكتب specification_id/version/hash من **المعامل stored_specification**، وليس الصف الذي تحقق منه. لا يُفحص اتساق حقول هذا المعامل مع row_id.

**إعادة الإنتاج الأولى — wrong hash المطلوبة في §5:**

1. أنشئ فرضية وبيانات اصطناعية ومواصفة صالحة `close > 5` عبر repository/service.
2. انسخ StoredSpecification بـ `dataclasses.replace(..., specification_hash='0'*64)`؛ أبقِ row_id وبقية الهوية كما هي.
3. نفذ `evaluate_specification(..., stored_specification=wrong)` دون specification اختيارية، ثم commit.
4. قارن HypothesisEvaluation.specification_hash وEvaluationResult.specification_hash مع Experiment.strategy_parameters.specification_hash.

**Expected:** رفض المقابض غير المتسقة، أو استخدام الهوية الموثوقة من الصف في جميع النتائج. **Actual:** التنفيذ hash A، لكن التقييم والنتيجة يعرضان 64 صفرًا:

```text
executed = 09e5aa674f085106eb9e0baff2052e1ad8cac8cf4722c3ecaa3a2df7bd4df842
recorded = 0000000000000000000000000000000000000000000000000000000000000000
returned = 0000000000000000000000000000000000000000000000000000000000000000
```

**إعادة الإنتاج الثانية — version موجودة لكن متناقضة:** احفظ نسخة 2 صحيحة لنفس specification_id بقاعدة `close > 999`. مرّر row_id للنسخة 1 مع version/hash للنسخة 2. تُنفذ القاعدة الأولى، ويُنسب التقييم إلى النسخة 2:

```text
cited_version = 2
cited_hash    = 2de67c6ff01083b2da92c08179338681307c023ff7720285340e2e4473dcbea1
executed_hash = 09e5aa674f085106eb9e0baff2052e1ad8cac8cf4722c3ecaa3a2df7bd4df842
```

الاختباران: `test_wrong_hash_in_handle_never_corrupts_evaluation_identity` و`test_existing_but_conflicting_handle_version_cannot_misattribute_run`. فشلا على SQLite وPostgreSQL وعلى المضيف وداخل Docker: **8 تنفيذات FAIL**. الدليل {ev('corrected_database/corrected-review.log')} و{ev('docker-remediation-tests.log')}.

لا يتطلب reproducer تعديل قاعدة البيانات أو تعطيل trigger أو تغيير كود الإنتاج؛ إنه تمرير بيانات غير متسقة إلى API الخدمة كما طلب اختبار wrong hash. ليس ادعاء ثغرة عن بُعد أو تداول فعلي؛ الأثر هو فساد نسب نتيجة البحث، مخالف docs/phase-4.md §9 وطلب أن الهوية المسجلة تطابق القاعدة المنفذة دائمًا.

**الإجراء المطلوب:** استخدم specification_id/version/hash من SpecificationRecord المحمّل في record_evaluation وEvaluationResult، وارفض عدم تطابق حقول StoredSpecification إذا كانت جزءًا من عقد المدخل. اختبر handle مختلفة وصالحة جزئيًا وكذلك النسخة الموجودة ذات hash مختلفة. نجاح FK وحده لا يحمي المعنى.

### P4F-02 — سجل rejected سابق يحتسب فحصًا صالحًا لفتح TEST

**Severity: High. متعلق بـ P4-04.** المواقع: {src('app/research/service.py',391)} و{src('app/research/service.py',423)}، والاستعلام في {src('app/research/repository.py',494)}.

1. احفظ فرضية ومواصفة مقبولتين، وانقل الفرضية إلى VALIDATED.
2. من خلال `repository.record_evaluation()` احفظ صفًا لنفس hash، split_role=development، **validation_status=rejected، verdict=invalid_data، experiment_id=None**، ثم commit. لا توجد تجربة سابقة تفحص القاعدة.
3. استدعِ `evaluate_specification(..., split_role='test')`.

**Expected وفق حالة rejected in-sample المطلوبة في §6:** LifecycleError وعدم تشغيل TEST. **Actual:** الخدمة تفتح TEST وتُنشئ تجربة. الحارس يرشح بـ hash والدور فقط؛ لا يرفض الحالة rejected أو غياب التجربة السابقة.

الاختبار `test_rejected_prior_evaluation_does_not_unlock_test` فشل على المحركين والمضيف والحاوية: **4 تنفيذات FAIL**. لا يستخدم SQL مباشرًا أو تحديث سجل immutable؛ الصف أُضيف عبر repository API الحالي. حدود الأثر: المسار الطبيعي evaluate_specification يكتب validation_status=accepted، لكن الحارس يثق بأي صف سابق تُرجعه repository، وهو بالضبط حد الثقة المطلوب اختباره في الطلب المصحح.

**الإجراء المطلوب:** تعريف وتطبيق شرط أهلية واضح للتقييم السابق، يستبعد rejected والسجل الذي لا يثبت فحص القاعدة، مع المحافظة على شرط نفس hash والدور in-sample. أضف الاختبار الحالي إلى ضمانات الخدمة. **لا أطلب أن تكون الاستراتيجية رابحة**، ولا أجعل الربح أو SUPPORTED_IN_SAMPLE شرطًا لفتح TEST؛ المطلوب أن يكون الفحص السابق مؤهلًا فعلًا وفق دورة الحياة.

## 6. PostgreSQL والمراجع والترحيلات

**نتيجة البنية وقواعد المراجع: PASS.** استُخدمت قواعد قابلة للتخلص منها فقط، على PostgreSQL 16.10. عدد العناقيد المحلية المتوقفة بعد العمل: **{len(final['postgres_clusters'])}**. لكل منها مسار وميناء خاصان، ولا اتصال بقاعدة مستخدم أو إنتاج.

نجحت السلسلة ذات **7 revisions**:

```text
1087bf9d32ee → 2a4f1c9b7d10 → 446507b390b4 → 687b325adec0
→ 9f2c41d7ba85 → b17a83531441 → d28f2cabc5e3
```

نُفذت `alembic upgrade head` و`alembic check` و`alembic downgrade base` ثم `upgrade head` على قواعد QA. شُغلت أيضًا تجربة مستقلة ببيانات Phase 4 **موجودة قبل d28f2cabc5e3**، صعودًا ونزولًا مرتين مع مقارنة كل صف في الجداول الأربعة، وظهور القيود الثلاثة بعد الصعود. لم تُفقد البيانات.

القيود `specification_hypothesis_version` و`evaluation_hypothesis_version` و`evaluation_specification_version` موجودة مركبة وبـ RESTRICT. تجاوز repository باستخدام INSERT مباشر إلى PostgreSQL لنسخ غير موجودة رُفض فعليًا بـ **23503**، ثم rollback واستمرار الاستخدام. على SQLite ثبت pre-check، ولم أستنتج حماية raw SQL حين foreign_keys غير مفعّل.

فحوص ORM/SQL append-only الأصلية وترحيل بيانات Phase 3 وatomic rollback السابقة ما زالت ناجحة. إعادة التشغيل المحلية أبقت الجداول الأربعة ونسخ الفرضية ونتائج المحاكاة والمقاييس وhashes نفسها. دليل النسخ وإعادة التشغيل: {ev('research_restart_database/deep-replay-verify.log')}.

## 7. Docker والبنية التشغيلية

الصورة `{docker['image']}` بُنيت **--no-cache** من snapshot المطابقة لـ `{SHA}`. لا اعتماد على image أو دليل Claude السابق. مشروع Compose المؤقت `{docker['project']}` منفصل، بقواعد خاصة للتراجع وresearch وreplay.

| البوابة | النتيجة والدليل |
|---|---|
| clean image build | PASS، exit=0 — {ev('docker-build.log')} |
| pip check داخل الصورة | PASS، exit=0، No broken requirements found — {ev('docker-pip-check.log')} |
| القفل وعلامات Linux | PASS، pip freeze يطابق requirements.lock.txt ومطابقة uvloop/Linux — {ev('docker-acceptance.json')} |
| non-root | PASS، whoami=atlas — {ev('docker-user.log')} |
| Compose startup والصحة | PASS؛ api وpostgres healthy، وhealth/ready=ok — {ev('compose-ps.log')} |
| الترحيلات | upgrade/check/downgrade/upgrade كلها exit=0 — {ev('docker-migrate-check.log')} |
| Phase 2 | جمع الصفر الموقّع وحفظه ثم قراءته بعد restart: PASS — {ev('docker-zero-persistence.log')} |
| Phase 3 | حتمية وإعادة إنتاج canonical قبل/بعد restart: PASS — {ev('docker-deep-replay.log')} |
| Phase 4 full flow | smoke، رفض مستند عدائي، append-only، نسخ الفرضية وإعادة إنتاج النتائج: PASS — {ev('docker-research-smoke.log')} و{ev('docker-research-replay.log')} |
| كل reproducers الأصلية P4-01…P4-07 | 185 PASS داخل الحاوية دون تعديل — {ev('container-remediation.xml')} |
| الحالات الإضافية والتراجع | ثبت P4F-01 وP4F-02 مجددًا؛ pytest batch exit=1 — {ev('docker-remediation-tests.log')} |
| الأسرار والمحاكاة فقط | السر الاصطناعي غائب عن السجلات و/info، dry_run_only=true وlive_trading_supported=false — {ev('docker-acceptance.json')} |
| التنظيف | توقف وإزالة حاويات وvolumes مشروع QA وإزالة .env المؤقت — {ev('final-verification.json')} |

التمييز مهم: **بوابات البنية PASS، والقبول الكلي داخل Docker FAIL** بسبب العيوب الوظيفية المثبتة. سجل التشغيل يحوي {dict(Counter(c['status'] for c in docker['checks']))} كعدّ أوامر/بوابات، وليس عدد pytest إضافيًا.

## 8. الأوامر والأدلة القابلة لإعادة التشغيل

المتوقع لكل اختبار ضمن العقد: assertions ناجحة، ولكل gate ناجح exit=0. نتائج كل test case وexit للـ pytest محفوظة؛ قد ينتهي **مشغل حفظ الأدلة** بـ0 مع pytest فاشل لأنه ينظف قاعدة QA بعد حفظ الفشل. لم أستعمل exit المشغل لإعلان PASS.

قائمة argv الفعلية وcwd وexit وروابط السجلات: {ev('command-index.json')}. هذا يشمل أوامر كل suite، وPostgreSQL، وDocker. النصوص المرسلة إلى `python -` داخل الحاوية محفوظة في {ev('run_docker_acceptance.py')} ومساعديه.

```powershell
# من C:/Users/ABDULRAHMAN/AiBot؛ كل runner ينشئ بيئته المؤقتة الخاصة
& .venv/Scripts/python.exe reports/evidence/phase4_final_acceptance/run_regressions.py
& .venv/Scripts/python.exe reports/evidence/phase4_final_acceptance/run_corrected_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_final_acceptance/run_docker_acceptance.py
```

الأوامر الداخلية الرئيسية، من snapshot وبواسطة `.venv/Scripts/python.exe`:

```text
python -m pytest --junitxml=../evidence/phase4_final_acceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase4_final_acceptance/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase4_final_acceptance/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase4_final_acceptance/network.xml
python -m pytest ../evidence/phase4_final_acceptance/test_phase4_independent.py -c pyproject.toml --junitxml=../evidence/phase4_final_acceptance/phase4-review.xml
python -m pytest ../evidence/phase4_final_acceptance/test_phase4_followup.py -c pyproject.toml --junitxml=../evidence/phase4_final_acceptance/phase4-followup.xml
python -m pytest ../evidence/phase4_final_acceptance/test_corrected_acceptance.py -c pyproject.toml --junitxml=../evidence/phase4_final_acceptance/corrected-review.xml
python -m ruff check .
python -m pip check
```

اختبار الشبكة استُدعي مع `ATLAS_ALLOW_NETWORK_TESTS=1`. PostgreSQL استُدعي بمتغيرات DATABASE_URL/ATLAS_TEST_DATABASE_URL لعنقود جديد ينشئه runner؛ **لا تُوجَّه هذه الاختبارات المدمرة إلى قاعدة موجودة**. متغير إعادة التشغيل opt-in فُعّل للعنقود الخاص فقط. أعداد التغطية الجيدة لا تلغي نتائج الفشل المستقلة.

## 9. الأمن والقيود وقرار القبول

نجحت Phase 1 QA الـ74، بما فيها حماية bytes وLogRecord والـ DSNs وrepr وJSON والاستثناءات، ونجح HTTP/TCP. لم تُقدَّم أسرار حقيقية في المسبارات. فحص الواجهة العامة على المضيف والحاوية لا يجد create_order/cancel_order/withdraw/deposit/transfer/set_leverage أو وصول حساب تداول؛ compiler لا يضيف I/O أو تنفيذ نموذج. الأدلة: {ev('security-static-runtime.log')} و{ev('docker-security.log')}.

لا يُستنتج sandbox ضد أي Python خارج الواجهة المدعومة. لا external LLM adapter ضمن هذه المرحلة ولا اختبار مزود غير موجود؛ النموذج الحتمي وإعادة تحميله عملا دون مفتاح. لا تحسين استراتيجيات أو Phase 5. بقيت الحدود الموثقة: SQLite ORM guard، evidence غير متحقق من صدقها، description خامل، /info غير موثق والقفل دون hashes. لم تتحول هذه الملاحظات إلى شروط إصدار جديدة.

لم أشغّل GitHub Actions ولم أدّع نجاحه؛ البنية المحلية المطلوبة شُغلت بالفعل. لم يُرسل Telegram؛ النتائج محفوظة محليًا. لا blocker بيئي في نطاق هذه المراجعة.

**الإجراء المطلوب محدد في نقطتين فقط:** معالجة مصدر الهوية النهائي في P4F-01، وأهلية التقييم السابق في P4F-02، ثم إعادة الملف الجديد والملفين الأصليين والبوابات المتأثرة دون تعديل assertions. لا طلب لإعادة إصلاح الخمسة التي اجتازت كل حالات هذا الطلب.

**القرار النهائي: FAIL — لا تُقبل Phase 4 رسميًا بعد.** تؤكد المراجعة نجاح معالجة السيناريوهات الأصلية على SHA الصحيح، لكنها لا تستطيع اعتماد الإصدار مع بقاء فساد هوية نتيجة البحث وتجاوز حارس TEST في الحالتين المثبتتين. لا تعديل تنفيذ، لا دمج، ولا بدء Phase 5.

النتائج الآلية: {link('QA_REPORT_PHASE4_FINAL_ACCEPTANCE.json','reports/QA_REPORT_PHASE4_FINAL_ACCEPTANCE.json')}. بصمات الأدلة: {ev('evidence-sha256.json')}.
'''
(ROOT/'reports/QA_REPORT_PHASE4_FINAL_ACCEPTANCE.md').write_text(report,encoding='utf-8')
manifest={p.relative_to(OUT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.rglob('*')) if p.is_file() and '__pycache__' not in p.parts and p.name!='evidence-sha256.json'}
(OUT/'evidence-sha256.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
print(json.dumps({'overall':'FAIL','tested_head':SHA,'counts':totals,'new_failure_executions':new_failures,'old_diagnostic_failures':len(known),'evidence_files':len(manifest)},indent=2))
