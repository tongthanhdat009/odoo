import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { KeepLast } from "@web/core/utils/concurrency";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { downloadFile } from "@web/core/network/download";

const vnd = new Intl.NumberFormat("vi-VN", { style: "currency", currency: "VND" });

class ShopRevenue extends Component {
    static template = "multi_channel_base.ShopRevenue";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.request = new KeepLast();
        this.state = useState({ days: 0, all: true, busy: false, data: null });
        this.multiple = user.allowedCompanies.length > user.activeCompanies.length;
        onWillStart(async () => {
            this.canExport = user.isAdmin || (await user.hasGroup("base.group_allow_export"));
        });
        onWillStart(() => this.reload());
    }

    async reload(days = this.state.days, all = this.state.all) {
        this.state.busy = true;
        const companies = all ? user.allowedCompanies : user.activeCompanies;
        const context = { allowed_company_ids: companies.map((company) => company.id) };
        try {
            const data = await this.request.add(
                this.orm.call("channel.shop.order", "dashboard", [days], { context })
            );
            const positive = data.shops.reduce((sum, shop) => sum + Math.max(0, shop.net), 0);
            for (const shop of data.shops) {
                shop.share = positive ? (100 * Math.max(0, shop.net)) / positive : 0;
            }
            const peak = Math.max(1, ...data.trend.map((point) => Math.abs(point.net)));
            Object.assign(this.state, { days, all, data, context, total: data.totals, peak });
        } finally {
            this.state.busy = false;
        }
    }

    async exportExcel() {
        const { days, context } = this.state;
        const encoded = await this.orm.call("channel.shop.order", "export_xlsx", [days], { context });
        const bytes = Uint8Array.from(atob(encoded), (char) => char.charCodeAt(0));
        downloadFile(bytes, "Doanh-thu-da-kenh.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
    }

    exportPdf() {
        return this.action.doAction({
            type: "ir.actions.report",
            name: "Doanh thu đa kênh",
            report_type: "qweb-pdf",
            report_name: "multi_channel_base.shop_revenue_pdf",
            context: this.state.context,
            data: { days: this.state.days },
        });
    }

    money(value) {
        return vnd.format(value);
    }

    timestamp(value) {
        return value ? deserializeDateTime(value).toFormat("dd/MM/yyyy HH:mm") : "Chưa đồng bộ";
    }

    alerts(shop) {
        const issues = [
            ["needs_review", "đơn chờ duyệt", "channel.shop.order", [["sale_order_id.state", "in", ["draft", "sent"]]]],
            ["mismatch", "đơn lệch tiền hoặc hóa đơn", "channel.shop.order", [["match_state", "=", "mismatch"]]],
            ["missing", "đơn thiếu chứng từ", "channel.shop.order", [["match_state", "=", "missing"]]],
            ["stock", "mã lệch tồn", "channel.sync.alert", [["kind", "=", "stock_mismatch"], ["state", "!=", "resolved"]]],
            ["orders", "lần đẩy đơn lỗi", "channel.order.log", [["state", "=", "error"]]],
            ["jobs", "tác vụ lỗi", "channel.sync.job", [["state", "in", ["dead", "error"]]]],
            ["errors", "lỗi API trong 24 giờ", "channel.api.audit", [["state", "=", "error"], ["create_date", ">=", this.state.data.audit_since]]],
        ];
        return issues.filter(([key]) => shop[key]).map(([key, label, model, domain]) => ({
            key, label: shop[key] + " " + label, model, domain,
        }));
    }

    transactions(shop) {
        return Object.entries(this.state.data.transaction_labels)
            .filter(([key]) => key !== "na" && shop.transactions[key])
            .map(([key, label]) => ({
                key, label, count: shop.transactions[key],
                matched: ["matched", "confirmed"].includes(key),
                domain: [["transaction_state", "=", key]],
            }));
    }

    methodDetails(shop, method) {
        return this.details(shop, {
            label: method.label,
            domain: [["payment_method", "=", method.method]],
        });
    }

    async details(shop, issue) {
        const active = user.activeCompanies.map((company) => company.id);
        const requested = shop ? [shop] : this.state.data.shops;
        const companies = new Set([...active, ...requested.map((item) => item.company_id)]);
        if (companies.size > active.length) {
            await user.activateCompanies([...companies], { includeChildCompanies: false, reload: false });
        }
        const model = issue?.model || "channel.shop.order";
        const domain = model === "channel.shop.order" ? [...this.state.data.domain] : [];
        if (shop) {
            domain.push(["channel_id", "=", shop.id]);
        }
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: [shop?.name || "Đơn hàng đa kênh", issue?.label].filter(Boolean).join(" · "),
            res_model: model,
            views: [[false, "list"], [false, "form"]],
            domain: domain.concat(issue?.domain || []),
            context: { create: false },
        });
    }
}

registry.category("actions").add("multi_channel_base.revenue", ShopRevenue);
