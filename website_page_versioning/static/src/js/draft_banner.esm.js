/** @odoo-module */

import {Component, onWillStart, useState} from "@odoo/owl";
import {_t} from "@web/core/l10n/translation";

const STATE_LABELS = {
    draft: () => _t("Draft"),
    scheduled: () => _t("Scheduled"),
    published: () => _t("Published"),
    archived: () => _t("Archived"),
};

/** Draft banner shown while previewing a version in the builder. */
export class DraftBanner extends Component {
    static template = "website_page_versioning.DraftBanner";
    static props = {
        versionId: Number,
        orm: Object,
        hasDevAccess: {type: Boolean, optional: true},
        onPublish: Function,
        onSwitchVersion: Function,
        onOpenPublished: Function,
    };

    setup() {
        this.state = useState({
            info: {},
            versions: [],
            pageId: null,
        });
        onWillStart(async () => {
            const [info] = await this.props.orm.read(
                "website.page.version",
                [this.props.versionId],
                this.infoFields
            );
            this.state.info = info;
            this.state.pageId = info.page_id ? info.page_id[0] : null;
            this.state.versions = await this.loadVersions();
        });
    }

    get infoFields() {
        return ["name", "state", "page_id"];
    }

    async loadVersions() {
        return this.props.orm.searchRead(
            "website.page.version",
            [["page_id", "=", this.state.pageId]],
            ["id", "name", "state"],
            {order: "capture_date desc, id desc"}
        );
    }

    get stateName() {
        const getLabel = STATE_LABELS[this.state.info.state];
        return getLabel ? getLabel() : this.state.info.state;
    }

    get isPublished() {
        return this.state.info.state === "published";
    }

    get viewAllHref() {
        if (!this.state.pageId) {
            return null;
        }
        return (
            "/odoo/action-website_page_versioning.action_website_page_version" +
            `?search_default_page_id=${this.state.pageId}`
        );
    }

    get compareHref() {
        let href = `/wpv/compare/${this.props.versionId}`;
        if (this.props.hasDevAccess) {
            href += "?dev=1";
        }
        return href;
    }

    onVersionChange(ev) {
        const id = parseInt(ev.target.value, 10);
        const version = this.state.versions.find((item) => item.id === id);
        if (version?.state === "archived") {
            ev.target.value = String(this.props.versionId);
            return;
        }
        this.props.onSwitchVersion(id);
    }

    onPublish() {
        this.props.onPublish();
    }

    onOpenPublished() {
        this.props.onOpenPublished();
    }
}
