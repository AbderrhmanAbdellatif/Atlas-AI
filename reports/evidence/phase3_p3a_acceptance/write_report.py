"""Compile independently executed XML/command evidence into the acceptance report."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
SNAP = ROOT / 'reports/phase3_p3a_snapshot'
SHA = 'a1f593d131112942cb0364d771431eb99c6a8b40'
PREVIOUS = '3cf97a4cdeed1d6832a895484e126f306ca57b13'
assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip() == SHA

SPECS = [
    ('project', 'المشروع الافتراضي', 'project.exit'),
    ('postgres-executed', 'PostgreSQL الأصلي، مع restart', 'postgres-executed.exit'),
    ('network', 'البيانات العامة الحية، منفصلة', 'network.exit'),
    ('independent', 'Phase 1 المستقلة والأمن', 'independent.exit'),
    ('live-http', 'HTTP/TCP المستقلة', 'live-http.exit'),
    ('phase2-review', 'Phase 2 المستقلة', 'phase2-review.exit'),
    ('decimal-zero', 'signed zero الأصلية', 'decimal-zero.exit'),
    ('zero-acceptance', 'مصفوفة قبول الصفر السابقة', 'zero-acceptance.exit'),
    ('phase3-review', 'Phase 3 المستقلة الرئيسية', 'review_database/phase3-review.exit'),
    ('phase3-followup', 'Phase 3 المتابعة', 'followup_database/phase3-followup.exit'),
    ('phase3-collection', 'حدود جودة الجمع', 'collection_database/phase3-collection.exit'),
    ('remediation', 'اختبارات إصلاح الحتمية السابقة', 'remediation_database/remediation.exit'),
    ('decimal-stored', 'هوية البيانات المخزنة السابقة', 'decimal_stored_database/decimal-stored.exit'),
    ('migration-backfill', 'ترحيل البيانات والتراجع الذري', 'migration_database/migration-backfill.exit'),
    ('determinism', 'ملف المراجع الأصلي، وفيه P3A-01', 'determinism_database/determinism.exit'),
    ('lossless', 'مصفوفة الدقة والسياقات الجديدة', 'lossless_database/lossless.exit'),
    ('container-remediation', 'إعادة الحزم المعنية داخل Docker', 'docker-remediation-tests.exit'),
]


def parse_suite(stem, label, exit_file):
    cases = []
    for item in ET.parse(OUT / (stem + '.xml')).findall('.//testcase'):
        failed = item.find('failure')
        error = item.find('error')
        skipped = item.find('skipped')
        status = 'FAIL' if failed is not None or error is not None else 'SKIP' if skipped is not None else 'PASS'
        case = {'name': item.get('name'), 'classname': item.get('classname'), 'duration_seconds': float(item.get('time', '0')), 'status': status}
        if skipped is not None:
            case['reason'] = skipped.get('message', '')
        if failed is not None or error is not None:
            case['evidence'] = (failed if failed is not None else error).text
        cases.append(case)
    counts = {k: sum(c['status'] == k for c in cases) for k in ['PASS', 'FAIL', 'SKIP', 'BLOCKED']}
    return {'id': stem, 'name_ar': label, 'xml': str(OUT / (stem + '.xml')), 'exit_code': int((OUT / exit_file).read_text()), 'counts': counts, 'cases': cases}


suites = [parse_suite(*spec) for spec in SPECS]
counts = {k: sum(s['counts'][k] for s in suites) for k in ['PASS', 'FAIL', 'SKIP', 'BLOCKED']}
assert counts == {'PASS': 1653, 'FAIL': 0, 'SKIP': 5, 'BLOCKED': 0}
assert all(s['exit_code'] == 0 for s in suites)
docker = json.loads((OUT / 'docker-acceptance.json').read_text())
assert docker['acceptance'] == 'PASS' and len(docker['checks']) == 48
assert all(c['status'] == 'PASS' for c in docker['checks'])
verification = json.loads((OUT / 'final-verification.json').read_text())
environment = json.loads((OUT / 'environment.json').read_text())
commands = []
for source in [OUT / 'local-commands.json', *sorted(OUT.glob('**/postgres-disposable.json'))]:
    if 'reviewer_ast_initial' in str(source):
        continue
    data = json.loads(source.read_text())
    entries = data if isinstance(data, list) else data['commands']
    for command in entries:
        commands.append({**command, 'manifest': str(source.relative_to(OUT)), 'cwd': str(SNAP)})
for command in docker['checks']:
    commands.append({**command, 'manifest': 'docker-acceptance.json', 'cwd': str(SNAP)})
commands.extend(verification['commands'])
current_cases = {c['name']: c['status'] for s in suites if s['id'] != 'container-remediation' for c in s['cases']}
previous_failures = []
for path in [OUT.parent / 'phase3_accepted/determinism.xml', OUT.parent / 'phase3_final/remediation.xml', OUT.parent / 'phase3_final/decimal-stored.xml']:
    for case in ET.parse(path).findall('.//testcase'):
        if case.find('failure') is not None or case.find('error') is not None:
            name = case.get('name')
            assert current_cases[name] == 'PASS'
            previous_failures.append({'name': name, 'previous_xml': str(path), 'previous': 'FAIL', 'current': 'PASS'})
deep = json.loads((OUT / 'deep-replay-state.json').read_text())
changed = subprocess.check_output(['git', 'diff', '--name-only', PREVIOUS, SHA], cwd=ROOT, text=True).splitlines()
(OUT / 'changed-files.json').write_text(json.dumps(changed, indent=2))
code_changed = [p for p in changed if p.startswith('app/')]
assert code_changed == ['app/backtest/config.py']
new_test_names = [c['name'] for c in suites[0]['cases'] if 'p3a_01' in c['name']]
assert len(new_test_names) == 61

result = {
    'title': 'Atlas AI — Independent Phase 3 Acceptance Review',
    'generated_at_utc': datetime.now(timezone.utc).isoformat(),
    'commit': SHA, 'previous_tested_commit': PREVIOUS, 'branch': verification['branch'],
    'overall_status': 'PASS', 'phase_3_accepted': True,
    'counts': {**counts, 'executed': counts['PASS'] + counts['FAIL'], 'selected': sum(counts.values())},
    'host_counts': {'PASS': 1417, 'FAIL': 0, 'SKIP': 5, 'BLOCKED': 0, 'selected': 1422},
    'container_repeated_counts': {'PASS': 236, 'FAIL': 0, 'SKIP': 0, 'BLOCKED': 0},
    'counting_policy': 'Final suite executions only. Docker repeats are explicit. Shell/setup gates and individual assertions are excluded. The initial reviewer-only AST-checker false positive is preserved and disclosed separately, not an application failure.',
    'implementation_files_changed': code_changed, 'new_permanent_passing_cases': new_test_names,
    'environment': environment, 'suites': suites, 'commands_and_checks': commands,
    'previous_failures_verified': previous_failures,
    'defects': {'P3A-01': {'status': 'RESOLVED_VERIFIED', 'original_cases_passed': 3, 'original_suite_passed': 95, 'new_suite_passed': 62}, 'new_reproducible_defects': []},
    'canonicalization_matrix': {'values': 274, 'seeded_additional_values': 250, 'contexts': 30, 'precisions': [1, 6, 9, 28, 60], 'rounding': ['ROUND_HALF_EVEN', 'ROUND_FLOOR', 'ROUND_CEILING'], 'capitals': [0, 1], 'Emin': 0, 'Emax': 0, 'clamp': 1, 'traps': ['Inexact', 'Rounded', 'InvalidOperation'], 'preexisting_flags': ['FloatOperation', 'Rounded'], 'large_exponents': [-10000, 10000], 'result': 'PASS'},
    'deep_precision_replay': {'host': deep, 'container': json.loads((OUT / 'docker-deep-replay-state.json').read_text()), 'actual_restart_verified': True, 'full_result_equal_after_replay': True},
    'postgres': {'version': '16.10', 'disposable_only': True, 'project_integration_cases_passed': 65, 'migrations': 'PASS', 'populated_backfill': json.loads((OUT / 'backfill-evidence.json').read_text()), 'expected_invalid_migration_exit': 1},
    'docker': docker, 'final_provenance_and_cleanup': verification,
    'reviewer_checker_correction': {'initial': {'PASS': 61, 'FAIL': 1}, 'issue': "The newly written AST checker incorrectly classified boolean 'not value.is_finite()' as Decimal arithmetic.", 'correction': 'Restricted unary arithmetic detection to UAdd/USub/Invert; old regression tests and application unchanged.', 'final': {'PASS': 62, 'FAIL': 0}, 'preserved_evidence': str(OUT / 'reviewer_ast_initial')},
    'limitations': ['Fixed-point text length scales with exponent; finite test matrix is not an unlimited-resource proof.', 'Existing Phase 2 bind behavior under extreme caller contexts remains as documented; it is not altered by this canonicalizer change.', 'Nested Decimal strategy parameters verified for hash identity; this does not add support for arbitrary non-JSON objects in database payloads.', 'SQLite immutability is ORM-only; PostgreSQL triggers were executed.', 'Public API availability observed only at test time; full unit suite is independent of network.', 'No remote CI execution was claimed; acceptance is based on executed local Windows and Docker Linux gates.'],
    'notification_sent': False, 'implementation_modified': False, 'push_or_merge_performed': False, 'phase_4_started': False,
}
(ROOT / 'reports/QA_REPORT_PHASE3_ACCEPTED.json').write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')

rows = '\n'.join(f"| {s['name_ar']} | {s['counts']['PASS']} | {s['counts']['FAIL']} | {s['counts']['SKIP']} | {s['counts']['BLOCKED']} | {s['exit_code']} | `{s['id']}.xml` |" for s in suites)
prior_rows = '\n'.join(f"| `{c['name']}` | PASS |" for c in previous_failures)
runners = ['local', 'disposable_postgres', 'review_postgres', 'followup_postgres', 'collection_postgres', 'remediation_postgres', 'decimal_stored_postgres', 'migration_postgres', 'determinism_postgres', 'lossless_postgres', 'docker_acceptance']
run_commands = '\n'.join(f'.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/run_{name}.py' for name in runners)
report = f'''# Atlas AI — Independent Phase 3 Acceptance Report

## 1. القرار التنفيذي

**Overall: PASS — أوصي بقبول Phase 3 رسميًا عند الالتزام المختبر.**

أُغلق **P3A-01** بالتحقق المستقل: نجحت الحالات الثلاث التي كانت تفشل في ملف المراجع الأصلي، دون تعديل هذا الملف. يحتفظ التنفيذ الجديد بالحد `10 + 10^-60` كاملًا، ويُنتج له نصًا وبصمة مختلفين عن `10`. بقي اختلاف قرار التنفيذ محفوظًا بعد التخزين وإعادة تشغيل PostgreSQL وإعادة التحميل وإعادة التجربة، محليًا وداخل Docker.

**النتائج النهائية: 1653 PASS، و0 FAIL، و5 SKIP، و0 BLOCKED.** نُفذت 1653 حالة، وإجمالي الحالات المحددة 1658. يتضمن العدد **236 إعادة اختبار داخل الحاوية**؛ دون تكرار البيئة توجد **1417 PASS و5 SKIP**. لا تُحسب الحالات المتخطاة نجاحًا ولا تُجمع assertions داخل الحالة كاختبارات مستقلة.

**البنية التحتية PASS:** PostgreSQL 16، الترحيلات، البناء النظيف، الصحة، الاستمرارية وإعادة التجارب. نجحت سجلات تحقق Docker الـ48. لا يوجد عيب إلزامي متبقٍ قابل لإعادة الإنتاج ضمن نطاق المراجعة المحدد. لم يُعدّل التنفيذ، ولم يحدث push أو merge أو بدء Phase 4.

## 2. النسخة والنطاق واستقلالية الأدلة

- **SHA المختبر بالضبط:** `{SHA}`.
- الفرع: `fix/phase1-qa-remediation`؛ النسخة السابقة المختبرة: `{PREVIOUS}`.
- قُرئت `docs/phase-3.md` و`docs/QA_HANDOFF.md` و`reports/QA_REPORT_PHASE3_FINAL.md` والتقرير الذي كشف P3A-01. أُرشف تقرير القبول السابق وJSON قبل استبدالهما: `previous-QA_REPORT_PHASE3_ACCEPTED.md/.json` في مجلد أدلة هذه الجولة.
- روجع فرق الالتزام وكل الاختبارات الدائمة الجديدة. **ملف الإنتاج الوحيد المتغير هو `app/backtest/config.py`، والدالة المتغيرة `canonical_decimal_text()` عند السطر 126.** لم تتغير خوارزمية تنفيذ الأوامر أو الترحيلات أو سياسات البيانات أو واجهات الحفظ/التحميل/البصمة. تغيّرت الوثائق، وأُضيفت 61 حالة دائمة؛ نُفذت جميعها ونجحت.
- التنفيذ من لقطة ثابتة مستخرجة بـ`git archive` عند SHA المطلوب في `reports/phase3_p3a_snapshot`. تحقق ختامي من بصمات **110 ملفات** أصلية ومسار `app` المستورد أثبت استعمال هذه النسخة، ومن نظافة فرق ملفات التطبيق والاختبارات والوثائق المتتبعة.
- بقيت ملفات المراجع السابقة **17/17 مطابقة بايتًا وبصمة SHA-256** للنسخة السابقة ولـ`evidence-sha256.json` السابق. الدليل: `original-tests-verification.json`. اختبار Phase 1 المتتبع داخل اللقطة داخل تحقق المصدر أيضًا.
- أُضيفت اختبارات QA مستقلة فقط في مجلد الأدلة. ملاحظة تصحيح أداة الفحص الجديدة موضحة في القسم 11؛ لم تُعدّل اختبارات المراجع الأصلية أو اختبارات المطور.
- البيئة: Windows 10 build 26200، Python **3.11.9**، PostgreSQL **16.10** مؤقت؛ Docker Engine **29.8.0**، Compose **5.5.1**، Python **3.12.14** داخل الصورة. تفاصيل الحزم ومسار الاستيراد في `environment.json`.

**الأدلة:** [phase3_p3a_acceptance]({OUT.as_posix()}).
**النتائج الآلية الكاملة:** [QA_REPORT_PHASE3_ACCEPTED.json]({(ROOT / 'reports/QA_REPORT_PHASE3_ACCEPTED.json').as_posix()}).
جميع أسماء الأدلة المختصرة أدناه نسبية إلى هذا المجلد.

## 3. الاختبارات الفعلية وأكواد الخروج

| الحزمة | PASS | FAIL | SKIP | BLOCKED | exit | دليل pytest |
|---|---:|---:|---:|---:|---:|---|
{rows}
| **الإجمالي النهائي عبر البيئتين** | **1653** | **0** | **5** | **0** | — | — |

المشروع وحده **949 PASS** = 877 في التشغيل الافتراضي +65 PostgreSQL +7 network. الحالات المستبعدة بالـmarkers نُفذت في التشغيلات المنفصلة، دون عدّها مرتين. اختبار إعادة تشغيل PostgreSQL الاختياري نُفذ بالفعل؛ لا يُنقل تخطيه من نتيجة المطور إلى هذه النتيجة.

SKIP الخمسة حراس لهجة SQLite في الاختبارات السابقة: ثلاثة للتزامن في Phase 2، واثنان للـtrigger والتزامن في Phase 3. نجحت نظائر PostgreSQL المطلوبة. أسماء الحالات وأسباب تخطيها محفوظة في XML وJSON. لا يوجد فحص إلزامي متعذر التنفيذ.

Ruff: **PASS، exit=0، `All checks passed!`**. فحص التبعيات محليًا وداخل الصورة: **PASS، exit=0، `No broken requirements found.`**. تغطية التشغيل الافتراضي وحده 2679/2842 سطرًا، أي **94.26%**؛ ليست هذه نسبة تغطية مجمّعة لكل تشغيلات PostgreSQL والحاوية.

### الأوامر الدقيقة

من `C:\\Users\\ABDULRAHMAN\\AiBot` شُغلت البرامج المحفوظة التالية؛ كلها انتهت بـexit=0، وفُحصت نتائج أوامرها الداخلية أيضًا:

```powershell
{run_commands}
.venv/Scripts/python.exe reports/evidence/phase3_p3a_acceptance/final_verify.py
```

أوامر subprocess الفعلية، بالمسارات والمعاملات وأكواد الخروج، في `local-commands.json` و`postgres-disposable.json` وكل `*_database/postgres-disposable.json` و`docker-acceptance.json` وJSON النهائي. مدخلات أوامر `python -` داخل الحاوية محفوظة في runner وملفات Python المرافقة. لكل حزمة XML وسجل نصي وملف `.exit`.

الأوامر الأساسية، من مجلد اللقطة، وبمتغيرات قاعدة الاختبار التي ينشئها runner:

```text
python -m pytest --junitxml=../evidence/phase3_p3a_acceptance/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/phase3_p3a_acceptance/coverage.json
python -m pytest -m integration -rs --junitxml=../evidence/phase3_p3a_acceptance/postgres-executed.xml
python -m pytest -m network -rs --junitxml=../evidence/phase3_p3a_acceptance/network.xml
python -m pytest ../evidence/phase3_p3a_acceptance/test_final_determinism.py -c pyproject.toml --junitxml=../evidence/phase3_p3a_acceptance/determinism.xml
python -m pytest ../evidence/phase3_p3a_acceptance/test_lossless_canonical.py -c pyproject.toml --junitxml=../evidence/phase3_p3a_acceptance/lossless.xml
python -m ruff check .
python -m pip check
python -m alembic upgrade head
python -m alembic check
python -m alembic downgrade base
python -m alembic upgrade head
```

المتوقع لجميع أوامر الاختبار الإيجابي: نجاح assertions وخروج 0. الفعلي مطابق. اختبارات الشبكة شُغلت مع `ATLAS_ALLOW_NETWORK_TESTS=1`، وتشغيل PostgreSQL مع `ATLAS_PG_ALLOW_RESTART=1` على عنقود أنشأه المراجع فقط. لا تستخدم أوامر الترحيل هذه ضد قاعدة موجودة؛ runner يضبط `DATABASE_URL` و`ATLAS_TEST_DATABASE_URL` على القاعدة المؤقتة نفسها.

## 4. تحقق P3A-01 — PASS

كانت النسخة السابقة تستخدم `normalize()` تحت precision=60، فتُقرب حدًا مقبولًا إلى `10`؛ نتج تصادم config_hash وتغيّر قرار إعادة التجربة. الإصلاح يعالج السبب: لا توجد عملية Decimal حسابية أثناء بناء النص.

أُعيد **`test_final_determinism.py` الأصلي دون تعديل: 95 PASS، exit=0**، وكان 92 PASS و3 FAIL. الحالات الثلاث نفسها داخل Docker **PASS** أيضًا:

| الحالة الأصلية | النتيجة |
|---|---|
| `test_canonical_config_does_not_collapse_a_distinct_accepted_threshold` | PASS |
| `test_persisted_configuration_replays_the_same_order_decision[sqlite]` | PASS |
| `test_persisted_configuration_replays_the_same_order_decision[postgres]` | PASS |

إعادة الإنتاج المستقلة الحالية استخدمت `A=Decimal("10")` و`B=Decimal("10." + "0"*59 + "1")`، ورأس مال 10 ورسومًا وانزلاقًا صفرًا، مع قرار ENTER. **A != B**، والنصان مختلفان، والبصمتان مختلفتان؛ A ينفذ `filled` وB يبقى `skipped_min_notional`، قبل الحفظ وبعده.

| العنصر | A | B |
|---|---|---|
| النص canonical | `10` | `10.000000000000000000000000000000000000000000000000000000000001` |
| القرار | `filled` | `skipped_min_notional` |
| الرصيد النهائي في تجربة restart، بأسعار 10 ثم 10 ثم 20 | `20` | `10` |
| config_hash | `{deep[0]['config_hash']}` | `{deep[1]['config_hash']}` |

بصمة البيانات متساوية للتجربتين: `{deep[0]['dataset_fingerprint']}`. التغيير في القرار ناتج عن اختلاف الإعداد المقبول وحده. B قيمة إعداد محفوظة في JSON؛ لم تُحشر في حقل OHLCV ذي NUMERIC(38,18).

## 5. مراجعة الخوارزمية، الدقة والسياقات — PASS

فحص المصدر والـAST أثبت أن المسار يقرأ `is_finite()` و`as_tuple()`، ثم يعالج أرقام المعامل والأس كأعداد Python صحيحة ويبني سلسلة نصية. لا `normalize()` ولا `quantize()` ولا unary plus ولا جمع/طرح/ضرب/قسمة على قيمة Decimal، ولا وصول إلى سياق المستدعي أو تنسيق Decimal لإنتاج النص المقبول. جمع الأس وضرب النص بالأصفار عمليتان صحيحتان/نصيتان ولا تُقربان العدد.

ملف المراجع الجديد `test_lossless_canonical.py`: **62 PASS** محليًا وداخل الحاوية. يتضمن 30 حالة للسياقات، و30 حالة للبصمة المتداخلة، وفحص المصدر، ورفض non-finite دون تغيير flags.

اختُبرت **274 قيمة** داخل كل سياق: 24 قيمة حدودية صريحة و250 قيمة مولدة ببذرة ثابتة `319260`؛ لا يُضاف عدد المقارنات إلى عداد pytest. شملت المصفوفة:

- تكافؤ `10 / 10.0 / 1E+1` و`1000 / 1E+3` وكل أشكال الصفر الموقّع، بما فيها صفر بأس موجب/سالب كبير.
- اختلافات بعد 28 و60 و100 منزلة، و`1E-18` و`1E-60`، وأرقام ذات 120 خانة صحيحة و120 عشرية، وأصفار لاحقة وقيم موجبة وسالبة.
- أسس حتى `+10000/-10000`، وأرقام عشوائية حتى 179 خانة. قورنت النتائج بمرجع CPython fixed-point مستقل، وبالشرط المباشر `Decimal(text) == value`، وبغياب أي تصادم بين قيم مختلفة في المصفوفة.
- `NaN` و`sNaN` و±Infinity رُفضت بـValueError دون تغيير flags.

السياقات الثلاثون = prec **1/6/9/28/60** × **HALF_EVEN/FLOOR/CEILING** × capitals **0/1**؛ جميعها مع `Emin=Emax=0` و`clamp=1`، وtraps لـInexact/Rounded/InvalidOperation، وflags سابقة لـFloatOperation/Rounded. بقي النص والبصمة مطابقين للمرجع، ولم تتغير القيمة أو إعدادات السياق أو flags/traps. اختُبرت سلامة السياق بعد كل canonicalization، وعند نهاية تسلسل بناء الإعداد والبصمة.

اختُبرت Decimal داخل **dict/list/tuple متداخلة**: التمثيلات العددية المتكافئة لها الهوية نفسها، وتغيير قيمة عميقة من B إلى A يغيّر الهوية. `from_canonical(canonical(config))` استعاد الإعداد الدقيق. هذا تحقق لعقد الهوية؛ لا يضيف ادعاء دعم كائنات Python غير القابلة لتسلسل JSON في جميع حقول التخزين.

## 6. PostgreSQL والحفظ وإعادة التشغيل — PASS

استُخدمت عناقيد **PostgreSQL 16.10 مؤقتة منفصلة** بمجلدات ومنافذ loopback عشوائية، بكلمات مرور اصطناعية. لم يُستخدم خادم المستخدم الموجود أو قاعدة إنتاج. اختبارات المشروع الـ65 نجحت، بما فيها restart الاختياري، إضافة إلى اختبارات QA الأصلية على محرك PostgreSQL الحقيقي.

في اختبار مستقل إضافي حُفظت تجربتا A وB والتُزمت المعاملة، ثم نُفذ **`pg_ctl ... -m fast -w restart`** فعليًا. بعد إعادة التشغيل حُمّلت الصفوف الأصلية وأُعيد بناء BacktestConfig من JSON المخزن ثم شُغلت تجربتان جديدتان. النتيجة:

- بقاء كل قيمة canonical كاملة وconfig_hash وdataset_fingerprint دون تغيير.
- بقاء اختلاف A/B، وإعادة إنتاج الأوامر والصفقات والمقاييس وكامل payload للنتيجة مقارنة بالأصل؛ اختلف معرف التجربة الجديدة كما يقتضي الحفظ غير القابل للاستبدال.
- الدليل: `lossless_database/deep-replay-seed.log`، و`pg-restart.log`، و`deep-replay-verify.log`، و`deep-replay-state.json`. السجل النهائي: `reloaded_and_replayed: 2` و`same_decisions_orders_trades_metrics_full_result: true`.

**الترحيلات:** upgrade head → check → downgrade base → upgrade head نجحت. اختبار البيانات الموجودة أعاد دورتين، وحافظ على **42 أمرًا عبر 14 timeframe**، منها 14 أمرًا منتهيًا، مع توليد أزمنة إغلاق الإشارة الصحيحة. قيود SQLSTATE `23514` ومنع تعديل النتائج `23001` نجحت.

اختبار ترحيل بيانات قديمة غير صالحة أعاد exit=1 **كما هو متوقع**، ثم أكد التراجع الذري وعدم ترك schema جزئية. لذلك `atomic-upgrade-expected-rejection.exit=1` دليل نجاح الحالة السلبية، وليس إخفاق قبول مُخفى. الحالة نفسها في `migration-backfill.xml` PASS.

## 7. Docker — PASS

الصورة: `{docker['image']}`؛ مشروع Compose المنعزل: `{docker['project']}`. بُنيت من اللقطة المثبتة بالأمر:

```text
docker build --no-cache --progress=plain -t {docker['image']} .
docker run --rm {docker['image']} pip check
docker compose --project-name {docker['project']} --file C:\\Users\\ABDULRAHMAN\\AiBot\\reports\\phase3_p3a_snapshot\\docker-compose.yml up -d --build --wait --wait-timeout 180
```

جميع أكواد الخروج 0؛ الأوامر الكاملة بملف Docker التنفيذي المطلق محفوظة في `docker-acceptance.json`.

| بوابة Docker | النتيجة والدليل |
|---|---|
| البناء النظيف وتثبيت التبعيات | PASS؛ `docker-build.log`، مع مطابقة **59 حزمة Linux** للـlock دون انحراف |
| pip check والاستيراد | PASS؛ `docker-pip-check.log` و`docker-import.log` |
| تشغيل دون root | PASS؛ المستخدم `atlas` |
| Compose وصحة API وPostgreSQL | PASS؛ الخدمتان `healthy`، و`/health` و`/health/ready` ناجحان |
| الترحيل up/check/down/up | PASS؛ سجلات `docker-migrate-*` |
| جمع Phase 2 والصفر الموقّع | PASS؛ أول جمع حفظ 5، والتكرار حفظ 0 وحسب 5 duplicates؛ المقارنات والقيم باقية بعد restart |
| backtest حتمي والنتائج غير القابلة للتعديل | PASS؛ تجربتان لهما المقاييس والبصمات نفسها؛ رفض 6 محاولات SQL UPDATE/DELETE |
| اختبارات P3A-01 والمصفوفة الدقيقة | PASS؛ **236 passed** داخل الصورة، منها كل حالات الملف الأصلي والملف الجديد |
| تجربتا الدقة العميقة ثم restart/reload/replay | PASS؛ قاعدة منفصلة `atlas_qa_deep`، وقرارا `filled`/`skipped_min_notional` وبصماتهما ثابتة |
| الأمان والاستمرارية | PASS؛ dry_run_only=true وlive_trading_supported=false، وكلمة المرور الاصطناعية غائبة عن سجلات الخدمات و/info قبل وبعد restart |
| الإزالة بعد الفحص | PASS؛ `compose down -v --remove-orphans` للمشروع المؤقت فقط؛ لا حاويات أو volumes تخصه متبقية |

الأدلة الإضافية: `docker-deep-seed.log` و`docker-deep-replay.log` و`docker-deep-replay-state.json`، و`docker-phase3-persistence.log` الذي أكد بقاء **2 experiments / 4 orders / 2 trades** في قاعدة التجربة الأساسية. قواعد اختبارات الحذف والتزامن منفصلة عن قاعدة أدلة الاستمرارية.

## 8. استمرار الإصلاحات السابقة والأمن — PASS

| العيب السابق | التحقق الحالي |
|---|---|
| P3-01 | قرارات الاستراتيجية والمقاييس ثابتة عبر السياقات؛ الاختبارات الأصلية والدائمة PASS |
| P3R-01 | حكم فجوات البيانات بالأعداد الدقيقة مستقل عن السياق وعن النص البشري للنسبة؛ PASS |
| P3R-02 | تحميل OHLCV والبصمة من SQLite/PostgreSQL تحت السياقات المقيدة؛ PASS |
| P3R-03 | capitals والتمثيلات المتكافئة لا تغير config_hash؛ PASS |
| P3-02 | warm-up مفروض في كل شريحة walk-forward؛ PASS |
| P3-03 | رفض مدد الشموع غير الصحيحة وعدم تنفيذ ENTER/EXIT قبل إغلاق الإشارة؛ PASS |
| P3-04 | قضايا الجودة عند أول وآخر الفترة المطلوبة تؤخذ في الحكم؛ PASS |
| P3A-01 | نص canonical دون تقريب وهوية وحفظ وإعادة تجربة دقيقان؛ PASS |

بالإضافة إلى الحالات الثلاث أعلاه، أعيدت الحالات الست التي فشلت في مراجعة الحتمية السابقة؛ نتائجها الحالية:

| حالة فاشلة سابقًا | النتيجة الحالية |
|---|---|
{prior_rows}

حزم Phase 3 الأصلية بقيت **73 PASS و2 SKIP**. حزمة إصلاح الحتمية مع مسار البيانات المخزنة **77 PASS**، والملف الأصلي التالي **95 PASS**. لم يُفتح عيب مقبول سابقًا دون دليل جديد.

الأمن: اختبارات Phase 1 المستقلة **74 PASS** وفحوص HTTP/TCP **5 PASS**؛ بقيت الحماية من تسرب كلمات المرور وBearer وDSNs وbytes والاستثناءات في المخرجات النهائية. فحص الواجهة العامة محليًا وفي الصورة أكد غياب الطرق المعتمدة لوضع/إلغاء أوامر أو سحب/تحويل أموال أو قراءة رصيد/مراكز حساب، وغياب بيانات اعتماد exchange. Freqtrade غير مثبت. هذه نتيجة لواجهة Atlas المدعومة؛ المكتبة الأساسية ccxt ليست sandbox ضد شيفرة Python تعسفية.

اختبارات الشبكة العامة **7 PASS** وقت التشغيل؛ تُسجل توفر الخدمة الخارجي منفصلًا عن صحة التنفيذ. الاختبارات المحددة للمنطق تستعمل بيانات مضبوطة ولا تعتمد على اتصال المنصة.

## 9. العيوب المتبقية والقيود الموثقة

**لا عيب جديد قابل لإعادة الإنتاج ضمن حدود canonicalization/hash/persistence/replay، ولا خلل إلزامي متبقٍ يمنع القبول.**

حدود النتيجة، دون تحويلها إلى شروط إصدار جديدة:

1. طول النص fixed-point يتناسب مع الأس؛ اختُبرت ±10000، ولا يُدّعى ضمان موارد غير محدودة لكل أس ممكن. موثق في §10 من Phase 3.
2. ربط ExactDecimal/SignedExactDecimal عند الكتابة تحت Emax متطرف يبقى حدًا موثقًا من Phase 2. اختبارات SQLite الأصلية تمارس الحساب والهوية تحت السياق المقيد ثم تحفظ بالسياق المعتاد؛ PostgreSQL ومسارات canonical JSON اختُبرت أيضًا. لم يُغيّر هذا السلوك أو يُخفَ بتعديل الاختبارات.
3. منع التعديل المباشر بالـtriggers خاص بـPostgreSQL؛ SQLite يعتمد على ORM كما وثّق التصميم. اختبارات PostgreSQL الفعلية أُجريت ولم يُستنتج نجاحها من SQLite.
4. المحاكاة spot/long-only لرمز واحد، وتنفيذ market عند افتتاح الشمعة التالية، بلا partial fills أو intrabar أو تمويل أو بحث معاملات. ليست ميزات مطلوبة لهذه الجولة.
5. قضايا الجودة series-level بلا open_time تبقى خارج مطابقة الفترة كما ورد في الوثيقة. لا تغيّر لهذه السياسة في الالتزام الحالي.
6. اختبارات توفر API تمثل وقت التنفيذ فقط. لم تُشغّل GitHub Actions في هذه الجولة ولم يُدّعَ نجاح CI بعيد؛ أدلة القبول من تشغيل Windows وDocker Linux الفعليين المطلوبين.

## 10. بوابة القبول

| المعيار المطلوب | الحالة |
|---|---|
| تطابق الالتزام واستقلال اختبارات المراجع | PASS |
| canonicalization دون Decimal arithmetic ودون فقد الدقة | PASS |
| تكافؤ التمثيلات وتمييز القيم والبصمات عبر السياقات | PASS |
| حفظ وتحميل وإعادة تجربة دقيقة بعد restart فعلي | PASS |
| عدم تراجع إصلاحات الحتمية وجودة البيانات وتوقيت التنفيذ | PASS |
| suite كاملة وPhase 1/2/3 وRuff وpip check | PASS |
| PostgreSQL 16 والترحيلات والقيود والاستمرارية | PASS |
| Docker نظيف وصحة وأمان وإعادة تنفيذ الاختبارات المعنية | PASS |

**Phase 3 مقبولة عند `{SHA}`.** لا إجراء تصحيحي إلزامي مطلوب من Claude لهذه الجولة. قبول المرحلة لا يبدأ Phase 4 ولا ينفذ نشرًا أو دمجًا.

## 11. حفظ الأدلة وشفافية المنهج

اكتشف التشغيل الأول **خطأ في فاحص AST الجديد الذي كتبه المراجع لهذه الجولة**: عامل `not value.is_finite()` المنطقي عُدّ خطأ عملية Decimal حسابية، فكانت نتيجته 61 PASS و1 FAIL. صُحح تصنيف العمليات الأحادية الحسابية إلى UAdd/USub/Invert فقط؛ فحص منع Decimal arithmetic وبقية assertions لم يُحذفا. أُعيد الملف: **62 PASS** محليًا وداخل Docker.

لم يُعدّل ملف مراجع سابق أو تنفيذ للمطور. النسخة الأولية من هذا الفاحص الجديد وXML والسجل كاملًا محفوظة في `reviewer_ast_initial/`. الأعداد في القسم 3 تخص النتائج النهائية للنسخة الصحيحة من الفاحص، ولا تُخفي عيب تطبيق فاشل أو تُعد التشغيل الأول نجاحًا.

تحقق ختامي من إيقاف **10 عناقيد PostgreSQL أنشأتها هذه المراجعة**، بما فيها تشغيل الفاحص الأولي، ومن غياب ملفات postmaster.pid لها. أزيل مشروع Compose وvolumes التابعة له فقط، وحُذف ملف البيئة المؤقت من اللقطة. احتُفظ بصورة الاختبار وبالأدلة والتقارير وبصماتها. لم تُلمس قاعدة مستخدم موجودة.

لم يُرسل إشعار خارجي. حُفظ التقرير محليًا، وانتهت المراجعة دون تعديل التنفيذ أو push أو merge أو بدء المرحلة التالية.
'''
(ROOT / 'reports/QA_REPORT_PHASE3_ACCEPTED.md').write_text(report, encoding='utf-8')
manifest = {str(p.relative_to(OUT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.rglob('*')) if p.is_file() and '__pycache__' not in str(p) and p.name != 'evidence-sha256.json'}
(OUT / 'evidence-sha256.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
print(json.dumps({'status': 'PASS', 'counts': counts, 'report': str(ROOT / 'reports/QA_REPORT_PHASE3_ACCEPTED.md'), 'evidence_files': len(manifest)}))
