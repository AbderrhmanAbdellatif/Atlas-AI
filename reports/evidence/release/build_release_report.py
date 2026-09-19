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
SNAPSHOT = REPORTS / "release_snapshot"
SHA = "e87d760e65205efb7751d930d74665b8ea03e48f"
PREVIOUS = "da4533d2e5930e988074f50b4274df182bf3be4d"
PY = ROOT / ".venv/Scripts/python.exe"
P = f'& "{PY.as_posix()}" -m '
commands = {
    "project": P + "pytest --junitxml=../evidence/release/project.xml --cov=app --cov-report=term-missing --cov-report=json:../evidence/release/coverage.json",
    "independent": P + "pytest reports/qa_tests/test_independent.py --junitxml=../evidence/release/independent.xml",
    "edges": P + "pytest ../evidence/release/test_release_edges.py -c pyproject.toml --junitxml=../evidence/release/edges.xml",
    "live-http": P + "pytest ../evidence/release/test_live_http.py -c pyproject.toml --junitxml=../evidence/release/live-http.xml",
    "additional": P + "pytest ../evidence/release/test_additional_edges.py -c pyproject.toml --junitxml=../evidence/release/additional.xml",
    "postgres": P + "pytest -m integration -rs --junitxml=../evidence/release/postgres.xml",
    "ruff": P + "ruff check .",
    "pip-check": P + "pip check",
    "docker-pip-command": P + "pip install --no-cache-dir -r requirements.lock.txt --dry-run --no-index",
}
results, suites = [], {}
for suite in ["project", "independent", "edges", "live-http", "additional", "postgres"]:
    cases = []
    for node in ET.parse(OUT / f"{suite}.xml").iter("testcase"):
        failure, skip, error = node.find("failure"), node.find("skipped"), node.find("error")
        status = "BLOCKED" if skip is not None else ("FAIL" if failure is not None or error is not None else "PASS")
        detail = skip if skip is not None else (failure if failure is not None else error)
        case = {"suite": suite, "name": node.attrib["name"], "classname": node.attrib.get("classname"),
                "status": status, "duration_seconds": float(node.attrib.get("time", 0)),
                "command": commands[suite], "cwd": SNAPSHOT.as_posix(),
                "evidence": f"reports/evidence/release/{suite}.xml",
                "message": detail.attrib.get("message") if detail is not None else "All assertions passed"}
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
        snapshot_bytes = (SNAPSHOT / path).read_bytes()
        assert git_bytes.replace(b"\r\n", b"\n") == snapshot_bytes.replace(b"\r\n", b"\n"), path
        manifest.append({"path": path, "sha256": hashlib.sha256(snapshot_bytes).hexdigest()})
(OUT / "source-manifest.json").write_text(json.dumps(manifest, indent=2))

preserved = {}
for path in ["reports/QA_REPORT.md", "reports/QA_REPORT.json", "reports/QA_REPORT_FINAL.md", "reports/QA_REPORT_FINAL.json", "reports/qa_tests/test_independent.py", "reports/evidence/final/test_release_edges.py", "reports/evidence/final/test_live_http.py"]:
    actual = (ROOT / path).read_bytes()
    git_bytes = subprocess.check_output(["git", "show", f"{SHA}:{path}"], cwd=ROOT)
    assert actual.replace(b"\r\n", b"\n") == git_bytes.replace(b"\r\n", b"\n")
    preserved[path] = hashlib.sha256(actual).hexdigest()
for name in ["test_live_http.py", "test_release_edges.py"]:
    assert (OUT / name).read_bytes() == (REPORTS / "evidence/final" / name).read_bytes()
assert preserved["reports/qa_tests/test_independent.py"] == "93934131a3b8f534a869adf6b46ea980a351561a626e67dc22856944d1710122"
(OUT / "preserved-artifact-hashes.json").write_text(json.dumps(preserved, indent=2))

summary = {"release_decision": "FAIL", "ready_for_phase_2": False,
           "executed_tests": sum(c["status"] != "BLOCKED" for c in results),
           "passed_tests": sum(c["status"] == "PASS" for c in results),
           "failed_tests": sum(c["status"] == "FAIL" for c in results),
           "blocked_automated_tests": sum(c["status"] == "BLOCKED" for c in results),
           "blocked_docker_gates": 2, "blocked_total": 17,
           "open_findings": 1, "critical_findings": 0}
assert (summary["executed_tests"], summary["passed_tests"], summary["failed_tests"], summary["blocked_automated_tests"]) == (189, 183, 6, 15)
environment = json.loads((OUT / "environment.json").read_text())
coverage = json.loads((OUT / "coverage.json").read_text())["totals"]
prior = [
    {"id": "F-01", "status": "PASS — تم الإصلاح في النطاق المختبر", "evidence": "نجحت حالتا # و/ من اختبارات QA القديمة، واختبارات المشروع للأحرف الخاصة والترميز، واختبار مستقل إضافي لعدم تحول /info إلى 500 مع أقواس في DSN. لا نخلط هذا مع تسريب رابط داخل نص سجل، المصنف F-02."},
    {"id": "F-02", "status": "FAIL — إصلاح جزئي", "evidence": "نجحت صيغ الاقتباس المفرد وBearer والمسافات القديمة، لكن فشلت 6 حالات للتمثيل النصي للقواميس وJSON ذي الاقتباس المهروب وDSN ذي المسافة؛ في الرسائل والاستثناءات. انظر R-01."},
    {"id": "F-03", "status": "PASS — تم الإصلاح في النطاق المختبر", "evidence": "نجح اختبار Good/Bad السابق، واختبارات الفصل والكتابة والتخلص من المحرك في المشروع. اختبر QA أيضًا get_db عبر طلبات فعلية داخل TestClient، وأعاد كل تطبيق بيانات ملفه فقط ثم تحررت المحركات."},
    {"id": "F-04", "status": "PASS للصياغة؛ بناء الصورة BLOCKED", "evidence": "نجح الاختبار القديم وصار تنفيذ أمر pip المطابق للـDockerfile مع --dry-run --no-index يخرج 0. لم يُنفذ Docker build أو اختبار صورة Linux نظيفة."},
]
finding = {
    "id": "R-01", "previous_issue": "F-02", "severity": "High",
    "title": "تسريب بيانات اعتماد داخل النصوص المتسلسلة ورسائل الاستثناءات",
    "locations": ["app/redaction.py:75", "app/redaction.py:81", "app/redaction.py:245"],
    "cases": [
        {"shape": "python-dict-repr", "input": "repr({'password': 'QA_RELEASE_SYNTHETIC_SECRET'})", "cause": "نمط اسم المفتاح يسمح بالاقتباس المزدوج فقط؛ لا يتعرف على المفتاح المحاط باقتباس مفرد في repr."},
        {"shape": "json-escaped-quote", "input": "json.dumps({'password': 'prefix\"QA_RELEASE_SYNTHETIC_SECRET'})", "cause": "النمط لا يراعي الاقتباس المهروب داخل قيمة JSON، فينهي المطابقة مبكرًا ويترك بقية السر."},
        {"shape": "dsn-with-space", "input": "connection failed: postgresql+psycopg://atlas:prefix QA_RELEASE_SYNTHETIC_SECRET@localhost/atlas", "cause": "رابط مضمّن داخل جملة ليس URL كاملًا؛ مسار حجب النص لا يطابق المسافة في كلمة مرور DSN، فيُمرر السر."},
    ],
    "reproduction": ["شغل الاختبار test_credentials_in_serialized_text_are_redacted في reports/evidence/release/test_additional_edges.py داخل اللقطة.", "يهئ الاختبار JSON logging إلى StringIO ثم يمرر كل نص إلى logger.warning.", "يكرر كل نص داخل RuntimeError ثم logger.exception، ويتحقق من غياب العلامة الاصطناعية."],
    "expected": "اختفاء QA_RELEASE_SYNTHETIC_SECRET في الرسائل والاستثناءات الستة.",
    "actual": "تظهر العلامة في السجل في الحالات الست؛ فشل assertions موثق في additional.xml وadditional.log.",
    "fix": "تعامل مع مفاتيح Python repr وصيغ JSON ذات escapes والقيم المقتبسة بقواعد صحيحة، وعالج DSN المضمن وفق محلل قاعدة البيانات أو احجبه كاملًا عند الالتباس. اختبر المخرجات النهائية للرسائل والاستثناءات، ولا تعتمد على نجاح أمثلة password=value فقط.",
    "evidence": ["reports/evidence/release/additional.xml", "reports/evidence/release/additional.log"],
}
data = {"title": "Atlas AI — Phase 1 Release Verification", "language": "ar", "generated_at": datetime.now(timezone.utc).isoformat(),
        "tested_commit": SHA, "previous_tested_commit": PREVIOUS,
        "implementation_commit": subprocess.check_output(["git", "rev-parse", "20a2f8c"], cwd=ROOT, text=True).strip(),
        "branch": subprocess.check_output(["git", "branch", "--show-current"], cwd=ROOT, text=True).strip(),
        "summary": summary, "prior_defects": prior, "new_findings": [finding], "suites": suites,
        "commands": commands, "execution_cwd": SNAPSHOT.as_posix(), "tests": results,
        "environment": environment, "coverage": coverage,
        "source_archive_sha256": hashlib.sha256((OUT / "source.zip").read_bytes()).hexdigest(),
        "preserved_artifact_hashes": preserved,
        "notification": {"channel": "Telegram", "configured": False, "sent": False, "delivery_confirmed": False}}
(REPORTS / "QA_REPORT_RELEASE.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

md = ["# Atlas AI — Phase 1 Release Verification", "", "## 1. القرار التنفيذي", "",
      "**Release decision: FAIL. المرحلة الأولى غير جاهزة للاعتماد والانتقال الرسمي إلى Phase 2.**", "",
      "أعيدت الاختبارات باستقلالية على أحدث SHA. نجحت جميع الاختبارات السابقة للعيوب الأربعة، لكن توسيع الحالات عند حدود الإصلاح أثبت بقاء F-02: أسرار تظهر في نصوص سجلات واستثناءات بصيغ شائعة. لا يُغلق العيب لمجرد نجاح الأمثلة القديمة. F-01 وF-03 أُصلحا ضمن النطاق المختبر، وF-04 أُصلحت صياغة pip الخاصة به؛ بناء الصورة الفعلي محجوب.", "",
      "**189 اختبارًا منفذًا: 183 PASS و6 FAIL. المحجوب 17: 15 اختبار PostgreSQL وبوابتان لـDocker.** يوجد عيب مفتوح واحد High بست حالات إثبات؛ لا Critical مثبت. النتيجة FAIL بسبب فشل فعلي، لا BLOCKED فقط بسبب غياب البنية التحتية.", "",
      "لم أعدل تنفيذ Claude أو أضعف أو أحذف اختبارًا سابقًا، ولم أدمج الفرع. أضفت اختبارات QA وأدلة وتقارير فقط.", "",
      "## 2. النسخة وبيئة التنفيذ وحفظ الأدلة", "",
      f"- **SHA المختبر:** `{SHA}`.", f"- **التزام المعالجة الأساسي:** `{data['implementation_commit']}`؛ الالتزام التالي حدث إفصاح حفظ الأدلة.",
      f"- **النسخة السابقة للمقارنة:** `{PREVIOUS}`، وتقريرها `reports/QA_REPORT_FINAL.md`.",
      f"- **الفرع:** `{data['branch']}`؛ Phase 1 Foundation v0.1.0.",
      "- قُرئ `docs/QA_HANDOFF.md` وقورنت ادعاءات F1/F1b/F2/F3/F4 بالكود وبالتنفيذ الفعلي، لا بسجلات Claude وحدها.",
      f"- **البيئة:** {environment['platform']}، Python {environment['python']}، البيئة الموجودة `.venv`؛ SQLite مؤقتة قابلة للإتلاف فقط.",
      f"- **مجلد تشغيل اللقطة:** `{SNAPSHOT.as_posix()}`؛ الأرشيف `reports/evidence/release/source.zip`، وبصمات كل ملف في `source-manifest.json` بعد التحقق من مطابقته لـGit مع تطبيع LF/CRLF.",
      "- **المقارنة المحفوظة:** `reports/evidence/release/implementation.diff` و`changed-files.txt`.",
      "- شغلت نسخًا مطابقة بايتًا من اختبارات edge وTCP السابقة داخل مجلد الأدلة الجديد. لأن test_live_http.py يكتب بجوار نفسه، لم تُكتب هذه الجولة فوق سجلات `reports/evidence/final/`.",
      "- ملف الاختبارات الأول مطابق للبصمة `93934131a3b8f534a869adf6b46ea980a351561a626e67dc22856944d1710122`. ملفات التقارير والاختبارات السابقة لم تتغير؛ البصمات في `preserved-artifact-hashes.json`.",
      "- ملف التسليم يقر بأن Claude أعاد كتابة سجلي TCP القديمين في جولة سابقة. هذا قيد لسلسلة حفظ تلك الأدلة القديمة؛ المراجعة الحالية تستخدم سجلات جديدة مستقلة ولا تنسب سجلات Claude إلى تشغيل QA السابق.", "",
      "## 3. الاختبارات المنفذة والأعداد", "",
      "| المجموعة | منفذ | PASS | FAIL | BLOCKED |", "|---|---:|---:|---:|---:|",
      "| مجموعة المشروع الكاملة | 154 | 154 | 0 | 15 |",
      "| اختبارات QA الأولى، دون تعديل | 15 | 15 | 0 | 0 |",
      "| حالات F-01..F-04 السابقة، دون تعديل | 7 | 7 | 0 | 0 |",
      "| HTTP/TCP السابقة، دون تعديل | 5 | 5 | 0 | 0 |",
      "| حالات QA الإضافية لهذه الجولة | 8 | 2 | 6 | 0 |",
      "| إجمالي الحالات الآلية الفريدة | **189** | **183** | **6** | **15** |",
      "| Docker build وstartup | 0 | 0 | 0 | **2** |", "",
      "إجمالي الحالات الآلية المحددة 204؛ منها 15 لم تنفذ. أعيد استدعاء مجموعة integration منفصلة للتحقق من أسباب التخطي، ولا تُحسب الحالات نفسها مرتين. Ruff وpip check وفحص pip المباشر فحوص أدوات منفصلة، وليست حالات pytest إضافية.", "",
      f"التغطية: {coverage['covered_lines']}/{coverage['num_statements']} سطرًا = {coverage['percent_covered']:.2f}% (93% بالتقريب). التغطية العالية ليست إثباتًا لعدم تسرب الأسرار. تحذير Starlette/AnyIO المتعلق بـTestClient تكرر ولم يُصنف فشلًا.", "",
      "نجحت الإضافة المستقلة الخاصة بـget_db: أنشئ تطبيقان وملفان مؤقتان يحتوي كل منهما قيمة مميزة، ثم أعاد كل طلب القيمة الصحيحة من قاعدة تطبيقه، وتحررت المحركات بعد الإغلاق. نجحت أيضًا معالجة DSN يحتوي أقواسًا دون تسريب القيمة أو HTTP 500.", "",
      "## 4. حالة F-01 إلى F-04", "", "| العيب | الحالة | أدلة التنفيذ |", "|---|---|---|"]
for item in prior:
    md.append(f"| {item['id']} | {item['status']} | {item['evidence']} |")
md += ["", "تغيير نموذج المحرك إلى قاموس keyed settings استلزم تغيير تحقق project tests من `_engine` إلى `active_engine_count()`؛ راجعت ذلك بوصفه تغيير واجهة داخلية. تغير توقع حجب اسم المستخدم أيضًا إلى إبقائه؛ الاختبارات المستقلة غير المعدلة ما زالت تتحقق من عدم ظهور كلمات المرور. هذه المراجعة لا تصف تغيير توقع الاختبار نفسه بأنه دليل نجاح؛ اعتمدت التشغيل المستقل.", "",
       "## 5. العيب المتبقي والحالات الجديدة", "", "### R-01 — استمرار F-02: تسريب أسرار داخل نصوص متسلسلة", "",
       "- **الشدة:** High.", "- **المواضع:** `app/redaction.py:75` لنمط `_INLINE_SECRET`، و`:82` لنمط `_URL_USERINFO`، و`:251` لتطبيق scrubbing؛ راجع أرقام الأسطر في اللقطة المختبرة.",
       "- **الأثر:** احتمال وصول كلمات مرور إلى مخزن السجلات وtracebacks، خلاف معيار F2 الخاص بكلمات المرور في السجلات والاستثناءات. جميع الأسرار المستعملة هنا مصطنعة؛ لم يثبت تسرب سر حقيقي.", "",
       "| الحالة | كيفية توليد المدخل | سبب الفشل |", "|---|---|---|"]
for case in finding["cases"]:
    md.append(f"| {case['shape']} | `{case['input']}` | {case['cause']} |")
md += ["", "**إعادة الإنتاج الدقيقة:**", "",
       "1. افتح مجلد اللقطة المذكور في القسم 2.",
       "2. نفذ الأمر أدناه؛ هو اختبار QA جديد لا يغير التطبيق، ويستخدم StringIO وأسرارًا اصطناعية فقط.", "",
       "```powershell", P + 'pytest ../evidence/release/test_additional_edges.py -c pyproject.toml -k "credentials_in_serialized_text" -vv', "```", "",
       "3. لكل صيغة، يسجل الاختبار رسالة warning، ثم في حالة منفصلة يرفع RuntimeError بالنص نفسه ويستدعي logger.exception.",
       "4. المتوقع: غياب `QA_RELEASE_SYNTHETIC_SECRET` من السجل. الفعلي: ظهورها في الحالات الست، وFAIL موثق في `additional.log` و`additional.xml`.", "",
       "هذه ليست حالة سر عارٍ بلا أي دلالة: المدخل يحتوي مفتاح password أو DSN واضحًا. إفصاح التسليم عن كون الحجب heuristic لا يبرر اعتبار هذه الصيغ الشائعة محمية. إصلاح الاقتباسات يحتاج فهم escapes وحدود القيم؛ استبدال نمط جزئي آخر دون اختبار المخرجات النهائية قد يبقي المشكلة.", "",
       "**المطلوب من Claude:** دعم مفاتيح repr المقتبسة، وJSON ذي الاقتباسات المهروبة، وروابط DSN المضمنة في الجمل التي تحتوي كلمات مرور ذات مسافات، أو حجبها بالكامل عند الالتباس. حافظ على الاختبارات السابقة وأضف الحالات الست كاختبارات انحدار. لا تطبع credentials أصلًا عندما تكفي بيانات تشخيص غير سرية.", "",
       "## 6. الأوامر الفعلية والأدلة", "",
       f"كل أوامر المجموعات أدناه نُفذت في `{SNAPSHOT.as_posix()}`. ملفات `.exit` تحفظ خروج العملية قبل عرض السجل. أمثلة -k في قسم العيب هي أوامر إعادة إنتاج فرعية للحالات التي نُفذت ضمن المجموعة، وليست تشغيلًا إضافيًا محسوبًا.", ""]
for suite in ["project", "independent", "edges", "live-http", "additional", "postgres", "ruff", "pip-check", "docker-pip-command"]:
    md += [f"**{suite}**", "", "```powershell", commands[suite], "```", ""]
    if suite in suites:
        r = suites[suite]
        actual = f"{r['passed']} PASS، {r['failed']} FAIL، {r['blocked']} BLOCKED؛ exit={r['exit_code']}"
        if suite == "postgres":
            actual += "؛ خرج 0 مع 15 skipped، وليس نجاح PostgreSQL"
    else:
        code = int((OUT / f"{suite}.exit").read_text().strip())
        actual = ("All checks passed!" if suite == "ruff" else "No broken requirements found." if suite == "pip-check" else "Requirement already satisfied لجميع الاعتماديات المثبتة؛ لا خطأ صياغة ولا تنزيل أو تثبيت") + f"؛ exit={code}"
    md += [f"الفعلي: **{actual}**. الدليل: `reports/evidence/release/{suite}.log`" + (f" و`{suite}.xml`." if suite in suites else "."), ""]
md += ["**الترحيلات والخادم الحقيقي:** fixture الاختبار السابق نفذ الأوامر التالية على SQLite مؤقتة، وبدأ الخادم على loopback ومنفذ شاغر:", "",
       "```powershell", P + "alembic upgrade head", P + "alembic check", P + "app.main", P + "alembic downgrade base", "```", "",
       "نجحت upgrade/check/downgrade بلا drift على SQLite. أعادت /health و/health/ready و/info الحالة 200 مع request-id. أُوقفت العملية وأعيد تشغيلها ونجحت readiness؛ وأثبت تشغيل مستقل أن DRY_RUN_ONLY=false يسبب ValidationError قبل إتاحة الخدمة. لا ندعي اختبار shutdown رشيق أو restart لخادم PostgreSQL. لا تزال بيانات التشغيل مؤقتة ولم يُنفذ downgrade على قاعدة مستخدم.", "",
       "أدلة هذه الأوامر: `http-migration-*.log` و`tcp-server.log` و`tcp-server-restarted.log` و`dry-run-only-startup.log` تحت `reports/evidence/release/`.", "",
       "## 7. Docker وPostgreSQL والسلامة", "",
       "- **Docker build: BLOCKED.** محاولة `docker compose build` لم تتمكن من إيجاد executable. لم تُبن صورة.",
       "- **Docker startup: BLOCKED.** محاولة `docker compose up -d` لم تتمكن من إيجاد executable. لم تُشغّل حاويات أو تختبر منافذها أو persistence فعليًا. السجل `docker-availability.json`.",
       "- **PostgreSQL: BLOCKED.** لا psql في PATH ولا ATLAS_TEST_DATABASE_URL؛ تخطت المجموعة الـ15 حالة بسبب غياب قاعدة اختبار. لا نجاح مزعوم لـJSONB أو timestamptz أو قيد CHECK على PostgreSQL أو تعافي pool.",
       "- **F-04:** أمر التثبيت المحلي في وضع dry-run صالح وخرج 0؛ ذلك يثبت إزالة عيب صياغة pip السابق فقط، ولا يثبت تنزيل جميع الحزم أو البناء على Linux/Python 3.12 من بيئة نظيفة.",
       "- **الاعتماديات:** نجح pip check، وكل الإصدارات المركبة طابقت requirements.lock.txt (`lock-installed-comparison.json`). لا تحقق hashes أو CVE أو reproducibility ثنائية للصورة؛ لم تنزل هذه المراجعة حزمًا أو تثبت خادمًا.",
       "- **المحاكاة فقط:** نجح رفض DRY_RUN_ONLY=false في الاختبارات السابقة وفي تشغيل عملية حقيقية؛ /info يعرض المحاكاة فقط ولا توجد مسارات أو حقول اعتماد لمنصة تداول في التنفيذ الحالي. فحص المصدر لم يجد تنفيذ create_order/place_order/withdraw أو CCXT. لا حسابات تداول موثقة أو أوامر مالية استُخدمت في الفحص.",
       "- صلاحيات non-root وربط منافذ Compose بـ127.0.0.1 تحققا ساكنًا، والاستماع المحلي تحقق على loopback. لا نعادل هذا بتشغيل حاوية ناجح أو إثبات منع كل اتصال شبكي مستقبلي.", "",
       "## 8. المخاطر المتبقية وجاهزية Phase 2", "",
       "**Phase 1 غير جاهزة للاعتماد أو الانتقال الرسمي إلى Phase 2.** بقي معيار F2 غير مستوفى، وتبقى بوابات Docker وPostgreSQL محجوبة. لا أوافق على الدمج. يمكن بعد إصلاح R-01 إعادة المراجعة، لكن غياب البنية التحتية وحده حينها يستدعي BLOCKED لا PASS للإصدار الكامل.", "",
       "الشروط المطلوبة لإعادة التقييم:", "",
       "1. أصلح R-01 واجتز الحالات الست الجديدة دون حذفها أو تخفيفها؛ حافظ على نجاح 15 اختبار QA الأولى و7 اختبارات الحواف السابقة و5 اختبارات TCP.",
       "2. أعد تشغيل مجموعة المشروع وRuff وpip check على SHA ثابت جديد، وأرفق الأدلة.",
       "3. وفّر PostgreSQL 16 بقاعدة مؤقتة صراحة وشغّل الحالات الـ15 دون skip، بما فيها الترحيلات وJSONB وUTC وCHECK وعزل المعاملات وتعافي pool.",
       "4. شغّل Docker build وCompose startup وpip check داخل الصورة وhealth/restart/persistence، مع حفظ نتائج البيئة النظيفة.", "",
       "تبقى حدود معلنة: /info بلا مصادقة، readiness تتحقق من الاتصال لا إصدار المخطط، audit append-only بالاتفاق، lock بلا hashes والصورة غير مثبتة digest، لا CI أو CVE scan في هذه الجولة. وظائف Phase 2–6 وحسابات backtesting غير منفذة وخارج نطاق هذه المرحلة؛ لا تُصنف نجاحًا أو عيوبًا لمجرد غيابها.", "",
       "## 9. التقارير والإشعار", "",
       "حُفظ `reports/QA_REPORT_RELEASE.md` و`reports/QA_REPORT_RELEASE.json`، والأدلة والاختبارات الجديدة تحت `reports/evidence/release/`. بقيت التقارير السابقة وملفات اختباراتها دون تغيير، ولم أعدل تنفيذ Claude أو أدمج الفرع.", "",
       "**Telegram غير مهيأ وغير مفعل في البيئة المفحوصة؛ لم يُرسل إشعار، ولا يوجد ادعاء تأكيد تسليم.** لم تُرسل أسرار أو سجلات حساسة إلى أي جهة.", ""]
(REPORTS / "QA_REPORT_RELEASE.md").write_text("\n".join(md), encoding="utf-8")
print(json.dumps(summary))
print("Snapshot files verified:", len(manifest))
