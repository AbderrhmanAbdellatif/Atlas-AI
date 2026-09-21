"""Generate the Arabic final QA report from this review's actual evidence."""
import collections
import datetime
import hashlib
import json
from pathlib import Path
import subprocess

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
SHA='4773e035e7ccf570eb0b0f0c24cffc848afb30cd'
REPORT=ROOT/'reports/QA_REPORT_PHASE5_FINAL.md'

def read(name): return json.loads((OUT/name).read_text(encoding='utf-8'))
def link(name,label=None): return f'[{label or name}](<{(OUT/name).as_posix()}>)'
def src(name,line): return f'[{name}:{line}](<{(ROOT/name).as_posix()}:{line}>)'

results=read('test-results.json'); totals=results['totals']; suites={s['suite']:s for s in results['suites']}
verification=read('final-verification.json'); docker=read('docker-acceptance.json'); version=read('version-verification.json')
assert verification['commit']==SHA and verification['protected_working_tree_unchanged']
assert docker['own_stack_removed'] and docker['acceptance']=='FAIL'
assert suites['trusted-edges.xml']['FAIL']==38 and suites['container-trusted-edges.xml']['FAIL']==38
assert suites['phase5-independent.xml']['PASS']==174 and suites['phase5-independent.xml']['FAIL']==0
assert suites['phase5-boundary.xml']['PASS']==34 and suites['phase5-boundary.xml']['FAIL']==0
assert suites['container-phase5.xml']['PASS']==208 and suites['container-phase5.xml']['FAIL']==0

# Only current review manifests; setup retries are deliberately labelled separately.
commands=[]
manifest_paths=[OUT/'local-commands.json',OUT/'sqlite-process.json',OUT/'docker-acceptance.json',OUT/'final-verification.json',*OUT.rglob('postgres-disposable.json')]
for path in manifest_paths:
    obj=json.loads(path.read_text(encoding='utf-8'))
    entries=obj if isinstance(obj,list) else obj.get('commands',obj.get('checks',[]))
    for entry in entries:
        commands.append({'manifest':path.relative_to(OUT).as_posix(),'setup_attempt':'setup_attempts' in path.parts,**entry})
commands.extend([
 {'name':'persisted-row-witness-initial','command':[str(ROOT/'.venv/Scripts/python.exe'),str(OUT/'persistence_witness.py')],'cwd':str(ROOT),'environment':{'PYTHONPATH':str(ROOT/'reports/phase5_final_qa_snapshot')},'exit_code':1,'setup_attempt':True,'classification':'Reviewer observation helper read an expired ORM instance after closing its session; preserved log and corrected observation helper only. Not a pytest case.','log':'setup_attempts/witness-detached-read.log'},
 {'name':'persisted-row-witness-final','command':[str(ROOT/'.venv/Scripts/python.exe'),str(OUT/'persistence_witness.py')],'cwd':str(ROOT),'environment':{'PYTHONPATH':str(ROOT/'reports/phase5_final_qa_snapshot')},'exit_code':0,'setup_attempt':False,'classification':'Successfully observed committed mandatory violations in fresh Session; product status FAIL. Not a pytest case.','log':'persisted-row-witness.log'}])
(OUT/'command-index.json').write_text(json.dumps(commands,ensure_ascii=False,indent=2),encoding='utf-8')

bugs=[
 dict(id='P5F-01',severity='High',related=['P5-01'],title='ميزانية TEST تعتمد على الاستشهادات التي يختارها المتصل وعلى قسم واحد فقط',
      files=[('app/evaluation/trusted.py',174),('app/evaluation/report.py',382)],tests=['test_test_evidence_cannot_hide_by_omitting_evaluation_or_using_another_section'],
      reproduction='أنشئ تاريخ research حقيقيًا ببيانات اصطناعية، ثم نفّذ held_out عبر خدمة Phase 4 حتى used=1 وbudget=1. مرّر تقريرًا من aggregate_runs([(test_experiment, None)]) مع uses_test_evidence=False وhash آخر؛ أو ضع تجميع TEST الحقيقي في ranking بجوار تجميع validation سليم أعلى التقرير.',
      expected='استعادة دور TEST وhash من السجلات المترابطة ورفض الحفظ بـtest_budget_exceeded قبل إنشاء أي صف.',
      actual='persist_report يعود دون استثناء وينفّذ flush. حذف evaluation من الاستشهادات يعطي roles فارغة رغم وجود التقييم الحقيقي في قاعدة البيانات؛ وعند وجود aggregates يتجاهل الفحص الأدلة الإضافية في ranking/citations.',
      fix='حلّ الروابط العكسية للتجارب ذات التقييمات المسجلة، واجمع الأدلة من كل الأقسام قبل فحص الميزانية. لا تسمح بحذف evaluation أو نقل الدليل إلى قسم آخر لتغيير الدور الموثوق.'),
 dict(id='P5F-02',severity='High',related=['P5-02'],title='يمكن حفظ أرقام ranking زائفة واستشهادات لا تطابق التجميع',
      files=[('app/evaluation/report.py',382),('app/evaluation/report.py',429)],tests=['test_ranking_metrics_are_recomputed_at_report_persistence','test_top_level_citations_cannot_disagree_with_verified_inner_aggregate'],
      reproduction='ابنِ تقرير ranking صحيحًا، ثم غيّر criterion_value وvalidation.statistics.compounded_excess_return داخله إلى النص 999. أعد المحاولة مع aggregates وبدونها. وفي حالة أخرى أبقِ التجميع صحيحًا واستبدل citations.experiment_ids أو evaluation_ids بمعرّف development موجود.',
      expected='إعادة اشتقاق كل تجميع وكل رقم ranking، ومطابقة استشهادات الصف والتقرير والأقسام الفرعية مع الأدلة الفعلية؛ الرفض أو إعادة الحساب قبل الحفظ.',
      actual='الحالات الثماني لكل تشغيل لا ترفع استثناء. يعاد حساب hash للمحتوى المزوّر، لكن الأرقام في ranking لا يعاد حسابها. تُؤخذ أعمدة الاستشهادات من قائمة عليا لم تُطابق مع accounting الداخلي.',
      fix='تحقق من ranking وقيمه ومراجعه كجزء إلزامي من حد الحفظ، واشتق قوائم الاستشهادات من الأدلة التي تم التحقق منها بدل تصديق body["citations"].'),
 dict(id='P5F-03',severity='High',related=['P5-02','P5-03'],title='record_decision يقبل Ranking غير موثّق وdevelopment تحت خانة validation',
      files=[('app/evaluation/selection.py',715),('app/evaluation/selection.py',797),('app/evaluation/trusted.py',485)],tests=['test_decision_does_not_trust_unverified_ranking_metadata','test_decision_cannot_use_development_in_validation_slot_after_valid_ranking'],
      reproduction='أنشئ Ranking صحيحًا ثم استخدم dataclasses.replace لتغيير criterion إلى test_excess_return، أو candidates_compared إلى 999، أو selection_hash إلى f×64، أو as_of إلى ما قبل الأدلة. استدع record_decision بمرشح حقيقي. وفي اختبار منفصل أبقِ الترتيب الصحيح وبدّل validation في المرشح إلى تجميع development حقيقي قبل تسجيل promoted.',
      expected='رفض معيار TEST والمرشح ذي الدور الخاطئ، وإعادة التحقق من الترتيب والعدد والهوية والتاريخ وارتباط المرشح به عند الكتابة.',
      actual='كل الحالات تُحفظ بلا رفض. verify_candidate يعيد حساب التجميع لكنه لا يفرض دوره في خانة validation، وحقول Ranking تُنسخ مباشرة. الدالة require_validation_evidence موجودة لكن لا يستدعيها أي مسار إنتاجي.',
      fix='أعد بناء/تحقق Ranking كاملًا من مرشحين موثوقين، واستدع فحص validation-only عند الحفظ، وتحقق من عضوية المرشح والعدد والمعيار والhash وas_of. وجود تحقق في rank_candidates وحده لا يحمي record_decision.'),
 dict(id='P5F-04',severity='High',related=['P5-06'],title='شرط provenance الكامل لا يحمي ranking-only ولا يُعاد فحصه عند الحفظ',
      files=[('app/evaluation/report.py',234),('app/evaluation/report.py',249),('app/evaluation/report.py',334)],tests=['test_complete_provenance_rechecked_at_persistence_after_link_is_lost','test_ranking_only_required_provenance_must_cover_ranking_candidates'],
      reproduction='ابنِ تقريرًا require_complete_provenance=True بسلسلة صحيحة، ثم اجعل collection_run_id لشمعة داخله NULL في قاعدة QA؛ أكد أن resolver أصبح complete=False واحفظ payload القديم. وفي حالة أخرى قدّم ranking validation مع سلسلة development كاملة تخص نتيجة أخرى.',
      expected='incomplete_provenance قبل الحفظ، مع تغطية جميع الأدلة بما فيها المرشحون وإعادة حل الروابط الحالية.',
      actual='تُقبل الحالتان على المحركين. شرط التغطية يحصي aggregates فقط، وrequire_complete_provenance لا يُحفظ كشرط لإعادة التحقق في persist_report؛ لذلك تمر السلسلة القديمة أو سلسلة نتيجة أخرى.',
      fix='انقل التحقق النهائي إلى خدمة الحفظ، واحتفظ بمتطلب الاكتمال، واستخرج جميع المعرّفات من aggregates وranking ثم أعد resolve_provenance لكل نتيجة.'),
 dict(id='P5F-05',severity='Medium',related=['P5-07','P5-08'],title='API يطلب شمعة إضافية خارج [start,end) ويستبعد نافذة سليمة',
      files=[('app/api/routes/research.py',320),('app/evaluation/trusted.py',403)],tests=['test_api_judges_actual_half_open_window_without_extra_bar'],
      reproduction='استخدم نافذة validation ذات ست شمعات وperiod_end مساويًا لنهاية PERIODS[1]. احذف فقط الشموع التي open_time>=end، أو أضف مشكلة REJECTED عند end بالضبط. judge_suitability(start,end) يعيد usable. اطلب GET /research/aggregates?specification_hash=<hash>.',
      expected='إدراج التجربة السليمة: included_count=1 وexcluded_count=0؛ المشكلة عند end تخص النافذة التالية.',
      actual='HTTP 200 لكن included_count=0 وexcluded_count=1 مع suitability_unusable. API يمرر period_end+timeframe_delta رغم أن period_end هو الحد الحصري أصلًا. نفس الإضافة موجودة في _require_unusable؛ إخفاق API هو المثبت بالتنفيذ.',
      fix='مرّر period_end نفسه عند تقييم نوافذ التجارب، ووحّد تعريف النافذة مع §21.3. أبقِ اختبارات absent_next_bar وrejected_next_bar كتغطية تكامل.'),
 dict(id='P5F-06',severity='Medium',related=['P5-09'],title='تطبيع UTC لا يشمل as_of داخل Ranking وهويته',
      files=[('app/evaluation/selection.py',429),('app/evaluation/selection.py',631)],tests=['test_nested_ranking_same_instant_utc_and_offset_has_one_report_identity'],
      reproduction='أنشئ ranking وتقريرًا من نفس الأدلة عند AS_OF بتوقيت UTC، ثم باللحظة نفسها بتوقيت +03:00؛ قارن canonical_json وdigest.',
      expected='نفس التوقيت canonical +00:00، ونفس bytes وreport_hash.',
      actual='المقارنة تفشل على SQLite وPostgreSQL. root as_of مطبّع، لكن Ranking.as_dict وidentity المستخدم لحساب selection_hash يستعملان isoformat() مباشرة، فيبقى اختلاف العرض داخل الهوية.',
      fix='طبّع كل timestamp تعاقدي قبل بناء أي hash، بما فيه ranking.as_of وselection_hash والنوافذ والفلاتر المعرّفة؛ لا تكتفِ بالتاريخ أعلى التقرير.'),
 dict(id='P5F-07',severity='High',related=['P5-10'],title='يمكن تجاوز حد as_of بعد بناء ReportPayload وقبل الحفظ',
      files=[('app/evaluation/report.py',366),('app/evaluation/report.py',411)],tests=['test_as_of_is_revalidated_against_sources_when_payload_changes_before_save'],
      reproduction='ابنِ تقرير aggregates أو ranking-only بتاريخ صحيح، ثم غيّر body["as_of"] وReportPayload.as_of إلى اليوم السابق لبداية نافذة الدليل، ثم استدع persist_report.',
      expected='as_of_precedes_evidence قبل إنشاء analysis_report، بعد مقارنة التاريخ بأحدث مصدر مستخدم في كل قسم.',
      actual='يحفظ التقرير بلا استثناء. أحدث وقت موجود في TrustedEvidence لا يُستخدم في فحص الحفظ، ويُنشأ الكائن المجمّع بـlatest_evidence_at=None. منع التاريخ القديم أثناء build/rank لا يمنع تغيير الكائن قبل الكتابة.',
      fix='أعد مقارنة as_of بالتجارب والتقييمات والمراجع المستخدمة عند الحفظ، وطابق تاريخ الصف مع payload، بعد تحميل الأدلة الموثوقة كاملة.'),
 dict(id='P5F-08',severity='Medium',related=['P5-11'],title='فحص علاقة hypothesis/specification يغفل النسخة المرتبطة فعليًا',
      files=[('app/evaluation/trusted.py',448),('app/evaluation/trusted.py',583),('app/evaluation/selection.py',388)],tests=['test_reference_checks_compare_hypothesis_version_relationship_not_only_id'],
      reproduction='أنشئ تاريخًا طبيعيًا تكون فيه specification مرتبطة بـhypothesis v1 وتوجد v2 لنفس hypothesis_id. candidate_from_hash يعيد v1. بدّل فقط Candidate.hypothesis_version إلى v2 الموجودة، ثم سجّل القرار.',
      expected='الهوية المركبة المسجلة تعكس العلاقة المخزّنة في specification، أو يُرفض التبديل غير المطابق قبل الحفظ.',
      actual='تُقبل v2 على المحركين رغم بقاء specification.hypothesis_version=v1. فحص الوجود ينجح، وفحص الملكية يقارن hypothesis_id فقط. هذه علاقة نسخة خاطئة وليست ادعاء أن FK إلى نسخة معدومة ما زال يمر.',
      fix='قارن زوج (hypothesis_id,hypothesis_version) مع الزوج المخزّن في specification، في verify_reference وverify_candidate، أو اشتق الزوج الموثوق مباشرة بدل اعتماد قيمة المرشح.')
]

for bug in bugs:
    names=bug['tests']
    relevant=[c for c in results['cases'] if c['suite'] in ('trusted-edges.xml','container-trusted-edges.xml') and any(c['name'].split('[')[0]==n for n in names)]
    bug['test_counts']=dict(collections.Counter(c['status'] for c in relevant))
    assert bug['test_counts'].get('FAIL',0)>0

diagnostics=[c for c in results['cases'] if c['status']=='FAIL' and c['suite'] not in ('trusted-edges.xml','container-trusted-edges.xml')]
assert len(diagnostics)==3
assert all('raw_decimal_parameters' in c['name'] or c['name']=='test_no_order_routes' for c in diagnostics)
old_report=json.loads((OUT.parent/'phase5_independent/test-results.json').read_text(encoding='utf-8'))
for c in diagnostics:
    assert any(p['name']==c['name'] and p['status']=='FAIL' for p in old_report['cases'])
comparison=subprocess.run(['git','diff','--exit-code','9b013221b95f0406115dec3cdf0937abc459308f',SHA,'--','app/backtest'],cwd=ROOT,capture_output=True,text=True)
assert comparison.returncode==0
(OUT/'historical-diagnostic-verification.json').write_text(json.dumps({'historical_failure_executions':3,'matching_names_failed_in_previous_review':True,'raw_decimal_code_unchanged_from_accepted_phase4':True,'git_command':['git','diff','--exit-code','9b013221b95f0406115dec3cdf0937abc459308f',SHA,'--','app/backtest'],'exit_code':comparison.returncode,'classification':'Two raw-Decimal exception-type mismatches; one historical literal route-set assertion. Kept FAIL in raw counts, not mandatory Phase 5 blockers.'},indent=2))

fix_rows=[
('P5-01','FAIL','نجحت الميزانيات 0/1/3، والعد الحالي، والعلم الكاذب وhash الخاطئ في المصفوفة الأصلية؛ بقي حذف evaluation وإخفاء TEST في ranking: P5F-01.'),
('P5-02','FAIL','إعادة حساب aggregates العليا ورفض التزوير المباشر والاقتران الخاطئ نجحت؛ ranking والاستشهادات العليا وبيانات القرار غير موثقة بالكامل: P5F-02/03.'),
('P5-03','FAIL','rank_candidates يرفض development/TEST في خانة validation، والغياب يبقى UNRANKABLE؛ record_decision لا يعيد فرض ذلك: P5F-03.'),
('P5-04','PASS','القيم المتقاربة وprec=6/9/28/60 وROUND_FLOOR/CEILING وInexact والتعادلات الخمسة نجحت؛ المقارن لا ينفذ حسابًا على Decimal.'),
('P5-05','PASS','validator_version/compiler_version: None لا يخفي v1/v2، ورفض المجموعة لا يعتمد على ترتيب المدخلات.'),
('P5-06','FAIL','كشف الشموع المفقودة والروابط NULL والنتيجة الخاطئة نجح في الأصل؛ بقي الحفظ بسلسلة قديمة وتغطية ranking-only: P5F-04.'),
('P5-07','FAIL','الدالة المباشرة أصلحت الحد الحصري وكشف نقص التغطية، لكن API يضيف شمعة للنهاية: P5F-05.'),
('P5-08','PASS للحساب، مع قيد تكامل','المجتمع المطابق وINVALID_DATA دون تجربة والمعرّفات وتوازن الاستبعادات نجحت. لا خلل جمع جديد؛ P5F-05 يجعل سبب الاستبعاد خاطئًا لنافذة سليمة في API، ولذلك لم تُقبل وظيفة التجميع كاملة.'),
('P5-09','FAIL','الfloat المعدّل بعد البناء وnull والترتيب وas_of العلوي نجحت؛ UTC داخل ranking وهويته بقي مختلفًا: P5F-06.'),
('P5-10','FAIL','build_payload وrank_candidates يرفضان التاريخ القديم في الاختبارات الأصلية؛ تغييره قبل persist_report يمر: P5F-07.'),
('P5-11','FAIL جزئي','النسخ المعدومة وhash الخاطئ والتقرير المفقود تُرفض. بقي إسناد specification إلى نسخة hypothesis موجودة لكنها غير النسخة المرتبطة: P5F-08.')]

suite_table='\n'.join(f"| {s['suite']} | {s['PASS']} | {s['FAIL']} | {s['SKIP']} | {s['BLOCKED']} | {link(s['suite'],'JUnit')} |" for s in results['suites'])
fix_table='\n'.join(f'| {i} | {status} | {detail} |' for i,status,detail in fix_rows)
def bug_block(b):
    files='، '.join(src(f,l) for f,l in b['files'])
    tests='، '.join('`'+n+'`' for n in b['tests'])
    return f"""### {b['id']} — {b['title']}

- الخطورة: **{b['severity']}**؛ مرتبط بـ{', '.join(b['related'])}. المواضع: {files}.
- الإعادة: {b['reproduction']}
- المتوقع: {b['expected']}
- الفعلي: {b['actual']}
- اختبارات الإعادة: {tests}. عدد إخفاقاتها عبر التنفيذ المحلي وDocker: **{b['test_counts']['FAIL']}**.
- التصحيح المطلوب من Claude: {b['fix']}
"""

build=next(c for c in docker['checks'] if c['name']=='docker-build')
env=read('environment.json')
text=f"""# Atlas AI — Independent QA Report — Phase 5 Final

## 1. الخلاصة وقرار القبول

**النتيجة النهائية: FAIL. لا أوصي بالقبول الرسمي لـPhase 5.** اجتازت المعالجة جميع حالات المصفوفتين المستقلتين الأصليتين المنفذة، لكن التدقيق المطلوب لحد الأدلة الموثوقة كشف **8 مجموعات عيوب قابلة للإعادة** في نفس معايير القبول: ميزانية TEST، صحة ranking والاستشهادات والقرار، اكتمال provenance، حدود النافذة، حتمية UTC، as_of، وربط نسخة hypothesis.

البنية التحتية متاحة ومختبرة؛ النتيجة ليست BLOCKED بسبب Docker أو PostgreSQL. بناء الصورة والصحة والترحيلات وrestart نجحت. اختبارات التطبيق الإضافية أعادت نفس الإخفاقات داخل Docker. لم أعدّل تنفيذ Claude أو الاختبارات السابقة، ولم أدفع أو أدمج أي فرع، ولم أبدأ Phase 6.

**العد الخام لحالات pytest:** PASS **{totals['PASS']}**، FAIL **{totals['FAIL']}**، SKIP **{totals['SKIP']}**، BLOCKED **{totals['BLOCKED']}**. المنفّذ **{totals['executed']}** = PASS+FAIL، والمجموع مع SKIP **{totals['selected']}**. من الإخفاقات **76** تنفيذًا لعيوب Phase 5 أدناه و**3** إخفاقات تشخيصية تاريخية غير مانعة، ظلت في العد الخام.

العد هو **تنفيذ حالات** لا عدد أسماء اختبارات فريدة: إعادة الحالة على SQLite/PostgreSQL وداخل Docker تُحسب مستقلة. أوامر build/migrations/health وعمليات التجهيز ليست حالات pytest، وتُعرض بأكواد خروجها منفصلة. الملف {link('test-results.json','سجل كل حالة ونتيجتها')} و{link('command-index.json','فهرس الأوامر وأكواد الخروج')} يحفظان التفاصيل دون تحويل SKIP أو محاولة لم تنفذ إلى PASS.

## 2. النسخة والهوية

| البند | القيمة المتحققة |
|---|---|
| HEAD المختبر وimplementation SHA | `{SHA}` |
| Parent | `2b342d7afeee053cfc63532d6f70ec63582b8332` |
| التنفيذ السابق المرفوض | `f0b7f4b9e7558d1e74a5f9ff5460203cfbb240b7` |
| Scope contract | `852a7a8083f7a5ae709c189072214d1316003f83` |
| الفرع | `fix/phase1-qa-remediation` |
| البداية | git status نظيف، مثبت في {link('initial-git-status.txt','السجل الأولي')} |
| مصدر التنفيذ | snapshot من `git -c core.autocrlf=false archive {SHA}`؛ فحص SHA256 لـ146 ملفًا |
| البيئة | Windows، Python {env['python'].split()[0]} محليًا؛ PostgreSQL 16 مستقل؛ Python 3.12 وPostgreSQL 16 في Docker |

قُرئت docs/phase-5.md باعتبارها عقد القبول، وdocs/QA_HANDOFF.md والتقرير السابق reports/QA_REPORT_PHASE5.md. handoff ما زال يشير إلى تنفيذ Phase 5 القديم؛ لم يُستعمل بوصفه دليلًا على SHA الحالي أو نجاح الاختبارات. وصف الإصلاح الحالي في §21 من phase-5.md تمت مقارنته بالسلوك الفعلي، لا اعتماده كدليل نجاح.

الفرق يقتصر إلى 9 ملفات: سبعة ملفات app تشمل `trusted.py` الجديد، وdocs/phase-5.md، واختبارات المطور الجديدة tests/unit/test_phase5_regressions.py؛ 2208 أسطر مضافة و143 محذوفة. لم تتغير runtime config أو scripts أو migrations أو Dockerfile أو lockfile في المعالجة. الأدلة: {link('changed-files.txt','الملفات')}، {link('implementation.diff','الفرق')}، {link('version-verification.json','الهوية')}، {link('final-verification.json','الفحص النهائي')}، {link('image-source-verification.json','مطابقة مصدر صورتي Docker للالتزام')}.

تمت مطابقة **26 ملف اختبار مستقل سابق** مع manifest الأدلة السابق بايتًا ببايت. CRLF/LF في النصوص الملتزمة قورنت وفق ملاحظة المستخدم، ولم يُغيّر أي توقع اختبار. أدلة {link('original-tests-verification.json','سلامة الاختبارات')} و{link('line-ending-verification.json','نهايات الأسطر')}. الاختبار الإضافي الوحيد هو {link('test_phase5_trusted_edges.py','test_phase5_trusted_edges.py')}، محفوظ تحت reports فقط. النسخة المصدرية المختبرة لم تتغير بعد التشغيل؛ الملفات الجديدة في الشجرة النهائية هي مخرجات QA.

## 3. الاختبارات المنفذة والعد الخام

مجموعة المشروع الافتراضية: **1240 PASS**، و114 حالة deselected هي 107 PostgreSQL و7 network؛ شُغلت لاحقًا منفصلة ونجحت كلها. التغطية المبلّغ عنها من التنفيذ الفعلي 93% إجمالًا؛ لا تُعامل هذه النسبة دليلًا على سلامة مسارات الحفظ. اختبارات المطور الجديدة الـ36 دخلت هذا التنفيذ، وأعيدت داخل Docker أيضًا.

المصفوفتان الأصليتان: محليًا **208 PASS / 0 FAIL / 4 SKIP**، وداخل Docker **208 PASS / 0 FAIL / 4 SKIP**. الإخفاقات السابقة الأصلية P5-01…P5-11 زالت في أمثلتها الأصلية. المصفوفة المستقلة الإضافية: **8 PASS / 38 FAIL** محليًا، ونفس النتائج داخل Docker، دون SKIP. الحالات الناجحة الإضافية تشمل رفض تزوير التجميع العلوي (total/benchmark/excess) ومسار حفظ تقرير وقرار صحيحين؛ لذلك لا يختلط فشل تجهيز عام مع النتائج.

| ملف النتائج | PASS | FAIL | SKIP | BLOCKED | الدليل |
|---|---:|---:|---:|---:|---|
{suite_table}

SKIP المتبقية تُقرأ أسبابها حرفيًا في JUnit: أربعة اختبارات SQL trigger خاصة بـPostgreSQL في فرع SQLite، محليًا وDocker، وثلاث حالات SQLite في مراجعة Phase 2 وحالتان SQLite في مراجعة Phase 3 لا ينطبق عليهما فحص PostgreSQL. نظائر PostgreSQL شُغلت، ولا توجد بوابة مطلوبة غير منفذة. اختبارات مكررة/مستبعدة بالـmarkers لا تدخل PASS تلقائيًا.

أُصلح **خطأ تجهيز QA واحد** أثّر في استدعاءين: استبدال اسم مجلد في runner غيّر اسم ملف الاختبار أيضًا، فأرجع pytest `exit=4: file not found` ولم ينفّذ حالات. حُفظت المحاولتان في {link('setup_attempts','setup_attempts')}، وصُحح المسار في runners فقط ثم أُعيد التشغيل. لا تعديل للاختبارات الأصلية ولا حذف لإخفاق منتج. العد أعلاه لا يضيف نجاحًا لمحاولة ذات صفر حالات.

أُضيف سكربت مشاهدة للصفوف بعد commit لتوثيق الإخفاقات المثبتة، خارج عد pytest. محاولته الأولى توقفت بسبب قراءة ORM detached في سكربت QA نفسه (exit=1)؛ حُفظت، وصُححت قراءة القيمة قبل إغلاق الجلسة. المحاولة النهائية exit=0 تعني اكتمال التوثيق، وتُسجل نتيجة المنتج FAIL، ولا تُضاف إلى PASS الاختبارات.

## 4. نتيجة كل هدف إصلاح

| الهدف | النتيجة النهائية | ما تحقق وما بقي |
|---|---|---|
{fix_table}

## 5. العيوب المتبقية القابلة للإعادة

كل الاختبارات التالية تعمل على بيانات اصطناعية في قواعد QA قابلة للإتلاف. لا تعتمد على سوق خارجي أو قواعد مستخدم. تفاصيل assertion وtraceback لكل حالة موجودة في {link('failed-tests.json','سجل الإخفاقات')}، والسجل الأصلي {link('trusted_edges_database/trusted-edges.log','محليًا')} و{link('docker-trusted-edges.log','داخل Docker')}. ظهور `DID NOT RAISE` في حالات الرفض يعني أن دالة الحفظ عادت بعد `session.flush()` بلا المنع المتوقع؛ اختبارات API وUTC فشلت بمقارنة قيم فعلية.

تأكيد مستقل بعد **commit ثم Session جديدة** في SQLite: {link('persisted-row-witness.json','شاهد الصفوف المحفوظة')} يثبت أن القيمة الحقيقية `-0.069203091439` صارت `999` داخل التقرير مع `hash_verified=true`، وأن تقرير TEST حُفظ عند used=budget=1 بعد حذف evaluation من الاستشهادات، وأن قرارًا بمعيار `test_excess_return` وعدد مقارنة `999` ثبت في القاعدة. كما يقارن hash مختلفين للحظة واحدة UTC/+03:00. هذه ليست مجرد assertions توقعت نوع استثناء مختلفًا.

{''.join(bug_block(b) for b in bugs)}
هذه العيوب تقع في خدمات Python المدعومة وفي GET التجميع؛ لا ندّعي وجود API عام لكتابة تقرير مزوّر عن بُعد. أثرها المؤكد هو سلامة أدلة البحث والسجل المحلي عند استعمال الواجهات المدعومة، وهي معايير صريحة في §§5،8–12،16،21 من العقد ومهام المراجعة، وليست اشتراطات أمنية أو إحصائية جديدة.

## 6. مراجعة البنية والحد الموثوق

المعالجة حسّنت الحد الحقيقي: تحميل الصفوف بالمعرّفات، إعادة حساب aggregates العليا، إعادة قراءة عدّ TEST، فحص وجود المراجع، وفحص float عميق عند الحفظ. ترتيب Decimal أصبح مقارنات دقيقة دون negation؛ النسخ الاختيارية تُقارن كمجموعة؛ resolver يحصي روابط الشموع بصورة أفضل.

لكن `trusted.py` ليس حدًا شاملًا بعد: `persist_report` يعيد حساب `body["aggregates"]` فقط؛ ومع وجودها يتجاوز تحميل citations العليا، ولا يتحقق من أرقام ومرشحي ranking. دور التجربة قد يختفي إذا حذف المتصل evaluation من قائمته. `record_decision` يتحقق من المرشح لكن يصدق Ranking مستقلًا عنه، ولا يستدعي `require_validation_evidence`. حد as_of واكتمال provenance يُفحصان عند البناء ولا يُعاد فرضهما عند الكتابة. فحص الهوية المركبة يقارن ID الفرضية دون نسختها المرتبطة في specification. هذان مسارا كتابة Phase 5 الإنتاجيان الوحيدان المكتشفان، وكلاهما يحتاج استكمال الحد؛ لم يُختلق مسار ثالث أو شرط موافقة بشرية.

## 7. الأوامر، PostgreSQL، Docker، والشبكة

الأوامر المنفذة كاملة، cwd وexit codes والسجلات، في {link('command-index.json','command-index.json')}. runners التالية تعيد إنشاء قواعد ومنافذ ومشاريع عشوائية مستقلة وتتوقف/تنظف في finally؛ أسماء الملفات المرجعية محفوظة مع الأدلة.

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

أدلة {link('phase5_restart_database/phase5-migration-survival.log','migration survival/atomicity')}، {link('phase5_restart_database/phase5-reconstruct-after-restart.log','PG restart')}، {link('phase5-sqlite-fresh-process.log','SQLite fresh process')}، {link('phase5-sqlite-http.log','HTTP/TCP SQLite')}، {link('postgres-executed.xml','PostgreSQL integration')}.

**Docker: البناء والتشغيل PASS، اختبارات قبول التطبيق FAIL.** الصورة النظيفة `{docker['image']}` بُنيت من snapshot الالتزام نفسه:

```text
docker build --no-cache --progress=plain -t {docker['image']} .
docker run --rm {docker['image']} pip check
docker compose --project-name {docker['project']} --file <exact-snapshot/docker-compose.yml> up -d --build --wait --wait-timeout 180
```

أوامر البناء/pip/startup خرجت 0؛ clean build استغرق {build['duration_seconds']} ثانية. تحقق lockfile بما فيه Linux markers، والمستخدم غير الجذري `atlas`، وصحة api/postgres، والترحيلات، وفحوص collector وsigned zero، وPhase 3 replay، وPhase 4 trust/lifecycle، وPhase 5 CLI/TCP والتقرير/القرار، ثم restart/persistence. نُسخت أدوات QA وtests إلى الحاوية لتشغيلها؛ هذا تجهيز اختبار وليس عيبًا في صورة الإنتاج. تم فحص SHA256 لمصدر app/scripts/runtime في الصورة النظيفة وصورة Compose مقابل الالتزام، دون الاعتماد على اسم tag فقط.

داخل Docker: الاختبارات المستقلة السابقة {suites['container-remediation.xml']['PASS']} PASS و1 FAIL تشخيصي تاريخي؛ مصفوفتا Phase 5 الأصليتان 208 PASS و4 SKIP؛ اختبارات المطور الخاصة بالمرحلة {suites['container-phase5-project.xml']['PASS']} PASS؛ المصفوفة الإضافية 8 PASS و38 FAIL. خرج pytest=1 للمجموعتين ذواتي الإخفاقات، وأكمل الغلاف فحوص restart والتنظيف. لا يصح وصف هذا بأنه Docker acceptance PASS لمجرد أن الخدمات healthy.

أدلة {link('docker-build.log','clean build')}، {link('docker-acceptance.json','بوابات Docker')}، {link('docker-phase5-http.log','HTTP/TCP في الحاوية')}، {link('docker-phase5-restart-reconstruction.log','إعادة البناء بعد restart')}، {link('image-source-verification.json','هوية الصورة')}. أُزيلت حاويات وvolumes مشروع QA وحده، وأُوقفت clusters الخاصة بالاختبار، وأُزيل .env المؤقت؛ {link('final-verification.json','التحقق النهائي')} يثبت عدم بقاء عمليات قواعد QA أو تغيير التنفيذ.

**الشبكة العامة: 7 PASS / 0 FAIL / 0 SKIP / 0 BLOCKED، exit=0.** شُغلت كل network-marked tests منفصلة مع `ATLAS_ALLOW_NETWORK_TESTS=1`. واجهات public/read-only بلا credentials أو معاملات. نجاح الاتصال الخارجي مذكور مستقلًا عن صحة الخدمات الحتمية. لم تُحوَّل خدمة سوق غير متاحة إلى عيب في التطبيق.

## 8. الأمن والتشخيصات التاريخية والقيود

نجحت اختبارات حماية تسجيل Phase 1، وHTTP، وفحص public exchange المدعوم: لا واجهات create_order/cancel_order/withdraw/transfer/fetch_balance/fetch_positions متاحة فيه، ولا credentials مطلوبة، وFreqtrade غير مثبت، وdry_run_only=true وlive_trading_supported=false. لم تظهر كلمات المرور الاصطناعية في logs أو health/info المختبرة. Phase 5 لا يضيف network أو LLM أو delivery. الأدلة {link('security-static-runtime.log','فحص الواجهة')} و{link('docker-security.log','فحص الحاوية')} و{link('independent.xml','انحدار الأمن')} و{link('docker-zero-final-logs.log','السجل النهائي للحاويات')}.

الإخفاقات الثلاثة التاريخية بقيت **FAIL في العد الخام**:

1. `test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]` مرتان: محليًا وDocker. الاختبار يتوقع StatementError لكن psycopg يرفع TypeError عند محاولة JSON غير صالح يحوي Decimal. العقد يوجب JSON-serialisable parameters، والمسار ليس مدخلًا صالحًا. كود app/backtest لم يتغير مقارنة بمرجع Phase 4 المقبول، ونفس الاسم والخطأ موجودان في التقرير السابق.
2. `test_no_order_routes` مرة: يفرض حرفيًا ثلاث مسارات قديمة. Phase 5 يضيف تسعة GET موثقة في §13. فحوص مستقلة أثبتت read-only ورفض mutation وغياب trading، ولذلك فشل مجموعة المسارات القديمة لا يعني وجود أوامر مالية. الاختبار لم يُعدل.

دليل التصنيف {link('historical-diagnostic-verification.json','مقارنة التشخيصات السابقة')}. أما 76 إخفاقًا الإضافية فمدخلاتها تقع ضمن خدمات Phase 5 وعقد الثقة المصرح به، وليست امتدادًا لهذا الاستثناء.

هذه مراجعة صحة وسلامة لعقد Phase 5، لا ضمان ربحية أو تدقيق أداء إنتاجي شامل. لم تُضف متطلبات human approval أو تصحيح إحصائي أو retention أو صلاحيات جديدة. من القيود الموروثة: الواجهات المحلية بلا authentication، والlock بلا hashes، والمكتبة الداخلية ccxt ليست sandbox ضد كود Python خارج الواجهة المدعومة. لا تُفتح هذه القيود كحواجز إصدار جديدة.

لم يُشغّل GitHub Actions في هذه المراجعة ولم يُدّع نجاح CI؛ التحقق المقدم تنفيذ محلي وحاويات حقيقية. **لم تُرسل أي رسالة Telegram** ولم يُنشّط scheduler أو delivery، وهي مؤجلة إلى Phase 6 في العقد الحالي.

## 9. إجراءات المطور وقرار الإصدار

1. استكمل حد الثقة في مساري report/decision ليغطي جميع أقسام الأدلة، الأدوار، المراجع، المقاييس، الترتيب، الميزانية والmetadata؛ لا تكتفِ بإعادة حساب قسم aggregates.
2. أعد التحقق من provenance وas_of عند الحفظ من السجلات الحالية، وأغلق حذف evaluation من الاستشهادات كوسيلة لإخفاء TEST.
3. وحّد حدود النافذة عند API/الحفظ مع [start,end)، وطبع timestamps قبل هويات التقرير والترتيب، وطابق نسخ المراجع المركبة مع العلاقة المخزنة.
4. أعد المصفوفتين الأصليتين والاختبارات الإضافية كما هي على SQLite وPostgreSQL وفي Docker، مع إبقاء التشخيصات التاريخية منفصلة في العد الخام.

**قرار Phase 5 النهائي: FAIL.** نجاح الأمثلة القديمة والبنية التحتية لا يثبت اكتمال المعالجة عند وجود الإخفاقات الإلزامية القابلة للإعادة أعلاه. أُعيدت المسائل إلى Claude للتصحيح؛ لم يُعدّل تنفيذها في هذه المراجعة، ولم يُبدأ Phase 6.
"""
REPORT.write_text(text,encoding='utf-8')
machine={'report':REPORT.as_posix(),'created_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'status':'FAIL','version':version,'counts':totals,'counting_policy':results['counting_policy'],'mandatory_failure_executions':76,'historical_diagnostic_failure_executions':3,'fixes':[{'id':i,'status':s.split()[0],'qualification':s,'detail':d} for i,s,d in fix_rows],'defects':bugs,'suites':results['suites'],'cases':results['cases'],'commands':commands,'infrastructure':{'docker_build':'PASS','docker_startup_health_migration_restart':'PASS','postgresql16':'PASS','docker_application_acceptance':'FAIL','network':suites['network.xml']},'notification_sent':False,'implementation_modified':False,'merged_or_pushed':False}
(ROOT/'reports/QA_REPORT_PHASE5_FINAL.json').write_text(json.dumps(machine,indent=2,ensure_ascii=False),encoding='utf-8')
(OUT/'report-sha256.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (REPORT,ROOT/'reports/QA_REPORT_PHASE5_FINAL.json')},indent=2))
print(json.dumps({'report':str(REPORT),'status':'FAIL','counts':totals,'bugs':len(bugs)},ensure_ascii=False))
