# Shortcuts for RiskGate. Run scripts/setup.sh once before.
PYTHON := .venv/bin/python
FEATURES := data/features/bootstrap.csv.gz
NOTE := Bootstrap model from simulated traffic, to be replaced in phase 5. Not evaluated.

.PHONY: build test demo train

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

# Many short episodes: a client is hardest to judge in its first minute.
# Simulates traffic, builds features and trains both scorers, in about 2 minutes.
train:
	$(PYTHON) -m riskgate.training.simulate --split bootstrap --seed 1 --legit 360 --abusive 120 --seconds 300 \
		--out data/raw/bootstrap
	$(PYTHON) -m riskgate.training.build_dataset --data data/raw/bootstrap --out $(FEATURES)
	$(PYTHON) -m riskgate.training.train --features $(FEATURES) --kind logistic --out models/current --note "$(NOTE)"
	$(PYTHON) -m riskgate.training.train --features $(FEATURES) --kind rules --out models/rules --note "$(NOTE)"
