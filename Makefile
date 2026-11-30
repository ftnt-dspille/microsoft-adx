# Test, seed and live targets for microsoft-adx-v2.
#   make test                                  offline pytest with a coverage gate (no cluster)
#   make seed                                  seeds the test database and writes scratch/seed.json
#                                              (needs ADX_CLUSTER_URL, ADX_DATABASE, ADX_CONFIG_NAME)
#   make live INSTANCE=<alias>                 live run on one box (instance is required)
#   make warm INSTANCE=<alias>                 warms the reference catalog copy the playbook compile reads
# Credentials stay in the box's configuration; an envrun file (LIVE_ENV) can carry the seed inputs.
#   make live INSTANCE=<alias> LIVE_ENV=~/path/to/.env.m365
#   PYFSR="-e /path/to/pyfsr" points the venv at a local pyfsr build that has the live harness.
# Setup: see README "Setting up a test environment".

VENV ?= .venv
PY ?= python3
PYTHON := $(VENV)/bin/python
PYFSR ?= pyfsr
COV_MIN ?= 80
INSTANCE ?=
LIVE_ENV ?=

ENVRUN := $(if $(LIVE_ENV),envrun $(LIVE_ENV) --,)

.PHONY: setup test seed live warm

setup: $(VENV)/.installed

$(VENV)/.installed: requirements.txt
	$(PY) -m venv $(VENV)
	$(VENV)/bin/pip install -q -r requirements.txt pytest pytest-cov $(PYFSR)
	@touch $@

test: setup
	$(PYTHON) -m pytest -q tests --cov=. --cov-config=.coveragerc --cov-report=term --cov-fail-under=$(COV_MIN)

seed: setup
	$(ENVRUN) $(PYTHON) tools/seed_adx.py

# The lab cluster is stopped between runs (it bills while running). `make live` starts it, runs the suite, and stops
# it on exit, including on a failed run or an interrupt. The name and resource group come from scratch/cluster.env
# (gitignored): ADX_CLUSTER_RG and ADX_CLUSTER_NAME. Needs the az CLI signed in to the lab subscription.
-include scratch/cluster.env

live: setup
	@test -n "$(INSTANCE)" || { echo "usage: make live INSTANCE=<pyfsr-alias>" >&2; exit 2; }
	@test -n "$(ADX_CLUSTER_NAME)" && test -n "$(ADX_CLUSTER_RG)" || { echo "set ADX_CLUSTER_RG and ADX_CLUSTER_NAME in scratch/cluster.env" >&2; exit 2; }
	@trap 'az kusto cluster stop -g "$(ADX_CLUSTER_RG)" -n "$(ADX_CLUSTER_NAME)" --only-show-errors >/dev/null 2>&1; echo "live: cluster stop requested" >&2' EXIT; \
	for i in $$(seq 1 60); do st=$$(az kusto cluster show -g "$(ADX_CLUSTER_RG)" -n "$(ADX_CLUSTER_NAME)" --query state -o tsv 2>/dev/null); case "$$st" in Starting|Stopping) sleep 10;; *) break;; esac; done; \
	az kusto cluster start -g "$(ADX_CLUSTER_RG)" -n "$(ADX_CLUSTER_NAME)" --only-show-errors >/dev/null && \
	$(ENVRUN) $(PYTHON) -m pyfsr.connector_live --instance $(INSTANCE)

warm: setup
	@test -n "$(INSTANCE)" || { echo "usage: make warm INSTANCE=<pyfsr-alias>" >&2; exit 2; }
	mkdir -p .cache
	PYFSR_INSTANCE=$(INSTANCE) fsrpb warmup --db .cache/fsr_reference.db --label $(INSTANCE)
