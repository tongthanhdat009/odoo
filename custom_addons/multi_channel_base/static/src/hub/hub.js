import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { useService } from "@web/core/utils/hooks";

const states = {
    disabled: "Đã tắt",
    unconfigured: "Chưa cấu hình",
    waiting: "Đang chờ",
    error: "Lỗi kết nối",
    warning: "Cần kiểm tra",
    ok: "Ổn định",
};
const scans = { running: "Đang đọc", done: "Đã đồng bộ bù", error: "Đã tạm dừng" };

const lists = {
    jobs: ["Tác vụ cần xử lý", "channel.sync.job", [["state", "in", ["dead", "error"]]]],
    errors: ["Lỗi nhận đơn", "channel.order.log", [["state", "=", "error"]]],
    pending: ["Đơn nháp và báo giá", "sale.order", [["state", "in", ["draft", "sent"]]]],
    mismatches: ["Lệch tồn kho", "channel.sync.alert", [["kind", "=", "stock_mismatch"], ["state", "!=", "resolved"]]],
    reconcile: ["Chờ đối soát", "channel.payment.reconcile", [["state", "!=", "confirmed"]]],
    skus: ["Lần kiểm tra theo SKU", "channel.product.map", []],
    audit: ["Lịch sử API", "channel.api.audit", []],
};

class IntegrationCenter extends Component {
    static template = "multi_channel_base.IntegrationCenter";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notify = useService("notification");
        this.companies = user.activeCompanies;
        this.labels = states;
        this.scans = scans;
        this.lists = lists;
        this.state = useState({ data: null, busy: false, range: null });
        onWillStart(() => this.load());
    }

    get totals() {
        const channels = this.state.data.channels;
        return {
            active: channels.filter((row) => row.state === "ok").length,
            orders: channels.reduce((total, row) => total + row.orders, 0),
            errors: channels.reduce((total, row) => total + row.errors + row.jobs, 0),
            reconcile: channels.reduce((total, row) => total + row.reconcile, 0),
        };
    }

    async load() {
        if (this.state.busy) return;
        this.state.busy = true;
        try {
            this.state.data = await this.orm.call("sale.channel", "hub_overview", []);
            this.state.range = null;
        } finally {
            this.state.busy = false;
        }
    }

    time(value) {
        return value ? deserializeDateTime(value).toFormat("HH:mm · dd/MM/yyyy") : "Chưa có";
    }

    async run(shop, method, ...args) {
        if (this.state.busy) return;
        this.state.busy = true;
        try {
            const result = await this.orm.call("sale.channel", method, [[shop.id], ...args]);
            const message = result.message || "Đã lên lịch đọc lại báo cáo của shop.";
            this.notify.add(message, { title: shop.name, type: result.ok === false ? "warning" : "success" });
        } finally {
            this.state.busy = false;
        }
        await this.load();
    }

    open(shop, key) {
        if (key === "check") {
            return this.action.doAction("multi_channel_base.action_channel_stock_check", {
                additionalContext: { default_channel_id: shop.id },
            });
        }
        const [label, model, filters] = lists[key];
        const views = [[false, "list"]];
        if (key !== "audit" && key !== "skus") {
            views.push([false, "form"]);
        }
        return this.action.doAction({
            type: "ir.actions.act_window", name: shop.name + " · " + label, res_model: model, views,
            domain: [["channel_id", "=", shop.id], ...filters], context: { create: false },
        });
    }

    toggleDates(shop) {
        const day = this.state.data.today;
        this.state.range = this.state.range?.id === shop.id ? null : { id: shop.id, start: day, end: day };
    }
}

registry.category("actions").add("multi_channel_base.hub", IntegrationCenter);
