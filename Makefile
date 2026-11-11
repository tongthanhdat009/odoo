SHELL := /bin/bash
.DEFAULT_GOAL := help

# ── Paths & tools ──────────────────────────────────────────────────
ODOO_PY    := .venv/bin/python
GATEWAY_PY := ai_gateway/.venv/bin/python
ADDONS     := $(PWD)/addons,$(PWD)/odoo/addons,$(PWD)/custom_addons

# ── DB (Postgres trong docker wq-postgres) ─────────────────────────
DB_HOST     := 127.0.0.1
DB_PORT     := 55432
DB_USER     := wq_pipeline
DB_PASSWORD := wq_local_only
DB_TEST     := mc_base_test
DB_FRESH    := mc_base_fresh

# ── Ports ──────────────────────────────────────────────────────────
ODOO_PORT    := 8069
GATEWAY_PORT := 8090

# ── Env (ghi đè được: make dev-gateway GATEWAY_API_KEY=xxx) ────────
ODOO_BASE_URL ?= http://localhost:$(ODOO_PORT)
GATEWAY_API_KEY ?=
ODOO_API_KEY ?=

ODOO_BASE := $(ODOO_PY) odoo-bin --addons-path=$(ADDONS) \
	--db_host=$(DB_HOST) --db_port=$(DB_PORT) \
	--db_user=$(DB_USER) --db_password=$(DB_PASSWORD) \
	--http-port=$(ODOO_PORT)

# ── Help ───────────────────────────────────────────────────────────
.PHONY: help
help: ## Hiện tất cả lệnh
	@echo "odoo — make aliases"
	@echo ""
	@grep -E '^[a-zA-Z0-9_.-]+:.*?##' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?##"} {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'
	@echo ""
	@echo "Ví dụ:"
	@echo "  make install          # tạo venv + cài deps (odoo + gateway)"
	@echo "  make dev              # Odoo (:8069) + gateway (:8090) song song"
	@echo "  make test             # test multi_channel_base trên mc_base_test"

# ── Install ────────────────────────────────────────────────────────
.PHONY: install install-odoo install-gateway
install: install-odoo install-gateway ## Tạo venv + cài deps (odoo + gateway)

install-odoo: ## venv odoo + pip install requirements.txt
	@if [ ! -x "$(ODOO_PY)" ]; then \
		echo "→ tạo .venv..."; \
		if command -v uv >/dev/null 2>&1; then uv venv .venv; else python3 -m venv .venv; fi; \
	fi
	@if command -v uv >/dev/null 2>&1; then uv pip install --python $(ODOO_PY) -r requirements.txt; else $(ODOO_PY) -m pip install -r requirements.txt; fi

install-gateway: ## venv gateway + pip install requirements
	@if [ ! -x "$(GATEWAY_PY)" ]; then \
		echo "→ tạo ai_gateway/.venv..."; \
		if command -v uv >/dev/null 2>&1; then uv venv ai_gateway/.venv; else python3 -m venv ai_gateway/.venv; fi; \
	fi
	@if command -v uv >/dev/null 2>&1; then uv pip install --python $(GATEWAY_PY) -r ai_gateway/requirements.txt; else $(GATEWAY_PY) -m pip install -r ai_gateway/requirements.txt; fi

# ── DB ─────────────────────────────────────────────────────────────
.PHONY: db-check
db-check: ## Kiểm tra Postgres docker + DB test/fresh/prod
	@docker exec wq-postgres psql -U $(DB_USER) -d postgres -c "\l" | grep -E "mc_base_test|mc_base_fresh|odoo_prod" || \
		(echo "✗ Không thấy DB — kiểm tra container wq-postgres"; exit 1)

# ── Dev — chạy lẻ ──────────────────────────────────────────────────
.PHONY: dev-odoo dev-fresh dev-gateway
dev-odoo: db-check ## Chạy Odoo (DB test, http://localhost:8069)
	$(ODOO_BASE) -d $(DB_TEST)

dev-fresh: db-check ## Chạy Odoo (DB fresh, http://localhost:8069)
	$(ODOO_BASE) -d $(DB_FRESH)

dev-gateway: ## Chạy AI gateway (http://localhost:8090, tự nạp ai_gateway/.env)
	@if [ -f ai_gateway/.env ]; then set -a; . ./ai_gateway/.env; set +a; fi; \
	ODOO_BASE_URL=$${ODOO_BASE_URL:-$(ODOO_BASE_URL)} ODOO_API_KEY=$${ODOO_API_KEY:-$(ODOO_API_KEY)} GATEWAY_API_KEY=$${GATEWAY_API_KEY:-$(GATEWAY_API_KEY)} \
		$(GATEWAY_PY) -m uvicorn ai_gateway.app:app --host 127.0.0.1 --port $(GATEWAY_PORT)

# ── Dev — chạy full ────────────────────────────────────────────────
.PHONY: dev dev-bg dev-stop urls open logs
dev: ## Chạy Odoo + gateway song song (Ctrl+C để dừng tất cả)
	@$(MAKE) -j2 dev-odoo dev-gateway

dev-bg: ## Chạy Odoo + gateway ở background (log ra .make-dev-*.log)
	@echo "→ Chạy background..."
	@nohup $(ODOO_BASE) -d $(DB_TEST) > .make-dev-odoo.log 2>&1 & echo $$! > .make-dev-odoo.pid; \
	if [ -f ai_gateway/.env ]; then set -a; . ./ai_gateway/.env; set +a; fi; \
	nohup env ODOO_BASE_URL=$${ODOO_BASE_URL:-$(ODOO_BASE_URL)} ODOO_API_KEY=$${ODOO_API_KEY:-$(ODOO_API_KEY)} GATEWAY_API_KEY=$${GATEWAY_API_KEY:-$(GATEWAY_API_KEY)} \
		$(GATEWAY_PY) -m uvicorn ai_gateway.app:app --host 127.0.0.1 --port $(GATEWAY_PORT) > .make-dev-gateway.log 2>&1 & echo $$! > .make-dev-gateway.pid; \
	echo "✓ PID: $$(cat .make-dev-odoo.pid) (odoo) $$(cat .make-dev-gateway.pid) (gateway)"; \
	echo "  log: .make-dev-*.log  |  dừng: make dev-stop  |  urls: make urls"

dev-stop: ## Dừng các process dev-bg
	@for f in .make-dev-odoo.pid .make-dev-gateway.pid; do \
		if [ -f "$$f" ]; then pid=$$(cat $$f); kill $$pid 2>/dev/null && echo "✓ killed $$pid ($$f)" || echo "- $$f ($$pid) đã dừng"; rm -f $$f; fi; \
	done
	@rm -f .make-dev-*.log
	@echo "→ Đã dừng dev-bg"

urls: ## In URLs dev
	@echo "  Odoo:    http://localhost:$(ODOO_PORT)/web/login  (DB: $(DB_TEST))"
	@echo "  Gateway: http://localhost:$(GATEWAY_PORT)/health"
	@echo "  Postgres: $(DB_HOST):$(DB_PORT)  (user/db: $(DB_USER), DB test: $(DB_TEST))"

open: ## Mở Odoo + gateway docs bằng xdg-open/open
	@(command -v xdg-open >/dev/null && xdg-open http://localhost:$(ODOO_PORT)/web/login & xdg-open http://localhost:$(GATEWAY_PORT)/docs &) || \
	 (command -v open >/dev/null && open http://localhost:$(ODOO_PORT)/web/login & open http://localhost:$(GATEWAY_PORT)/docs &) || \
	 echo "Không tìm thấy xdg-open/open — dùng 'make urls' để xem URL"

logs: ## Xem log dev-bg (odoo)
	@tail -f .make-dev-odoo.log

# ── Test ───────────────────────────────────────────────────────────
.PHONY: test test-fresh test-tag gateway-test check
test: ## Test module multi_channel_base trên mc_base_test
	$(ODOO_BASE) -d $(DB_TEST) -u multi_channel_base --test-enable --stop-after-init

test-fresh: ## Cài mới module trên mc_base_fresh + test
	$(ODOO_BASE) -d $(DB_FRESH) -i multi_channel_base --test-enable --stop-after-init

TAG ?=
test-tag: ## Chạy 1 test: make test-tag TAG=TestClass.test_method
	@if [ -z "$(TAG)" ]; then echo "✗ Thiếu TAG — vd: make test-tag TAG=TestSync.test_push"; exit 1; fi
	$(ODOO_BASE) -d $(DB_TEST) -u multi_channel_base --test-enable --stop-after-init --test-tags '/multi_channel_base:$(TAG)'

gateway-test: ## Test gateway (offline, không cần Odoo DB)
	$(GATEWAY_PY) -m pytest ai_gateway/tests/ -q

check: gateway-test ## Smoke check nhanh (gateway tests + odoo version)
	@$(ODOO_PY) odoo-bin --version
	@echo "✓ check xong"

# ── Module ─────────────────────────────────────────────────────────
.PHONY: update shell
update: ## Update module multi_channel_base (không test)
	$(ODOO_BASE) -d $(DB_TEST) -u multi_channel_base --stop-after-init

shell: ## Odoo shell trên DB test
	$(ODOO_BASE) -d $(DB_TEST) shell

# ── Clean ──────────────────────────────────────────────────────────
.PHONY: clean
clean: ## Xóa __pycache__
	@find . -name "__pycache__" -type d -not -path "./.venv/*" -not -path "./ai_gateway/.venv/*" | xargs rm -rf
	@echo "✓ clean xong"
