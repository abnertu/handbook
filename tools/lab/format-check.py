#!/usr/bin/env python3
"""Check the writing guide's contract tables and the verification blocks of the pages.

guide   The directive table has a row for every directive that the tool accepts,
        and every banned phrase of the prose linter is listed in inline code.
verify  Every guides/ and labs/ page has exactly one verification block, and its
        text matches the stamp or the unrun format of the writing guide.

Prints one line for each problem and exits 1 when there is any.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import labpage as lp

GUIDE = lp.ROOT / "src/content/docs/zh-tw/contributing/writing-guide.mdx"
DOCS = lp.ROOT / "src/content/docs/zh-tw"
# Every directive the tool accepts. A sub-option is described inside another directive's row.
DIRECTIVES = [*sorted(f"{key}=" for key in lp.BLOCK_KEYS), "hook=", "counterexample"]
SUBOPTIONS = {"mode="}
# The environment comes first; software versions are optional (lab.versions is optional).
STAMP = re.compile(
    r"^實機執行: [^，]+(，[^，]+)*，\d{4}-\d{2}-\d{2}"
    r"(，網頁介面步驟以 API 執行)?(，gh 與推送到 GitHub 的步驟在 lab 主機執行)?(，取代 [1-9]\d* 個讀者自訂值)?(，略過 [1-9]\d* 個區塊)?$"
)
UNRUN = re.compile(r"^依官方文件核對: .+，\d{4}-\d{2}-\d{2}，未實機執行: \S.*$")


def table(lines: list[str], header: str) -> list[list[str]]:
    """Rows of the Markdown table whose header line is `header`, without the separator."""
    start = lines.index(header)
    rows = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break

        rows.append([cell.strip() for cell in line.strip("|").split(" | ")])

    return rows


def guide() -> list[str]:
    text = GUIDE.read_text()
    lines = text.split("\n")
    problems = []
    rows = table(lines, "| 指示 | 意義 |")
    for key in DIRECTIVES:
        cells = [" | ".join(row) for row in rows] if key in SUBOPTIONS else [row[0] for row in rows]
        if not any(re.search(rf"(^|，|\s)`{re.escape(key)}", cell) for cell in cells):
            problems.append(f"directive table has no row for {key}")

    banned = json.loads(
        subprocess.run(
            [
                "node",
                "--input-type=module",
                "-e",
                "import {BANNED_PHRASES as b} from './scripts/lint-prose.mjs'; console.log(JSON.stringify(b))",
            ],
            cwd=lp.ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    for phrase in banned:
        if f"`{phrase}`" not in text:
            problems.append(f"banned phrase not listed: {phrase}")

    return problems


def verify() -> list[str]:
    problems = []
    pages = sorted(
        p
        for p in DOCS.rglob("*")
        if p.suffix in (".md", ".mdx") and {"guides", "labs"} & set(p.relative_to(DOCS).parts[:-1])
    )
    if not pages:
        return ["no guides or labs pages found"]

    for page in pages:
        rel = page.relative_to(lp.ROOT)
        text = page.read_text()
        opens = [line for line in strip_code(text) if line.strip() == lp.VERIFY_OPEN]
        if len(opens) != 1:
            problems.append(f"{rel}: {len(opens)} verification blocks")
            continue

        if first_content(text) != lp.VERIFY_OPEN:
            problems.append(
                f"{rel}: the verification block does not follow the frontmatter and imports"
            )

        body = lp.verify_text(text) or ""
        if "\n" in body or not (STAMP.match(body) or UNRUN.match(body)):
            problems.append(f"{rel}: verification block has neither format: {body!r}")

    return problems


def first_content(text: str) -> str:
    """The first line after the frontmatter that is neither blank nor an import."""
    lines = text.split("\n")
    start = lines.index("---", 1) + 1 if lines and lines[0] == "---" else 0
    for line in lines[start:]:
        if line.strip() and not line.startswith("import "):
            return line.strip()

    return ""


def strip_code(text: str) -> list[str]:
    out, fence = [], None
    for line in text.split("\n"):
        match = lp.FENCE.match(line)
        if fence is None and match:
            fence = match.group("fence")
            continue

        if fence is not None:
            if line.strip().startswith(fence) and line.strip().strip(fence[0]) == "":
                fence = None

            continue

        out.append(line)

    return out


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ("guide", "verify"):
        print("usage: format-check.py guide|verify", file=sys.stderr)
        return 2

    problems = guide() if sys.argv[1] == "guide" else verify()
    for problem in problems:
        print(problem)

    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
