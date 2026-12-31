# Shortcuts for RiskGate. Run scripts/setup.sh once before.
PYTHON := .venv/bin/python

.PHONY: build test demo train
.DELETE_ON_ERROR:

build:
	cmake -S . -B build-release -DCMAKE_BUILD_TYPE=Release
	cmake --build build-release -j8

test: build
	scripts/dev_up.sh
	ctest --test-dir build-release -j8 --output-on-failure
	$(PYTHON) -m pytest -n 5 --dist loadfile -q

# About 3 minutes; `make demo ARGS=--quick` takes about 1 minute.
demo: build
	scripts/dev_up.sh
	$(PYTHON) -m riskgate.evaluation.demo $(ARGS)

# Tunes and trains all scorers from the recorded train and validation splits in
# data/raw (see data/README.md), in about 2 minutes. The same data and package
# versions give the same models.
train: data/features/train.csv.gz data/features/validation.csv.gz
	$(PYTHON) -m riskgate.training.train --train data/features/train.csv.gz \
		--validation data/features/validation.csv.gz --out models --report results/training.json

data/features/%.csv.gz:
	$(PYTHON) -m riskgate.training.build_dataset --data $(sort $(wildcard data/raw/$*-[0-9]*)) --out $@
