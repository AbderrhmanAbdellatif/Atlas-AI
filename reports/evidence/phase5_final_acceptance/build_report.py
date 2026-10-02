"""Generate the independent Arabic acceptance report from actual preserved outcomes."""
import json
from datetime import datetime,timezone
from pathlib import Path
OUT=Path(__file__).resolve().parent;ROOT=OUT.parents[2]
R=json.loads((OUT/'test-results.json').read_text());T=R['totals'];V=json.loads((OUT/'version-verification.json').read_text());F=json.loads((OUT/'final-verification.json').read_text())
D=json.loads((OUT/'docker_reduced/docker-acceptance.json').read_text());DX=json.loads((OUT/'docker_final_contract/docker-acceptance.json').read_text())
SUITES={s['suite']:s for s in R['suites']}
failed=[c for c in R['cases'] if c['status']=='FAIL']
product=[c for c in failed if c['name'].startswith('test_valid_provenance_report_can_persist_complete_trusted_union')]
setup=[c for c in failed if c['name'].startswith('test_code_version_is_derived_at_each_door')]
historical=[c for c in failed if c['name'].startswith(('test_raw_decimal_parameters_are_outside_documented_json_storage_contract','test_no_order_routes'))]
assert len(product)+len(setup)+len(historical)==len(failed),'Unclassified failure; review before publishing'
assert len(product)==20 and len(setup)==6 and len(historical)==3
assert SUITES['version-startup.xml']['PASS']==6 and SUITES['container-final-contract.xml']['FAIL']==8
assert F['protected_source_unchanged'] and all(x['exit_code']==0 for x in json.loads((OUT/'harness-results.json').read_text()))
blocked=[dict(check,manifest=str(p.relative_to(OUT))) for p in OUT.glob('docker_*/docker-acceptance.json') for check in json.loads(p.read_text())['checks'] if check['status']=='BLOCKED']
assert not blocked

def link(name,label=None):return '['+(label or name)+'](<' +(OUT/name).as_posix()+'>)'
def src(name,line):return '['+name+':'+str(line)+'](<' +(ROOT/name).as_posix()+':'+str(line)+'>)'
def count(name):
 s=SUITES[name];return f"{s['PASS']} PASS / {s['FAIL']} FAIL / {s['SKIP']} SKIP"
now=datetime.now(timezone.utc).isoformat()
parts=[f'''# Atlas AI — Phase 5 Final Independent Acceptance

## 1. القرار التنفيذي

**FAIL — لا أوصي بالقبول الرسمي لـPhase 5 بعد.** إصلاحا **P5B-01 وP5B-03 مثبتان**، وأغلقت اختبارات P5B-02 السابقة تجاوز الميزانية و`as_of`. لكن بقي خلل إلزامي واحد **P5C-01** في بناء اتحاد الاستشهادات: تقرير provenance صحيح، ضمن الميزانية، لا يمكن حفظه عندما يحتوي على مصدر إضافي غير موجود في aggregates/ranking. أُعيد إنتاجه على SQLite وPostgreSQL الأصلي وداخل الصورة النظيفة؛ ليس تعذر خدمة خارجية ولا مطلبًا جديدًا.

النتائج الخام: **PASS {T['PASS']} — FAIL {T['FAIL']} — SKIP {T['SKIP']} — BLOCKED {T['BLOCKED']}**. نُفّذت **{T['executed']}** حالة، والمجموع مع SKIP هو **{T['selected']}**. تُحسب إعادة التنفيذ والمنصات المختلفة كتنفيذات مستقلة، لا كأسماء فريدة. يوجد **{len(product)}** إخفاقًا للعيب الحالي، **{len(historical)}** إخفاقات تاريخية غير مانعة، و**{len(setup)}** نتائج إعداد اختبار غير مانعة موضحة أدناه. لا توجد بوابة بنية متعذرة في هذه الجولة. لا تعني نتيجة غلاف التشغيل 0 أن pytest داخله نجح؛ أُخذت الأعداد من JUnit ورُموز الأوامر الداخلية.

تاريخ تجميع الأدلة UTC: `{now}`. الفهرس الآلي: {link('test-results.json')}؛ سجل كل إخفاق: {link('failed-tests.json')}؛ الأوامر ورموز الخروج: {link('executed-commands.json')}.

## 2. هوية النسخة وحالة المستودع

| البند | النتيجة |
|---|---|
| HEAD المختبر | `{V['head']}` |
| implementation | `{V['implementation']}` |
| النسخة المستقلة السابقة | `{V['previous']}` |
| الفرع | `{V['branch']}` |
| قبل المراجعة | شجرة نظيفة |
| ما بعد implementation | {len(V['later_changed_files'])} ملفًا، كلها توثيق وأدلة تحت docs/ وreports/evidence/ |
| app/tests/scripts/migrations/dependencies/Docker/runtime/CI | لا اختلاف بعد implementation |
| مصدر التنفيذ المختبر | snapshot صادر من git archive للـHEAD؛ {F['source_files_verified']} ملفًا تحققت بصمتها |
| الاختبارات المستقلة السابقة | 30 ملفًا مطابقًا لبصمات الجولة السابقة؛ لم تعدل |
| بعد المراجعة | إضافات تقرير وأدلة وsnapshot فقط؛ التنفيذ والاختبارات الأصلية دون تغيير؛ لا push أو merge |

قُرئ العقد، QA_HANDOFF والتقرير السابق. تتكون تغييرات التنفيذ منذ المراجعة السابقة من `report.py` و`trusted.py` و`evaluation_smoke.py`، مع اختبار contract-alignment جديد وتعديل نوافذ في اختبارات المشروع؛ هذه التعديلات سابقة للمراجعة وليست تعديلات مني. ثُبتت المقارنة أيضًا لكل إعداد خارج المسارات المشمولة، لأن جميع الفروق اللاحقة محصورة في docs/evidence.

الأدلة: {link('version-verification.json')}، {link('implementation.diff')}، {link('later-runtime-diff.log')}، {link('original-tests-verification.json')}، {link('image-source-verification.json')}، {link('final-verification.json')}، {link('final-git-status.log')}.

## 3. الإصلاحات السابقة والتحقق المستقل

| البند | الحالة | الإثبات |
|---|---|---|
| P5B-01 | **PASS** | رفض تضييق البداية/النهاية وتوسيع البداية/النهاية والإزاحة؛ قبول النافذة الدقيقة؛ WARNING/REJECTED عند أول وآخر شمعة داخل النافذة ظاهر؛ العيوب عند end وخارج start لا تدخل الحكم؛ الاستعلام المستقل يدعم نوافذ حرة |
| P5B-02: TEST والميزانية وas_of | **PASS** | الحالات الأصلية غير المعدلة تمنع الحفظ عند استنفاد ميزانيات 0/1/3، وتعطي as_of_precedes_evidence للمصدر الأحدث في provenance، ولو كانت uses_test_evidence=False |
| P5B-02: اتحاد الاستشهادات النهائي | **FAIL / جزئي** | accumulator يكتشف المصادر والأدوار والمواصفات والتوقيت الصحيح، لكن body المعاد بناؤه لا يضم كل معرفات provenance؛ P5C-01 أدناه |
| P5B-03 | **PASS** | candidate_count/included_count/excluded_count/candidates_compared لا تُحفظ booleans؛ أضيف test_consultations للحالتين 0 و1؛ الرفض أو الحفظ من إعادة البناء يحافظ على int والـhash |
| code_version | **PASS ضمن عقد التشغيل** | التزوير في builder ووسيط الحفظ وbody لا يستبدل الإصدار المشتق؛ اختبارات startup الست وcontract-alignment العشرة ناجحة |
| filters | **PASS: وصف خامل** | تحويره في body أو عمود filters لا يغير metrics/ranking/suitability/budget/provenance/source IDs؛ يمكنه تغيير الوصف والـhash فقط كما يوثّق العقد |

مصفوفات soft-spots وtyped-claims الأصلية: **60 و10 PASS** على المضيف، ومثلها في الحاوية. trusted-edge **46 PASS** وreconstruction-boundary **38 PASS** في كل بيئة. contract-alignment: **10 PASS** ضمن المشروع وعلى الحاوية. الجديد مستقل في {link('test_phase5_final_contract.py')}، وتصميمه وبصمته في {link('new-test-design.json')}.

## 4. العيب المتبقي P5C-01

**الشدة: Medium. الأثر: تعطيل حفظ تقرير صحيح، دون إثبات حفظ أرقام مزورة أو تجاوز الميزانية.** يرتبط مباشرة بطلب اتحاد الاستشهادات الكامل وبـdocs/phase-5.md §24.2 ومخرجات provenance/reporting المعتمدة.

المواضع: {src('app/evaluation/report.py',298)}، {src('app/evaluation/report.py',317)}، {src('app/evaluation/trusted.py',1624)}، {src('app/evaluation/report.py',487)} و{src('app/evaluation/report.py',508)}.

خطوات الإعادة، ببيانات مصطنعة فقط:

1. إنشاء تاريخ research صالح مع تقييم validation وتقييم TEST، وربط الشموع بـcollection run حتى تكون سلسلتا provenance كاملتين.
2. تثبيت ميزانية TEST عند 100 مع استخدام واحد فقط، وas_of بعد نهاية TEST.
3. بناء تقرير من validation aggregate مع سلسلتي provenance، أو تقرير `ReportKind.PROVENANCE` من السلسلتين فقط.
4. يستخرج `reconstruct_report` بالفعل معرفي التجربتين والتقييمين ودور TEST والمواصفة والتوقيت الأحدث.
5. تمرير payload الصادر من builder إلى `persist_report`: يُرفض بـ`citations_disagree`.
6. استكمال citation IDs يدويًا باتحاد المصادر الصحيح ثم المحاولة: يُرفض بـ`metrics_not_reproducible` لأن `rebuild_report_body` يعود إلى builder الذي يسقط المعرفات الإضافية.

**المتوقع:** قبول التقرير الصحيح ضمن الميزانية، وحفظ body وأعمدة الاستشهادات والـhash من الاتحاد المعاد اشتقاقه. **الفعلي:** لا توجد صيغة متسقة للحفظ في الحالتين أعلاه؛ المقارنتان تتطلبان مجموعتين مختلفتين من المعرفات. الحالة الضابطة تنجح إذا أضيف كلا المصدرين أيضًا إلى aggregates، ما يستبعد فساد fixture أو نقص provenance أو استنفاد TEST.

السبب: حلقة provenance في `build_payload` تجمع config hashes وdataset fingerprints وcollection run IDs، لكنها لا تضيف experiment/evaluation IDs. أما accumulator فقد أصبح يجمعها. إعادة بناء body تستعمل builder نفسه، ثم تختلف عن union الذي يفرضه حارس الحفظ.

الأدلة: {link('provenance-focused-reproduction.log')} (**4 FAIL / 1 PASS**)، {link('final_contract_database/final-contract.log')} (**8 إخفاقات provenance** ضمن المجموعة)، {link('docker_final_contract/docker-phase5-project.log')} (**8 FAIL / 44 PASS**). الاختبار: `test_valid_provenance_report_can_persist_complete_trusted_union`، بأربعة أشكال على المحركين. جميع استدعاءاته بقيت دون تعديل بعد تشغيلها.

## 5. تدقيق الحقول ومسارات الكتابة

حُصر **37 عمودًا**: 15 في AnalysisReport و22 في SelectionDecision، مع مطابقة أسماء الأعمدة آليًا لتعريفات ORM. لا حقل غير مصنف؛ إثبات التصنيف لا يعني أن التنفيذ خالٍ من العيب المذكور.

| الفئة | الحقول والمصدر |
|---|---|
| تقرير: مشتقة | aggregates، metrics، ranking، counters، suitability، provenance، citations، comparability_key؛ من السجلات وإعادة البناء |
| تقرير: مشتقة من النظام | schema/aggregator versions، code_version، disclaimer، hash، simulated=True، المفاتيح وأوقات التدقيق المولدة |
| تقرير: مملوكة للطالب | filters وصف خامل؛ report_kind قيمة enum؛ as_of التزام زمني مقيد بأحدث دليل؛ report_id معرف خارجي فقط |
| قرار: مشتقة | هوية hypothesis/specification وإصداراتها وعلاقاتها، evidence، count، comparison key، criterion، as_of، selection_hash، ledger count الحالي |
| قرار: فعل/توصيف الطالب | decision، reason_code/note، decided_by، approver/time، report pointer المثبت وجوده؛ uses_test_evidence تصريح يضيف قيد الميزانية ولا يضعفها |

مسارا الإنتاج فقط: `persist_report` يعيد البناء قبل `AnalysisReport`/add/flush؛ `record_decision` يعيد بناء candidate/ranking ويعيد ربطهما قبل `SelectionDecision`، ويقرأ عداد الاستشارات مجددًا داخل المعاملة. لم يثبت تجاوز آخر يسمح بحفظ metrics/roles/hashes/timestamps مزورة. العيب الحالي رفض زائد لتقرير صالح، وليس مسار حفظ غير متحقق.

التفصيل لكل عمود: {link('trusted-boundary-audit.json')}؛ حصر الكتابات: {link('production-write-search.log')}. توجد تعليقات قديمة تقول «أربعة حقول» أو «حفظ body الطالب»؛ التنفيذ والعقد الأحدث يستعملان ثلاثة حقول وحفظ reconstruction. تُصحح كتوثيق، دون اختراع مانع إصدار إضافي.

## 6. PostgreSQL وتسلسل التشغيل

استُخدمت عناقيد PostgreSQL 16 أصلية مؤقتة، بمنفذ loopback عشوائي وبيانات اعتماد QA مصطنعة. لا قاعدة مستخدم أو إنتاج. النُسخ الفعلية في {link('environment.json')} وسجلات `pg-version.log` و{link('image-postgres-version.log')}.

نُفذت `alembic upgrade head` ثم `alembic check` ثم `alembic downgrade base` ثم `alembic upgrade head`، مع اختبارات append-only وcomposite FK وRESTRICT وrollback وإعادة بناء التقارير والقرارات. اختبارات PostgreSQL للمشروع: **{count('postgres-executed.xml')}**. أعيد تشغيل الخادم والتحقق من بقاء السجلات، واختبار تجديد payload/hash والقرار من عملية جديدة.

على قاعدة جديدة مستقلة بلا بذور QA بين السكربتات: `python scripts/backtest_smoke.py` ثم `python scripts/research_smoke.py` ثم `python scripts/evaluation_smoke.py`؛ **رمز كل منها 0**. الأدلة في {link('version_startup_database/postgres-disposable.json')} وسجلات `fresh-*-smoke.log`؛ الدورة وتحقق Phase 5 في {link('phase5_restart_database/postgres-disposable.json')}.

أوقفت العناقيد المؤقتة كلها؛ يفحص {link('final-verification.json')} غياب postmaster.pid لكل منها. بقيت الأدلة محفوظة.

## 7. Docker

| النطاق | النتيجة الفعلية |
|---|---|
| بناء `--no-cache` | PASS؛ الصورة `{D['image']}`؛ pip check داخل الصورة 0 |
| تثبيت الاعتماديات | مطابقة lock مع platform markers؛ حساب المستخدم atlas، UID 10001 |
| Compose والمهاجرات | PASS؛ الخدمتان healthy، up/check/down/up ناجحة |
| المصفوفات الأصلية + trusted/reconstruction/soft/typed/contract + اختبارات المشروع P5 | **487 PASS / 0 FAIL / 4 SKIP** |
| تسلسل smoke على قاعدة جديدة | PASS، السكربتات الثلاثة 0، دون بذور بينية |
| TCP/health/info/restart/persistence | PASS؛ dry_run_only=true وlive_trading_supported=false؛ استعادة نفس hash/قرار بعد restart |
| السجلات | السر المصطنع غير موجود في سجلات الخدمات أو استجابات health/info |
| المصفوفة المستقلة الجديدة | **44 PASS / 8 FAIL**، العيب P5C-01 نفسه |
| كامل corpus التاريخي المتاح | **617 PASS / 1 FAIL** تاريخي غير مانع؛ نُفّذ فعليًا، ليس BLOCKED |
| القبول الشامل للمرحلة داخل Docker | **FAIL بسبب P5C-01**؛ نجاح النطاق الأصلي وحده لا يكفي لقبول المرحلة |

مراقبة ذاكرة المضيف بقيت فعالة: حد إيقاف خدمة QA بعد ثلاث قراءات أقل من 384 MiB، وحد بدء corpus التاريخي 1536 MiB. لم يحتج التشغيل إلى تعطيل الحماية، ولم يُنسب فشل منتج إلى الموارد. أُزيل مشروعا Compose المؤقتان وvolumes وملف `.env` المؤقت. أُثبتت بصمة ملفات runtime/build داخل الصورة النظيفة وصورة Compose؛ لا اعتماد على اسم tag وحده.

الأدلة: {link('docker_reduced/docker-acceptance.json')}، {link('docker_reduced/docker-build.log')}، {link('docker_final_contract/docker-acceptance.json')}، {link('image-source-verification.json')}، {link('dependency-lock-verification.json')}.

## 8. الأمن والانحدار والشبكة

اختبارات Phase 1 المستقلة أعيدت دون تعديل، بما فيها حماية DSN والأسرار، bytes والحقول المتداخلة وstandard logging وstructlog والاستثناءات؛ لا تسرب مثبت جديد. العجز التاريخي في عدّ المسارات لا يثبت وجود تداول. الواجهة العامة للبورصة لا تعرض create_order/cancel_order/withdraw/transfer أو قراءة حسابات تداول، ولا تحمل مفاتيح اعتماد؛ لم تنفذ أي معاملة مالية.

Phase 5 لا تضيف شبكة أو Telegram أو scheduler أو LLM. network tests مستقلة مع `ATLAS_ALLOW_NETWORK_TESTS=1`: **{count('network.xml')}**؛ تستخدم بيانات عامة read-only وتتحقق من غياب credentials. نتيجتها توافر خدمة خارجية أيضًا، وليست بديلًا لاختبارات المنطق الحتمية. الأمن الفعلي: {link('security-static-runtime.log')}، {link('network.log')}، {link('independent.log')}.

مجموعة المشروع: **{count('project.xml')}**؛ Ruff و`pip check` رمزهما **0**. لا نكسة جديدة مثبتة في عقد Phase 1–4؛ تبقى التشخيصات التاريخية في الأعداد الخام. الشواهد: {link('project.log')}، {link('ruff.log')}، {link('pip-check.log')}، {link('coverage.json')}.

## 9. الإخفاقات غير المانعة وحدود الاستنتاج

- **3 تنفيذات تاريخية FAIL:** raw Decimal JSON يرفع TypeError بدل StatementError (المضيف والحاوية)، وافتراض ثلاثة مسارات فقط بعد إضافة API بحث للقراءة (المضيف). بقيت FAIL خامًا، ولم تُعد شروط قبول جديدة.
- **6 تنفيذات إعداد QA أولية FAIL:** غُيّر ATLAS_CODE_VERSION بعد أن قرأه `research_history` وخزنه code_version مؤقتًا. إعادة تحميل البيئة أثناء حياة العملية ليست شرطًا موثقًا. أعيدت الاختبارات الست نفسها مع stamp قبل بدء العملية: **6 PASS**؛ وفي الحاوية ضبط stamp عند التشغيل فاجتازت الأبواب الثلاثة على المحركين. لم يعدل ملف الاختبار أو أي assertion؛ النتيجة الأولية محفوظة في {link('final-contract.xml')} والصحيحة في {link('version-startup.xml')}.
- SKIP تبقى SKIP؛ منها ضمانات trigger خاصة بـPostgreSQL عند اختبار SQLite. أسباب جميع الحالات محفوظة في JUnit/JSON، ولا تُستبدل بنجاح.
- filters يمكنه حمل وصف مضلل رغم ثبات الحقائق المشتقة؛ هذا حد موثق لا دليل حسابيًا مزورًا. code_version قد يكون null إذا غاب build stamp وGit، وهو سلوك موثق؛ هوية الصور هنا أثبتت خارجيًا بالـSHA256.
- ملف dependencies يثبت الإصدارات لكنه لا يتضمن hashes، ووسما python:3.12-slim وpostgres:16-alpine قابلان للتحديث. تحققت مطابقة هذا البناء الفعلي؛ لم أفترض تطابق كل بناء مستقبلي. هذا حد سابق وليس مانعًا جديدًا للمرحلة.
- الاختبارات لا تثبت مقاومة مدير قاعدة يكتب SQL خارج واجهات الإنتاج. لم يُنشأ ادعاء حماية غير وارد بالعقد. لم يُفحص CI جديد لأن الطلب يركز على التنفيذ المحلي والحاويات المتاحة.

## 10. الأوامر وإجمالي كل مجموعة

مجلد التنفيذ: `{(ROOT/'reports/phase5_final_acceptance_snapshot').as_posix()}`. Python المضيف: `{(ROOT/'.venv/Scripts/python.exe').as_posix()}`. كل runner محفوظ ينشئ بنيته المؤقتة بنفسه. سجل {link('executed-commands.json')} يتضمن argv ورمز الخروج ومكان السجل؛ مدخلات Python المرسلة للحاوية محفوظة بامتداد `.stdin.py`.

الأوامر الرئيسية الفعلية:

```text
.venv/Scripts/python.exe reports/evidence/phase5_final_acceptance/run_docker_final.py
.venv/Scripts/python.exe reports/evidence/phase5_final_acceptance/run_container_final_contract.py
.venv/Scripts/python.exe reports/evidence/phase5_final_acceptance/run_final_contract.py
.venv/Scripts/python.exe reports/evidence/phase5_final_acceptance/run_regressions.py
python -m pytest --junitxml=../evidence/phase5_final_acceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase5_final_acceptance/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase5_final_acceptance/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase5_final_acceptance/network.xml
python -m ruff check .
python -m pip check
```

الأسماء المختصرة python أعلاه تعني مسار Python المحدد، وcwd هو snapshot. network ضُبط لها `ATLAS_ALLOW_NETWORK_TESTS=1` وحدها. اختبار العيب المركز وأمره ورمز 1 موثقان في {link('focused-reproduction-command.json')}. أوامر pytest لكل ملف مستقل كما نُفذت موجودة في manifest الخاصة بقاعدته، وليست نتائج منقولة من المطور.

| ملف JUnit | PASS | FAIL | SKIP | BLOCKED |
|---|---:|---:|---:|---:|
''']
for s in R['suites']:parts.append(f"| {link(s['suite'],s['suite'])} | {s['PASS']} | {s['FAIL']} | {s['SKIP']} | {s['BLOCKED']} |\n")
parts.append(f'''\n## 11. المطلوب من المطور وقرار القبول

1. توحيد بناء citations في builder وreconstruction وأعمدة الصف، بحيث تتضمن experiment/evaluation IDs لجميع مصادر provenance الموثوقة. يُحسب report_hash من body المشتق النهائي.
2. الإبقاء على أسبقية رفض TEST budget وas_of وعدم تخفيف typed comparison أو حذف المصادر لإجبار التقرير على الحفظ.
3. إضافة regression إيجابي للتقرير الصالح الذي يجمع validation مع TEST provenance ضمن الميزانية، ولتقرير provenance-only، مع قراءة جديدة بعد commit وفحص union/hash على المحركين. الاختبار المستقل الحالي يحدد الأشكال الأربعة، والحالة الضابطة تثبت أن الإصلاح لا يستلزم إرخاء حدود الثقة.
4. إعادة تشغيل الحالة الجديدة والمصفوفات الأصلية دون تعديلها. تصحيح التعليقات القديمة المتعلقة بعدد الحقول وbody للحفاظ على اتساق التوثيق.

**القرار النهائي: FAIL.** بوابات البنية نُفذت، وP5B-01/P5B-03 اجتازا، لكن اتحاد provenance النهائي لا يحقق العقد بعد. لا قبول رسمي لـPhase 5 ولا انتقال إلى Phase 6 في هذه المراجعة. لم أعدّل التنفيذ أو الاختبارات الأصلية، ولم أدمج أو أدفع أي التزام. لم تُرسل رسالة Telegram؛ منطق التسليم خارج نطاق المرحلة والطلب الحالي.
''')
report=ROOT/'reports/QA_REPORT_PHASE5_FINAL_ACCEPTANCE.md';report.write_text(''.join(parts),encoding='utf-8')
result={'generated_at_utc':now,'head':V['head'],'implementation':V['implementation'],'decision':'FAIL','raw_totals':T,'counts_policy':R['counting_policy'],'mandatory_defects':[{'id':'P5C-01','severity':'Medium','title':'Trusted provenance evidence union disagrees with rebuilt report citations','executions_failed':len(product),'affected_files':['app/evaluation/report.py:298','app/evaluation/report.py:317','app/evaluation/trusted.py:1624','app/evaluation/report.py:487','app/evaluation/report.py:508']}],'previous_fixes':{'P5B-01':'PASS','P5B-02':'PARTIAL: budget/as_of PASS, complete citation persistence FAIL','P5B-03':'PASS'},'historical_failures':len(historical),'qa_setup_failures_preserved':len(setup),'mandatory_blocked_gates':0,'reduced_named_matrix':'PASS','reduced_with_new_contract_cases':'FAIL','full_historical_docker':'EXECUTED: 617 PASS, 1 historical FAIL','source_verification':F,'suites':R['suites'],'report':str(report)}
(ROOT/'reports/QA_REPORT_PHASE5_FINAL_ACCEPTANCE.json').write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
print(json.dumps({'report':str(report),'decision':'FAIL','totals':T}))
