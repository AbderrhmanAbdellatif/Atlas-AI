"""Preserve actual results, including the reviewer probe's exception-type failure."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
SNAP = ROOT / 'reports/phase3_final_acceptance_snapshot'
SHA = 'a1f593d131112942cb0364d771431eb99c6a8b40'
PREVIOUS = '3cf97a4cdeed1d6832a895484e126f306ca57b13'
EXPLORATORY_FAILURE = 'test_raw_decimal_parameters_are_outside_documented_json_storage_contract[postgres]'
assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip() == SHA
specs = [
    ('project', 'المشروع الافتراضي', 'project.exit'),
    ('postgres-executed', 'تكامل PostgreSQL مع restart', 'postgres-executed.exit'),
    ('network', 'البيانات العامة الحية، منفصلة', 'network.exit'),
    ('independent', 'Phase 1 المستقلة والأمن', 'independent.exit'),
    ('live-http', 'HTTP/TCP المستقلة', 'live-http.exit'),
    ('phase2-review', 'Phase 2 المستقلة', 'phase2-review.exit'),
    ('decimal-zero', 'signed zero الأصلية', 'decimal-zero.exit'),
    ('zero-acceptance', 'قبول الصفر السابق', 'zero-acceptance.exit'),
    ('phase3-review', 'Phase 3 الأصلية', 'review_database/phase3-review.exit'),
    ('phase3-followup', 'متابعة Phase 3', 'followup_database/phase3-followup.exit'),
    ('phase3-collection', 'حدود جودة الجمع', 'collection_database/phase3-collection.exit'),
    ('remediation', 'إصلاحات الحتمية السابقة', 'remediation_database/remediation.exit'),
    ('decimal-stored', 'هوية البيانات المخزنة', 'decimal_stored_database/decimal-stored.exit'),
    ('migration-backfill', 'backfill والتراجع الذري', 'migration_database/migration-backfill.exit'),
    ('determinism', 'ملف P3A-01 الأصلي', 'determinism_database/determinism.exit'),
    ('lossless', 'مصفوفة الدقة والسياقات السابقة', 'lossless_database/lossless.exit'),
    ('boundaries', 'فحوص الحفظ والحدود الجديدة', 'boundaries_database/boundaries.exit'),
    ('container-remediation', 'إعادة الحزم المعنية داخل Docker', 'docker-remediation-tests.exit'),
]


def parse(spec):
    stem, label, exit_file = spec
    cases = []
    for node in ET.parse(OUT / (stem + '.xml')).findall('.//testcase'):
        failure, error, skip = node.find('failure'), node.find('error'), node.find('skipped')
        status = 'FAIL' if failure is not None or error is not None else 'SKIP' if skip is not None else 'PASS'
        case = {'name': node.get('name'), 'classname': node.get('classname'), 'status': status, 'duration_seconds': float(node.get('time', '0'))}
        if failure is not None or error is not None:
            item = failure if failure is not None else error
            case.update(message=item.get('message'), evidence=item.text)
            if node.get('name') == EXPLORATORY_FAILURE:
                case['classification'] = 'reviewer_probe_assumed_undocumented_exception_wrapper_for_unsupported_input'
                case['mandatory_application_failure'] = False
        if skip is not None:
            case['reason'] = skip.get('message')
        cases.append(case)
    counts = {k: sum(c['status'] == k for c in cases) for k in ['PASS', 'FAIL', 'SKIP', 'BLOCKED']}
    return {'id': stem, 'name_ar': label, 'exit_code': int((OUT / exit_file).read_text().strip()), 'counts': counts, 'xml': str(OUT / (stem + '.xml')), 'cases': cases}


suites = [parse(s) for s in specs]
counts = {k: sum(s['counts'][k] for s in suites) for k in ['PASS', 'FAIL', 'SKIP', 'BLOCKED']}
assert counts == {'PASS': 1677, 'FAIL': 2, 'SKIP': 5, 'BLOCKED': 0}, counts
failures = [c for s in suites for c in s['cases'] if c['status'] == 'FAIL']
assert len(failures) == 2 and all(c['name'] == EXPLORATORY_FAILURE for c in failures)
assert all('Object of type Decimal is not JSON serializable' in c['message'] for c in failures)
assert all(s['exit_code'] == (1 if s['id'] in ['boundaries', 'container-remediation'] else 0) for s in suites)
docker = json.loads((OUT / 'docker-acceptance.json').read_text())
assert docker['acceptance'] == 'FAIL'  # Preserve the actual harness result.
assert [(c['name'], c['status']) for c in docker['checks'] if c['status'] != 'PASS'] == [('docker-remediation-tests', 'FAIL')]
assert docker['own_stack_removed']
verification = json.loads((OUT / 'final-verification.json').read_text())
environment = json.loads((OUT / 'environment.json').read_text())
commands = []
for source in [OUT / 'local-commands.json', *sorted(OUT.glob('**/postgres-disposable.json'))]:
    data = json.loads(source.read_text())
    for c in data if isinstance(data, list) else data['commands']:
        commands.append({**c, 'manifest': str(source.relative_to(OUT)), 'cwd': str(SNAP)})
commands.extend({**c, 'manifest': 'docker-acceptance.json', 'cwd': str(SNAP)} for c in docker['checks'])
commands.extend(verification['commands'])
original_names = ['test_canonical_config_does_not_collapse_a_distinct_accepted_threshold', 'test_persisted_configuration_replays_the_same_order_decision[sqlite]', 'test_persisted_configuration_replays_the_same_order_decision[postgres]']
original_results = []
for name in original_names:
    by_suite = {s['id']: c['status'] for s in suites for c in s['cases'] if c['name'] == name}
    assert by_suite == {'determinism': 'PASS', 'container-remediation': 'PASS'}, by_suite
    original_results.append({'name': name, 'results': by_suite})
deep = json.loads((OUT / 'deep-replay-state.json').read_text())
changed = subprocess.check_output(['git', 'diff', '--name-only', PREVIOUS, SHA], cwd=ROOT, text=True).splitlines()
(OUT / 'changed-files.json').write_text(json.dumps(changed, indent=2))
assert [p for p in changed if p.startswith('app/')] == ['app/backtest/config.py']
counts['executed'] = counts['PASS'] + counts['FAIL']
counts['selected'] = counts['executed'] + counts['SKIP']
result = {
    'title': 'Atlas AI — Phase 3 Final Independent Acceptance',
    'generated_at_utc': datetime.now(timezone.utc).isoformat(),
    'commit': SHA, 'previous_failing_commit': PREVIOUS, 'branch': verification['branch'],
    'overall_status': 'PASS', 'phase_3_accepted': True,
    'decision_basis': 'All documented mandatory requirements passed. Two actual pytest FAIL results are preserved: the same new reviewer diagnostic assumed StatementError for unsupported raw Decimal strategy parameters, while psycopg raises TypeError. The documented Strategy.parameters contract requires JSON serialisability. Supported exact-text nested parameters passed complete replay on both databases and in Docker.',
    'pytest_counts': counts,
    'host_counts': {'PASS': 1429, 'FAIL': 1, 'SKIP': 5, 'BLOCKED': 0, 'executed': 1430},
    'container_repeated_counts': {'PASS': 248, 'FAIL': 1, 'SKIP': 0, 'BLOCKED': 0, 'executed': 249},
    'counting_policy': 'Every final pytest result including diagnostic failures is counted. Docker repeats are explicit. Shell setup/migration gates are separate. No failure was converted into PASS, SKIP, or XFAIL.',
    'mandatory_application_failures': 0, 'reviewer_diagnostic_failures': 2,
    'implementation_files_changed': ['app/backtest/config.py'],
    'environment': environment, 'suites': suites, 'commands_and_checks': commands,
    'original_P3A_01_tests': original_results,
    'canonicalization': {'status': 'PASS', 'no_decimal_arithmetic': True, 'previous_matrix_values': 274, 'contexts': 30, 'precisions': [1, 6, 9, 28, 60], 'roundings': ['ROUND_HALF_EVEN', 'ROUND_FLOOR', 'ROUND_CEILING'], 'capitals': [0, 1], 'Emin': 0, 'Emax': 0, 'clamp': 1, 'traps': ['Inexact', 'Rounded', 'InvalidOperation'], 'flags_preserved': True, 'new_extreme_exponents': [-100000, 100000], 'long_coefficient_integer_digits': 10000},
    'nested_parameters': {'hashing_raw_decimals': 'PASS', 'supported_json_exact_text_replay_sqlite': 'PASS', 'supported_json_exact_text_replay_postgresql': 'PASS', 'container_replay': 'PASS', 'raw_decimal_database_persistence': 'UNSUPPORTED_BY_DOCUMENTED_CONTRACT', 'sqlite_exception': 'sqlalchemy.exc.StatementError wrapping TypeError', 'postgres_exception': 'TypeError: Object of type Decimal is not JSON serializable', 'reference': 'app/strategies/base.py:64'},
    'deep_precision_restart_replay': {'host': deep, 'container': json.loads((OUT / 'docker-deep-replay-state.json').read_text()), 'status': 'PASS'},
    'postgres': {'version': '16.10', 'disposable_only': True, 'project_integration_pass': 65, 'migrations': 'PASS', 'populated_backfill': json.loads((OUT / 'backfill-evidence.json').read_text()), 'expected_invalid_migration_exit': 1},
    'docker_infrastructure_status': 'PASS', 'docker_harness_raw_result': docker,
    'provenance_and_cleanup': verification,
    'remaining_mandatory_defects': [],
    'observations': [{'id': 'FA-N01', 'release_blocker': False, 'type': 'unsupported_input_and_reviewer_test_assumption', 'description': 'Raw Decimal objects hash correctly but cannot be persisted by the default JSON/JSONB serializers. The reviewer probe incorrectly required the SQLite StatementError wrapper on PostgreSQL. Tests and failures are preserved without modification.'}],
    'limitations': ['Fixed-point output length scales with exponent; resource use is not bounded by the canonicalizer.', 'JSON-ready strategy parameter payloads are required for storage; Decimal support in hashing is broader.', 'Previously documented Phase 2 hostile-context binding and SQLite ORM-only immutability remain unchanged.', 'Local Windows and Docker Linux executions were verified; no remote CI pass is claimed.'],
    'notification_sent': False, 'implementation_modified': False, 'independent_tests_modified': False, 'push_or_merge_performed': False, 'phase_4_started': False,
}
(ROOT / 'reports/QA_REPORT_PHASE3_FINAL_ACCEPTANCE.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
rows = '\n'.join(f"| {s['name_ar']} | {s['counts']['PASS']} | {s['counts']['FAIL']} | {s['counts']['SKIP']} | 0 | {s['exit_code']} | `{s['id']}.xml` |" for s in suites)
runners = ['local', 'disposable_postgres', 'review_postgres', 'followup_postgres', 'collection_postgres', 'remediation_postgres', 'decimal_stored_postgres', 'migration_postgres', 'determinism_postgres', 'lossless_postgres', 'boundaries_postgres', 'docker_acceptance']
runner_commands = '\n'.join(f'.venv/Scripts/python.exe reports/evidence/phase3_final_acceptance/run_{n}.py' for n in runners)
original_rows = '\n'.join(f"| `{name}` | PASS | PASS |" for name in original_names)
report = f'''# Atlas AI — Phase 3 Final Independent Acceptance

## 1. القرار التنفيذي

**Overall: PASS — Phase 3 مقبولة وفق معاييرها الموثقة عند الالتزام أدناه.**

أُعيدت المراجعة فعليًا في لقطة ومجلد أدلة جديدين. جميع اختبارات المراجع السابقة بقيت ناجحة دون تعديل، بما فيها حالات **P3A-01 الثلاث الأصلية**. لم يظهر عيب إلزامي متبقٍ في الدقة أو الهوية أو الحفظ أو إعادة التجربة.

**أعداد pytest الفعلية: 1677 PASS، و2 FAIL، و5 SKIP، و0 BLOCKED.** نُفذت 1679 حالة، والمحدد 1684. تشمل الأعداد إعادة 249 حالة داخل Docker: 248 PASS و1 FAIL. على المضيف: 1429 PASS و1 FAIL و5 SKIP.

**تفسير FAIL والقبول:** الإخفاقان هما الحالة التشخيصية الجديدة نفسها في بيئتين. فحص المراجع افترض أن PostgreSQL يغلف رفض كائن Decimal خام في `StatementError` كما يفعل SQLite؛ الفعلي `TypeError`. الإدخال خارج عقد `Strategy.parameters()` الذي يشترط JSON-serialisable. هذا افتراض غير موثق في فحص QA، وليس كسرًا لمعيار Phase 3. بقي الاختبار ونتيجته وexit=1 محفوظين دون تعديل أو تحويل إلى SKIP/PASS. مسار المعاملات المتداخلة المدعوم بنصوص عشرية دقيقة نجح في الحفظ وإعادة التجربة على المحركين وفي الحاوية. التفاصيل في القسم 6.

**البنية التحتية PASS** للبناء والصحة والترحيلات والاستمرارية. نتيجة runner Docker الخام **FAIL** لأن أمر pytest يتضمن الفحص التشخيصي المذكور؛ لا يصف هذا التقرير ذلك الأمر بأنه ناجح. قرار الإصدار مبني على المعايير الإلزامية الموثقة، لا على اختراع شرط لتوحيد نوع استثناء إدخال غير مدعوم.

## 2. النسخة والمقارنة وسلامة الأدلة

- **SHA المختبر بالضبط:** `{SHA}`.
- الفرع: `fix/phase1-qa-remediation`.
- المقارنة مع النسخة الفاشلة: `{PREVIOUS}`.
- قُرئت `reports/QA_REPORT_PHASE3_ACCEPTED.md` و`docs/QA_HANDOFF.md` و`docs/phase-3.md` و`app/backtest/config.py` وكل الاختبارات الدائمة الجديدة. نتائج handoff ليست دليل قبول؛ أُعيد التنفيذ مستقلًا.
- **ملف الإنتاج الوحيد المتغير: `app/backtest/config.py`، في `canonical_decimal_text()` عند السطر 126.** الفرق أزال `normalize()`/تنسيق Decimal تحت سياق حسابي، واستبدلهما بقراءة `as_tuple()` ومعالجة الأرقام والأس وبناء النص. بقية تغييرات المصدر وثائق و61 حالة regression دائمة، وقد نجحت الحالات الـ61.
- لم تتغير دوال الحفظ أو إعادة البناء أو حساب hash أو محرك التنفيذ أو الترحيلات بين الالتزامين. الأثر المقصود هو دقة النص الذي تستعمله هذه المسارات.
- نُفذت الاختبارات من `reports/phase3_final_acceptance_snapshot` المستخرجة بـ`git archive` عند SHA المحدد. تحقق ختامي من **110 بصمات ملفات مصدر** ومسار الاستيراد، ومن عدم تعديل ملفات التطبيق والوثائق والاختبارات المتتبعة.
- نسخ المراجع السابقة **18/18 مطابقة بايتًا وبصمةً** للنسخة التي قُبلت في الجولة السابقة. ملف الحدود الجديد منفصل؛ لم يُعدل بعد فشله التشخيصي. لا حذف أو إضعاف لأي اختبار.
- البيئة: Windows/Python **3.11.9**، PostgreSQL **16.10** مؤقت، Python **3.12.14** داخل Docker. الإصدارات ومسار الاستيراد في `environment.json`، وإصدار Docker/Compose في سجلاتهما.

**الأدلة الجديدة:** [phase3_final_acceptance]({OUT.as_posix()}).
**النتائج الآلية:** [QA_REPORT_PHASE3_FINAL_ACCEPTANCE.json]({(ROOT / 'reports/QA_REPORT_PHASE3_FINAL_ACCEPTANCE.json').as_posix()}).
حُفظ التقرير السابق دون استبداله، ونسخة منه داخل الأدلة باسم `previous-QA_REPORT_PHASE3_ACCEPTED.md/.json`. أسماء الأدلة المختصرة التالية نسبية إلى مجلد هذه الجولة.

## 3. نتائج الاختبارات الفعلية

| الحزمة | PASS | FAIL | SKIP | BLOCKED | exit | الدليل |
|---|---:|---:|---:|---:|---:|---|
{rows}
| **الإجمالي عبر البيئتين** | **1677** | **2** | **5** | **0** | — | — |

المشروع نفسه **949 PASS** = 877 افتراضيًا +65 integration +7 network. لا تُحسب الاستبعادات بالـmarkers أو SKIP نجاحًا. الحالات الخمس المتخطاة حراس SQLite السابقة: ثلاثة للتزامن في Phase 2، واثنان للـtrigger والتزامن في Phase 3؛ نُفذت نظائر PostgreSQL ونجحت.

ملفات المراجع الموجودة قبل هذه الجولة بقيت **1653 PASS و5 SKIP** عبر البيئتين. أضاف ملف الحدود 26 تنفيذًا: **24 PASS و2 FAIL تشخيصيين**. الأعداد لا تجمع كل قيمة من مصفوفة Decimal كاختبار مستقل، ولا تضم أوامر الإعداد والتنظيف كحالات pytest.

**Ruff PASS**: `All checks passed!`، exit=0. **pip check PASS** محليًا وداخل الصورة: `No broken requirements found.`، exit=0. اختبارات HTTP/TCP **5 PASS**. البيانات العامة الحية **7 PASS** في تشغيل منفصل؛ لا تعتمد عليها اختبارات المنطق الحتمية.

### الأوامر الدقيقة والأدلة

شُغلت من `C:\\Users\\ABDULRAHMAN\\AiBot` البرامج التالية، وهي محفوظة مع كل مدخلات subprocess:

```powershell
{runner_commands}
.venv/Scripts/python.exe reports/evidence/phase3_final_acceptance/final_verify.py
```

أوامر pytest الأساسية من مجلد اللقطة:

```text
python -m pytest --junitxml=../evidence/phase3_final_acceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase3_final_acceptance/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase3_final_acceptance/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase3_final_acceptance/network.xml
python -m pytest ../evidence/phase3_final_acceptance/test_final_determinism.py -c pyproject.toml --junitxml=../evidence/phase3_final_acceptance/determinism.xml
python -m pytest ../evidence/phase3_final_acceptance/test_lossless_canonical.py -c pyproject.toml --junitxml=../evidence/phase3_final_acceptance/lossless.xml
python -m pytest ../evidence/phase3_final_acceptance/test_final_acceptance_boundaries.py -s -c pyproject.toml --junitxml=../evidence/phase3_final_acceptance/boundaries.xml
python -m ruff check .
python -m pip check
```

المتوقع للمسارات الإلزامية: assertions ناجحة وخروج 0؛ الفعلي مطابق. الملف التشخيصي الجديد أعاد **12 passed, 1 failed، exit=1**، وبقي ذلك ظاهرًا. داخل الحاوية: **248 passed, 1 failed، exit=1**. خروج runner الخارجي بـ0 يعني اكتمال التسجيل والتنظيف، وليس نجاح كل أوامره الداخلية.

الأوامر الكاملة، بمسارات Python/Docker المطلقة وأكواد الخروج، في `local-commands.json` و`postgres-disposable.json` وكل `*_database/postgres-disposable.json` و`docker-acceptance.json` والـJSON النهائي. لكل حزمة سجل وXML وملف `.exit`.

## 4. P3A-01 الأصلي — PASS

أُعيد الملف الأصلي `test_final_determinism.py` دون تعديل: **95/95 PASS**. نتائج الحالات التي كانت تفشل:

| الحالة | المضيف | Python 3.12 داخل Docker |
|---|---|---|
{original_rows}

استخدمت التجارب `A=Decimal("10")` و`B=Decimal("10." + "0"*59 + "1")`:

- A وB مختلفان عدديًا؛ A canonical=`10`، وB canonical=`10.000000000000000000000000000000000000000000000000000000000001`.
- config_hash مختلف؛ عند notional=10 يُنفذ A كـ`FILLED`، ويبقى B كـ`SKIPPED_MIN_NOTIONAL`.
- حفظ B في JSON/JSONB وإعادة بناء BacktestConfig لا يقربانه؛ تظل القيمة B بالضبط، ويبقى قرار replay متخطى، وتساوي بصمته بصمة B الأصلية.
- إعادة التشغيل الفعلية لا تغير هذه النتيجة، محليًا وداخل Docker.

في تجربة restart المستقلة، كانت بصمة A `{deep[0]['config_hash']}`، وبصمة B `{deep[1]['config_hash']}`؛ وبصمة البيانات المشتركة `{deep[0]['dataset_fingerprint']}`. بقي القرار مختلفًا مع البيانات نفسها، وبقي الرصيد النهائي 20 لـA و10 لـB في سيناريو الأسعار 10/10/20. الأدلة: `deep-replay-state.json` و`lossless_database/deep-replay-*.log` ونظائر Docker.

## 5. صحة canonicalization واستقلال السياق — PASS

المراجعة اليدوية والاختبار الأصلي لفحص AST أثبتا أن canonicalizer لا يقوم بحساب Decimal: يقرأ `is_finite()` و`as_tuple()` فقط، ثم يعالج قائمة digits وأسًا صحيحًا ويبني النص. لا normalize أو quantize أو unary plus على Decimal، ولا جمع/طرح/ضرب/قسمة عليه، ولا تنسيق يعتمد على سياق المستدعي. زيادة الأس الصحيح وضرب النص بالأصفار ليسا حساب Decimal. الإصلاح لا يعتمد على رفع precision.

المصفوفة الأصلية **274 قيمة ×30 سياقًا** بقيت ناجحة: prec=1/6/9/28/60، وHALF_EVEN/FLOOR/CEILING، وcapitals=0/1؛ مع Emin=Emax=0 وclamp=1 وtraps لـInexact/Rounded/InvalidOperation وflags سابقة لـFloatOperation/Rounded. بقي النص والبصمة والسياق وflags/traps دون تغير. عدد ملف المصفوفة **62 PASS** محليًا وفي الحاوية.

شمل التحقق التكافؤ `10/10.0/1E+1`، والصفر `0/-0/0.0/-0.0`، و`0.00000001/1E-8`، والأصفار اللاحقة، وفروقًا بعد 60 و100 منزلة، ومعاملات طويلة وإشارات سالبة. لكل قيمة صالحة في المصفوفة تحقق `Decimal(canonical(v)) == v` دون فقد دقة أو تصادم بين قيم مختلفة.

الفحص الجديد وسّع الحدود إلى **أسين ±100000**، موجبًا وسالبًا، وإلى **10000 خانة صحيحة** مع كسر وأصفار لاحقة، ومعامل كله أصفار بطول 500 رقم وأسس مختلفة. بقيت الإشارة السالبة لغير الصفر، والموضع العشري والدقة صحيحين حتى تحت precision=1 وEmin/Emax=0. أطول نص في حالات الأس طوله 100003 محارف؛ لم يقع فقد دقة أو إخفاق موارد في هذه الحدود المختبرة.

الـdict/list/tuple المتداخلة تستعمل السياسة نفسها في config_hash: التمثيلات العددية المتكافئة تعطي هوية واحدة، وتغيير قيمة عميقة من B إلى A يغيّرها. النص ثابت بين Python 3.11 و3.12 في الاختبارات المنفذة.

## 6. SQLite/PostgreSQL والمعاملات المتداخلة

### المسار المدعوم — PASS

أُنشئت استراتيجية مستقلة لها قيم Decimal داخل dict/list/tuple، تشمل B و`1+1e-100` و`1E-8` وصفرًا موقّعًا. وفق عقد الاستراتيجية، أعادت `parameters()` تلك القيم كنصوص عشرية دقيقة داخل بنية JSON؛ قارنت الاختبارات بصمة هذه البنية ببصمة المعاملات Decimal الأصلية فكانت متساوية.

على **كل من SQLite وPostgreSQL** جرى الحفظ ثم commit ثم إغلاق Session وفتح Session جديدة، وتحميل JSON/JSONB الفعلي، وإعادة بناء BacktestConfig والاستراتيجية من القيم المخزنة ثم إعادة التجربة. نجحت حالات A وB الأربع، وأُعيدت داخل Docker أيضًا. تطابقت:

- الإعدادات الفعلية وكل الأرقام المتداخلة دون تقريب؛
- config_hash وdataset_fingerprint؛
- قرارات الأوامر والصفقات وكامل BacktestResult والمقاييس؛
- مع اختلاف experiment_id الجديد فقط كما يقتضي الحفظ دون استبدال النتائج القديمة.

الدليل: `test_nested_decimal_strategy_json_storage_and_full_replay` بمعاملات المحركين وA/B، و`boundaries_database/boundaries.log` الذي يسجل أربع نتائج `full_replay: PASS`.

### FA-N01 — حد إدخال موثق وخطأ افتراض في فحص المراجع، وليس عيب إصدار

**الإجراء:** أعادت استراتيجية اختبار كائنات Decimal الخام داخل `parameters()` مباشرة، ثم استُدعيت `run_experiment(..., persist=True)` على القاعدتين.

**العقد:** [app/strategies/base.py]({(ROOT / 'app/strategies/base.py').as_posix()}:64) يشترط: `Must be JSON-serialisable`. كائن Decimal الخام لا يحقق هذا العقد، رغم دعم config_hash له. [app/backtest/repository.py]({(ROOT / 'app/backtest/repository.py').as_posix()}:128) يمرر `strategy_parameters` إلى JSON دون تطبيق canonicalizer عليها تلقائيًا.

**الفعلي:** الحفظ الخام غير مدعوم؛ SQLite أعاد StatementError وفي داخله TypeError، وPostgreSQL أعاد TypeError مباشرة: `Object of type Decimal is not JSON serializable`. توقع فحص QA الجديد الغلاف نفسه على المحركين، لذلك فشل فرع PostgreSQL محليًا وفي الحاوية. التوقع الخاص بنوع الغلاف ليس شرطًا في عقد Atlas؛ لا نضيفه كمانع إصدار.

**الشفافية:** النتيجة **FAIL** في XML وأكواد الخروج محفوظة؛ لم يُعدل الاختبار بعد التشغيل، ولم يوسّع catch لتحويله إلى PASS. لا ندّعي نجاح حفظ Decimal الخام. فحص SQLite أكد rollback دون صفوف جزئية؛ لا يُنسب assertion نفسه إلى فرع PostgreSQL لأنه توقف عند نوع الاستثناء غير المتوقع.

**التوصية غير الإلزامية:** توضيح الفرق بين قدرة hasher وعقد payload في وثائق استراتيجية المستخدم. لا حاجة لتغيير canonicalizer بسبب هذه الملاحظة، ولا تُعاد بها فتح P3A-01.

## 7. استمرار إصلاحات Phase 1/2/3 — PASS

| الجانب | الدليل الحالي |
|---|---|
| P3R-01 وحكم الفجوات | اختبارات الحكم الدقيق والسياقات والنص البشري للنسبة PASS |
| P3R-02 وتحميل Decimal المخزن | SQLite/PostgreSQL والبصمة تحت سياقات مقيدة PASS |
| P3R-03 الأصلي | capitals والتمثيلات المتكافئة والبصمات PASS |
| look-ahead وتوقيت T→T+1 | الاختبارات الأصلية وقيود زمن إغلاق الإشارة PASS |
| walk-forward/warm-up | التحقق من كل شريحة وعزلها PASS |
| المحاسبة والرسوم والانزلاق والمقاييس | الحالات اليدوية والحتمية PASS |
| عدم قابلية تعديل النتائج | ORM واختبارات PostgreSQL triggers الفعلية PASS |
| Phase 1 | 74 حالة مستقلة، بالإضافة إلى HTTP/TCP، PASS |
| Phase 2 | 42 حالة رئيسية و4 signed-zero و34 قبول، PASS؛ 3 SKIP SQLite معلنة |
| P3A-01 | الحالات الثلاث الأصلية والنص والبصمة وإعادة التجربة PASS |

لم يُعاد فتح عيب سبق قبوله دون دليل جديد. لا تغيير في تنفيذ Phase 1 أو Phase 2 في هذا الالتزام.

## 8. PostgreSQL 16 والترحيلات والاستمرارية — PASS

استُخدمت عناقيد مؤقتة خاصة بالمراجعة، بمجلدات ومنافذ loopback جديدة وكلمات مرور اصطناعية. لم يُستخدم خادم المستخدم أو قاعدة إنتاج. ضُبط **DATABASE_URL وATLAS_TEST_DATABASE_URL معًا** على القاعدة نفسها، لأن backfill يستدعي Alembic في subprocess.

```text
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

جميع مراحل الترحيل الإيجابية exit=0. اختبار backfill حافظ على **42 أمرًا عبر 14 timeframe** خلال دورتين، منها 14 أمرًا expired؛ ونجحت قيود SQLSTATE 23514 ومنع التعديل 23001. اختبار بيانات قديمة غير صالحة أعاد exit=1 عمدًا ثم أثبت rollback ذريًا؛ هذا متوقع في الحالة السلبية `atomic-upgrade-expected-rejection` ولا يمثل فشل ترحيل صالح.

حُفظت تجربتا A/B ثم نُفذ **pg_ctl restart فعليًا**، وأُعيد التحميل وإعادة التجربة. السجل أكد `reloaded_and_replayed: 2` و`same_decisions_orders_trades_metrics_full_result: true`. اختبارات PostgreSQL الأصلية **65 PASS** تشمل restart الاختياري، إضافة إلى الاختبارات المستقلة ونجاح الحفظ المتداخل المدعوم.

## 9. Docker

**البناء والتشغيل والقبول البنيوي PASS. نتيجة pytest المركبة داخل الصورة FAIL بسبب FA-N01 فقط.**

الصورة `{docker['image']}` من اللقطة المثبتة؛ مشروع Compose `{docker['project']}`. الأوامر:

```text
docker build --no-cache --progress=plain -t {docker['image']} .
docker run --rm {docker['image']} pip check
docker compose --project-name {docker['project']} --file C:\\Users\\ABDULRAHMAN\\AiBot\\reports\\phase3_final_acceptance_snapshot\\docker-compose.yml up -d --build --wait --wait-timeout 180
```

| التحقق | النتيجة |
|---|---|
| البناء النظيف والتبعيات | PASS؛ 59 حزمة Linux تطابق lock دون انحراف |
| pip check والاستيراد | PASS، exit=0 |
| غير root | PASS؛ المستخدم atlas |
| صحة Compose وPostgreSQL وAPI | PASS؛ الخدمتان healthy وhealth/ready ناجحان |
| migrations up/check/down/up | PASS |
| Phase 2 collector | PASS؛ جمع 5 ثم جمع مكرر يحفظ 0 ويحسب 5 duplicates |
| المحاكاة الحتمية ومنع تعديل النتائج | PASS؛ تجربتان متطابقتان ورفض 6 UPDATE/DELETE |
| P3A-01 الأصلي في Python 3.12 | PASS؛ الحالات الثلاث والنص الدقيق والبصمات المختلفة |
| persist→restart→reload→replay | PASS؛ A filled وB skipped، وكامل النتائج والبصمات محفوظ |
| المعاملات المتداخلة وفق عقد JSON | PASS على SQLite/PostgreSQL |
| أمر pytest شامل الفحص التشخيصي الجديد | **FAIL: 248 passed, 1 failed، exit=1**؛ FA-N01 |
| السجلات وحدود المحاكاة | PASS؛ بيانات الاعتماد الاصطناعية غائبة، وdry_run_only=true وlive_trading_supported=false |
| التنظيف | PASS؛ أزيل مشروع Compose وvolumes الخاصة به فقط |

السجل الخام يحتوي **48 PASS و1 FAIL** من 49 سجل أوامر/تحقق. حُفظت قيمة `docker-acceptance.json: acceptance=FAIL` كما صدرت. البند الفاشل الوحيد `docker-remediation-tests`؛ بقية الاختبارات الأصلية داخله ناجحة بحسب XML.

## 10. الأمن والقيود

واجهات Atlas المدعومة للمعلومات العامة لا تعرض create_order أو cancel_order أو withdraw أو transfer أو fetch_balance/fetch_positions، ولا بيانات اعتماد exchange. فُحص ذلك محليًا وداخل الصورة. Freqtrade غير مثبت. ccxt الأساسي ليس sandbox لشيفرة Python تعسفية؛ لا تُقدّم هذه المراجعة ادعاءً أوسع من الواجهة الموثقة.

بقيت اختبارات حماية السجلات وDSNs وBearer وbytes والاستثناءات ناجحة. جرى فحص كلمة مرور Docker الاصطناعية في السجلات و/info قبل وبعد restart دون تسرب. اختبارات الشبكة السبعة نجحت وقت التنفيذ؛ لا تضمن توفر المزود لاحقًا ولا تُستخدم بدل اختبار المنطق ببيانات مضبوطة.

القيود الموثقة باقية: طول fixed-point يتناسب مع الأس، وExactDecimal/SignedExactDecimal عند الكتابة تحت سياق متطرف لهما حدود Phase 2 السابقة، وimmutability في SQLite تعتمد على ORM، والمحاكاة spot/long-only لرمز واحد دون partial fills أو intrabar. لا تتحول هذه الحدود إلى متطلبات إصدار جديدة. كذلك حفظ معاملات Decimal الخام خارج عقد JSON كما أثبت القسم 6، وليس نجاحًا ضمنيًا مستنتجًا من نجاح hashing.

لم يُشغّل CI بعيد في هذه الجولة ولم يُدّعَ نجاحه؛ الأدلة من Windows وDocker Linux المحليين المطلوبين.

## 11. بوابة القبول وحفظ الأدلة

**P3A-01 مغلق بالتحقق. جميع معايير Phase 3 الإلزامية الموثقة مُتحقق منها؛ قرار القبول النهائي PASS عند `{SHA}`.** لا إجراء تصحيحي إلزامي مطلوب من Claude لهذه الجولة.

لا يُخفي القرار إخفاقي أداة QA: هما مسجلان ضمن الأعداد وXML، ومفصولان عن العيوب التطبيقية بناءً على عقد الإدخال المكتوب ونجاح مسار JSON المدعوم. لا يُدّعى دعم حفظ معاملات خام غير قابلة لتسلسل JSON، أو نجاح أمر pytest الذي فشل.

حُفظت جميع ملفات الاختبارات والسجلات وXML والنسخة المصدرية وبصمات الأدلة. تحقق `final-verification.json` من تطابق ملفات الاختبارات السابقة وإيقاف **10 عناقيد PostgreSQL** الخاصة بهذه الجولة، ومن غياب حاويات وvolumes المشروع المؤقت وملف بيئته. لم تُمس قاعدة مستخدم موجودة.

لم يُرسل إشعار خارجي، ولم يُعدّل التنفيذ أو اختبار سابق، ولم يحدث push أو merge أو بدء Phase 4. توقفت المراجعة عند إصدار هذا التقرير.
'''
(ROOT / 'reports/QA_REPORT_PHASE3_FINAL_ACCEPTANCE.md').write_text(report, encoding='utf-8')
manifest = {str(p.relative_to(OUT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.rglob('*')) if p.is_file() and '__pycache__' not in str(p) and p.name != 'evidence-sha256.json'}
(OUT / 'evidence-sha256.json').write_text(json.dumps(manifest, indent=2))
print(json.dumps({'overall': result['overall_status'], 'pytest_counts': counts, 'docker_harness_raw': docker['acceptance'], 'evidence_files': len(manifest)}))
