"""Exercise reading CLI contracts with synthetic local documents, never paper answers.

Failure modes were specified before implementation in the integration plan. This
runner uses CLI subprocesses and actual corpus/archive artifacts, not unit mocks.
Its authored answers and review declarations are synthetic contract fixtures.
They do not establish scientific reading quality; a separate real-paper review
must do that. Every invocation requires a new output directory and keeps logs.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def inventory(root):
    return {path.relative_to(root).as_posix(): digest(path) for path in root.rglob("*") if path.is_file()}


def environment_versions():
    packages = {}
    for name in ("docling-slim", "docling-core", "lxml"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = "not_installed"
    return {"python": sys.version, "platform": platform.platform(), "packages": packages,
            "network_inputs": "none; synthetic local JATS only", "model_cache_offline": True}


class Run:
    def __init__(self, output):
        self.output = output
        self.commands = []
        self.checks = []
        self.inputs = {"test_script": digest(Path(__file__))}
        self.error = None
        self.environment = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONPATH": ""}

    def call(self, label, script, arguments, expected=(0,)):
        script = Path(script)
        if not script.is_absolute():
            script = ROOT / "scripts" / script
        command = [sys.executable, "-X", "utf8", str(script), *map(str, arguments)]
        completed = subprocess.run(command, cwd=self.output, env=self.environment, capture_output=True,
                                   text=True, encoding="utf-8", timeout=300)
        stdout = self.output / (label + ".stdout.log")
        stderr = self.output / (label + ".stderr.log")
        stdout.write_text(completed.stdout, encoding="utf-8")
        stderr.write_text(completed.stderr, encoding="utf-8")
        self.commands.append({"label": label, "command": command, "cwd": str(self.output),
                              "expected_exit_codes": list(expected), "actual_exit_code": completed.returncode,
                              "status": "passed" if completed.returncode in expected else "failed",
                              "stdout": str(stdout), "stderr": str(stderr)})
        write_json(self.output / "commands.json", self.commands)
        if completed.returncode not in expected:
            raise RuntimeError("Unexpected CLI result at " + label + "; inspect saved stdout/stderr")
        return completed

    def check(self, label, actual, expected=True):
        passed = actual == expected
        self.checks.append({"name": label, "expected": expected, "actual": actual,
                            "status": "passed" if passed else "failed"})
        write_json(self.output / "checks.json", self.checks)
        if not passed:
            raise AssertionError("End-to-end check failed: " + label)

    def finish(self):
        passed = self.error is None and bool(self.checks) and all(row["status"] == "passed" for row in self.checks)
        outputs = {path.relative_to(self.output).as_posix(): digest(path)
                   for path in self.output.rglob("*") if path.is_file() and path.name in {"input_manifest.json", "summary.json", "reading.json", "coverage.json", "reading.md"}}
        artifact = {"schema": "paper-reading-e2e-verification-v1", "created_utc": datetime.now(timezone.utc).isoformat(),
                    "status": "passed" if passed else "failed", "checks": self.checks, "commands": self.commands,
                    "environment": environment_versions(), "input_sha256": self.inputs, "output_sha256": outputs,
                    "error": self.error, "output": str(self.output),
                    "reproduction_command": [sys.executable, str(Path(__file__).resolve()), "--output", str(self.output.parent / (self.output.name + "-repeat-new"))],
                    "limitations": "Synthetic contract fixture answers and review declarations do not verify scientific reasoning. The real JATS parser, archive and reading CLI are exercised without network inputs. Timestamps and generated run IDs vary; expected statuses, preserved input hashes and controlled rejection outcomes are reproducible. PDF visual checking and model-generated reading require separate real-paper validation."}
        write_json(self.output / "verification.json", artifact)
        print(json.dumps({"status": artifact["status"], "passed": sum(row["status"] == "passed" for row in self.checks), "checks": len(self.checks), "output": str(self.output)}, ensure_ascii=False))
        return 0 if passed else 1


def synthetic_xml(record, short=False):
    paragraphs = "".join("<p>Synthetic observation " + str(number) + " records a local counting measurement. The controlled fixture contains no real crop or publication claim.</p>" for number in range(2 if short else 45))
    return ("<article><front><article-meta><article-id pub-id-type=\"doi\">" + record["doi"] + "</article-id>"
            "<title-group><article-title>" + record["title"] + "</article-title></title-group></article-meta></front>"
            "<body><sec><title>Methods</title><p>Train and test use disjoint synthetic images. A fixed baseline is compared with one added feature.</p>" + paragraphs + "</sec>"
            "<sec><title>Results</title><table-wrap id=\"t1\"><label>Table 1</label><caption><p>Synthetic controlled counting results.</p></caption>"
            "<table><tbody><tr><th>Condition</th><th>Error</th></tr><tr><td>Baseline</td><td>3</td></tr><tr><td>Added feature</td><td>2</td></tr></tbody></table></table-wrap>"
            "<p>The feature changes synthetic error from 3 to 2 under fixed input conditions. These invented values test file handling only.</p></sec>"
            "<sec><title>Limitations</title><p>No real data, field validation or repeated training is available in this fixture.</p></sec></body></article>"
            "<!-- " + "synthetic container padding " * 450 + " -->").encode("utf-8")


def make_library(run):
    workspace = run.output / "workspace"
    workspace.mkdir()
    records = [{"record_id": identifier, "title": "Synthetic Reading Contract " + identifier,
                "doi": "10.5555/reading-" + identifier.lower(), "year": "2025", "publisher": "Synthetic Fixture",
                "expected_filename": identifier + ".xml"} for identifier in ("MAIN", "SUP", "SHORT", "MISSING")]
    bibliography = workspace / "bibliography.csv"
    with bibliography.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    run.call("init", "paper_fulltext_fetcher.py", ["init", "--workspace", workspace, "--input", "bibliography.csv"])
    for record in records[:3]:
        source = workspace / "papers_xml" / record["expected_filename"]
        source.write_bytes(synthetic_xml(record, short=record["record_id"] == "SHORT"))
        run.inputs[record["record_id"] + "_xml"] = digest(source)
    run.inputs["bibliography"] = digest(bibliography)
    batch = workspace / "batches/local-jats"
    run.call("batch", "workflow_tools.py", ["batch", "--config", workspace / "acquisition.local.toml", "--output-dir", batch, "--execute"])
    library = batch / "attempts/001/library"
    run.call("archive-verify", "workflow_tools.py", ["archive-verify", "--snapshot", library])
    manifest = read_json(library / "manifest.json")
    run.check("real_pipeline_has_three_documents_and_one_missing", [manifest["summary"]["fulltexts"], manifest["summary"]["missing"]], [3, 1])
    run.check("full_synthetic_main_is_ready", next(row["quality_class"] for row in manifest["documents"] if row["record_id"] == "MAIN"), "A_ready")
    run.check("short_source_has_real_quality_warning", next(row["quality_class"] for row in manifest["documents"] if row["record_id"] == "SHORT") != "A_ready")
    return library


def execute(run):
    for relative in ("scripts/reading_tools.py", "scripts/workflow_tools.py", "assets/paper-reading.schema.json",
                     ".agents/skills/paper-reading/SKILL.md", "references/paper-reading.md"):
        run.inputs[relative] = digest(ROOT / relative)
    library = make_library(run)
    original_inventory = inventory(library)
    run.inputs["library_manifest"] = digest(library / "manifest.json")
    # The remaining scenarios use the actual reading CLI and author only marked
    # synthetic report fixtures. They never import implementation functions.
    exercise_reading(run, library)
    run.check("original_archive_unchanged_after_all_reading_scenarios", inventory(library), original_inventory)


def exercise_reading(run, library):
    selection = run.output / "selection.json"
    write_json(selection, ["MAIN"])
    mapping = run.output / "supplement-map.json"
    write_json(mapping, {"schema": "paper-reading-supplements-v1", "papers": {"MAIN": {
        "status": "provided", "note": "Synthetic paired fixtures declared by this test.", "sources": [{
            "snapshot": str(library), "record_id": "SUP", "relation_evidence": "The test explicitly creates MAIN and SUP as a paired synthetic input."}]}}})
    run.inputs["selection"] = digest(selection)
    run.inputs["supplement_map"] = digest(mapping)

    def prepare(name, *, snapshot=library, record="MAIN", supplement=mapping, questions=None, expected=(0,)):
        selected = run.output / (name + "-selection.json")
        write_json(selected, [record])
        reading = run.output / "reading" / name
        arguments = ["reading-prepare", "--snapshot", snapshot, "--selection", selected, "--output-dir", reading]
        if supplement:
            arguments += ["--supplement-map", supplement]
        if questions:
            arguments += ["--questions", ",".join(questions)]
        run.call(name + "-prepare", "workflow_tools.py", [*arguments, "--execute"], expected)
        return reading

    preview = run.output / "reading/preview"
    run.call("preview", "workflow_tools.py", ["reading-prepare", "--snapshot", library, "--selection", selection,
             "--supplement-map", mapping, "--output-dir", preview])
    run.check("prepare_dry_run_writes_no_output", preview.exists(), False)
    reading = prepare("complete")
    manifest = read_json(reading / "input_manifest.json")
    paper = manifest["papers"][0]
    report_dir = reading / "papers" / paper["study_id"]
    run.check("prepare_creates_no_fake_reading_report", any(reading.rglob("reading.json")), False)
    run.check("main_and_supplement_bound_separately", len(paper["sources"]), 2)
    report, coverage = report_fixture(reading)
    write_json(report_dir / "reading.json", report)
    write_json(report_dir / "coverage.json", coverage)
    run.call("complete-verify", "workflow_tools.py", ["reading-verify", "--run", reading, "--render"])
    run.check("complete_report_status", paper_status(reading), "completed")
    receipt_index = read_json(reading / "verification.json")
    receipt = read_json(reading / receipt_index["latest_receipt"])
    run.check("verification_receipt_binds_actual_schema", receipt["environment"]["schema_sha256"], digest(ROOT / "assets/paper-reading.schema.json"))
    markdown = (report_dir / "reading.md").read_text(encoding="utf-8")
    run.check("rendered_report_starts_with_contribution", 0 <= markdown.find(report["contribution"]["text"]) < markdown.find("Q1"))
    before_reports = inventory(report_dir)
    before_receipts = set(path.relative_to(reading).as_posix() for path in reading.rglob("*.json"))
    run.call("repeat-verify", "workflow_tools.py", ["reading-verify", "--run", reading, "--render"])
    run.check("repeated_verification_preserves_completed_reports", inventory(report_dir), before_reports)
    after_receipts = set(path.relative_to(reading).as_posix() for path in reading.rglob("*.json"))
    run.check("repeated_verification_appends_receipt", len(after_receipts - before_receipts) > 0)
    run.call("overwrite-prepare-rejected", "workflow_tools.py", ["reading-prepare", "--snapshot", library, "--selection", selection,
             "--supplement-map", mapping, "--output-dir", reading, "--execute"], expected=(2,))
    run.check("prepare_refuses_existing_completed_run", inventory(report_dir), before_reports)
    revised = run.output / "reading/completed-revision"
    shutil.copytree(reading, revised)
    revised_dir = revised / "papers" / paper["study_id"]
    revised_report = read_json(revised_dir / "reading.json")
    old_note = revised_report["review"]["note"]
    revised_report["review"]["note"] += " Changed after completion for this controlled rejection case."
    write_json(revised_dir / "reading.json", revised_report)
    revised_md = (revised_dir / "reading.md").read_text(encoding="utf-8").replace(old_note, revised_report["review"]["note"])
    (revised_dir / "reading.md").write_text(revised_md, encoding="utf-8")
    run.call("completed-revision-verify", "workflow_tools.py", ["reading-verify", "--run", revised, "--render"], expected=(2,))
    run.check("completed_outputs_cannot_be_revised_in_place", any("Completed outputs changed" in error for error in read_json(revised / "summary.json")["papers"][0]["errors"]))

    unknown = prepare("unknown-supplement", supplement=None)
    write_fixture(unknown)
    run.call("unknown-supplement-verify", "workflow_tools.py", ["reading-verify", "--run", unknown, "--render"])
    run.check("unknown_supplement_remains_a_gap", paper_status(unknown), "completed_with_gaps")
    partial = prepare("partial", questions=["Q4", "Q5"])
    write_fixture(partial, questions=["Q4", "Q5"])
    run.call("partial-verify", "workflow_tools.py", ["reading-verify", "--run", partial, "--render"])
    run.check("partial_scope_completes_only_requested_questions", paper_status(partial), "completed")
    run.check("partial_scope_not_nine_questions", read_json(partial / "input_manifest.json")["requested_questions"], ["Q4", "Q5"])

    # Each mutation is a new run. Completed artifacts above remain untouched.
    mutations = {
        "missing-question": lambda answer, cover: answer["questions"].pop(),
        "empty-experiments": lambda answer, cover: answer["questions"][4].update({"experiments": []}),
        "wrong-source-hash": lambda answer, cover: answer["evidence"][0].update({"source_sha256": "0" * 64}),
        "unknown-chunk": lambda answer, cover: answer["evidence"][0].update({"chunk_id": "nonexistent-chunk"}),
        "invalid-locator": lambda answer, cover: answer["evidence"][0].update({"locator": {"xpath": "/article[1]/not-present[1]"}}),
        "foreign-evidence": lambda answer, cover: answer["questions"][0].update({"evidence_ids": ["NO-SUCH-EVIDENCE"]}),
        "too-long-q1": lambda answer, cover: answer["questions"][0].update({"answer": "测" * 151}),
        "formula-in-q4": lambda answer, cover: answer["questions"][3].update({"answer": "输入 x，计算 y = x + 1，输出 y。"}),
        "too-few-extensions": lambda answer, cover: answer["questions"][7].update({"extensions": ["仅一项建议。"]}),
    }
    for name, mutate in mutations.items():
        candidate = prepare(name)
        write_fixture(candidate, mutate=mutate)
        run.call(name + "-verify", "workflow_tools.py", ["reading-verify", "--run", candidate, "--render"], expected=(2,))
        run.check(name + "_cannot_complete", paper_status(candidate) != "completed")

    for name, mutate in {
        "no-review": lambda answer, cover: answer.pop("review"),
        "missing-coverage-source": lambda answer, cover: cover["sources"].pop(),
        "omitted-table": lambda answer, cover: cover["sources"][0].update({"items": []}),
        "unread-table": lambda answer, cover: cover["sources"][0]["items"][0].update({"method": "unread", "finding": "Intentionally unread result in a synthetic failure case."}),
        "unread-source": lambda answer, cover: cover["sources"][0].update({"read_complete": False}),
    }.items():
        candidate = prepare(name)
        write_fixture(candidate, mutate=mutate)
        run.call(name + "-verify", "workflow_tools.py", ["reading-verify", "--run", candidate, "--render"], expected=(2,) if name == "no-review" else (0,))
        run.check(name + "_cannot_complete", paper_status(candidate), "needs_review" if name == "no-review" else "completed_with_gaps")

    drift = prepare("markdown-drift")
    drift_dir = write_fixture(drift)
    (drift_dir / "reading.md").write_text("Unrelated, manually changed synthetic output.\n", encoding="utf-8")
    drift_hash = digest(drift_dir / "reading.md")
    run.call("markdown-drift-verify", "workflow_tools.py", ["reading-verify", "--run", drift, "--render"], expected=(2,))
    run.check("markdown_drift_rejected_without_overwrite", digest(drift_dir / "reading.md"), drift_hash)

    none_map = run.output / "none-map.json"
    write_json(none_map, {"schema": "paper-reading-supplements-v1", "papers": {"SHORT": {
        "status": "none_confirmed", "sources": [], "note": "Synthetic fixture generator confirms no supplement for SHORT."}}})
    low_quality = prepare("low-quality", record="SHORT", supplement=none_map)
    run.check("low_quality_not_ready_for_complete", paper_status(low_quality), "blocked_structure_quality")
    write_fixture(low_quality)
    run.call("low-quality-verify", "workflow_tools.py", ["reading-verify", "--run", low_quality, "--render"])
    run.check("authored_report_does_not_hide_quality_warning", paper_status(low_quality), "completed_with_gaps")
    missing = prepare("missing-source", record="MISSING", supplement=None)
    run.check("missing_source_has_explicit_block", paper_status(missing), "blocked_source_missing")
    run.call("missing-source-verify", "workflow_tools.py", ["reading-verify", "--run", missing, "--render"], expected=(2,))
    missing_summary = read_json(missing / "summary.json")
    run.check("missing_source_retains_selection_denominator", [missing_summary["selected_count"], sum(missing_summary["counts"].values()), missing_summary["counts"]["blocked_source_missing"]], [1, 1, 1])

    # Fault injection occurs only in copied synthetic archives, never raw papers.
    incomplete = copied_archive(run, library, "incomplete-archive", lambda doc: doc.update({"structure_status": "incomplete_pages"}))
    missing_pages = prepare("missing-pages", snapshot=incomplete, supplement=None)
    run.check("incomplete_pages_block_completion", paper_status(missing_pages), "blocked_structure_quality")
    unstructured = copied_archive(run, library, "unstructured-archive", lambda doc: doc.update({"structure_status": "awaiting_structure"}))
    raw_only = prepare("unstructured-source", snapshot=unstructured, supplement=None)
    run.check("unstructured_source_blocked", paper_status(raw_only), "blocked_structure_quality")

    tamper_library = run.output / "tamper-library"
    shutil.copytree(library, tamper_library)
    changed = prepare("changed-source", snapshot=tamper_library, supplement=None)
    write_fixture(changed)
    tamper_manifest = read_json(tamper_library / "manifest.json")
    main_document = next(row for row in tamper_manifest["documents"] if row["record_id"] == "MAIN")
    source = tamper_library / main_document["files"]["source"]["path"]
    with source.open("ab") as stream:
        stream.write(b"\n<!-- controlled synthetic corruption -->")
    run.call("changed-source-verify", "workflow_tools.py", ["reading-verify", "--run", changed, "--render"], expected=(2,))
    run.check("changed_source_rejected_before_report_render", not list(changed.rglob("reading.md")))
    bad_path = copied_archive(run, library, "path-escape-archive", lambda doc: doc["files"]["source"].update({"path": "../outside.xml"}))
    rejected = prepare("path-escape", snapshot=bad_path, supplement=None, expected=(2,))
    run.check("archive_path_escape_rejected_without_reading_run", rejected.exists(), False)

    duplicate = run.output / "duplicate-selection.json"
    write_json(duplicate, ["MAIN", "MAIN"])
    duplicate_output = run.output / "reading/duplicate-selection"
    run.call("duplicate-selection", "workflow_tools.py", ["reading-prepare", "--snapshot", library, "--selection", duplicate,
             "--output-dir", duplicate_output, "--execute"], expected=(2,))
    run.check("duplicate_id_selection_has_no_output", duplicate_output.exists(), False)
    self_map = run.output / "same-source-map.json"
    write_json(self_map, {"schema": "paper-reading-supplements-v1", "papers": {"MAIN": {"status": "provided", "sources": [{
        "snapshot": str(library), "record_id": "MAIN", "relation_evidence": "Controlled incorrect self-supplement declaration."}], "note": "Synthetic rejection case."}}})
    self_output = prepare("same-source-supplement", supplement=self_map, expected=(2,))
    run.check("main_cannot_be_its_own_independent_supplement", self_output.exists(), False)

    installed = run.output / "installed-skills"
    installed_result = run.call("install", "install_skills.py", ["--destination", installed, "--execute"])
    installation = json.loads(installed_result.stdout)
    runtime = installed / installation["runtime"]
    run.check("fifth_skill_installed", (installed / "paper-reading/SKILL.md").is_file())
    run.check("installed_reading_resources_present", all((runtime / path).is_file() for path in ("scripts/reading_tools.py", "references/paper-reading.md", "assets/paper-reading.schema.json")))
    detached = run.output / "reading/installed-runtime"
    run.call("installed-prepare", runtime / "scripts/workflow_tools.py", ["reading-prepare", "--snapshot", library,
             "--selection", selection, "--supplement-map", mapping, "--output-dir", detached, "--execute"])
    write_fixture(detached)
    run.call("installed-verify", runtime / "scripts/workflow_tools.py", ["reading-verify", "--run", detached, "--render"])
    run.check("installed_runtime_completes_from_external_cwd", paper_status(detached), "completed")
    run.check("installed_skill_links_not_source_checkout", "../../../" not in (installed / "paper-reading/SKILL.md").read_text(encoding="utf-8"))
    run.call("install-no-overwrite", "install_skills.py", ["--destination", installed, "--execute"], expected=(2,))
    run.check("completed_reports_still_unchanged_at_end", inventory(report_dir), before_reports)


def copied_archive(run, library, name, mutate):
    destination = run.output / name
    shutil.copytree(library, destination)
    manifest = read_json(destination / "manifest.json")
    document = next(row for row in manifest["documents"] if row["record_id"] == "MAIN")
    mutate(document)
    write_json(destination / "manifest.json", manifest)
    write_json(destination / "papers" / document["study_id"] / "metadata.json", document)
    return destination


def paper_status(reading):
    summary = read_json(reading / "summary.json")
    return summary["papers"][0]["status"]


def write_fixture(reading, questions=None, mutate=None):
    report, coverage = report_fixture(reading, questions)
    if mutate:
        mutate(report, coverage)
    paper = read_json(reading / "input_manifest.json")["papers"][0]
    directory = reading / "papers" / paper["study_id"]
    write_json(directory / "reading.json", report)
    write_json(directory / "coverage.json", coverage)
    return directory


def report_fixture(reading, questions=None):
    manifest = read_json(reading / "input_manifest.json")
    paper = manifest["papers"][0]
    manifest_sha = digest(reading / "input_manifest.json")
    evidence = []
    coverage_sources = []
    for source in paper["sources"]:
        document = source["document"]
        snapshot = Path(source["snapshot"])
        chunks = [json.loads(line) for line in (snapshot / document["files"]["chunks"]["path"]).read_text(encoding="utf-8").splitlines() if line.strip()]
        selected = next(chunk for chunk in chunks if "Synthetic controlled counting results" in chunk["text"])
        xpath = next(path for path in selected["source_item_ids"] if "/table-wrap[" in path)
        evidence.append({"id": "E-" + document["record_id"], "source_id": source["source_id"],
                         "source_sha256": document["source_sha256"], "chunks_sha256": document["files"]["chunks"]["sha256"],
                         "chunk_id": selected["chunk_id"], "locator": {"xpath": xpath}, "table_figure": "Table 1",
                         "statement": "The synthetic table records baseline error 3 and added-feature error 2; these values only exercise the contract."})
        coverage_sources.append({"source_id": source["source_id"], "inventory_reviewed": True, "read_complete": True,
                                 "items": [{"label": "Table 1", "kind": "table", "result_item": True,
                                            "locator": {"xpath": xpath}, "method": "source_text",
                                            "finding": "Synthetic XML table: baseline 3, added feature 2; no image resource or visual check is claimed."}]})
    references = [row["id"] for row in evidence]
    answers = [
        "合成材料用于检验论文精读文件的来源追踪与流程状态，不提供真实农业结论。",
        "本例检验固定输入条件下增加一个特征后的误差变化，以及报告能否保留实验条件。",
        "材料比较固定基线与增加特征的条件。它没有提出真实网络创新，也不能证明真实任务优越性。",
        "输入合成训练和测试图像。先保持划分与基线不变，再加入一个特征。最后比较两种条件的误差并记录来源。",
        "这是合成对照实验。固定输入条件，只改变一个特征。训练图像与测试图像不重叠。具体数量、网络、优化器和训练轮数未在材料中报告。",
        "作者式材料明确说明没有真实数据、田间验证或重复训练。分析归纳：不能用此合成结果推断生产环境收益。",
        "本例价值限于检查可追溯报告的工程契约。材料没有支持新的科学理论或真实农业应用效果。",
        "以下均为研究建议。需要改变条件、保留对照，并报告误差和不确定性。",
        "正文与合成附录的 Table 1 均列出基线误差 3、增加特征后误差 2。扫描未见相反条件，但材料没有重复实验。整体证据仅支持本合成条件，不支持稳定的真实任务优势。",
    ]
    rows = [{"id": "Q" + str(index + 1), "answer": answer, "evidence_ids": references} for index, answer in enumerate(answers)]
    rows[4]["experiments"] = [{"name": "合成特征对照", "purpose": "验证固定条件下特征变化的报告与来源。",
                               "conditions": "合成训练与测试图像不重叠；基线固定，仅增加一个特征。样本数量、网络、训练参数和重复次数未报告。",
                               "result": "Table 1 的合成误差由 3 变为 2，误差越小越好。",
                               "conclusion": "只能描述此合成条件下的差异，不能证明真实方法有效。", "evidence_ids": references}]
    rows[5].update({"author_limitations": ["材料明确没有真实数据、田间验证或重复训练。"], "inferred_limitations": ["分析归纳：不能外推实际生产收益。"]})
    rows[7]["extensions"] = ["建议一：改变合成输入分布，保持训练预算一致，检查测试误差。",
                              "建议二：重复训练并报告误差区间，检查小幅差异是否稳定。",
                              "建议三：引入独立真实测试集，检查合成条件下的结论能否成立。"]
    rows[8]["overall_assessment"] = "证据仅支持合成条件，缺少真实数据与重复实验，无法判断真实任务稳健性。"
    chosen = questions or ["Q" + str(number) for number in range(1, 10)]
    report = {"schema": "paper-reading-v1", "record_id": paper["record_id"], "input_manifest_sha256": manifest_sha,
              "contribution": {"text": "本合成材料通过固定条件下的特征对照，提供用于检验精读文件契约与证据定位的虚构示例。", "evidence_ids": references},
              "questions": [row for row in rows if row["id"] in chosen], "evidence": evidence, "gaps": [],
              "author": {"actor": "e2e_reading synthetic fixture generator", "created_utc": datetime.now(timezone.utc).isoformat(), "model": "not_applicable_synthetic_contract_fixture"},
              "review": {"actor": "e2e_reading synthetic contract declaration, not scientific review", "reviewed_utc": datetime.now(timezone.utc).isoformat(), "decision": "passed", "note": "Controlled synthetic contract fixture only. This declaration is not evidence of scientific correctness."}}
    coverage = {"schema": "paper-reading-coverage-v1", "record_id": paper["record_id"], "input_manifest_sha256": manifest_sha, "sources": coverage_sources}
    return report, coverage


def main(output):
    output.mkdir(parents=True, exist_ok=False)
    run = Run(output)
    try:
        execute(run)
    except Exception as error:
        run.error = {"type": type(error).__name__, "message": str(error), "next_step": "Inspect saved CLI logs, repair the cause and rerun with a new output directory."}
    return run.finish()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run synthetic paper-reading end-to-end checks and save a reproducible verification artifact")
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    destination = options.output.resolve()
    if destination.exists():
        parser.error("Output directory already exists; use a new verification run")
    raise SystemExit(main(destination))
