# Build the manuscript and regenerate its tables from committed evidence.
#
#   make            tables, then the PDF
#   make tables     regenerate tables/ from benchmarks/results/**
#   make check      fail if a table disagrees with the evidence
#   make clean

PAPER := main
PYTHON ?= python3

.PHONY: all tables check pdf pdf-tectonic clean

all: tables pdf

tables:
	$(PYTHON) ../benchmarks/phase_af/build_tables.py --emit tables

check:
	$(PYTHON) ../benchmarks/phase_af/build_tables.py --check

pdf: tables
	pdflatex -interaction=nonstopmode $(PAPER)
	bibtex $(PAPER) || true
	pdflatex -interaction=nonstopmode $(PAPER)
	pdflatex -interaction=nonstopmode $(PAPER)

# Same manuscript with a single self-contained engine (no system TeX Live). It runs bibtex
# itself and fetches only the packages the document uses, so the PDF can be rebuilt on a
# machine with no root access:
#
#   tectonic -X compile main.tex --keep-logs
TECTONIC ?= tectonic
pdf-tectonic: tables
	$(TECTONIC) -X compile $(PAPER).tex --keep-logs

clean:
	rm -f $(PAPER).aux $(PAPER).bbl $(PAPER).blg $(PAPER).log $(PAPER).out $(PAPER).pdf
