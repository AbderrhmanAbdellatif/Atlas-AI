"""Arabic report derived from the current independent executions only."""
import ast,collections,datetime,hashlib,json,subprocess
from pathlib import Path
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[2]
HEAD='09ecff79d59593b3c68d940c68ed55ae5772bb82';IMPL='2914d66ffe19cacd27aaa834d7c4ae9c2229ade8'
PREV='4773e035e7ccf570eb0b0f0c24cffc848afb30cd'
def read(p):return json.loads((OUT/p).read_text(encoding='utf-8'))
def link(p,label=None):return f'[{label or p}](<{(OUT/p).as_posix()}>)'
def src(p,line):return f'[{p}:{line}](<{(ROOT/p).as_posix()}:{line}>)'
results=read('test-results.json'); totals=results['totals'];suites={r['suite']:r for r in results['suites']}
final=read('final-verification.json');version=read('version-verification.json');docker=read('docker-acceptance.json')
assert final['head']==HEAD and final['implementation']==IMPL and final['status']=='PASS'
assert suites['trusted-edges.xml']['PASS']==46 and suites['trusted-edges.xml']['FAIL']==0
assert suites['container-trusted-edges.xml']['PASS']==46 and suites['container-trusted-edges.xml']['FAIL']==0
assert suites['reconstruction-boundary.xml']['FAIL']==24 and suites['container-reconstruction.xml']['FAIL']==24
assert suites['phase5-independent.xml']['PASS']==174 and suites['phase5-boundary.xml']['PASS']==34
assert docker.get('own_stack_removed') is True and docker['acceptance']=='FAIL'

commands=[]
for path in [OUT/'local-commands.json',OUT/'sqlite-process.json',OUT/'docker-acceptance.json',OUT/'final-verification.json',*OUT.rglob('postgres-disposable.json')]:
    data=json.loads(path.read_text(encoding='utf-8'))
    entries=data if isinstance(data,list) else data.get('commands',data.get('checks',[]))
    commands.extend({'manifest':path.relative_to(OUT).as_posix(),**c} for c in entries)
(OUT/'command-index.json').write_text(json.dumps(commands,ensure_ascii=False,indent=2),encoding='utf-8')

def git(*args):return subprocess.check_output(['git',*args],cwd=ROOT)
# Attribute the old JSON diagnostic by actual code identity, not handoff claims.
unchanged=['app/backtest/repository.py','app/backtest/service.py','app/strategies/base.py']
assert all((ROOT/p).exists() for p in unchanged)
assert not git('diff','--name-only',PREV,HEAD,'--',*unchanged).strip()
old_tree=ast.parse(git('show',PREV+':app/backtest/config.py').decode())
new_tree=ast.parse((ROOT/'app/backtest/config.py').read_text(encoding='utf-8'))
new_tree.body=[n for n in new_tree.body if not (isinstance(n,ast.FunctionDef) and n.name=='canonical_utc_text') and not (isinstance(n,ast.ImportFrom) and n.module=='datetime')]
assert ast.dump(old_tree)==ast.dump(new_tree)
diagnostics=[c for c in results['cases'] if c['status']=='FAIL' and c['suite'] not in ('reconstruction-boundary.xml','container-reconstruction.xml')]
assert len(diagnostics)==3
assert all('raw_decimal_parameters' in c['name'] or c['name']=='test_no_order_routes' for c in diagnostics)
prior=json.loads((OUT.parent/'phase5_final_independent/test-results.json').read_text(encoding='utf-8'))
assert all(any(p['name']==c['name'] and p['status']=='FAIL' for p in prior['cases']) for c in diagnostics)
(OUT/'historical-diagnostic-attribution.json').write_text(json.dumps({'status':'CONFIRMED_UNCHANGED_DIAGNOSTIC','raw_failures':3,'unchanged_serialization_paths':unchanged,'existing_config_ast_identical_after_removing_only_new_utc_helper_and_import':True,'raw_decimal_exception':'TypeError versus expected StatementError','route_assertion':'Exact old three-route set; documented GET routes independently tested.'},indent=2))

bugs=[
dict(id='P5A-01',severity='High',related=['P5F-01'],title='مسار القرار لا يكتشف تقييم TEST المحذوف من الاستشهادات',files=[('app/evaluation/trusted.py',1051),('app/evaluation/trusted.py',1109)],tests=['test_decision_discovers_omitted_test_evaluation_in_development_diagnostics'],
steps='أنشئ history عبر خدمات Phase 4، ثم نفّذ held_out حتى استنفاد budget=0/1/3 (يوجد تقييم TEST حقيقي واحد على الأقل). ضع aggregate_runs([(test_experiment,None)]) في Candidate.development بجوار validation الحقيقي، وابنِ ranking بهذا المرشح ثم record_decision(..., uses_test_evidence=False).',
expected='قراءة العلاقة العكسية من التجربة إلى تقييم TEST وإرجاع test_budget_exceeded قبل INSERT، على جميع قيم الميزانية المختبرة.',
actual='لا يُرفع الاستثناء المتوقع ويصل المسار إلى إنشاء/flush القرار. discover_related_evidence تُستعمل في reconstruct_report فقط؛ تجميع الأدلة في reconstruct_decision/rebuild_ranking يقرأ الأدوار من evaluation IDs المقدمة، فتختفي هوية TEST عند حذف تقييمه من transport.',
fix='وسّع أدلة كل مرشح وكل قسم في القرار بالعلاقات المسجلة قبل فحص الدور والميزانية؛ لا تقصر discover_related_evidence على التقارير.'),
dict(id='P5A-02',severity='High',related=['P5F-02'],title='يمكن إسناد مقاييس استراتيجية إلى استراتيجية أخرى موجودة فعلًا',files=[('app/evaluation/trusted.py',851),('app/evaluation/trusted.py',859)],tests=['test_ranking_report_cannot_attribute_one_rules_metrics_to_another_real_rule'],
steps='أنشئ استراتيجية A المقبولة والمقيّمة بالعتبة 105، ثم specification B مقبولة فعلًا بالعتبة 110. استدع candidate_from_hash(hash_B, validation=aggregate_A)، ثم build_payload للترتيب وpersist_report. أعد قراءة الصف في Session جديدة بعد commit.',
expected='رفض specification_mismatch أو إعادة البناء من أدلة تخص B؛ لا تُنسب عوائد A إلى B.',
actual='التقرير محفوظ ويجتاز verify_report، لكن المرشح يحمل hash_B والتجميع وتقييماته تخص hash_A. rebuild_ranking يعيد بناء الهوية والمقاييس كلًا على حدة ولا يتحقق من ملكية المقاييس للمرشح، ثم يقبل التطابق مع transport الخاطئ.',
fix='طبّق verify_candidate/فحص ملكية specification على كل مرشح معاد بناؤه، واربط كل aggregate hash/evaluation بالهوية نفسها قبل إنشاء ranking والتقرير.'),
dict(id='P5A-03',severity='High',related=['P5F-03'],title='مطابقة المرشح المختار بالـhash وحده تسمح بقرار دون أدلة الترتيب',files=[('app/evaluation/trusted.py',1100),('app/evaluation/trusted.py',1113),('app/evaluation/selection.py',748)],tests=['test_selected_candidate_matches_ranked_evidence_not_just_specification_hash'],
steps='ابنِ ترتيبًا مشروعًا للمرشح c ذي validation حقيقي. استدع record_decision بهذا الترتيب لكن candidate=replace(c, validation=None)، وdecision=promoted.',
expected='رفض المرشح غير المطابق للعنصر المرتب، أو استعمال العنصر المعاد بناؤه مع أدلته الموثوقة كاملة؛ لا تُسجل metadata ترتيب بأدلة فارغة.',
actual='المسار يقبل المرشح لأن hash موجود بين أعضاء الترتيب. require_validation_evidence تعود عند validation=None، وTrustedDecision يعيد candidate المتصل؛ record_decision يستخدمه في evidence، فيسجل validation=None مع metadata ترتيب مبني على validation موجودة.',
fix='طابق المرشح المختار بعنصر الترتيب المعاد بناؤه بما يشمل هويته وأدلته، واكتب من ذلك العنصر. هذا لا يضيف منعًا عامًا لقرارات HELD/RETIRED أو موافقة بشرية؛ المطلوب اتساق القرار مع الأدلة التي يدعيها.'),
dict(id='P5A-04',severity='High',related=['P5F-02','P5F-04'],title='بقية حقول المصدر في التقرير تبقى قابلة للتزوير رغم reconstruction',files=[('app/evaluation/trusted.py',884),('app/evaluation/trusted.py',959),('app/evaluation/report.py',406),('app/evaluation/report.py',489)],tests=['test_every_source_claim_in_a_report_is_verified_or_rebuilt'],
steps='ابنِ تقريرًا حقيقيًا بتجميع وsuitability=usable وprovenance كامل. غيّر حقلًا واحدًا في كل حالة: comparability_key.config_hash، أو citations.config_hashes، أو dataset_fingerprints إلى f×64، أو collection_run_ids إلى 2147483600 غير الموجود، أو dataset_fingerprint داخل provenance، أو suitability.judgement إلى unusable خلاف الصفوف. احفظ ثم اقرأ في Session جديدة.',
expected='رفض الاختلاف أو تخزين القيم المشتقة الصحيحة فقط، بحيث تتفق بيانات المصدر والhash والمقاييس والprovenance والسجلات.',
actual='تُحفظ التغييرات الستة ويظل verify_report=True. reconstruct_report يتحقق من aggregates وranking وexperiment/evaluation IDs، لكنه لا يعيد بناء suitability أو باقي citations/top-level comparability_key. provenance_gaps يتحقق من قابلية حل روابط حالية ولا يقارن تفاصيل السلسلة المخزّنة بها.',
fix='ابنِ هيئة التقرير النهائية من مخرجات موثوقة لكل أقسام العقد، وطابق/اشتق كل أنواع citations ومفتاح المقارنة وsuitability وتفاصيل provenance. نجاح حل الرابط لا يثبت صحة JSON الذي سيُخزّن عنه.'),
dict(id='P5A-05',severity='Medium',related=['P5F-05','P5-08'],title='إصلاح الحد الحصري لم يصل إلى فحص الاستبعاد عند الحفظ',files=[('app/evaluation/trusted.py',436),('app/evaluation/trusted.py',468)],tests=['test_persisted_exclusion_uses_same_half_open_window_as_api'],
steps='أبقِ شمعات نافذة validation الست كاملة واحذف فقط ما يبدأ عند end أو بعده. أكد أن judge_suitability(start,end)=usable. ابنِ aggregate يدعي استبعاد التجربة تحت suitability_unusable ثم persist_report.',
expected='رفض الاستبعاد المخالف للصفوف؛ النافذة السليمة لا تُستبعد بسبب شمعة خارج [start,end).',
actual='يُقبل التقرير. API صُحّح، لكن _require_unusable ما زالت تمرر period_end+timeframe_delta، فتعتبر غياب الشمعة التالية دليلًا على عدم صلاحية النافذة الحالية وتسمح باستبعاد غير صحيح.',
fix='وحّد حد نهاية النافذة في جميع مسارات suitability، ومنها _require_unusable، واحتفظ باختبار الحفظ إلى جانب اختبار API.')]
for bug in bugs:
    cases=[c for c in results['cases'] if c['suite'] in ('reconstruction-boundary.xml','container-reconstruction.xml') and c['name'].split('[')[0] in bug['tests']]
    bug['counts']=dict(collections.Counter(c['status'] for c in cases))
assert sum(b['counts'].get('FAIL',0) for b in bugs)==48
bugs.append(dict(id='P5A-06',severity='Medium',related=['Phase 5 deployment gate / §16 criterion 14'],title='اختبار النشر الموثق يفشل مع reconstruction الجديد',files=[('scripts/evaluation_smoke.py',234),('scripts/evaluation_smoke.py',334),('app/evaluation/trusted.py',1094)],tests=['scripts/evaluation_smoke.py'],counts={'FAIL':0},gate_failures=3,
steps='على قاعدة PostgreSQL 16 جديدة داخل Compose: alembic upgrade head، ثم python scripts/backtest_smoke.py، ثم python scripts/research_smoke.py، ثم python scripts/evaluation_smoke.py. أعدت التسلسل دون أي بيانات إضافية من QA في atlas_qa_clean_smoke؛ وفشل أيضًا مرتين في قاعدة سيناريو restart.',
expected='يكمل فحص النشر الأصلي ويخرج 0 وفق docs/phase-5.md §16 وQA_HANDOFF؛ المرشح ومفتاح مقارنته ينتميان إلى أدلة البحث نفسها.',
actual='سكربتا Phase 3/4 يخرجان 0، ثم evaluation_smoke يخرج 1 بـ metrics_not_reproducible عند record_decision. تمرير comparability_key=key_of(runs[0]) يختار تجربة Phase 3 ذات specification_hash=None بدل مفتاح development الفعلي. التشخيص الرصدي أظهر اختلاف comparability_key وselection_hash فقط. رفض reconstruction صحيح؛ تكامل سكربت النشر لم يُحدّث. هذا فشل gate وليس ضمن 51 فشل pytest.',
fix='اجعل سكربت النشر يختار comparability_key من نفس aggregate/الأدلة المستخدمة للمرشح، مع الاحتفاظ بفحص reconstruction. أضف regression لتسلسل smoke الموثق على قاعدة نظيفة؛ لا تعطل المقارنة كي يمر السكربت.'))
fixes=[
('P5F-01','FAIL','الاختبارات السابقة PASS؛ التقارير تكتشف TEST المحذوف، لكن مسار القرار ما زال يُتجاوز: P5A-01.'),
('P5F-02','FAIL','تزوير 999 والاستشهادات العليا للتجارب/التقييمات القديمة يُرفض؛ بقيت نسبة مقاييس A إلى B وحقول مصدر أخرى غير موثوقة: P5A-02/04.'),
('P5F-03','FAIL','المعيار/العدد/hash والتاريخ المحرّفة وdevelopment في validation تُرفض؛ عضوية المرشح لا تشمل مطابقة أدلته: P5A-03.'),
('P5F-04','PASS للروابط الحالية','اختبارات NULL والحذف الفعلي لشمعة/collection run والسلسلة الخاصة بنتيجة أخرى نجحت، بما فيها ranking-only؛ تفاصيل JSON للسلسلة غير متحققة في P5A-04.'),
('P5F-05','FAIL جزئي','مسار API يجتاز exactly-covered/absent-next-bar/rejected-at-end مع included=1/excluded=0؛ بقي خطأ الحد نفسه في فحص الاستبعاد عند الحفظ: P5A-05.'),
('P5F-06','PASS','UTC/+03:00 يعطيان نفس ranking.as_of وselection_hash والcanonical payload/report_hash في الاختبارات الأصلية؛ canonical_utc_text مستعمل في حقول الهوية المدعومة.'),
('P5F-07','PASS','تغيير as_of في ReportPayload/body قبل الحفظ يُرفض على المحركين؛ الاختبارات الإضافية تؤكد reason=as_of_precedes_evidence وصفر صفوف.'),
('P5F-08','PASS','نسخة hypothesis v2 الموجودة لا تمر بدل v1 التي ترتبط بها specification؛ المقارنة الآن للزوج الكامل على المحركين.')]

def bug_text(b):
    return f"""### {b['id']} — {b['title']}

- الخطورة: **{b['severity']}**؛ مرتبط بـ{', '.join(b['related'])}. المواضع: {'، '.join(src(p,l) for p,l in b['files'])}.
- الإعادة: {b['steps']}
- المتوقع: {b['expected']}
- الفعلي: {b['actual']}
- الاختبار: {'، '.join('`'+n+'`' for n in b['tests'])}؛ **{b['counts']['FAIL']}** إخفاقات pytest عبر التنفيذ المحلي وDocker؛ إخفاقات gate إضافية: **{b.get('gate_failures',0)}**.
- المطلوب من Claude: {b['fix']}
"""
docker_gate_counts=dict(collections.Counter(c['status'] for c in docker['checks']))
table='\n'.join(f"| {s['suite']} | {s['PASS']} | {s['FAIL']} | {s['SKIP']} | {s['BLOCKED']} | {link(s['suite'],'JUnit')} |" for s in results['suites'])
fix_table='\n'.join(f'| {name} | {status} | {detail} |' for name,status,detail in fixes)
testfile=OUT/'test_phase5_reconstruction_boundary.py'
build=next(c for c in docker['checks'] if c['name']=='docker-build')
content=f"""# Atlas AI — Phase 5 Independent Acceptance Report

## 1. القرار التنفيذي

**النتيجة: FAIL — Phase 5 غير مقبولة رسميًا بعد.** نجحت المصفوفة السابقة كاملة (46 حالة) دون أي تعديل على SQLite وPostgreSQL، ونجحت داخل Docker أيضًا. لكن التدقيق المستقل الذي طلبه المستخدم لحد reconstruction كشف **5 مجموعات عيوب إلزامية في reconstruction، وعيب تكامل سادس في اختبار النشر**، موثقة أدناه. لذلك لا يُستنتج قبول المرحلة من نجاح أمثلة الجولة السابقة وحدها.

**العد الخام:** PASS **{totals['PASS']}**، FAIL **{totals['FAIL']}**، SKIP **{totals['SKIP']}**، BLOCKED **{totals['BLOCKED']}**. نُفذت **{totals['executed']}** حالة (PASS+FAIL)، والمجموع مع SKIP **{totals['selected']}**. منها **48** إخفاقًا يتعلق بعيوب Phase 5 الحالية، و**3** إخفاقات تشخيصية تاريخية غير مانعة احتُفظ بها FAIL في الأرقام الخام. هذه أعداد تنفيذ حالات عبر منصات متعددة، وليست أسماء اختبارات فريدة.

نجح clean Docker build والتشغيل والصحة والترحيلات وrestart/persistence، لكن اختبار النشر evaluation_smoke فشل. PostgreSQL 16 متاح ومختبر؛ لا عائق بنية تحتية غير محسوم. **نجاح البنية لا يساوي نجاح قبول التطبيق**: الاختبارات الإضافية أعادت العيوب نفسها داخل الصورة. لم أعدّل تنفيذ Claude أو الاختبارات السابقة، ولم أدفع أو أدمج، ولم أبدأ Phase 6.

## 2. النسخة المختبرة والمصدر

| البند | النتيجة المتحققة |
|---|---|
| Tested HEAD | `{HEAD}` |
| Implementation SHA | `{IMPL}` |
| النسخة السابقة المرفوضة | `{PREV}` |
| الفرع | `fix/phase1-qa-remediation` |
| Scope contract | `852a7a8083f7a5ae709c189072214d1316003f83` |
| البداية | git status نظيف؛ {link('initial-git-status.txt','الدليل الأولي')} |
| 2914d66 → 09ecff7 | **وثائق فقط**: سطران يسجلان SHA في docs/QA_HANDOFF.md؛ {link('later-commit.diff','الفرق الكامل')} |
| app/tests/migrations/scripts/dependencies/Docker/runtime بين SHA التنفيذ وHEAD | لا تغييرات؛ ليست نسخة تنفيذ مختلفة |

المصدر اختُبر من snapshot مستقل أنشئ بـ`git -c core.autocrlf=false archive` لـHEAD المحدد. تم التحقق من SHA256 لـ146 ملفًا تشمل app/tests/scripts/migrations ضمن app/Dockerfile/Compose/lock/runtime. تطابق 79 ملف runtime/build المنسوخة إلى صورة البناء وصورة Compose مع snapshot تحقق فعليًا؛ {link('source-manifest.json','source manifest')}، {link('image-source-verification.json','هوية الصور')}، {link('final-verification.json','الفحص النهائي')}.

قُرئت الوثائق الحالية والتقرير السابق وtrusted.py قبل الاعتماد على النتائج. المعالجة من 4773e03 إلى 2914d66 غيّرت 9 ملفات app ووثيقتين؛ لا تغيير اختبارات أو migrations أو dependencies. أُضيف canonical_utc_text في app/backtest/config.py، ولذلك لا نقول إن app/backtest كله لم يتغير. الأقسام التعاقدية السابقة في phase-5.md بقيت كما هي وأُضيف §22. الأدلة {link('implementation.diff','الفرق')} و{link('changed-files.txt','الملفات')}.

كل **27 ملف QA سابق** يطابق manifest الجولة السابقة بايتًا ببايت، ومنها trusted-edge SHA256=`cd151d66f711f1816d17a3c8728edb11430557dbf46bfffa7623d7925da88c05`. عولج اختلاف CRLF/LF في نسخة checkout دون تغيير أي توقع. الوثائق تشير إلى التباس سلامة بعض سجلات الجولة السابقة؛ لم نعتمد تلك السجلات دليل نجاح حاليًا، بل شُغّلت الاختبارات من جديد في مجلد أدلة منفصل. {link('original-tests-verification.json','مطابقة الاختبارات')}، {link('helper-source-audit.json','مطابقة أصل runners')}، {link('line-ending-verification.json','EOL')}.

## 3. الاختبارات والأعداد الفعلية

| المجموعة | النتيجة |
|---|---|
| كامل المشروع الافتراضي | 1240 PASS، exit=0؛ 114 deselected شُغّلت منفصلة |
| PostgreSQL integration | 107 PASS، exit=0، بما فيها اختبار restart المفعّل |
| Network مع ATLAS_ALLOW_NETWORK_TESTS=1 | 7 PASS، 0 FAIL/SKIP/BLOCKED، exit=0 |
| مصفوفتا Phase 5 الأصليتان | محليًا 208 PASS +4 SKIP؛ وفي Docker 208 PASS +4 SKIP |
| trusted-edge السابقة P5F-01…08 | محليًا 46 PASS؛ وفي Docker 46 PASS؛ صفر FAIL/SKIP |
| فحوص reconstruction الإضافية | محليًا 14 PASS /24 FAIL؛ وفي Docker 14 PASS /24 FAIL؛ صفر SKIP |
| Phase 5 developer suites داخل الصورة | 115 PASS، exit=0 |
| Ruff / pip check محليًا | PASS، exit=0 لكل منهما |

المصفوفة الإضافية {link(testfile.name,testfile.name)} منفصلة عن الاختبارات القديمة. اختبارات حقول التقرير فيها تقبل **الرفض أو إعادة البناء الصحيحة**، ثم تتحقق بعد commit وSession جديدة من payload/hash؛ لا تفترض أن نوع استثناء بعينه هو الإصلاح الوحيد. حالات الرفض الإضافية الناجحة تتحقق من صفر صفوف report/decision، وحذف المصادر بعد بناء provenance اختُبر على المحركين. لم تُخفّف اختبارات قائمة.

الجدول الخام الكامل، مع فصل تكرار المنصة:

| ملف النتائج | PASS | FAIL | SKIP | BLOCKED | الدليل |
|---|---:|---:|---:|---:|---|
{table}

الـ13 SKIP هي فروع SQLite لفحوص PostgreSQL: concurrency/SQL triggers من المراحل السابقة (5)، و4 فروع Phase 5 محليًا و4 داخل Docker. نُفذت نظائر PostgreSQL فعلًا. لا تُحسب deselected أو SKIP كنجاح. أوامر البنية وتجهيز fixtures ليست حالات pytest وتظهر منفصلة بأكواد خروجها. عدّ سجلات بوابات Docker عبر المحاولتين: {docker_gate_counts}؛ يشمل تكرار الإعداد، وهو ليس عدد حالات pytest أو عدد عيوب مستقلًا. المصدر القابل للقراءة الآلية: {link('test-results.json','كل حالة')} و{link('command-index.json','كل أمر/exit')}.

## 4. نتائج P5F-01 إلى P5F-08

| الهدف | النتيجة | التفسير |
|---|---|---|
{fix_table}

اختبارات P5-01…P5-11 الأصلية جميعها **PASS في أمثلتها الأصلية المنفذة**: Decimal الدقيق وسياقات 6/9/28/60 والتعادلات، comparability الاختيارية وترتيب المدخلات، exclusion accounting، float rejection، validation-only، المراجع، hashing وrestart. أي عيب باقٍ مرتبط بها أعيد فتحه فقط باختبار إضافي محدد أدناه، لا بتخمين أو شرط إطلاق جديد.

## 5. العيوب الإلزامية المتبقية

كل الإعادات على بيانات اصطناعية وقواعد قابلة للإتلاف تخص المراجعة. {link('reconstruction_database/reconstruction-boundary.log','السجل المحلي')}، {link('docker-reconstruction-boundary.log','السجل داخل Docker')}، {link('failed-tests.json','assertions/tracebacks')}. كل واحدة من الحالات الـ24 الفاشلة محليًا أعيدت بالفشل نفسه داخل Docker.

{''.join(bug_text(b) for b in bugs)}

دليل P5A-06: {link('docker_followup/docker-clean-evaluation-smoke.log','التسلسل الموثق على قاعدة جديدة')} و{link('docker_followup/docker-evaluation-diagnostic.log','الفروق الرصدية')}. أداة التشخيص تغلف rebuild_ranking لتطبع الفرق ثم تعيد مخرجاته كما هي؛ لم تغيّر المصدر أو نتيجة الدالة. ثلاث محاولات للسكربت الأصلي فشلت، إضافة إلى محاولة تشخيص رابعة؛ تُحصى في command gates منفصلة عن pytest.
أثر هذه العيوب هو سلامة سجل البحث والاختيار ومصدر الأرقام، وفق §§5،8–12،16،22 من العقد ومهام هذه المراجعة. لا ندّعي وجود endpoint كتابة عام يُمكّن مستخدم إنترنت من ذلك؛ الإعادات تستخدم خدمات Python المدعومة. النظام ما زال simulation-only، ولا تختلط أخطاء البحث بإمكانية تنفيذ صفقة مالية حقيقية.

## 6. نتيجة تدقيق architecture

يوجد مسارا كتابة إنتاجيان للجدولين: {src('app/evaluation/report.py',489)} و{src('app/evaluation/selection.py',786)}. الأول يستدعي reconstruct_report والثاني reconstruct_decision قبل add/flush. لا يوجد مسار ثالث مدعوم اكتُشف يتجاوز استدعاء reconstruction بالكامل. الخلل **داخل تغطية هذين الاستدعاءين**، لا في غيابهما.

المعالجة أصلحت حالات مهمة: إعادة ranking بدل تصديق criterion/count/hash، اكتشاف العلاقة العكسية في التقارير، المقارنة الدقيقة لنسخة hypothesis، إعادة فحص as_of، وحل الروابط الحالية للprovenance. لكن الادعاء «persisted rows are authoritative في كامل المخرجات» لا يزال أوسع من التنفيذ: مسار القرار لا يوسع الأدلة بالعلاقات العكسية، ملكية metrics للمرشح لا تُفحص في report ranking، العضوية تقارن hash فقط، وبعض حقول التقرير تُنقل من body دون اشتقاق أو مقارنة. العيوب الخمسة دليل تنفيذي على تلك الفجوات.

## 7. الأوامر والبنية التحتية

البيئة: Windows، Python 3.11.9 محليًا؛ PostgreSQL 16.10 مستقل على loopback؛ Python 3.12.14 في الصورة. إصدار PostgreSQL للحاوية مسجل في {link('image-postgres-version.log','version الفعلي')}. كل cluster وdatabase وCompose project أنشئ لهذه المراجعة بمنافذ منفصلة، لا قاعدة مستخدم أو production.

استُعمل Python `.venv/Scripts/python.exe` لتشغيل runners تحت reports/evidence/phase5_acceptance؛ `run_regressions.py` يشغل مجموعتين كحد أقصى لتخفيف ضغط الذاكرة. أُجّل Docker حتى انتهاء run_local كي لا يقرأ اختبار إعدادات .env المؤقت للحاوية. لم تُستعمل نتائج المطور بدل التنفيذ.

إعادة التشغيل الآمنة من جذر المستودع:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5_acceptance/run_regressions.py
.venv/Scripts/python.exe reports/evidence/phase5_acceptance/run_reconstruction.py
.venv/Scripts/python.exe reports/evidence/phase5_acceptance/run_docker_acceptance.py
```

هذه تنشئ قواعد QA خاصة بها. exit=0 للغلاف يعني أنه أكمل جمع الأدلة والتنظيف؛ **pytest exit=1 لا يتحول إلى PASS**. الأوامر الداخلية وأكوادها الحقيقية محفوظة في command-index.json. أمثلة الأوامر الفعلية، cwd هو reports/phase5_acceptance_snapshot:

```text
python -m pytest --junitxml=../evidence/phase5_acceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase5_acceptance/coverage.json
python -m pytest ../evidence/phase5_acceptance/test_phase5_trusted_edges.py -c pyproject.toml --junitxml=../evidence/phase5_acceptance/trusted-edges.xml
python -m pytest ../evidence/phase5_acceptance/test_phase5_reconstruction_boundary.py -c pyproject.toml --junitxml=../evidence/phase5_acceptance/reconstruction-boundary.xml
python -m ruff check .
python -m pip check
python -m pytest -m network -rs --junitxml=../evidence/phase5_acceptance/network.xml
```

كل ما سبق exit=0 باستثناء المصفوفة الإضافية exit=1 (24 failures). network نُفّذ بمتغير `ATLAS_ALLOW_NETWORK_TESTS=1` وواجهات عامة read-only بلا credentials أو معاملات؛ نتيجته منفصلة عن صحة Phase 5. التغطية في تشغيل المشروع 92%، وهي وصف للقياس لا دليل كفاية حد الثقة.

**PostgreSQL:** نجحت migration chain والتكامل، FKs/composite references/RESTRICT وappend-only triggers وrollback. الأوامر التالية exit=0 على قواعد مستقلة:

```text
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

اختبار ترقية Phase 5 أثبت بقاء بيانات Phases 1–4 ذات الجداول الموجودة عبر الترقية والتراجع إلى revision Phase 4. فشل migration المحقون عمدًا أرجع exit=1 المتوقع وأثبت الذرية ثم نجحت إعادة الترقية؛ هذا فحص سلبي ناجح لا عيب. downgrade base اقتصر على قواعد اختبار قابلة للإتلاف. نجحت إعادة اشتقاق payload/identity من السجلات بعد Session جديدة وعملية Python جديدة وrestart حقيقي. أدلة {link('phase5_restart_database/phase5-migration-survival.log','migration survival/atomicity')}، {link('phase5_restart_database/phase5-reconstruct-after-restart.log','PG reconstruction after restart')}، {link('phase5-sqlite-fresh-process.log','SQLite fresh process')}، {link('phase5-sqlite-http.log','HTTP/TCP')}.

**Docker:** الصورة `{docker['image']}` من HEAD الدقيق بُنيت فعلًا دون cache (exit=0، {build['duration_seconds']} ثانية):

```text
docker build --no-cache --progress=plain -t {docker['image']} .
docker run --rm {docker['image']} pip check
docker compose --project-name {docker['project']} --file <exact-snapshot/docker-compose.yml> up -d --build --wait --wait-timeout 180
```

نجح lock consistency/Linux markers، non-root atlas، صحة PostgreSQL/API، migration up/check/down/up، Phase 2 collector وsigned zero، Phase 3 deterministic replay، Phase 4 lifecycle/trust، والمصفوفة القديمة P5F داخل الصورة التي لم يكملها المطور. أُكملت فحوص HTTP/TCP ثم restart/persistence وإعادة البناء، وفحص غياب credentials الاصطناعية في logs/health/info. نُسخت tests/helpers إلى الحاوية كتجهيز QA فقط.

اختبارات Docker للانحدار السابق: 617 PASS و1 FAIL تشخيصي؛ Phase 5 القديمة 208 PASS +4 SKIP؛ trusted-edge القديمة 46 PASS؛ developer Phase 5 عددها 115 PASS؛ الجديدة 14 PASS/24 FAIL. لذلك **البناء والتشغيل PASS، وقبول التطبيق داخل Docker FAIL**. أدلة {link('docker-build.log','clean build')}، {link('docker-acceptance.json','gates/exit codes')}، {link('docker-phase5-http.log','TCP الحاوية')}، {link('docker_followup/docker-phase5-restart-reconstruction.log','restart reconstruction')}.

المحاولة الأولى توقفت عند evaluation_smoke وسجلها محفوظ دون استبدال في {link('docker-first-attempt.json','المحاولة الأولى')}. أُنشئ مشروع Compose جديد بقاعدة وحجم جديدين، وأُعيد استخدام صورة --no-cache نفسها المثبتة بالhash؛ لم تُعَد مصفوفات pytest المكتملة ولم يُخفَ فشل smoke. {link('docker_followup/docker-acceptance.json','المتابعة')} أكملت restart/persistence، وأعادت إثبات فشل smoke على قاعدة أخرى نظيفة. نتيجة Docker الموحّدة تحفظ الأمر والمشروع ومسار السجل لكل محاولة.

جميع clusters الخاصة بالاختبار أُوقفت، ومشروع Compose الخاص بالمراجعة وحاوياته وvolumes أُزيلت، و.env المؤقت أُزيل؛ {link('final-verification.json','التحقق النهائي')} يثبت النظافة ومطابقة المصدر والاختبارات. الأدلة محفوظة، ولم تُعدّل موارد قواعد المستخدم.

## 8. الانحدار السابق والأمن والتشخيصات

نجحت اختبارات Phase 1 logging/redaction وHTTP، وPhase 2 data quality/ExactDecimal/signed zero/concurrency، وPhase 3 deterministic backtesting/look-ahead/SignedExactDecimal، وPhase 4 hypothesis/specification trust/TEST lifecycle/append-only. الاستثناءات الخام التاريخية الثلاثة فقط أدناه؛ لم تُحذف أو تُعدّل اختباراتها.

1. `test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]`، محليًا وDocker: يتوقع StatementError ويرجع TypeError من JSON يحتوي Decimal غير صالح للعقد. المسارات repository/service/strategy لم تتغير من النسخة السابقة، وAST كود config القديم مطابق بعد إزالة إضافة canonical_utc_text واستيراد datetime الجديدين. نتيجة قديمة مماثلة، وليست فشل إصلاح Phase 5. {link('historical-diagnostic-attribution.json','التحقق من النسبة للقديم')}.
2. `test_no_order_routes`: يتوقع ثلاث routes حرفيًا، بينما العقد يضيف تسعة GET. اختبارات read-only ورفض mutation مستقلة نجحت، لذلك لا يُوصف هذا بأنه trading-surface failure. يبقى FAIL في العد الخام.

فحص الواجهة العامة للexchange على المضيف وفي الصورة أثبت عدم إتاحة order/cancel/withdraw/transfer/balance/positions وعدم وجود credentials، مع dry_run_only=true وlive_trading_supported=false. لا دليل تسريب للبيانات الاصطناعية في الأسطح المختبرة؛ {link('security-static-runtime.log','فحص المضيف')}، {link('docker-security.log','فحص الصورة')}، {link('docker_followup/docker-zero-final-logs.log','السجلات النهائية')}. لا نُحوّل ذلك إلى ادعاء أن مكتبة ccxt الداخلية sandbox؛ المراجعة تخص الواجهة المدعومة.

## 9. القيود والإجراءات المطلوبة وقرار الإصدار

- الاختبارات ببيانات اصطناعية حتمية صغيرة؛ ليست ضمان ربح أو قياس أداء إنتاجي أو تدقيقًا شاملًا لكل نص حر ممكن.
- القيود المعلنة بقيت خارج بوابة جديدة: no authentication للواجهات المحلية، lock بلا hashes، naive datetime يُقرأ UTC، payload قديم للترتيب في تقرير يُرفض إذا تغيّر ledger، ولا persistence لترتيب لا يملك أي aggregate يمكن إثباته.
- لم يُشغّل GitHub Actions في هذا الطلب ولم ندّع CI PASS. الأدلة تنفيذ محلي وDocker فعلي.
- **لم تُرسل Telegram** ولم يُنشّط delivery/scheduler؛ Phase 6 لم تبدأ.

على Claude إكمال حدود reconstruction الخمسة أعلاه: توسيع أدلة القرار بالعلاقات العكسية، ربط metric ownership بالمرشح، اختيار العنصر المعاد بناؤه فعلًا، اشتقاق كل حقول المصدر في التقرير، وإزالة +timeframe من _require_unusable. وأصلح اختيار مفتاح المقارنة في اختبار النشر دون إضعاف reconstruction. ثم أعد جميع الاختبارات السابقة والجديدة دون إضعافها وعلى المحركين وDocker.

**القرار النهائي: FAIL.** أُنجزت بوابات البنية التي كانت غير مكتملة، وأُثبتت إصلاحات الحالات السابقة، لكن خمس فجوات تعاقدية بقيت قابلة للإعادة عند حد الحفظ، وفشل اختبار النشر الموثق أيضًا. لا أوصي بالقبول الرسمي أو بدء Phase 6 قبل تصحيحها ومراجعتها مستقلًا. لم أغيّر التنفيذ أو أدمج الفرع.
"""
path=ROOT/'reports/QA_REPORT_PHASE5_ACCEPTED.md';path.write_text(content,encoding='utf-8')
machine={'status':'FAIL','head':HEAD,'implementation':IMPL,'version':version,'counts':totals,'counting_policy':results['counting_policy'],'mandatory_failure_executions':48,'historical_diagnostic_failure_executions':3,'remaining_defect_groups':len(bugs),'pytest_defect_groups':5,'deployment_smoke_failure_executions':3,'diagnostic_smoke_failure_executions':1,'fixes':[{'id':i,'status':s.split()[0],'qualification':s,'detail':d} for i,s,d in fixes],'defects':bugs,'suites':results['suites'],'cases':results['cases'],'commands':commands,'infrastructure':{'postgresql16_available':True,'migrations_restart':'PASS','docker_clean_build':'PASS','docker_health_restart':'PASS','docker_application_acceptance':'FAIL','documented_deployment_smoke':'FAIL','network':suites['network.xml']},'implementation_modified':False,'previous_tests_modified':False,'merged_or_pushed':False,'notification_sent':False,'created_at':datetime.datetime.now(datetime.timezone.utc).isoformat()}
json_path=path.with_suffix('.json');json_path.write_text(json.dumps(machine,indent=2,ensure_ascii=False),encoding='utf-8')
(OUT/'report-sha256.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (path,json_path)},indent=2))
print(json.dumps({'report':str(path),'status':'FAIL','counts':totals,'remaining_defects':len(bugs)}))
