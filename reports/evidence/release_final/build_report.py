import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
REPORTS = ROOT / "reports"
SNAPSHOT = REPORTS / "release_final_snapshot"
SHA = "485ff259f0ebff3485a6fea45e55cd16b8b667d8"
PREVIOUS = "e87d760e65205efb7751d930d74665b8ea03e48f"
PY = ROOT / ".venv/Scripts/python.exe"
P = f'& "{PY.as_posix()}" -m '
commands = {
    "project": P + "pytest --junitxml=../evidence/release_final/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/release_final/coverage.json",
    "independent": P + "pytest reports/qa_tests/test_independent.py ../evidence/release_final/test_release_edges.py ../evidence/release_final/test_additional_edges.py -c pyproject.toml --junitxml=../evidence/release_final/independent.xml",
    "live-http": P + "pytest ../evidence/release_final/test_live_http.py -c pyproject.toml --junitxml=../evidence/release_final/live-http.xml",
    "security": P + "pytest ../evidence/release_final/test_security_review.py -c pyproject.toml --junitxml=../evidence/release_final/security.xml",
    "postgres": P + "pytest -m integration -rs --junitxml=../evidence/release_final/postgres.xml",
    "ruff": P + "ruff check .",
    "pip-check": P + "pip check",
    "docker-pip-command": P + "pip install --no-cache-dir -r requirements.lock.txt --dry-run --no-index",
}
results, suites = [], {}
for suite in ["project", "independent", "live-http", "security", "postgres"]:
    cases = []
    for node in ET.parse(OUT / f"{suite}.xml").iter("testcase"):
        failure, skip, error = node.find("failure"), node.find("skipped"), node.find("error")
        status = "BLOCKED" if skip is not None else ("FAIL" if failure is not None or error is not None else "PASS")
        detail = skip if skip is not None else (failure if failure is not None else error)
        case = {"suite": suite, "name": node.attrib["name"], "classname": node.attrib.get("classname"),
                "status": status, "duration_seconds": float(node.attrib.get("time", 0)),
                "command": commands[suite], "cwd": SNAPSHOT.as_posix(),
                "evidence": f"reports/evidence/release_final/{suite}.xml",
                "detail": detail.attrib.get("message") if detail is not None else "All assertions passed"}
        cases.append(case)
        if suite != "postgres":
            results.append(case)
    suites[suite] = {key: sum(c["status"] == value for c in cases) for key, value in [("passed", "PASS"), ("failed", "FAIL"), ("blocked", "BLOCKED")]}
    suites[suite]["exit_code"] = int((OUT / f"{suite}.exit").read_text().strip())

manifest = []
with zipfile.ZipFile(OUT / "source.zip") as archive:
    for path in archive.namelist():
        if path.endswith("/"):
            continue
        git_bytes = subprocess.check_output(["git", "show", f"{SHA}:{path}"], cwd=ROOT)
        actual = (SNAPSHOT / path).read_bytes()
        assert git_bytes.replace(b"\r\n", b"\n") == actual.replace(b"\r\n", b"\n"), path
        manifest.append({"path": path, "sha256": hashlib.sha256(actual).hexdigest()})
(OUT / "source-manifest.json").write_text(json.dumps(manifest, indent=2))

preserved = {}
for path in ["reports/QA_REPORT.md", "reports/QA_REPORT_FINAL.md", "reports/QA_REPORT_RELEASE.md", "reports/QA_REPORT_RELEASE.json", "reports/qa_tests/test_independent.py", "reports/evidence/release/test_additional_edges.py", "reports/evidence/release/test_release_edges.py", "reports/evidence/release/test_live_http.py"]:
    actual = (ROOT / path).read_bytes()
    git_bytes = subprocess.check_output(["git", "show", f"{SHA}:{path}"], cwd=ROOT)
    assert actual.replace(b"\r\n", b"\n") == git_bytes.replace(b"\r\n", b"\n"), path
    preserved[path] = hashlib.sha256(actual).hexdigest()
for name in ["test_live_http.py", "test_release_edges.py", "test_additional_edges.py"]:
    assert (OUT / name).read_bytes() == (REPORTS / "evidence/release" / name).read_bytes()
for entry in json.loads((OUT / "preexisting-log-hashes.json").read_text(encoding="utf-8-sig")):
    assert hashlib.sha256(Path(entry["Path"]).read_bytes()).hexdigest().upper() == entry["Hash"]
    preserved[entry["Path"]] = entry["Hash"].lower()
(OUT / "preserved-artifact-hashes.json").write_text(json.dumps(preserved, indent=2))

six = [r for r in results if r["suite"] == "independent" and r["name"].startswith("test_credentials_in_serialized_text_are_redacted")]
assert len(six) == 6 and all(r["status"] == "PASS" for r in six)
summary = {"release_decision": "FAIL", "executed_tests": sum(c["status"] != "BLOCKED" for c in results),
           "passed_tests": sum(c["status"] == "PASS" for c in results),
           "failed_tests": sum(c["status"] == "FAIL" for c in results),
           "blocked_automated_tests": sum(c["status"] == "BLOCKED" for c in results),
           "blocked_docker_gates": 2, "blocked_total": 17,
           "open_findings": 2, "critical_findings": 0, "previous_six_regressions_passed": True,
           "ci_executed": False}
assert (summary["executed_tests"], summary["passed_tests"], summary["failed_tests"], summary["blocked_automated_tests"]) == (297, 292, 5, 15)
findings = [
    {"id": "RF-01", "related_issue": "R-01 / F-02", "severity": "High",
     "title": "رابط DSN مضمن بعنوان IPv6 يتجاوز الحجب والبوابة النهائية",
     "locations": ["app/redaction.py:276", "app/redaction.py:279", "app/redaction.py:364"],
     "test": "test_final_output_contains_no_credential", "parameters": ["event-embedded-url", "field-embedded-url", "stdlib-embedded-url", "exception-embedded-url"],
     "input": "database failed: postgresql+psycopg://atlas:prefix QA_LAST_SYNTHETIC_CREDENTIAL@[::1]:5432/atlas",
     "expected": "حجب كلمة المرور أو suppression للنص كاملًا في القنوات الأربع.",
     "actual": "السر الاصطناعي يظهر كاملًا في الحدث والحقل المتداخل وstdlib وtraceback. أربع حالات FAIL.",
     "cause": "_HOST_AFTER_AT لا يطابق النقطتين داخل [::1]. يستخدمه كل من محدد URL وcontains_credential_marker، فلا يزيل الأول السر ولا ترفضه البوابة اللاحقة؛ يشتركان في نقطة العمى نفسها.",
     "fix": "استخدم تحليلًا صحيحًا لسلطة URL بما يشمل IPv6، واجعل بوابة الكشف أوسع وأشد تحفظًا من آلية الاستبدال. عند وجود userinfo ملتبس لا تمرر النص كما هو. اختبر المخرج النهائي في القنوات الأربع."},
    {"id": "RF-02", "related_issue": "R-01 / F-02", "severity": "High",
     "title": "تحويل bytes متداخلة إلى نص بعد الحجب يعيد كشف السر",
     "locations": ["app/redaction.py:437", "app/redaction.py:452", "app/redaction.py:454", "app/observability.py:124"],
     "test": "test_nested_serialized_bytes_are_safe_after_json_rendering", "parameters": [],
     "input": "logger.warning('upstream_failed', details={'response_body': json.dumps({'password': SECRET}).encode('utf-8')})",
     "expected": "حجب أو استبعاد القيمة قبل إخراج JSON النهائي؛ لا يظهر SECRET في log sink.",
     "actual": "المخرج يحتوي details.response_body كنص b'{\"password\": \"QA_LAST_SYNTHETIC_CREDENTIAL\"}'. حالة FAIL واحدة.",
     "cause": "redact_value لا يعالج bytes، فيعيدها كما هي. UnicodeDecoder لا يفك القيم داخل القواميس المتداخلة. JSONRenderer يحولها لاحقًا إلى repr بعد آخر مرحلة حجب؛ بذلك يتم تجاوز sanitizer كله.",
     "fix": "طبّع أنواع الحقول إلى أنواع JSON آمنة قبل التنقيح أو استبعد الأنواع غير المدعومة، وفك bytes بنهج محافظ ثم أعد التحليل والحجب عند أي عمق. لا تسمح لتحويل repr في renderer بإضافة نص لم يمر بالتحقق."},
]
environment = json.loads((OUT / "environment.json").read_text())
coverage = json.loads((OUT / "coverage.json").read_text())["totals"]
data = {"title": "Atlas AI — Final Independent QA", "language": "ar", "generated_at": datetime.now(timezone.utc).isoformat(),
        "tested_commit": SHA, "previous_tested_commit": PREVIOUS, "branch": "fix/phase1-qa-remediation",
        "summary": summary, "r01_status": "الحالات الست الأصلية PASS؛ معالجة المصدر تحسنت؛ إغلاق خطر التسريب ككل مرفوض بسبب RF-01 وRF-02.",
        "findings": findings, "tests": results, "suites": suites, "commands": commands,
        "execution_cwd": SNAPSHOT.as_posix(), "environment": environment, "coverage": coverage,
        "source_archive_sha256": hashlib.sha256((OUT / "source.zip").read_bytes()).hexdigest(),
        "preserved_artifact_hashes": preserved, "notification": {"configured": False, "sent": False, "delivery_confirmed": False}}
(REPORTS / "QA_REPORT_RELEASE_FINAL.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

md = ["# Atlas AI — Final Independent QA Report", "", "## 1. القرار التنفيذي", "",
      "**Release decision: FAIL — الإصدار غير معتمد.**", "",
      "الحالات الست السابقة لـR-01 نجحت دون تعديل، وكذلك جميع اختبارات المشروع السابقة. المعالجة الجديدة تحسن السبب عند مصدر أخطاء قاعدة البيانات: تُرجع رمز خطأ ثابتًا بدل رسالة driver. لكن الفحص المستقل للمخرج النهائي كشف مسارين متبقيين لتسريب الأسرار: IPv6 داخل DSN مضمن، وbytes داخل حقل متداخل تتحول إلى نص بعد الحجب. لا يمكن إغلاق خطر التسريب بالكامل.", "",
      "**297 اختبارًا منفذًا: 292 PASS و5 FAIL. المحجوب 17: 15 اختبار PostgreSQL وبوابتان لـDocker.** الفشل يمثّل عيبين High، لا خمسة عيوب مستقلة؛ لا Critical مثبت. وجود حالات فشل فعلية يجعل القرار FAIL وليس BLOCKED فقط. لا موافقة على الدمج أو اكتمال المرحلة الأولى.", "",
      "## 2. النسخة والنطاق وحفظ الأدلة", "",
      f"- **Git SHA:** `{SHA}`.", f"- **المقارنة مع:** `{PREVIOUS}` وتقرير `reports/QA_REPORT_RELEASE.md`.",
      "- **الفرع:** `fix/phase1-qa-remediation`؛ Phase 1 — Foundation v0.1.0. قرئ `docs/QA_HANDOFF.md` بالكامل وفُحصت تغييرات المصدر والاختبارات وCI.",
      f"- **البيئة:** {environment['platform']}؛ Python {environment['python']}؛ `.venv` الموجودة؛ SQLite مؤقتة فقط. لم تُثبت أو تُرقَّ حزم.",
      f"- **لقطة التنفيذ:** `{SNAPSHOT.as_posix()}`؛ المصدر المؤرشف `reports/evidence/release_final/source.zip`؛ تحقق تطابقه مع SHA المذكور بعد تطبيع LF/CRLF، والبصمات في `source-manifest.json`.",
      "- **المقارنة:** `implementation.diff` و`changed-files.txt` تحت مجلد الأدلة الجديد.",
      "- **حالة العمل عند البداية:** كان `reports/evidence/release/tcp-server.log` و`tcp-server-restarted.log` معدلين قبل بدء المراجعة. لم أعدلهما أو أسترجعهما؛ وثقت الحالة وبصمتيهما في `initial-status.txt` و`preexisting-log-hashes.json` وتحققت من بقائهما كما كانا.",
      "- **سلامة الاختبارات:** شغلت نسخًا مطابقة بايتًا من اختبارات الحواف والاختبارات الإضافية وTCP في المجلد الجديد، دون إضعاف أو حذف. بقيت التقارير والاختبارات الأصلية بلا تغيير؛ `preserved-artifact-hashes.json` يوثقها. نسخ اختبار TCP تكتب سجلات هذه الجولة فقط بجوارها.",
      "- لا تعديل لتنفيذ Claude ولا commit أو merge نفذته هذه المراجعة.", "",
      "## 3. نتائج الاختبارات الفعلية", "",
      "| المجموعة | منفذ | PASS | FAIL | BLOCKED |", "|---|---:|---:|---:|---:|",
      "| مجموعة المشروع | 240 | 240 | 0 | 15 |",
      "| QA السابقة مجمعة: 15 + 7 + 8 | 30 | 30 | 0 | 0 |",
      "| HTTP/TCP السابقة | 5 | 5 | 0 | 0 |",
      "| فحص الأمن المستقل الجديد | 22 | 17 | 5 | 0 |",
      "| إجمالي الحالات الآلية الفريدة | **297** | **292** | **5** | **15** |",
      "| Docker build وstartup | 0 | 0 | 0 | **2** |", "",
      "إجمالي الحالات الآلية المحددة 312 = 297 منفذة + 15 محجوبة. تشغيل PostgreSQL منفصلًا تخطى الحالات الـ15 نفسها؛ لا تعد مرتين. Ruff وpip check وفحص pip فحوص أدوات إضافية لا تدخل عدد pytest. CI لم ينفذ، ولا يدخل هذه الأعداد بوصفه مجموعة اختبارات إضافية ناجحة.", "",
      f"تغطية المشروع {coverage['covered_lines']}/{coverage['num_statements']} = {coverage['percent_covered']:.2f}%، يعرضها pytest مقربة إلى 92%. تحذير Starlette/AnyIO الخاص بـTestClient ليس فشلًا. لا تساوي التغطية ضمان أمن جميع المخرجات.", "",
      "## 4. حالة R-01 وتقييم معالجة السبب", "",
      "| جزء المراجعة | النتيجة |", "|---|---|",
      "| الحالات الست السابقة: repr وJSON escaped وDSN ذي المسافة، في logs/exceptions | **PASS: الست جميعًا**؛ منفذة ضمن independent.xml |",
      "| مصدر خطأ قاعدة البيانات | **PASS**: الاختبار المستقل جعل __str__ للاستثناء يرمي AssertionError؛ check_database_connection أعاد رمزًا ثابتًا دون قراءة الرسالة |",
      "| Python repr/JSON متداخل/حقول structured/Bearer في القنوات الأربع | **PASS ضمن المدخلات المختبرة**؛ 16 حالة جديدة |",
      "| DSN مضمن بعنوان IPv6 | **FAIL** عبر event وfield وstdlib وexception؛ RF-01 |",
      "| nested bytes تحمل JSON ببيانات اعتماد | **FAIL** عند الإخراج النهائي؛ RF-02 |", "",
      "**التقييم:** تغير الكود أكثر من مجرد إضافة regex: أصبح تحليل البنى موجودًا، وأُزيل نص driver من مسار الصحة، وأضيفت محاولة suppression. هذه إصلاحات حقيقية أثبتها التنفيذ. مع ذلك يبقى logger.exception قناة نصية، والبوابة تعتمد على كاشف URL ذي قيود مشتركة مع المزيل، ولا تتحقق من النص الذي يضيفه renderer من أنواع غير معالجة. لذلك تُعد الحالات الأصلية مصححة، لكن إغلاق R-01/F-02 باعتباره ضمانًا لحجب السجلات ما زال غير مقبول.", "",
      "## 5. العيوب الجديدة المثبتة", ""]
for finding in findings:
    md += [f"### {finding['id']} — {finding['title']}", "", f"- **Severity:** {finding['severity']}.",
           "- **المواضع:** " + "، ".join(f"`{loc}`" for loc in finding["locations"]) + ".",
           f"- **السبب:** {finding['cause']}", f"- **المتوقع:** {finding['expected']}", f"- **الفعلي:** {finding['actual']}",
           "- **المدخل الاصطناعي:**", "", "```text", finding["input"], "```", "",
           "**إعادة الإنتاج:** داخل مجلد اللقطة، نفذ الاختبار التالي. الأمر الفردي يعيد حالات نفذت بالفعل ضمن مجموعة security؛ لا يعد تشغيلًا إضافيًا في الإحصاء.", "",
           "```powershell", P + "pytest ../evidence/release_final/test_security_review.py -c pyproject.toml -vv -k " + ('"embedded-url"' if finding["id"] == "RF-01" else '"nested_serialized_bytes"'), "```", "",
           "الاختبارات تهيئ JSON logging إلى StringIO، وتؤكد أن المخرج غير فارغ ثم تبحث عن العلامة الاصطناعية في النص النهائي. RF-01 يكرر المدخل عبر الرسالة والحقل المتداخل وstdlib وRuntimeError مسجل بـlogger.exception؛ RF-02 يضع JSON bytes في details.response_body ثم يفحص إخراج JSONRenderer.", "",
           f"**الإصلاح المطلوب:** {finding['fix']}", "",
           "**الأدلة:** `reports/evidence/release_final/security.log` و`security.xml`، وملف إعادة الإنتاج `test_security_review.py`. لم تستخدم بيانات اعتماد حقيقية، ولم يثبت تسرب سر حقيقي في تشغيل المستخدم؛ النتيجة تثبت تسريب المدخلات الاصطناعية من واجهة التسجيل.", ""]
md += ["## 6. الأوامر المنفذة والأدلة", "", f"مجلد العمل: `{SNAPSHOT.as_posix()}`. ملفات `.exit` تحفظ خروج العملية قبل عرض سجلها. كل مجموعات الاختبارات نُفذت على المصدر المجمد نفسه.", ""]
for suite in ["project", "independent", "live-http", "security", "postgres", "ruff", "pip-check", "docker-pip-command"]:
    md += [f"**{suite}**", "", "```powershell", commands[suite], "```", ""]
    if suite in suites:
        r = suites[suite]
        actual = f"{r['passed']} PASS، {r['failed']} FAIL، {r['blocked']} BLOCKED؛ exit={r['exit_code']}"
        if suite == "postgres":
            actual += "؛ خروج 0 مع 15 skipped لا يثبت تنفيذ PostgreSQL"
    else:
        code = (OUT / f"{suite}.exit").read_text().strip()
        actual = ("All checks passed!" if suite == "ruff" else "No broken requirements found." if suite == "pip-check" else "Requirement already satisfied؛ الأمر صالح دون تنزيل أو تثبيت") + f"؛ exit={code}"
    md += [f"النتيجة: **{actual}**. الأدلة: `reports/evidence/release_final/{suite}.log`" + (f" و`{suite}.xml`." if suite in suites else "."), ""]
md += ["**الترحيلات والصحة وإعادة التشغيل:** fixture TCP السابق نفذ على SQLite مؤقتة:", "", "```powershell",
       P + "alembic upgrade head", P + "alembic check", P + "app.main", P + "alembic downgrade base", "```", "",
       "نجحت الترحيلات وcheck دون drift، ثم /health و/health/ready و/info عبر TCP حقيقي على loopback ومنفذ شاغر. نجح إيقاف عملية الاختبار وإعادة تشغيلها وعودة readiness. نجح أيضًا إثبات أن DRY_RUN_ONLY=false يرفض بدء العملية بـValidationError. لم يُنفذ أي downgrade على قاعدة مستخدم أو قاعدة غير مؤقتة.", "",
       "الأدلة: `http-migration-upgrade.log` و`http-migration-check.log` و`http-migration-downgrade.log` و`tcp-server.log` و`tcp-server-restarted.log` و`dry-run-only-startup.log` في المجلد الجديد. هذا ليس اختبار shutdown رشيق أو restart لـPostgreSQL أو container persistence.", "",
       "## 7. Docker وPostgreSQL وCI", "",
       "- **Docker build: BLOCKED.** لم يوجد docker executable عند محاولة `docker compose build`. لا صورة بنيت.",
       "- **Docker startup: BLOCKED.** لم يوجد executable عند محاولة `docker compose up -d`. لا حاويات أو صحة حاوية أو persistence اختبرت. الدليل `docker-availability.json`.",
       "- **PostgreSQL: BLOCKED.** لا psql في PATH ولا ATLAS_TEST_DATABASE_URL؛ الحالات الـ15 تخطت التنفيذ. لم تُختبر JSONB أو timestamptz أو CHECK أو pool recovery أو transaction isolation على الخادم الحقيقي.",
       "- **pip:** نجح الأمر من Dockerfile محليًا في وضع dry-run/no-index، ونجح pip check. مطابقة كل حزم lock مع البيئة المحلية بلا فروق موثقة في `lock-installed-comparison.json`. هذا لا يثبت تثبيتًا نظيفًا أو بناء Linux/Python 3.12.",
       "- **CI:** الملف الجديد `.github/workflows/ci.yml` موجود وراجعته ساكنًا؛ اختباراته الساكنة ضمن مجموعة المشروع نجحت. لم أشغّل workflow أو أدفع الفرع أو أفترض نجاح Actions. وجود حراس منع كل حالات skip لا يحوّل النتائج المحجوبة إلى PASS. تبقى تغطية خدمات CI غير منفذة في هذه المراجعة.", "",
       "## 8. السلامة والمخاطر وقرار الإصدار", "",
       "المحاكاة فقط محفوظة ضمن التنفيذ المختبر: رفض false، وعدم وجود مسارات طلبات مالية أو مفاتيح حساب تداول في المصدر، و/info يعرض dry_run_only=true وlive_trading_supported=false. فحص المصدر لا يظهر تنفيذ CCXT/create_order/place_order/withdraw. لم تستخدم حسابات موثقة أو أوامر مالية في المراجعة.", "",
       "القيود المستمرة: /info بلا مصادقة ومقيد محليًا افتراضيًا؛ readiness تثبت اتصالًا لا إصدار المخطط؛ audit append-only بالاتفاق؛ lock بلا hashes وصورة الأساس غير مثبتة digest؛ لا CVE scan؛ لا تحقق Linux أو Python 3.12 أو Docker/PostgreSQL محليًا. البيانات الاصطناعية داخل السجلات ليست أسرار مستخدم. النص العاري بلا بنية أو دلالة اعتماد خارج الضمان المعلن، لكن RF-01 وRF-02 يحتويان DSN أو مفتاح password واضحًا، فلا يندرجان تحت هذا الاستثناء.", "",
       "**Release Gate = FAIL.** الحالات الست القديمة أُصلحت، لكن العيبين المثبتين يمنعان اعتماد الإغلاق الأمني. يلزم إصلاح RF-01/RF-02، واجتياز اختبارات المخرج النهائي دون إضعافها، ثم إرفاق SHA ثابت جديد ونتائج PostgreSQL/Docker الفعلية على بيئة اختبار مؤقتة. حتى بعد إصلاح الأمن، لا يستحق الإصدار الكامل PASS مع بوابات البنية التحتية غير المنفذة.", "",
       "## 9. حفظ التقرير والإشعار", "",
       "حُفظ `reports/QA_REPORT_RELEASE_FINAL.md` و`reports/QA_REPORT_RELEASE_FINAL.json`، والأدلة تحت `reports/evidence/release_final/`. أُبقي التنفيذ والاختبارات السابقة والتعديلات الموجودة مسبقًا كما هي. لم أدمج فروعًا أو أعدّل كود المنتج.", "",
       "**Telegram غير مهيأ وغير مفعّل؛ لم يُرسل إشعار ولا يوجد ادعاء تسليم.** اكتملت المراجعة المستقلة عند هذا الحد.", ""]
(REPORTS / "QA_REPORT_RELEASE_FINAL.md").write_text("\n".join(md), encoding="utf-8")
print(json.dumps(summary))
print("Verified snapshot files:", len(manifest))
