IMAGE_NAME := yubi-bond

ifeq ($(OS),Windows_NT)
	MKDIR_OUT = if not exist out mkdir out
	RUN_PY = set PYTHONPATH=src&& python
	RM_RF = python -c "import shutil; [shutil.rmtree(p, ignore_errors=True) for p in ('out', '.pytest_cache', 'src/bondengine/__pycache__', 'tests/__pycache__')]"
else
	MKDIR_OUT = mkdir -p out
	RUN_PY = PYTHONPATH=src python
	RM_RF = rm -rf out .pytest_cache src/bondengine/__pycache__ tests/__pycache__
endif

.PHONY: run test bench local-run web clean

run:
	docker build -t $(IMAGE_NAME) .
	$(MKDIR_OUT)
	docker run --rm -v "$(CURDIR)/out:/app/out" $(IMAGE_NAME)

test:
	$(RUN_PY) -m pytest -v

bench:
	$(RUN_PY) -m bondengine.benchmark

local-run:
	$(RUN_PY) -m bondengine demo

web:
	$(RUN_PY) -m bondengine web

clean:
	$(RM_RF)
