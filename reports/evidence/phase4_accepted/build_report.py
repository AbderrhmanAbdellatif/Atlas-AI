"""Assemble this review from actual commands and JUnit; never alter implementation."""
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
SNAP = ROOT / 'reports/phase4_accepted_snapshot'
SHA = 'd0521a50e7fc43decee06605bdf83befce281485'
IMPL = 'bb1c69b2084f4d372f3ec3f65326060e264eb962'
OLD = 'c2ae2b18c362b9e40cd188045eb0d0bd2dbc0e0b'
results = json.loads((OUT/'test-results.json').read_text(encoding='utf-8'))
docker = json.loads((OUT/'docker-acceptance.json').read_text())
final = json.loads((OUT/'final-verification.json').read_text())
environment = json.loads((OUT/'environment.json').read_text())
assert final['commit'] == SHA and docker['own_stack_removed']
totals = results['totals']
cases = results['cases']
initial = next(r for r in results['suites'] if r['suite'] == 'final-matrix-initial.xml')
final_counts = {k: totals[k]-initial[k] for k in ['PASS','FAIL','SKIP','BLOCKED','executed']}
final_counts['selected'] = final_counts['executed']+final_counts['SKIP']
bug_cases = [c for c in cases if c['status']=='FAIL' and c['name'].startswith('test_claimed_hypothesis_status_cannot_override_persisted_version')]
known = [c for c in cases if c['status']=='FAIL' and c['name'].startswith('test_raw_decimal_parameters_are_outside_documented_json_storage_contract')]
setup_errors = [c for c in cases if c['status']=='FAIL' and c['suite']=='final-matrix-initial.xml' and c['name'].startswith('test_real_unprofitable_in_sample_is_eligible')]
assert totals['FAIL'] == len(bug_cases)+len(known)+len(setup_errors)
assert len(bug_cases)==12 and len(known)==2 and len(setup_errors)==2

original_names = [
    'test_wrong_hash_in_handle_never_corrupts_evaluation_identity',
    'test_existing_but_conflicting_handle_version_cannot_misattribute_run',
    'test_rejected_prior_evaluation_does_not_unlock_test',
]
original_results = {n: [c for c in cases if c['name'].startswith(n)] for n in original_names}
assert all(len(v)==4 and all(c['status']=='PASS' for c in v) for v in original_results.values())
for name in ['phase4-review.xml','phase4-followup.xml','corrected-review.xml']:
    row = next(r for r in results['suites'] if r['suite']==name)
    assert row['FAIL']==row['SKIP']==0

commands = []
for record in json.loads((OUT/'local-commands.json').read_text()):
    commands.append(record | {'cwd':str(SNAP),'log':record['name']+'.log','manifest':'local-commands.json'})
for file in sorted(OUT.rglob('postgres-disposable.json')):
    for record in json.loads(file.read_text())['commands']:
        commands.append(record | {'cwd':str(SNAP),'log':(file.parent/(record['name']+'.log')).relative_to(OUT).as_posix(),'manifest':file.relative_to(OUT).as_posix()})
for record in docker['checks']:
    commands.append(record | {'cwd':str(SNAP),'log':record['name']+'.log' if 'command' in record else None,'manifest':'docker-acceptance.json'})
commands.extend(final['commands'])
(OUT/'command-index.json').write_text(json.dumps(commands,indent=2,ensure_ascii=False),encoding='utf-8')

def link(label,path,line=None):
    path=Path(path)
    if not path.is_absolute(): path=ROOT/path
    return f'[{label}](<{path.as_posix()}{":"+str(line) if line else ""}>)'

def ev(name): return link(name,OUT/name)
def src(name,line): return link(name+':'+str(line),name,line)

bug = {
    'id':'P4FA-01','severity':'High','status':'FAIL','mandatory':True,
    'title':'حالة StoredHypothesis غير المتطابقة مع النسخة المحفوظة تتجاوز حارس TEST',
    'files':[{'path':'app/research/service.py','line':418},{'path':'app/research/service.py','line':575},{'path':'app/research/service.py','line':581},{'path':'app/research/service.py','line':629}],
    'basis':'طلب المراجعة §3: wrong hypothesis/version ومصدر الهوية الموثوق؛ docs/phase-4.md §9 و§11 وحارس VALIDATED الموجود.',
    'expected':'التحقق من حقول مقبض الفرضية وحالة النسخة المحفوظة ورفض عدم التطابق قبل إنشاء تجربة TEST.',
    'actual':'نسخة DRAFT v1 أو ARCHIVED v3 تنفذ TEST بعد تمرير status=VALIDATED في المقبض؛ commit ينجح.',
    'reproduction':['أنشئ فرضية ومواصفة وبيانات اصطناعية، ثم نفذ development حقيقيًا واحفظه.',
                    'DRAFT: dataclasses.replace(h, status=HypothesisStatus.VALIDATED) دون تغيير قاعدة البيانات.',
                    'ARCHIVED: انتقل DRAFT v1 -> VALIDATED v2 -> ARCHIVED v3، ثم dataclasses.replace(validated_handle, version=3).',
                    "في Session جديدة استدع evaluate_specification(..., stored_hypothesis=supplied, split_role='test') ثم commit.",
                    'الخدمة تعيد experiment_id وتسجل نسخة الفرضية التي لم تكن VALIDATED؛ الاختبار يتوقع الرفض.'],
    'fix':'حمّل نسخة HypothesisRecord موثوقة، طابق row_id/id/version/status/content_hash، واستعمل الحالة والهوية المحفوظتين؛ حافظ على الانتقالات الشرعية لنفس content_hash.',
    'failed_case_executions':[{'suite':c['suite'],'name':c['name']} for c in bug_cases],
    'introduced_by_this_commit':'Not established; newly demonstrated on the requested final SHA.',
    'scope':'Internal research service API and audit/lifecycle correctness; no remote exploit or real trading claim.'
}

labels = {
 'project.xml':'المشروع الافتراضي','postgres-executed.xml':'تكامل PostgreSQL للمشروع','network.xml':'الشبكة العامة',
 'independent.xml':'Phase 1 والأمن','live-http.xml':'HTTP/TCP حي','phase2-review.xml':'Phase 2 المستقل',
 'decimal-zero.xml':'الصفر الموقّع الأصلي','zero-acceptance.xml':'الدقة والصفر','phase3-review.xml':'Phase 3 الأصلي',
 'phase3-followup.xml':'Phase 3 متابعة','phase3-collection.xml':'الجمع والمحاكاة','determinism.xml':'حتمية Decimal',
 'remediation.xml':'معالجة Phase 3','decimal-stored.xml':'Decimal المخزّن','migration-backfill.xml':'ترحيل بيانات Phase 3',
 'lossless.xml':'canonical دون فقد','boundaries.xml':'حدود العقد السابقة','phase4-review.xml':'Phase 4 الأصلي: 170',
 'phase4-followup.xml':'Phase 4 الأصلي: 15','corrected-review.xml':'Phase 4: حالات القبول السابقة 70',
 'final-matrix-initial.xml':'المصفوفة الجديدة: المحاولة الأولى محفوظة','final-matrix.xml':'المصفوفة الجديدة: بعد تصحيح fixture QA',
 'container-remediation.xml':'إعادة المجموعات داخل Docker'}
table='| المجموعة ودليل JUnit | PASS | FAIL | SKIP | BLOCKED | pytest exit |\n|---|---:|---:|---:|---:|---:|\n'
for name,label in labels.items():
    row=next(r for r in results['suites'] if r['suite']==name)
    table+=f"| {label} — {ev(name)} | {row['PASS']} | {row['FAIL']} | {row['SKIP']} | {row['BLOCKED']} | {1 if row['FAIL'] else 0} |\n"
table+=f"| **كل محاولات التنفيذ** | **{totals['PASS']}** | **{totals['FAIL']}** | **{totals['SKIP']}** | **{totals['BLOCKED']}** | — |\n"

gate_counts = dict(Counter(c['status'] for c in docker['checks']))
report_json = {
 'title':'Atlas AI — Phase 4 Final Independent Verification',
 'generated_utc':datetime.now(timezone.utc).isoformat(),'tested_head':SHA,'implementation_sha':IMPL,'previous_tested_sha':OLD,
 'branch':'fix/phase1-qa-remediation','overall':'FAIL','phase4_accepted':False,'version_gate':'PASS','final_tip_handoff_only':True,
 'counts_all_attempts':totals,'counts_final_runs_excluding_superseded_qa_fixture_attempt':final_counts,
 'counting_policy':results['counting_policy'],'failed_execution_classification':{'mandatory_product':len(bug_cases),'known_nonblocking_diagnostic':len(known),'reviewer_fixture_error_in_initial_attempt':len(setup_errors)},
 'original_three_cases':original_results,'P4F-01_original_fix':'PASS','P4F-02_original_fix':'PASS',
 'trusted_hypothesis_handle_verification':'FAIL: P4FA-01','original_P4_01_through_P4_07_regressions':'PASS',
 'phase4_prior_independent_host':{'PASS':255,'FAIL':0,'SKIP':0},'phase4_prior_independent_docker':{'PASS':255,'FAIL':0,'SKIP':0},
 'remaining_defects':[bug],'suites':results['suites'],'project_total_pass':1222,
 'postgres16_infrastructure':'PASS','migrations':'PASS','docker_infrastructure':'PASS','docker_suite_acceptance':docker['acceptance'],
 'docker_gate_counts':gate_counts,'environment':environment,'source_files_verified':final['snapshot_files_verified'],
 'original_qa_files_verified':final['original_independent_files_verified'],'implementation_modified':False,'prior_qa_tests_modified':False,
 'push_or_merge':False,'phase5_started':False,'notification_sent':False,
 'case_results':str(OUT/'test-results.json'),'command_index':str(OUT/'command-index.json'),'evidence_directory':str(OUT)
}
(ROOT/'reports/QA_REPORT_PHASE4_ACCEPTED.json').write_text(json.dumps(report_json,indent=2,ensure_ascii=False),encoding='utf-8')

report=f'''# Atlas AI — Phase 4 Final Independent Verification

## 1. الخلاصة وقرار القبول

**Overall: FAIL — لا تُقبل Phase 4 رسميًا في هذه النسخة.** ثبت إصلاح الحالتين الأصليتين **P4F-01 وP4F-02**، ونجحت الحالات الثلاث التي كانت تفشل سابقًا، دون تعديلها، على SQLite وPostgreSQL ثم داخل Docker. جميع اختبارات Phase 4 المستقلة السابقة **255 PASS على المضيف و255 PASS داخل الحاوية**.

بقي خلل محدد **P4FA-01** في التحقق من مقبض الفرضية: الخدمة تستخدم `StoredHypothesis.status` التي يمررها المستدعي. يمكنها تنفيذ TEST وتسجيله لنسخة محفوظة DRAFT أو ARCHIVED إذا أعلن المقبض VALIDATED. تكرر ذلك على المحركين وعلى Windows وداخل Linux Docker. هذا يخرق حارس VALIDATED القائم ومتطلب trusted hypothesis/version في الطلب الحالي؛ ليس اشتراط ربح أو مطلبًا جديدًا. لم أثبت أن هذا الالتزام أدخله، بل أثبت وجوده على الإصدار المطلوب.

**كل محاولات pytest الفعلية: {totals['executed']} تنفيذًا = {totals['PASS']} PASS + {totals['FAIL']} FAIL؛ إضافة إلى {totals['SKIP']} SKIP و{totals['BLOCKED']} BLOCKED.** المجموع المحدد {totals['selected']}. الأعداد تشمل التكرار بين البيئات وإعادة المصفوفة، وليست أسماء اختبارات فريدة. بوابات Docker وRuff والترحيل لا تُضاف إلى عدد pytest.

تفصيل FAIL: **{len(bug_cases)}** تنفيذًا لخلل المنتج الواحد، **{len(known)}** تنفيذًا للتشخيص القديم الخاص بـ raw Decimal، و**{len(setup_errors)}** خطأ fixture للمراجع في المحاولة الأولى، محفوظين ومشروحين أدناه. بعد استبعاد تلك المحاولة المستبدلة كاملةً، نتائج التشغيل النهائي هي **{final_counts['PASS']} PASS / {final_counts['FAIL']} FAIL / {final_counts['SKIP']} SKIP / {final_counts['BLOCKED']} BLOCKED**. لم يُحوّل أي فشل أو SKIP إلى PASS.

**PostgreSQL وDocker والبناء والصحة والترحيل وإعادة التشغيل: PASS.** الرفض سببه خلل دورة حياة البحث، وليس غياب البنية.

## 2. النسخة والمقارنة المعمارية

| البند | القيمة المتحققة |
|---|---|
| HEAD المختبر | `{SHA}` |
| implementation SHA | `{IMPL}` |
| previous tested HEAD | `{OLD}` |
| الفرع | `fix/phase1-qa-remediation` |
| bb1c69b → d0521a5 | `docs/QA_HANDOFF.md` فقط؛ لا تغيير سلوك إنتاج أو اختبار أو dependency |
| المصدر المختبر | snapshot مباشرة من git archive للرأس المطلوب؛ {final['snapshot_files_verified']} ملفًا مطابقًا في التحقق الختامي |
| الاختبارات القديمة | {final['original_independent_files_verified']} ملف QA مطابق SHA-256 حرفيًا لدليل المراجعة السابقة، إضافة إلى reports/qa_tests ضمن snapshot |

تغير كود الإنتاج في ثلاثة ملفات فقط: service يقارن حقول StoredSpecification بالصف المحمّل، ويكتب ويرجع هوية المواصفة من الصف، ويضيف id/version إلى EvaluationResult؛ repository يربط تقييم الأهلية بتجربة مكتملة ذات id وhash مطابقين؛ errors يسمح بحقلَي specification_hash/version في التشخيص. أضيفت حالات للمطور ووُضّحت الوثائق. تعديل fixture أهلية validation لدى المطور جعل النافذة صالحة فعليًا بدل INVALID_DATA وأضاف assertion لذلك؛ الاختبارات المستقلة القديمة بقيت كما هي. لا ترحيل أو تعديل dependency في هذه المعالجة.

الملاحظة المعمارية المتبقية: حماية StoredSpecification أصبحت من السجل، لكن مسار StoredHypothesis لا يطبق المطابقة المكافئة، ويظل مصدر حالة الحارس وحقول نسبة التقييم هو المقبض.

المراجع المقروءة: {link('QA_HANDOFF.md','docs/QA_HANDOFF.md')}، {link('phase-4.md','docs/phase-4.md')}، {link('التقرير السابق','reports/QA_REPORT_PHASE4_FINAL_ACCEPTANCE.md')}. المقارنة والأصول: {ev('version-verification.json')}، {ev('implementation.diff')}، {ev('tip.diff')}، {ev('original-tests-verification.json')}، {ev('final-verification.json')}.

البيئة: Python 3.11.9 على Windows، PostgreSQL **16.10** محلي مع قواعد مؤقتة، وPython 3.12.14 في الصورة. التفاصيل الفعلية: {ev('environment.json')} و{ev('docker-version.log')} و{ev('docker-compose-version.log')}. استُورد app من snapshot، ولم يختبر الكود من checkout آخر.

## 3. نتائج P4F-01 وP4F-02 والاختبارات الأصلية

| الحالة الأصلية، دون تعديل | المضيف SQLite + PostgreSQL | Docker SQLite + PostgreSQL |
|---|---:|---:|
| test_wrong_hash_in_handle_never_corrupts_evaluation_identity | 2 PASS | 2 PASS |
| test_existing_but_conflicting_handle_version_cannot_misattribute_run | 2 PASS | 2 PASS |
| test_rejected_prior_evaluation_does_not_unlock_test | 2 PASS | 2 PASS |

**P4F-01 الأصلي: PASS.** wrong hash، wrong/existing-conflicting version، wrong specification_id، accepted=False وrow_id غير موجود تُرفض قبل أي Experiment أو HypothesisEvaluation. سجل accepted يُعاد تحميله وتتحقق document/hash؛ تطابقت هوية المواصفة المحفوظة مع evaluation والنتيجة، وhash/document مع معلمات التجربة. سجل JSON النهائي يحتوي hash/version الصحيحين دون document أو العلامة الصناعية الممررة. Experiment يحتفظ بالوثيقة وhash، وليس نسخة مستقلة من جميع حقول هوية البحث الخمسة؛ المقارنة تراعي schema الفعلية.

different hypothesis واختلاف محتوى hypothesis version يُرفضان في الحالات السابقة. اختلاف رقم النسخة بعد انتقال حالة مشروع بنفس content_hash جائز حسب الوثائق، ولم أفرض مساواة version بتلك المرتبطة بالمواصفة على نحو يكسر المسار المشروع. **لكن اكتمال الثقة في مقبض الفرضية نفسه FAIL بسبب P4FA-01** أدناه؛ نجاح إصلاح StoredSpecification لا يثبت سلامة StoredHypothesis.

**P4F-02 الأصلي: PASS.** المصفوفة الجديدة اختبرت 14 حالة على محركين: development/validation صحيحتان؛ NOT_SUPPORTED وINSUFFICIENT_DATA مؤهلتان؛ rejected وinvalid_data وnull experiment_id وnull row_id وid غير مطابق وhash مختلفة وhash تنفيذ مختلفة وtest/full وتجربة غير مكتملة غير مؤهلة. استُخدمت تجربة فعلية أنشأها محرك Phase 3، وSession جديدة لاستعلام الأهلية والتقييم. كما نُفذت تجربة غير رابحة فعلًا برسوم Decimal وأعادت NOT_SUPPORTED، ثم سُمِح TEST. لا شرط ربح مضاف.

| التراجع الأصلي | النتيجة |
|---|---|
| P4-01 التشخيص الآمن | PASS، malformed/hostile payload لا يظهر في exception/detail/validation_issues/log |
| P4-02 النوافذ نصف المفتوحة | PASS، حدود development/validation/test ومطابقة البيانات والتجربة |
| P4-03 تنفيذ المواصفة المخزّنة | PASS للحالات الأصلية؛ P4F-01 الخاص بهوية المواصفة أصلح؛ فجوة الفرضية موثقة منفصلة |
| P4-04 دورة TEST | PASS للحالات السابقة وP4F-02؛ تجاوز حالة الفرضية الجديد موثق منفصل |
| P4-05 المراجع المركبة | PASS، FK وpre-check وrollback |
| P4-06 Kleene UNKNOWN | PASS، decide يتطلب True حرفيًا ويحفظ دلالات UNKNOWN |
| P4-07 provenance | PASS، حفظ/تحميل فرضية النموذج الحتمي وفتراتها |

لم أعد فتح العيوب السبعة بصيغها القديمة. الدليل: {ev('phase4-review.xml')}، {ev('phase4-followup.xml')}، {ev('corrected-review.xml')}، {ev('final-matrix.xml')}، {ev('container-remediation.xml')}.

## 4. النتائج الفعلية كاملة

{table}

**مجموعة المشروع: 1222 PASS = 1120 افتراضيًا + 95 PostgreSQL + 7 شبكة.** جرى تشغيل restart الخاص بقاعدة QA فعلًا؛ لا SKIP في PostgreSQL. الشبكة العامة منفصلة عن اختبارات mock ولا تثبت استمرار الإتاحة لاحقًا. حالات SKIP الخمس هي حالات SQLite التي تشترط PostgreSQL: ثلاثة تزامن في Phase 2، وحماية SQL وتزامن في Phase 3. نظائرها على PostgreSQL نُفذت ونجحت.

Ruff: **PASS، exit=0، All checks passed!** — {ev('ruff.log')}. pip check المضيف: **PASS، exit=0، No broken requirements found.** — {ev('pip-check.log')}. Phase 1 الأمن وHTTP/TCP ودقة Decimal وجودة البيانات وlook-ahead والحتمية والمحاسبة وعدم قابلية تعديل النتائج اجتازت الحالات المدعومة السابقة.

### شفافية محاولة fixture الأولى

في المصفوفة الجديدة التي كتبها المراجع لهذه الجولة، مررت `fee_bps=10` كـ int في حالتي اختبار عدم الربح؛ العقد يتطلب Decimal. فشلتا قبل اختبار الأهلية برسالة `fee_bps must be a finite Decimal`. حُفظ المصدر الأول {ev('initial_matrix_source.py')} وJUnit {ev('final-matrix-initial.xml')} وسجله {ev('initial_matrix_database/final-matrix.log')}. صُحح إعداد **هذا الاختبار الجديد فقط** إلى `Decimal('10')` مع استدعاء الخدمة مباشرة، دون تغيير assertion أو أي ملف QA سابق. أعيدت كل الحالات الـ46 على عنقود جديد: 42 PASS و4 FAIL تخص P4FA-01، ثم النتيجة نفسها داخل Docker. هذان الخطآن ليسا عيبَي منتج، ولا أخفي نتيجتهما الأولى من عدّ المحاولات.

### تشخيص Decimal القديم

`test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]` ما زال **FAIL** على المضيف وداخل Docker: Decimal الخام في strategy_parameters يُرفض بـ TypeError بدل StatementError المتوقعة في التشخيص القديم. لم يتغير عقد JSON المدعوم ولا كود Phase 3 في هذه المعالجة. الاختبار لم يُعدّل أو يُتخطَّ؛ الفشلان ظاهرَان عدديًا، وهما **غير مانعين** حسب تصنيف التقرير السابق وتعليمات الطلب §9، ولا أعتمد عليهما في رفض Phase 4.

## 5. العيب الإلزامي المتبقي P4FA-01

**Severity: High — عدم التحقق من حالة وهوية مقبض الفرضية يتيح TEST لنسخة غير VALIDATED.**

المواقع: {src('app/research/service.py',418)} و{src('app/research/service.py',575)} و{src('app/research/service.py',581)}، ثم نسبة التقييم في {src('app/research/service.py',629)} والنتيجة في {src('app/research/service.py',673)}. عند اختلاف version تُقارن content_hash للنسختين فقط؛ لا تتحقق الخدمة من أن row_id/version/status في StoredHypothesis تصف نفس السجل. الحارسان يأخذان `stored_hypothesis.status` مباشرة.

**إعادة الإنتاج، دون SQL مباشر أو تعطيل immutability:**

1. احفظ فرضية DRAFT v1 ومواصفة مقبولة وبيانات اصطناعية؛ نفذ development حقيقيًا والتزم به. هذا يضمن أهلية in-sample سليمة ولا يعتمد على P4F-02 القديم.
2. الحالة A: `supplied = dataclasses.replace(h, status=HypothesisStatus.VALIDATED)`؛ الصف المحفوظ ما زال DRAFT v1.
3. الحالة B: احفظ انتقالين شرعيين DRAFT v1 → VALIDATED v2 → ARCHIVED v3. خذ مقبض v2 وأنشئ `dataclasses.replace(validated_h, version=archived_h.version)`؛ row_id/status ما زالا لنسخة v2، والنسخة المدعاة v3 موجودة لكنها ARCHIVED.
4. افتح Session جديدة وتحقق أن النسخة المطلوبة DRAFT أو ARCHIVED، ثم استدعِ `evaluate_specification(..., stored_hypothesis=supplied, split_role='test')` واحفظ المعاملة.

**Expected:** رفض عدم تطابق المقبض/حالة النسخة الموثوقة قبل تشغيل TEST أو كتابة تجربة. **Actual:** ترجع الخدمة experiment_id وينجح commit؛ في الحالة A يسجل hypothesis_version=1 وفي B يسجل version=3 رغم أن النسختين المحفوظتين ليستا VALIDATED:

```text
SQLite / PostgreSQL, host / Docker:
persisted_status=draft,    claimed_status=validated, recorded_hypothesis_version=1
persisted_status=archived, claimed_status=validated, recorded_hypothesis_version=3
```

الاختبار: `test_claimed_hypothesis_status_cannot_override_persisted_version`، بمعلمتي draft/archived على محركين. **4 FAIL في كل تنفيذ للمصفوفة**؛ تكرر في المحاولة الأولى وبعد تصحيح fixture غير المتعلق به ثم في Docker. الأدلة: {ev('test_final_identity_eligibility.py')}، {ev('final_matrix_database/final-matrix.log')}، {ev('docker-remediation-tests.log')}، {ev('failed-tests.json')}.

**صلة العيب بمعيار القبول:** طلب §3 ينص على wrong hypothesis/version ورفض المقابض غير المتطابقة؛ docs §9 يعرّف السجل مصدرًا موثوقًا، و§11 وحارس الخدمة يشترطان VALIDATED. لا أطالب بأن تكون أحدث نسخة هي الوحيدة المقبولة، ولا أرفض status-only version المشروع. المثال B يمرر حقولًا متناقضة داخل مقبض واحد، والمثال A يعلن حالة لم تُحفظ قط. الأثر: تجاوز تسلسل البحث ونسبة اختبار held-out إلى نسخة لم تستوفِ شرطه. ليس ادعاء وصول عن بُعد أو تنفيذ أمر مالي.

**الإجراء المحدد للمطور:** حمّل HypothesisRecord المشار إليها، وتحقق من اتساق row_id/id/version/status/content_hash، ثم استعمل الهوية والحالة الموثوقتين في الحراس والكتابة والإرجاع. حافظ على انتقالات نفس content_hash الشرعية وعلى أهلية NOT_SUPPORTED وINSUFFICIENT_DATA. أعد الحالات الأربع الحالية دون تعديل توقعاتها، ثم اختبارات Phase 4 السابقة. لم أُصلح التطبيق ضمن هذه المراجعة.

## 6. PostgreSQL والترحيلات والاستمرارية

**PASS للبنية والترحيل والقيود.** جميع القواعد جديدة ومخصصة لهذه المراجعة، ولا اختبار ضد قاعدة مستخدم أو إنتاج. تحققت نهاية العمل من توقف **{len(final['postgres_clusters'])} عنقودًا محليًا** وغياب postmaster.pid. بيانات الاختبارات مؤقتة، وحُفظت السجلات قبل إيقافها.

نُفذت على PostgreSQL 16 السلسلة ذات 7 revisions حتى d28f2cabc5e3: `upgrade head`، `alembic check`، `downgrade base`، ثم `upgrade head`، كلها exit=0. اختبارات البيانات السابقة للترحيل والترحيل الذري وrollback اجتازت. اختبارات المراجع المركبة الثلاثة رفضت الإحالات اليتيمة على PostgreSQL، ثم استمر استخدام المعاملة بعد rollback. حفظت إعادة تشغيل الخادم الجداول الأربعة للبحث ونسخ الفرضية وhashes والمقاييس، مع إعادة تنفيذ تعطي النتائج نفسها.

أدلة: {ev('postgres-disposable.json')}، {ev('pg-version.log')}، {ev('pg-check.log')}، {ev('migration_database/postgres-disposable.json')}، {ev('research_restart_database/deep-replay-verify.log')}، {ev('corrected_database/corrected-review.log')}، {ev('final-verification.json')}. نجاح قيود PostgreSQL لا يمنع P4FA-01؛ النسخ المتناقضة موجودة فعليًا، فالـ FK وحده لا يتحقق من صدق status في المقبض.

## 7. Docker

الصورة `{docker['image']}` بُنيت `--no-cache` من snapshot للرأس `{SHA}`. Compose استخدم مشروعًا منفصلًا `{docker['project']}` ومنافذ loopback وقواعد خاصة للـ QA والـ replay والبحث، وأزيلت حاوياته وvolumes بعد حفظ الأدلة.

| البوابة | النتيجة والدليل |
|---|---|
| بناء نظيف | PASS، exit=0 — {ev('docker-build.log')} |
| pip check داخل الصورة | PASS، exit=0 — {ev('docker-pip-check.log')} |
| dependency lock وعلامات Linux | PASS، القفل يطابق المثبت وuvloop صحيح — {ev('docker-acceptance.json')} |
| مستخدم غير root | PASS، atlas — {ev('docker-user.log')} |
| Compose والصحة | PASS، api وpostgres healthy وhealth/ready=ok — {ev('compose-ps.log')} |
| migration upgrade/check/down/up | PASS، كل exit=0 — {ev('docker-migrate-check.log')} |
| Phase 4 السابقة | 255 PASS، تتضمن الحالات الثلاث السابقة دون تعديل — {ev('container-remediation.xml')} |
| Phase 2 collector | PASS، صفر موقّع محفوظ ثم يُقرأ بعد restart — {ev('docker-zero-persistence.log')} |
| Phase 3 replay | PASS، نفس hashes/metrics بعد restart — {ev('docker-deep-replay.log')} |
| Phase 4 research flow | PASS للمسار الصحيح ونسخ الفرضية وإعادة الإنتاج — {ev('docker-research-smoke.log')} و{ev('docker-research-replay.log')} |
| المصفوفة الجديدة | 42 PASS و4 FAIL تخص P4FA-01 |
| log secrecy وsimulation-only | PASS للمسبارات المنفذة — {ev('docker-security.log')} و{ev('docker-acceptance.json')} |
| التنظيف | PASS، لا حاويات/volumes لهذا المشروع ولا .env مؤقتة في snapshot — {ev('final-verification.json')} |

مجموعة pytest داخل الصورة **545 PASS و5 FAIL**: أربعة للعيب الجديد وواحد لتشخيص Decimal السابق، exit=1. سجل أوامر/بوابات Docker يحوي **{gate_counts}**؛ هذه الأعداد ليست pytest إضافية. لهذا لا أصف القبول الكلي داخل الحاوية بأنه PASS رغم نجاح البنية التشغيلية.

## 8. الأوامر الدقيقة وحفظ الأدلة

سجل argv وcwd وexit لكل عملية: {ev('command-index.json')}. المتوقّع لاختبار مدعوم PASS وexit=0؛ النتائج أعلاه من JUnit وexit الحقيقي للـ pytest. بعض مشغلات الأدلة ترجع 0 بعد حفظ pytest فاشل وإغلاق قاعدة QA؛ لم أستخدم exit المشغل بدل نتيجة الاختبار.

```powershell
# من C:/Users/ABDULRAHMAN/AiBot، قواعد مؤقتة تنشئها المشغلات نفسها
& .venv/Scripts/python.exe reports/evidence/phase4_accepted/run_regressions.py
& .venv/Scripts/python.exe reports/evidence/phase4_accepted/run_final_matrix_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_accepted/run_docker_acceptance.py
```

الأوامر الداخلية الرئيسية من snapshot، وبمفسر .venv الخاص بالمشروع:

```text
python -m pytest --junitxml=../evidence/phase4_accepted/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase4_accepted/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase4_accepted/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase4_accepted/network.xml
python -m pytest ../evidence/phase4_accepted/test_phase4_independent.py -c pyproject.toml --junitxml=../evidence/phase4_accepted/phase4-review.xml
python -m pytest ../evidence/phase4_accepted/test_phase4_followup.py -c pyproject.toml --junitxml=../evidence/phase4_accepted/phase4-followup.xml
python -m pytest ../evidence/phase4_accepted/test_corrected_acceptance.py -c pyproject.toml --junitxml=../evidence/phase4_accepted/corrected-review.xml
python -m pytest ../evidence/phase4_accepted/test_final_identity_eligibility.py -c pyproject.toml --junitxml=../evidence/phase4_accepted/final-matrix.xml
python -m ruff check .
python -m pip check
```

مشغلات PostgreSQL تضبط DATABASE_URL وATLAS_TEST_DATABASE_URL لعنقود جديد فقط؛ ATLAS_PG_ALLOW_RESTART=1 خاص به. الشبكة فُعلت بـ ATLAS_ALLOW_NETWORK_TESTS=1. أوامر Docker الكاملة بأسماء المشروع والمنافذ والصورة محفوظة في JSON؛ نصوص stdin محفوظة في runner ومساعديه.

## 9. الأمن والقيود والقرار النهائي

نجحت اختبارات Phase 1 الخاصة بالسجلات وDSN وbytes وLogRecord والاستثناءات. فُحصت السجلات النهائية و/info بالسر الصناعي للعنقود، ولم يظهر. لا أمر مالي حي أو واجهة تداول موثقة أضيفت؛ dry_run_only=true وlive_trading_supported=false، والواجهة العامة لا تعرض create_order/cancel_order/withdraw/transfer أو حسابًا موثقًا. لم تُستخدم أسرار حقيقية. الدليل: {ev('security-static-runtime.log')} و{ev('docker-security.log')}.

لا أدعي sandbox لأي Python تعسفية، ولا أختبر مزود LLM خارجيًا غير موجود. حدود المرحلة الموثقة باقية: البحث محاكاة تاريخية، evidence تُحفظ ولا يُثبت صدقها، وSQLite لا يضمن SQL triggers المكافئة لـ PostgreSQL. لا ضمان توافر دائم للتبادل العام. لم أفرض شروط قبول جديدة لهذه الحدود. GitHub Actions لم يُشغّل في هذه الجولة ولم يُدّع نجاحه؛ البنية المحلية المطلوبة نُفذت. لم يُرسل إشعار Telegram؛ التقرير والأدلة محفوظة محليًا.

**القرار النهائي: FAIL.** أقرّ نجاح إصلاحي P4F-01/P4F-02 الأصليين و255 حالة Phase 4 السابقة في كل بيئة، لكن شرط التحقق من مقبض الفرضية ودورة TEST لا يكتمل مع P4FA-01 المثبت. المطلوب من Claude إصلاح هذه الفجوة المحددة ثم إعادة الاختبارات دون تخفيفها. لم أعدل التنفيذ أو الاختبارات القديمة، ولم أدفع أو أدمج فرعًا، ولم أبدأ Phase 5.

النتائج الآلية: {link('QA_REPORT_PHASE4_ACCEPTED.json','reports/QA_REPORT_PHASE4_ACCEPTED.json')}. جميع الحالات: {ev('test-results.json')}. بصمات الأدلة: {ev('evidence-sha256.json')}.
'''
(ROOT/'reports/QA_REPORT_PHASE4_ACCEPTED.md').write_text(report,encoding='utf-8')
manifest={p.relative_to(OUT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.rglob('*')) if p.is_file() and '__pycache__' not in p.parts and p.name!='evidence-sha256.json'}
(OUT/'evidence-sha256.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
print(json.dumps({'overall':'FAIL','tested_head':SHA,'counts_all_attempts':totals,'counts_final_runs':final_counts,'evidence_files':len(manifest)},indent=2))
