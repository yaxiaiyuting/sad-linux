import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

export default class G9209MobilePanelExtension extends Extension {
    enable() {
        this._origFindMonitorForActor = null;
        this._origCalendarOrientation = null;
        this._origCalendarAlign = null;
        this._origMessageListYExpand = null;
        this._monitorsChangedId = 0;
        this._startupCompleteId = 0;
        this._logTimerId = 0;

        // 1. 修复 GNOME 48 Panel.vfunc_allocate 与左侧固定 dash-to-dock 的错位/重叠 bug：
        //    stock panel.js 使用 workArea 计算 centerOffset (+144px 物理像素)，但 _rightBox 仍按左侧
        //    sideWidth 分配，导致 _rightBox 与 _centerBox 直接重叠 centerOffset 像素！
        //    对 Main.panel 返回 null 使 centerOffset=0，保证时钟真居中且左/中/右 0 重叠。
        if (Main.layoutManager && typeof Main.layoutManager.findMonitorForActor === 'function') {
            this._origFindMonitorForActor = Main.layoutManager.findMonitorForActor;
            const origFindMonitor = this._origFindMonitorForActor;
            Main.layoutManager.findMonitorForActor = function (actor) {
                if (actor === Main.panel)
                    return null;
                return origFindMonitor.call(this, actor);
            };
        }

        // 2. 应用移动竖屏顶栏、通知/日历下拉与快捷设置适配
        Main.panel?.add_style_class_name('g9209-mobile');
        this._applyLayoutForMonitor();

        if (Main.layoutManager) {
            this._monitorsChangedId = Main.layoutManager.connect('monitors-changed', () => {
                this._applyLayoutForMonitor();
            });
            if (Main.layoutManager._startingUp) {
                this._startupCompleteId = Main.layoutManager.connect('startup-complete', () => {
                    this._applyLayoutForMonitor();
                    this._scheduleGeometryLog(1200);
                });
            } else {
                this._scheduleGeometryLog(1200);
            }
        }

        Main.panel?.queue_relayout();
    }

    _scheduleGeometryLog(delayMs) {
        if (this._logTimerId) {
            GLib.source_remove(this._logTimerId);
            this._logTimerId = 0;
        }
        this._logTimerId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, delayMs, () => {
            this._logTimerId = 0;
            this._logGeometry();
            return GLib.SOURCE_REMOVE;
        });
    }

    _isPortraitScreen() {
        const monitor = Main.layoutManager?.primaryMonitor;
        if (!monitor)
            return true;
        const scale = St.ThemeContext.get_for_stage(global.stage)?.scale_factor || 1;
        const logicalWidth = monitor.width / scale;
        return monitor.height > monitor.width || logicalWidth < 900;
    }

    _setClass(actor, cls, enabled) {
        if (!actor || typeof actor.add_style_class_name !== 'function')
            return;
        if (enabled)
            actor.add_style_class_name(cls);
        else
            actor.remove_style_class_name(cls);
    }

    _applyLayoutForMonitor() {
        const portrait = this._isPortraitScreen();

        const dateMenu = Main.panel?.statusArea?.dateMenu;
        const calendarArea = dateMenu?._messageList?.get_parent();

        if (calendarArea) {
            if (this._origCalendarOrientation === null)
                this._origCalendarOrientation = calendarArea.orientation;
            calendarArea.orientation = portrait
                ? Clutter.Orientation.VERTICAL
                : this._origCalendarOrientation;
        }

        if (dateMenu?._messageList) {
            if (this._origMessageListYExpand === null)
                this._origMessageListYExpand = dateMenu._messageList.y_expand;
            dateMenu._messageList.y_expand = portrait ? false : this._origMessageListYExpand;
        }

        if (dateMenu?._calendar) {
            if (this._origCalendarAlign === null)
                this._origCalendarAlign = dateMenu._calendar.x_align;
            dateMenu._calendar.x_align = portrait
                ? Clutter.ActorAlign.CENTER
                : this._origCalendarAlign;
        }

        this._setClass(dateMenu?.menu?.box, 'g9209-portrait', portrait);
        this._setClass(Main.panel?.statusArea?.quickSettings?.menu?.box, 'g9209-portrait', portrait);
        this._setClass(Main.messageTray?._bannerBin, 'g9209-portrait', portrait);

        Main.panel?.queue_relayout();
        dateMenu?.menu?.box?.queue_relayout();
        Main.panel?.statusArea?.quickSettings?.menu?.box?.queue_relayout();
    }

    _logGeometry() {
        try {
            const mon = Main.layoutManager?.primaryMonitor;
            const wa = mon ? Main.layoutManager.getWorkAreaForMonitor(mon.index) : null;
            const pBox = Main.panel?.get_allocation_box();
            const lBox = Main.panel?._leftBox?.get_allocation_box();
            const cBox = Main.panel?._centerBox?.get_allocation_box();
            const rBox = Main.panel?._rightBox?.get_allocation_box();
            const [, lNat] = Main.panel?._leftBox?.get_preferred_width(-1) ?? [0, 0];
            const [, cNat] = Main.panel?._centerBox?.get_preferred_width(-1) ?? [0, 0];
            const [, rNat] = Main.panel?._rightBox?.get_preferred_width(-1) ?? [0, 0];

            const dmBox = Main.panel?.statusArea?.dateMenu?.menu?.box;
            const [, dmNatW] = dmBox ? dmBox.get_preferred_width(-1) : [0, 0];
            const [, dmNatH] = dmBox ? dmBox.get_preferred_height(dmNatW) : [0, 0];

            const qsBox = Main.panel?.statusArea?.quickSettings?.menu?.box;
            const [, qsNatW] = qsBox ? qsBox.get_preferred_width(-1) : [0, 0];
            const [, qsNatH] = qsBox ? qsBox.get_preferred_height(qsNatW) : [0, 0];

            const scale = St.ThemeContext.get_for_stage(global.stage)?.scale_factor || 1;
            const portrait = this._isPortraitScreen();
            const fmt = b => b ? `[${Math.round(b.x1)}..${Math.round(b.x2)}](w=${Math.round(b.x2 - b.x1)})` : 'none';
            console.log(
                `[g9209-mobile-panel] portrait=${portrait} scale=${scale} mon=${mon?.width}x${mon?.height} ` +
                `wa=(${wa?.x},${wa?.y},${wa?.width}x${wa?.height}) ` +
                `panel=${Math.round((pBox?.x2 ?? 0) - (pBox?.x1 ?? 0))}x${Math.round((pBox?.y2 ?? 0) - (pBox?.y1 ?? 0))} ` +
                `L=${fmt(lBox)}/nat=${Math.round(lNat)} ` +
                `C=${fmt(cBox)}/nat=${Math.round(cNat)} ` +
                `R=${fmt(rBox)}/nat=${Math.round(rNat)} ` +
                `dateMenu=${Math.round(dmNatW)}x${Math.round(dmNatH)} ` +
                `quickSettings=${Math.round(qsNatW)}x${Math.round(qsNatH)}`
            );
        } catch (e) {
            console.error(`[g9209-mobile-panel] geometry log error: ${e}`);
        }
    }

    disable() {
        if (this._logTimerId) {
            GLib.source_remove(this._logTimerId);
            this._logTimerId = 0;
        }
        if (this._startupCompleteId && Main.layoutManager) {
            Main.layoutManager.disconnect(this._startupCompleteId);
            this._startupCompleteId = 0;
        }
        if (this._monitorsChangedId && Main.layoutManager) {
            Main.layoutManager.disconnect(this._monitorsChangedId);
            this._monitorsChangedId = 0;
        }
        if (this._origFindMonitorForActor && Main.layoutManager) {
            Main.layoutManager.findMonitorForActor = this._origFindMonitorForActor;
            this._origFindMonitorForActor = null;
        }

        const dateMenu = Main.panel?.statusArea?.dateMenu;
        const calendarArea = dateMenu?._messageList?.get_parent();
        if (calendarArea && this._origCalendarOrientation !== null) {
            calendarArea.orientation = this._origCalendarOrientation;
            this._origCalendarOrientation = null;
        }
        if (dateMenu?._messageList && this._origMessageListYExpand !== null) {
            dateMenu._messageList.y_expand = this._origMessageListYExpand;
            this._origMessageListYExpand = null;
        }
        if (dateMenu?._calendar && this._origCalendarAlign !== null) {
            dateMenu._calendar.x_align = this._origCalendarAlign;
            this._origCalendarAlign = null;
        }

        this._setClass(Main.panel, 'g9209-mobile', false);
        this._setClass(dateMenu?.menu?.box, 'g9209-portrait', false);
        this._setClass(Main.panel?.statusArea?.quickSettings?.menu?.box, 'g9209-portrait', false);
        this._setClass(Main.messageTray?._bannerBin, 'g9209-portrait', false);

        Main.panel?.queue_relayout();
    }
}
