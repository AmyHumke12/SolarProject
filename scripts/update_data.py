"""Run the solar dashboard notebook and validate the publishable CSV."""
from pathlib import Path
import csv
import sys

import nbformat
from nbconvert.preprocessors import ExecutePreprocessor

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / "BI_Solar_Production_Prediction.ipynb"
CSV = ROOT / "bi_solar_dashboard_final_csv.csv"
TUNED_MODEL = ROOT / "models" / "solar_rf_tuned_2026.pkl.gz"
LEGACY_LOAD = 'loaded_model = pd.read_pickle("first_rf_model_no_corrected_estimate.pkl")'


def header(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return next(csv.reader(handle))


def main():
    prior_columns = header(CSV)
    workbook = nbformat.read(NOTEBOOK, as_version=4)
    end_cells = [
        i for i, cell in enumerate(workbook.cells)
        if "solar-dashboard-export" in cell.metadata.get("tags", [])
    ]
    if len(end_cells) != 1:
        raise RuntimeError("Missing or ambiguous dashboard export cell")
    workbook.cells = workbook.cells[:end_cells[0] + 1]
    # Keep the original notebook and legacy artifact available for reproduction.
    # In production replace exactly one reviewed loader; fail closed if it drifts.
    loaders = [cell for cell in workbook.cells if cell.cell_type == 'code'
               and cell.source.strip() == LEGACY_LOAD]
    if len(loaders) != 1 or not TUNED_MODEL.is_file():
        raise RuntimeError('Expected one model loader and the frozen tuned artifact')
    loaders[0].source = f'loaded_model = pd.read_pickle({str(TUNED_MODEL)!r})'
    previous = CSV.stat().st_mtime_ns
    try:
        ExecutePreprocessor(timeout=600, kernel_name="python3").preprocess(
            workbook, {"metadata": {"path": str(ROOT)}}
        )
    except Exception as exc:
        # The notebook may contain private usage rows in diagnostic cell output.
        # Keep that output out of the public GitHub Actions log.
        failed = next(
            ((i, output.ename) for i, cell in enumerate(workbook.cells)
             for output in cell.get("outputs", []) if output.output_type == "error"),
            None,
        )
        if failed:
            i, kind = failed
            raise SystemExit(f"Notebook cell {i} failed ({kind}); nothing published.") from None
        raise SystemExit(f"Notebook did not finish ({type(exc).__name__}); nothing published.") from None
    if CSV.stat().st_mtime_ns <= previous:
        raise RuntimeError("Notebook did not generate a fresh dashboard CSV")
    if header(CSV) != prior_columns:
        raise RuntimeError("Dashboard CSV columns changed; nothing published")
    for out in workbook.cells[end_cells[0]].get("outputs", []):
        if out.output_type == "stream":
            for line in out.text.splitlines():
                if line.startswith("Dashboard CSV verified: "):
                    print(line)


if __name__ == "__main__":
    main()
