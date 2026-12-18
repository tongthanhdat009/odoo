import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";

const vnd = new Intl.NumberFormat("vi-VN", { style: "currency", currency: "VND" });

class HubOperator extends Component {
    static template = "multi_channel_base.HubOperator";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.companies = user.activeCompanies;
        this.state = useState({
            topic: "sales", days: 30, busy: false, data: null, asked: false,
            channel: "", question: "", hint: "",
        });
        onWillStart(() => this.load());
    }

    ask() {
        const query = this.state.question.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replaceAll("đ", "d");
        const topics = [
            ["stock", /ton kho|het hang|lech ton|sku|con hang/],
            ["issues", /loi|doi soat|su co|thieu chung tu|dong bo/],
            ["sales", /doanh thu|thuc thu|thu duoc|hoan tien|don hang|doanh so/],
        ];
        const topic = topics.find(([, pattern]) => pattern.test(query))?.[0];
        if (!topic) {
            this.state.hint = "Hãy hỏi về thực thu, hoàn tiền, lỗi đồng bộ hoặc lệch tồn kho.";
            return;
        }
        const aliases = { wibu: /wibu/, onlinemarket: /green\s*basket|online\s*market/, airline: /airline/ };
        const mentioned = Object.keys(aliases).filter((key) => aliases[key].test(query));
        if (mentioned.length > 1 || (mentioned.length && !this.state.data.channels.some((ch) => ch.code === mentioned[0]))) {
            this.state.hint = "Chọn một kênh thuộc các công ty đang xem hoặc hỏi tổng hợp tất cả kênh.";
            return;
        }
        const period = query.match(/\b(7|30|90) ngay/);
        const days = query.includes("hom nay") ? 1 : Number(period?.[1] || this.state.days);
        const allChannels = /\b(tat ca|toan bo|moi|ca ba|ca 3) (cac )?(kenh|shop|cua hang|nen tang)\b/.test(query);
        const channel = mentioned[0] || (allChannels ? "" : this.state.channel);
        return this.load(topic, days, true, channel);
    }

    async load(topic = this.state.topic, days = this.state.days, asked = false, channel = this.state.channel) {
        this.state.busy = true;
        try {
            const data = await this.orm.call("channel.shop.order", "hub_insights", [topic, days, asked, channel]);
            Object.assign(this.state, { topic, days, data, asked, channel, hint: "" });
        } finally {
            this.state.busy = false;
        }
    }

    links(row) {
        const data = this.state.data;
        const receipts = "channel.shop.order";
        if (this.state.topic === "sales") {
            return [
                [row.count + " đơn · " + vnd.format(row.net), receipts, data.domain],
                ["Kỳ trước " + vnd.format(row.previous_net)],
                ["Đã hoàn " + vnd.format(row.refunded), receipts, [...data.domain, ["refunded", ">", 0]]],
            ];
        }
        if (this.state.topic === "stock") {
            return [
                [row.stock + " mã lệch tồn", "channel.sync.alert",
                    [["kind", "=", "stock_mismatch"], ["state", "!=", "resolved"]]],
                [row.stock_stale ? "Cần kiểm tra đồng bộ" : "Đã đối chiếu trong 20 phút qua"],
            ];
        }
        return [
            [row.missing + row.mismatch + " đơn cần đối soát", receipts,
                [...data.domain, ["match_state", "in", ["missing", "mismatch"]]]],
            [row.orders + " lỗi đẩy đơn", "channel.order.log", [["state", "=", "error"]]],
            [row.jobs + " tác vụ lỗi", "channel.sync.job", [["state", "in", ["dead", "error"]]]],
            [row.errors + " lỗi API trong 24 giờ", "channel.api.audit",
                [["state", "=", "error"], ["create_date", ">=", data.audit_since]]],
        ];
    }

    details(row, [label, model, domain]) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: row.name + " · " + label,
            res_model: model,
            views: [[false, "list"]],
            domain: [...domain, ["channel_id", "=", row.id]],
            context: { create: false, edit: false, delete: false },
        });
    }
}

registry.category("actions").add("multi_channel_base.hub_operator", HubOperator);
