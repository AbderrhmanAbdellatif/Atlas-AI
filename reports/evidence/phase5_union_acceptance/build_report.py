"""Arabic independent report; totals are read from completed JUnit, never inferred."""
import json
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
R = json.loads((OUT / 'test-results.json').read_text())
T = R['totals']
V = json.loads((OUT / 'version-verification.json').read_text())
F = json.loads((OUT / 'final-verification.json').read_text())
S = {row['suite']: row for row in R['suites']}
D = [json.loads(p.read_text()) for p in sorted(OUT.glob('docker_*/docker-acceptance.json'))]
cases = [row for row in R['cases'] if row['status'] == 'FAIL']
groups = {'P5D-01': [], 'P5D-02': [], 'P5D-03': [], 'coverage_diagnostic': [], 'cache_removal_risk': [], 'historical': []}
for c in cases:
    n = c['name']
    if n.startswith('test_reverse_discovered_evaluations_have_identical_body_and_column_union'):
        g = 'coverage_diagnostic' if 'True' in n else 'P5D-01'
    elif n.startswith('test_ranking_only_report_cites_evidence_configuration_and_dataset'):
        g = 'P5D-02'
    elif n.startswith('test_order_changes_preserve_full_canonical_report') and 'transport_all' in n:
        g = 'P5D-03'
    elif n.startswith('test_runtime_stamp_never_falls_back_to_a_stale_cached_environment') and 'remove_stamp' in n:
        g = 'cache_removal_risk'
    elif n.startswith(('test_raw_decimal_parameters_are_outside_documented_json_storage_contract', 'test_no_order_routes')):
        g = 'historical'
    else:
        raise AssertionError('Unclassified failure: ' + repr(c))
    groups[g].append(c)
assert all(groups[k] for k in ('P5D-01', 'P5D-02', 'P5D-03'))
assert F['protected_source_unchanged']
assert all(x['exit_code'] == 0 for x in json.loads((OUT/'harness-results.json').read_text()))
blocked_attempts = [dict(c, project=d['project']) for d in D for c in d['checks'] if c['status'] == 'BLOCKED']
retry = json.loads((OUT/'docker_retry/docker-acceptance.json').read_text())
first = json.loads((OUT/'docker_reduced/docker-acceptance.json').read_text())
required = ['docker-trusted-edges', 'docker-reconstruction-boundary', 'docker-soft-spots', 'docker-typed-claims', 'docker-contract-alignment', 'docker-final-contract', 'docker-union-contract', 'docker-phase5-project', 'docker-security', 'docker-clean-backtest-smoke', 'docker-clean-research-smoke', 'docker-clean-evaluation-smoke', 'docker-phase5-fresh-process', 'docker-phase5-http', 'docker-ready-after-restart', 'docker-phase5-restart-reconstruction', 'docker-no-secret']
done = {c['name']: c for c in retry['checks'] if c['status'] in ('PASS', 'FAIL')}
pending = [n for n in required if n not in done]
full = retry.get('full_historical_docker', 'BLOCKED')
blocked_gates = [{'name': n, 'status': 'BLOCKED', 'reason': 'لم تكتمل بوابة Docker بسبب ضغط ذاكرة المضيف؛ انظر سجل المحاولة.'} for n in pending]
if full == 'BLOCKED':
    blocked_gates.append({'name': 'full-historical-docker', 'status': 'BLOCKED', 'reason': 'لم تكتمل المصفوفة التاريخية الاختيارية ضمن موارد المضيف وحماية الذاكرة.'})
reduced = 'BLOCKED' if pending else ('FAIL' if S.get('container-union-contract.xml', {}).get('FAIL', 0) else 'PASS')
assert S['final-contract.xml']['PASS'] == 52 and S['final-contract.xml']['FAIL'] == 0

def link(n, title=None):
    return '[' + (title or n) + '](<' + (OUT/n).as_posix() + '>)'

def src(n, line):
    return '[' + n + ':' + str(line) + '](<' + (ROOT/n).as_posix() + ':' + str(line) + '>)'

def counts(n):
    s = S.get(n)
    return 'BLOCKED — لا يوجد JUnit مكتمل' if s is None else f"{s['PASS']} PASS / {s['FAIL']} FAIL / {s['SKIP']} SKIP"

mandatory_count = sum(len(groups[k]) for k in ('P5D-01','P5D-02','P5D-03'))
now = datetime.now(timezone.utc).isoformat()
parts = [f'''# Atlas AI — Phase 5 Final Independent Acceptance

## 1. القرار التنفيذي

**FAIL — لا أوصي بالقبول الرسمي لـPhase 5 بعد.** تم التحقق من إصلاح **P5C-01 في مساره الأصلي**: التقرير المختلط وprovenance-only ينجحان مع اتحاد المصادر الكامل، وتظل ميزانية TEST و`as_of` نافذتين. لكن ادعاء اتحاد واحد لجميع المسارات لا يزال غير صحيح: ثبتت ثلاثة عيوب متوسطة في اتساق الاستشهادات واكتمالها وترتيب نقلها. لا يوجد في هذه النتائج إثبات لتنفيذ تداول حقيقي أو تجاوز TEST budget أو حفظ metrics مزورة.

العد الخام من ملفات JUnit المكتملة: **PASS {T['PASS']} / FAIL {T['FAIL']} / SKIP {T['SKIP']} / BLOCKED 0 داخل JUnit**؛ نُفّذت **{T['executed']}** حالة، والمجموع مع SKIP هو **{T['selected']}**. وبشكل مستقل، توجد **{len(blocked_gates)} بوابات تحقق BLOCKED** موضحة في قسم Docker. لا تجمع بوابات التشغيل مع حالات pytest وكأنهما الوحدة نفسها. الاختبارات التي قوطعت دون JUnit لا تُحتسب PASS ولا يُخمن عددها. إعادة التنفيذ على المحركات/المنصات تُحسب تنفيذات منفصلة، لا أسماء فريدة.

إخفاقات JUnit موزعة إلى **{mandatory_count}** تنفيذًا للعيوب الإلزامية الثلاثة، **{len(groups['historical'])}** تشخيصات تاريخية، **{len(groups['coverage_diagnostic'])}** توقعات قبول لا تحقق تغطية provenance الكاملة، و**{len(groups['cache_removal_risk'])}** حالة حذف متغير الإصدار بعد تخزينه في cache. تبقى جميعها FAIL في الأعداد الخام؛ تفسير الأثر لا يغير نتائج الاختبارات.

الأدلة الحالية فقط، جُمعت في `{now}`: {link('test-results.json')}، {link('failed-tests.json')}، {link('executed-commands.json')}. التقرير السابق محفوظ قبل استبداله: {link('previous-report.md')} و{link('previous-report.json')}.

## 2. هوية المصدر

| البند | النتيجة |
|---|---|
| HEAD المختبر | `{V['head']}` |
| implementation | `{V['implementation']}` |
| implementation السابق | `{V['previous_implementation']}` |
| HEAD المختبر سابقًا | `{V['previous']}` |
| الفرع | `{V['branch']}` |
| الشجرة عند البداية | نظيفة |
| الفرق بعد implementation | سطر واحد في docs/QA_HANDOFF.md فقط |
| app/tests/scripts/migrations/dependencies/Docker/runtime/CI بعد implementation | لا اختلاف |
| مصدر التنفيذ | snapshot من git archive للـHEAD؛ {F['source_files_verified']} ملفًا تحققت بصمتها |
| الاختبارات القديمة | {F['original_tests_verified']} ملف QA مطابق للبايتات المختومة سابقًا؛ جرى تنفيذها جميعًا على المضيف |
| تعديلات المراجع | التقرير والأدلة وsnapshot فقط؛ لا تعديل للتنفيذ أو الاختبارات القديمة؛ لا push/merge/Phase 6 |

قُرئت docs/phase-5.md وQA_HANDOFF والتقرير السابق. التغيير التنفيذي منذ implementation السابق محصور في `app/evaluation/report.py` و`app/evaluation/trusted.py`، مع اختبار مشروع جديد `test_phase5_citation_union.py` وتوثيق. أُضيف ملف مستقل واحد من 35 حالة لاختبار المخاطر المحددة؛ لم يعدل بعد أول تشغيل.

الإثبات: {link('version-verification.json')}، {link('implementation.diff')}، {link('later-commit.diff')}، {link('original-tests-verification.json')}، {link('suite-coverage-verification.json')}، {link('new-test-design.json')}، {link('final-verification.json')}، {link('final-git-status.log')}.

## 3. نتائج شروط القبول

| الشرط | الحالة | الدليل/الحد |
|---|---|---|
| P5C-01 الأصلي | PASS | final-contract السابقة: 52 PASS على المضيف، بما فيها حالات provenance الثماني التي فشلت سابقًا |
| mixed/provenance-only واتحاد القوائم الخمس | PASS للحالات المحددة | validation + TEST، سلسلتان كاملتان، مجموعتا collection runs؛ fresh Session يتحقق من IDs/config/fingerprints/run IDs وhash وverify_report والميزانية |
| TEST budget وas_of | PASS | رفض الميزانية المستنفدة والتوقيت المبكر مع صفر AnalysisReport؛ TEST لا يسقط من الأدوار أو ledger أو latest evidence |
| اتحاد واحد عبر جميع مسارات التقرير | FAIL | P5D-01 وP5D-02 أدناه |
| عكس aggregates/suitability/provenance وتكرار chains | PASS | canonical body/hash لا يتغيران؛ chains المكررة تُدمج |
| ترتيب citation IDs | PASS | عكس experiment/evaluation IDs يُستبدل بالقيم الموثوقة المرتبة |
| ترتيب كل قوائم citation transport | FAIL | P5D-03؛ عكس القوائم الثلاث الأخرى يرفض نفس المصادر |
| ranking.ranked | محفوظ | لا يعاد ترتيبه في التعديل؛ ترتيب التصنيف الدلالي واختباراته السابقة باقية |
| code_version | PASS للمسار المطلوب؛ قيد منفصل | تعيين stamp بعد import واستبداله يعملان؛ spoofing لا يتحكم في القيمة؛ إزالة stamp قد تعيد cache قديمًا |
| P5B-01 suitability | PASS | exact window فقط للتجربة؛ narrower/wider/shifted ترفض؛ الاستعلام الحر يقبل نافذة حرة |
| typed JSON | PASS | counters تظل int؛ True/False لا تستبدل 1/0؛ Decimal strings وnull وفحص عدم float ضمن الانحدار؛ الحفظ من reconstructed body |
| reconstruction/write paths | تدقيق مكتمل مع عيوب citation | 37 عمودًا مصنفًا؛ لم يثبت مسار آخر لحفظ metrics أو roles مزورة |

الجديد: {link('test_phase5_union_contract.py')}، {link('union_contract_database/union-contract.log')}، {link('union-contract.xml')}، وإعادة SQLite المركزة {link('union-focused.log')}. تبقى نتائج التقرير القديم منفصلة؛ لم تُنقل أي PASS منه إلى هذه الجولة.

## 4. العيوب الإلزامية القابلة للإعادة

### P5D-01 — عمود تقييمات التقرير يخالف body بعد اكتشاف العلاقة

**Medium.** الموضع: {src('app/evaluation/trusted.py',1055)}، {src('app/evaluation/trusted.py',1083)}، {src('app/evaluation/report.py',576)} و{src('app/evaluation/report.py',606)}.

1. إنشاء experiment محفوظ له evaluation validation صالح.
2. بناء aggregate من `(experiment, None)` ثم تقرير من هذا aggregate دون provenance. هذا مسار مدعوم؛ الاكتشاف العكسي مسؤول عن العثور على evaluation.
3. `reconstruct_report` يجد evaluation في evidence؛ `persist_report` ينجح ثم commit.
4. قراءة التقرير من Session جديدة: **payload.citations.evaluation_ids = [evaluation_id]** بينما **cited_evaluation_ids = []**.

المتوقع: نفس الاتحاد في guard evidence وbody والأعمدة. الفعلي: snapshot للاستشهادات يُنشأ قبل `discover_related_evidence`، ثم body يُبنى من accumulator بعد توسيعه. أثره نقص metadata المفهرسة والتناقض في سجل التدقيق؛ body نفسه يتضمن المعرف. لم نثبت تجاوز ميزانية. لم يصل هذا الاختبار إلى assertion الأخير لـverify_report بعد إخفاق تطابق الأعمدة، ولذلك لا يُدّعى نجاح ذلك assertion.

اختبار الإعادة: `test_reverse_discovered_evaluations_have_identical_body_and_column_union` مع `with_chain=False`؛ SQLite وPostgreSQL فشلا. شاهد `UNION_WITNESS` يسجل body/column/guard IDs. المطلوب من المطور: تثبيت الاتحاد بعد اكتمال الاكتشاف، واشتقاق body والأعمدة والحراس منه دون snapshots زمنية مختلفة.

### P5D-02 — ranking-only يسقط config hashes وdataset fingerprints

**Medium.** الموضع: {src('app/evaluation/report.py',341)} و{src('app/evaluation/report.py',355)}؛ عقد docs/phase-5.md §26.1 يربط القوائم الخمس بنفس المصادر الموثوقة، ومنها ranking/candidates.

1. إنشاء candidate وranking من validation محفوظة لها config_hash وdataset_fingerprint معروفان.
2. بناء `ReportKind.SELECTION_RANKING` من ranking فقط، دون aggregate/provenance إضافي.
3. حفظ التقرير وقراءته من Session جديدة.
4. **citations.config_hashes == [] وcitations.dataset_fingerprints == []** رغم وجود القيم في مصادر التصنيف.

المتوقع: القيم الصحيحة في قوائم الاستشهادات العليا. الفعلي: حلقة ranking تضيف experiment/evaluation IDs فقط. الأثر نقص الاستشهادات العليا؛ لا أدعي فقدان المصدر الأصلي أو تزوير حساب التصنيف. اختبارا الحقلين: `test_ranking_only_report_cites_evidence_configuration_and_dataset`؛ شاهد `RANKING_CITATIONS`. المطلوب: اشتقاق جميع حقول الاستشهادات من الصفوف الموثوقة للتصنيف أيضًا، مع اختبارات ranking-only.

### P5D-03 — ترتيب نقل الاستشهادات يغيّر قابلية حفظ نفس التقرير

**Medium.** الموضع: {src('app/evaluation/report.py',530)} ومسار comparison للقوائم في reconstructed body.

1. بناء تقرير صحيح من validation وTEST مع مصادر كاملة وميزانية 100 وas_of صالح.
2. عكس ترتيب القوائم الخمس داخل `payload.body['citations']` دون تغيير أي قيمة أو أي قسم آخر.
3. محاولة حفظه: **TrustedEvidenceError: metrics_not_reproducible**.

المتوقع بحسب طلب القبول §7: نفس union/canonical payload/hash مهما تغير citation transport order. الفعلي: ID lists تُستبدل، أما fingerprint/run/config lists فتُقارن بترتيب JSON الوارد، فتُرفض نفس مجموعة المصادر. هذا رفض زائد، وليس قبول بيانات مزورة. الاختبار `test_order_changes_preserve_full_canonical_report[*-transport_all]`؛ الحالة الضابطة `transport_ids` ناجحة. يوثّق §26.3 المقارنة الصارمة للقوائم الثلاث، لكن ذلك لا يحقق مطلب ترتيب النقل الصريح في طلب المراجعة. المطلوب: التحقق من عضوية/أنواع القيم ثم التطبيع من الاتحاد الموثوق، دون إضعاف مقارنة metrics أو ترتيب ranking.ranked.

جميع خطوات الإعادة مصطنعة وتنفذها fixtures في قواعد مؤقتة. إعادة الملف الجديد داخل الصورة: **{counts('container-union-contract.xml')}**؛ النتائج لا تنسب للحاوية إلا بوجود JUnit المكتمل. فهرس الإخفاقات الكامل: {link('failed-tests.json')}. تصنيف كل حالة آليًا محفوظ في JSON المرافق للتقرير.

## 5. التشخيصات والقيود غير المانعة منفردة

- **provenance experiment-only:** المتغير `with_chain=True` في الاختبار الجديد يفشل بتغطية `cited_evidence_not_covered`؛ اكتمال سلسلة experiment وحدها لا يغطي evaluation المكتشف. لا نعد هذا الرفض تجاوزًا أو عيب قبول جديدًا. بقي الاختبار كما كُتب وFAIL ظاهر، ولم يُضعف للحصول على PASS.
- **cache حذف الإصدار، Low:** إذا خزّن Phase 3 resolver القيمة `QA_OLD_BUILD` ثم حُذف ATLAS_CODE_VERSION، فإن `trusted_code_version()` يرجع القيمة القديمة من lru_cache بدل Git/None. التعيين بعد import واستبدال stamp غير الفارغ ينجحان. الموضع {src('app/evaluation/report.py',119)} و{src('app/backtest/repository.py',41)}. حالة تغيير بيئة عملية جارية بحذف stamp مثبتة، لكن لا أضيف عقد hot reload جديدًا كشرط إصدار مستقل. يوصى بإزالة اعتماد fallback على stamp مخزن أو توثيق ثبات البيئة طوال حياة العملية.
- **تشخيص Phase 1 التاريخي:** `test_no_order_routes` يتوقع أن تقتصر كل المسارات على health/ready/info؛ يفشل لأن واجهات القراءة المشروعة للمراحل التالية توسعت. توجد اختبارات runtime/read-only مستقلة؛ لا دليل جديد على تداول حقيقي.
- **تشخيص Decimal التاريخي:** Strategy.parameters يعيد Decimal خامًا غير قابل لـJSON خلاف العقد الموثق. يظهر TypeError قبل StatementError الذي يتوقعه الاختبار؛ بقي FAIL الخام ظاهرًا، ولم يظهر انحدار جديد في المسار المدعوم.

## 6. تدقيق الحدود ومسارات الكتابة

حُصرت 15 خانة في AnalysisReport و22 في SelectionDecision. التصنيف الكامل مع المصادر: {link('trusted-boundary-audit.json')}؛ البحث عن مسارات الإنشاء: {link('production-write-search.log')}.

| المجال | المصدر الموثوق أو metadata الموثقة |
|---|---|
| metrics/ranking/counters/comparability key | إعادة حساب من experiment/evaluation/candidate؛ لا caller metric محفوظ مباشرة |
| suitability | إعادة الحكم من quality/candle rows والنافذة الدقيقة عند الارتباط بتجربة |
| provenance/citations | إعادة حل الصفوف والسلاسل؛ عيوب اكتمال/اتساق القوائم أعلاه تبقى رغم موثوقية الصفوف |
| roles/budget/specification/latest evidence | الصفوف المحفوظة والledger المشتق؛ caller flags لا تزيل TEST |
| code_version/versions/hash/simulated | النظام وإعادة البناء؛ hash من body المعاد بناؤه؛ قيد cache موضح |
| report filters/kind/as_of | filters وصف خامل، kind enum، as_of مقيد بالمصدر وبمطابقة body |
| decision fields | الهوية والأدلة والمقارنة والحساب يعاد بناؤها؛ decision/reason/actor/approval metadata فعل موثق لا مصدر metrics |
| IDs/audit times | مفاتيح مولدة أو handles خارجية مثبتة القيود؛ لا أدلة حسابية |

`persist_report` يعيد البناء قبل AnalysisReport/add/flush. `record_decision` يعيد بناء candidate/ranking ويعيد قراءة الاستشارات قبل الكتابة. لا توجد فئة evidence caller-controlled ثالثة مثبتة؛ المشكلة هي اشتقاق ناقص أو متناقض داخل المسار الموثوق نفسه. لا تعديل للتنفيذ أثناء المراجعة.

## 7. أوامر التنفيذ والأعداد الفعلية

مجلد التنفيذ هو snapshot المجمد `reports/phase5_union_acceptance_snapshot`، والمفسر `{ROOT.as_posix()}/.venv/Scripts/python.exe`. جميع argv الفعلية ورموز الخروج وأسماء السجلات محفوظة في {link('executed-commands.json')}؛ تفاصيل البيئة في {link('environment.json')}.

```powershell
& .venv/Scripts/python.exe reports/evidence/phase5_union_acceptance/run_regressions.py
& .venv/Scripts/python.exe reports/evidence/phase5_union_acceptance/run_union_contract.py
& .venv/Scripts/python.exe reports/evidence/phase5_union_acceptance/run_docker_final.py
& .venv/Scripts/python.exe reports/evidence/phase5_union_acceptance/run_docker_retry.py
```

هذه wrappers تحفظ الأوامر الداخلية: pytest full suite مع coverage، pytest لكل QA file، `python -m ruff check .`، `python -m pip check`، و`pytest -m network -rs` مع ATLAS_ALLOW_NETWORK_TESTS=1. نتيجة wrapper صفر لا تعني أن pytest داخله نجح؛ كل إخفاق داخلي محفوظ. لتكرار حالات الاتحاد فقط مع قواعد disposable وتشغيل migrations والتنظيف، استعمل `run_union_contract.py`. لا تعيّن عنوان قاعدة مستخدم لهذه الاختبارات.

| JUnit suite | PASS | FAIL | SKIP | المنفذ | الدليل |
|---|---:|---:|---:|---:|---|
''']
for s in R['suites']:
    parts.append(f"| {s['suite']} | {s['PASS']} | {s['FAIL']} | {s['SKIP']} | {s['executed']} | {link(s['suite'], 'XML')} |\n")
parts.append(f'''
Project suite: **{counts('project.xml')}**؛ Ruff وpip check: exit 0. Phase 1–4 نُفّذت ملفاتها الأصلية مع بقاء التشخيصات التاريخية السابقة ظاهرة. مصفوفات Phase 5 السابقة الأصلية لم تعدل. Coverage المشروع محفوظ في {link('coverage.json')} وليس بديلًا عن اختبارات trust boundary.

## 8. PostgreSQL وmigrations وsmoke/restart

استُخدمت clusters محلية منفصلة PostgreSQL 16.10 وقواعد Docker PostgreSQL 16.15؛ لا قاعدة مستخدم أو إنتاج. كل harness أنشأ موارده بنفسه. التحقق الختامي يؤكد إيقاف **{len(F['stopped_postgres_clusters'])} clusters** أصلية وحذف حاويات/volumes مشاريع Compose الخاصة بالمراجعة.

في القواعد المؤقتة نُفّذ `alembic upgrade head` ثم `alembic check` ثم `alembic downgrade base` ثم `alembic upgrade head`، مع الأوامر وexit codes في manifests `postgres-disposable.json`. اختبارات PostgreSQL للمشروع: **{counts('postgres-executed.xml')}**. فُعّل اختبار restart عبر ATLAS_PG_ALLOW_RESTART=1 على الخادم المؤقت، فلم يُتجاوز هذا الاختبار. أعيد تشغيل الخادم فعليًا أيضًا عبر harness مستقل، وثبتت persistence/fresh process/hash reconstruction.

الـappend-only triggers وFK/RESTRICT وrollback وإعادة البناء وTEST/as_of موجودة في مصفوفات Phase 5 الأصلية والحدود. التسلسل على قاعدة PostgreSQL جديدة تمامًا: `backtest_smoke.py` ثم `research_smoke.py` ثم `evaluation_smoke.py`، جميعها exit 0 دون QA seeding بين البرامج. الأدلة: {link('version_startup_database/postgres-disposable.json')}، {link('version_startup_database/fresh-backtest-smoke.log')}، {link('version_startup_database/fresh-research-smoke.log')}، {link('version_startup_database/fresh-evaluation-smoke.log')}.

نجاح البنية وقواعد المعاملات لا يحول عيوب citation في PostgreSQL إلى PASS؛ بقيت الإخفاقات الجديدة في {link('union_contract_database/union-contract.log')}.

## 9. Docker: البناء والموارد والبوابات

البناء الأول **نظيف --no-cache وناجح**. pip check داخل الصورة exit 0، المصدر داخل الصورة طابق snapshot، التطبيق يعمل كمستخدم غير root، وفحص lock/markers محفوظ. Compose بدأ وأصبح api/postgres healthy؛ migration up/check/down/up وhealth/readiness و`/info` simulation-only نجحت في المحاولة الأولى.

نُفّذ reduced Phase 5 أولًا. المصفوفة الأصلية أكملت **{counts('container-phase5.xml')}**. ثم قطعت حماية الذاكرة trusted-edge بعد انخفاض المتاح إلى **315.1 MiB**؛ قوطع الاختبار بخروج 137 دون JUnit مكتمل. هذه **BLOCKED بسبب المضيف** وليست product FAIL؛ لم تعطّل الحماية ولم توقف أي تطبيق للمستخدم. حُفظت المحاولة كاملة ونُظفت مواردها.

بعد انحدار المضيف أعيد الجزء غير المكتمل على الصورة النظيفة نفسها مع مشروع Compose جديد، وتحقق المصدر قبل الاختبارات. حالة reduced الإجمالية: **{reduced}**؛ حالة full historical Docker الخام: **{full}**، والنتيجة **{counts('container-remediation.xml')}**. نطاق المصفوفة التاريخية للحاوية هو 11 ملفًا من حزمة Phase 2–4 السابقة، وأسماؤها محفوظة في argv؛ جميع ملفات QA السابقة الـ31 نُفّذت على المضيف. إخفاقها التاريخي هو تشخيص raw Decimal المحدد في التصنيف، ولا يُستعمل كعيب Phase 5 جديد. يوجد **{len(blocked_attempts)} حدث BLOCKED** محفوظ للمحاولة الأولى، وقد استُكملت البوابات في المحاولة الثانية. البوابات غير المكتملة نهائيًا أدناه منفصلة عن pytest.

الأدلة: {link('docker_reduced/docker-acceptance.json')}، {link('docker_retry/docker-acceptance.json')}، {link('image-source-verification.json')}، {link('dependency-lock-verification.json')}.

| البوابة المتبقية | الحالة | السبب |
|---|---|---|
''')
for b in blocked_gates:
    parts.append(f"| {b['name']} | BLOCKED | {b['reason']} |\n")
if not blocked_gates:
    parts.append('| لا توجد | — | جميع بوابات التشغيل اكتملت؛ تبقى نتائج pytest كما في الجدول |\n')
parts.append('\nتفاصيل المحاولة الثانية، بما فيها الرموز وعدم احتساب الأعمال غير المنفذة:\n\n| الفحص | الحالة | exit |\n|---|---|---:|\n')
for c in retry['checks']:
    if c['name'] in required or c['name'] in ('memory-preflight','compose-up','container-health','docker-pip-check','docker-remediation-tests','source-before-retry'):
        parts.append(f"| {c['name']} | {c['status']} | {c.get('exit_code','—')} |\n")
parts.append(f'''
## 10. الشبكة والأمان والحدود

الشبكة نُفّذت منفصلة مع opt-in: **{counts('network.xml')}**. هي استدعاءات market data عامة وصغيرة، read-only وcredential-free وغير مالية. دليل الأمر في local-commands؛ نجاح الخدمة الآن لا يضمن توافرها مستقبلًا ولا يُستخدم بدل الاختبارات deterministic.

Phase 1 logging/security regressions بقيت دون تعديل؛ probes للسماح بالواجهات العامة فقط و`/info` موثقة في {link('security-static-runtime.log')} و{link('live-http.xml')}. لم يستخدم أي حساب تداول مصادق عليه أو اعتماد إنتاج. كلمات الاختبار المستخدمة synthetic فقط. نتائج حاوية الأمان/log leakage محددة حسب البوابة المنفذة في الجدول السابق؛ لا يُدّعى نجاح ما لم يكتمل.

حدود المراجعة: الجولات المكررة محسوبة منفصلة؛ اختبارات snapshot لا تتضمن أي تغييرات محلية مستقبلية؛ توقف Docker الجزئي لا يوفر نتائج للحالات غير المكتملة؛ تشخيص raw Decimal وقائمة المسارات القديمة لا يعاد تصنيفه كعيب إلزامي دون دليل جديد. لم تنفذ Phase 6 أو إرسال إشعارات خارجية في هذه الجولة.

## 11. إجراءات المطور وقرار القبول

1. توحيد snapshot النهائي للاستشهادات بعد reverse discovery، بحيث الأعمدة وbody والحراس تقرأ المصدر نفسه؛ إثبات P5D-01 على المحركين.
2. اشتقاق config/dataset citations لتقرير ranking-only من المصادر المحفوظة؛ إثبات الحقلين دون إضافة aggregates صورية؛ P5D-02.
3. جعل transport order غير مؤثر في القوائم الخمس مع صرامة الأنواع والمصادر والحسابات؛ الحفاظ على ترتيب ranking.ranked؛ P5D-03.
4. بعد الإصلاح، إعادة الاختبارات الأصلية والجديدة وDocker دون إضعافها أو تعطيل حماية الذاكرة. لا توجد بوابة بنية متبقية BLOCKED في هذه الجولة. معالجة cache fallback أو توثيق شرط ثبات stamp مسألة منفصلة محددة الأثر.

**القرار النهائي FAIL بسبب ثلاثة عيوب إلزامية قابلة للإعادة، وليس بسبب التشخيصات التاريخية أو نقص ذاكرة Docker. إصلاح P5C-01 الأصلي مثبت، لكن Phase 5 لا يستوفي بعد شرط اتحاد الاستشهادات المتسق والحتمي عبر جميع المسارات المطلوبة.** لم يُعدل التنفيذ أو يُدمج الفرع، وتنتهي المراجعة هنا.
''')
report = ROOT/'reports/QA_REPORT_PHASE5_FINAL_ACCEPTANCE.md'
report.write_text(''.join(parts),encoding='utf-8')
payload = {'title':'Atlas AI — Phase 5 Final Independent Acceptance','generated_at_utc':now,'decision':'FAIL','head':V['head'],'implementation':V['implementation'],'source_identity':V,'raw_junit_counts':T,'remaining_blocked_gate_count':len(blocked_gates),'blocked_gates':blocked_gates,'blocked_attempt_events':blocked_attempts,'failure_classification':groups,'mandatory_defects':['P5D-01','P5D-02','P5D-03'],'P5C-01_original':'PASS','citation_union':'FAIL','reduced_docker':reduced,'full_historical_docker_raw':full,'suites':R['suites'],'evidence_directory':str(OUT),'report':str(report),'implementation_modified':False,'independent_tests_weakened':False,'merged':False,'phase6_started':False,'notification_sent':False}
report.with_suffix('.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'report':str(report),'decision':'FAIL','counts':T,'blocked_gates':len(blocked_gates)}))
