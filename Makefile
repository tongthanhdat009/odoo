# odoo — task runner (pwsh, chạy được trên Windows + Linux/macOS có pwsh)
# Chạy: make install | make dev | make test
# Yêu cầu: GNU Make + pwsh 7+, Python 3.10+, docker (Postgres trong container odoo), uv (khuyến nghị)
# QUAN TRỌNG: bản make Windows32 không truyền được UTF-8 qua command line,
# nên mọi DÒNG RECIPE (dòng bắt đầu bằng TAB) phải là ASCII thuần (tiếng Việt
# không dấu). Chữ có dấu chỉ được dùng trong comment và sau ## (help text).
# Lưu ý: bản make Windows32 chỉ tôn trọng SHELL ở chế độ mỗi-dòng-một-process,
# KHÔNG dùng .ONESHELL — mỗi dòng recipe phải tự chứa, nối lệnh bằng ";" trên cùng dòng.

ifeq ($(OS),Windows_NT)
SHELL := pwsh.exe
ODOO_PY := .venv/Scripts/python.exe
GATEWAY_PY := ai_gateway/.venv/Scripts/python.exe
else
SHELL := pwsh
ODOO_PY := .venv/bin/python
GATEWAY_PY := ai_gateway/.venv/bin/python
endif
.SHELLFLAGS := -NoProfile -Command
.DEFAULT_GOAL := help

# ── Paths & tools ──────────────────────────────────────────────────
ADDONS := $(CURDIR)/addons,$(CURDIR)/odoo/addons,$(CURDIR)/custom_addons

# ── DB (Postgres trong docker container odoo) ─────────────────────────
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
	@echo "odoo - make aliases"
	@echo ""
	@Select-String -Path $(MAKEFILE_LIST) -Pattern '^([A-Za-z0-9_.-]+)\s*:.*##\s*(.*)$$' | ForEach-Object { $$m = $$_.Matches[0].Groups; Write-Host ("  {0,-18} {1}" -f $$m[1].Value, $$m[2].Value) }
	@echo ""
	@echo "Vi du:"
	@echo "  make install          # tao venv + cai deps (odoo + gateway)"
	@echo "  make dev              # Odoo (:8069) + gateway (:8090) song song"
	@echo "  make test             # test multi_channel_base tren mc_base_test"

# ── Install ────────────────────────────────────────────────────────
.PHONY: install install-odoo install-gateway
install: install-odoo install-gateway ## Tạo venv + cài deps (odoo + gateway)

install-odoo: ## venv odoo + pip install requirements.txt
	if (!(Test-Path "$(ODOO_PY)")) { Write-Output "-> tao .venv..."; if (Get-Command uv -ErrorAction SilentlyContinue) { uv venv .venv } else { python -m venv .venv } }
	if (Get-Command uv -ErrorAction SilentlyContinue) { uv pip install --python "$(ODOO_PY)" -r requirements.txt } else { & "$(ODOO_PY)" -m pip install -r requirements.txt }

install-gateway: ## venv gateway + pip install requirements
	if (!(Test-Path "$(GATEWAY_PY)")) { Write-Output "-> tao ai_gateway/.venv..."; if (Get-Command uv -ErrorAction SilentlyContinue) { uv venv ai_gateway/.venv } else { python -m venv ai_gateway/.venv } }
	if (Get-Command uv -ErrorAction SilentlyContinue) { uv pip install --python "$(GATEWAY_PY)" -r ai_gateway/requirements.txt } else { & "$(GATEWAY_PY)" -m pip install -r ai_gateway/requirements.txt }

# ── DB ─────────────────────────────────────────────────────────────
.PHONY: db-check
db-check: ## Kiểm tra Postgres docker + DB test/fresh/prod
	$$out = docker exec odoo psql -U $(DB_USER) -d postgres -c '\l' 2>&1 | Out-String; if ($$out -notmatch 'mc_base_test|mc_base_fresh|odoo_prod') { Write-Error 'Khong thay DB - kiem tra container odoo'; exit 1 }; Write-Output 'OK: Postgres + DB test/fresh/prod'

.PHONY: db-init
db-init: ## Khoi tao DB test/fresh (base + multi_channel_base). Chay 1 lan sau db-check
	$(ODOO_BASE) -d $(DB_TEST) -i base,multi_channel_base --stop-after-init
	$(ODOO_BASE) -d $(DB_FRESH) -i base,multi_channel_base --stop-after-init

# ── Dev — chạy lẻ ──────────────────────────────────────────────────
.PHONY: dev-odoo dev-fresh dev-gateway
dev-odoo: db-check ## Chạy Odoo (DB test, http://localhost:8069)
	$(ODOO_BASE) -d $(DB_TEST)

dev-fresh: db-check ## Chạy Odoo (DB fresh, http://localhost:8069)
	$(ODOO_BASE) -d $(DB_FRESH)

dev-gateway: ## Chạy AI gateway (http://localhost:8090, tự nạp ai_gateway/.env)
	if (Test-Path 'ai_gateway/.env') { Get-Content 'ai_gateway/.env' | ForEach-Object { if ($$_ -match '^\s*([^#=]+?)\s*=\s*(.*)$$') { $$k = $$Matches[1].Trim(); $$v = $$Matches[2].Trim() -replace '^[''"]|[''"]$$', ''; Set-Content "env:$$k" -Value $$v } } }
	if ([string]::IsNullOrEmpty($$env:ODOO_BASE_URL)) { $$env:ODOO_BASE_URL = '$(ODOO_BASE_URL)' }
	if ([string]::IsNullOrEmpty($$env:ODOO_API_KEY)) { $$env:ODOO_API_KEY = '$(ODOO_API_KEY)' }
	if ([string]::IsNullOrEmpty($$env:GATEWAY_API_KEY)) { $$env:GATEWAY_API_KEY = '$(GATEWAY_API_KEY)' }
	& "$(GATEWAY_PY)" -m uvicorn ai_gateway.app:app --host 127.0.0.1 --port $(GATEWAY_PORT)

# ── Dev — chạy full ────────────────────────────────────────────────
.PHONY: dev dev-bg dev-stop urls open logs
dev: ## Chạy Odoo + gateway song song (Ctrl+C để dừng tất cả)
	$(MAKE) -j2 dev-odoo dev-gateway

dev-bg: ## Chạy Odoo + gateway ở background (log ra .make-dev-*.log)
	Write-Output '-> Chay background...'
	if (Test-Path 'ai_gateway/.env') { Get-Content 'ai_gateway/.env' | ForEach-Object { if ($$_ -match '^\s*([^#=]+?)\s*=\s*(.*)$$') { $$k = $$Matches[1].Trim(); $$v = $$Matches[2].Trim() -replace '^[''"]|[''"]$$', ''; Set-Content "env:$$k" -Value $$v } } }
	if ([string]::IsNullOrEmpty($$env:ODOO_BASE_URL)) { $$env:ODOO_BASE_URL = '$(ODOO_BASE_URL)' }
	if ([string]::IsNullOrEmpty($$env:ODOO_API_KEY)) { $$env:ODOO_API_KEY = '$(ODOO_API_KEY)' }
	if ([string]::IsNullOrEmpty($$env:GATEWAY_API_KEY)) { $$env:GATEWAY_API_KEY = '$(GATEWAY_API_KEY)' }
	$$p1 = Start-Process -FilePath "$(ODOO_PY)" -ArgumentList 'odoo-bin','--addons-path=$(ADDONS)','--db_host=$(DB_HOST)','--db_port=$(DB_PORT)','--db_user=$(DB_USER)','--db_password=$(DB_PASSWORD)','--http-port=$(ODOO_PORT)','-d','$(DB_TEST)' -WorkingDirectory "$(CURDIR)" -RedirectStandardOutput '.make-dev-odoo.log' -RedirectStandardError '.make-dev-odoo.err.log' -PassThru; $$p1.Id | Set-Content '.make-dev-odoo.pid'
	$$p2 = Start-Process -FilePath "$(GATEWAY_PY)" -ArgumentList '-m','uvicorn','ai_gateway.app:app','--host','127.0.0.1','--port','$(GATEWAY_PORT)' -WorkingDirectory "$(CURDIR)" -RedirectStandardOutput '.make-dev-gateway.log' -RedirectStandardError '.make-dev-gateway.err.log' -PassThru; $$p2.Id | Set-Content '.make-dev-gateway.pid'
	$$a = Get-Content '.make-dev-odoo.pid'; $$b = Get-Content '.make-dev-gateway.pid'; Write-Output "PID: $$a (odoo) $$b (gateway)"; Write-Output '  log: .make-dev-*.log  |  dung: make dev-stop  |  urls: make urls'

dev-stop: ## Dừng các process dev-bg
	foreach ($$f in @('.make-dev-odoo.pid','.make-dev-gateway.pid')) { if (Test-Path $$f) { $$id = Get-Content $$f; try { Stop-Process -Id $$id -Force; Write-Output "killed $$id ($$f)" } catch { Write-Output "$$f ($$id) da dung" }; Remove-Item $$f -Force } }
	Remove-Item .make-dev-*.log -Force -ErrorAction SilentlyContinue; Write-Output '-> Da dung dev-bg'

urls: ## In URLs dev
	@echo "  Odoo:    http://localhost:$(ODOO_PORT)/web/login  (DB: $(DB_TEST))"
	@echo "  Gateway: http://localhost:$(GATEWAY_PORT)/health"
	@echo "  Postgres: $(DB_HOST):$(DB_PORT)  (user/db: $(DB_USER), DB test: $(DB_TEST))"

open: ## Mở Odoo + gateway docs trên trình duyệt
	Start-Process "http://localhost:$(ODOO_PORT)/web/login"; Start-Process "http://localhost:$(GATEWAY_PORT)/docs"

logs: ## Xem log dev-bg (odoo)
	Get-Content '.make-dev-odoo.log','.make-dev-odoo.err.log' -Tail 100 -Wait

# ── Test ───────────────────────────────────────────────────────────
.PHONY: test test-fresh test-tag gateway-test check
test: ## Test module multi_channel_base trên mc_base_test
	$(ODOO_BASE) -d $(DB_TEST) -u multi_channel_base --test-enable --stop-after-init

test-fresh: ## Cài mới module trên mc_base_fresh + test
	$(ODOO_BASE) -d $(DB_FRESH) -i multi_channel_base --test-enable --stop-after-init

TAG ?=
test-tag: ## Chạy 1 test: make test-tag TAG=TestClass.test_method
	if ([string]::IsNullOrEmpty('$(TAG)')) { Write-Error 'Thieu TAG - vd: make test-tag TAG=TestSync.test_push'; exit 1 }
	$(ODOO_BASE) -d $(DB_TEST) -u multi_channel_base --test-enable --stop-after-init --test-tags '/multi_channel_base:$(TAG)'

gateway-test: ## Test gateway (offline, không cần Odoo DB)
	& "$(GATEWAY_PY)" -m pytest ai_gateway/tests/ -q

check: gateway-test ## Smoke check nhanh (gateway tests + odoo version)
	& "$(ODOO_PY)" odoo-bin --version; Write-Output 'check xong'

# ── Module ─────────────────────────────────────────────────────────
.PHONY: update shell
update: ## Update module multi_channel_base (không test)
	$(ODOO_BASE) -d $(DB_TEST) -u multi_channel_base --stop-after-init

shell: ## Odoo shell trên DB test
	$(ODOO_BASE) -d $(DB_TEST) shell

# ── Clean ──────────────────────────────────────────────────────────
.PHONY: clean
clean: ## Xóa __pycache__
	Get-ChildItem -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue | Where-Object { $$_.FullName -notmatch '[\\/]\.venv([\\/]|$$)' } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue; Write-Output 'clean xong'
