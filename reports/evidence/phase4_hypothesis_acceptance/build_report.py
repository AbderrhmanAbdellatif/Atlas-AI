"""Build the final Arabic report from this run's evidence, with one count."""
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
SNAP=ROOT/'reports/phase4_hypothesis_acceptance_snapshot'
HEAD='9b013221b95f0406115dec3cdf0937abc459308f'
IMPL='594c27325fb9c7a6b097e0193c6637c469c65f13'
BASE='d0521a50e7fc43decee06605bdf83befce281485'
results=json.loads((OUT/'test-results.json').read_text(encoding='utf-8'))
docker=json.loads((OUT/'docker-acceptance.json').read_text())
final=json.loads((OUT/'final-verification.json').read_text())
environment=json.loads((OUT/'environment.json').read_text())
assert final['commit']==HEAD and docker['own_stack_removed']
totals=results['totals']
failures=[c for c in results['cases'] if c['status']=='FAIL']
assert len(failures)==2
assert all(c['name'].startswith('test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]') for c in failures)
original=[c for c in results['cases'] if c['name'].startswith('test_claimed_hypothesis_status_cannot_override_persisted_version')]
assert len(original)==8 and all(c['status']=='PASS' for c in original)
assert not any(c['status'] in {'FAIL','SKIP'} for c in results['cases'] if c['suite'] in {'phase4-review.xml','phase4-followup.xml','corrected-review.xml','final-matrix.xml','hypothesis-trust.xml'})
assert all(c['status']=='PASS' for c in docker['checks'] if c['name']!='docker-remediation-tests')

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

labels={
 'project.xml':'المشروع الافتراضي','postgres-executed.xml':'PostgreSQL integration','network.xml':'الشبكة العامة منفصلة',
 'independent.xml':'Phase 1 المستقل والأمن','live-http.xml':'HTTP/TCP حي','phase2-review.xml':'Phase 2 المستقل',
 'decimal-zero.xml':'الصفر الموقّع الأصلي','zero-acceptance.xml':'الدقة والصفر','phase3-review.xml':'Phase 3 الأصلي',
 'phase3-followup.xml':'Phase 3 متابعة','phase3-collection.xml':'الجمع والمحاكاة','determinism.xml':'حتمية Decimal',
 'remediation.xml':'معالجة Phase 3','decimal-stored.xml':'Decimal المخزّن','migration-backfill.xml':'ترحيل بيانات Phase 3',
 'lossless.xml':'canonical دون فقد','boundaries.xml':'حدود العقد السابقة','phase4-review.xml':'Phase 4 الأصلي — 170',
 'phase4-followup.xml':'Phase 4 الأصلي — 15','corrected-review.xml':'Phase 4 القبول السابق — 70',
 'final-matrix.xml':'هوية وأهلية Phase 4 السابقة — 46','hypothesis-trust.xml':'حالات الطلب الحالي الإضافية — 68',
 'container-remediation.xml':'إعادة اختبارات داخل Docker'}
table='| المجموعة ودليل JUnit | PASS | FAIL | SKIP | BLOCKED | pytest exit |\n|---|---:|---:|---:|---:|---:|\n'
for name,label in labels.items():
    row=next(r for r in results['suites'] if r['suite']==name)
    table+=f"| {label} — {ev(name)} | {row['PASS']} | {row['FAIL']} | {row['SKIP']} | {row['BLOCKED']} | {1 if row['FAIL'] else 0} |\n"
table+=f"| **الإجمالي الوحيد لهذه الجولة** | **{totals['PASS']}** | **{totals['FAIL']}** | **{totals['SKIP']}** | **{totals['BLOCKED']}** | — |\n"
gate_counts=dict(Counter(c['status'] for c in docker['checks']))

report_json={
 'title':'Atlas AI — Phase 4 Final Independent Acceptance: P4FA-01',
 'generated_utc':datetime.now(timezone.utc).isoformat(),'tested_head':HEAD,'implementation_sha':IMPL,'previous_tested_sha':BASE,
 'branch':'fix/phase1-qa-remediation','later_commit_docs_only':True,'later_changed_files':['docs/QA_HANDOFF.md'],
 'overall':'PASS','phase4_accepted':True,'counts':totals,'counting_policy':results['counting_policy'],
 'mandatory_defects':[],'mandatory_failed_test_executions':0,'known_nonblocking_failed_test_executions':failures,
 'P4FA-01':'PASS','hypothesis_handle_trust':'PASS','specification_handle_trust':'PASS','cross_object_consistency':'PASS','TEST_lifecycle':'PASS',
 'previous_phase4_regression':{'host_passed':301,'docker_passed':301},'new_targeted_tests':{'host_passed':68,'docker_passed':68},
 'original_P4FA-01_case_results':original,'P4-01_through_P4-07':'PASS','P4F-01':'PASS','P4F-02':'PASS',
 'project_passed':1239,'postgres_project_tests_passed':98,'postgres16_infrastructure':'PASS','migrations':'PASS',
 'docker_infrastructure':'PASS','docker_raw_pytest_status':'FAIL: one documented nonblocking diagnostic','docker_raw_gate_counts':gate_counts,
 'suites':results['suites'],'environment':environment,'snapshot_files_verified':final['snapshot_files_verified'],
 'previous_qa_files_byte_identical':final['original_independent_files_verified'],'temporary_postgres_clusters_stopped':len(final['postgres_clusters']),
 'implementation_modified':False,'prior_independent_tests_modified':False,'push_or_merge':False,'phase5_started':False,'notification_sent':False,
 'command_index':str(OUT/'command-index.json'),'test_case_results':str(OUT/'test-results.json'),'evidence_directory':str(OUT)
}
(ROOT/'reports/QA_REPORT_PHASE4_FINAL_ACCEPTANCE.json').write_text(json.dumps(report_json,indent=2,ensure_ascii=False),encoding='utf-8')

report=f'''# Atlas AI — Phase 4 Final Independent Acceptance

## 1. القرار التنفيذي

**Overall: PASS — يمكن اعتماد Phase 4 رسميًا على الإصدار المختبر.** ثبت إصلاح **P4FA-01** بإعادة الاختبار المستقل الأصلي دون تعديل: جميع صور DRAFT/status وARCHIVED/version نجحت على SQLite وPostgreSQL، ثم داخل Docker. لم يظهر عيب إلزامي قابل للتكرار في حدود الثقة ودورة الحياة المحددة في الطلب.

**الحصيلة الوحيدة لهذه الجولة: {totals['executed']} تنفيذ pytest = {totals['PASS']} PASS + {totals['FAIL']} FAIL، إضافة إلى {totals['SKIP']} SKIP و{totals['BLOCKED']} BLOCKED؛ المجموع المحدد {totals['selected']}.** يشمل العد التنفيذ على المضيف والحاوية كتنفيذات منفصلة، ولا يمثل أسماء فريدة. لا تُحسب SKIP أو deselected نجاحًا، ولا تُضاف أوامر البناء والفحوص التشغيلية إلى عدد pytest.

الفشلان هما **إعادة واحدة على المضيف وأخرى داخل Docker للتشخيص القديم raw Decimal / JSON**؛ ليسا عيبًا إلزاميًا أو تراجعًا في المعالجة الحالية. بقيا FAIL في XML والأعداد، مع شرح المقارنة أدناه. PASS هنا قرار قبول **المعايير الإلزامية**، ولا يعني أن كل اختبار تشخيصي قد أصبح أخضر.

**301 اختبار Phase 4 مستقل سابق + 68 حالة جديدة محددة النطاق = 369 PASS على المضيف، وأعيدت الـ369 داخل Docker بنجاح.** PostgreSQL 16 والترحيلات والبناء النظيف والصحة والاستمرارية اجتازت التحقق بالفعل؛ لا عائق بيئي في النطاق المطلوب.

## 2. النسخة المختبرة ومقارنة التغييرات

| البند | النتيجة المتحققة |
|---|---|
| HEAD الفعلي المختبر | `{HEAD}` |
| implementation SHA المطلوب | `{IMPL}` |
| الرأس السابق للمقارنة | `{BASE}` |
| الفرع | `fix/phase1-qa-remediation` |
| implementation → HEAD | **docs/QA_HANDOFF.md فقط**؛ لا تغيير app/tests/migrations/dependencies/Docker/runtime |
| مصدر التشغيل | snapshot من git archive للرأس الفعلي؛ {final['snapshot_files_verified']} ملف مصدر تم التحقق من بصماتها |
| حماية اختبارات QA السابقة | {final['original_independent_files_verified']} ملف test مطابق حرفيًا لبصمات الجولة السابقة؛ لم يُخفف أو يُعدّل |

كود الإنتاج تغير في **app/research/service.py وحده**: إضافة HypothesisIdentityError وload_verified_hypothesis، استعمال حالة السجل المحمّل في حارسي النافذة وTEST، واستعمال هوية الفرضية المحفوظة في التقييم والنتيجة. أضاف المطور 14 حالة unit وثلاث حالات PostgreSQL، ووثّق السياسة. لا ترحيل أو dependency أو تغيير تشغيلي في هذا الإصلاح. الاختبارات الحالية مستقلة عن ادعاءات نتائج handoff.

قُرئت {link('وثيقة المرحلة','docs/phase-4.md')} و{link('handoff','docs/QA_HANDOFF.md')} و{link('تقرير العيب السابق','reports/QA_REPORT_PHASE4_ACCEPTED.md')}. الأدلة: {ev('version-verification.json')}، {ev('implementation.diff')}، {ev('tip.diff')}، {ev('original-tests-verification.json')}، {ev('final-verification.json')}.

البيئة: Python 3.11.9 / Windows على المضيف، PostgreSQL **16.10** محليًا، وPython 3.12.14 في صورة Linux. بيانات الحزم والبيئة وصورة Docker: {ev('environment.json')} و{ev('image-python.log')} و{ev('docker-version.log')}. تحقق الاستيراد من snapshot الفعلية؛ لم يُختبر checkout مختلف.

اسم التقرير المطلوب كان موجودًا لجولة أقدم. حُفظت نسخة كاملة منه وJSON قبل كتابة التقرير الجديد: {ev('previous_QA_REPORT_PHASE4_FINAL_ACCEPTANCE.md')} و{ev('previous_QA_REPORT_PHASE4_FINAL_ACCEPTANCE.json')}. بقي تقرير الجولة السابقة QA_REPORT_PHASE4_ACCEPTED وأدلتها الأصلية دون تعديل.

## 3. P4FA-01 — إعادة حالات الفشل الأصلية

الاختبار **test_claimed_hypothesis_status_cannot_override_persisted_version** محفوظ دون تغيير في {ev('test_final_identity_eligibility.py')}.

| الصورة الأصلية | SQLite المضيف | PostgreSQL المضيف | SQLite Docker | PostgreSQL Docker |
|---|---|---|---|---|
| DRAFT v1 والمقبض يدّعي VALIDATED | PASS | PASS | PASS | PASS |
| v2 VALIDATED / v3 ARCHIVED ومقبض يخلط حقولهما | PASS | PASS | PASS | PASS |

**8 تنفيذات PASS، صفر FAIL/SKIP/BLOCKED.** أُضيف تحقق مستقل من العددين Experiment وHypothesisEvaluation، ومن عدد تقييمات TEST، قبل الرفض وبعده وقبل rollback وبعد فتح Session جديدة. لا صف جديد ولا تحميل بيانات أو تشغيل simulation في الحالات المرفوضة. الأدلة: {ev('final-matrix.xml')} و{ev('hypothesis-trust.xml')} و{ev('container-remediation.xml')}.

## 4. الثقة في الفرضية والمواصفة ودورة الحياة

### التحميل المبكر ومصدر القيم

{src('app/research/service.py',384)} يحمّل نسخة HypothesisRecord المشار إليها بالـ hypothesis_id/version، ثم يطابق row_id/id/version/content_hash/status. عدم وجودها أو عدم اتساقها يرفع HypothesisIdentityError، وهو subclass من SpecificationIdentityError. في evaluate_specification تُحمّل الفرضية وتُتحقق، ثم المواصفة، قبل guard_window/load_dataset/compile_specification/run_experiment.

الاختبارات الإضافية تستخدم **خدمة فعلية وقاعدة بيانات فعلية**؛ spies تغلف الوظائف الأصلية لتثبت ترتيب الوصول، ولا تستبدل النتائج بمحاكاة. كل حالة رفض أُعيدت مرتين للتحقق من ثبات نوع الخطأ ونصه وبقاء الأعداد دون تغيير. استُخدمت علامات اصطناعية في حقول نصية، وفُحص الاستثناء وstream السجل النهائي مع حدث شاهد يثبت عمل التسجيل.

| الحقل/الحالة | النتيجة |
|---|---|
| row_id خاطئ أو row_id لنسخة أخرى موجودة | رفض مبكر وآمن؛ لا كتابة |
| hypothesis_id غير موجود بعلامة صناعية | رفض دون إظهار العلامة |
| version غير موجودة | رفض قبل حساب النافذة |
| content_hash غير مطابق بعلامة صناعية | رفض دون إظهار العلامة |
| status غير مطابق | رفض حتى في in-sample؛ لا اعتماد على ادعاء المستدعي |
| مرجع لسجل غير موجود | HypothesisIdentityError دون Experiment/Evaluation |
| حقول صحيحة منفردة لكنها مختلطة بين v2 وv3 | رفض قبل TEST |

مصفوفة الحقول تضم **32 حالة**: ثماني صور × development/test × محركين. أضيفت **20 حالة** لتزوير الحالة عبر DRAFT/VALIDATED/TESTED/REJECTED/ARCHIVED والدورين والمحركين، وكلها PASS. جميع الحالات تعيد فحص counts بعد rollback ومن Session جديدة، وتؤكد عدم ظهور العلامة الصناعية.

الحارسان يأخذان HypothesisStatus من سجل hypothesis المحمّل؛ record_evaluation وEvaluationResult يأخذان hypothesis_id/version من السجل، وspecification_id/version/hash من accepted SpecificationRecord. مطابقة التقييم المحفوظ والنتيجة والـ experiment hash/وثيقة المواصفة نجحت بعد fresh Session. تُقرأ ملكية المواصفة في helper باستخدام **نفس المقبض frozen الذي تم التحقق من مساواته للسجل قبل استدعاء helper**؛ هذا مرور لقيم متحققة، وليس مسارًا لقبول مقبض متناقض. حقول النسبة والحالة downstream مصدرها السجل بالفعل.

### النسخ الشرعية وعدم فرض latest-only

بُنيت دورة حقيقية DRAFT v1 → VALIDATED v2 → ARCHIVED v3، مع development سابق حقيقي لنفس hash. نُفذت خمس حالات على محركين (**10 PASS**):

| المرجع الصادق | identity lookup | طلب التقييم | النتيجة |
|---|---|---|---|
| VALIDATED v2 رغم وجود v3 | PASS | TEST | مسموح؛ version المسجلة والراجعة = 2 |
| ARCHIVED v3 | PASS | TEST | PeriodGuardError؛ لا كتابة |
| DRAFT v1 | PASS | TEST | PeriodGuardError؛ لا كتابة |
| DRAFT v1 | PASS | development | مسموح وفق العقد، وتُسجل v1 |
| DRAFT v1 | PASS | validation | مسموح وفق العقد، وتُسجل v1 |

الرفض بالهوية يختلف عن الرفض بدورة الحياة. لا اشتراط لأحدث نسخة. عبارة handoff عن «stale handle» فُهمت وفق السياسة الصريحة: المرجع القديم **الصادق** مشروع، والمرجع الذي يخلط حقول نسخ متعددة مرفوض. ما زالت سلسلة النسخ الثلاث محفوظة دون تعديل.

### الاتساق بين الكائنات

**6 PASS** إضافية: فرضية أخرى حقيقية مع مواصفة الأولى، أو مواصفة أخرى حقيقية مع الفرضية الأولى، أو مقبضان غير متطابقين معًا. حتى عند تماثل نص الفرضيتين وhash قاعدة التنفيذ، ملكية السجل مختلفة فتُرفض قبل simulation. في المسار الصحيح accepted-for v1 مع تقييم صادق v2 لنفس content_hash يبقى صالحًا. لا يمكن للحالات المرفوضة نسبة التنفيذ إلى فرضية أخرى، لأنها لا تنفذ أصلًا.

الملف الجديد لهذه الجولة: {ev('test_hypothesis_trust_acceptance.py')}؛ **68 PASS على المضيف، وأعيد دون تعديل داخل Docker: 68 PASS**. البحث الإضافي اقتصر على حدود الثقة والملكية والأهلية المطلوبة.

## 5. تراجع Phase 4 السابق

| العيب/القاعدة | نتيجة إعادة الاختبارات السابقة |
|---|---|
| P4-01 التشخيص والتسجيل الآمن | PASS |
| P4-02 النوافذ نصف المفتوحة | PASS |
| P4-03 المواصفة المخزنة مصدر التنفيذ | PASS |
| P4-04 تجميد TEST ودورة الحياة | PASS |
| P4-05 سلامة المراجع المركبة | PASS |
| P4-06 Kleene UNKNOWN | PASS |
| P4-07 provenance | PASS |
| P4F-01 مطابقة مقبض المواصفة وهوية النتائج | PASS |
| P4F-02 أهلية التقييم السابق | PASS |
| P4FA-01 الثقة في الفرضية | PASS |

185 حالة أصلية +70 من القبول السابق +46 من مصفوفة الهوية والأهلية = **301 PASS لكل بيئة**. شملت إعادة الحالات السابقة رفض إنشاء قاعدة ثم TEST مباشرة، والـ rejected/invalid_data أو تجربة غائبة/غير مطابقة، وتغير hash، وأدوار test/full غير المؤهلة. ما زال التقييم الحقيقي NOT_SUPPORTED وINSUFFICIENT_DATA مؤهلًا؛ الاختبار غير الرابح فعليًا اجتاز أيضًا. لا شرط ربح جديد، ولا إعادة فتح عيب ناجح دون دليل.

## 6. جميع نتائج الاختبارات

{table}

**مجموعة المشروع وحدها: 1239 PASS = 1134 افتراضيًا +98 integration على PostgreSQL +7 شبكة عامة.** هذه نتائج هذا التشغيل، لا أرقام handoff. أضاف الالتزام ثلاثة اختبارات integration، وشغّلت أيضًا اختبار إعادة تشغيل الخادم opt-in، لذا العدد الفعلي PostgreSQL **98 PASS وصفر SKIP** مقابل 94 PASS/1 SKIP المذكورة في handoff.

حالات SKIP الخمس محفوظة من الاختبارات القديمة: ثلاثة اختبارات تزامن Phase 2 تحت SQLite، واختبار SQL immutability واختبار تزامن Phase 3 تحت SQLite؛ نظائر PostgreSQL نُفذت ونجحت. لا skip أضيف للحصول على PASS. نتائج الشبكة العامة منفصلة وتثبت الإتاحة وقت التنفيذ فقط.

Ruff: **PASS، exit=0، All checks passed!** — {ev('ruff.log')}. pip check المضيف: **PASS، exit=0، No broken requirements found.** — {ev('pip-check.log')}. نجحت Phase 1 والأمن وHTTP/TCP وجودة البيانات وDecimal والمحاسبة والحتمية وعدم قراءة المستقبل وimmutability في الحالات المدعومة السابقة.

### الفشل التشخيصي غير المانع

`test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`: **FAIL على المضيف وFAIL داخل Docker**. يتوقع StatementError تلتف حول TypeError، ويحصل على TypeError مباشرةً عند تسلسل Decimal خام في JSON. الحالة والرسالة ونوع الاستثناء مطابقة لدليل المراجع المحفوظ في الجولة السابقة؛ لم تتغير ملفات Phase 3 أو dependency أو عقد JSON في هذا الالتزام. ليس دعم Decimal الخام داخل JSON مطلبًا موثقًا.

لم أعدل الاختبار ولم أعد تسميته PASS. تأكدت المقارنة من الأدلة المستقلة السابقة، لا من ادعاء المطور وحده. فشل الاستثناء التشخيصي لا يثبت انهيار العقد المدعوم. الأدلة الحالية: {ev('boundaries_database/boundaries.log')} و{ev('docker-remediation-tests.log')} و{ev('diagnostic-comparison.json')}. لا أعيد احتساب اختبارات أو أخطاء fixtures من الجولات السابقة ضمن إجمالي هذه الجولة.

## 7. PostgreSQL والترحيلات والـ rollback وإعادة التشغيل

**PASS.** استُخدمت عناقيد PostgreSQL 16 مؤقتة على منافذ loopback منفصلة، دون قاعدة مستخدم أو إنتاج. شُغلت 98 حالة integration للمشروع، وكل مجموعات QA المطلوبة. أُوقف **{len(final['postgres_clusters'])} عنقودًا محليًا** بعد حفظ الأدلة، وتحقق غياب postmaster.pid لكل منها.

كل أوامر `alembic upgrade head` و`alembic check` و`alembic downgrade base` ثم `alembic upgrade head` اجتازت exit=0. بقيت السلسلة ذات 7 revisions حتى d28f2cabc5e3 كما هي. اجتازت اختبارات المراجع المركبة والـ rollback والترحيل الذري والبيانات الموجودة قبل الترحيل. اجتازت حماية append-only اختبار UPDATE/DELETE الفعلي على PostgreSQL.

المسبار الخاص الجديد نفذ قبل وبعد **إعادة تشغيل فعلية للخادم**: تحميل السجل الموثوق، رفض DRAFT/status وخلط v2/v3 دون أي Experiment/Evaluation، قبول identity الصادقة لـ ARCHIVED ثم رفض TEST بالحارس، وقبول v2 VALIDATED مع حفظ version=2. الجداول الأربع والنسخ والحالات بقيت مطابقة قبل إعادة التنفيذ؛ replay أعطى نفس النتيجة الكاملة وconfig_hash وdataset fingerprint.

الدليل: {ev('postgres-disposable.json')}، {ev('pg-version.log')}، {ev('pg-check.log')}، {ev('hypothesis_trust_database/postgres-disposable.json')}، {ev('hypothesis_restart_database/deep-replay-seed.log')}، {ev('hypothesis_restart_database/deep-replay-verify.log')}، {ev('research_restart_database/deep-replay-verify.log')}.

## 8. Docker

بناء نظيف **--no-cache** من snapshot للرأس `{HEAD}`. الصورة `{docker['image']}`؛ مشروع Compose المعزول `{docker['project']}`. احتفظت قواعد مستقلة داخل عنقود QA ببيانات التراجع والبحث وreplay واختبار مقبض الفرضية.

| البوابة | النتيجة والدليل |
|---|---|
| image build | PASS، exit=0 — {ev('docker-build.log')} |
| pip check داخل الصورة | PASS، exit=0 — {ev('docker-pip-check.log')} |
| dependency lock/Linux markers | PASS، المثبت يطابق القفل — {ev('docker-acceptance.json')} |
| non-root runtime | PASS، whoami=atlas — {ev('docker-user.log')} |
| Compose startup وصحة PostgreSQL وAPI | PASS، healthy وhealth/ready=ok — {ev('compose-ps.log')} |
| migration up/check/down/up | PASS، جميعها exit=0 — {ev('docker-migrate-check.log')} |
| Phase 2 collector | PASS، جمع/حفظ الصفر الموقّع وإعادة قراءته بعد restart — {ev('docker-zero-persistence.log')} |
| Phase 3 replay | PASS، نفس النتائج والمقاييس والـhashes بعد restart — {ev('docker-deep-replay.log')} |
| Phase 4 research flow | PASS، smoke ونسخ الفرضية والاستمرارية — {ev('docker-research-replay.log')} |
| Phase 4 مستقل | **369 PASS**، تشمل كل الحالات السابقة والجديدة — {ev('container-remediation.xml')} |
| DRAFT/mixed-version refusal وغياب الكتابة | PASS، قبل/بعد restart — {ev('docker-hypothesis-seed.log')} و{ev('docker-hypothesis-replay.log')} |
| VALIDATED v2 بعد ARCHIVED v3 | PASS، TEST يُنسب إلى v2، وARCHIVED الصادقة مرفوضة |
| الأسرار والمحاكاة فقط | PASS للمسبارات المنفذة — {ev('docker-security.log')} |
| cleanup | PASS، حاويات وvolumes المشروع الخاص أزيلت و.env المؤقتة أزيلت — {ev('final-verification.json')} |

مجموعة pytest الكاملة المختارة داخل Docker: **617 PASS و1 FAIL تشخيصي قديم، exit=1**. سجل أوامر/بوابات Docker الخام يحتوي **{gate_counts}**؛ حالة docker-remediation-tests تبقى FAIL بسبب ذلك التشخيص. لا أبدّل نتيجة الأمر الخام إلى PASS. البوابات التشغيلية ومعايير قبول Phase 4 جميعها اجتازت، ولذلك قرار الإصدار PASS وفق تعريف الطلب.

## 9. الأوامر والأدلة القابلة للتكرار

كل argv وcwd وexit ومسار log في {ev('command-index.json')}. كل testcase باسمه ونتيجته في {ev('test-results.json')}. المتوقّع للمعايير المدعومة هو assertions ناجحة وexit=0؛ الاستثناء الوحيد المعلن هو التشخيص السابق. مشغل حفظ الأدلة قد ينتهي بـ0 بعد حفظ فشل pytest وتنظيف العنقود؛ استُخدمت نتيجة pytest نفسها في العد والحكم.

```powershell
# من C:/Users/ABDULRAHMAN/AiBot؛ المشغلات تنشئ قواعدها المؤقتة
& .venv/Scripts/python.exe reports/evidence/phase4_hypothesis_acceptance/run_regressions.py
& .venv/Scripts/python.exe reports/evidence/phase4_hypothesis_acceptance/run_hypothesis_trust_postgres.py
& .venv/Scripts/python.exe reports/evidence/phase4_hypothesis_acceptance/run_hypothesis_restart.py
& .venv/Scripts/python.exe reports/evidence/phase4_hypothesis_acceptance/run_docker_acceptance.py
```

أهم الأوامر الداخلية، من snapshot وبمفسر .venv:

```text
python -m pytest --junitxml=../evidence/phase4_hypothesis_acceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase4_hypothesis_acceptance/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase4_hypothesis_acceptance/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase4_hypothesis_acceptance/network.xml
python -m pytest ../evidence/phase4_hypothesis_acceptance/test_final_identity_eligibility.py -c pyproject.toml --junitxml=../evidence/phase4_hypothesis_acceptance/final-matrix.xml
python -m pytest ../evidence/phase4_hypothesis_acceptance/test_hypothesis_trust_acceptance.py -c pyproject.toml --junitxml=../evidence/phase4_hypothesis_acceptance/hypothesis-trust.xml
python -m ruff check .
python -m pip check
```

DATABASE_URL وATLAS_TEST_DATABASE_URL في المشغلات يخصان عنقودًا جديدًا فقط، وATLAS_PG_ALLOW_RESTART=1 مخصص له. الشبكة فُعلت بـ ATLAS_ALLOW_NETWORK_TESTS=1. أوامر Docker الكاملة وقيم project/image موجودة في سجل الأوامر، ونصوص python stdin في runner ومساعديه. لا اعتماد على بيئة إنتاج.

## 10. الأمن والقيود وقرار الاعتماد

اجتازت Phase 1 حماية DSN وbytes وLogRecord والاستثناءات والتسجيل النهائي. لم تظهر العلامات الصناعية للحقول المتناقضة أو كلمة مرور عنقود QA في السجلات أو /info. فحص الواجهة العامة على المضيف والحاوية لم يجد order-placement أو تحويل أموال أو وصول حساب تداول موثق؛ dry_run_only=true وlive_trading_supported=false. الأدلة: {ev('security-static-runtime.log')} و{ev('docker-security.log')} و{ev('docker-acceptance.json')}.

تظل القيود الموثقة كما هي: البحث محاكاة تاريخية، ولا external LLM adapter أو Phase 5؛ evidence تُحفظ ولا يُثبت صدقها؛ PostgreSQL يوفر SQL immutability بخلاف حدود SQLite المعلنة. المراجع القديمة الصادقة تبقى قابلة للاستخدام عمدًا، ولا تضمن هذه السياسة استخدام أحدث نسخة فقط. لم يتحول أي من ذلك إلى مانع جديد. لم أشغّل GitHub Actions أو أدّع نجاحه؛ البنية المحلية المطلوبة اختُبرت. لم يُرسل إشعار خارجي.

**لا عيوب إلزامية متبقية مثبتة ضمن نطاق المراجعة. لا إجراء تصحيحي إلزامي مطلوب لقبول Phase 4 على هذه النسخة.** يمكن متابعة تحسين تشخيص raw Decimal بصورة منفصلة مع إبقاء عقد JSON واضحًا؛ لم يُعدّل الاختبار لإخفاء نتيجته.

**القرار النهائي: PASS — Phase 4 مقبولة على `{HEAD}`.** لم أعدل تنفيذ Claude أو اختبارات QA السابقة، ولم أدفع أو أدمج فرعًا أو أبدأ Phase 5. أُنجزت المراجعة وتوقف العمل عند التقرير.

{link('النتائج الآلية JSON','reports/QA_REPORT_PHASE4_FINAL_ACCEPTANCE.json')} · {ev('evidence-sha256.json')}.
'''
(ROOT/'reports/QA_REPORT_PHASE4_FINAL_ACCEPTANCE.md').write_text(report,encoding='utf-8')
manifest={p.relative_to(OUT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.rglob('*')) if p.is_file() and '__pycache__' not in p.parts and p.name!='evidence-sha256.json'}
(OUT/'evidence-sha256.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
print(json.dumps({'overall':'PASS','head':HEAD,'implementation':IMPL,'counts':totals,'mandatory_failures':0,'diagnostic_failures':len(failures),'evidence_files':len(manifest)},indent=2))
