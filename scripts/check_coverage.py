import json
import sys
from contextlib import redirect_stdout
from fractions import Fraction
from io import StringIO

from coverage import Coverage, CoverageException  # deptry: ignore[DEP004] - development check


def main() -> int:
    coverage = Coverage(messages=True)
    coverage.load()
    coverage.combine(strict=False)
    coverage.report()
    with redirect_stdout(StringIO()) as output:
        coverage.json_report(outfile="-")
    totals: dict[str, int] = json.loads(output.getvalue())["totals"]
    statements, executed = totals["num_statements"], totals["covered_lines"]
    branches = totals.get("num_branches", 0)
    taken = totals.get("covered_branches", 0)
    covered, total = executed + taken, statements + branches
    floor = str(coverage.get_option("report:fail_under"))
    passed = 100 * covered >= Fraction(floor) * total
    sys.stdout.write(
        f"Coverage floor {floor}% {'met' if passed else 'missed'}: {covered}/{total} "
        f"(statements {executed}/{statements}, branches {taken}/{branches})\n"
    )
    return 0 if passed else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CoverageException as error:
        raise SystemExit(str(error)) from None
