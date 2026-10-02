"""Generate the current Arabic acceptance report from independently captured evidence."""
from pathlib import Path
import collections,datetime,hashlib,json,subprocess
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[2]
HEAD='37b740d01abdcaf0a1e53d19fd108d2648ee0148';IMPL='a552a55d05301cbe2d2318b1f88b0989655339c1';PREVIOUS='09ecff79d59593b3c68d940c68ed55ae5772bb82'
def read(name):return json.loads((OUT/name).read_text(encoding='utf-8'))
def link(name,title=None):return f'[{title or name}](<{(OUT/name).as_posix()}>)'
def src(path,line):return f'[{path}:{line}](<{(ROOT/path).as_posix()}:{line}>)'
results=read('test-results.json');counts=results['totals'];suites={s['suite']:s for s in results['suites']}
version=read('version-verification.json');final=read('final-verification.json');docker=read('docker-acceptance.json')
assert final['status']=='PASS' and final['head']==HEAD and final['implementation']==IMPL
assert suites['project.xml']['PASS']==1240 and suites['postgres-executed.xml']['PASS']==108
assert suites['network.xml']['PASS']==7 and suites['network.xml']['FAIL']==0
for name,count in [('trusted-edges.xml',46),('reconstruction-boundary.xml',38),('phase5-independent.xml',174),('phase5-boundary.xml',34),('container-trusted-edges.xml',46),('container-reconstruction.xml',38),('container-phase5.xml',208)]:
    assert suites[name]['PASS']==count and suites[name]['FAIL']==0,(name,suites[name])
assert suites['soft-spots.xml']['FAIL']==40 and suites['typed-claims.xml']['FAIL']==8
assert suites['container-soft-spots.xml']['FAIL']==40 and suites['container-typed-claims.xml']['FAIL']==8
assert docker['reduced_phase5_acceptance']=='FAIL' and docker['own_stack_removed']
commands=[]
for path in [OUT/'local-commands.json',OUT/'sqlite-process.json',OUT/'docker-acceptance.json',OUT/'final-verification.json',*OUT.rglob('postgres-disposable.json')]:
    data=json.loads(path.read_text(encoding='utf-8'));entries=data if isinstance(data,list) else data.get('commands',data.get('checks',[]))
    commands.extend({'manifest':path.relative_to(OUT).as_posix(),**c} for c in entries)
(OUT/'command-index.json').write_text(json.dumps(commands,indent=2,ensure_ascii=False),encoding='utf-8')
new_suites={'soft-spots.xml','typed-claims.xml','container-soft-spots.xml','container-typed-claims.xml'}
historical=[c for c in results['cases'] if c['status']=='FAIL' and c['suite'] not in new_suites]
assert all('raw_decimal_parameters' in c['name'] or c['name']=='test_no_order_routes' for c in historical)
assert len(historical) in (2,3)
unchanged=['app/backtest','app/strategies/base.py','app/collectors','app/observability.py','app/config']
assert all((ROOT/p).exists() for p in unchanged)
assert not subprocess.check_output(['git','diff','--name-only',PREVIOUS,HEAD,'--',*unchanged],cwd=ROOT).strip()
(OUT/'historical-diagnostic-attribution.json').write_text(json.dumps({'raw_failures':len(historical),'unchanged_paths_from_previous_tested_commit':unchanged,'cases':historical},indent=2),encoding='utf-8')

bugs=[
{'id':'P5B-01','severity':'High','title':'نافذة صلاحية يحددها المستدعي تخفي عيوب التجربة المستشهدة','tests':['test_suitability_window_cannot_flatter_the_same_persisted_experiment'],
'files':[('app/evaluation/trusted.py',1241),('app/evaluation/trusted.py',1274),('app/evaluation/trusted.py',1406)],
'basis':'القسم 11 من طلب المراجعة يوجب أن تحدد أدلة التجربة نافذة الصلاحية المقبولة؛ وعقد Phase 5 §§8،16،23.1 يربط أحكام الصلاحية بالأدلة.',
'repro':'ابنِ تجربة validation محفوظة لنافذة [06:00,12:00) وست شمعات. سجّل WARNING أو REJECTED عند 06:00، أو احذف شمعة 06:00 من قاعدة QA. تحقق أن الحكم الكامل IMPERFECT أو UNUSABLE. غيّر قسم suitability وحده إلى الحكم الحقيقي لنافذة [07:00,12:00) أو [07:00,13:00)، مع إبقاء aggregate/ranking وfilters والاستشهادات للتجربة الأصلية. استدع persist_report، ثم commit وSession جديدة.',
'expected':'رفض عدم تطابق نطاق الحكم مع أدلة التجربة، أو إعادة الحكم من النافذة المحفوظة الكاملة. يجب ألا يُحسن المستدعي صلاحية التجربة بتضييق أو إزاحة النافذة.',
'actual':'يُحفظ USABLE بلا استشهاد بمشكلة البيانات، وتبقى experiment/evaluation IDs الأصلية، ويجتاز verify_report. أعيدت الحالات الثلاث عبر نافذتين وشكلي التقرير aggregate/ranking-only على المحركين وداخل Docker.',
'impact':'الحكم صحيح للنافذة الأصغر، لكنه لا يصف التجربة الكاملة التي يبني عليها التقرير أرقامه. لم تُصطنع شمعات، ولم تُغيّر عوائد التجربة؛ الخلل في ربط نطاق حكم الصلاحية بأدلتها.',
'fix':'اربط كل حكم suitability بالتجربة/التقييم الذي يصفه، واشتق series و[start,end) من الصفوف. أبقِ الاستعلام المستقل عن نافذة حرة واضحًا ومنفصلًا عن الحكم على تجربة أخرى.'},
{'id':'P5B-02','severity':'High','title':'أدلة provenance لا تدخل في ميزانية TEST أو حد as_of','tests':['test_held_out_provenance_evidence_cannot_escape_report_budget','test_provenance_evidence_bounds_report_as_of'],
'files':[('app/evaluation/trusted.py',985),('app/evaluation/trusted.py',991),('app/evaluation/trusted.py',1004),('app/evaluation/trusted.py',1290),('app/evaluation/trusted.py',1407)],
'basis':'عقد Phase 5 §10 يرفض تقريرًا يعتمد على TEST عند استنفاد الميزانية؛ §§11 و22 وطلب تدقيق جميع الأقسام يوجبان حصر الزمن والأدوار من كل الأدلة المحفوظة.',
'repro':'أنشئ تقييم TEST مؤهلًا محفوظًا، واستنفد budget=0/1/3. حلّ provenance كاملًا لتقييم validation وتقييم TEST؛ السلسلة تحمل split_role=test وverdict وperiod_end. أنشئ تقريرًا بvalidation aggregate وهذه السلاسل، ثم تقرير provenance-only، ومرر uses_test_evidence=False. اختبر أيضًا ميزانية 100 وas_of=12:00 مع تضمين TEST المنتهي عند 18:00. احفظ ثم اقرأ في Session جديدة.',
'expected':'رفض test_budget_exceeded قبل INSERT في حالات الميزانية؛ ورفض as_of_precedes_evidence في الحالة الزمنية، وصفر صفوف جديدة.',
'actual':'تُحفظ تقارير تحتوي تفاصيل تقييم TEST ونتيجته رغم استنفاد الميزانية. كما يُحفظ تقرير مؤرخ 12:00 يتضمن نتيجة تنتهي 18:00. verify_report=True؛ الاستشهادات العليا لا تشمل IDs الموجودة في سلسلة TEST. اكتشاف العلاقات يجمع aggregates وranking فقط، بينما إعادة حل provenance لا تُضيف مصادرها إلى roles/hashes/latest_evidence_at.',
'impact':'تجاوز مؤكد لسياسة ميزانية الأدلة ولصدق التاريخ المسجل، حتى مع وجود سجل TEST الحقيقي. ليس ادعاء أن مجرد قراءة endpoint provenance يجب أن تزيد عدادًا؛ الإعادة تخص كتابة تقرير يعتمد على النتيجة.',
'fix':'أدخل مصادر كل سلسلة provenance المحلولة في TrustedEvidence قبل التحقق من الميزانية والزمن، ووسّع العلاقات العكسية من التجارب. وحّد الاستشهادات مع المصادر الفعلية، ثم تحقق من عدم كتابة أي صف عند الرفض.'},
{'id':'P5B-03','severity':'Medium','title':'المساواة بين قواميس Python تسمح بتغيير أنواع العدادات في JSON','tests':['test_reconstruction_preserves_exact_json_types_not_python_loose_equality'],
'files':[('app/evaluation/trusted.py',424),('app/evaluation/trusted.py',975),('app/evaluation/report.py',417)],
'basis':'عقد Phase 5 §§11 و23.1 يطلب payload canonical مطابقًا للأدلة وإعادة تجميع هيئة التقرير، لا مجرد hash صحيح فوق claim مختلف.',
'repro':'ابنِ تقريرًا حقيقيًا ثم بدّل candidate_count أو included_count من 1 إلى True، أو excluded_count من 0 إلى False؛ واختبر candidates_compared= True في تقرير ranking. assert أن القاموسين متساويان في Python وأن canonical_json مختلف. احفظ واقرأ من Session جديدة.',
'expected':'رفض نوع الحقل غير المطابق، أو تخزين العدد الصحيح المعاد بناؤه فقط.',
'actual':'تُحفظ true/false بدل 1/0، ويتغير canonical JSON والhash عن التقرير المشتق الصحيح بينما verify_report=True. السبب أن True==1 وFalse==0 تجعل مقارنات dict تتجاوز اختلاف النوع. نجح اختبار التحكم للقرار: rebinding يكتب int الصحيح فيه.',
'impact':'خلل مؤكد في نوع العدادات والحتمية وصحة عقد JSON؛ لا ندّعي تغيير مقدار العائد أو ترتيب المرشحين بهذه الحالة.',
'fix':'اكتب الهيئة المعاد بناؤها أو قارن canonical JSON/بنية صارمة الأنواع بعد التحقق من الحقول. لا تكتفِ بمساواة dict حين يجب التمييز بين bool وint.'}]
for bug in bugs:
    matching=[c for c in results['cases'] if c['suite'] in new_suites and c['name'].split('[')[0] in bug['tests']]
    bug['counts']=dict(collections.Counter(c['status'] for c in matching))
assert sum(b['counts'].get('FAIL',0) for b in bugs)==96
fixes=[
('P5A-01','PASS','كل حالات حذف evaluation handle وإخفاء TEST في development اجتازت budgets=0/1/3 مع رفض قبل كتابة القرار وصفر صفوف.'),
('P5A-02','PASS','تُرفض نسبة مقاييس الاستراتيجية A إلى specification B الحقيقية؛ ملكية evidence مفحوصة قبل الحفظ.'),
('P5A-03','PASS','المرشح بنفس hash وبلا validation يُرفض؛ يُختار المرشح المعاد بناؤه وتُكتب أدلته، لا بيانات transport المعدّلة.'),
('P5A-04','PASS للحالات السابقة','الحقول الستة المعدلة في المصفوفة الأصلية تُرفض. هذا لا يغلق فجوات النطاق، واكتشاف مصادر provenance، وأنواع JSON الجديدة P5B-01…03.'),
('P5A-05','PASS','API وفحص الاستبعاد يستخدمان [start,end) دون إضافة timeframe؛ اختبارات غياب الشمعة التالية/issue عند end اجتازت.'),
('P5A-06','PASS','تسلسل backtest_smoke → research_smoke → evaluation_smoke خرج 0 على قاعدة PostgreSQL جديدة، داخل التكامل وعلى Docker؛ الإصلاح اشتق key من validation أو aggregate نفسه.')]
full=docker.get('full_historical_docker','BLOCKED');blocked_required=1 if full=='BLOCKED' else 0
full_detail='BLOCKED بسبب حد الذاكرة الفعلي؛ لم تُحسب أي حالة غير منفذة PASS.' if full=='BLOCKED' else 'اكتملت المجموعة التاريخية: 617 PASS و1 FAIL تشخيصي قديم، لا عيب منتج جديد فيها.'
def bug_text(b):
    return f"""### {b['id']} — {b['title']}

- الخطورة: **{b['severity']}**. المواضع: {'، '.join(src(p,l) for p,l in b['files'])}.
- الأساس: {b['basis']}
- الإعادة: {b['repro']}
- المتوقع: {b['expected']}
- الفعلي: {b['actual']}
- الأثر المحدد: {b['impact']}
- الاختبارات: {', '.join('`'+t+'`' for t in b['tests'])}؛ **{b['counts']['FAIL']} FAIL** عبر المحركين والتنفيذين المحلي والحاوية.
- المطلوب من Claude: {b['fix']}

"""
table='\n'.join(f"| {s['suite']} | {s['PASS']} | {s['FAIL']} | {s['SKIP']} | {link(s['suite'],'JUnit')} |" for s in results['suites'])
fix_table='\n'.join(f'| {i} | {s} | {d} |' for i,s,d in fixes)
build=next(c for c in docker['checks'] if c['name']=='docker-build')
content=f"""# Atlas AI — Phase 5 Independent Acceptance Report

## 1. النتيجة التنفيذية

**FAIL — لا أوصي بالقبول الرسمي لـPhase 5.** اجتازت إصلاحات P5A-01…P5A-06 حالاتها الأصلية دون تعديل الاختبارات. لكن التدقيق المطلوب لنطاق الصلاحية وحدود المصادر أثبت **ثلاثة عيوب حالية**: تحسين الحكم بتضييق نافذة التجربة، عدم احتساب أدلة provenance في TEST/as_of، وقبول أنواع JSON مخالفة للعدادات المشتقة.

**pytest:** PASS **{counts['PASS']}**، FAIL **{counts['FAIL']}**، SKIP **{counts['SKIP']}**، BLOCKED **{counts['BLOCKED']}**؛ المنفذ **{counts['executed']}**، والمجموع مع SKIP **{counts['selected']}**. هذه أعداد تنفيذ حالات عبر منصات متعددة، وليست أسماء اختبارات فريدة. منها **96** إخفاقًا للعيوب الحالية و**{len(historical)}** إخفاقات تاريخية غير مانعة. أوامر البنية ليست حالات pytest؛ **عدد بوابات التحقق الإلزامية المتبقية BLOCKED: {blocked_required}**، وتفصيلها أدناه. لا يُفسّر صفر BLOCKED في ملفات JUnit على أنه اكتمال كل بوابات Docker.

Reduced Phase 5 Docker: **FAIL بسبب العيوب نفسها**؛ جميع المصفوفات السابقة وتسلسل النشر وrestart نجحت. Full historical Docker: **{full}**. {full_detail} العطل المثبت في التطبيق يجعل القرار FAIL بصرف النظر عن عائق الموارد.

## 2. النسخة وهوية المصدر

| البند | النتيجة |
|---|---|
| Tested HEAD | `{HEAD}` |
| Implementation SHA | `{IMPL}` |
| النسخة السابقة المختبرة | `{PREVIOUS}` |
| الفرع | `fix/phase1-qa-remediation` |
| شجرة العمل قبل التجارب | نظيفة؛ {link('initial-git-status.txt','السجل الأصلي')} |
| implementation → HEAD | 37 ملفًا تحت docs وreports/evidence فقط، ومنها مساعد QA باسم run_reduced_docker.py؛ لا اختلاف runtime/application |
| app/tests/scripts/migrations/pyproject/lock/Dockerfile/Compose | لا اختلاف بعد implementation؛ شمل الفحص إعدادات runtime وCI أيضًا |
| التغييرات الفعلية للإصلاح | trusted.py وreport.py وselection.py وevaluation_smoke.py واختبار integration جديد ووثيقتان |

قورنت النسخ عبر Git واختُبر snapshot مستقل صادر من `git -c core.autocrlf=false archive` للـHEAD المحدد. الـ**147** ملفًا الملتقط تشمل التنفيذ والاختبارات والإعدادات؛ هوية **79** ملف runtime/build داخل الصور تحققت بالـSHA256. الأدلة: {link('version-verification.json','النسخة')}، {link('later-changed-files.txt','الملفات اللاحقة')}، {link('later-runtime-diff.log','diff التنفيذ اللاحق')}، {link('implementation.diff','فرق الإصلاح')}، {link('image-source-verification.json','هوية الصور')}.

قُرئ العقد والتسليم والتقرير السابق ووثائق §23. حفظت نسخة التقرير السابق قبل استبدال المسار المطلوب: {link('previous-accepted-report.md','التقرير السابق')}. كل **28 ملف QA سابق** أُعيد بلا تغيير ويطابق ختم الجولة السابقة، ومنها reconstruction-boundary SHA256=`e06507df1cd4d7c2f5456b75caeff24b70c2590fe791b9a0c1bb6e348f7a62c3`؛ عولج اختلاف CRLF/LF عند التحقق فقط. {link('original-tests-verification.json','مطابقة الملفات')}.

## 3. الاختبارات والأعداد

| المجموعة | النتيجة الفعلية |
|---|---|
| كامل المشروع الافتراضي | 1240 PASS، exit=0؛ 115 deselected نُفذت منفصلة |
| PostgreSQL integration | 108 PASS، exit=0، منها restart وتكامل سكربتات النشر الجديد |
| الشبكة العامة المنفصلة | 7 PASS، صفر FAIL/SKIP، ATLAS_ALLOW_NETWORK_TESTS=1 |
| Phase 5 الأصليتان | محليًا 208 PASS +4 SKIP؛ Docker 208 PASS +4 SKIP |
| trusted-edge السابقة | 46 PASS محليًا و46 PASS داخل Docker |
| reconstruction-boundary السابقة | 38 PASS محليًا و38 PASS داخل Docker |
| soft spots الجديدة | 20 PASS /40 FAIL محليًا، والمثل داخل Docker |
| أنواع JSON | 2 PASS /8 FAIL محليًا، والمثل داخل Docker |
| Phase 5 project داخل Docker | 115 PASS |
| Ruff / pip check | exit=0 محليًا؛ pip check داخل الصورة exit=0 |

الاختبارات الإضافية منفصلة: {link('test_phase5_soft_spots.py','soft spots')} و{link('test_phase5_typed_claims.py','أنواع JSON')}. تقبل اختبارات التقرير الرفض أو تخزين القيم المعاد بناؤها الصحيحة، وتقرأ النتائج بعد commit وSession جديدة. توجد ضوابط ناجحة لحكم النافذة الكامل والmetadata والميزانية وإعادة بناء القرار؛ لم تُغيّر توقعات الاختبارات القديمة.

| نتائج JUnit | PASS | FAIL | SKIP | الدليل |
|---|---:|---:|---:|---|
{table}

الـ13 SKIP لفروع SQLite لاختبارات خاصة بـPostgreSQL (SQL triggers/concurrency)؛ نظائر PostgreSQL نُفذت. لا يحسب deselected أو التجهيز أو محاولة Docker المنقطعة كنجاح. العد الخام الكامل: {link('test-results.json','كل حالة')} و{link('failed-tests.json','الفشل وأدلته')}؛ الأوامر وأكوادها: {link('command-index.json','فهرس الأوامر')}.

## 4. إصلاحات P5A-01 إلى P5A-06

| العيب السابق | النتيجة | الدليل |
|---|---|---|
{fix_table}

P5-01…P5-11 وP5F-01…P5F-08 نجحت في صيغ اختباراتها السابقة: الدقة العشرية، comparability والنسخ الاختيارية، exclusion accounting، رفض float، validation-only، prechecks، حتمية UTC وhash، provenance الحالي، النسخ المركبة وas_of. لا تعني هذه النتائج أن المسارات الجديدة الموثقة أدناه قد غُطيت بتلك الأمثلة؛ لم يُعد فتح عيب بمجرد التخمين.

## 5. العيوب الحالية القابلة للإعادة

{''.join(bug_text(b) for b in bugs)}
سجلات الإعادة المحلية: {link('soft_spots_database/soft-spots.log','soft spots')} و{link('typed_claims_database/typed-claims.log','JSON types')}. إعادة الحاوية: {link('docker_reduced_retry/docker-soft-spots.log','soft spots Docker')} و{link('docker_reduced_retry/docker-typed-claims.log','JSON Docker')}. الحالات الفاشلة الحالية نفسها تكررت على SQLite/PostgreSQL محليًا وداخل الحاوية؛ بياناتها اصطناعية.

## 6. تدقيق reconstruction والحقول التي يحددها المستدعي

مسارا الكتابة الإنتاجيان هما {src('app/evaluation/report.py',503)} و{src('app/evaluation/selection.py',791)}؛ يستدعيان reconstruct_report/reconstruct_decision قبل add/flush. لم يُكتشف مسار إنتاجي ثالث يكتب الجدولين دون استدعاء reconstruction. جرى حصر **37 حقلًا mapped** ومصدر كل منها في {link('trusted-boundary-audit.json','تدقيق جميع حقول الجدولين')}.

المعالجة الصحيحة: القرار يكتشف تقييمات التجارب بالعلاقات العكسية، يتحقق من ملكية الأدلة، يقارن المرشح بعنصر الترتيب ويعيد ربط المتغيرين بالمخرجات الموثوقة. التقرير يعيد تجميع الجسم، والأحكام والسلاسل يعاد قراءتها. ما بقي غير مكتمل: نطاق حكم suitability ما زال اختيار المستدعي، ومصادر السلاسل لا تصل إلى accumulator، ومساواة dict ليست مقارنة JSON صارمة.

| الحقل/المجموعة | النتيجة المحددة |
|---|---|
| top-level filters وversions.code_version | PASS كـmetadata خاملة: تغييرات تحمل قيمًا مضللة لـrole/count/ranking لم تغير metrics/ranking/suitability/provenance/citations أو قراءة ledger؛ قد تغير الوصف والhash فقط كما هو موثق |
| overrides الخاصة بأعمدة filters/code_version | بقيت metadata؛ لم تغير المصادر أو الحسابات في الاختبار |
| decision metadata | system/human وreason_note شبيه JSON لم يغيّر الأدلة أو criterion/selection_hash/count؛ القرار نفسه فعل caller-owned موثق، وليس مقياسًا مشتقًا |
| uses_test_evidence | التصريح الصريح يُحترم، وmetadata لا تعطل رفض TEST المكتشف؛ العيب P5B-02 في اكتشاف قسم مختلف |
| suitability window | FAIL: النافذة الأصغر أو المزاحة حسنت الحكم مع إبقاء أدلة التجربة؛ P5B-01 |
| provenance | تفاصيل السلسلة يعاد حلها، لكن مصادرها غائبة عن حساب الأدوار/الزمن؛ P5B-02 |
| payload/hash | hash يثبت اتساق الجسم المخزّن مع نفسه؛ لا يثبت توافقه مع المصدر أو أنواع الحقول؛ P5B-03 |

هذه النتائج تخص خدمات Python المدعومة وكتابة التقارير. لا تدّعي endpoint كتابة عامًا، أو تجارة حقيقية، أو تزويرًا في الأسعار الأصلية. الاستعلام المستقل عن صلاحية نافذة حرة يظل ميزة مشروعة؛ الخلل عندما تُستعمل نافذة مختلفة للحكم على نفس التجربة المستشهدة.

## 7. الأوامر وPostgreSQL

البيئة: Windows/Python 3.11.9، PostgreSQL 16.10 محليًا على loopback؛ نسخة الصورة PostgreSQL 16.15 وPython 3.12.14 متحققة في سجلات version. كل قواعد البيانات والـclusters أُنشئت لهذه المراجعة وحدها. لم تُستعمل قاعدة مستخدم أو production.

شُغلت أوامر الاختبارات من snapshot، وأوامر الإدارة من جذر المستودع. runners تضبط DATABASE_URL وATLAS_TEST_DATABASE_URL لقواعدها القابلة للإتلاف. أمثلة وأسماء التنفيذ الدقيقة محفوظة في command-index؛ الأوامر القابلة للإعادة:

```powershell
.venv/Scripts/python.exe reports/evidence/phase5_reacceptance/run_regressions.py
.venv/Scripts/python.exe reports/evidence/phase5_reacceptance/run_soft_spots.py
.venv/Scripts/python.exe reports/evidence/phase5_reacceptance/run_typed_claims.py
```

```text
python -m pytest --junitxml=../evidence/phase5_reacceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase5_reacceptance/coverage.json
python -m ruff check .
python -m pip check
python -m pytest -m network -rs --junitxml=../evidence/phase5_reacceptance/network.xml
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

المشروع وRuff وpip/network والترحيلات خرجت 0. soft-spots وtyped-claims خرجا 1 بسبب assertions الموثقة؛ exit=0 للـrunner يعني اكتمال الجمع والتنظيف ولا يحول pytest FAIL إلى PASS. يُفضّل نسخ أدوات QA إلى مجلد أدلة جديد قبل إعادة التنفيذ حتى تبقى الأدلة الحالية محفوظة.

PostgreSQL: نجحت 108 حالات integration، chain up/check/down/up، append-only وFK/RESTRICT وrollback والمراجع المركبة. أثبتت فحوص migration بقاء بيانات المراحل السابقة وذرية فشل migration المحقون عمدًا (exit=1 المتوقع ثم نجاح إعادة الترقية). نجحت إعادة تكوين payload/hash والقرار بعد Session وعملية جديدة وrestart فعلي. الأدلة: {link('postgres-executed.xml','integration')}، {link('phase5_restart_database/phase5-migration-survival.log','survival/atomicity')}، {link('phase5_restart_database/phase5-reconstruct-after-restart.log','restart')}، {link('phase5-sqlite-http.log','HTTP/TCP SQLite')}.

## 8. Docker والذاكرة

بُنيت الصورة `{docker['image']}` من snapshot الدقيق **بـ--no-cache**؛ exit=0 في {build['duration_seconds']} ثانية. نجحت pip check وlock consistency وLinux markers وnon-root atlas وCompose health والترحيلات. {link('docker-build.log','سجل البناء')} و{link('docker-first-attempt.json','المحاولة الأولى')}.

```text
docker build --no-cache --progress=plain -t {docker['image']} .
docker run --rm {docker['image']} pip check
docker compose --project-name {docker['project']} --file <exact-snapshot/docker-compose.yml> up -d --build --wait --wait-timeout 180
```

المحاولة الأولى توقفت عند docker-phase5-independent: **112.3 MiB** أقل ذاكرة حرة، وثلاث قراءات متتالية أقل من384 MiB، ثم حاجز QA أوقف حاوية API وحدها وخرج الأمر137. لا نصنف ذلك فشلًا في المنتج؛ لا JUnit مكتمل لتلك المحاولة، ولا نجاح مفترض من نقاط التقدم. لم نُعطّل أي آلية حماية للمضيف.

بعد اكتمال المضيف وتعافي الذاكرة أُنشئ مشروع Compose جديد واستُعملت الصورة التي بُنيت نظيفًا نفسها. فُصلت السجلات في {link('docker_reduced_retry/docker-acceptance.json','المحاولة المخففة')}. اجتازت المصفوفات السابقة، وتسلسل النشر على قاعدة جديدة (الأوامر الثلاثة exit=0)، وHTTP/TCP وrestart/reconstruction وغياب كلمة المرور الاصطناعية في logs/health/info. أعادت الاختبارات الجديدة **48 FAIL** داخل الحاوية، ولذلك reduced acceptance FAIL. {link('docker_reduced_retry/docker-clean-evaluation-smoke.log','evaluation smoke')}، {link('docker_reduced_retry/docker-phase5-restart-reconstruction.log','restart')}، {link('docker_reduced_retry/docker-final-logs.log','logs')}.

**Full historical Docker: {full}.** {full_detail} القرار المتعلق بتشغيلها اتخذ بعد فحوص Phase 5 من قياس الذاكرة الحالية، ومحفوظ في manifest؛ لم نستعمل نتائج المطور أو جولة سابقة بدل تشغيل حالي. نتائج Phase 1–4 الكاملة على المضيف موجودة، وفحوص collector/Phase 3 القصيرة في محاولة Docker الأولى ليست بديلًا عن المجموعة التاريخية الكاملة.

توضح {link('docker-orchestration-note.txt','سياسة التشغيل والذاكرة')} الترتيب والحدود؛ الفهرس الموحد يحفظ كل command/exit والمشروع ومسار السجل. جميع حاويات وأحجام Compose التابعة للمراجعة أزيلت، وجميع clusters أوقفت و.env المؤقت أزيل: {link('final-verification.json','الفحص النهائي')}.

## 9. الانحدار السابق والأمن والقيود

Phase 1–4: اجتازت ضوابط logging/redaction وHTTP، وmarket data/ExactDecimal/SignedExactDecimal وsigned zero، وdeterminism/look-ahead، وhypothesis/specification trust وTEST lifecycle وappend-only؛ التشخيصات التاريخية أدناه ظلت FAIL خامًا. التغطية العامة 92%، وهي وصف للقياس لا برهان على كفاية حد الثقة.

التشخيصات التاريخية الحالية عددها **{len(historical)}**:

- raw-Decimal في JSON: TypeError بدل StatementError المتوقعة في اختبار سابق؛ مسارات backtest والstrategy لم تتغير من النسخة السابقة، وليس عيب Phase 5 جديدًا.
- test_no_order_routes: افتراض قديم لثلاث routes فقط؛ الواجهات المضافة GET موثقة، وفحوص الواجهة read-only مستقلة. لا نعتبره إتاحة تداول.

التفصيل والنسبة للكود السابق: {link('historical-diagnostic-attribution.json','الأدلة التاريخية')}. النظام في الأسطح المختبرة simulation-only؛ الفحص المستقل لا يجد order/cancel/withdraw/transfer أو حقول اعتماد في facade العامة. اختبارات الشبكة السبعة عامة/read-only بلا credentials أو معاملات. {link('security-static-runtime.log','فحص الأمان')} و{link('network.log','الشبكة')}.

حدود التقرير: بيانات اصطناعية صغيرة؛ ليس اختبار أداء أو إثبات ربح. لا نضيف authentication أو human approval أو delivery أو scheduling كشروط جديدة. التقرير لا يوافق على Phase 6؛ لم نرسل Telegram أو نشغّل CI ولم ندّع نجاحهما. حالة المجموعة التاريخية الكاملة داخل Docker مذكورة صراحة ولا تُستبدل بنتائج المضيف.

## 10. الإجراءات المطلوبة وقرار الإصدار

على Claude معالجة P5B-01…03 بالخطوات المحددة، وإعادة الاختبارات القديمة والجديدة دون تغيير توقعاتها. يجب ربط نافذة الصلاحية بالأدلة، وإدخال مصادر provenance في جميع ضوابط الميزانية والزمن والاستشهادات، ومنع مساواة bool/int من تمرير اختلاف canonical JSON. بعد ذلك يلزم إكمال أي بوابة Docker ما زالت BLOCKED على مضيف بذاكرة كافية.

**القرار النهائي: FAIL.** إصلاح الأمثلة الستة السابقة مثبت، لكن حدود الثقة ما زالت تسمح بحفظ تقارير تخالف معايير Phase 5. لم يُعدل تنفيذ Claude أو الاختبارات السابقة، ولم يُدفع أو يُدمج أي فرع. كُتب التقرير والأدلة فقط، والتقرير السابق محفوظ.
"""
report=ROOT/'reports/QA_REPORT_PHASE5_ACCEPTED.md';report.write_text(content,encoding='utf-8')
machine={'status':'FAIL','head':HEAD,'implementation':IMPL,'version':version,'counts':counts,'required_gates_blocked':blocked_required,'counting_policy':results['counting_policy'],'mandatory_pytest_failure_executions':96,'historical_diagnostic_failure_executions':len(historical),'remaining_defect_groups':len(bugs),'fixes':[{'id':i,'status':'PASS','qualification':s,'detail':d} for i,s,d in fixes],'defects':bugs,'suites':results['suites'],'cases':results['cases'],'commands':commands,'infrastructure':{'postgresql16':'PASS','migrations_restart':'PASS','docker_clean_build':'PASS','docker_health_restart':'PASS','reduced_phase5_docker':'FAIL','full_historical_docker':full,'network':'PASS'},'implementation_modified':False,'previous_tests_modified':False,'merged_or_pushed':False,'notification_sent':False,'created_at':datetime.datetime.now(datetime.timezone.utc).isoformat()}
report.with_suffix('.json').write_text(json.dumps(machine,indent=2,ensure_ascii=False),encoding='utf-8')
(OUT/'report-sha256.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (report,report.with_suffix('.json'))},indent=2))
print(json.dumps({'status':'FAIL','counts':counts,'full_docker':full,'remaining_defects':len(bugs)}))
