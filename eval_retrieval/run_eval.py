from __future__ import annotations

import argparse
import csv
import json
import statistics
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape


DEFAULT_API_BASE = "http://127.0.0.1:8000/api"
DEFAULT_PROJECT_ID = "13"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate retrieval precision.")
    parser.add_argument("--project-id", default=DEFAULT_PROJECT_ID)
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument(
        "--input",
        default=str(Path(__file__).with_name("eval_questions.csv")),
    )
    parser.add_argument(
        "--output",
        default=str(Path(__file__).with_name("results") / "retrieval_eval.xlsx"),
    )
    return parser.parse_args()


def split_ids(value: str) -> list[str]:
    return [item.strip() for item in value.split(";") if item.strip()]


def post_json(url: str, payload: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read().decode("utf-8"))


def evaluate_row(row: dict[str, str], api_base: str, project_id: str) -> dict[str, Any]:
    expected_ids = split_ids(row.get("expected_object_ids", ""))
    started = time.perf_counter()
    response = post_json(
        f"{api_base.rstrip('/')}/projects/{project_id}/debug/retrieve",
        {"question": row["question"]},
    )
    latency_ms = round((time.perf_counter() - started) * 1000, 1)

    contexts = response.get("contexts", [])
    returned_ids = [str(item.get("object_id", "")) for item in contexts]
    returned_top6 = returned_ids[:6]
    expected_set = set(expected_ids)
    found_top6 = [item for item in returned_top6 if item in expected_set]

    if expected_ids:
        hit_at_1 = int(any(item in expected_set for item in returned_ids[:1]))
        hit_at_3 = int(any(item in expected_set for item in returned_ids[:3]))
        hit_at_5 = int(any(item in expected_set for item in returned_ids[:5]))
        recall_at_6 = len(set(found_top6)) / len(expected_set)
        precision_at_6 = len(set(found_top6)) / 6
        expected_order_projection = [item for item in expected_ids if item in found_top6]
        order_ok = int(found_top6 == expected_order_projection)
        false_positive = ""
    else:
        hit_at_1 = ""
        hit_at_3 = ""
        hit_at_5 = ""
        recall_at_6 = ""
        precision_at_6 = ""
        order_ok = ""
        false_positive = int(bool(returned_top6))

    pages = []
    headings = []
    object_types = []
    for item in contexts[:6]:
        page_start = item.get("page_start")
        page_end = item.get("page_end")
        if page_start == page_end or page_end is None:
            pages.append(str(page_start or ""))
        else:
            pages.append(f"{page_start}-{page_end}")
        heading_path = item.get("heading_path") or []
        headings.append(" > ".join(str(part) for part in heading_path))
        object_types.append(str(item.get("object_type", "")))

    return {
        "id": row.get("id", ""),
        "case_type": row.get("case_type", ""),
        "question": row.get("question", ""),
        "expected_object_ids": ";".join(expected_ids),
        "expected_pages": row.get("expected_pages", ""),
        "expected_heading": row.get("expected_heading", ""),
        "returned_object_ids_top6": ";".join(returned_top6),
        "returned_pages_top6": ";".join(pages),
        "returned_headings_top6": " || ".join(headings),
        "returned_object_types_top6": ";".join(object_types),
        "hit@1": hit_at_1,
        "hit@3": hit_at_3,
        "hit@5": hit_at_5,
        "recall@6": round(recall_at_6, 4) if isinstance(recall_at_6, float) else recall_at_6,
        "precision@6": round(precision_at_6, 4) if isinstance(precision_at_6, float) else precision_at_6,
        "order_ok": order_ok,
        "false_positive": false_positive,
        "latency_ms": latency_ms,
        "notes": row.get("notes", ""),
    }


def mean_numeric(rows: list[dict[str, Any]], key: str) -> float:
    values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
    return round(statistics.mean(values), 4) if values else 0.0


def build_summary(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    positive = [row for row in rows if row["expected_object_ids"]]
    negative = [row for row in rows if not row["expected_object_ids"]]
    summary = [
        {"metric": "total_questions", "value": len(rows)},
        {"metric": "positive_questions", "value": len(positive)},
        {"metric": "negative_questions", "value": len(negative)},
        {"metric": "Hit@1", "value": mean_numeric(positive, "hit@1")},
        {"metric": "Hit@3", "value": mean_numeric(positive, "hit@3")},
        {"metric": "Hit@5", "value": mean_numeric(positive, "hit@5")},
        {"metric": "Recall@6", "value": mean_numeric(positive, "recall@6")},
        {"metric": "Precision@6", "value": mean_numeric(positive, "precision@6")},
        {"metric": "Order accuracy", "value": mean_numeric(positive, "order_ok")},
        {"metric": "Negative false positive rate", "value": mean_numeric(negative, "false_positive")},
        {"metric": "Average latency ms", "value": mean_numeric(rows, "latency_ms")},
    ]
    for case_type in sorted({row["case_type"] for row in positive}):
        case_rows = [row for row in positive if row["case_type"] == case_type]
        summary.append({"metric": f"{case_type} count", "value": len(case_rows)})
        summary.append({"metric": f"{case_type} Hit@5", "value": mean_numeric(case_rows, "hit@5")})
        summary.append({"metric": f"{case_type} Recall@6", "value": mean_numeric(case_rows, "recall@6")})
        summary.append({"metric": f"{case_type} Precision@6", "value": mean_numeric(case_rows, "precision@6")})
    return summary


def cell_xml(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"<c><v>{value}</v></c>"
    return f'<c t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'


def sheet_xml(headers: list[str], rows: list[dict[str, Any]]) -> str:
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    lines.append("<row>" + "".join(cell_xml(header) for header in headers) + "</row>")
    for row in rows:
        lines.append("<row>" + "".join(cell_xml(row.get(header, "")) for header in headers) + "</row>")
    lines.extend(["</sheetData>", "</worksheet>"])
    return "\n".join(lines)


def write_xlsx(path: Path, detail_rows: list[dict[str, Any]], summary_rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    detail_headers = list(detail_rows[0].keys()) if detail_rows else []
    summary_headers = ["metric", "value"]
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>""",
        )
        archive.writestr(
            "_rels/.rels",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>""",
        )
        archive.writestr(
            "xl/workbook.xml",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets>
<sheet name="detail" sheetId="1" r:id="rId1"/>
<sheet name="summary" sheetId="2" r:id="rId2"/>
</sheets>
</workbook>""",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
</Relationships>""",
        )
        archive.writestr("xl/worksheets/sheet1.xml", sheet_xml(detail_headers, detail_rows))
        archive.writestr("xl/worksheets/sheet2.xml", sheet_xml(summary_headers, summary_rows))


def main() -> None:
    args = parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)
    with input_path.open("r", encoding="utf-8", newline="") as handle:
        questions = list(csv.DictReader(handle))

    detail_rows = [
        evaluate_row(row, api_base=args.api_base, project_id=str(args.project_id))
        for row in questions
    ]
    summary_rows = build_summary(detail_rows)
    write_xlsx(output_path, detail_rows, summary_rows)
    print(f"Wrote {output_path}")
    for row in summary_rows[:11]:
        print(f"{row['metric']}: {row['value']}")


if __name__ == "__main__":
    main()
