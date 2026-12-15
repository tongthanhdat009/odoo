import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";
import { KeepLast } from "@web/core/utils/concurrency";
import { deserializeDateTime } from "@web/core/l10n/dates";

const vnd = new Intl.NumberFormat("vi-VN", { style: "currency", currency: "VND" });
const totals = ["net", "paid", "refunded", "discount", "services", "count"];

class ShopRevenue extends Component {
    static template = "multi_channel_base.ShopRevenue";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.request = new KeepLast();
        this.state = useState({ days: 0, all: true, busy: false, data: null });
        this.multiple = user.allowedCompanies.length > user.activeCompanies.length;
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
            const total = {};
            for (const key of totals) {
                total[key] = data.shops.reduce((sum, shop) => sum + shop[key], 0);
            }
            total.positive = data.shops.reduce((sum, shop) => sum + Math.max(0, shop.net), 0);
            for (const shop of data.shops) {
                shop.share = total.positive ? (100 * Math.max(0, shop.net)) / total.positive : 0;
            }
            Object.assign(this.state, { days, all, data, total });
        } finally {
            this.state.busy = false;
        }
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
            ["mismatch", "đơn lệch", "channel.shop.order", [["match_state", "=", "mismatch"]]],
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
