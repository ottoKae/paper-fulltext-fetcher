"""Freeze local reading inputs and check agent-authored reports; never run a model."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path

import library_tools
import paper_fulltext_fetcher as helper
from campus_support import write_exclusive
from corpus_pipeline.common import atomic_write_text, read_csv, safe_study_id, utc_now

QUESTIONS = [f"Q{i}" for i in range(1, 10)]
SUPPLEMENT_STATUSES = {"provided", "embedded", "none_confirmed", "not_available", "unknown"}
STATUSES = ["ready_for_reading", "in_progress", "blocked_source_missing", "blocked_structure_quality",
            "needs_review", "completed_with_gaps", "completed"]
TITLES = ["研究动机", "研究问题", "已有方法与本文改进", "方法流程", "实验设计与结果",
          "局限与推断", "理论、方法及应用价值", "后续研究问题", "图表异常与整体稳健性"]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def no_links(path):
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError("Linked paths are not permitted: " + str(part))


def child(root, relative):
    value = Path(relative)
    if value.is_absolute() or not value.parts or any(x in {"..", "."} for x in value.parts):
        raise ValueError("Expected a relative path inside the reading run")
    target = root / value
    no_links(target)
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("Reading path escapes its run")
    return target


def safe_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", value) or value.endswith("."):
        raise ValueError("Unsafe study_id")
    if value.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)]}:
        raise ValueError("Reserved study_id")
    return value


def nonempty(value):
    return isinstance(value, str) and bool(value.strip()) and value.strip().casefold() not in {
        "todo", "tbd", "placeholder", "...", "待填写", "待补充", "待分析", "unknown", "未知"}


def visible_length(value):
    return len(re.sub(r"\s", "", value))


def label_key(value):
    return re.sub(r"\s+", "", value.casefold().replace("fig.", "figure"))


def candidate_visuals(snapshot, document):
    if "markdown" not in document["files"]:
        return []
    value = library_tools.local_file(snapshot, document["files"]["markdown"]["path"]).read_text(encoding="utf-8")
    labels = re.findall(r"(?im)^\s*(?:#{1,6}\s*)?(?:\*\*)?((?:Table|Figure|Fig\.)\s+(?:[A-Z]?\d+[A-Za-z]?|[A-Z]))(?=[.:\s])", value)
    return list(dict.fromkeys(labels))


def quality_issues(snapshot, document):
    issues = []
    if document.get("structure_status") != "verified":
        issues.append("structure_status=" + str(document.get("structure_status")))
    if document.get("quality_class") != "A_ready":
        issues.append("quality_class=" + str(document.get("quality_class")))
    if document.get("prior_warning_retained"):
        issues.append("prior_warning_retained")
    missing = {"markdown", "docling_json", "chunks"} - set(document["files"])
    issues.extend("missing_" + key for key in sorted(missing))
    if document["source_format"] == "pdf":
        if helper.PdfReader is None:
            issues.append("physical_page_count_not_checked:pypdf_missing")
        else:
            pages = len(helper.PdfReader(library_tools.local_file(snapshot, document["files"]["source"]["path"])).pages)
            if pages != int((document.get("conversion") or {}).get("page_count") or 0):
                issues.append("physical_page_count_mismatch")
    return issues


def load_library(path, cache):
    path = path.resolve()
    no_links(path)
    key = str(path)
    if key not in cache:
        library_tools.verify_library(path)
        cache[key] = read_json(path / "manifest.json")
    return path, cache[key]


def source_entry(snapshot, document, role, relation=""):
    return {"source_id": document["record_id"], "role": role, "snapshot": str(snapshot),
            "manifest_sha256": helper.sha256_file(snapshot / "manifest.json"), "document": document,
            "relation_evidence": relation, "quality_issues": quality_issues(snapshot, document),
            "candidate_visuals": candidate_visuals(snapshot, document)}


def prepare(args):
    cache = {}
    snapshot, library = load_library(args.snapshot, cache)
    documents = {d["record_id"]: d for d in library["documents"]}
    missing = {d["record_id"]: d for d in read_csv(library_tools.local_file(snapshot, "missing.csv"))}
    selection = list(documents)
    if args.selection:
        value = args.selection.read_text(encoding="utf-8-sig")
        selection = json.loads(value) if value.lstrip().startswith("[") else [line.strip() for line in value.splitlines() if line.strip()]
    if not isinstance(selection, list) or not selection or any(not isinstance(x, str) for x in selection) or len(selection) != len(set(selection)):
        raise ValueError("Selection requires a nonempty list of unique record IDs")
    if set(selection) - (documents.keys() | missing.keys()):
        raise ValueError("Selection contains IDs absent from snapshot")
    requested = [q.strip() for q in args.questions.split(",")]
    if not requested or len(set(requested)) != len(requested) or set(requested) - set(QUESTIONS):
        raise ValueError("Questions must be a unique subset of Q1 through Q9")
    requested = [q for q in QUESTIONS if q in requested]
    mapping = {"schema": "paper-reading-supplements-v1", "papers": {}}
    if args.supplement_map:
        mapping = read_json(args.supplement_map)
        if mapping.get("schema") != "paper-reading-supplements-v1" or not isinstance(mapping.get("papers"), dict):
            raise ValueError("Invalid supplement mapping schema")
        if set(mapping["papers"]) - (documents.keys() | missing.keys()):
            raise ValueError("Supplement mapping contains an unknown parent record_id")
    papers, used_folders = [], set()
    for record_id in selection:
        if record_id not in documents:
            row = missing[record_id]
            study_id = safe_id(safe_study_id(record_id, row))
            if study_id.casefold() in used_folders:
                raise ValueError("Duplicate study_id report folder")
            used_folders.add(study_id.casefold())
            papers.append({"record_id": record_id, "study_id": study_id, "title": row.get("title", ""),
                           "report_directory": "papers/" + study_id, "supplement_status": "unknown",
                           "supplement_note": "Main full text unavailable; related reports are not substitutes",
                           "sources": [], "quality_issues": [],
                           "missing_source": {"snapshot": str(snapshot), "manifest_sha256": helper.sha256_file(snapshot / "manifest.json"), "record": row}})
            continue
        document = documents[record_id]
        study_id = safe_id(document["study_id"])
        if study_id.casefold() in used_folders:
            raise ValueError("Duplicate study_id report folder")
        used_folders.add(study_id.casefold())
        relation = mapping["papers"].get(record_id, {"status": "unknown", "sources": [], "note": "No supplement relationship supplied"})
        status = relation.get("status")
        entries = relation.get("sources", [])
        if status not in SUPPLEMENT_STATUSES or not isinstance(entries, list):
            raise ValueError("Invalid supplement status or sources")
        if (status == "provided") != bool(entries):
            raise ValueError("Only provided supplements may have sources; provided requires at least one source")
        if status in {"embedded", "none_confirmed"} and not nonempty(relation.get("note")):
            raise ValueError("Confirmed supplement status requires an evidence note")
        sources = [source_entry(snapshot, document, "main")]
        for entry in entries:
            if not nonempty(entry.get("relation_evidence")):
                raise ValueError("Supplement relationship requires explicit attribution evidence")
            supp_path = Path(entry["snapshot"])
            if not supp_path.is_absolute():
                supp_path = args.supplement_map.resolve().parent / supp_path
            supp_path, supp_library = load_library(supp_path, cache)
            matches = [d for d in supp_library["documents"] if d["record_id"] == entry["record_id"]]
            if len(matches) != 1:
                raise ValueError("Supplement record missing or ambiguous")
            if matches[0]["source_sha256"] == document["source_sha256"]:
                raise ValueError("Independent supplement cannot reuse the main source; use embedded")
            sources.append(source_entry(supp_path, matches[0], "supplement", entry["relation_evidence"]))
        if len({s["source_id"] for s in sources}) != len(sources):
            raise ValueError("Source IDs must be unique within one paper")
        issues = [s["source_id"] + ":" + issue for s in sources for issue in s["quality_issues"]]
        papers.append({"record_id": record_id, "study_id": study_id, "title": document["title"],
                       "report_directory": "papers/" + study_id, "supplement_status": status,
                       "supplement_note": relation.get("note", ""), "sources": sources, "quality_issues": issues})
    output = args.output_dir.absolute()
    no_links(output)
    if any(output.resolve().is_relative_to(Path(root)) for root in cache):
        raise ValueError("Reading outputs must not be inside any source snapshot")
    manifest = {"schema": "paper-reading-input-v1", "created_utc": utc_now(), "requested_questions": requested,
                "language": args.language, "research_context": args.research_context,
                "selection": selection, "papers": papers,
                "input_files": {str(p.resolve()): helper.sha256_file(p) for p in (args.selection, args.supplement_map) if p},
                "runtime_sha256": helper.sha256_file(Path(__file__)),
                "schema_sha256": helper.sha256_file(Path(__file__).resolve().parents[1] / "assets/paper-reading.schema.json")}
    result = {"mode": "execute" if args.execute else "preview", "selection": selection,
              "requested_questions": requested, "full_nine_questions": requested == QUESTIONS,
              "papers": [{"record_id": p["record_id"], "supplement_status": p["supplement_status"],
                          "quality_issues": p["quality_issues"], "sources": [s["source_id"] for s in p["sources"]]} for p in papers],
              "agent_reading_required": True, "output_dir": str(output)}
    if args.execute:
        output.mkdir(parents=True, exist_ok=False)
        write_exclusive(output / "input_manifest.json", manifest)
        checksum = helper.sha256_file(output / "input_manifest.json")
        (output / "input_manifest.sha256").write_text(checksum + "\n", encoding="ascii")
        for paper in papers:
            child(output, paper["report_directory"]).mkdir(parents=True)
        summary = summarize(manifest, [{"record_id": p["record_id"], "status": "blocked_source_missing" if p.get("missing_source") else ("blocked_structure_quality" if p["quality_issues"] else "ready_for_reading"),
                                       "contract_passed": False, "errors": [], "gaps": p["quality_issues"], "semantic_review": "not_performed"} for p in papers])
        write_exclusive(output / "summary.json", summary)
        result["input_manifest_sha256"] = checksum
    print(json.dumps(result, ensure_ascii=False))
    return 0


def schema_check(value, spec, root, location="$", errors=None):
    """Check the deliberately small JSON Schema vocabulary used by our artifact schema."""
    errors = [] if errors is None else errors
    if "$ref" in spec:
        target = root
        for key in spec["$ref"].split("/")[1:]:
            target = target[key]
        return schema_check(value, target, root, location, errors)
    if "oneOf" in spec:
        matches = [schema_check(value, item, root, location, []) for item in spec["oneOf"]]
        if sum(not x for x in matches) != 1:
            errors.append(location + ": does not match exactly one artifact schema")
        return errors
    expected = spec.get("type")
    valid = {"object": isinstance(value, dict), "array": isinstance(value, list), "string": isinstance(value, str),
             "integer": type(value) is int, "boolean": type(value) is bool, "number": type(value) in (int, float)}
    if expected and not valid.get(expected, False):
        errors.append(location + ": expected " + expected)
        return errors
    if "const" in spec and value != spec["const"]:
        errors.append(location + ": unexpected constant")
    if "enum" in spec and value not in spec["enum"]:
        errors.append(location + ": invalid enum")
    if isinstance(value, dict):
        for key in spec.get("required", []):
            if key not in value:
                errors.append(location + ": missing " + key)
        for key, item in value.items():
            if key in spec.get("properties", {}):
                schema_check(item, spec["properties"][key], root, location + "." + key, errors)
            elif spec.get("additionalProperties") is False:
                errors.append(location + ": unexpected field " + key)
    if isinstance(value, list):
        if len(value) < spec.get("minItems", 0) or len(value) > spec.get("maxItems", sys.maxsize):
            errors.append(location + ": invalid number of items")
        if spec.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            errors.append(location + ": duplicate items")
        for index, item in enumerate(value):
            schema_check(item, spec.get("items", {}), root, f"{location}[{index}]", errors)
    if isinstance(value, str):
        if len(value) < spec.get("minLength", 0) or (spec.get("pattern") and not re.search(spec["pattern"], value)):
            errors.append(location + ": invalid text or pattern")
    if type(value) is int and value < spec.get("minimum", -sys.maxsize):
        errors.append(location + ": below minimum")
    return errors


def frozen_inputs(run):
    manifest_path = library_tools.local_file(run, "input_manifest.json")
    checksum = helper.sha256_file(manifest_path)
    if library_tools.local_file(run, "input_manifest.sha256").read_text(encoding="ascii").strip() != checksum:
        raise ValueError("Frozen reading manifest hash changed; create a new run")
    manifest, cache = read_json(manifest_path), {}
    if manifest.get("schema") != "paper-reading-input-v1":
        raise ValueError("Unsupported reading input schema")
    if not manifest.get("papers") or manifest.get("selection") != [p["record_id"] for p in manifest["papers"]]:
        raise ValueError("Frozen selection does not match papers")
    for paper in manifest["papers"]:
        if paper["report_directory"] != "papers/" + safe_id(paper["study_id"]):
            raise ValueError("Unexpected report directory")
        if paper.get("missing_source"):
            missing = paper["missing_source"]
            snapshot, library = load_library(Path(missing["snapshot"]), cache)
            if run.resolve().is_relative_to(snapshot) or helper.sha256_file(snapshot / "manifest.json") != missing["manifest_sha256"]:
                raise ValueError("Missing-source snapshot moved or changed")
            rows = [row for row in read_csv(library_tools.local_file(snapshot, "missing.csv")) if row["record_id"] == paper["record_id"]]
            if rows != [missing["record"]] or paper["sources"]:
                raise ValueError("Frozen missing-source record disagrees with library")
            continue
        for source in paper["sources"]:
            snapshot, library = load_library(Path(source["snapshot"]), cache)
            if run.resolve().is_relative_to(snapshot):
                raise ValueError("Reading run is inside source snapshot")
            if helper.sha256_file(snapshot / "manifest.json") != source["manifest_sha256"]:
                raise ValueError("Source manifest changed; create a new reading run")
            matches = [d for d in library["documents"] if d["record_id"] == source["source_id"]]
            if matches != [source["document"]]:
                raise ValueError("Frozen source metadata differs from verified library")
            if quality_issues(snapshot, matches[0]) != source["quality_issues"] or candidate_visuals(snapshot, matches[0]) != source["candidate_visuals"]:
                raise ValueError("Source quality or visual inventory changed")
    return manifest, checksum


def check_locator(locator, source, chunk=None):
    document = source["document"]
    if document["source_format"] == "pdf":
        if set(locator) != {"page_start", "page_end"}:
            return False
        start, end = locator["page_start"], locator["page_end"]
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= int((document.get("conversion") or {}).get("page_count") or 0):
            return False
        return chunk is None or chunk["page_start"] <= start <= end <= chunk["page_end"]
    if set(locator) != {"xpath"} or not nonempty(locator["xpath"]):
        return False
    if chunk is not None:
        return locator["xpath"] in chunk.get("source_item_ids", [])
    source_map = document["files"].get("source_map")
    if not source_map:
        return False
    path = library_tools.local_file(Path(source["snapshot"]), source_map["path"])
    return locator["xpath"] in {json.loads(line)["xpath"] for line in path.read_text(encoding="utf-8").splitlines() if line.strip()}


def check_report(report, coverage, paper, checksum, requested, schema):
    errors = schema_check(report, schema["$defs"]["report"], schema)
    errors += schema_check(coverage, schema["$defs"]["coverage"], schema)
    gaps = list(paper["quality_issues"])
    if errors:
        return errors, gaps, "not_performed"
    for artifact in (report, coverage):
        if artifact["record_id"] != paper["record_id"] or artifact["input_manifest_sha256"] != checksum:
            errors.append("Report/coverage identity does not match frozen input")
    sources = {s["source_id"]: s for s in paper["sources"]}
    chunks = {}
    for source_id, source in sources.items():
        entry = source["document"]["files"].get("chunks")
        chunks[source_id] = {} if not entry else {c["chunk_id"]: c for c in map(json.loads, (line for line in library_tools.local_file(Path(source["snapshot"]), entry["path"]).read_text(encoding="utf-8").splitlines() if line.strip()))}
    evidence_ids = set()
    for evidence in report["evidence"]:
        if evidence["id"] in evidence_ids:
            errors.append("Duplicate evidence ID: " + evidence["id"])
        evidence_ids.add(evidence["id"])
        source = sources.get(evidence["source_id"])
        if not source:
            errors.append("Unknown evidence source")
            continue
        document = source["document"]
        chunk = chunks[evidence["source_id"]].get(evidence["chunk_id"])
        if evidence["source_sha256"] != document["source_sha256"] or evidence["chunks_sha256"] != document["files"].get("chunks", {}).get("sha256") or chunk is None:
            errors.append("Evidence source/chunks hash or chunk ID mismatch: " + evidence["id"])
        elif not check_locator(evidence["locator"], source, chunk):
            errors.append("Evidence locator outside its source chunk: " + evidence["id"])
        if not nonempty(evidence["statement"]):
            errors.append("Empty evidence statement")
    def references(item, label):
        if not item.get("evidence_ids") or set(item["evidence_ids"]) - evidence_ids:
            errors.append(label + ": missing or unknown evidence IDs")
    if not nonempty(report["contribution"]["text"]):
        errors.append("Empty contribution")
    references(report["contribution"], "contribution")
    if [q["id"] for q in report["questions"]] != requested:
        errors.append("Questions must exactly match the frozen requested scope in Q1-Q9 order")
    for question in report["questions"]:
        identifier, answer = question["id"], question["answer"]
        if not nonempty(answer):
            errors.append(identifier + ": empty or placeholder answer")
        references(question, identifier)
        if identifier in {"Q1", "Q4"} and visible_length(answer) > {"Q1": 150, "Q4": 300}[identifier]:
            errors.append(identifier + ": visible-character limit exceeded")
        if identifier == "Q4" and re.search(r"\$|\\\(|\\\[|[=∑∫]", answer):
            errors.append("Q4 must use plain text without mathematical formulas")
        if identifier == "Q5":
            if not question.get("experiments") and not nonempty(question.get("experiments_not_applicable")):
                errors.append("Q5 needs experiment groups or an evidenced not-applicable explanation")
            for experiment in question.get("experiments", []):
                if any(not nonempty(experiment[key]) for key in ("name", "purpose", "conditions", "result", "conclusion")):
                    errors.append("Q5 experiment fields must contain actual descriptions")
                references(experiment, "Q5 experiment")
        if identifier == "Q6" and ("author_limitations" not in question or "inferred_limitations" not in question):
            errors.append("Q6 must separate author limitations and analyst inferences")
        if identifier == "Q8" and not 3 <= len(question.get("extensions", [])) <= 5:
            errors.append("Q8 requires 3-5 explicit research questions")
        for key in ("author_limitations", "inferred_limitations", "extensions"):
            if any(not nonempty(value) for value in question.get(key, [])):
                errors.append(identifier + ": empty or placeholder " + key)
        if identifier == "Q9" and not nonempty(question.get("overall_assessment")):
            errors.append("Q9 requires an overall robustness assessment")
    seen_sources = set()
    for entry in coverage["sources"]:
        source_id = entry["source_id"]
        if source_id in seen_sources or source_id not in sources:
            errors.append("Duplicate or unknown coverage source: " + source_id)
            continue
        seen_sources.add(source_id)
        source = sources[source_id]
        document = source["document"]
        if entry["inventory_reviewed"] is not True:
            gaps.append(source_id + ":visual_inventory_not_reviewed")
        if document["source_format"] == "pdf":
            pages = entry.get("read_pages", [])
            expected = list(range(1, int((document.get("conversion") or {}).get("page_count") or 0) + 1))
            if sorted(pages) != expected:
                gaps.append(source_id + ":not_all_physical_pages_read")
            if any(page not in expected for page in pages) or len(set(pages)) != len(pages):
                errors.append(source_id + ":invalid or duplicate read_pages")
        elif entry.get("read_complete") is not True:
            gaps.append(source_id + ":full_xml_not_read")
        labels = set()
        for item in entry["items"]:
            key = label_key(item["label"])
            if key in labels:
                errors.append(source_id + ":duplicate visual label")
            labels.add(key)
            if not check_locator(item["locator"], source):
                errors.append(source_id + ":invalid visual locator: " + item["label"])
            if not nonempty(item["finding"]):
                errors.append("Coverage finding/classification reason is empty")
            if item["method"] == "unread":
                gaps.append(source_id + ":unread:" + item["label"])
            if item["result_item"] and item["method"] != "visual" and (document["source_format"] == "pdf" or item["kind"] == "figure"):
                gaps.append(source_id + ":result_requires_visual_check:" + item["label"])
            if document["source_format"] == "xml" and item["kind"] == "figure" and item["method"] == "visual":
                # A plain XML snapshot does not freeze the bytes of remote images.
                gaps.append(source_id + ":xml_image_resource_not_frozen:" + item["label"])
        for label in source["candidate_visuals"]:
            if label_key(label) not in labels:
                gaps.append(source_id + ":unaccounted_candidate:" + label)
    for source_id in sources.keys() - seen_sources:
        gaps.append(source_id + ":missing_source_coverage")
    if paper["supplement_status"] in {"unknown", "not_available"}:
        gaps.append("supplement_" + paper["supplement_status"])
    gaps.extend(report["gaps"])
    for person, time_key in ((report["author"], "created_utc"), (report["review"], "reviewed_utc")):
        if not nonempty(person["actor"]):
            errors.append("Author/reviewer actor is required")
        try:
            if datetime.fromisoformat(person[time_key]).tzinfo is None:
                raise ValueError()
        except (ValueError, TypeError):
            errors.append("Author/reviewer timestamp must include timezone")
    semantic = "attested_passed" if report["review"]["decision"] == "passed" else "needs_review"
    if not nonempty(report["review"]["note"]):
        errors.append("Semantic review requires a substantive attestation note")
    return errors, list(dict.fromkeys(gaps)), semantic


def render_markdown(report, paper, requested):
    lines = [report["contribution"]["text"], "", "证据：" + ", ".join(report["contribution"]["evidence_ids"]), ""]
    for question in report["questions"]:
        lines += [f"## {question['id']} {TITLES[int(question['id'][1:]) - 1]}", "", question["answer"], ""]
        for experiment in question.get("experiments", []):
            lines += ["### " + experiment["name"], ""]
            for key, label in (("purpose", "目的"), ("conditions", "条件"), ("result", "结果"), ("conclusion", "可支持的结论")):
                lines += [label + "：" + experiment[key], ""]
            lines += ["证据：" + ", ".join(experiment["evidence_ids"]), ""]
        for key, label in (("experiments_not_applicable", "实验不适用说明"), ("author_limitations", "作者原述"), ("inferred_limitations", "分析者推断"), ("extensions", "研究建议"), ("overall_assessment", "整体稳健性")):
            if key in question:
                value = question[key]
                lines += [label + "：", ""]
                lines += ["- " + x for x in value] if isinstance(value, list) else [value]
                lines += [""]
        lines += ["证据：" + ", ".join(question["evidence_ids"]), ""]
    lines += ["## 来源与证据", "", "请求范围：" + ", ".join(requested) + "。", ""]
    for evidence in report["evidence"]:
        where = json.dumps(evidence["locator"], ensure_ascii=False, sort_keys=True)
        lines += [f"- {evidence['id']}：{evidence['statement']}；source={evidence['source_id']}；{where}；{evidence['table_figure']}；chunk={evidence['chunk_id']}；source_sha256={evidence['source_sha256']}；chunks_sha256={evidence['chunks_sha256']}"]
    lines += ["", "## 材料边界与复核", "", "附录状态：" + paper["supplement_status"] + "。", ""]
    lines += ["- " + gap for gap in report["gaps"]] or ["报告未声明额外缺口。实际程序检查结果见 verification 回执。"]
    lines += ["", "语义复核声明：" + report["review"]["actor"] + "；" + report["review"]["decision"] + "；" + report["review"]["note"],
              "", "程序只检查契约、哈希、定位和覆盖声明。科学事实与推断由上述审核者负责回原文复核。", ""]
    return "\n".join(lines)


def write_text_exclusive(path, value):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def summarize(manifest, results):
    counts = Counter(item["status"] for item in results)
    return {"schema": "paper-reading-summary-v1", "updated_utc": utc_now(),
            "selected_count": len(manifest["papers"]), "requested_questions": manifest["requested_questions"],
            "full_nine_questions": manifest["requested_questions"] == QUESTIONS,
            "counts": {status: counts[status] for status in STATUSES}, "papers": results,
            "scientific_correctness_checked_by_program": False}


def verify(args):
    run = args.run.absolute()
    no_links(run)
    manifest, checksum = frozen_inputs(run)
    schema_bytes = (Path(__file__).resolve().parents[1] / "assets/paper-reading.schema.json").read_bytes()
    schema = json.loads(schema_bytes.decode("utf-8-sig"))
    schema_hash = hashlib.sha256(schema_bytes).hexdigest()
    results = []
    for paper in manifest["papers"]:
        directory = child(run, paper["report_directory"])
        paths = {name: child(directory, name) for name in ("reading.json", "coverage.json", "reading.md")}
        result = {"record_id": paper["record_id"], "status": "ready_for_reading", "contract_passed": False,
                  "errors": [], "gaps": list(paper["quality_issues"]), "semantic_review": "not_performed", "output_hashes": {}}
        if paper.get("missing_source"):
            result["status"] = "blocked_source_missing"
            result["gaps"].append("Main full text is absent from the verified snapshot")
            results.append(result)
            continue
        if not all(paths[name].is_file() for name in ("reading.json", "coverage.json")):
            result["status"] = "blocked_structure_quality" if paper["quality_issues"] else ("in_progress" if any(p.exists() for p in paths.values()) else "ready_for_reading")
            result["gaps"].append("Agent-authored reading.json and coverage.json are required")
            results.append(result)
            continue
        try:
            report_bytes = paths["reading.json"].read_bytes()
            coverage_bytes = paths["coverage.json"].read_bytes()
            report = json.loads(report_bytes.decode("utf-8-sig"))
            coverage = json.loads(coverage_bytes.decode("utf-8-sig"))
            result["output_hashes"] = {"reading.json": hashlib.sha256(report_bytes).hexdigest(),
                                       "coverage.json": hashlib.sha256(coverage_bytes).hexdigest()}
            errors, gaps, semantic = check_report(report, coverage, paper, checksum, manifest["requested_questions"], schema)
            result.update(errors=errors, gaps=gaps, semantic_review=semantic)
            if not errors:
                markdown = render_markdown(report, paper, manifest["requested_questions"])
                if not paths["reading.md"].exists() and args.render:
                    write_text_exclusive(paths["reading.md"], markdown)
                markdown_bytes = paths["reading.md"].read_bytes() if paths["reading.md"].is_file() else None
                if markdown_bytes is None or markdown_bytes.decode("utf-8").replace("\r\n", "\n") != markdown:
                    errors.append("reading.md missing or differs from deterministic JSON rendering; existing Markdown is never overwritten")
                if markdown_bytes is not None:
                    result["output_hashes"]["reading.md"] = hashlib.sha256(markdown_bytes).hexdigest()
            completion = child(directory, "completed.json")
            if completion.exists():
                locked = read_json(library_tools.local_file(directory, "completed.json"))
                if locked.get("input_manifest_sha256") != checksum or locked.get("output_hashes") != result["output_hashes"]:
                    errors.append("Completed outputs changed; restore them or create a new run")
            result["contract_passed"] = not errors
            result["status"] = "needs_review" if errors or semantic != "attested_passed" else ("completed_with_gaps" if gaps else "completed")
        except (ValueError, TypeError, KeyError, OSError) as error:
            result["status"] = "needs_review"
            result["errors"].append(type(error).__name__ + ": " + str(error))
        results.append(result)
    # Check the sources again before publishing a receipt; no report may hide input drift.
    frozen_inputs(run)
    # Hash the bytes that were actually checked, never a later editor save. Recheck
    # them before creating completion markers or publishing any successful receipt.
    for paper, result in zip(manifest["papers"], results):
        if not result.get("contract_passed"):
            continue
        directory = child(run, paper["report_directory"])
        current = {name: helper.sha256_file(child(directory, name)) for name in ("reading.json", "coverage.json", "reading.md")
                   if child(directory, name).is_file()}
        if current != result["output_hashes"]:
            result["errors"].append("Report files changed during verification; retry after saving is complete")
            result.update(status="needs_review", contract_passed=False)
        completion = child(directory, "completed.json")
        if result["status"] in {"completed", "completed_with_gaps"} and not completion.exists():
            write_exclusive(completion, {"schema": "paper-reading-completion-v1", "created_utc": utc_now(),
                                        "input_manifest_sha256": checksum, "status": result["status"], "output_hashes": result["output_hashes"]})
    summary = summarize(manifest, results)
    receipt_id = datetime.now().strftime("%Y%m%dT%H%M%S%f") + "-" + uuid.uuid4().hex[:8]
    receipt_path = child(run, "verifications/" + receipt_id + "/verification.json")
    receipt = {"schema": "paper-reading-verification-v1", "created_utc": utc_now(),
               "input_manifest_sha256": checksum, "command": ["workflow", "reading-verify", "--run", str(run)] + (["--render"] if args.render else []),
               "environment": {"python": sys.version, "runtime_sha256": helper.sha256_file(Path(__file__)),
                               "schema_sha256": schema_hash},
               "contract_passed": all(r["contract_passed"] for r in results), "summary": summary,
               "semantic_boundary": "Review and coverage are agent attestations; the program cannot establish scientific truth or visual inspection."}
    write_exclusive(receipt_path, receipt)
    for name, value in (("summary.json", summary), ("verification.json", {"schema": "paper-reading-verification-index-v1", "latest_receipt": receipt_path.relative_to(run).as_posix(), "sha256": helper.sha256_file(receipt_path)})):
        atomic_write_text(child(run, name), json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"contract_passed": receipt["contract_passed"], "counts": summary["counts"], "receipt": str(receipt_path)}, ensure_ascii=False))
    return 0 if receipt["contract_passed"] else 2


def add_parsers(commands):
    prepare_parser = commands.add_parser("reading-prepare", help="Freeze verified local full texts and explicit supplement relations; agent reading follows")
    prepare_parser.add_argument("--snapshot", type=Path, required=True)
    prepare_parser.add_argument("--selection", type=Path, help="Unique record IDs: newline text or JSON string list; default all snapshot documents")
    prepare_parser.add_argument("--supplement-map", type=Path)
    prepare_parser.add_argument("--output-dir", type=Path, required=True)
    prepare_parser.add_argument("--questions", default=",".join(QUESTIONS), help="Comma-separated Q1-Q9 subset; contribution always required")
    prepare_parser.add_argument("--language", default="zh")
    prepare_parser.add_argument("--research-context", default="")
    prepare_parser.add_argument("--execute", action="store_true")
    prepare_parser.set_defaults(function=prepare)
    verify_parser = commands.add_parser("reading-verify", help="Check frozen sources, report contract, evidence and coverage; append a verification receipt")
    verify_parser.add_argument("--run", type=Path, required=True)
    verify_parser.add_argument("--render", action="store_true", help="Create missing reading.md deterministically from valid reading.json; never overwrite existing Markdown")
    verify_parser.set_defaults(function=verify)
