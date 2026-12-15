import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";
import { KeepLast } from "@web/core/utils/concurrency";

class RequestDashboard extends Component {
    static template = "jadt_request.Dashboard";
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.latest = new KeepLast();
        this.state = useState({ days: 30, grain: "week", data: null });
        onWillStart(() => this.load());
    }

    async load() {
        const { days, grain } = this.state;
        this.state.data = await this.latest.add(
            this.orm.call("jadt.request", "dashboard", [Number(days), grain])
        );
    }

    change(event) {
        this.state[event.target.name] = event.target.value;
        return this.load();
    }

    get peak() {
        return Math.max(1, ...this.state.data.timeline.map((item) => item.count));
    }

    openRequests() {
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: "Yêu cầu trong kỳ",
            res_model: "jadt.request",
            domain: this.state.data.period,
            views: [[false, "list"], [false, "form"], [false, "pivot"], [false, "graph"]],
        });
    }
}

registry.category("actions").add("jadt_request.dashboard", RequestDashboard);
