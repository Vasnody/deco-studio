# SPDX-License-Identifier: MIT
PYTHON := /usr/bin/python3
.PHONY: test test-ui check build lint
test:
	$(PYTHON) -m unittest discover -s tests -v
test-ui:
	NO_AT_BRIDGE=1 DECO_UI_TEST=1 xvfb-run -a -s '-screen 0 1280x800x24 -nolisten tcp' $(PYTHON) -m unittest discover -s tests -p test_ui.py -v
build:
	./build.sh
check: test test-ui build
	desktop-file-validate package/*.desktop
	./tests/check-package.sh
lint:
	ruff check .
	ruff format --check .
